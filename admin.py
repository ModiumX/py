"""لوحة الأدمن + الحظر + الإحصائيات + الدعم الفني. المفتاح في متغير البيئة ADMIN_KEY."""
import os, json, time, hmac, hashlib, threading, shutil
from fastapi import Request, UploadFile, File, HTTPException, Body
from fastapi.responses import JSONResponse, FileResponse

KEY = os.getenv("ADMIN_KEY", "").strip()
COOKIE = "vg_admin"
S = {"users": {}, "visits": [], "blocked": [], "support": {}, "cookies": ""}
M = None
saved = ""
db_cache = [0, None]
lock = threading.Lock()


def token():
    exp = str(int(time.time()) + 12 * 3600)
    return exp + "." + M._sign("admin|" + exp + "|" + hashlib.sha256(KEY.encode()).hexdigest())


def is_admin(request) -> bool:
    exp, _, sig = request.cookies.get(COOKIE, "").partition(".")
    if not KEY or not exp.isdigit() or int(exp) < time.time():
        return False
    return hmac.compare_digest(sig.encode(), M._sign("admin|" + exp + "|" + hashlib.sha256(KEY.encode()).hexdigest()).encode())


def _db():
    c = M.db_store._conn()
    c.execute("CREATE TABLE IF NOT EXISTS admin_state (id int PRIMARY KEY, data jsonb NOT NULL)")
    return c


def load():
    path = os.path.join(M.DATA_DIR, "admin.json")
    try:
        if M.db_store.ENABLED:
            with _db() as c:
                row = c.execute("SELECT data FROM admin_state WHERE id=1").fetchone()
            if row:
                S.update(row[0])
        elif os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                S.update(json.load(f))
    except Exception as exc:
        print(f"[ADMIN] تعذر تحميل البيانات: {exc}")
    if S["cookies"]:
        use_cookies(S["cookies"])


def save():
    global saved
    with lock:
        data = json.dumps(S, ensure_ascii=False)
        if data == saved:   # لا نوقظ Neon بدون تغيير
            return
        try:
            if M.db_store.ENABLED:
                with _db() as c:
                    c.execute("INSERT INTO admin_state VALUES (1,%s::jsonb) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data", (data,))
            else:
                os.makedirs(M.DATA_DIR, exist_ok=True)
                with open(os.path.join(M.DATA_DIR, "admin.json"), "w", encoding="utf-8") as f:
                    f.write(data)
            saved = data
        except Exception as exc:
            print(f"[ADMIN] تعذر الحفظ: {exc}")


def db_stats():
    """إحصائيات قاعدة البيانات، مخزنة 10 دقائق حتى لا تظل Neon صاحية."""
    if not M.db_store.ENABLED:
        return {"on": False}
    if time.time() - db_cache[0] > 600:
        try:
            with _db() as c:
                size = c.execute("SELECT pg_database_size(current_database())").fetchone()[0]
                rows = c.execute("SELECT relname, n_live_tup, pg_total_relation_size(relid) "
                                 "FROM pg_stat_user_tables ORDER BY 3 DESC LIMIT 12").fetchall()
            db_cache[:] = [time.time(), {"on": True, "size": size, "tables": [list(r) for r in rows],
                           "limit": int(os.getenv("DB_LIMIT_MB", "1024")) * 1048576}]
        except Exception as exc:
            return {"on": True, "error": str(exc)[:200]}
    return db_cache[1]


def use_cookies(text):
    os.makedirs(M.DATA_DIR, exist_ok=True)
    path = os.path.join(M.DATA_DIR, "yt_cookies.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    M.YT_COOKIES_FILE = os.environ["YT_COOKIES_FILE"] = path


def install(main):
    global M
    M, app = main, main.app
    load()

    def loop():
        while True:
            time.sleep(60)
            save()
    threading.Thread(target=loop, daemon=True).start()

    def guard(request):
        if not is_admin(request):
            raise HTTPException(status_code=404, detail="Not Found")

    @app.middleware("http")
    async def watch(request: Request, call_next):
        path, ip = request.url.path, M.client_ip(request)
        uid = request.cookies.get(M.UID_COOKIE, "")[:32]
        admin = is_admin(request)
        if not admin:
            if (uid in S["blocked"] or ip in S["blocked"]) and not path.startswith(("/support", "/auth/login")):
                return JSONResponse({"detail": "تم حظر الوصول. تقدر تتواصل مع الدعم من /support"}, 403)
            if path.startswith(("/youtube/", "/upload/youtube")):
                return JSONResponse({"detail": "الأداة دي للأدمن فقط."}, 403)
            if path.startswith("/ai/"):
                return JSONResponse({"detail": "المخرج الذكي للأدمن فقط."}, 403)
        # الاستوديو وكل أدواته لمشتركي VIP والأدمن فقط
        public = (request.method == "OPTIONS" or path in M._PUBLIC_PATHS
                  or path.startswith(("/auth/", "/support", "/admin"))
                  or path in ("/credits", "/vg.js", "/tiktok_vip.js", "/sw.js", "/version"))
        if public or M.read_vip(request):
            res = await call_next(request)
        elif path in ("/", "/m", "/studio", "/classic"):
            res = page("gate.html")
            res.headers["content-length"] = str(os.path.getsize(os.path.join(M.APP_DIR, "gate.html")))
        else:
            res = JSONResponse({"detail": "الاستوديو لمشتركي VIP فقط."}, 403)
        with lock:
            if uid or len(S["users"]) < 5000:
                u = S["users"].setdefault(uid or ip, {"up": 0, "down": 0, "hits": 0})
                u["ip"], u["last"] = ip, int(time.time())
                u["hits"] += 1
                u["up"] += int(request.headers.get("content-length") or 0)
                u["down"] += int(res.headers.get("content-length") or 0)
            if request.method == "GET" and path in ("/", "/m", "/studio"):
                S["visits"] = (S["visits"] + [{"t": int(time.time()), "ip": ip, "path": path,
                               "from": request.headers.get("referer", "")[:200],
                               "device": request.headers.get("user-agent", "")[:150]}])[-200:]
        return res

    def page(name):
        return FileResponse(os.path.join(M.APP_DIR, name), headers={"Cache-Control": "no-store"})

    @app.get("/admin", include_in_schema=False)
    def admin_page(request: Request):
        return page("admin.html") if is_admin(request) else page("gate.html")

    @app.get("/support", include_in_schema=False)
    def support_page():
        return page("support.html")

    @app.get("/admin/data")
    def data(request: Request):
        guard(request)
        total, free = M.memory_mb()
        disk = shutil.disk_usage(M.APP_DIR)
        db = db_stats()
        with lock:
            return json.loads(json.dumps({"db": db, "server": {"ram_total_mb": total, "ram_free_mb": free,
                               "load": getattr(os, "getloadavg", lambda: (0,))()[0], "disk_free_mb": disk.free // 1048576,
                               "running": M.JOB_GATE.running, "waiting": M.JOB_GATE.waiting},
                    "users": S["users"], "visits": S["visits"][::-1], "blocked": S["blocked"],
                    "support": S["support"], "has_cookies": bool(S["cookies"])}))

    @app.post("/admin/block")
    def block(request: Request, body: dict = Body(...)):
        guard(request)
        target = str(body.get("target", "")).strip()[:64]
        with lock:
            S["blocked"] = [b for b in S["blocked"] if b != target]
            if body.get("on") and target:
                S["blocked"].append(target)
        save()
        return {"ok": True}

    @app.post("/admin/cookies")
    async def cookies(request: Request, file: UploadFile = File(...)):
        guard(request)
        text = (await file.read(1_000_000)).decode("utf-8", "replace")
        if "youtube.com" not in text or "\t" not in text:
            raise HTTPException(400, "الملف مش cookies.txt بصيغة Netscape.")
        S["cookies"] = text
        use_cookies(text)
        save()
        return {"ok": True}

    def add(uid, who, body):
        msg = str(body.get("text", "")).strip()[:1000]
        if not msg:
            raise HTTPException(400, "الرسالة فاضية.")
        with lock:
            if uid not in S["support"] and len(S["support"]) >= 500:
                raise HTTPException(429, "الدعم مشغول حاليًا.")
            S["support"][uid] = (S["support"].get(uid, []) + [{"who": who, "text": msg, "t": int(time.time())}])[-100:]
        save()
        return {"ok": True}

    @app.get("/support/messages")
    def mine(request: Request):
        return S["support"].get(request.state.uid, [])

    @app.post("/support/messages")
    def send(request: Request, body: dict = Body(...)):
        return add(request.state.uid, "user", body)

    @app.post("/admin/reply")
    def reply(request: Request, body: dict = Body(...)):
        guard(request)
        uid = str(body.get("uid", ""))
        if uid not in S["support"]:
            raise HTTPException(404, "محادثة غير موجودة.")
        return add(uid, "admin", body)

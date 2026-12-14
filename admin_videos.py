"""محفظة فيديوهات الأدمن: البيانات في Neon (Postgres) والملفات في Object Storage.
جدول ومسار تخزين منفصلين، فلا يمسحها تنظيف الفيديوهات بعد 24 ساعة ولا حذف المشاريع."""
import os, json, uuid, asyncio
from fastapi import Request, HTTPException, Depends, Body
from fastapi.responses import FileResponse, RedirectResponse

import admin
import db_store

M = None

SCHEMA = """CREATE TABLE IF NOT EXISTS admin_videos (
    id uuid PRIMARY KEY, title text NOT NULL, size_bytes bigint NOT NULL DEFAULT 0,
    video_key text NOT NULL, bundle jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())"""
MIGRATE = "ALTER TABLE admin_videos ADD COLUMN IF NOT EXISTS run_at timestamptz, ADD COLUMN IF NOT EXISTS status text, ADD COLUMN IF NOT EXISTS report text"


def _db():
    c = db_store._conn()
    c.execute(SCHEMA)
    c.execute(MIGRATE)
    return c


def snapshot(state, options):
    """لقطة المشروع لحظة بدء التصدير (قبل ما أي تعديل لاحق يغيّره). None لو التخزين مقفول."""
    if not db_store.ENABLED:
        return None
    try:
        with open(state.json_file_path, encoding="utf-8-sig") as f:
            segments = json.load(f)
        return {"options": options, "segments": segments,
                "texts": json.loads(json.dumps(state.extra_texts)),
                "media_plan": list(state.media_plan) if state.media_plan else None,
                "asr_words": list(getattr(state, "asr_words", None) or []),
                "audio": state.audio_file_path, "font": state.font_file_path,
                "media": list(state.media_files),
                "overlays": state.text_overlays if options.get("use_overlays") else None}
    except Exception as exc:
        print(f"[LIB] تعذر أخذ لقطة المشروع: {exc}")
        return None


def archive(snap, video_path, filename, run_at=None):
    """يرفع الفيديو وملفات المشروع ويسجلهم. يرجع False لو فشل (ولا يوقف التصدير)."""
    vid = str(uuid.uuid4())
    prefix = f"library/{vid}/"
    try:
        client, cache = db_store._client(), {}

        def put(path):
            if not path or not os.path.isfile(path):
                return None
            real = os.path.abspath(path)
            # الخطوط المرفقة مع البرنامج موجودة أصلًا على السيرفر، نحفظ مسارها فقط
            if real.startswith(os.path.abspath(M.APP_DIR) + os.sep) and real.lower().endswith((".ttf", ".otf")):
                return {"local": real}
            if real not in cache:
                name = os.path.basename(real)
                key = f"{prefix}{len(cache)}_{db_store._safe(name)}"
                client.upload_file(real, db_store.S3_BUCKET, key)
                cache[real] = {"key": key, "name": name}
            return cache[real]

        bundle = {k: snap[k] for k in ("options", "segments", "texts", "media_plan", "asr_words")}
        bundle["audio"] = put(snap["audio"])
        bundle["font"] = put(snap["font"])
        bundle["media"] = [r for r in (put(p) for p in snap["media"]) if r]
        for t in bundle["texts"]:
            t["font_path_specific"] = put(t.get("font_path_specific")) or ""
        o = snap.get("overlays")
        if o:
            bundle["overlays"] = {**o, **{kind: {k: {**v, "path": put(v["path"])} for k, v in o[kind].items()}
                                          for kind in ("main", "extra")}}
        video_key = ""
        if video_path:
            video_key = prefix + "video.mp4"
            client.upload_file(video_path, db_store.S3_BUCKET, video_key)
        with _db() as c:
            c.execute("INSERT INTO admin_videos (id, title, size_bytes, video_key, bundle) VALUES (%s,%s,%s,%s,%s::jsonb)",
                      (vid, filename, os.path.getsize(video_path) if video_path else 0, video_key, json.dumps(bundle, ensure_ascii=False)))
            if run_at:
                c.execute("UPDATE admin_videos SET run_at=%s, status='pending', title=%s WHERE id=%s", (run_at, "⏰ " + filename, vid))
        return True
    except Exception as exc:
        print(f"[LIB] تعذر حفظ الفيديو في المحفظة: {exc}")
        try:
            db_store._delete_prefix(prefix)
        except Exception:
            pass
        return False


def restore(state, bundle):
    """ينزّل ملفات المشروع ويحطها في جلسة الاستوديو الحالية."""
    work = os.path.join(state.temp_dir, "lib_" + uuid.uuid4().hex[:8])
    os.makedirs(work, exist_ok=True)

    def get(ref):
        if not ref:
            return None
        if "local" in ref:
            return ref["local"] if os.path.isfile(ref["local"]) else M.default_font_path()
        dest = os.path.join(work, ref["key"].rsplit("/", 1)[-1])
        if not os.path.isfile(dest):
            db_store._client().download_file(db_store.S3_BUCKET, ref["key"], dest)
        return dest

    audio, font = get(bundle["audio"]), get(bundle["font"])
    media = [get(r) for r in bundle["media"]]
    texts = bundle["texts"]
    for t in texts:
        t["font_path_specific"] = get(t.get("font_path_specific")) or ""
    js = os.path.join(work, "segments.json")
    with open(js, "w", encoding="utf-8") as f:
        json.dump(bundle["segments"], f, ensure_ascii=False)
    # لا نغيّر الجلسة إلا بعد نجاح تنزيل كل الملفات
    state.audio_file_path, state.json_file_path, state.font_file_path = audio, js, font
    state.media_files, state.media_plan = media, bundle["media_plan"]
    state.extra_texts = texts
    state.next_extra_text_id = max(int(t.get("id", 0)) for t in texts) + 1
    state.asr_words, state.asr_segments, state.asr_srt_text = bundle["asr_words"], [], ""
    state.text_overlays, state.ai_orig, state.ai_clips = None, None, set()
    o = bundle.get("overlays")
    if o:
        state.text_overlays = {**o, **{kind: {k: {**v, "path": get(v["path"])} for k, v in o[kind].items()}
                                       for kind in ("main", "extra")}}
    state.project_id = None   # عشان التعديل ما يكتبش فوق مشروع تاني


def _verify(state, video, work):
    """فحصين مستقلين لكل المقاطع؛ أي ملاحظة في أي واحد = غير معتمد."""
    import ai_director
    ref = ai_director.QuranReferenceEngine(M.get_filter_surahs())
    with open(state.json_file_path, encoding="utf-8-sig") as f:
        segs = json.load(f)
    notes = []
    for _ in range(2):
        off = 0
        while off is not None:
            r = ai_director.check_video_frames(video, segs, off, work, ref)
            if not r["ok"]:
                notes.append(r["report"])
            off = r["next"]
    return not notes, "\n".join(notes)[:6000]


async def _run(vid, name, bundle):
    state = M.AppState("sched" + vid[:8])
    try:
        await asyncio.to_thread(restore, state, bundle)
        o = bundle["options"]
        await M.do_generate_video(state, name, o["design"], o["quality"], o["fps"], o["scale_mode"],
                                  o["video_mode"], o["video_clip_duration"], o, True, None)
        if state.generation_status.get("status") != "completed":
            raise RuntimeError(state.generation_status.get("message"))
        video = os.path.join(state.output_dir, name)
        if not os.path.isfile(video):
            video = await asyncio.to_thread(db_store.download_file, state.exports[name], os.path.join(state.temp_dir, "v.mp4"))
        key = f"library/{vid}/video.mp4"
        await asyncio.to_thread(db_store._client().upload_file, video, db_store.S3_BUCKET, key)
        with _db() as c:
            c.execute("UPDATE admin_videos SET video_key=%s, size_bytes=%s WHERE id=%s", (key, os.path.getsize(video), vid))
        ok, report = await asyncio.to_thread(_verify, state, video, state.temp_dir)
        status, title = ("approved", "✅ " + name) if ok else ("held", "⚠️ " + name)
    except Exception as exc:
        status, title, report = "failed", "❌ " + name, str(exc)[:500]
    with _db() as c:
        c.execute("UPDATE admin_videos SET status=%s, title=%s, report=%s WHERE id=%s", (status, title, report, vid))
    state.destroy()


async def scheduler():
    """كل 30 ثانية ينفذ المواعيد اللي جه وقتها (واحد واحد)."""
    first = True
    while True:
        try:
            if db_store.ENABLED:
                with _db() as c:
                    if first:   # مهمة اتقطعت بإعادة تشغيل السيرفر
                        c.execute("UPDATE admin_videos SET status='pending' WHERE status='running'")
                        first = False
                    r = c.execute("UPDATE admin_videos SET status='running' WHERE id=(SELECT id FROM admin_videos "
                                  "WHERE status='pending' AND run_at<=now() ORDER BY run_at LIMIT 1) "
                                  "RETURNING id, title, bundle").fetchone()
                if r:
                    await _run(str(r[0]), r[1].removeprefix("⏰ "), r[2])
        except Exception as exc:
            print(f"[SCHED] {exc}")
        await asyncio.sleep(30)


def install(main):
    global M
    M, app = main, main.app

    def guard(request):
        if not admin.is_admin(request):
            raise HTTPException(404, "Not Found")

    def need_db(request):
        guard(request)
        if not db_store.ENABLED:
            raise HTTPException(503, "التخزين مش مفعّل. المتغيرات الناقصة: " + "، ".join(db_store.missing_vars()))

    def row(vid, cols):
        try:
            vid = str(uuid.UUID(vid))
        except ValueError:
            raise HTTPException(404, "الفيديو مش موجود.")
        with _db() as c:
            r = c.execute(f"SELECT {cols} FROM admin_videos WHERE id=%s", (vid,)).fetchone()
        if not r:
            raise HTTPException(404, "الفيديو مش موجود.")
        return r

    @app.get("/admin/videos", include_in_schema=False)
    def page(request: Request):
        name = "admin_videos.html" if admin.is_admin(request) else "gate.html"
        return FileResponse(os.path.join(M.APP_DIR, name), headers={"Cache-Control": "no-store"})

    @app.get("/admin/videos/list")
    def listing(request: Request):
        need_db(request)
        with _db() as c:
            rows = c.execute("SELECT id, title, size_bytes, created_at, run_at, report FROM admin_videos ORDER BY created_at DESC").fetchall()
        return [{"id": str(r[0]), "title": r[1], "size": r[2], "created": r[3].isoformat(),
                 "run_at": r[4].isoformat() if r[4] else None, "report": r[5]} for r in rows]

    @app.get("/admin/videos/{vid}/file")
    def file(request: Request, vid: str, dl: int = 0):
        need_db(request)
        key, title = row(vid, "video_key, title")
        params = {"Bucket": db_store.S3_BUCKET, "Key": key, "ResponseContentType": "video/mp4"}
        if dl:
            params["ResponseContentDisposition"] = "attachment; filename*=UTF-8''" + db_store._urlquote(title)
        return RedirectResponse(db_store._client().generate_presigned_url("get_object", Params=params, ExpiresIn=3600), 302)

    @app.post("/admin/videos/{vid}/open")
    async def open_in_studio(request: Request, vid: str, state=Depends(main.get_state)):
        need_db(request)
        if state.busy():
            raise HTTPException(409, "فيه مهمة شغالة، استنى لما تخلص.")
        bundle = (await asyncio.to_thread(row, vid, "bundle"))[0]
        try:
            await asyncio.to_thread(restore, state, bundle)
        except Exception as exc:
            raise HTTPException(502, f"تعذر تنزيل ملفات المشروع: {str(exc)[:200]}")
        return {"options": bundle["options"]}

    @app.put("/admin/videos/{vid}")
    def rename(request: Request, vid: str, body: dict = Body(...)):
        need_db(request)
        title = M.clean_filename(str(body.get("title", "")).strip(), "video.mp4")
        if not title.lower().endswith(".mp4"):
            title += ".mp4"
        row(vid, "1")
        with _db() as c:
            c.execute("UPDATE admin_videos SET title=%s WHERE id=%s", (title, vid))
        return {"ok": True}

    @app.delete("/admin/videos/{vid}")
    def delete(request: Request, vid: str):
        need_db(request)
        row(vid, "1")
        db_store._delete_prefix(f"library/{uuid.UUID(vid)}/")
        with _db() as c:
            c.execute("DELETE FROM admin_videos WHERE id=%s", (vid,))
        return {"ok": True}

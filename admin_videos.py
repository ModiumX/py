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


def _db():
    c = db_store._conn()
    c.execute(SCHEMA)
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
                "media": list(state.media_files)}
    except Exception as exc:
        print(f"[LIB] تعذر أخذ لقطة المشروع: {exc}")
        return None


def archive(snap, video_path, filename):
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
        video_key = prefix + "video.mp4"
        client.upload_file(video_path, db_store.S3_BUCKET, video_key)
        with _db() as c:
            c.execute("INSERT INTO admin_videos (id, title, size_bytes, video_key, bundle) VALUES (%s,%s,%s,%s,%s::jsonb)",
                      (vid, filename, os.path.getsize(video_path), video_key, json.dumps(bundle, ensure_ascii=False)))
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
    state.project_id = None   # عشان التعديل ما يكتبش فوق مشروع تاني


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
            rows = c.execute("SELECT id, title, size_bytes, created_at FROM admin_videos ORDER BY created_at DESC").fetchall()
        return [{"id": str(r[0]), "title": r[1], "size": r[2], "created": r[3].isoformat()} for r in rows]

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

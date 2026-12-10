"""استوديو الصوت داخل المونتاج: مسارات /audio/*"""
import os, sys, json, signal, shutil, asyncio, subprocess
from fastapi import APIRouter, Depends, HTTPException, Request, Body
import audio_engine as E

def _avail_mb():
    try:
        mx = open("/sys/fs/cgroup/memory.max").read().strip()
        if mx != "max": return (int(mx) - int(open("/sys/fs/cgroup/memory.current").read())) // 1048576
    except Exception: pass
    return None

def build_router(M):
    r = APIRouter(prefix="/audio")
    def source(st):
        cur = st.audio_file_path
        if cur and cur == getattr(st, "audio_applied", None): return st.audio_original
        return cur
    def status(st): return getattr(st, "audio_status", {"status": "idle"})

    @r.get("/info")
    def info(st=Depends(M.get_state)):
        s = source(st); ok = bool(s and os.path.isfile(s))
        return {"has_audio": ok, "name": os.path.basename(s) if ok else None, "duration": M.get_media_duration(s) if ok else 0,
                "applied": bool(st.audio_file_path and st.audio_file_path == getattr(st, "audio_applied", None)),
                "caps": E.ai_caps(), "defaults": E.DEFAULTS, "job": status(st)}

    async def work(st, job, mode, vip):
        S = st.audio_status
        try:
            async with M.JOB_GATE.slot(vip):
                if "aud" in st.cancel: raise M.JobCancelled()
                jp = job["out"] + ".json"
                with open(jp, "w", encoding="utf-8") as f: json.dump(job, f)
                p = await asyncio.create_subprocess_exec(sys.executable, os.path.join(M.APP_DIR, "audio_engine.py"), jp,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=1 << 20)
                def kill():
                    try: os.killpg(p.pid, signal.SIGKILL) if os.name != "nt" else p.kill()
                    except ProcessLookupError: pass
                result, error = None, None
                try:
                    while True:
                        if "aud" in st.cancel: raise M.JobCancelled()
                        try: line = await asyncio.wait_for(p.stdout.readline(), 1)
                        except asyncio.TimeoutError: continue
                        if not line: break
                        t = line.decode("utf-8", "replace").strip()
                        if t.startswith("@@OK"): result = json.loads(t[4:])
                        elif t.startswith("@@ERR"): error = t[5:]
                        elif t.startswith("@@"):
                            pct, _, msg = t[2:].partition("|"); S.update(progress=int(pct), message=msg)
                    await p.wait()
                finally:
                    if p.returncode is None: kill()
                if result is None: raise RuntimeError(error or "توقفت المعالجة (غالبًا الرام لا تكفي)")
            if mode == "apply":
                if source(st) != job["src"]: raise RuntimeError("تغيّر ملف الصوت أثناء المعالجة، أعد المحاولة")
                st.audio_original, st.audio_applied = job["src"], job["out"]; st.audio_file_path = job["out"]
            st.audio_result = job["out"]
            S.update(status="completed", progress=100, message="تم", **result)
        except M.JobCancelled: S.update(status="failed", message="تم الإيقاف")
        except Exception as e: S.update(status="failed", message=str(e))

    @r.post("/render")
    async def render(request: Request, body: dict = Body(...), st=Depends(M.get_state)):
        src = source(st)
        if not src or not os.path.isfile(src): raise HTTPException(400, "ارفع ملف الصوت أولًا")
        if st.busy(): raise HTTPException(409, "انتظر انتهاء العملية الحالية")
        mode = body.get("mode"); fmt = body.get("fmt", "mp3")
        if mode not in ("preview", "apply", "export") or fmt not in ("mp3", "wav"): raise HTTPException(400, "طلب غير صحيح")
        try:
            params = {k: float(v) for k, v in dict(body.get("params") or {}).items() if k in E.DEFAULTS}
            start = max(0.0, float(body.get("start") or 0))
        except (TypeError, ValueError): raise HTTPException(400, "قيم غير صحيحة")
        dur = await asyncio.to_thread(M.get_media_duration, src)
        vip = M.read_vip(request) is not None
        if mode != "preview" and not vip and dur > M.VG_FREE_MAX_SECONDS:
            raise HTTPException(413, f"الحد للحساب العادي {M.VG_FREE_MAX_SECONDS // 60} دقائق")
        need = int(os.getenv("AUDIO_AI_MIN_MB", "1500")); free = _avail_mb()
        if params.get("ai_vocals") and free is not None and free < need:
            raise HTTPException(507, f"فصل الصوت بالذكاء الاصطناعي يحتاج {need}MB رام فارغة، والمتاح {free}MB. كبّر خطة السيرفر.")
        ext = {"preview": "mp3", "apply": "m4a", "export": fmt}[mode]
        name = {"preview": "معاينة", "apply": "محسن", "export": "ماستر"}[mode]
        job = {"src": src, "out": os.path.join(st.temp_dir, f"{name}_{os.urandom(3).hex()}.{ext}"), "params": params}
        if mode == "preview": job.update(start=min(start, max(0, dur - 30)), duration=30)
        st.cancel.discard("aud")
        st.audio_status = {"status": "processing", "progress": 0, "message": "في الانتظار"}
        st.audio_task = asyncio.create_task(work(st, job, mode, vip))
        return {"ok": True, "start": job.get("start", 0)}

    @r.get("/status")
    def get_status(st=Depends(M.get_state)): return status(st)

    @r.post("/cancel")
    def cancel(st=Depends(M.get_state)):
        if status(st).get("status") == "processing": st.cancel.add("aud")
        return {"ok": True}

    @r.post("/revert")
    def revert(st=Depends(M.get_state)):
        if st.busy(): raise HTTPException(409, "انتظر انتهاء العملية الحالية")
        if st.audio_file_path and st.audio_file_path == getattr(st, "audio_applied", None):
            st.audio_file_path = st.audio_original; st.audio_applied = None
        return {"ok": True}

    @r.get("/file/{which}")
    def file(which: str, request: Request, st=Depends(M.get_state)):
        path = source(st) if which == "original" else getattr(st, "audio_result", None)
        if not path or not os.path.isfile(path): raise HTTPException(404, "الملف غير موجود")
        return M._range_file_response(request, path, M.mimetypes.guess_type(path)[0] or "audio/mpeg")
    return r

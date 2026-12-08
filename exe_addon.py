"""إضافة: زر في الاستوديو ينزّل حزمة تبني تطبيق Windows (exe). تعمل فقط لو ضبطت EXE_KEY."""
import os
import secrets
import tempfile
import zipfile

EXTS = {".py", ".html", ".js", ".css", ".json", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".ico",
        ".ttf", ".otf", ".woff", ".woff2", ".zip", ".xml", ".csv", ".db", ".sqlite"}
SKIP_DIRS = {"data", "models", "venv", "__pycache__", "sessions"}
SECRET_WORDS = ("cookie", "secret", "credit", "password", "token", ".env")

LAUNCHER = r'''import ctypes, os, shutil, sys, threading, webbrowser

base = os.path.dirname(sys.executable)


class Mem(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in
                ("total", "avail", "a", "b", "c", "d", "e")]


mem = Mem()
mem.length = ctypes.sizeof(mem)
ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
ram = mem.total / 1024 ** 3
cores = os.cpu_count() or 2

home = os.path.join(os.environ.get("LOCALAPPDATA", base), "QuranStudio")
models = os.path.join(home, "models")
bundled = os.path.join(base, "models")
if os.path.isdir(bundled) and not os.path.isfile(os.path.join(models, "quran-base", "model.bin")):
    shutil.copytree(bundled, models, dirs_exist_ok=True)   # مرة واحدة فقط

names = "quran-base,small,base"
if ram >= 7:
    names += ",medium"
if ram >= 11:
    names += ",large-v3-turbo,large-v3"
threads = str(max(1, cores - 1))
os.environ.update({
    "DATA_DIR": os.path.join(home, "data"), "MODELS_DIR": models, "ASR_MODELS": names,
    "ASR_CPU_THREADS": threads, "FFMPEG_THREADS": threads,
    "FFMPEG_PRESET": "medium" if cores >= 8 else "veryfast",
    "MAX_CONCURRENT_JOBS": "1", "MAX_UPLOAD_MB": "2000", "VIP_MAX_UPLOAD_MB": "4000",
    "VIP_USERS": "owner:owner",
    "QCF2_FONTS_DIR": os.path.join(base, "_internal", "qcf2"),
})
os.environ["PATH"] = os.path.join(base, "bin") + os.pathsep + os.environ.get("PATH", "")
print(f"CPU: {cores} | RAM: {ram:.1f} GB")
print("http://127.0.0.1:8010/studio  (keep this window open)")

import uvicorn
import main

threading.Timer(2, lambda: webbrowser.open("http://127.0.0.1:8010/studio")).start()
uvicorn.run(main.app, host="127.0.0.1", port=8010)
'''

BUILD = r'''@echo off
setlocal
cd /d "%~dp0"
set "UV_PYTHON_INSTALL_DIR=%~dp0tools\python"
set "UV_CACHE_DIR=%~dp0tools\cache"
mkdir tools 2>nul
echo [1/5] Downloading tools (skipped if already downloaded)...
call :get uv tools\uv.zip https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip || goto fail
call :get deno tools\deno.zip https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip || goto fail
call :get ffmpeg tools\ffmpeg.zip https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip || goto fail
if exist tools\uv.exe goto uv_ok
tar -xf tools\uv.zip -C tools || goto fail
:uv_ok
if exist tools\deno.exe goto deno_ok
tar -xf tools\deno.zip -C tools || goto fail
:deno_ok
set "HAVEFF="
for /d %%d in (tools\ffmpeg-*) do if exist "%%d\bin\ffmpeg.exe" set "HAVEFF=1"
if defined HAVEFF goto ff_ok
tar -xf tools\ffmpeg.zip -C tools || goto fail
:ff_ok
echo [2/5] Preparing Python...
if exist tools\venv\Scripts\python.exe goto venv_ok
tools\uv.exe venv --python 3.12 tools\venv || goto fail
:venv_ok
echo [3/5] Installing libraries (already-installed ones are skipped, nothing re-downloaded)...
tools\uv.exe pip install --python tools\venv\Scripts\python.exe pyinstaller fastapi uvicorn python-multipart requests pillow numpy arabic-reshaper python-bidi faster-whisper "yt-dlp[default]" fonttools || goto fail
if exist app\requirements.txt tools\uv.exe pip install --python tools\venv\Scripts\python.exe -r app\requirements.txt || goto fail
echo [4/5] Building exe...
set "HIDDEN="
for %%f in (app\*.py) do call set "HIDDEN=%%HIDDEN%% --hidden-import %%~nf"
tools\venv\Scripts\pyinstaller.exe --noconfirm --onedir --name QuranStudio --paths app %HIDDEN% --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime --collect-all tokenizers --collect-all uvicorn --collect-all yt_dlp --collect-all yt_dlp_ejs --collect-all python_multipart --collect-all arabic_reshaper --collect-all bidi launcher.py || goto fail
echo [5/5] Copying files...
set "OUT=dist\QuranStudio"
xcopy /e /i /y app "%OUT%\_internal" >nul || goto fail
if exist models xcopy /e /i /y models "%OUT%\models" >nul
mkdir "%OUT%\bin" 2>nul
copy /y tools\deno.exe "%OUT%\bin" >nul
for /d %%d in (tools\ffmpeg-*) do copy /y "%%d\bin\ff*.exe" "%OUT%\bin" >nul
echo.
echo DONE: %~dp0dist\QuranStudio\QuranStudio.exe
explorer "%OUT%"
pause
exit /b 0
:fail
echo.
echo FAILED. Take a screenshot of this window.
pause
exit /b 1

:get
rem %1 = name, %2 = file, %3 = url. Skips if file already exists; downloads to .part first so a half download is never kept.
if exist "%~2" goto get_skip
echo   downloading %~1 ...
curl -fL -o "%~2.part" "%~3" || exit /b 1
move /y "%~2.part" "%~2" >nul || exit /b 1
exit /b 0
:get_skip
echo   [skip] %~1 already downloaded
exit /b 0
'''


def build_zip(app_dir: str, out_path: str) -> None:
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(app_dir):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            for f in files:
                low = f.lower()
                if (os.path.splitext(low)[1] in EXTS and not low.startswith(".")
                        and f != "exe_addon.py" and not any(w in low for w in SECRET_WORDS)):
                    full = os.path.join(root, f)
                    z.write(full, os.path.join("app", os.path.relpath(full, app_dir)))
        # موديل القرآن المحوّل على السيرفر (إن وُجد)
        model = os.path.join(os.getenv("MODELS_DIR", "/opt/models"), "quran-base")
        if os.path.isdir(model):
            for f in os.listdir(model):
                full = os.path.join(model, f)
                if os.path.isfile(full):
                    z.write(full, f"models/quran-base/{f}")
        z.writestr("launcher.py", LAUNCHER)
        z.writestr("BUILD_EXE.bat", BUILD.replace("\n", "\r\n"))


BUTTON = """<form method="post" action="/exe/download" style="position:fixed;left:10px;bottom:calc(env(safe-area-inset-bottom,0px) + 10px);z-index:9999"
 onsubmit="var k=prompt('مفتاح المالك');if(!k)return false;this.k.value=k;window.__vgNoReset=true;setTimeout(function(){window.__vgNoReset=false},5000)">
<input type="hidden" name="k"><button style="padding:10px 14px;border-radius:10px;border:0;background:#1f7a4d;color:#fff">💻 تحويل لتطبيق EXE</button></form>"""


def setup(app, app_dir: str) -> None:
    key = os.getenv("EXE_KEY", "").strip()
    if not key:
        print("[EXE] الزر مخفي: متغير EXE_KEY غير مضبوط")
        return
    print("[EXE] الزر مفعّل في صفحة الاستوديو")
    from fastapi import Form, HTTPException
    from fastapi.responses import FileResponse, HTMLResponse
    from starlette.background import BackgroundTask

    @app.post("/exe/download")
    def exe_download(k: str = Form(...)):
        if not secrets.compare_digest(k.encode(), key.encode()):
            raise HTTPException(status_code=403, detail="المفتاح غير صحيح")
        fd, path = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        build_zip(app_dir, path)
        return FileResponse(path, filename="QuranStudio_builder.zip", media_type="application/zip",
                            background=BackgroundTask(os.remove, path))

    @app.middleware("http")
    async def add_button(request, call_next):
        response = await call_next(request)
        if request.url.path not in ("/", "/studio") or response.status_code != 200:
            return response
        body = b"".join([c async for c in response.body_iterator]).decode("utf-8")
        i = body.rfind("</body>")
        if i >= 0 and 'id="genStartBtn"' in body:   # صفحة الاستوديو فقط (ليست صفحة الموبايل)
            body = body[:i] + BUTTON + body[i:]
        headers = {k_: v for k_, v in response.headers.items() if k_.lower() not in ("content-length", "content-type", "set-cookie")}
        new = HTMLResponse(body, headers=headers)
        for name, value in response.raw_headers:     # الحفاظ على كل الكوكيز
            if name == b"set-cookie" and (name, value) not in new.raw_headers:
                new.raw_headers.append((name, value))
        return new

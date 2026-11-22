# app.py
import os
import json
import subprocess
import requests
import tempfile
import math
import shutil
import asyncio
import sys
import mimetypes
import re
import time
import secrets
import base64
import uuid
import glob
from contextlib import asynccontextmanager
from typing import List, Optional, Dict, Any, Literal

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks, Query, Depends, Request, Body
from fastapi.responses import JSONResponse, FileResponse, PlainTextResponse, StreamingResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
import transcript_filter
import asr

from PIL import Image, ImageDraw, ImageFont
import arabic_reshaper
from bidi.algorithm import get_display

# ===========================================================================
# إعدادات الخادم (كلها من متغيرات البيئة حتى لا تحتاج تعديل الكود على السيرفر)
# ===========================================================================
def _env_int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default

DATA_DIR = os.path.abspath(os.getenv("DATA_DIR", os.path.join(APP_DIR, "data")))
SESSIONS_DIR = os.path.join(DATA_DIR, "sessions")
APP_USER = os.getenv("APP_USER", "admin")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")               # فارغ = بدون حماية (لا تفعل ذلك على سيرفر عام!)
MAX_UPLOAD_BYTES = _env_int("MAX_UPLOAD_MB", 500) * 1024 * 1024
MAX_CONCURRENT_JOBS = max(1, _env_int("MAX_CONCURRENT_JOBS", 1))   # عدد الفيديوهات التي تُولَّد في نفس الوقت
SESSION_TTL_SECONDS = _env_int("SESSION_TTL_HOURS", 6) * 3600      # حذف الجلسات الخاملة وملفاتها
MAX_SESSIONS = _env_int("MAX_SESSIONS", 50)
FFMPEG_PRESET = os.getenv("FFMPEG_PRESET", "veryfast")
FFMPEG_THREADS = _env_int("FFMPEG_THREADS", 0)             # 0 = تلقائي
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0") == "1"
MAX_ASR_MINUTES = _env_int("MAX_ASR_MINUTES", 20)          # أقصى طول صوت للتفريغ التلقائي
ASR_CPU_THREADS = _env_int("ASR_CPU_THREADS", 0)           # 0 = تلقائي
MODELS_DIR = os.path.abspath(os.getenv("MODELS_DIR", os.path.join(DATA_DIR, "models")))
SESSION_COOKIE = "vg_session"
_SID_RE = re.compile(r"^[0-9a-f]{32}$")

JOB_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_JOBS)
SESSIONS: Dict[str, "AppState"] = {}


def clean_filename(name: Optional[str], default: str = "file") -> str:
    """اسم ملف آمن: يمنع المسارات (../) والحروف الخطرة ويبقي العربية."""
    name = (name or "").replace("\\", "/")
    name = os.path.basename(name).strip().strip(".")
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name)
    return name[:150] or default


async def save_upload(file: UploadFile, dest: str, max_bytes: int = None) -> int:
    """حفظ الملف المرفوع على دفعات مع حد أقصى للحجم دون تجميد الخادم."""
    max_bytes = max_bytes or MAX_UPLOAD_BYTES
    size = 0
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail=f"الملف أكبر من الحد المسموح ({max_bytes // (1024*1024)}MB).")
                out.write(chunk)
    except HTTPException:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise
    return size


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # تنظيف أي بقايا من تشغيل سابق، ثم تشغيل منظف الجلسات الخاملة.
    shutil.rmtree(SESSIONS_DIR, ignore_errors=True)
    os.makedirs(SESSIONS_DIR, exist_ok=True)
    if not APP_PASSWORD:
        print("⚠️  تحذير: APP_PASSWORD غير مضبوط — الأداة مفتوحة لأي شخص يصل للرابط!")

    async def purge_loop():
        while True:
            await asyncio.sleep(600)
            now = time.time()
            for sid, st in list(SESSIONS.items()):
                busy = st.busy()
                if not busy and now - st.last_seen > SESSION_TTL_SECONDS:
                    SESSIONS.pop(sid, None)
                    await asyncio.to_thread(st.destroy)

    task = asyncio.create_task(purge_loop())
    try:
        yield
    finally:
        task.cancel()


# --- تهيئة FastAPI ---
app = FastAPI(
    title="Video Generation API",
    description="API لتحويل الوظائف الرسومية لمشروع توليد الفيديو.",
    version="2.0.0-server",
    lifespan=lifespan,
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
)

# الواجهة تُخدَّم من نفس الخادم (same-origin) فلا حاجة لـ CORS.
# لو أردت واجهة على دومين آخر: ALLOWED_ORIGINS=https://a.com,https://b.com
_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.middleware("http")
async def auth_and_session(request: Request, call_next):
    """1) حماية بكلمة مرور (Basic Auth)  2) تعريف كل زائر بجلسة مستقلة عبر كوكي."""
    if APP_PASSWORD and request.url.path != "/health":
        ok = False
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                ok = secrets.compare_digest(user, APP_USER) and secrets.compare_digest(pwd, APP_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return PlainTextResponse("Unauthorized", status_code=401,
                                     headers={"WWW-Authenticate": 'Basic realm="Video Generator", charset="UTF-8"'})

    sid = request.cookies.get(SESSION_COOKIE, "")
    is_new = not _SID_RE.match(sid)
    if is_new:
        sid = uuid.uuid4().hex
    request.state.sid = sid

    response = await call_next(request)

    if is_new:
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", secure=secure,
                            max_age=SESSION_TTL_SECONDS)
    return response


# --- حالة كل مستخدم (جلسة مستقلة بدل المتغيرات العامة المشتركة) ---
class AppState:
    def __init__(self, sid: str):
        self.sid = sid
        self.last_seen = time.time()
        self.root = os.path.join(SESSIONS_DIR, sid)
        self.temp_dir = os.path.join(self.root, "temp")
        self.pexels_temp_dir = os.path.join(self.root, "pexels")
        self.output_dir = os.path.join(self.root, "videos")
        self.json_file_path: Optional[str] = None
        self.audio_file_path: Optional[str] = None
        self.font_file_path: Optional[str] = None
        self.media_files: List[str] = []
        self.extra_texts: List[Dict[str, Any]] = []
        self.next_extra_text_id: int = 1
        self.pexels_api_key: str = os.getenv("PEXELS_API_KEY", "").strip()
        self.initialize_main_text()
        for d in (self.temp_dir, self.pexels_temp_dir, self.output_dir):
            os.makedirs(d, exist_ok=True)
        # --- حالة التفريغ التلقائي (Whisper) ---
        self.asr_status: Dict[str, Any] = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
        self.asr_words: List[Dict[str, Any]] = []
        self.asr_segments: List[Dict[str, Any]] = []
        self.asr_srt_text: str = ""
        # --- نظام تتبع حالة المهمة ---
        self.generation_status: Dict[str, Any] = {
            "status": "idle",  # idle, processing, completed, failed
            "message": "No task running.",
            "filename": None
        }

    def destroy(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def busy(self) -> bool:
        return (self.generation_status.get("status") == "processing"
                or self.asr_status.get("status") == "processing")

    def initialize_main_text(self):
        """تهيئة النص الرئيسي كأول عنصر في قائمة النصوص."""
        if not self.extra_texts or self.extra_texts[0].get('id') != 0:
            main_text_config = {
                "id": 0,
                "text": "النص الرئيسي (سيأتي من JSON)",
                "is_main": True,
                "x_ratio": 0.5,
                "y_ratio": 0.9,
                "font_size": 40,
                "outline_size": 3,
                "text_hex": "#FFFFFF",
                "outline_hex": "#000000",
                "font_path_specific": ""
            }
            self.extra_texts.insert(0, main_text_config)


def get_state(request: Request) -> AppState:
    """يرجع حالة المستخدم الحالي (تُنشأ عند أول طلب)."""
    sid = request.state.sid
    st = SESSIONS.get(sid)
    if st is None:
        if len(SESSIONS) >= MAX_SESSIONS:
            # أخلِ أقدم جلسة خاملة، وإلا ارفض.
            idle = sorted((s for s in SESSIONS.values() if not s.busy()),
                          key=lambda s: s.last_seen)
            if not idle:
                raise HTTPException(status_code=503, detail="الخادم مشغول حالياً. حاول بعد قليل.")
            SESSIONS.pop(idle[0].sid, None)
            idle[0].destroy()
        st = AppState(sid)
        SESSIONS[sid] = st
    st.last_seen = time.time()
    return st

# ملف المرجع ثابت، ويوضع بجوار ملف تشغيل لوحة الفيديو.
FILTER_REFERENCE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ARQURAN.TXT")
_filter_surahs_cache = None


def get_filter_surahs():
    """تحميل السور من ملف المرجع مرة واحدة لاستخدامها في واجهة الفلترة."""
    global _filter_surahs_cache
    if not os.path.isfile(FILTER_REFERENCE_PATH):
        raise HTTPException(
            status_code=503,
            detail="ملف المرجع ARQURAN.TXT غير موجود. ضع الملف بجوار ملف المنتاج_مصحح.py ثم أعد تشغيل اللوحة."
        )
    try:
        if _filter_surahs_cache is None:
            _filter_surahs_cache = transcript_filter.load_surahs(FILTER_REFERENCE_PATH)
        return _filter_surahs_cache
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"تعذر قراءة ملف ARQURAN.TXT: {exc}")


@app.get("/", include_in_schema=False)
async def home():
    """عرض واجهة التحكم من نفس خادم FastAPI."""
    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    if not os.path.isfile(html_path):
        raise HTTPException(status_code=404, detail="ملف index.html غير موجود بجوار ملف Python.")
    return FileResponse(
        html_path,
        media_type="text/html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/version", tags=["6. Status & Cleanup"])
async def app_version():
    return {"version": "Composition Studio V2 (server)", "interface": "tabbed-composition"}


@app.get("/health", tags=["6. Status & Cleanup"])
async def health_check():
    """فحص سريع للتأكد من أن الخادم يعمل."""
    return {"status": "ok", "message": "Video Generator API is running."}

# --- نماذج Pydantic للتحقق من صحة المدخلات ---
class TextSettingsUpdate(BaseModel):
    font_size: int = Field(..., gt=0, description="حجم الخط (يجب أن يكون أكبر من 0)")
    outline_size: int = Field(..., ge=0, description="سمك الحواف (0 أو أكبر)")
    text_hex: str = Field(..., pattern=r'^#[0-9a-fA-F]{6}$', description="لون النص بصيغة HEX (e.g., #FFFFFF)")
    outline_hex: str = Field(..., pattern=r'^#[0-9a-fA-F]{6}$', description="لون الحواف بصيغة HEX (e.g., #000000)")

class TextPositionUpdate(BaseModel):
    x_ratio: float = Field(..., ge=0, le=1, description="الموقع الأفقي النسبي (بين 0.0 و 1.0)")
    y_ratio: float = Field(..., ge=0, le=1, description="الموقع العمودي النسبي (بين 0.0 و 1.0)")

class NewText(BaseModel):
    text: str = Field(..., min_length=1, description="النص المراد إضافته")

# --- دوال مساعدة (منطق العمل الأصلي) ---
def get_media_duration(media_file: str) -> float:
    """الحصول على مدة ملف وسائط (صوت أو فيديو) باستخدام ffprobe."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", media_file],
            capture_output=True, text=True, check=True, encoding='utf-8'
        )
        return float(result.stdout.strip())
    except FileNotFoundError:
        print("Error: ffprobe command not found. Make sure FFmpeg is installed and in your system's PATH.")
        raise
    except subprocess.CalledProcessError as e:
        print(f"ffprobe error getting duration for {media_file}: {e.stderr.strip()}")
        return 0.0
    except ValueError as e:
        print(f"Could not parse duration from ffprobe output for {media_file}: {e}")
        return 0.0

# ---------------------------------------------------------------------------
# رسم النص العربي داخل الفيديو
# المحرك الأفضل: RAQM في Pillow (تشكيل الخط نفسه كالمتصفح: حركات + وصل صحيح).
# البديل عند غيابه: arabic_reshaper + bidi مع إصلاح الحروف المنفصلة الناقصة في الخط
# وإبقاء الحركات ووضعها بعد حروفها.
# ---------------------------------------------------------------------------
import re as _re
import unicodedata as _unicodedata

_MARKS_RE = _re.compile(r"([\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u08D3-\u08FF]+)(\S)")
_PRESENTATION_RANGES = ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
_glyph_cache = {}
_reshaper_cache = {}
_engine_reported = False


def _is_presentation_form(ch):
    code = ord(ch)
    return any(a <= code <= b for a, b in _PRESENTATION_RANGES)


def _uses_raqm(font):
    layout = getattr(ImageFont, "Layout", None)
    raqm_value = getattr(layout, "RAQM", getattr(ImageFont, "LAYOUT_RAQM", None))
    return raqm_value is not None and getattr(font, "layout_engine", None) == raqm_value


def _has_glyph(font, ch):
    key = (getattr(font, "path", None), ch)
    if key in _glyph_cache:
        return _glyph_cache[key]
    try:
        mask = font.getmask(ch)
        has = mask.getbbox() is not None
        if has:
            notdef = font.getmask("\uFFFF")
            has = not (mask.size == notdef.size and mask.tobytes() == notdef.tobytes())
    except Exception:
        has = True
    _glyph_cache[key] = has
    return has


def _get_reshaper(ligatures):
    if ligatures not in _reshaper_cache:
        config = {
            "delete_harakat": False,                 # الافتراضي يحذف التشكيل!
            "support_ligatures": ligatures,
            "use_unshaped_instead_of_isolated": True,  # كثير من الخطوط تفتقد الأشكال المنفصلة
        }
        try:
            _reshaper_cache[ligatures] = arabic_reshaper.ArabicReshaper(configuration=config)
        except Exception:
            _reshaper_cache[ligatures] = None
    return _reshaper_cache[ligatures]


def _shape_basic(line, font):
    """تشكيل بديل لا يحتاج RAQM: يعيد سطرًا مرتبًا بصريًا جاهزًا للرسم."""
    vis = line
    for ligatures in (True, False):
        reshaper = _get_reshaper(ligatures)
        shaped = reshaper.reshape(line) if reshaper else arabic_reshaper.reshape(line)
        vis = get_display(shaped)
        # الترتيب البصري يضع الحركة قبل حرفها؛ نعيدها بعد الحرف ليرسمها الخط فوقه/تحته.
        vis = _MARKS_RE.sub(lambda m: m.group(2) + m.group(1)[::-1], vis)
        unresolved = [
            c for c in vis
            if _is_presentation_form(c) and not _has_glyph(font, c)
            and len(_unicodedata.normalize("NFKC", c)) > 1
        ]
        if not unresolved:
            break  # وإلا نعيد المحاولة بدون الحروف المركبة (ligatures)
    out = []
    for ch in vis:
        if _is_presentation_form(ch) and not _has_glyph(font, ch):
            base = _unicodedata.normalize("NFKC", ch)
            if len(base) == 1 and _has_glyph(font, base):
                ch = base  # الحرف الأساسي بدل الشكل الناقص في الخط
        out.append(ch)
    return "".join(out)


def _wrap_words(text, max_width, shape, measure):
    words = text.split()
    lines, current = [], []
    for word in words:
        trial = " ".join(current + [word])
        if current and measure(shape(trial)) > max_width:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return lines or [text]


def create_text_image(text, output_path, width, height, font_size_value, outline_size_value, text_hex, outline_hex, x_ratio, y_ratio, font_path_to_use):
    global _engine_reported
    if not font_path_to_use or not os.path.exists(font_path_to_use):
        raise FileNotFoundError(f"Font file not selected or does not exist: {font_path_to_use}")

    try:
        font = ImageFont.truetype(font_path_to_use, font_size_value)
    except IOError:
        raise IOError(f"Failed to load font file: {font_path_to_use}")

    raqm = _uses_raqm(font)
    if not _engine_reported:
        _engine_reported = True
        print("[النص] محرك الرسم: " + ("RAQM (تشكيل كامل مثل المتصفح)" if raqm else
              "BASIC + arabic_reshaper (بديل؛ لأفضل تشكيل ثبّت libraqm/fribidi)"))

    # التأكد من أن المجلد موجود قبل الحفظ
    output_dir = os.path.dirname(output_path)
    os.makedirs(output_dir, exist_ok=True)

    text_kwargs = {"direction": "rtl", "language": "ar"} if raqm else {}
    if raqm:
        shape = lambda line: line
        measure = lambda line: font.getlength(line, **text_kwargs)
    else:
        shape = lambda line: _shape_basic(line, font)
        measure = lambda line: font.getlength(line)

    # التفاف الأسطر الطويلة كما في المعاينة (أقصى عرض 94%) بدل أن يخرج النص من الفيديو.
    lines = _wrap_words(text, int(width * 0.94), shape, measure)
    line_height = int(font_size_value * 1.28)
    x = int(x_ratio * width)
    y = int(y_ratio * height)
    first_y = y - (line_height * (len(lines) - 1)) / 2

    img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    for index, line in enumerate(lines):
        display_text = shape(line)
        line_y = first_y + index * line_height
        for dx in range(-outline_size_value, outline_size_value + 1):
            for dy in range(-outline_size_value, outline_size_value + 1):
                if dx != 0 or dy != 0:
                    draw.text((x + dx, line_y + dy), display_text, font=font, fill=outline_hex, anchor="mm", **text_kwargs)
        draw.text((x, line_y), display_text, font=font, fill=text_hex, anchor="mm", **text_kwargs)
    img.save(output_path)


def missing_required_files(state) -> List[str]:
    """أسماء الملفات الناقصة لتوليد الفيديو (بالعربية) لتظهر للمستخدم بدقة."""
    out = []
    if not state.audio_file_path or not os.path.isfile(state.audio_file_path):
        out.append("ملف الصوت")
    if not state.json_file_path or not os.path.isfile(state.json_file_path):
        out.append("ملف JSON (النصوص والتوقيت)")
    if not state.media_files:
        out.append("خلفيات (صور أو فيديوهات)")
    if not state.font_file_path or not os.path.isfile(state.font_file_path):
        out.append("الخط الافتراضي (TTF/OTF)")
    return out


# ---------------------------------------------------------------------------
# تأثيرات الظهور (النصوص + الصور)
# ---------------------------------------------------------------------------
TEXT_EFFECTS = {"none", "fade", "slide_up", "slide_down", "slide_left", "slide_right"}
IMAGE_EFFECTS = {"none", "zoom_in", "zoom_out", "pan_left", "pan_right"}


def build_text_fx(effect: str, d: float, start: float, dur: float, w: int, h: int):
    """يرجع (فلاتر الإدخال, تعبير x, تعبير y) لتأثير ظهور/اختفاء نص مقطع.
    الإدخال يُقرأ بـ -itsoffset=start لذا زمنه المطلق = زمن الفيديو."""
    d = max(0.05, min(float(d), dur / 2.5))
    vf = (f"format=rgba,fade=t=in:st={start:.3f}:d={d:.3f}:alpha=1,"
          f"fade=t=out:st={start + dur - d:.3f}:d={d:.3f}:alpha=1")
    ease = f"pow(1-min(1,max(0,(t-{start:.3f})/{d:.3f})),2)"
    x, y = "0", "0"
    if effect == "slide_up":
        y = f"{h * 0.06:.1f}*{ease}"
    elif effect == "slide_down":
        y = f"-{h * 0.06:.1f}*{ease}"
    elif effect == "slide_left":
        x = f"{w * 0.08:.1f}*{ease}"
    elif effect == "slide_right":
        x = f"-{w * 0.08:.1f}*{ease}"
    return vf, x, y


def build_image_fx_chain(idx: int, label: str, b0: float, length: float, w: int, h: int, fps: int,
                         scale_filter: str, effect: str, fade: bool, d: float = 0.5, fade_out: bool = True) -> str:
    """سلسلة فلاتر لخلفية صورة: تحجيم + (Ken Burns) + (ظهور/اختفاء تدريجي). المدخل بـ -itsoffset=b0."""
    n = max(2, int(round(length * fps)))
    parts = [f"[{idx}:v]{scale_filter}"]
    if effect in IMAGE_EFFECTS and effect != "none":
        k = 2 if w <= 1920 else 1.25
        cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
        if effect == "zoom_in":
            z, x, y = f"1+0.15*on/{n}", cx, cy
        elif effect == "zoom_out":
            z, x, y = f"1.15-0.15*on/{n}", cx, cy
        elif effect == "pan_left":
            z, x, y = "1.12", f"(iw-iw/zoom)*on/{n}", cy
        else:  # pan_right
            z, x, y = "1.12", f"(iw-iw/zoom)*(1-on/{n})", cy
        parts.append(f"scale=trunc(iw*{k}/2)*2:trunc(ih*{k}/2)*2")
        parts.append(f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={w}x{h}:fps={fps}")
        parts.append(f"setpts=PTS-STARTPTS+{b0:.3f}/TB")
    if fade:
        d = max(0.05, min(d, length / 2.5))
        parts.append("format=yuva420p")
        parts.append(f"fade=t=in:st={b0:.3f}:d={d:.3f}:alpha=1")
        if fade_out:
            parts.append(f"fade=t=out:st={b0 + length - d:.3f}:d={d:.3f}:alpha=1")
    else:
        parts.append("format=yuv420p")
    return ",".join(parts) + f"[{label}]"


async def _do_generate_video_impl(state: "AppState", output_filename: str, design: str, quality: str, fps: int, scale_mode: str, video_mode: str, video_clip_duration: int, fx: Optional[Dict[str, Any]] = None):
    """الدالة الفعلية لتوليد الفيديو، تعمل في الخلفية."""
    _missing = missing_required_files(state)
    if _missing:
        state.generation_status = {"status": "failed", "message": "ملفات ناقصة: " + "، ".join(_missing) + ". ارفعها أولًا ثم أعد المحاولة.", "filename": output_filename}
        return
    fx = fx or {}
    text_effect = fx.get("text_effect", "none") if fx.get("text_effect") in TEXT_EFFECTS else "none"
    try:
        tfx_dur = max(0.1, min(2.0, float(fx.get("text_effect_dur", 0.4))))
    except (TypeError, ValueError):
        tfx_dur = 0.4
    image_effect = fx.get("image_effect", "none") if fx.get("image_effect") in IMAGE_EFFECTS else "none"
    image_fade = bool(fx.get("image_fade", False))

    state.generation_status = {"status": "processing", "message": "Reading input files...", "filename": output_filename}
    try:
        with open(state.json_file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        state.generation_status = {"status": "failed", "message": f"Error reading JSON file: {e}", "filename": output_filename}
        return

    state.generation_status = {"status": "processing", "message": "Calculating video dimensions and duration...", "filename": output_filename}
    resolutions = {"SD": (640, 480), "HD": (1280, 720), "FullHD": (1920, 1080), "2K": (2560, 1440), "4K": (3840, 2160)}
    base_width, base_height = resolutions.get(quality, (1920, 1080))
    
    width, height = (max(base_width, base_height), min(base_width, base_height)) if design == "يوتيوب" else (min(base_width, base_height), max(base_width, base_height))
    
    try:
        audio_duration = await asyncio.to_thread(get_media_duration, state.audio_file_path)
        if audio_duration == 0:
            # الخطأ يحدث هنا، لذا نضع رسالة واضحة
            state.generation_status = {"status": "failed", "message": "Could not determine audio duration. The audio file might be corrupt or unsupported.", "filename": output_filename}
            return
    except FileNotFoundError:
        state.generation_status = {"status": "failed", "message": "FFprobe not found. Make sure FFmpeg is installed and in your system's PATH.", "filename": output_filename}
        return
    
    # Normalize segment timestamps before using them in FFmpeg filters.
    # Some transcript JSON files contain null/missing segment end times.
    # Infer those from the next valid start (or audio duration for the last segment)
    # so a None value cannot crash generation.
    if not isinstance(data, list):
        state.generation_status = {"status": "failed", "message": "ملف JSON يجب أن يحتوي على قائمة مقاطع.", "filename": output_filename}
        return

    normalized_data = []
    previous_end = 0.0
    for idx, segment in enumerate(data):
        if not isinstance(segment, dict):
            continue
        try:
            start = float(segment.get("start"))
            if not math.isfinite(start):
                start = previous_end
        except (TypeError, ValueError):
            start = previous_end
        start = max(0.0, min(start, audio_duration))

        end_value = segment.get("end")
        try:
            end = float(end_value)
            if not math.isfinite(end):
                raise ValueError("invalid end")
        except (TypeError, ValueError):
            end = None
            # Use the next segment's start when valid, otherwise audio duration.
            for next_segment in data[idx + 1:]:
                if isinstance(next_segment, dict):
                    try:
                        candidate = float(next_segment.get("start"))
                        if math.isfinite(candidate) and candidate > start:
                            end = candidate
                            break
                    except (TypeError, ValueError):
                        pass
            if end is None:
                end = audio_duration

        end = max(0.0, min(end, audio_duration))
        if end <= start:
            # Drop invalid/zero-duration segments instead of emitting broken FFmpeg timing.
            continue
        cleaned = dict(segment)
        cleaned["start"] = start
        cleaned["end"] = end
        normalized_data.append(cleaned)
        previous_end = end

    data = normalized_data
    if not data:
        state.generation_status = {"status": "failed", "message": "لا توجد مقاطع نصية بتوقيتات صالحة داخل ملف JSON.", "filename": output_filename}
        return

    # --- تعديل مهم: إنشاء مجلد مؤقت فرعي لكل عملية توليد ---
    run_temp_dir = os.path.join(state.temp_dir, "run_" + os.urandom(4).hex())
    if os.path.exists(run_temp_dir):
        shutil.rmtree(run_temp_dir)
    os.makedirs(run_temp_dir)

    # --- إصلاح خطأ FileNotFoundError: نسخ الملفات المطلوبة إلى مجلد التشغيل ---
    try:
        # نسخ ملف الصوت
        run_audio_path = os.path.join(run_temp_dir, os.path.basename(state.audio_file_path))
        await asyncio.to_thread(shutil.copy, state.audio_file_path, run_audio_path)

        # نسخ ملف الخط الرئيسي
        run_font_path = os.path.join(run_temp_dir, os.path.basename(state.font_file_path))
        await asyncio.to_thread(shutil.copy, state.font_file_path, run_font_path)

        # نسخ ملفات الوسائط
        run_media_files = []
        for media_file in state.media_files:
            dest_path = os.path.join(run_temp_dir, os.path.basename(media_file))
            await asyncio.to_thread(shutil.copy, media_file, dest_path)
            run_media_files.append(dest_path)
    except (FileNotFoundError, TypeError) as e:
        state.generation_status = {"status": "failed", "message": f"Error copying required files to temp directory: {e}", "filename": output_filename}
        return

    # 1. إنشاء صور النصوص
    state.generation_status = {"status": "processing", "message": "Generating text images...", "filename": output_filename}
    state.generation_status["progress"] = 5
    state.generation_status["progress"] = 10 # إضافة نسبة التقدم
    main_text_settings = next((item for item in state.extra_texts if item['id'] == 0), None)
    if not main_text_settings:
        state.generation_status = {"status": "failed", "message": "Main text settings not initialized.", "filename": output_filename}
        return

    for i, segment in enumerate(data):
        text = segment["text"]
        main_text_img_path = os.path.join(run_temp_dir, f"main_text_{i}.png")
        main_font_to_use = main_text_settings['font_path_specific'] or run_font_path # استخدام الخط المنسوخ
        try:
            await asyncio.to_thread(create_text_image, text, main_text_img_path, width, height, main_text_settings['font_size'], main_text_settings['outline_size'], main_text_settings['text_hex'], main_text_settings['outline_hex'], main_text_settings['x_ratio'], main_text_settings['y_ratio'], main_font_to_use)
        except Exception as e:
            state.generation_status = {"status": "failed", "message": f"Error creating text image: {e}", "filename": output_filename}
            return
    
    for item in state.extra_texts:
        if not item['is_main']:
            extra_img_path = os.path.join(run_temp_dir, f"extra_text_{item['id']}.png")
            font_to_use = item['font_path_specific'] or run_font_path # استخدام الخط المنسوخ
            await asyncio.to_thread(create_text_image, item['text'], extra_img_path, width, height, item['font_size'], item['outline_size'], item['text_hex'], item['outline_hex'], item['x_ratio'], item['y_ratio'], font_to_use)
    
    state.generation_status["progress"] = 30
    state.generation_status["message"] = "Text images generated. Building FFmpeg command..."
    # 2. بناء أمر FFmpeg
    state.generation_status["progress"] = 40
    # اطلب من FFmpeg إرسال تقدم آلي قابل للقراءة على stdout بدل الاكتفاء بنسبة ثابتة.
    ffmpeg_command = ["ffmpeg", "-y", "-progress", "pipe:1", "-stats_period", "0.5", "-nostats"]
    filter_complex_parts = []
    input_counter = 0
    
    media_mode = 'images' if run_media_files[0].lower().endswith(('.png', '.jpg', '.jpeg')) else 'videos'
    num_media = len(run_media_files)
    use_img_fx = media_mode == 'images' and (image_effect != "none" or image_fade)

    for media_file in ([] if use_img_fx else run_media_files): # استخدام الوسائط المنسوخة
        if media_file.lower().endswith(('.png', '.jpg', '.jpeg')):
            ffmpeg_command.extend(["-loop", "1", "-framerate", str(fps)])
        ffmpeg_command.extend(["-i", media_file])
        input_counter += 1

    filter_complex_parts.append(f"color=c=black:s={width}x{height}:d={audio_duration}[base_canvas]")
    last_video_stream = "[base_canvas]"

    scale_filter = f"scale='if(gte(iw/ih,{width}/{height}),-1,{width})':'if(gte(iw/ih,{width}/{height}),{height},-1)',crop={width}:{height}" if scale_mode == "center_crop" else f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"

    if media_mode == 'videos' and video_mode == 'sequence':
        num_clips_needed = math.ceil(audio_duration / video_clip_duration)
        for i in range(num_media):
            filter_complex_parts.append(f"[{i}:v]trim=start=0,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={video_clip_duration},trim=duration={video_clip_duration},{scale_filter},format=yuv420p[clip_{i}]")
        for i in range(num_clips_needed):
            media_input_index = i % num_media
            start_time = i * video_clip_duration
            end_time = min((i + 1) * video_clip_duration, audio_duration)
            next_stream_name = f"[bg_step_{i}]"
            filter_complex_parts.append(f"{last_video_stream}[clip_{media_input_index}]overlay=0:0:enable='between(t,{start_time},{end_time})'{next_stream_name}")
            last_video_stream = next_stream_name
    elif media_mode == 'videos' and video_mode == 'loop':
        concat_inputs = ""
        for i in range(num_media):
            concat_inputs += f"[{i}:v]setpts=PTS-STARTPTS,{scale_filter},format=yuv420p[v{i}];"
        concat_streams = "".join([f"[v{i}]" for i in range(num_media)])
        filter_complex_parts.append(f"{concat_inputs}{concat_streams}concat=n={num_media}:v=1:a=0,loop=-1:size={int(fps*audio_duration)}[continuous_media]")
        filter_complex_parts.append(f"{last_video_stream}[continuous_media]overlay=0:0[final_bg]")
        last_video_stream = "[final_bg]"
    elif use_img_fx:  # صور مع تأثيرات (Ken Burns / ظهور تدريجي): خلفية متصلة بلا فراغات
        if num_media == 1:
            spans = [(0.0, audio_duration, 0)]
        else:
            starts = [0.0] + [seg['start'] for seg in data[1:]]
            ends = starts[1:] + [audio_duration]
            spans = [(a, b, i % num_media) for i, (a, b) in enumerate(zip(starts, ends))]
        xfade_d = 0.5   # مدة المزج بين صورتين: الصورة تمتد تحت التالية فيظهر مزج حقيقي
        for k, (b0, b1, mi) in enumerate(spans):
            is_last = k == len(spans) - 1
            b1x = b1 if is_last else min(b1 + xfade_d, audio_duration)
            length = b1x - b0
            if length < 0.1:
                continue
            ffmpeg_command.extend(["-loop", "1", "-framerate", str(fps), "-itsoffset", f"{b0:.3f}",
                                   "-t", f"{length:.3f}", "-i", run_media_files[mi]])
            filter_complex_parts.append(build_image_fx_chain(input_counter, f"bgfx_{k}", b0, length, width, height, fps,
                                                             scale_filter, image_effect, image_fade, xfade_d, fade_out=is_last))
            input_counter += 1
            next_stream_name = f"[bg_step_{k}]"
            filter_complex_parts.append(f"{last_video_stream}[bgfx_{k}]overlay=0:0:enable='between(t,{b0:.3f},{b1x:.3f})'{next_stream_name}")
            last_video_stream = next_stream_name
    else: # images
        if num_media == 1:
            filter_complex_parts.append(f"[0:v]{scale_filter},format=yuv420p[scaled_img]")
            filter_complex_parts.append(f"{last_video_stream}[scaled_img]overlay=0:0[final_bg]")
            last_video_stream = "[final_bg]"
        else:
            for i, segment in enumerate(data):
                media_input_index = i % num_media
                start_time, end_time = segment['start'], segment['end']
                filter_complex_parts.append(f"[{media_input_index}:v]{scale_filter}[scaled_img_{i}]")
                next_stream_name = f"[bg_step_{i}]"
                filter_complex_parts.append(f"{last_video_stream}[scaled_img_{i}]overlay=0:0:enable='between(t,{start_time},{end_time})'{next_stream_name}")
                last_video_stream = next_stream_name

    current_stream = last_video_stream
    for i, segment in enumerate(data):
        start_time, end_time = min(segment['start'], audio_duration), min(segment['end'], audio_duration)
        if start_time >= end_time: continue
        main_text_img_path = os.path.join(run_temp_dir, f"main_text_{i}.png").replace('\\', '/')
        next_stream = f"[v_out_main_{i}]"
        if text_effect != "none":
            seg_dur = end_time - start_time
            vf, ox, oy = build_text_fx(text_effect, tfx_dur, start_time, seg_dur, width, height)
            ffmpeg_command.extend(["-loop", "1", "-framerate", str(fps), "-itsoffset", f"{start_time:.3f}",
                                   "-t", f"{seg_dur:.3f}", "-i", main_text_img_path])
            filter_complex_parts.append(f"[{input_counter}:v]{vf}[txfx_{i}]")
            filter_complex_parts.append(f"{current_stream}[txfx_{i}]overlay=x='{ox}':y='{oy}':enable='between(t,{start_time:.3f},{end_time:.3f})'{next_stream}")
        else:
            ffmpeg_command.extend(["-i", main_text_img_path])
            filter_complex_parts.append(f"{current_stream}[{input_counter}:v]overlay=0:0:enable='between(t,{start_time},{end_time})'{next_stream}")
        current_stream = next_stream
        input_counter += 1

    for item in state.extra_texts:
        if not item['is_main']:
            extra_img_path = os.path.join(run_temp_dir, f"extra_text_{item['id']}.png").replace('\\', '/')
            ffmpeg_command.extend(["-i", extra_img_path])
            next_stream = f"[v_out_extra_{item['id']}]"
            filter_complex_parts.append(f"{current_stream}[{input_counter}:v]overlay=0:0{next_stream}")
            current_stream = next_stream
            input_counter += 1

    ffmpeg_command.extend(["-i", run_audio_path]) # استخدام الصوت المنسوخ
    final_filter_complex = ";".join(filter_complex_parts)
    
    output_path = os.path.join(state.output_dir, output_filename).replace('\\', '/')

    ffmpeg_command.extend([
        "-filter_complex", final_filter_complex,
        "-map", current_stream,
        "-map", f"{input_counter}:a", # يجب أن يكون هذا هو مدخل الصوت
        "-c:v", "libx264", "-preset", FFMPEG_PRESET, "-pix_fmt", "yuv420p", "-r", str(fps),
        *(["-threads", str(FFMPEG_THREADS)] if FFMPEG_THREADS > 0 else []),
        "-c:a", "aac", "-b:a", "192k",
        "-t", str(audio_duration),
        output_path
    ])

    state.generation_status["message"] = "تم تجهيز أمر FFmpeg. جاري بدء الترميز..."
    state.generation_status["progress"] = 49

    # 3. تنفيذ أمر FFmpeg مع متابعة الزمن المعالج فعليًا.
    if not shutil.which("ffmpeg"):
        state.generation_status = {
            "status": "failed",
            "message": "لم يتم العثور على FFmpeg. ثبّت FFmpeg وأضفه إلى PATH ثم أعد تشغيل المشروع.",
            "filename": output_filename,
        }
        shutil.rmtree(run_temp_dir, ignore_errors=True)
        return

    state.generation_status = {
        "status": "processing",
        "message": "جاري تجهيز FFmpeg...",
        "filename": output_filename,
        "progress": 50,
    }

    process = None
    stderr_task = None
    stderr_chunks = []
    try:
        process = await asyncio.create_subprocess_exec(
            *ffmpeg_command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        async def collect_stderr():
            # قراءة stderr بالتوازي تمنع امتلاء الأنبوب وتوقف FFmpeg.
            while True:
                chunk = await process.stderr.read(8192)
                if not chunk:
                    break
                stderr_chunks.append(chunk)
                # احتفظ بآخر 1MB فقط لتفادي استهلاك ذاكرة كبير.
                while sum(len(part) for part in stderr_chunks) > 1024 * 1024:
                    stderr_chunks.pop(0)

        stderr_task = asyncio.create_task(collect_stderr())
        progress_values = {}

        async for raw_line in process.stdout:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or "=" not in line:
                continue
            key, value = line.split("=", 1)
            progress_values[key] = value

            if key == "progress":
                # out_time_us هو عدد الميكروثواني التي عالجها FFmpeg حتى الآن.
                elapsed = None
                raw_us = progress_values.get("out_time_us")
                if raw_us and raw_us not in ("N/A", "-1"):
                    try:
                        elapsed = int(raw_us) / 1_000_000.0
                    except ValueError:
                        elapsed = None

                # fallback لإصدارات FFmpeg التي لا ترسل out_time_us.
                if elapsed is None:
                    raw_time = progress_values.get("out_time", "")
                    try:
                        hh, mm, ss = raw_time.split(":")
                        elapsed = int(hh) * 3600 + int(mm) * 60 + float(ss)
                    except (ValueError, TypeError):
                        elapsed = None

                if elapsed is not None and audio_duration > 0:
                    ratio = max(0.0, min(1.0, elapsed / audio_duration))
                    percent = min(98, 50 + int(ratio * 48))
                    state.generation_status.update({
                        "progress": percent,
                        "message": f"جاري ترميز الفيديو: {percent}% من مدة الفيديو",
                    })
                else:
                    state.generation_status["message"] = "FFmpeg يعمل الآن ويعالج إطارات الفيديو..."
                progress_values = {}

        return_code = await process.wait()
        if stderr_task:
            await stderr_task
        stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()

        if return_code != 0:
            state.generation_status = {
                "status": "failed",
                "message": "FFmpeg فشل أثناء التوليد. التفاصيل: " + (stderr_text[-12000:] or f"رمز الخروج: {return_code}"),
                "filename": output_filename,
            }
        elif not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            state.generation_status = {
                "status": "failed",
                "message": "انتهى FFmpeg دون إنشاء ملف فيديو صالح. راجع ملفات الوسائط والتوقيتات.",
                "filename": output_filename,
            }
        else:
            state.generation_status = {
                "status": "completed",
                "message": "اكتمل توليد الفيديو بنجاح.",
                "filename": output_filename,
                "progress": 100,
            }
    except Exception as exc:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        if stderr_task:
            try:
                await stderr_task
            except Exception:
                pass
        error_details = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        state.generation_status = {
            "status": "failed",
            "message": f"حدث خطأ أثناء تشغيل FFmpeg: {exc}" + (f"\n{error_details[-8000:]}" if error_details else ""),
            "filename": output_filename,
        }
    finally:
        shutil.rmtree(run_temp_dir, ignore_errors=True)

async def do_generate_video(state: "AppState", output_filename: str, design: str, quality: str, fps: int, scale_mode: str, video_mode: str, video_clip_duration: int, fx: Optional[Dict[str, Any]] = None):
    """غلاف آمن: طابور (حد أقصى للمهام المتزامنة) + تنظيف + منع بقاء الواجهة في processing."""
    try:
        if JOB_SEMAPHORE.locked():
            state.generation_status = {
                "status": "processing",
                "message": "في الطابور: يوجد فيديو آخر قيد التوليد، سيبدأ فيديوك تلقائياً بعده...",
                "filename": output_filename,
                "progress": 0,
            }
        async with JOB_SEMAPHORE:
            await _do_generate_video_impl(state, output_filename, design, quality, fps, scale_mode, video_mode, video_clip_duration, fx)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        state.generation_status = {
            "status": "failed",
            "message": f"حدث خطأ غير متوقع أثناء التوليد: {type(exc).__name__}: {exc}",
            "filename": output_filename,
        }
    finally:
        # حذف أي مجلدات عمل مؤقتة متبقية بعد الفشل المبكر.
        for leftover in glob.glob(os.path.join(state.temp_dir, "run_*")):
            shutil.rmtree(leftover, ignore_errors=True)


# --- نقاط النهاية (API Endpoints) ---

@app.post("/upload/json", tags=["1. Upload Files"])
async def upload_json_file(*, state: AppState = Depends(get_state), file: UploadFile = File(..., description="ملف JSON يحتوي على مقاطع النص والتوقيت")):
    """
    تحميل ملف JSON. سيتم حفظه مؤقتاً على الخادم.
    """
    if not file.filename.endswith('.json'):
        raise HTTPException(status_code=400, detail="Invalid file type. Please upload a .json file.")
    
    temp_path = os.path.join(state.temp_dir, clean_filename(file.filename))
    await save_upload(file, temp_path)
    
    state.json_file_path = temp_path
    return JSONResponse(content={"message": "JSON file uploaded successfully", "path": temp_path})


@app.get("/filter/surahs", tags=["1. Upload Files"])
async def get_filter_surah_options():
    """إرجاع أسماء السور حتى يختار المستخدم المرجع المناسب للتفريغ."""
    surahs = get_filter_surahs()
    return {"surahs": [{"order": item["order"], "display": item["display"], "name": item["name"]} for item in surahs]}


@app.post("/filter/transcript", tags=["1. Upload Files"])
async def filter_transcript_to_json(*, state: AppState = Depends(get_state), 
    file: Optional[UploadFile] = File(None, description="ملف التفريغ النصي (TXT أو SRT) الذي يحتوي على توقيتات"),
    surah_orders: str = Form(..., description="أرقام السور المحددة مفصولة بفواصل"),
    keep_unmatched: bool = Form(True, description="الاحتفاظ بالكلمات التي لم تجد تطابقًا"),
    use_asr: bool = Form(False, description="استخدام نتيجة التفريغ التلقائي (Whisper) بدل رفع ملف"),
):
    """تصحيح التفريغ وتحويله إلى JSON واعتماده مباشرةً لعملية توليد الفيديو."""
    if use_asr:
        if not state.asr_srt_text:
            raise HTTPException(status_code=400, detail="لا توجد نتيجة تفريغ تلقائي جاهزة. شغّل التفريغ التلقائي أولًا.")
        audio_stem = os.path.splitext(os.path.basename(state.audio_file_path or "transcript"))[0] or "transcript"
        filename = audio_stem + ".srt"
    else:
        if file is None:
            raise HTTPException(status_code=400, detail="ارفع ملف التفريغ أو استخدم التفريغ التلقائي.")
        filename = os.path.basename(file.filename or "transcript.txt")
        if not filename.lower().endswith((".txt", ".srt")):
            raise HTTPException(status_code=400, detail="ارفع ملف تفريغ بصيغة TXT أو SRT.")

    try:
        selected_orders = []
        for value in surah_orders.split(","):
            value = value.strip()
            if value:
                order = int(value)
                if order not in selected_orders:
                    selected_orders.append(order)
        if not selected_orders:
            raise ValueError("اختر سورة واحدة على الأقل قبل بدء الفلترة.")

        all_surahs = get_filter_surahs()
        surahs_by_order = {item["order"]: item for item in all_surahs}
        missing_orders = [order for order in selected_orders if order not in surahs_by_order]
        if missing_orders:
            raise ValueError("اختيار السور يحتوي على رقم غير صحيح.")
        selected_surahs = [surahs_by_order[order] for order in selected_orders]

        if use_asr:
            transcript_text = state.asr_srt_text
        else:
            raw_content = await file.read()
            transcript_text = None
            for encoding in ("utf-8-sig", "utf-8", "cp1256"):
                try:
                    transcript_text = raw_content.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if transcript_text is None:
                raise ValueError("تعذر قراءة ملف التفريغ. احفظه بترميز UTF-8 ثم أعد المحاولة.")

        input_tokens, untimed_lines = transcript_filter.parse_timestamped_transcript(transcript_text)
        if not input_tokens:
            raise ValueError("ملف التفريغ لا يحتوي على توقيتات مفهومة مثل [00:00] أو 00:00:01,800 --> 00:00:04,720.")

        alignment = await asyncio.to_thread(transcript_filter.align_with_fallback, input_tokens, selected_surahs, all_surahs)
        corrected_text = transcript_filter.render_corrected_text(
            input_tokens, alignment, keep_unmatched=keep_unmatched
        )
        json_segments = transcript_filter.build_json_segments(
            input_tokens, alignment, keep_unmatched=keep_unmatched
        )
        if not json_segments:
            raise ValueError("لم ينتج عن الفلترة أي مقاطع JSON. راجع ملف التفريغ والسور المحددة.")
        report_text = transcript_filter.build_report(input_tokens, alignment, untimed_lines)

        source_stem = os.path.splitext(filename)[0] or "transcript"
        virtual_input_path = os.path.join(state.temp_dir, source_stem + ".txt")
        json_path = transcript_filter.unique_output_path(virtual_input_path, output_ext=".json")
        text_path = transcript_filter.unique_output_path(virtual_input_path, output_ext=".txt")
        report_path = transcript_filter.unique_output_path(
            virtual_input_path, output_ext="_تقرير.txt", suffix="_مصحح"
        )

        with open(json_path, "w", encoding="utf-8") as output_file:
            json.dump(json_segments, output_file, ensure_ascii=False, indent=2)
        with open(text_path, "w", encoding="utf-8") as output_file:
            output_file.write(corrected_text)
        with open(report_path, "w", encoding="utf-8") as output_file:
            output_file.write(report_text)

        # أهم نقطة في الدمج: JSON الناتج يصبح تلقائيًا هو ملف النصوص المستخدم في توليد الفيديو.
        state.json_file_path = json_path

        return {
            "message": "تم تصحيح التفريغ وتحويله إلى JSON واعتماده تلقائيًا للتوليد.",
            "json_filename": os.path.basename(json_path),
            "text_filename": os.path.basename(text_path),
            "report_filename": os.path.basename(report_path),
            "json_download_url": f"/filter/download/{os.path.basename(json_path)}",
            "text_download_url": f"/filter/download/{os.path.basename(text_path)}",
            "report_download_url": f"/filter/download/{os.path.basename(report_path)}",
            "surah": alignment["surah"]["display"],
            "coverage": round(alignment["coverage"] * 100, 1),
            "matched_input": alignment["matched_input"],
            "total_input": len(input_tokens),
            "segments_count": len(json_segments),
            "kept_unmatched": keep_unmatched,
            "note": alignment.get("note"),
        }
    except HTTPException:
        raise
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"حدث خطأ أثناء فلترة التفريغ: {exc}")


@app.get("/filter/download/{filename}", tags=["1. Upload Files"])
async def download_filtered_output(*, state: AppState = Depends(get_state), filename: str):
    """تنزيل ملفات JSON وTXT والتقرير الناتجة من الفلترة."""
    safe_filename = os.path.basename(filename)
    if safe_filename != filename:
        raise HTTPException(status_code=400, detail="اسم الملف غير صالح.")
    output_path = os.path.join(state.temp_dir, safe_filename)
    if not os.path.isfile(output_path):
        raise HTTPException(status_code=404, detail="الملف المطلوب غير موجود أو انتهت الجلسة.")
    if safe_filename.lower().endswith(".json"):
        media_type = "application/json"
    else:
        media_type = "text/plain; charset=utf-8"
    return FileResponse(output_path, media_type=media_type, filename=safe_filename)


# ---------------------------------------------------------------------------
# التفريغ التلقائي للصوت (Whisper) — يغذّي أداة الفلترة مباشرة
# ---------------------------------------------------------------------------
async def run_asr_job(state: "AppState", model_name: str, vad: bool, duration: float):
    """يعمل في الخلفية، ويشترك مع توليد الفيديو في نفس الطابور حتى لا تنفد الرام."""
    audio_path = state.audio_file_path
    try:
        if JOB_SEMAPHORE.locked():
            state.asr_status = {"status": "processing", "progress": 0,
                                "message": "في الطابور: توجد عملية ثقيلة أخرى، سيبدأ التفريغ بعدها تلقائيًا..."}
        async with JOB_SEMAPHORE:
            state.asr_status = {"status": "processing", "progress": 1, "message": "بدء التفريغ..."}

            def progress(pct: int, msg: str):
                state.asr_status = {"status": "processing", "progress": pct, "message": msg}

            result = await asyncio.to_thread(
                asr.transcribe_words, audio_path, model_name, MODELS_DIR, duration,
                ASR_CPU_THREADS, vad, progress,
            )
        words = result["words"]
        if not words:
            state.asr_status = {"status": "failed", "progress": 0,
                                "message": "لم يتعرف Whisper على أي كلام في الملف الصوتي. جرّب إيقاف فلترة الصمت (VAD) أو تأكد من الملف."}
            return
        state.asr_words = words
        state.asr_segments = result["segments"]
        state.asr_srt_text = asr.words_to_srt(words)

        stem = os.path.splitext(os.path.basename(audio_path))[0] or "audio"
        srt_name = clean_filename(stem + "_تفريغ.srt")
        json_name = clean_filename(stem + "_كلمات.json")
        with open(os.path.join(state.temp_dir, srt_name), "w", encoding="utf-8") as f:
            f.write(state.asr_srt_text)
        with open(os.path.join(state.temp_dir, json_name), "w", encoding="utf-8") as f:
            json.dump(words, f, ensure_ascii=False, indent=2)
        state.asr_status = {
            "status": "completed", "progress": 100,
            "message": f"اكتمل التفريغ: {len(words)} كلمة.",
            "words": len(words), "duration": round(duration, 1), "model": model_name,
            "srt_download_url": f"/filter/download/{srt_name}",
            "words_download_url": f"/filter/download/{json_name}",
        }
    except Exception as exc:
        import traceback
        traceback.print_exc()
        state.asr_status = {"status": "failed", "progress": 0,
                            "message": f"فشل التفريغ: {type(exc).__name__}: {exc}"}


@app.get("/transcribe/models", tags=["1. Upload Files"])
async def transcribe_models():
    return {
        "available": asr.is_available(),
        "default": asr.DEFAULT_MODEL,
        "models": [{"id": k, "label": v} for k, v in asr.MODELS.items()],
        "max_minutes": MAX_ASR_MINUTES,
    }


@app.post("/transcribe/start", tags=["1. Upload Files"])
async def transcribe_start(
    background_tasks: BackgroundTasks,
    *, state: AppState = Depends(get_state),
    model: str = Form(asr.DEFAULT_MODEL),
    vad: bool = Form(True),
):
    """بدء تفريغ ملف الصوت المرفوع في الخطوة 1 (نفس الصوت المستخدم في الفيديو)."""
    if not asr.is_available():
        raise HTTPException(status_code=503, detail="مكتبة faster-whisper غير مثبتة على الخادم.")
    if model not in asr.MODELS:
        raise HTTPException(status_code=400, detail="موديل غير مدعوم.")
    if not state.audio_file_path or not os.path.isfile(state.audio_file_path):
        raise HTTPException(status_code=400, detail="ارفع ملف الصوت أولًا (في نفس الخطوة).")
    if state.asr_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="التفريغ قيد التنفيذ بالفعل.")
    try:
        duration = await asyncio.to_thread(get_media_duration, state.audio_file_path)
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="ffprobe غير موجود على الخادم.")
    if duration <= 0:
        raise HTTPException(status_code=400, detail="تعذر قراءة مدة الصوت. الملف قد يكون تالفًا.")
    if duration > MAX_ASR_MINUTES * 60:
        raise HTTPException(status_code=413, detail=f"الصوت أطول من الحد المسموح للتفريغ التلقائي ({MAX_ASR_MINUTES} دقيقة). قسّم الملف.")

    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "processing", "progress": 0, "message": "تم قبول الطلب..."}
    background_tasks.add_task(run_asr_job, state, model, vad, duration)
    return JSONResponse(status_code=202, content={"message": "بدأ التفريغ في الخلفية.", "check_status_url": "/transcribe/status"})


@app.get("/transcribe/status", tags=["1. Upload Files"])
async def transcribe_status(*, state: AppState = Depends(get_state)):
    return JSONResponse(content=state.asr_status,
                        headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


@app.post("/transcribe/use-raw", tags=["1. Upload Files"])
async def transcribe_use_raw(
    *, state: AppState = Depends(get_state),
    words_per_segment: int = Form(0, ge=0, le=30),
):
    """اعتماد التفريغ كما هو (بدون فلترة بالمصحف) كملف JSON للفيديو — مثل أداة نصوص.py."""
    if not state.asr_words:
        raise HTTPException(status_code=400, detail="لا توجد نتيجة تفريغ تلقائي جاهزة.")
    segments = asr.words_to_json_segments(state.asr_words, state.asr_segments, words_per_segment)
    if not segments:
        raise HTTPException(status_code=400, detail="لم ينتج أي مقاطع.")
    stem = os.path.splitext(os.path.basename(state.audio_file_path or "audio"))[0] or "audio"
    json_name = clean_filename(f"{stem}_نصوص.json")
    json_path = os.path.join(state.temp_dir, json_name)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(segments, f, ensure_ascii=False, indent=2)
    state.json_file_path = json_path
    return {
        "message": "تم اعتماد التفريغ كما هو (بدون فلترة) كملف JSON للتوليد.",
        "segments_count": len(segments),
        "json_download_url": f"/filter/download/{json_name}",
    }


@app.post("/upload/audio", tags=["1. Upload Files"])
async def upload_audio_file(*, state: AppState = Depends(get_state), file: UploadFile = File(..., description="ملف الصوت للفيديو")):
    """
    تحميل ملف الصوت. سيتم حفظه مؤقتاً على الخادم.
    """
    temp_path = os.path.join(state.temp_dir, clean_filename(file.filename))
    await save_upload(file, temp_path)
    
    state.audio_file_path = temp_path
    # صوت جديد = تفريغ قديم لم يعد صالحًا
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
    return JSONResponse(content={"message": "Audio file uploaded successfully", "path": temp_path})

@app.post("/upload/font", tags=["1. Upload Files"])
async def upload_font_file(*, state: AppState = Depends(get_state), file: UploadFile = File(..., description="ملف الخط الافتراضي (TTF/OTF)")):
    """
    تحميل ملف الخط الافتراضي العام.
    """
    if not (file.filename.lower().endswith('.ttf') or file.filename.lower().endswith('.otf')):
        raise HTTPException(status_code=400, detail="Invalid file type. Please upload a .ttf or .otf file.")
        
    temp_path = os.path.join(state.temp_dir, clean_filename(file.filename))
    await save_upload(file, temp_path)
        
    state.font_file_path = temp_path
    return JSONResponse(content={"message": "Global font file uploaded successfully", "path": temp_path})

@app.post("/upload/media", tags=["1. Upload Files"])
async def upload_media_files(*, state: AppState = Depends(get_state), files: List[UploadFile] = File(..., description="ملفات الوسائط (صور أو فيديوهات) للخلفية")):
    """
    تحميل ملفات وسائط متعددة (صور أو فيديوهات).
    """
    if not files:
        raise HTTPException(status_code=400, detail="No media files were provided.")

    allowed_image_ext = (".png", ".jpg", ".jpeg")
    allowed_video_ext = (".mp4", ".mov", ".mkv", ".webm", ".avi")
    extensions = [os.path.splitext(file.filename or "")[1].lower() for file in files]
    if any(ext not in allowed_image_ext + allowed_video_ext for ext in extensions):
        raise HTTPException(status_code=400, detail="Unsupported media type. Use PNG/JPG images or MP4/MOV/MKV/WEBM/AVI videos.")
    kinds = {"images" if ext in allowed_image_ext else "videos" for ext in extensions}
    if len(kinds) != 1:
        raise HTTPException(status_code=400, detail="Upload images and videos separately; do not mix both in one generation.")

    state.media_files = []
    for file in files:
        safe_name = clean_filename(file.filename, "media")
        temp_path = os.path.join(state.temp_dir, safe_name)
        await save_upload(file, temp_path)
        state.media_files.append(temp_path)
    return JSONResponse(content={"message": f"{len(files)} media files uploaded.", "paths": state.media_files})

@app.post("/fetch/pexels", tags=["2. Fetch Media"])
def fetch_from_pexels(*, state: AppState = Depends(get_state), 
    query: str,
    media_type: Literal["videos", "photos"] = Query(...),
    count: int = Query(10, ge=1, le=80)
):
    """
    جلب صور أو فيديوهات من Pexels حسب كلمة البحث.
    """
    if not state.pexels_api_key:
        raise HTTPException(status_code=503, detail="PEXELS_API_KEY is not configured. Set it as an environment variable.")

    existing_kinds = {
        "images" if path.lower().endswith((".png", ".jpg", ".jpeg")) else "videos"
        for path in state.media_files
    }
    requested_kind = "videos" if media_type == "videos" else "images"
    if existing_kinds and existing_kinds != {requested_kind}:
        raise HTTPException(status_code=400, detail="The selected Pexels media type does not match the media already loaded. Reset or upload matching media first.")

    headers = {"Authorization": state.pexels_api_key}
    url = f"https://api.pexels.com/{'videos' if media_type == 'videos' else 'v1'}/search"
    params = {"query": query, "per_page": count, "orientation": "portrait"}

    try:
        response = requests.get(url, headers=headers, params=params, timeout=20)
        response.raise_for_status()
        results = response.json()
        media_list = results.get(media_type, [])
        if not media_list:
            raise HTTPException(status_code=404, detail=f"No results found for '{query}'.")

        if os.path.exists(state.pexels_temp_dir):
            shutil.rmtree(state.pexels_temp_dir)
        os.makedirs(state.pexels_temp_dir)

        downloaded_files = []
        for i, item in enumerate(media_list):
            if media_type == 'videos':
                link = next((f['link'] for f in item['video_files'] if f['quality'] == 'hd'), item['video_files'][0]['link'])
                ext = ".mp4"
            else:
                link = item['src']['large2x']
                ext = ".jpg"
            
            file_path = os.path.join(state.pexels_temp_dir, f"pexels_{i}{ext}")
            with requests.get(link, stream=True) as r:
                r.raise_for_status()
                with open(file_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            downloaded_files.append(file_path)
        
        state.media_files.extend(downloaded_files)
        return JSONResponse(content={"message": f"Successfully fetched and added {len(downloaded_files)} files from Pexels.", "new_files": downloaded_files})

    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=500, detail=f"Failed to connect to Pexels API: {e}")

@app.get("/composition/preview", tags=["3. Manage Texts"])
async def get_composition_preview_data(*, state: AppState = Depends(get_state), ):
    """بيانات أولية للمعاينة المباشرة في Composition داخل المتصفح."""
    sample_text = "بسم الله الرحمن الرحيم"
    has_json = bool(state.json_file_path and os.path.isfile(state.json_file_path))
    if has_json:
        try:
            with open(state.json_file_path, "r", encoding="utf-8-sig") as input_file:
                segments = json.load(input_file)
            if isinstance(segments, list) and segments and isinstance(segments[0], dict):
                sample_text = str(segments[0].get("text") or sample_text)
        except Exception:
            # المعاينة لا توقف اللوحة إذا كان ملف JSON غير قابل للقراءة.
            has_json = False

    media = []
    for index, media_path in enumerate(state.media_files):
        if not os.path.isfile(media_path):
            continue
        extension = os.path.splitext(media_path)[1].lower()
        kind = "video" if extension in (".mp4", ".mov", ".mkv", ".webm", ".avi") else "image"
        media.append({"index": index, "name": os.path.basename(media_path), "kind": kind})
    return {"sample_text": sample_text, "has_json": has_json, "media": media}


@app.get("/preview/media/{media_index}", tags=["3. Manage Texts"])
async def preview_composition_media(request: Request, *, state: AppState = Depends(get_state), media_index: int):
    """تقديم ملف الخلفية المحدد للمعاينة فقط دون تنزيله."""
    if media_index < 0 or media_index >= len(state.media_files):
        raise HTTPException(status_code=404, detail="ملف الخلفية غير موجود.")
    media_path = state.media_files[media_index]
    if not os.path.isfile(media_path):
        raise HTTPException(status_code=404, detail="ملف الخلفية غير متاح.")
    media_type = mimetypes.guess_type(media_path)[0] or "application/octet-stream"
    return _range_file_response(request, media_path, media_type)


@app.get("/preview/font/{text_id}", tags=["3. Manage Texts"])
async def preview_composition_font(*, state: AppState = Depends(get_state), text_id: int):
    """تقديم الخط المحدد للنص للمتصفح حتى تكون المعاينة أقرب إلى الناتج."""
    text_config = next((item for item in state.extra_texts if item["id"] == text_id), None)
    if text_config is None:
        raise HTTPException(status_code=404, detail="النص المطلوب غير موجود.")
    font_path = text_config.get("font_path_specific") or state.font_file_path
    if not font_path or not os.path.isfile(font_path):
        raise HTTPException(status_code=404, detail="لم يتم رفع خط مخصص؛ سيتم استخدام خط المعاينة الافتراضي.")
    extension = os.path.splitext(font_path)[1].lower()
    media_type = "font/otf" if extension == ".otf" else "font/ttf"
    return FileResponse(font_path, media_type=media_type)


@app.get("/texts", tags=["3. Manage Texts"])
async def get_all_texts(*, state: AppState = Depends(get_state), ):
    """
    الحصول على قائمة بجميع النصوص الحالية (الرئيسي والإضافية).
    """
    return state.extra_texts

@app.post("/texts", tags=["3. Manage Texts"])
async def add_extra_text(*, state: AppState = Depends(get_state), new_text: NewText):
    """
    إضافة نص إضافي جديد.
    """
    new_id = state.next_extra_text_id
    state.next_extra_text_id += 1
    
    text_config = {
        "id": new_id,
        "text": new_text.text,
        "is_main": False,
        "x_ratio": 0.5, "y_ratio": 0.5, "font_size": 30, "outline_size": 2,
        "text_hex": "#FFFFFF", "outline_hex": "#000000", "font_path_specific": ""
    }
    state.extra_texts.append(text_config)
    return text_config

@app.delete("/texts/{text_id}", tags=["3. Manage Texts"])
async def delete_extra_text(*, state: AppState = Depends(get_state), text_id: int):
    """
    حذف نص إضافي محدد. لا يمكن حذف النص الرئيسي (id=0).
    """
    if text_id == 0:
        raise HTTPException(status_code=400, detail="Cannot delete the main text (id=0).")
    
    text_to_remove = next((item for item in state.extra_texts if item['id'] == text_id), None)
    if not text_to_remove:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")
        
    state.extra_texts.remove(text_to_remove)
    return {"message": f"Text with id {text_id} deleted."}

@app.put("/texts/{text_id}/settings", tags=["3. Manage Texts"])
async def update_text_settings(*, state: AppState = Depends(get_state), text_id: int, settings: TextSettingsUpdate):
    """
    تحديث إعدادات (الحجم، الألوان) لنص محدد.
    """
    text_to_update = next((item for item in state.extra_texts if item['id'] == text_id), None)
    if not text_to_update:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")
    
    text_to_update.update(settings.dict())
    return text_to_update

@app.put("/texts/{text_id}/position", tags=["3. Manage Texts"])
async def update_text_position(*, state: AppState = Depends(get_state), text_id: int, position: TextPositionUpdate):
    """
    تحديث موقع نص محدد.
    """
    text_to_update = next((item for item in state.extra_texts if item['id'] == text_id), None)
    if not text_to_update:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")
        
    text_to_update.update(position.dict())
    return text_to_update

@app.post("/texts/{text_id}/font", tags=["3. Manage Texts"])
async def set_specific_font_for_text(*, state: AppState = Depends(get_state), text_id: int, file: UploadFile = File(..., description="ملف الخط المخصص للنص المحدد")):
    """
    تحديد خط مخصص لنص معين.
    """
    text_to_update = next((item for item in state.extra_texts if item['id'] == text_id), None)
    if not text_to_update:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")

    if not (file.filename.lower().endswith('.ttf') or file.filename.lower().endswith('.otf')):
        raise HTTPException(status_code=400, detail="Invalid file type. Please upload a .ttf or .otf file.")
        
    temp_path = os.path.join(state.temp_dir, f"font_{text_id}_{clean_filename(file.filename)}")
    await save_upload(file, temp_path)
        
    text_to_update['font_path_specific'] = temp_path
    return text_to_update

@app.delete("/texts/{text_id}/font", tags=["3. Manage Texts"])
async def reset_specific_font_for_text(*, state: AppState = Depends(get_state), text_id: int):
    """
    إزالة الخط المخصص من نص معين ليعود لاستخدام الخط الافتراضي.
    """
    text_to_update = next((item for item in state.extra_texts if item['id'] == text_id), None)
    if not text_to_update:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")
    
    text_to_update['font_path_specific'] = ""
    return text_to_update


# ---------------------------------------------------------------------------
# استوديو التصميم (صفحة مستقلة /studio): تعديل النصوص والتوقيت ومعاينة بالصوت والخلفية
# ---------------------------------------------------------------------------
_NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "Expires": "0"}
_VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi")


@app.get("/studio", include_in_schema=False)
async def studio_page():
    html_path = os.path.join(APP_DIR, "studio.html")
    if not os.path.isfile(html_path):
        raise HTTPException(status_code=404, detail="ملف studio.html غير موجود بجوار main.py.")
    return FileResponse(html_path, media_type="text/html", headers=_NO_CACHE)


def _studio_read_segments(state: "AppState") -> List[Dict[str, Any]]:
    path = state.json_file_path
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        return []
    out: List[Dict[str, Any]] = []
    if not isinstance(data, list):
        return out
    for seg in data:
        if not isinstance(seg, dict):
            continue
        try:
            start = float(seg.get("start"))
        except (TypeError, ValueError):
            continue
        try:
            end = float(seg.get("end"))
        except (TypeError, ValueError):
            end = None
        if not math.isfinite(start):
            continue
        item = {k: v for k, v in seg.items() if isinstance(v, (str, int, float, bool)) or v is None}
        item["start"], item["end"] = start, (end if end is not None and math.isfinite(end) else None)
        item["text"] = str(seg.get("text") or "")
        out.append(item)
    # مقطع بلا نهاية: ينتهي عند بداية التالي (نفس منطق التوليد)
    for i, item in enumerate(out):
        if item["end"] is None or item["end"] <= item["start"]:
            nxt = next((o["start"] for o in out[i + 1:] if o["start"] > item["start"]), None)
            item["end"] = nxt if nxt is not None else item["start"] + 2.0
    return out


@app.get("/studio/data", tags=["3. Manage Texts"])
async def studio_data(*, state: AppState = Depends(get_state)):
    """كل ما يحتاجه الاستوديو في طلب واحد: المقاطع، الصوت، الخلفيات، النصوص وإعداداتها."""
    segments = await asyncio.to_thread(_studio_read_segments, state)
    audio = {"available": False, "name": None, "duration": 0.0}
    if state.audio_file_path and os.path.isfile(state.audio_file_path):
        try:
            duration = await asyncio.to_thread(get_media_duration, state.audio_file_path)
        except FileNotFoundError:
            duration = 0.0
        audio = {"available": True, "name": os.path.basename(state.audio_file_path), "duration": duration}
    media = []
    for index, media_path in enumerate(state.media_files):
        if os.path.isfile(media_path):
            kind = "video" if os.path.splitext(media_path)[1].lower() in _VIDEO_EXT else "image"
            media.append({"index": index, "name": os.path.basename(media_path), "kind": kind})
    return JSONResponse(content={
        "segments": segments,
        "audio": audio,
        "media": media,
        "texts": state.extra_texts,
        "has_font": bool(state.font_file_path and os.path.isfile(state.font_file_path)),
    }, headers=_NO_CACHE)


@app.put("/studio/segments", tags=["3. Manage Texts"])
async def studio_save_segments(*, state: AppState = Depends(get_state), payload: Dict[str, Any] = Body(...)):
    """حفظ تعديلات النصوص والتوقيت كملف JSON المعتمد للتوليد (الأصلي يبقى كما هو)."""
    raw = payload.get("segments")
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="الحقل segments يجب أن يكون قائمة.")
    if len(raw) > 5000:
        raise HTTPException(status_code=413, detail="عدد المقاطع كبير جدًا (الحد 5000).")
    cleaned: List[Dict[str, Any]] = []
    for seg in raw:
        if not isinstance(seg, dict):
            continue
        try:
            start, end = float(seg.get("start")), float(seg.get("end"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end <= start:
            continue
        text = str(seg.get("text") or "").strip()[:2000]
        if not text:
            continue
        item = {k: v for k, v in seg.items()
                if k not in ("start", "end", "text") and isinstance(v, (str, int, float, bool)) or v is None and k not in ("start", "end", "text")}
        item.update({"start": round(start, 3), "end": round(end, 3), "text": text})
        cleaned.append(item)
    cleaned.sort(key=lambda x: x["start"])
    out_path = os.path.join(state.temp_dir, "studio_segments.json")
    await asyncio.to_thread(lambda: json.dump(cleaned, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2))
    state.json_file_path = out_path
    return {"saved": len(cleaned), "dropped": len(raw) - len(cleaned)}



def _parse_range(header: Optional[str], size: int):
    """يحلل Range: bytes=a-b. يرجع None (إرسال كامل) أو (start,end) أو "bad" (غير صالح)."""
    if not header:
        return None
    m = re.match(r"^\s*bytes=(\d*)-(\d*)\s*$", header)
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    a, b = m.groups()
    if a == "":                      # آخر N بايت
        length = int(b)
        if length <= 0:
            return "bad"
        return (max(0, size - length), size - 1)
    start = int(a)
    end = min(int(b), size - 1) if b else size - 1
    if start >= size or start > end:
        return "bad"
    return (start, end)


def _range_file_response(request: Request, path: str, media_type: str):
    """يخدم ملف مع دعم Range (ضروري للتقديم/التأخير في الصوت والفيديو داخل المتصفح)."""
    size = os.path.getsize(path)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    rng = _parse_range(request.headers.get("range"), size)
    if rng == "bad":
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    if rng is None:
        return FileResponse(path, media_type=media_type, headers=headers)
    start, end = rng

    def iterator():
        remaining = end - start + 1
        with open(path, "rb") as f:
            f.seek(start)
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers.update({"Content-Range": f"bytes {start}-{end}/{size}", "Content-Length": str(end - start + 1)})
    return StreamingResponse(iterator(), status_code=206, media_type=media_type, headers=headers)

@app.get("/preview/audio", tags=["3. Manage Texts"])
async def preview_composition_audio(request: Request, *, state: AppState = Depends(get_state)):
    """بث الصوت المرفوع لمعاينة التصميم (يدعم التقديم/التأخير في المتصفح)."""
    path = state.audio_file_path
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="لم يتم رفع ملف صوت.")
    return _range_file_response(request, path, mimetypes.guess_type(path)[0] or "audio/mpeg")


class TextContentUpdate(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


@app.put("/texts/{text_id}/content", tags=["3. Manage Texts"])
async def update_text_content(*, state: AppState = Depends(get_state), text_id: int, body: TextContentUpdate):
    """تعديل محتوى نص إضافي (النص الرئيسي يأتي من مقاطع JSON)."""
    if text_id == 0:
        raise HTTPException(status_code=400, detail="النص الرئيسي يُعدَّل من مقاطع JSON.")
    item = next((t for t in state.extra_texts if t["id"] == text_id), None)
    if not item:
        raise HTTPException(status_code=404, detail=f"Text with id {text_id} not found.")
    item["text"] = body.text
    return item


@app.post("/generate", tags=["4. Generate Video"])
async def generate_video_endpoint(*, state: AppState = Depends(get_state), 
    background_tasks: BackgroundTasks,
    output_filename: str = Form("final_video.mp4", description="اسم ملف الفيديو النهائي"),
    design: Literal["يوتيوب", "تيك توك"] = Form("يوتيوب"),
    quality: Literal["SD", "HD", "FullHD", "2K", "4K"] = Form("FullHD"),
    fps: int = Form(30, ge=1),
    scale_mode: Literal["fit_center", "center_crop"] = Form("fit_center", description="طريقة تحجيم الوسائط"),
    video_mode: Literal["loop", "sequence"] = Form("loop", description="طريقة عرض الفيديوهات"),
    video_clip_duration: int = Form(20, ge=1, description="مدة المقطع بالثواني (لوضع sequence)"),
    text_effect: Literal["none", "fade", "slide_up", "slide_down", "slide_left", "slide_right"] = Form("none", description="تأثير ظهور النصوص"),
    text_effect_dur: float = Form(0.4, ge=0.1, le=2.0, description="مدة تأثير النص بالثواني"),
    image_effect: Literal["none", "zoom_in", "zoom_out", "pan_left", "pan_right"] = Form("none", description="حركة الصور (Ken Burns)"),
    image_fade: bool = Form(False, description="ظهور/اختفاء تدريجي للصور"),
):
    """
    بدء عملية توليد الفيديو في الخلفية.
    """
    _missing = missing_required_files(state)
    if _missing:
        raise HTTPException(status_code=400, detail="ملفات ناقصة: " + "، ".join(_missing) + ". ارفعها أولًا (من الاستوديو: رفع ملفات).")
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لديك عملية توليد قيد التنفيذ بالفعل. انتظر حتى تنتهي.")
    output_filename = clean_filename(output_filename.strip(), "final_video.mp4")
    if not output_filename.lower().endswith(".mp4"):
        output_filename += ".mp4"

    state.generation_status = {"status": "processing", "message": "Task accepted, preparing to generate...", "filename": output_filename}
    background_tasks.add_task(do_generate_video, state, output_filename, design, quality, fps, scale_mode, video_mode, video_clip_duration,
                              {"text_effect": text_effect, "text_effect_dur": text_effect_dur, "image_effect": image_effect, "image_fade": image_fade})
    
    return JSONResponse(
        status_code=202, 
        content={
            "message": "Video generation started in the background.",
            "output_filename": output_filename,
            "check_status_url": "/generation-status"
        }
    )

@app.get("/videos/{filename}", tags=["5. Get Result"])
async def get_generated_video(*, state: AppState = Depends(get_state), filename: str):
    """
    الحصول على الفيديو النهائي بعد اكتمال عملية التوليد.
    """
    safe = os.path.basename(filename)
    if safe != filename:
        raise HTTPException(status_code=400, detail="اسم الملف غير صالح.")
    file_path = os.path.join(state.output_dir, safe)
    if os.path.isfile(file_path):
        return FileResponse(path=file_path, media_type='video/mp4', filename=filename)
    else:
        return JSONResponse(status_code=404, content={"message": "Video not found. It might still be processing or failed to generate."})

@app.get("/generation-status", tags=["5. Get Result"])
async def get_generation_status(*, state: AppState = Depends(get_state), ):
    """
    الحصول على الحالة الحالية لعملية توليد الفيديو مع منع التخزين المؤقت.
    """
    return JSONResponse(
        content=state.generation_status,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache", "Expires": "0"},
    )

@app.get("/status", tags=["6. Status & Cleanup"])
async def get_current_status(*, state: AppState = Depends(get_state), ):
    """
    الحصول على الحالة الحالية للإعدادات والملفات التي تم تحميلها.
    """
    return {
        "json_file_path": state.json_file_path,
        "audio_file_path": state.audio_file_path,
        "font_file_path": state.font_file_path,
        "media_files_count": len(state.media_files),
        "media_files": state.media_files,
        "texts_count": len(state.extra_texts),
        "texts": state.extra_texts
    }

@app.post("/cleanup", tags=["6. Status & Cleanup"])
async def cleanup_state(*, state: AppState = Depends(get_state)):
    """
    إعادة تعيين جلسة المستخدم الحالي وحذف ملفاته المؤقتة (لا يمس بقية المستخدمين).
    """
    if state.busy():
        raise HTTPException(status_code=409, detail="لا يمكن إعادة الضبط أثناء توليد فيديو أو تفريغ صوت.")
    SESSIONS.pop(state.sid, None)
    await asyncio.to_thread(state.destroy)
    return {"message": "Your session has been reset."}


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("HOST", "127.0.0.1")   # على السيرفر: HOST=0.0.0.0 (الـ Dockerfile يضبطها)
    port = _env_int("PORT", 8010)
    url = f"http://127.0.0.1:{port}/"
    print("=" * 58)
    print("تم تشغيل أداة توليد الفيديو")
    print(f"الرابط: {url}  (host={host})")
    print("=" * 58)
    if os.getenv("OPEN_BROWSER", "0") == "1":
        import threading, webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")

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
import hmac
import hashlib
import heapq
import gc
import ctypes
import threading
import collections
import html as _html
from contextlib import asynccontextmanager
from typing import List, Optional, Dict, Any, Literal

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks, Query, Depends, Request, Body
from fastapi.responses import JSONResponse, FileResponse, PlainTextResponse, StreamingResponse, Response, HTMLResponse, RedirectResponse
import admin
import db_store   # تخزين المشاريع على Neon (يتعطل تلقائيًا لو المتغيرات ناقصة)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
import transcript_filter
import asr
try:
    import ambiance
except Exception as _e:   # الملف ناقص: يعمل التصدير بدون التأثيرات الجوّية
    ambiance = None
    print(f"[التأثير الجوّي] تعذّر استيراد ambiance.py: {_e}")

try:
    import yt_dlp
except Exception:  # yt-dlp غير مثبت: باقي الأداة تشتغل عادي وزر يوتيوب يبلّغ بالخطأ
    yt_dlp = None

_YT_SRV_ERR = ""
try:   # محرّك تنزيل يوتيوب (قص بالوقت + ترجمة + جودة) — بيحتاج yt_clip_downloader_host.py جنب main.py
    import yt_server
except BaseException as _yt_srv_exc:
    yt_server = None
    _YT_SRV_ERR = f"{type(_yt_srv_exc).__name__}: {_yt_srv_exc}"
    print(f"[يوتيوب] تعذّر تحميل yt_server.py / yt_clip_downloader_host.py: {_yt_srv_exc}")

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageFilter
import arabic_reshaper
from bidi.algorithm import get_display
try:    # خطوط المصحف QCF2 (اختيارية: لو غاب الملف أو البيانات يستمر كل شيء كالمعتاد)
    import qcf2
except Exception as _qcf_exc:
    print("[QCF2] الوحدة غير متاحة:", _qcf_exc)
    qcf2 = None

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
MAX_CONCURRENT_JOBS = max(1, _env_int("MAX_CONCURRENT_JOBS", 2))   # سقف المهام المتزامنة (العدد الفعلي حسب الرام)
SESSION_TTL_SECONDS = _env_int("SESSION_TTL_HOURS", 2) * 3600      # حذف الجلسات الخاملة وملفاتها
MAX_SESSIONS = _env_int("MAX_SESSIONS", 50)
FFMPEG_PRESET = os.getenv("FFMPEG_PRESET", "veryfast")
FFMPEG_THREADS = _env_int("FFMPEG_THREADS", 0)             # 0 = تلقائي
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0") == "1"
YT_MAX_MINUTES = _env_int("YT_MAX_MINUTES", 60)            # أقصى طول فيديو يوتيوب يُسمح باستيراده
YT_COOKIES_FILE = os.getenv("YT_COOKIES_FILE", "").strip()  # (اختياري) ملف cookies.txt لو يوتيوب طلب تسجيل الدخول
YT_MAX_HEIGHT = _env_int("YT_MAX_HEIGHT", 720)             # أعلى جودة لفيديو الخلفية المستورد
MAX_ASR_MINUTES = _env_int("MAX_ASR_MINUTES", 20)          # أقصى طول صوت للتفريغ التلقائي
VIP_MAX_ASR_MINUTES = _env_int("VIP_MAX_ASR_MINUTES", 600)      # 10 ساعات للـ VIP
VIP_YT_MAX_MINUTES = _env_int("VIP_YT_MAX_MINUTES", 600)
VIP_MAX_UPLOAD_BYTES = _env_int("VIP_MAX_UPLOAD_MB", 1500) * 1024 * 1024
ASR_CHUNK_SECONDS = max(120, _env_int("ASR_CHUNK_SECONDS", 600))  # تقسيم الصوت الطويل حتى لا تنفد الرام
LEAVE_GRACE_SECONDS = _env_int("LEAVE_GRACE_SECONDS", 60)         # مهلة الرجوع قبل المسح
YT_PROXY = os.getenv("YT_PROXY", "").strip()                      # بروكسي سكني (أقوى حل لرفض يوتيوب)
YT_COOKIES_B64 = os.getenv("YT_COOKIES_B64", "").strip()          # cookies.txt بترميز base64
ASR_CPU_THREADS = _env_int("ASR_CPU_THREADS", 0)           # 0 = تلقائي
MODELS_DIR = os.path.abspath(os.getenv("MODELS_DIR", os.path.join(DATA_DIR, "models")))
SESSION_COOKIE = "vg_session"
_SID_RE = re.compile(r"^[0-9a-f]{32}$")

SESSIONS: Dict[str, "AppState"] = {}


# ===========================================================================
# نظام VG: نقاط يومية + حسابات VIP + قيود الجودة + أولوية VIP في الطابور
# كل الإعدادات من متغيرات البيئة:
#   VIP_USERS="ahmed:pass1,sara:pass2"   حسابات VIP (اسم:كلمة_مرور مفصولة بفواصل)
#   VG_DAILY_POINTS=10                   النقاط اليومية للمستخدم العادي
#   VG_COST_SD / HD / FullHD / 2K / 4K / ASR   تكلفة كل عملية بالنقاط
#   VG_FREE_MAX_MINUTES=5                أقصى طول صوت للمستخدم العادي
#   VG_TZ_OFFSET_HOURS=2                 وقت تجديد النقاط (منتصف الليل بتوقيت UTC+هذا الرقم)
#   VG_SECRET=...                        مفتاح توقيع كوكي VIP (يُولَّد ويُحفظ تلقائيًا لو لم يُضبط)
# ===========================================================================
VG_DAILY_POINTS = _env_int("VG_DAILY_POINTS", 10)
VG_COSTS = {
    "SD": _env_int("VG_COST_SD", 1),
    "HD": _env_int("VG_COST_HD", 2),
    "FullHD": _env_int("VG_COST_FULLHD", 3),
    "2K": _env_int("VG_COST_2K", 5),
    "4K": _env_int("VG_COST_4K", 8),
    "ASR": _env_int("VG_COST_ASR", 2),
}
VG_ALL_QUALITIES = ["SD", "HD", "FullHD", "2K", "4K"]
VG_FREE_QUALITIES = ["SD", "HD", "FullHD"]
VG_FREE_MAX_SECONDS = max(1, _env_int("VG_FREE_MAX_MINUTES", 5)) * 60
VG_FREE_MAX_FPS = 30
VG_TZ_OFFSET = _env_int("VG_TZ_OFFSET_HOURS", 2) * 3600
VG_VIP_DAYS = 30
UID_COOKIE = "vg_uid"
VIP_COOKIE = "vg_vip"

# ---------------------------------------------------------------------------
# علامة مائية للحساب المجاني + هوية الموقع (القمر) + VIP عبر تيك توك
#   ملفات القمر توضع بجوار main.py: watermark.png / favicon.ico / apple-touch-icon.png /
#   icon-192.png / icon-512.png / og-image.png
#   VG_WATERMARK_POS=tr          مكان العلامة: tr أعلى يمين | tl أعلى يسار | br أسفل يمين | bl أسفل يسار
#   VG_WATERMARK_OPACITY=0.75    شفافية العلامة (0.1 – 1)
#   VG_TT_MIN_FOLLOWERS=10000    أقل عدد متابعين لدخول VIP عبر تيك توك
#   VG_TT_TEST_ACCOUNTS=db00r    حسابات اختبار تتخطى شرط المتابعين (يبقى التحقق من البايو مطلوبًا)
#   VG_TT_BLOCKLIST=a,b          حسابات تيك توك ممنوعة من VIP
#   VG_TT_PROXY=http://...       بروكسي اختياري لقراءة صفحة تيك توك لو حجب سيرفرك
# ---------------------------------------------------------------------------
VG_WATERMARK_FILE = os.path.join(APP_DIR, "watermark.png")
VG_WATERMARK_POS = os.getenv("VG_WATERMARK_POS", "tr").strip().lower()
try:
    VG_WATERMARK_OPACITY = max(0.1, min(1.0, float(os.getenv("VG_WATERMARK_OPACITY", "0.75"))))
except ValueError:
    VG_WATERMARK_OPACITY = 0.75


def _csv_set(name: str, default: str = "") -> set:
    return {x.strip().lower().lstrip("@") for x in os.getenv(name, default).split(",") if x.strip()}


VG_TT_MIN_FOLLOWERS = _env_int("VG_TT_MIN_FOLLOWERS", 10000)
VG_TT_TEST_ACCOUNTS = _csv_set("VG_TT_TEST_ACCOUNTS", "db00r")
VG_TT_BLOCKLIST = _csv_set("VG_TT_BLOCKLIST")
VG_TT_PROXY = os.getenv("VG_TT_PROXY", "").strip()
VG_TT_CODE_WINDOW = 15 * 60          # مدة صلاحية كود التحقق (يُقبل الكود الحالي والسابق)
SITE_NAME = "Video Generator"

# ملفات هوية الموقع: مسار -> (اسم الملف، نوعه). تُخدَّم بدون كلمة مرور ليراها زوّار الروابط المشاركة.
_SITE_ASSETS = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/og-image.png": ("og-image.png", "image/png"),
}
_PUBLIC_PATHS = {"/health", "/manifest.webmanifest", *_SITE_ASSETS.keys()}


def _load_vip_users() -> Dict[str, str]:
    users: Dict[str, str] = {}
    for item in os.getenv("VIP_USERS", "").split(","):
        name, sep, pwd = item.strip().partition(":")
        name = name.strip()
        if sep and name and pwd:
            users[name] = pwd
    return users


def _load_secret() -> str:
    s = os.getenv("VG_SECRET", "").strip()
    if s:
        return s
    path = os.path.join(DATA_DIR, "vg_secret")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "r", encoding="utf-8") as f:
            s = f.read().strip()
        if s:
            return s
    except OSError:
        pass
    s = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
    except OSError:
        pass
    return s


VIP_USERS = _load_vip_users()
VG_SECRET = _load_secret()


class CreditStore:
    """عدّاد النقاط المستهلكة اليوم (يُحفظ في ملف ويتجدد تلقائيًا كل يوم).
    يُتتبَّع كل زائر بمفتاحين (كوكي دائم + IP) فلا تُصفَّر النقاط بمسح الكوكيز."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.data: Dict[str, Any] = {"day": self._day(), "used": {}}
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("used"), dict):
                self.data = loaded
        except (OSError, ValueError):
            pass

    @staticmethod
    def _day() -> int:
        return int((time.time() + VG_TZ_OFFSET) // 86400)

    def _roll(self) -> None:
        if self.data.get("day") != self._day():
            self.data = {"day": self._day(), "used": {}}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _used(self, keys: List[str]) -> int:
        return max([int(self.data["used"].get(k, 0)) for k in keys] or [0])

    def remaining(self, keys: List[str], daily: int) -> int:
        with self.lock:
            self._roll()
            return max(0, daily - self._used(keys))

    def try_charge(self, keys: List[str], cost: int, daily: int) -> bool:
        with self.lock:
            self._roll()
            if daily - self._used(keys) < cost:
                return False
            for k in keys:
                self.data["used"][k] = int(self.data["used"].get(k, 0)) + cost
            self._save()
            return True

    def refund(self, keys: List[str], cost: int) -> None:
        with self.lock:
            self._roll()
            for k in keys:
                self.data["used"][k] = max(0, int(self.data["used"].get(k, 0)) - cost)
            self._save()

    def reset_in(self) -> int:
        return int(86400 - ((time.time() + VG_TZ_OFFSET) % 86400))


CREDITS = CreditStore(os.path.join(DATA_DIR, "credits.json"))


# تقدير تقريبي للرام (MB) التي تحتاجها كل مهمة. عدّلها بعد مراقبة الاستهلاك الفعلي.
VIDEO_COST_MB = {"SD": 250, "HD": 350, "FULLHD": 500, "2K": 700, "4K": 900}
ASR_COST_MB = {"tiny": 300, "base": 400, "small": 700, "medium": 1500}
RAM_MARGIN_MB = max(0, _env_int("RAM_MARGIN_MB", 120))     # رام تظل فاضية دائمًا


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None          # الملف غير موجود أو قيمته "max"


def memory_mb():
    """يرجع (إجمالي، متاح) بالميجا حسب حد الحاوية (cgroup)، أو (None, None) لو تعذر القياس."""
    for max_f, cur_f, stat_f, key in (
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current",
         "/sys/fs/cgroup/memory.stat", "inactive_file"),
        ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes",
         "/sys/fs/cgroup/memory/memory.stat", "total_inactive_file"),
    ):
        total, used = _read_int(max_f), _read_int(cur_f)
        if total is None or used is None or total >= 1 << 50:
            continue
        try:
            with open(stat_f) as f:       # كاش الملفات يمكن للنظام استرجاعه فلا يُحسب
                for line in f:
                    k, v = line.split()
                    if k == key:
                        used -= int(v)
                        break
        except (OSError, ValueError):
            pass
        return total // 1048576, max(0, total - used) // 1048576
    try:
        with open("/proc/meminfo") as f:
            info = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in f}
        return info["MemTotal"], info["MemAvailable"]
    except (OSError, KeyError, ValueError, IndexError):
        return None, None


def release_memory() -> None:
    """يرجع الذاكرة المحررة لنظام التشغيل بعد انتهاء المهمة."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


class JobGate:
    """طابور ذكي: يبدأ المهمة حسب الرام المتاحة، وVIP يتقدم على العادي.
    مهمة واحدة تعمل دائمًا (حتى لا يقف الطابور)، والإضافية لا تبدأ إلا لو الرام تكفيها."""

    def __init__(self, limit: int):
        self.limit = limit          # سقف أقصى مهما كانت الرام
        self.running = 0
        self.reserved = 0           # مجموع تقديرات المهام الشغالة (لأنها لا تحجز رامها فورًا)
        self._heap: List[Any] = []
        self._seq = 0
        self._timer = None

    @property
    def waiting(self) -> int:
        return sum(1 for e in self._heap if not e[2].done())

    def _fits(self, cost: int) -> bool:
        if self.running == 0:
            return True
        if self.running >= self.limit:
            return False
        total, free = memory_mb()
        if total is None:
            return False
        return (free >= cost + RAM_MARGIN_MB
                and self.reserved + cost + RAM_MARGIN_MB <= total)

    def locked(self, cost: int = 500) -> bool:
        return bool(self._heap) or not self._fits(cost)

    def _start(self, cost: int) -> None:
        self.running += 1
        self.reserved += cost

    def _drain(self) -> None:
        while self._heap:
            _, _, fut, cost = self._heap[0]
            if fut.done():
                heapq.heappop(self._heap)
                continue
            if not self._fits(cost):
                break
            heapq.heappop(self._heap)
            self._start(cost)
            fut.set_result(None)
        if self._heap and self._timer is None:     # نعيد الفحص حتى لو لم تنتهِ أي مهمة
            self._timer = asyncio.get_running_loop().call_later(5, self._tick)

    def _tick(self) -> None:
        self._timer = None
        self._drain()

    def _release(self, cost: int) -> None:
        self.running -= 1
        self.reserved -= cost
        release_memory()
        self._drain()

    @asynccontextmanager
    async def slot(self, vip: bool = False, cost: int = 500):
        if not self.locked(cost):
            self._start(cost)
        else:
            fut = asyncio.get_running_loop().create_future()
            self._seq += 1
            heapq.heappush(self._heap, (0 if vip else 1, self._seq, fut, cost))
            self._drain()
            try:
                await fut
            except BaseException:
                if fut.done() and not fut.cancelled():
                    self._release(cost)      # كان قد حصل على الدور ثم أُلغي
                else:
                    self._heap = [e for e in self._heap if e[2] is not fut]
                    heapq.heapify(self._heap)
                    self._drain()
                raise
        try:
            yield
        finally:
            self._release(cost)


JOB_GATE = JobGate(MAX_CONCURRENT_JOBS)
_login_fails: Dict[str, List[float]] = {}


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def client_keys(request: Request) -> List[str]:
    return [f"u:{getattr(request.state, 'uid', '')}", f"ip:{client_ip(request)}"]


def _sign(payload: str) -> str:
    return hmac.new(VG_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def make_vip_token(user: str) -> str:
    payload = f"{user}|{int(time.time()) + VG_VIP_DAYS * 86400}"
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii") + "." + _sign(payload)


def read_vip(request: Request) -> Optional[str]:
    """اسم مستخدم VIP من الكوكي الموقَّع، أو None. حذف المستخدم من VIP_USERS يلغي دخوله فورًا."""
    if admin.is_admin(request):
        return "admin"
    token = request.cookies.get(VIP_COOKIE, "")
    try:
        b64, _, sig = token.partition(".")
        payload = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8")
        if not secrets.compare_digest(sig, _sign(payload)):
            return None
        user, _, exp = payload.rpartition("|")
        if int(exp) < time.time():
            return None
        if user.startswith("tt:"):            # VIP عبر تيك توك (موقَّع داخل الكوكي نفسه)
            return None if user[3:] in VG_TT_BLOCKLIST else user
        if user not in VIP_USERS:
            return None
        return user
    except Exception:
        return None


def vip_display(user: Optional[str]) -> Optional[str]:
    if user and user.startswith("tt:"):
        return "@" + user[3:]
    return user


def vg_info(request: Request) -> Dict[str, Any]:
    user = read_vip(request)
    vip = user is not None
    return {
        "vip": vip,
        "user": vip_display(user),
        "tiktok": {"min_followers": VG_TT_MIN_FOLLOWERS},
        "daily": VG_DAILY_POINTS,
        "remaining": VG_DAILY_POINTS if vip else CREDITS.remaining(client_keys(request), VG_DAILY_POINTS),
        "costs": VG_COSTS,
        "qualities": VG_ALL_QUALITIES if vip else VG_FREE_QUALITIES,
        "max_seconds": None if vip else VG_FREE_MAX_SECONDS,
        "reset_in": CREDITS.reset_in(),
        "queue": {"running": JOB_GATE.running, "waiting": JOB_GATE.waiting},
    }


def vg_charge(request: Request, cost_key: str) -> Dict[str, Any]:
    """يخصم نقاط العملية (VIP مجاني) ويرجع بيانات الخصم لاستردادها لو فشلت العملية."""
    if read_vip(request) is not None:
        return {"cost": 0, "keys": []}
    keys, cost = client_keys(request), VG_COSTS[cost_key]
    if not CREDITS.try_charge(keys, cost, VG_DAILY_POINTS):
        left = CREDITS.remaining(keys, VG_DAILY_POINTS)
        raise HTTPException(status_code=402, detail=f"نقاطك لا تكفي: العملية تحتاج {cost} نقطة والمتبقي {left}. تتجدد النقاط يوميًا، أو سجّل دخول VIP.")
    return {"cost": cost, "keys": keys}


def vg_refund(charge: Optional[Dict[str, Any]]) -> None:
    if charge and charge.get("cost"):
        CREDITS.refund(charge["keys"], charge["cost"])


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
    if not os.path.isfile(VG_WATERMARK_FILE):
        print("⚠️  تحذير: watermark.png غير موجود بجوار main.py — فيديوهات الحساب المجاني ستخرج بدون علامة مائية!")

    if db_store.ENABLED:
        try:
            await asyncio.to_thread(db_store.init_schema)
            await asyncio.to_thread(db_store.fail_stale_jobs)
            print("[DB] تخزين Neon جاهز.")
        except Exception as exc:
            print(f"[DB] تعذر تجهيز قاعدة البيانات: {exc}")

    if admin_videos is not None:
        asyncio.create_task(admin_videos.scheduler())   # المواعيد المجدولة

    async def purge_loop():
        while True:
            await asyncio.sleep(600)
            now = time.time()
            for sid, st in list(SESSIONS.items()):
                busy = st.busy()
                if not busy and now - st.last_seen > SESSION_TTL_SECONDS:
                    SESSIONS.pop(sid, None)
                    await asyncio.to_thread(st.destroy)
            if db_store.ENABLED:
                try:
                    await asyncio.to_thread(db_store.purge_old_exports)
                except Exception as exc:
                    print(f"[DB] فشل تنظيف الفيديوهات القديمة: {exc}")

    async def leave_loop():
        expired: List[Any] = []
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for sid, st in list(SESSIONS.items()):
                if st.left_at and now - st.left_at >= LEAVE_GRACE_SECONDS:
                    SESSIONS.pop(sid, None)
                    expired.append(st)
            for st in list(expired):
                st.request_cancel()
                if not st.busy():          # نمسح الملفات بعد توقف المهام فعلًا
                    expired.remove(st)
                    await asyncio.to_thread(st.destroy)

    task = asyncio.create_task(purge_loop())
    leave_task = asyncio.create_task(leave_loop())
    try:
        yield
    finally:
        task.cancel()
        leave_task.cancel()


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
    if APP_PASSWORD and request.url.path not in _PUBLIC_PATHS:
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
    back = SESSIONS.get(sid)
    if back is not None and request.method == "GET":
        back.left_at = None

    # معرّف دائم للجهاز (لحساب النقاط اليومية) منفصل عن كوكي الجلسة المؤقت.
    uid = request.cookies.get(UID_COOKIE, "")
    uid_new = not _SID_RE.match(uid)
    if uid_new:
        uid = uuid.uuid4().hex
    request.state.uid = uid

    response = await call_next(request)

    secure = _is_https(request)
    if is_new:
        response.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", secure=secure,
                            max_age=SESSION_TTL_SECONDS)
    if uid_new:
        response.set_cookie(UID_COOKIE, uid, httponly=True, samesite="lax", secure=secure,
                            max_age=365 * 86400)
    return response


# --- الخطوط الجاهزة: مجلد fonts بجوار main.py (أي ملف TTF/OTF يوضع فيه يظهر تلقائيًا في قائمة الاختيار) ---
def fonts_dir() -> str:
    """يدوّر على الخطوط (TTF/OTF): جنب main.py مباشرة، أو في مجلد التشغيل، أو /app، أو FONTS_DIR (أول مكان فيه خطوط)."""
    # الخطوط تُقرأ مباشرة من جنب main.py (بدون فولدر)؛ ولو فيه فولدر fonts يُستخدم كبديل
    cands = [os.getenv("FONTS_DIR", "").strip(), APP_DIR, os.getcwd(), "/app",
             os.path.join(APP_DIR, "fonts"), os.path.join(APP_DIR, "Fonts"),
             os.path.join(os.getcwd(), "fonts"), "/app/fonts"]
    first_existing = ""
    for c in cands:
        if not c or not os.path.isdir(c):
            continue
        first_existing = first_existing or c
        try:
            if any(n.lower().endswith((".ttf", ".otf")) for n in os.listdir(c)):
                return c
        except OSError:
            pass
    return first_existing or APP_DIR


DEFAULT_FONT_NAME = os.getenv("DEFAULT_FONT", "Amiri-Bold.ttf").strip()


def list_bundled_fonts() -> List[str]:
    try:
        names = [n for n in os.listdir(fonts_dir()) if n.lower().endswith((".ttf", ".otf")) and os.path.isfile(os.path.join(fonts_dir(), n))]
    except OSError:
        return []
    return sorted(names, key=lambda n: n.lower())


def bundled_font_path(name: Optional[str]) -> Optional[str]:
    """مسار خط جاهز بالاسم (يجب أن يكون موجودًا فعلًا في المجلد، ولا يقبل مسارات)."""
    if not name or name not in list_bundled_fonts():
        return None
    return os.path.join(fonts_dir(), name)


def default_font_path() -> Optional[str]:
    p = bundled_font_path(DEFAULT_FONT_NAME)
    if p:
        return p
    names = list_bundled_fonts()
    return os.path.join(fonts_dir(), names[0]) if names else None


def font_label(name: str) -> str:
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", os.path.splitext(name)[0])
    return re.sub(r"[-_]+", " ", base).strip()


# --- حالة كل مستخدم (جلسة مستقلة بدل المتغيرات العامة المشتركة) ---
class JobCancelled(BaseException):
    """إيقاف بطلب المستخدم (BaseException حتى لا تبتلعه except Exception)."""


class AppState:
    def __init__(self, sid: str):
        self.sid = sid
        self.uid = sid                           # معرّف الجهاز الدائم (مالك المشاريع في Neon)
        self.project_id: Optional[str] = None    # المشروع الحالي في قاعدة البيانات
        self.exports: Dict[str, str] = {}        # اسم الفيديو المصدّر -> معرّف الملف في التخزين
        self.last_seen = time.time()
        self.left_at: Optional[float] = None      # وقت الخروج من الصفحة
        self.cancel: set = set()                  # {"gen", "asr", "yt"}
        self.gen_task: Optional[asyncio.Task] = None
        self.root = os.path.join(SESSIONS_DIR, sid + "_" + uuid.uuid4().hex[:6])
        self.temp_dir = os.path.join(self.root, "temp")
        self.pexels_temp_dir = os.path.join(self.root, "pexels")
        self.output_dir = os.path.join(self.root, "videos")
        self.json_file_path: Optional[str] = None
        self.audio_file_path: Optional[str] = None
        self.font_file_path: Optional[str] = default_font_path()   # خط جاهز افتراضي (يمكن استبداله بالرفع أو بالاختيار)
        self.media_files: List[str] = []
        self.media_plan: Optional[List[float]] = None   # مدة كل خلفية بالثواني (من شريط الخلفيات)؛ None = تلقائي
        self.media_offsets: Optional[List[float]] = None  # بداية الجزء المستخدم من كل فيديو (بعد قص الخلفية بالموس)
        self.media_starts: Optional[List[float]] = None  # بداية كل خلفية بالثواني (الوضع اليدوي)؛ None = بالتتابع بدون فراغات
        self.audio_trim_stack: List[Dict[str, Any]] = []  # لقطات للتراجع عن قص الصوت
        self.extra_texts: List[Dict[str, Any]] = []
        self.next_extra_text_id: int = 1
        # صور النصوص المرسومة في المتصفح (الاستوديو) لتطابق المعاينة تمامًا؛ تُستخدم بدل رسم PIL عند الطلب
        self.overlay_dir = os.path.join(self.root, "overlays")
        self.text_overlays: Optional[Dict[str, Any]] = None
        self.pexels_api_key: str = os.getenv("PEXELS_API_KEY", "").strip()
        self.initialize_main_text()
        for d in (self.temp_dir, self.pexels_temp_dir, self.output_dir):
            os.makedirs(d, exist_ok=True)
        # --- حالة التفريغ التلقائي (Whisper) ---
        self.asr_status: Dict[str, Any] = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
        self.asr_words: List[Dict[str, Any]] = []
        self.asr_segments: List[Dict[str, Any]] = []
        self.asr_srt_text: str = ""
        # --- حالة استيراد يوتيوب ---
        self.yt_status: Dict[str, Any] = {"status": "idle", "message": "", "progress": 0}
        self.yt_job = None                                   # مهمة التنزيل الجارية (للإلغاء)
        self.yt_files: Dict[str, Dict[str, Any]] = {}        # الملفات الناتجة المتاحة للتنزيل على جهاز المستخدم
        self.yt_logs = collections.deque(maxlen=300)         # سطور سجل التنزيل (رقم، نص)
        self.yt_seq = 0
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
                or self.asr_status.get("status") == "processing"
                or self.yt_status.get("status") == "processing"
                or bool(getattr(self, "ai_cutting", False))
                or getattr(self, "audio_status", {}).get("status") == "processing")

    def request_cancel(self):
        if getattr(self, "audio_status", {}).get("status") == "processing":
            self.cancel.add("aud")
        for kind, status in (("gen", self.generation_status), ("asr", self.asr_status), ("yt", self.yt_status)):
            if status.get("status") == "processing":
                self.cancel.add(kind)
                status["message"] = "جاري الإيقاف…"
        if "gen" in self.cancel and self.gen_task and not self.gen_task.done():
            self.gen_task.cancel()      # run_ffmpeg يقتل عملية FFmpeg عند الإلغاء
        job = getattr(self, "yt_job", None)
        if "yt" in self.cancel and job is not None:
            job.cancel.set()            # تنزيل يوتيوب (محرك yt_server) بيوقف نفسه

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
                "glow_size": 0,
                "glow_hex": "#FFFFFF",
                "tashkeel_hex": "",
                "qcf2": False,          # خط المصحف QCF2 (كل صفحة بخطها وكل كلمة بجلايف)
                "qcf2_marker": True,    # إظهار علامة نهاية الآية مع QCF2
                "font_path_specific": ""
            }
            self.extra_texts.insert(0, main_text_config)


def db_project_id(state: "AppState") -> str:
    pid = db_store.ensure_project(state.uid, state.project_id)
    state.project_id = pid
    return pid


def db_persist(state: "AppState", items, replace_first: bool = False):
    """يرفع الملفات للتخزين في خيط خلفي (لا يبطّئ الاستجابة). items = [(kind, path), ...]"""
    if not db_store.ENABLED:
        return
    items = [(k, pth) for k, pth in items if pth and os.path.isfile(pth)]
    if not items:
        return

    def run():
        try:
            pid = db_project_id(state)
            for i, (kind, pth) in enumerate(items):
                db_store.save_file(pid, kind, pth, replace_kind=(replace_first and i == 0))
        except Exception as exc:
            print(f"[DB] تعذر حفظ الملفات: {exc}")
    import threading as _th
    _th.Thread(target=run, daemon=True).start()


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
    st.uid = getattr(request.state, "uid", sid)
    st.last_seen = time.time()
    return st

# ملف المرجع ثابت، ويوضع بجوار ملف تشغيل لوحة الفيديو.
FILTER_REFERENCE_PATH = transcript_filter.find_reference(os.path.dirname(os.path.abspath(__file__)))
_filter_surahs_cache = None


def get_filter_surahs():
    """تحميل السور من ملف المرجع مرة واحدة لاستخدامها في واجهة الفلترة."""
    global _filter_surahs_cache
    if not os.path.isfile(FILTER_REFERENCE_PATH):
        raise HTTPException(
            status_code=503,
            detail="ملف المصحف (quran-uthmani.sql أو ARQURAN.TXT) غير موجود. ضعه بجوار ملف main.py ثم أعد تشغيل اللوحة."
        )
    try:
        if _filter_surahs_cache is None:
            _filter_surahs_cache = transcript_filter.load_surahs(FILTER_REFERENCE_PATH)
        return _filter_surahs_cache
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"تعذر قراءة ملف المصحف: {exc}")


_HOME_NO_CACHE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


def _base_url(request: Request) -> str:
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{'https' if _is_https(request) else 'http'}://{host.split(',')[0].strip()}"


def _inject_site_meta(page: str, request: Request) -> str:
    """يحقن أيقونة الموقع (القمر) وبطاقة المشاركة (og:image) بروابط مطلقة في <head> الصفحة."""
    base = _base_url(request)
    m = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    title = _html.escape((m.group(1).strip() if m else SITE_NAME), quote=True)
    tags = "\n".join([
        f'<link rel="icon" href="{base}/favicon.ico" sizes="any">',
        f'<link rel="icon" type="image/png" sizes="192x192" href="{base}/icon-192.png">',
        f'<link rel="apple-touch-icon" href="{base}/apple-touch-icon.png">',
        f'<link rel="manifest" href="{base}/manifest.webmanifest">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{_html.escape(SITE_NAME, quote=True)}">',
        f'<meta property="og:title" content="{title}">',
        f'<meta property="og:image" content="{base}/og-image.png">',
        '<meta property="og:image:type" content="image/png">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{title}">',
        f'<meta name="twitter:image" content="{base}/og-image.png">',
    ])
    return re.sub(r"</head>", tags + "\n</head>", page, count=1, flags=re.I)


def _html_page(name: str, request: Optional[Request] = None, headers: Optional[Dict[str, str]] = None):
    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    if not os.path.isfile(html_path):
        raise HTTPException(status_code=404, detail=f"ملف {name} غير موجود بجوار ملف Python.")
    hdrs = headers if headers is not None else _HOME_NO_CACHE
    if request is None:
        return FileResponse(html_path, media_type="text/html", headers=hdrs)
    with open(html_path, "r", encoding="utf-8") as f:
        page = f.read()
    page = _inject_site_meta(page, request)
    if 'src="/sw.js"' not in page:          # سكربت التخزين المحلي والدعم لكل الصفحات
        page = page.replace("</head>", '<script src="/sw.js"></script></head>', 1)
    return HTMLResponse(page, headers=hdrs)


def _make_asset_handler(fname: str, mime: str):
    async def _handler():
        path = os.path.join(APP_DIR, fname)
        if not os.path.isfile(path):
            raise HTTPException(status_code=404, detail=f"ملف {fname} غير موجود بجوار main.py.")
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})
    return _handler


_MOBILE_UA = re.compile(r"Android|iPhone|iPad|iPod|Windows Phone|webOS|BlackBerry|Opera Mini|IEMobile|Mobile", re.I)


@app.get("/", include_in_schema=False)
async def home(request: Request):
    """الصفحة الرئيسية: الهاتف/التابلت يفتح mobile.html والكمبيوتر يفتح الاستوديو.
    ?view=mobile أو ?view=desktop يفرض أحدهما لهذا الطلب فقط (بدون كوكي دائم حتى لا يعلق الهاتف على صفحة الويب)."""
    view = request.query_params.get("view") or ""
    if view not in ("mobile", "desktop"):
        ch_mobile = request.headers.get("sec-ch-ua-mobile", "").strip() == "?1"
        is_mobile = ch_mobile or bool(_MOBILE_UA.search(request.headers.get("user-agent", "")))
        view = "mobile" if is_mobile else "desktop"
    resp = _html_page("mobile.html" if view == "mobile" else "studio.html", request)
    resp.headers["Vary"] = "User-Agent, Sec-CH-UA-Mobile"
    resp.headers["Accept-CH"] = "Sec-CH-UA-Mobile"
    resp.delete_cookie("view_pref")   # تنظيف الكوكي القديم الذي كان يثبّت صفحة الويب على الهاتف
    return resp


@app.get("/m", include_in_schema=False)
async def mobile_home(request: Request):
    """صفحة الهاتف مباشرةً."""
    return _html_page("mobile.html", request)


@app.get("/classic", include_in_schema=False)
async def classic_home(request: Request):
    """الواجهة القديمة بتبويباتها (للرجوع إليها عند الحاجة)."""
    return _html_page("index.html", request)


@app.get("/version", tags=["6. Status & Cleanup"])
async def app_version():
    return {"version": "Composition Studio V2 (server)", "interface": "tabbed-composition"}


@app.get("/health", tags=["6. Status & Cleanup"])
async def health_check():
    """فحص سريع للتأكد من أن الخادم يعمل."""
    return {"status": "ok", "message": "Video Generator API is running."}

# ---------------------------------------------------------------------------
# نقاط نظام VG: عرض الرصيد + دخول/خروج VIP + تقديم vg.js
# ---------------------------------------------------------------------------
class VipLogin(BaseModel):
    user: str = Field(..., max_length=64)
    password: str = Field(..., max_length=256)


@app.get("/vg.js", include_in_schema=False)
async def vg_script():
    path = os.path.join(APP_DIR, "vg.js")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="ملف vg.js غير موجود بجوار main.py.")
    return FileResponse(path, media_type="application/javascript", headers=_HOME_NO_CACHE)


@app.get("/tiktok_vip.js", include_in_schema=False)
async def tiktok_vip_script():
    path = os.path.join(APP_DIR, "tiktok_vip.js")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="ملف tiktok_vip.js غير موجود بجوار main.py.")
    return FileResponse(path, media_type="application/javascript", headers=_HOME_NO_CACHE)


@app.get("/sw.js", include_in_schema=False)
async def sw_script():
    return FileResponse(os.path.join(APP_DIR, "sw.js"), media_type="application/javascript", headers=_HOME_NO_CACHE)


@app.get("/guide.js", include_in_schema=False)
async def guide_script():
    path = os.path.join(APP_DIR, "guide.js")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="ملف guide.js غير موجود بجوار main.py.")
    return FileResponse(path, media_type="application/javascript", headers=_HOME_NO_CACHE)


@app.get("/guide-img/{n}", include_in_schema=False)
async def guide_image(n: int):
    """لقطات شرح التطبيق: ضع صور باسم 1 .. 6 (png/jpg/webp) داخل مجلد guide بجوار main.py."""
    for ext, mime in (("png", "image/png"), ("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("webp", "image/webp")):
        path = os.path.join(APP_DIR, "guide", f"{int(n)}.{ext}")
        if os.path.isfile(path):
            return FileResponse(path, media_type=mime, headers={"Cache-Control": "public, max-age=300"})
    raise HTTPException(status_code=404, detail="لا توجد لقطة لهذه الخطوة.")


@app.get("/credits", tags=["7. VG Credits"])
async def vg_credits(request: Request):
    """رصيد النقاط الحالي، الجودات المسموحة، التكاليف، وحالة الطابور."""
    return JSONResponse(content={**vg_info(request), "admin": admin.is_admin(request)}, headers={"Cache-Control": "no-store"})


@app.post("/auth/login", tags=["7. VG Credits"])
async def vg_login(request: Request, body: VipLogin):
    ip, now = client_ip(request), time.time()
    fails = [t for t in _login_fails.get(ip, []) if now - t < 600]
    _login_fails[ip] = fails
    if len(fails) >= 8:
        raise HTTPException(status_code=429, detail="محاولات دخول كثيرة. حاول بعد عدة دقائق.")
    if admin.KEY and all(secrets.compare_digest(v.strip().encode("utf-8"), admin.KEY.encode("utf-8")) for v in (body.user, body.password)):
        resp = JSONResponse({"ok": True, "user": "admin", "admin": True})
        resp.set_cookie(admin.COOKIE, admin.token(), httponly=True, samesite="strict",
                        secure=_is_https(request), max_age=12 * 3600)
        return resp
    name = body.user.strip()
    expected = VIP_USERS.get(name)
    ok = expected is not None and secrets.compare_digest(body.password.encode("utf-8"), expected.encode("utf-8"))
    if not ok:
        fails.append(now)
        raise HTTPException(status_code=401, detail="اسم المستخدم أو كلمة المرور غير صحيحة.")
    _login_fails.pop(ip, None)
    resp = JSONResponse({"ok": True, "user": name})
    resp.delete_cookie(admin.COOKIE)
    resp.set_cookie(VIP_COOKIE, make_vip_token(name), httponly=True, samesite="lax",
                    secure=_is_https(request), max_age=VG_VIP_DAYS * 86400)
    return resp


@app.post("/auth/logout", tags=["7. VG Credits"])
async def vg_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(VIP_COOKIE)
    resp.delete_cookie(admin.COOKIE)
    return resp


# ---------------------------------------------------------------------------
# VIP عبر تيك توك: يوزر التيك توك + كود داخل البايو (إثبات ملكية الحساب) + حد أدنى للمتابعين
# ---------------------------------------------------------------------------
_TT_USER_RE = re.compile(r"^[A-Za-z0-9_.]{2,24}$")
_TT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/124.0.0.0 Safari/537.36")
_tt_hits: Dict[str, List[float]] = {}


class TikTokBody(BaseModel):
    username: str = Field(..., max_length=120)


def tt_clean_username(raw: str) -> Optional[str]:
    """يقبل @user أو user أو رابط الحساب، ويرجع اليوزر بحروف صغيرة أو None."""
    u = (raw or "").strip()
    m = re.search(r"tiktok\.com/@([A-Za-z0-9_.]+)", u, re.I)
    if m:
        u = m.group(1)
    u = u.lstrip("@").strip()
    return u.lower() if _TT_USER_RE.match(u) else None


def tt_code(uid: str, username: str, bucket: int) -> str:
    """كود تحقق بدون تخزين: مشتق من جهاز المستخدم + اليوزر + نافذة زمنية (لا يمكن تخمينه بدون VG_SECRET)."""
    return "VG-" + _sign(f"tt|{uid}|{username}|{bucket}")[:6].upper()


def tt_valid_codes(uid: str, username: str) -> List[str]:
    b = int(time.time() // VG_TT_CODE_WINDOW)
    return [tt_code(uid, username, b), tt_code(uid, username, b - 1)]


def tt_parse_profile(page: str) -> Dict[str, Any]:
    """يستخرج البايو وعدد المتابعين من صفحة بروفايل تيك توك. يرفع LookupError لو الحساب غير موجود."""
    m = re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', page, re.S)
    if m:
        try:
            detail = json.loads(m.group(1)).get("__DEFAULT_SCOPE__", {}).get("webapp.user-detail", {})
        except ValueError:
            detail = {}
        info = detail.get("userInfo") or {}
        user = info.get("user") or {}
        if user:
            stats = info.get("stats") or {}
            v2 = info.get("statsV2") or {}
            fol = stats.get("followerCount", v2.get("followerCount"))
            if fol is not None:
                return {"bio": str(user.get("signature") or ""), "followers": int(fol),
                        "unique_id": str(user.get("uniqueId") or "")}
        if detail.get("statusCode") not in (None, 0):
            raise LookupError("not_found")
    sig = re.search(r'"signature":"((?:[^"\\]|\\.)*)"', page)
    fol = re.search(r'"followerCount":(\d+)', page)
    uid_ = re.search(r'"uniqueId":"([^"]+)"', page)
    if sig and fol:
        try:
            bio = json.loads('"' + sig.group(1) + '"')
        except ValueError:
            bio = sig.group(1)
        return {"bio": bio, "followers": int(fol.group(1)), "unique_id": uid_.group(1) if uid_ else ""}
    raise RuntimeError("parse_failed")


def tt_fetch_profile(username: str) -> Dict[str, Any]:
    proxies = {"http": VG_TT_PROXY, "https": VG_TT_PROXY} if VG_TT_PROXY else None
    r = requests.get(f"https://www.tiktok.com/@{username}", timeout=15, proxies=proxies,
                     headers={"User-Agent": _TT_UA, "Accept-Language": "en-US,en;q=0.9",
                              "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
    if r.status_code == 404:
        raise LookupError("not_found")
    if r.status_code != 200:
        raise RuntimeError(f"http_{r.status_code}")
    return tt_parse_profile(r.text)


def _tt_rate_limit(request: Request, per_ip: int = 20) -> None:
    ip, now = client_ip(request), time.time()
    hits = [t for t in _tt_hits.get(ip, []) if now - t < 600]
    if len(hits) >= per_ip:
        _tt_hits[ip] = hits
        raise HTTPException(status_code=429, detail="محاولات كثيرة. حاول بعد عدة دقائق.")
    hits.append(now)
    _tt_hits[ip] = hits


@app.post("/auth/tiktok/start", tags=["7. VG Credits"])
async def tt_start(request: Request, body: TikTokBody):
    """الخطوة 1: المستخدم يكتب يوزر تيك توك فيحصل على كود يضعه في البايو."""
    user = tt_clean_username(body.username)
    if not user:
        raise HTTPException(status_code=400, detail="اكتب يوزر تيك توك صحيح (حروف إنجليزية وأرقام و _ و . فقط).")
    if user in VG_TT_BLOCKLIST:
        raise HTTPException(status_code=403, detail="هذا الحساب غير مسموح له بالتسجيل.")
    _tt_rate_limit(request)
    return JSONResponse({"ok": True, "username": user, "code": tt_valid_codes(request.state.uid, user)[0],
                         "min_followers": VG_TT_MIN_FOLLOWERS, "minutes": VG_TT_CODE_WINDOW // 60},
                        headers={"Cache-Control": "no-store"})


@app.post("/auth/tiktok/verify", tags=["7. VG Credits"])
async def tt_verify(request: Request, body: TikTokBody):
    """الخطوة 2: نقرأ بروفايل تيك توك، نتأكد أن الكود في البايو، ثم نفحص عدد المتابعين، ثم نفعّل VIP."""
    user = tt_clean_username(body.username)
    if not user:
        raise HTTPException(status_code=400, detail="اكتب يوزر تيك توك صحيح.")
    if user in VG_TT_BLOCKLIST:
        raise HTTPException(status_code=403, detail="هذا الحساب غير مسموح له بالتسجيل.")
    _tt_rate_limit(request, per_ip=12)
    uid = request.state.uid
    try:
        prof = await asyncio.to_thread(tt_fetch_profile, user)
    except LookupError:
        raise HTTPException(status_code=404, detail="لم نجد حساب تيك توك بهذا اليوزر (أو الحساب غير متاح للعامة).")
    except Exception as exc:
        print(f"[tiktok] تعذر قراءة @{user}: {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=503, detail="تعذر قراءة حساب تيك توك الآن. انتظر دقيقة وحاول مرة أخرى.")
    if prof.get("unique_id") and prof["unique_id"].lower() != user:
        raise HTTPException(status_code=400, detail="اليوزر الذي ظهر من تيك توك لا يطابق ما كتبته. تأكد من كتابته بدقة.")

    bio = (prof.get("bio") or "").upper()
    if not any(code in bio for code in tt_valid_codes(uid, user)):
        raise HTTPException(status_code=400, detail="لم نجد الكود في البايو (السيرة الذاتية). تأكد أنك حفظته في حسابك ثم أعد المحاولة (قد يتأخر التحديث دقيقة).")

    followers = int(prof.get("followers", 0))
    if user not in VG_TT_TEST_ACCOUNTS and followers < VG_TT_MIN_FOLLOWERS:
        raise HTTPException(status_code=403, detail=(
            f"تم التحقق أنك صاحب الحساب ✓ لكن VIP يتطلب {VG_TT_MIN_FOLLOWERS:,} متابع على الأقل "
            f"(حسابك {followers:,}). التسجيل والاستخدام مجاني لكل الحسابات هنا: يمكنك المتابعة بالحساب المجاني."))

    resp = JSONResponse({"ok": True, "user": "@" + user, "followers": followers})
    resp.set_cookie(VIP_COOKIE, make_vip_token("tt:" + user), httponly=True, samesite="lax",
                    secure=_is_https(request), max_age=VG_VIP_DAYS * 86400)
    return resp


# ---------------------------------------------------------------------------
# هوية الموقع: أيقونة القمر + صورة المشاركة + manifest
# ---------------------------------------------------------------------------
for _path, (_fname, _mime) in _SITE_ASSETS.items():
    app.add_api_route(_path, _make_asset_handler(_fname, _mime), methods=["GET"], include_in_schema=False)


@app.get("/manifest.webmanifest", include_in_schema=False)
async def site_manifest():
    return JSONResponse({
        "name": SITE_NAME, "short_name": "VG", "start_url": "/", "display": "standalone", "lang": "ar", "dir": "rtl",
        "background_color": "#0b0d12", "theme_color": "#0b0d12",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    }, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=86400"})


# --- نماذج Pydantic للتحقق من صحة المدخلات ---
class TextSettingsUpdate(BaseModel):
    font_size: int = Field(..., gt=0, description="حجم الخط (يجب أن يكون أكبر من 0)")
    outline_size: int = Field(..., ge=0, description="سمك الحواف (0 أو أكبر)")
    text_hex: str = Field(..., pattern=r'^#[0-9a-fA-F]{6}$', description="لون النص بصيغة HEX (e.g., #FFFFFF)")
    outline_hex: str = Field(..., pattern=r'^#[0-9a-fA-F]{6}$', description="لون الحواف بصيغة HEX (e.g., #000000)")
    # التوهج (Glow): اختياري حتى تظل الواجهات القديمة تعمل بدون تعديل
    glow_size: Optional[int] = Field(None, ge=0, le=100, description="قوة/انتشار التوهج (0 = بدون توهج)")
    glow_hex: Optional[str] = Field(None, pattern=r'^#[0-9a-fA-F]{6}$', description="لون التوهج بصيغة HEX")
    # لون التشكيل (الحركات): اختياري؛ إن لم يُحدد أو كان فارغًا يأخذ لون النص نفسه
    tashkeel_hex: Optional[str] = Field(None, pattern=r'^(#[0-9a-fA-F]{6})?$', description="لون التشكيل بصيغة HEX (فارغ = نفس لون النص)")
    # خط المصحف QCF2: اختياري حتى تظل الواجهات القديمة تعمل
    qcf2: Optional[bool] = Field(None, description="استخدام خطوط QCF2 (مجمع الملك فهد) لرسم الآيات")
    qcf2_marker: Optional[bool] = Field(None, description="إظهار علامة نهاية الآية مع QCF2")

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
_MARKS_ONLY_RE = _re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u08D3-\u08FF]+")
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


_BASE_KEEP_SETS = [
    "",                                   # حذف كل الحركات
    "\u0651\u0670",                       # إبقاء الشدة وألف الخنجر
    "\u0651\u0670\u064E\u064F\u0650",    # + الفتحة والضمة والكسرة
]
_ANCHORS = {"right": "rm", "left": "lm", "center": "mm"}


def _anchor_xy(mode, x, w):
    return {"right": x + w / 2.0, "left": x - w / 2.0, "center": x}[mode]


def _pick_base(display_text, font, text_kwargs, full_w, size):
    """يختار نص الحروف (بدون الحركات أو مع بعضها) ومحاذاته بحيث يطابق النص الكامل بالبكسل."""
    pad = int(size)
    tw, th_ = int(full_w) + pad * 2, int(size * 2.4)
    cx_, cy_ = tw / 2.0, th_ / 2.0

    def mask(txt, mode):
        m = Image.new('L', (tw, th_), 0)
        ImageDraw.Draw(m).text((_anchor_xy(mode, cx_, full_w), cy_), txt, font=font, fill=255,
                               anchor=_ANCHORS[mode], **text_kwargs)
        return m.point(lambda v: 255 if v > 128 else 0)

    full = mask(display_text, "center")
    n_full = sum(full.histogram()[255:])
    best = (-1.0, display_text, "center")
    for keep in _BASE_KEEP_SETS:   # حذف كل الحركات أولًا؛ لا ننتقل لنسخة بحركات أكثر إلا إن لم تتطابق
        cand = _re.sub(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u08D3-\u08FF]",
                       lambda m: "".join(c for c in m.group(0) if c in keep), display_text)
        cbest = (-1.0, cand, "center", False)
        for mode in ("right", "left", "center"):
            bm = mask(cand, mode)
            n_b = sum(bm.histogram()[255:])
            inter = sum(ImageChops.multiply(bm, full).histogram()[255:])
            prec = inter / n_b if n_b else 1.0
            rec = inter / n_full if n_full else 1.0
            score = 2.0 * inter / (n_full + n_b) if (n_full + n_b) else 1.0   # Dice
            if score > cbest[0]:
                cbest = (score, cand, mode, prec >= 0.93 and rec >= 0.6)
        if cbest[3]:
            return cbest[1], cbest[2]
        if cbest[0] > best[0]:
            best = cbest[:3]
    return (best[1], best[2]) if best[0] >= 0.6 else (display_text, "center")


def create_text_image(text, output_path, width, height, font_size_value, outline_size_value, text_hex, outline_hex, x_ratio, y_ratio, font_path_to_use, glow_size_value=0, glow_hex="#FFFFFF", tashkeel_hex=""):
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

    # --- التوهج (Glow): قناع للنص ثم تغبيش غاوسي ثم تلوين، ويوضع خلف الحواف والنص ---
    glow_size_value = int(glow_size_value or 0)
    if glow_size_value > 0:
        mask = Image.new('L', (width, height), 0)
        mdraw = ImageDraw.Draw(mask)
        for index, line in enumerate(lines):
            mdraw.text((x, first_y + index * line_height), shape(line), font=font, fill=255,
                       anchor="mm", stroke_width=max(0, int(outline_size_value)), **text_kwargs)
        box = mask.getbbox()
        if box:
            sigma = max(0.5, glow_size_value / 2.0)  # يطابق text-shadow blur في المتصفح
            pad = int(sigma * 3) + 2
            l, t = max(0, box[0] - pad), max(0, box[1] - pad)
            r, b = min(width, box[2] + pad), min(height, box[3] + pad)
            blurred = mask.crop((l, t, r, b)).filter(ImageFilter.GaussianBlur(sigma))
            # طبقتان من الظل (مثل المعاينة) لتقوية الإضاءة: a2 = 1-(1-a)^2
            blurred = blurred.point(lambda v: int(255 * (1 - (1 - v / 255.0) ** 2)))
            rgb = tuple(int(glow_hex[i:i + 2], 16) for i in (1, 3, 5))
            glow_tile = Image.new('RGBA', blurred.size, rgb + (0,))
            glow_tile.putalpha(blurred)
            img.paste(glow_tile, (l, t))

    draw = ImageDraw.Draw(img)

    # لون التشكيل: إن اختلف عن لون النص نرسم الحروف بلون النص والحركات بلونها.
    tashkeel_hex = (tashkeel_hex or "").strip()
    split_marks = bool(tashkeel_hex) and tashkeel_hex.lower() != str(text_hex).lower()

    for index, line in enumerate(lines):
        display_text = shape(line)
        line_y = first_y + index * line_height
        for dx in range(-outline_size_value, outline_size_value + 1):
            for dy in range(-outline_size_value, outline_size_value + 1):
                if dx != 0 or dy != 0:
                    draw.text((x + dx, line_y + dy), display_text, font=font, fill=outline_hex, anchor="mm", **text_kwargs)
        if not split_marks:
            draw.text((x, line_y), display_text, font=font, fill=text_hex, anchor="mm", **text_kwargs)
            continue
        # النص كله (حروف + حركات) يُرسم كطبقة واحدة؛ الحركات = الفرق بينه وبين الحروف وحدها.
        # الحروف تُرسم من نفس نقطة البداية (الحافة اليسرى للنص الكامل) فلا تنزاح عن الحركات أبدًا،
        # وإن غيّر حذف الحركات تشكيل الخط (مثل لفظ الجلالة) نُبقي الحركات المؤثرة بلون النص بدل أن تتخلخل.
        full_w = measure(display_text)
        full_mask = Image.new('L', (width, height), 0)
        base_mask = Image.new('L', (width, height), 0)
        ImageDraw.Draw(full_mask).text((x, line_y), display_text, font=font, fill=255, anchor="mm", **text_kwargs)
        bdraw = ImageDraw.Draw(base_mask)
        words = display_text.split(' ')
        left0 = x - full_w / 2.0
        for k, wd in enumerate(words):   # مطابقة لكل كلمة على حدة فلا يتراكم أي فرق على باقي السطر
            if not wd:
                continue
            off = measure(' '.join(words[:k]) + ' ') if k else 0.0
            wl = measure(wd)
            if raqm:    # RTL: الكلمة الأولى عند الحافة اليمنى
                right = left0 + full_w - off
                left = right - wl
            else:       # النص المرتب بصريًا يُرسم من اليسار
                left = left0 + off
                right = left + wl
            btxt, mode = _pick_base(wd, font, text_kwargs, wl, font_size_value)
            px = {"right": right, "left": left, "center": (left + right) / 2.0}[mode]
            bdraw.text((px, line_y), btxt, font=font, fill=255, anchor=_ANCHORS[mode], **text_kwargs)
        # تكبير قناع الحروف قليلًا حتى لا تبقى هالة على حواف الحروف
        base_wide = base_mask.point(lambda v: min(255, v * 3))
        marks_mask = ImageChops.subtract(full_mask, base_wide)
        img.paste(Image.new('RGBA', (width, height), tashkeel_hex), (0, 0), marks_mask)
        img.paste(Image.new('RGBA', (width, height), text_hex), (0, 0), base_mask)
    img.save(output_path)


def missing_required_files(state) -> List[str]:
    """أسماء الملفات الناقصة لتوليد الفيديو (بالعربية) لتظهر للمستخدم بدقة."""
    out = []
    if not state.audio_file_path or not os.path.isfile(state.audio_file_path):
        out.append("ملف الصوت")
    if not state.json_file_path or not os.path.isfile(state.json_file_path):
        out.append("ملف JSON (النصوص والتوقيت)")
    # الخلفيات اختيارية: بدونها يُستخدم لون أسود
    if not state.font_file_path or not os.path.isfile(state.font_file_path):
        out.append("الخط الافتراضي (TTF/OTF)")
    return out


# ---------------------------------------------------------------------------
# توليد الفيديو على دفعات صغيرة (ذاكرة ثابتة حتى 4K على سيرفر 1GB) + التأثيرات
# ---------------------------------------------------------------------------
TEXT_EFFECTS = {"none", "fade", "slide_up", "slide_down", "slide_left", "slide_right"}
IMAGE_EFFECTS = {"none", "zoom_in", "zoom_out", "pan_left", "pan_right"}
CHUNK_SECONDS = max(4, _env_int("CHUNK_SECONDS", 15))      # أقصى طول للدفعة الواحدة
CHUNK_MAX_SEGS = max(1, _env_int("CHUNK_MAX_SEGS", 6))     # أقصى عدد مقاطع نصية في الدفعة
CHUNK_MAX_BG = max(1, _env_int("CHUNK_MAX_BG", 2))         # أقصى عدد خلفيات (صور/فيديوهات) مفتوحة معًا
IMAGE_XFADE = 0.5                                          # مدة المزج الافتراضية بين خلفيتين (ث) — تُضبط من الواجهة
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
DEFAULT_IMAGE_SECONDS = 5.0                                # مدة الصورة الافتراضية في الوضع اليدوي


def is_image_path(path: str) -> bool:
    return str(path).lower().endswith(IMAGE_EXTS)


def x264_params(width: int, height: int) -> str:
    """إعدادات x264 مقتصدة في الرام: 2K/4K أخف بكثير (بدون lookahead/B-frames)."""
    threads = FFMPEG_THREADS if FFMPEG_THREADS > 0 else 2
    if width * height >= 2560 * 1440:
        return f"threads={threads}:sliced-threads=1:rc-lookahead=0:mbtree=0:ref=1:bframes=0:sync-lookahead=0"
    return f"threads={threads}:rc-lookahead=10:ref=2:bframes=2:sync-lookahead=0"


def crop_text_png(path: str):
    """يقصّ صورة النص على حدود الكتابة فقط (يوفّر ذاكرة هائلة على 4K) ويرجع (x, y) أو None إن كانت فارغة."""
    with Image.open(path) as im:
        im = im.convert("RGBA")
        bbox = im.getchannel("A").getbbox()
        if not bbox:
            return None
        pad = 2
        left, top = max(0, bbox[0] - pad), max(0, bbox[1] - pad)
        right, bottom = min(im.width, bbox[2] + pad), min(im.height, bbox[3] + pad)
        im.crop((left, top, right, bottom)).save(path)
    return left, top


def plan_chunks(seg_times: List, nf: int, fps: int, no_cut: Optional[List] = None, bg_times: Optional[List] = None) -> List:
    """يقسم الفيديو إلى نوافذ (إطار بداية، إطار نهاية) بحدود زمنية وعدد مقاطع نصية.
    no_cut: فترات (a, b) لا يُقطع داخلها حتى لا تبدأ دفعة في منتصف تلاشٍ (fade)."""
    no_cut = no_cut or []
    chunks, f0 = [], 0
    while f0 < nf:
        t0 = f0 / fps
        f1 = min(nf, f0 + int(CHUNK_SECONDS * fps))
        t1 = f1 / fps
        overlapping = sorted(e for (s_, e) in seg_times if e > t0 and s_ < t1)
        if len(overlapping) > CHUNK_MAX_SEGS:
            f1 = max(f0 + 1, min(f1, int(math.ceil(overlapping[CHUNK_MAX_SEGS - 1] * fps))))
        bg_ov = sorted(e for (s_, e) in (bg_times or []) if e > t0 and s_ < f1 / fps)
        if len(bg_ov) > CHUNK_MAX_BG:   # لا أكثر من خلفيتين مفتوحتين معًا (يوفّر ذاكرة على 4K)
            f1 = max(f0 + 1, min(f1, int(math.ceil(bg_ov[CHUNK_MAX_BG - 1] * fps))))
        moved = True
        while moved and f1 < nf:
            moved = False
            for a, b in no_cut:
                if a + 1e-6 < f1 / fps < b - 1e-6:
                    f1 = min(nf, int(math.ceil(b * fps)))
                    moved = True
        chunks.append((f0, f1))
        f0 = f1
    return chunks


def text_fx_chain(effect: str, d: float, s: float, e: float, t0: float, t1: float, fps: int,
                  x0: int, y0: int, height: int, width: int):
    """سلسلة فلاتر نص مقطع داخل نافذة [t0,t1): كل الأزمنة محلية للنافذة، والتأثير متصل بين النوافذ."""
    d = max(0.05, min(float(d), (e - s) / 2.5))
    ls, le = max(s, t0) - t0, min(e, t1) - t0
    n = int(math.ceil(max(0.0, le - ls) * fps)) + 2
    vf = f"format=rgba,loop=loop={n}:size=1,setpts=N/({fps}*TB)+{ls:.4f}/TB"
    if s + d > t0:
        vf += f",fade=t=in:st={s - t0:.4f}:d={d:.4f}:alpha=1"
    if e - d < t1:
        vf += f",fade=t=out:st={e - d - t0:.4f}:d={d:.4f}:alpha=1"
    x, y = str(x0), str(y0)
    ease = f"pow(1-min(1,max(0,(t-({s - t0:.4f}))/{d:.4f})),2)"
    if effect == "slide_up":
        y = f"{y0}+{height * 0.06:.1f}*{ease}"
    elif effect == "slide_down":
        y = f"{y0}-{height * 0.06:.1f}*{ease}"
    elif effect == "slide_left":
        x = f"{x0}+{width * 0.08:.1f}*{ease}"
    elif effect == "slide_right":
        x = f"{x0}-{width * 0.08:.1f}*{ease}"
    return vf, x, y


def bg_fade_filters(it: Dict[str, Any], t0: float, t1: float) -> List[str]:
    """مزج الدخول/الخروج (alpha) لخلفية داخل نافذة [t0,t1). يرجع [] لو الخلفية بلا مزج."""
    fin, fout = it.get("fin", 0.0), it.get("fout", 0.0)
    if fin <= 0 and fout <= 0:
        return []
    b0, b1x = it["b0"], it["b1"]
    out = ["format=yuva420p"]
    if fin > 0 and b0 + fin > t0:
        out.append(f"fade=t=in:st={b0 - t0:.4f}:d={fin:.3f}:alpha=1")
    if fout > 0 and b1x - fout < t1:
        out.append(f"fade=t=out:st={b1x - fout - t0:.4f}:d={fout:.3f}:alpha=1")
    return out


def bg_image_chain(idx: int, label: str, it: Dict[str, Any], t0: float, t1: float, w: int, h: int, fps: int,
                   scale_filter: str, effect: str) -> str:
    """خلفية صورة داخل نافذة: Ken Burns متصل بين النوافذ + مزج تدريجي. إدخال الصورة إطار واحد (بلا -loop)."""
    b0, b1x = it["b0"], it["b1"]
    gs, ge = max(b0, t0), min(b1x, t1)
    ls = gs - t0
    n = max(1, int(round((ge - gs) * fps)))
    off = int(round((gs - b0) * fps))
    total = max(2, int(round((b1x - b0) * fps)))
    parts = [f"[{idx}:v]{scale_filter}"]
    if effect in IMAGE_EFFECTS and effect != "none":
        k = 2 if max(w, h) <= 1280 else (1.5 if max(w, h) <= 1920 else (1.2 if max(w, h) <= 2560 else 1.0))
        cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
        if effect == "zoom_in":
            z, x, y = f"1+0.15*(on+{off})/{total}", cx, cy
        elif effect == "zoom_out":
            z, x, y = f"1.15-0.15*(on+{off})/{total}", cx, cy
        elif effect == "pan_left":
            z, x, y = "1.12", f"(iw-iw/zoom)*(on+{off})/{total}", cy
        else:
            z, x, y = "1.12", f"(iw-iw/zoom)*(1-(on+{off})/{total})", cy
        if k > 1.0:
            parts.append(f"scale=trunc(iw*{k}/2)*2:trunc(ih*{k}/2)*2")
        parts.append(f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={fps}")
    else:
        parts.append(f"loop=loop={n}:size=1")
    parts.append(f"setpts=N/({fps}*TB)+{ls:.4f}/TB")
    fades = bg_fade_filters(it, t0, t1)
    parts.extend(fades if fades else ["format=yuv420p"])
    return ",".join(parts) + f"[{label}]"


def plan_bg_items(raw: List, audio_duration: float, fade_on: bool, fade_dur: float, src_durs: List[float], kinds: List[str],
                  dip: bool = False) -> List[Dict[str, Any]]:
    """يحوّل جدول الخلفيات الخام [(رقم الملف, بداية, نهاية)] إلى عناصر جاهزة للترميز.
    - المزج تدريجي: كل خلفية تظهر تدريجيًا عند بدايتها فوق السابقة (تذوب السابقة تحتها)؛
      وتختفي تدريجيًا في نهايتها إلا لو تلتها خلفية مباشرة (هي اللي بتغطيها).
    - dip=True (عبر الأسود): كل خلفية تختفي تدريجيًا للأسود ثم تظهر التالية تدريجيًا من الأسود (بدون تداخل).
    - الفراغات بين الخلفيات (الوضع اليدوي) تبقى سوداء."""
    xf = max(0.1, min(5.0, float(fade_dur or IMAGE_XFADE)))
    items: List[Dict[str, Any]] = []
    n = len(raw)
    for j, r_ in enumerate(raw):
        mi, s_, e_ = r_[0], r_[1], r_[2]
        off0 = float(r_[3]) if len(r_) > 3 else 0.0
        s_, e_ = max(0.0, s_), min(e_, audio_duration)
        if e_ - s_ <= 0.02:
            continue
        dur = e_ - s_
        fin = min(xf, dur / 2.0) if fade_on else 0.0
        fout, ext = (min(xf, dur / 2.0) if fade_on else 0.0), e_
        if fade_on and not dip and j + 1 < n:
            ns, ne = raw[j + 1][1], raw[j + 1][2]
            if ns <= e_ + 0.05 and ne - ns > 0.02:      # تلتها خلفية مباشرة: هي اللي تغطيها بالمزج
                nfin = min(xf, (min(ne, audio_duration) - ns) / 2.0)
                ext, fout = min(audio_duration, max(e_, ns + nfin)), 0.0
        items.append({"mi": mi, "kind": kinds[mi], "b0": s_, "b1": ext, "fin": fin, "fout": fout, "src_dur": src_durs[mi], "off": off0})
    return items


def build_video_items(mode: str, durs: List[float], clip_len: float, total: float) -> List:
    """جدول عرض الفيديوهات: (رقم الملف, بداية عامة, نهاية عامة, مدة الملف)."""
    n, items, t, i = len(durs), [], 0.0, 0
    while t < total - 1e-6:
        d = durs[i % n]
        length = clip_len if mode == "sequence" else d
        items.append((i % n, t, min(t + length, total), d))
        t += length
        i += 1
    return items


def build_chunk_cmd(f0: int, f1: int, out_path: str, c: Dict[str, Any]) -> List[str]:
    """أمر ffmpeg لنافذة واحدة من الفيديو (فيديو فقط، الصوت يُضاف في النهاية)."""
    fps, w, h = c["fps"], c["w"], c["h"]
    t0, t1 = f0 / fps, f1 / fps
    length = t1 - t0
    inputs: List[str] = []
    parts: List[str] = [f"color=c=black:s={w}x{h}:r={fps}:d={length:.4f},format=yuv420p[base]"]
    count = {"in": 0, "lab": 0}

    def add_input(path: str, pre: Optional[List[str]] = None) -> int:
        inputs.extend((pre or []) + ["-i", path])
        count["in"] += 1
        return count["in"] - 1

    cur = "[base]"

    def overlay(stream: str, opts: str) -> None:
        nonlocal cur
        count["lab"] += 1
        nxt = f"[o{count['lab']}]"
        # عند تفعيل Bloom نركّب الطبقات بصيغة RGB (gbrp) بدل yuv420p: التركيب بـ 4:2:0 يُضعف ألوان
        # النص الرفيع المشبع (كالأحمر) قبل العتبة فيقل توهجه عن المعاينة.
        _fmt = ":format=gbrp" if int(c.get("bloom", 0) or 0) > 0 else ""
        parts.append(f"{cur}{stream}overlay={opts}{_fmt}{nxt}")
        cur = nxt

    # ---- الخلفية (صور وفيديوهات معًا؛ الفراغات تبقى سوداء من الطبقة الأساسية) ----
    for k, it in enumerate(c["bg_items"]):
        b0, b1x = it["b0"], it["b1"]
        if b1x <= t0 or b0 >= t1:
            continue
        gs, ge = max(b0, t0), min(b1x, t1)
        if it["kind"] == "image":
            idx = add_input(c["media"][it["mi"]])
            parts.append(bg_image_chain(idx, f"bg{k}", it, t0, t1, w, h, fps, c["scale_filter"], c["image_effect"]))
            overlay(f"[bg{k}]", f"0:0:enable='between(t,{gs - t0:.4f},{ge - t0:.4f})'")
        else:
            span_len, ls = ge - gs, gs - t0
            src_off = max(0.0, min(gs - b0 + it.get("off", 0.0), max(0.0, it["src_dur"] - 0.1)))
            pre = ["-ss", f"{src_off:.3f}"] if src_off > 0.01 else []
            idx = add_input(c["media"][it["mi"]], pre)
            chain = (f"[{idx}:v]fps={fps},{c['scale_filter']},format=yuv420p,"
                     f"tpad=stop_mode=clone:stop_duration={span_len:.3f},trim=duration={span_len:.4f},"
                     f"setpts=PTS-STARTPTS+{ls:.4f}/TB")
            fades = bg_fade_filters(it, t0, t1)
            parts.append(",".join([chain] + fades) + f"[vid{k}]")
            overlay(f"[vid{k}]", f"0:0:enable='between(t,{ls:.4f},{ls + span_len:.4f})'")

    # ---- نصوص المقاطع ----
    for seg in c["segs"]:
        s, e = seg["start"], seg["end"]
        if e <= t0 or s >= t1:
            continue
        idx = add_input(seg["png"])
        ls, le = max(s, t0) - t0, min(e, t1) - t0
        if c["text_effect"] != "none":
            vf, ox, oy = text_fx_chain(c["text_effect"], c["text_dur"], s, e, t0, t1, fps, seg["x"], seg["y"], h, w)
            parts.append(f"[{idx}:v]{vf}[tx{idx}]")
            overlay(f"[tx{idx}]", f"x='{ox}':y='{oy}':enable='between(t,{ls:.4f},{le:.4f})'")
        else:
            overlay(f"[{idx}:v]", f"x={seg['x']}:y={seg['y']}:enable='between(t,{ls:.4f},{le:.4f})'")

    # ---- نصوص إضافية ثابتة ----
    for ex in c["extras"]:
        idx = add_input(ex["png"])
        overlay(f"[{idx}:v]", f"x={ex['x']}:y={ex['y']}")

    # ---- تأثير جوّي (ثلج/مطر/...): حلقة مرسومة مسبقًا تُدمج بوضع screen (بصيغة RGB) قبل التوهج ----
    amb = c.get("amb")
    if amb:
        _o = (f0 % amb["n"]) / fps                      # موضع هذه الدفعة داخل الحلقة
        _out = "gbrp" if int(c.get("bloom", 0) or 0) > 0 else "yuv420p"
        aidx = add_input(amb["path"], ["-stream_loop", "-1"])
        count["lab"] += 1
        nxt = f"[o{count['lab']}]"
        parts.append(f"[{aidx}:v]trim=start={_o:.4f},setpts=PTS-STARTPTS,format=gbrp[amb{aidx}]")
        parts.append(f"{cur}format=gbrp[ambb{aidx}]")
        parts.append(f"[ambb{aidx}][amb{aidx}]blend=all_mode=screen:shortest=1,format={_out}{nxt}")
        cur = nxt

    # ---- توهج (Bloom) على الفيديو كله: خلفية + نصوص معًا ----
    bloom = int(c.get("bloom", 0) or 0)
    if bloom > 0:
        s_ = max(1, min(100, bloom)) / 100.0
        q = 4                                                   # نغبّش نسخة مصغّرة (أسرع بكثير وأنعم)
        sig_w = w * (0.010 + 0.040 * s_) / q                    # هالة واسعة
        sig_t = w * (0.003 + 0.008 * s_) / q                    # هالة ضيقة قريبة من الحواف
        gain = 1 + 3.2 * s_                                     # تضخيم الإضاءة (شدة التوهج)
        opacity = min(1.0, 0.35 + 0.65 * s_)
        # عتبة خطية دقيقة (نفس معاينة المتصفح): صفر تحت 50% من السطوع وتصل للكامل عند 83% — بدون تنعيم curves
        th = "lutrgb=r='clip(val*3.03-386.3,0,255)':g='clip(val*3.03-386.3,0,255)':b='clip(val*3.03-386.3,0,255)'"
        gx = f"clip(val*{gain:.2f},0,255)"
        # مهم: العتبة تُطبَّق على الدقة الكاملة *قبل* التصغير (مثل المعاينة: عتبة ثم تغبيش).
        # لو صغّرنا أولًا فإن النص الرفيع يمتزج مع الأسود فيهبط سطوعه تحت العتبة ويختفي توهجه،
        # بينما الخلفيات الكبيرة الساطعة فقط تبقى فوق العتبة.
        parts.append(f"{cur}format=gbrp,split=2[bl_a][bl_s]")
        parts.append(f"[bl_s]{th},scale={max(2, w // q)}:{max(2, h // q)}:flags=area,split=2[bl_s1][bl_s2]")
        parts.append(f"[bl_s1]gblur=sigma={max(1.0, sig_t):.2f}:steps=2[bl_t]")
        parts.append(f"[bl_s2]gblur=sigma={max(1.0, sig_w):.2f}:steps=2[bl_w]")
        parts.append(f"[bl_t][bl_w]blend=all_mode=addition,lutrgb=r='{gx}':g='{gx}':b='{gx}',scale={w}:{h}:flags=bilinear[bl_c]")
        parts.append(f"[bl_a][bl_c]blend=all_mode=screen:all_opacity={opacity:.3f},format=yuv420p[bloomed]")
        cur = "[bloomed]"

    # ---- علامة مائية (القمر) للحساب المجاني: آخر طبقة فوق كل شيء وبعد التوهج ----
    wm = c.get("watermark")
    if wm:
        widx = add_input(wm)
        wm_h = max(24, int(min(w, h) * 0.13))
        mg = max(8, int(min(w, h) * 0.025))
        wx = f"{mg}" if VG_WATERMARK_POS in ("tl", "bl") else f"main_w-overlay_w-{mg}"
        wy = f"{mg}" if VG_WATERMARK_POS in ("tl", "tr") else f"main_h-overlay_h-{mg}"
        parts.append(f"[{widx}:v]format=rgba,scale=-1:{wm_h},colorchannelmixer=aa={VG_WATERMARK_OPACITY:.2f}[wm]")
        parts.append(f"{cur}[wm]overlay=x={wx}:y={wy}[wmk]")
        cur = "[wmk]"

    nf = f1 - f0
    return ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", "-stats_period", "1", "-nostats",
            *inputs, "-filter_complex", ";".join(parts), "-map", cur, "-frames:v", str(nf),
            "-c:v", "libx264", "-preset", FFMPEG_PRESET, "-x264-params", c["x264"],
            "-pix_fmt", "yuv420p", "-r", str(fps), "-f", "matroska", out_path]


admin_videos = None   # يتحمّل في آخر الملف


async def _do_generate_video_impl(state: "AppState", output_filename: str, design: str, quality: str, fps: int, scale_mode: str, video_mode: str, video_clip_duration: int, fx: Optional[Dict[str, Any]] = None, vip: bool = False):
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
    try:
        image_fade_dur = max(0.1, min(5.0, float(fx.get("image_fade_dur", IMAGE_XFADE))))
    except (TypeError, ValueError):
        image_fade_dur = IMAGE_XFADE
    fade_dip = fx.get("fade_style") == "dip"      # cross (ذوبان) | dip (عبر الأسود)
    try:
        bloom = max(0, min(100, int(fx.get("bloom", 0))))
    except (TypeError, ValueError):
        bloom = 0
    print(f"[Bloom v4 - عتبة قبل التصغير] قوة توهج الفيديو كله = {bloom}")

    state.generation_status = {"status": "processing", "message": "Reading input files...", "filename": output_filename}
    # لقطة المشروع لمحفظة الأدمن
    lib_snap = None
    if admin_videos is not None and getattr(state, "lib_save", False):
        lib_snap = admin_videos.snapshot(state, {
            **fx, "design": design, "quality": quality, "fps": fps, "scale_mode": scale_mode,
            "video_mode": video_mode, "video_clip_duration": video_clip_duration})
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
        if not run_media_files:    # بدون خلفيات: صورة سوداء بمقاس الفيديو (باقي المسار يتعامل معها كخلفية صورة عادية)
            _black = os.path.join(run_temp_dir, "black_bg.png")
            await asyncio.to_thread(lambda: Image.new("RGB", (width, height), (0, 0, 0)).save(_black))
            run_media_files.append(_black)
    except (FileNotFoundError, TypeError) as e:
        state.generation_status = {"status": "failed", "message": f"Error copying required files to temp directory: {e}", "filename": output_filename}
        return

    # 1. إنشاء صور النصوص (تُقصّ على حدود الكتابة لتقليل الذاكرة)
    state.generation_status = {"status": "processing", "message": "جاري تجهيز صور النصوص...", "filename": output_filename, "progress": 5}
    main_text_settings = next((item for item in state.extra_texts if item['id'] == 0), None)
    if not main_text_settings:
        state.generation_status = {"status": "failed", "message": "Main text settings not initialized.", "filename": output_filename}
        shutil.rmtree(run_temp_dir, ignore_errors=True)
        return

    overlays = state.text_overlays if fx.get("use_overlays") else None
    if overlays and (overlays.get("width"), overlays.get("height")) != (width, height):
        print(f"[النص] أبعاد صور الاستوديو {overlays.get('width')}x{overlays.get('height')} لا تطابق {width}x{height}؛ سيُستخدم الرسم من السيرفر.")
        overlays = None
    used_ov = 0

    def _ov_copy(kind, key, dest_png):
        """ينسخ صورة الاستوديو الجاهزة ويرجع (x, y) أو None إن لم توجد."""
        if not overlays:
            return None
        table = overlays.get(kind, {})
        ent = table.get(key) or (table.get(key.strip()) if isinstance(key, str) else None)
        if not ent or not os.path.isfile(ent["path"]):
            return None
        shutil.copyfile(ent["path"], dest_png)
        return ent["x"], ent["y"]

    seg_items = []
    try:
        # خط المصحف QCF2: نحوّل كل المقاطع (بالترتيب) إلى كلمات جلايف مرة واحدة
        qcf_runs = None
        if qcf2 is not None and main_text_settings.get('qcf2'):
            _q = await asyncio.to_thread(qcf2.get_qcf2)
            if _q is not None:
                qcf_runs = await asyncio.to_thread(_q.resolve_sequence, [str(sg.get("text", "")) for sg in data])
            else:
                print("[QCF2] غير متاح، سيُستخدم الخط العادي:", qcf2.last_error())
        for i, segment in enumerate(data):
            png = os.path.join(run_temp_dir, f"main_text_{i}.png")
            main_font_to_use = main_text_settings['font_path_specific'] or run_font_path
            ov_pos = _ov_copy("main", str(segment.get("text", "")), png)
            if ov_pos:
                used_ov += 1
                seg_items.append({"start": min(segment['start'], audio_duration), "end": min(segment['end'], audio_duration),
                                  "png": png, "x": ov_pos[0], "y": ov_pos[1]})
                continue
            _runs = qcf_runs[i] if qcf_runs else None
            if _runs:
                if main_text_settings.get('qcf2_marker') is False:
                    _runs = [w for w in _runs if not w.get('m')]
                try:
                    await asyncio.to_thread(qcf2.create_qcf2_image, _runs, png, width, height, main_text_settings['font_size'], main_text_settings['outline_size'], main_text_settings['text_hex'], main_text_settings['outline_hex'], main_text_settings['x_ratio'], main_text_settings['y_ratio'], main_text_settings.get('glow_size', 0), main_text_settings.get('glow_hex', '#FFFFFF'))
                    pos = await asyncio.to_thread(crop_text_png, png)
                    if pos:
                        seg_items.append({"start": min(segment['start'], audio_duration), "end": min(segment['end'], audio_duration),
                                          "png": png, "x": pos[0], "y": pos[1]})
                    continue
                except Exception as _qe:    # خط صفحة ناقص مثلًا: نرجع للرسم العادي لهذا المقطع
                    print(f"[QCF2] تعذر رسم المقطع {i}: {_qe}")
            await asyncio.to_thread(create_text_image, segment["text"], png, width, height, main_text_settings['font_size'], main_text_settings['outline_size'], main_text_settings['text_hex'], main_text_settings['outline_hex'], main_text_settings['x_ratio'], main_text_settings['y_ratio'], main_font_to_use, main_text_settings.get('glow_size', 0), main_text_settings.get('glow_hex', '#FFFFFF'), main_text_settings.get('tashkeel_hex', ''))
            pos = await asyncio.to_thread(crop_text_png, png)
            if pos:
                seg_items.append({"start": min(segment['start'], audio_duration), "end": min(segment['end'], audio_duration),
                                  "png": png, "x": pos[0], "y": pos[1]})
            if i % 10 == 0:
                state.generation_status["progress"] = 5 + int(20 * i / max(1, len(data)))

        extra_items = []
        for item in state.extra_texts:
            if not item['is_main']:
                png = os.path.join(run_temp_dir, f"extra_text_{item['id']}.png")
                font_to_use = item['font_path_specific'] or run_font_path
                ov_pos = _ov_copy("extra", str(item['id']), png)
                if ov_pos:
                    used_ov += 1
                    extra_items.append({"png": png, "x": ov_pos[0], "y": ov_pos[1]})
                    continue
                await asyncio.to_thread(create_text_image, item['text'], png, width, height, item['font_size'], item['outline_size'], item['text_hex'], item['outline_hex'], item['x_ratio'], item['y_ratio'], font_to_use, item.get('glow_size', 0), item.get('glow_hex', '#FFFFFF'), item.get('tashkeel_hex', ''))
                pos = await asyncio.to_thread(crop_text_png, png)
                if pos:
                    extra_items.append({"png": png, "x": pos[0], "y": pos[1]})
        if overlays:
            print(f"[النص] استُخدمت {used_ov} صورة نص من الاستوديو (مطابقة للمعاينة).")
    except Exception as e:
        state.generation_status = {"status": "failed", "message": f"Error creating text image: {e}", "filename": output_filename}
        shutil.rmtree(run_temp_dir, ignore_errors=True)
        return

    # 2. خطة الخلفية
    fps = max(1, int(fps))
    nf = max(1, int(math.ceil(audio_duration * fps - 1e-6)))
    scale_filter = (f"scale='if(gte(iw/ih,{width}/{height}),-1,{width})':'if(gte(iw/ih,{width}/{height}),{height},-1)',crop={width}:{height}"
                    if scale_mode == "center_crop"
                    else f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
    num_media = len(run_media_files)
    kinds = ["image" if is_image_path(pth) else "video" for pth in run_media_files]
    ctx: Dict[str, Any] = {
        "fps": fps, "w": width, "h": height, "scale_filter": scale_filter, "media": run_media_files,
        "segs": seg_items, "extras": extra_items, "x264": x264_params(width, height),
        "text_effect": text_effect, "text_dur": tfx_dur, "image_effect": image_effect, "bloom": bloom,
        # الحساب المجاني فقط: علامة القمر المائية (VIP بدون علامة)
        "watermark": (VG_WATERMARK_FILE if (not vip and os.path.isfile(VG_WATERMARK_FILE)) else None),
    }
    plan = state.media_plan if (state.media_plan and len(state.media_plan) == num_media) else None
    # المدة الطبيعية لكل ملف (الصورة = مدة افتراضية، الفيديو = مدته الفعلية)
    src_durs: List[float] = []
    for mf, kd in zip(run_media_files, kinds):
        if kd == "video":
            try:
                d = await asyncio.to_thread(get_media_duration, mf)
            except Exception:
                d = 0.0
            src_durs.append(d if d > 0.5 else 10.0)
        else:
            src_durs.append(DEFAULT_IMAGE_SECONDS)

    raw: List = []    # (رقم الملف, بداية, نهاية)
    if video_mode == "manual":
        # يدوي مثل برامج المونتاج: كل خلفية مرة واحدة بدون تكرار، وبعد آخر خلفية (أو في أي فراغ) يظهر أسود
        starts_m = state.media_starts if (state.media_starts and len(state.media_starts) == num_media) else None
        offs_m = state.media_offsets if (plan and state.media_offsets and len(state.media_offsets) == num_media) else None
        cursor = 0.0
        for i in range(num_media):
            d = plan[i] if plan else src_durs[i]
            o_ = float(offs_m[i]) if (offs_m and kinds[i] == "video") else 0.0
            if kinds[i] == "video":
                d = min(d, max(0.3, src_durs[i] - o_))     # الفيديو ينتهي بنهايته (بدون تكرار)
            s_ = starts_m[i] if starts_m else cursor
            cursor = s_ + d
            if s_ < audio_duration - 1e-3:
                raw.append((i, s_, min(s_ + d, audio_duration), o_))
    elif plan:
        t_, k_ = 0.0, 0
        while t_ < audio_duration - 1e-6 and k_ < 2000:
            i_ = k_ % num_media
            raw.append((i_, t_, min(t_ + plan[i_], audio_duration)))
            t_ += plan[i_]
            k_ += 1
    elif all(k == "image" for k in kinds):
        if num_media == 1:
            raw = [(0, 0.0, audio_duration)]
        else:
            starts = [0.0] + [sg['start'] for sg in data[1:]]
            ends = starts[1:] + [audio_duration]
            raw = [(k % num_media, a, b) for k, (a, b) in enumerate(zip(starts, ends)) if b - a > 0.05]
    elif all(k == "video" for k in kinds):
        raw = [(i_, g0, g1) for (i_, g0, g1, _d) in build_video_items(video_mode, src_durs, float(video_clip_duration), audio_duration)]
    else:   # صور وفيديوهات معًا بدون توقيت محدد: بالتتابع بمدة كل ملف
        t_, k_ = 0.0, 0
        while t_ < audio_duration - 1e-6 and k_ < 2000:
            i_ = k_ % num_media
            raw.append((i_, t_, min(t_ + src_durs[i_], audio_duration)))
            t_ += src_durs[i_]
            k_ += 1
    ctx["bg_items"] = plan_bg_items(raw, audio_duration, image_fade, image_fade_dur, src_durs, kinds, fade_dip)

    no_cut: List = []
    if text_effect != "none":
        for sg in seg_items:
            dd = max(0.05, min(tfx_dur, (sg["end"] - sg["start"]) / 2.5))
            no_cut += [(sg["start"], sg["start"] + dd), (sg["end"] - dd, sg["end"])]
    for it in ctx["bg_items"]:
        if it["fin"] > 0:
            no_cut.append((it["b0"], it["b0"] + it["fin"]))
        if it["fout"] > 0:
            no_cut.append((it["b1"] - it["fout"], it["b1"]))
    bg_times = [(it["b0"], it["b1"]) for it in ctx["bg_items"]]
    chunks = plan_chunks([(sg["start"], sg["end"]) for sg in seg_items], nf, fps, no_cut, bg_times)
    if not shutil.which("ffmpeg"):
        state.generation_status = {"status": "failed", "message": "لم يتم العثور على FFmpeg. ثبّت FFmpeg وأضفه إلى PATH ثم أعد تشغيل المشروع.", "filename": output_filename}
        shutil.rmtree(run_temp_dir, ignore_errors=True)
        return

    output_path = os.path.join(state.output_dir, output_filename).replace('\\', '/')
    piece_paths: List[str] = []
    state.generation_status = {"status": "processing", "message": f"جاري الترميز على {len(chunks)} دفعة...", "filename": output_filename, "progress": 30}

    async def run_ffmpeg(cmd: List[str], on_progress=None):
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        err_chunks: List[bytes] = []

        async def read_err():
            while True:
                chunk = await proc.stderr.read(8192)
                if not chunk:
                    break
                err_chunks.append(chunk)
                while sum(len(p) for p in err_chunks) > 256 * 1024:
                    err_chunks.pop(0)
        err_task = asyncio.create_task(read_err())
        try:
            async for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if on_progress and line.startswith("out_time_us="):
                    try:
                        on_progress(int(line.split("=", 1)[1]) / 1_000_000.0)
                    except ValueError:
                        pass
            rc = await proc.wait()
            await err_task
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        return rc, b"".join(err_chunks).decode("utf-8", errors="replace").strip()

    def fail(rc: int, err: str, where: str) -> None:
        if rc in (-9, 137):
            msg = ("نفدت ذاكرة السيرفر أثناء الترميز (تم إنهاء FFmpeg). خفّض الجودة (مثلًا FullHD بدل 4K) أو قلّل الـ FPS، "
                   "أو قلّل CHUNK_SECONDS في المتغيرات.")
        else:
            msg = f"FFmpeg فشل ({where}). التفاصيل: " + (err[-6000:] or f"رمز الخروج: {rc}")
        state.generation_status = {"status": "failed", "message": msg, "filename": output_filename}

    # ---- تأثير جوّي: نرسم حلقة 8 ثوانٍ مرة واحدة ثم تُكرَّر في كل الدفعات ----
    amb_kind = fx.get("ambiance_fx", "none")
    print(f"[التأثير الجوّي] النوع المستلم = {amb_kind} | الوحدة محمّلة = {ambiance is not None}")
    if ambiance is not None and amb_kind in ambiance.KINDS and amb_kind != "none":
        state.generation_status.update({"message": "جاري تحضير التأثير الجوّي..."})
        try:
            amb_path = os.path.join(run_temp_dir, "ambiance_loop.mkv")
            amb_n = await asyncio.to_thread(ambiance.render_loop, amb_kind, width, height, fps, amb_path,
                                            int(fx.get("ambiance_intensity", 60) or 60))
            ctx["amb"] = {"path": amb_path.replace("\\", "/"), "n": amb_n}
            print(f"[التأثير الجوّي] تم تحضير الحلقة ({amb_n} إطار) وسيُدمج في الفيديو")
        except Exception as e:
            print(f"[التأثير الجوّي] تعذّر التحضير، سيُتجاهل: {e}")

    try:
        for ci, (f0, f1) in enumerate(chunks):
            piece = os.path.join(run_temp_dir, f"piece_{ci:04d}.mkv")
            cmd = build_chunk_cmd(f0, f1, piece, ctx)

            def on_prog(sec, f0=f0, ci=ci):
                pct = 30 + int(min(1.0, (f0 / fps + sec) / max(0.1, nf / fps)) * 66)
                state.generation_status.update({"progress": min(96, pct),
                                                "message": f"جاري الترميز: الدفعة {ci + 1} من {len(chunks)} ({min(96, pct)}%)"})
            rc, err = await run_ffmpeg(cmd, on_prog)
            if rc != 0 or not os.path.isfile(piece) or os.path.getsize(piece) == 0:
                fail(rc, err, f"الدفعة {ci + 1}/{len(chunks)}")
                return
            piece_paths.append(piece)

        # دمج الدفعات + إضافة الصوت
        state.generation_status.update({"progress": 97, "message": "جاري دمج الدفعات وإضافة الصوت..."})
        list_path = os.path.join(run_temp_dir, "pieces.txt")
        with open(list_path, "w", encoding="utf-8") as lf:
            for pth in piece_paths:
                lf.write("file '" + pth.replace("\\", "/").replace("'", "'\\''") + "'\n")
        mux_cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list_path,
                   "-i", run_audio_path, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                   "-c:a", "aac", "-b:a", "192k", "-t", f"{audio_duration:.3f}", "-movflags", "+faststart", output_path]
        rc, err = await run_ffmpeg(mux_cmd)
        if rc != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            fail(rc, err, "الدمج النهائي")
            return
        lib_note = ""
        if lib_snap:
            state.generation_status.update({"progress": 98, "message": "جاري الحفظ في محفظة الأدمن..."})
            if not await asyncio.to_thread(admin_videos.archive, lib_snap, output_path, output_filename):
                lib_note = " (تعذر حفظه في المحفظة، حمّله دلوقتي)"
        # نقل الفيديو النهائي للتخزين ومسحه من السيرفر فورًا (يقل استهلاك القرص)
        if db_store.ENABLED:
            state.generation_status.update({"progress": 99, "message": "جاري حفظ الفيديو في التخزين..."})
            try:
                pid = await asyncio.to_thread(db_project_id, state)
                fid = await asyncio.to_thread(db_store.save_file, pid, "export", output_path, output_filename)
                if state.job_id:
                    await asyncio.to_thread(db_store.finish_export_job, state.job_id, True, fid)
                    state.job_id = None
                state.exports[output_filename] = fid
                os.remove(output_path)
            except Exception as exc:
                print(f"[DB] تعذر رفع الفيديو للتخزين، سيبقى محليًا: {exc}")
        state.generation_status = {"status": "completed", "message": "اكتمل توليد الفيديو بنجاح." + lib_note, "filename": output_filename, "progress": 100}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        state.generation_status = {"status": "failed", "message": f"حدث خطأ أثناء التوليد: {type(exc).__name__}: {exc}", "filename": output_filename}
    finally:
        shutil.rmtree(run_temp_dir, ignore_errors=True)

async def do_generate_video(state: "AppState", output_filename: str, design: str, quality: str, fps: int, scale_mode: str, video_mode: str, video_clip_duration: int, fx: Optional[Dict[str, Any]] = None, vip: bool = False, charge: Optional[Dict[str, Any]] = None):
    """غلاف آمن: طابور (حد أقصى للمهام المتزامنة) + تنظيف + منع بقاء الواجهة في processing."""
    try:
        cost = VIDEO_COST_MB.get(str(quality).upper().replace(" ", ""), 500)
        if JOB_GATE.locked(cost):
            state.generation_status = {
                "status": "processing",
                "message": "في الطابور: السيرفر مشغول، سيبدأ فيديوك تلقائيًا أول ما تتوفر ذاكرة...",
                "filename": output_filename,
                "progress": 0,
            }
        state.job_id = None
        if db_store.ENABLED:       # سجل الطابور في القاعدة، وأي خطأ فيها لا يوقف التصدير
            try:
                pid = await asyncio.to_thread(db_project_id, state)
                state.job_id = await asyncio.to_thread(db_store.queue_export_job, pid)
            except Exception as exc:
                print(f"[DB] تعذر تسجيل المهمة: {exc}")

        async def job():
            async with JOB_GATE.slot(vip, cost):
                if state.job_id:
                    try:
                        await asyncio.to_thread(db_store.mark_job_processing, state.job_id)
                    except Exception as exc:
                        print(f"[DB] تعذر تحديث المهمة: {exc}")
                await _do_generate_video_impl(state, output_filename, design, quality, fps, scale_mode, video_mode, video_clip_duration, fx, vip)

        if "gen" in state.cancel:
            raise asyncio.CancelledError()
        state.gen_task = asyncio.create_task(job())
        await state.gen_task
    except asyncio.CancelledError:
        state.generation_status = {"status": "failed", "message": "تم إيقاف التصدير.", "filename": output_filename}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        state.generation_status = {
            "status": "failed",
            "message": f"حدث خطأ غير متوقع أثناء التوليد: {type(exc).__name__}: {exc}",
            "filename": output_filename,
        }
    finally:
        if getattr(state, "job_id", None):      # لم تُغلق بعد (فشل أو إلغاء أو تعذر الرفع)
            try:
                await asyncio.to_thread(db_store.finish_export_job, state.job_id,
                                        state.generation_status.get("status") == "completed", None,
                                        str(state.generation_status.get("message", ""))[:300])
            except Exception as exc:
                print(f"[DB] تعذر إغلاق المهمة: {exc}")
            state.job_id = None
        # استرداد النقاط لو لم يكتمل الفيديو (فشل أو خطأ).
        if state.generation_status.get("status") != "completed":
            vg_refund(charge)
        # حذف أي مجلدات عمل مؤقتة متبقية بعد الفشل المبكر.
        for leftover in glob.glob(os.path.join(state.temp_dir, "run_*")):
            shutil.rmtree(leftover, ignore_errors=True)


# --- نقاط النهاية (API Endpoints) ---

# ---------------------------------------------------------------------------
# إدارة الخلفيات: الرفع يضيف ولا يمسح، صور وفيديوهات معًا، وتوقيت يدوي لكل خلفية
# ---------------------------------------------------------------------------
def unique_path(directory: str, name: str) -> str:
    """مسار غير مستخدم داخل المجلد (لو الاسم موجود يضيف _2 و_3...) حتى لا يمسح رفعٌ جديد ملفًا قديمًا بنفس الاسم."""
    base, ext = os.path.splitext(name)
    cand, n = os.path.join(directory, name), 2
    while os.path.exists(cand):
        cand = os.path.join(directory, f"{base}_{n}{ext}")
        n += 1
    return cand


def _media_default_seconds(path: str) -> float:
    if is_image_path(path):
        return DEFAULT_IMAGE_SECONDS
    try:
        d = get_media_duration(path)
    except Exception:
        d = 0.0
    return round(d, 2) if d > 0.5 else 10.0


def prune_missing_media(state: "AppState") -> None:
    """يشيل من القائمة أي ملف خلفية اتمسح من القرص، ويحافظ على توافق (المدد/البدايات/الإزاحات) مع الترتيب."""
    files = state.media_files
    n = len(files)
    keep = [i for i, pth in enumerate(files) if os.path.isfile(pth)]
    if len(keep) == n:
        return

    def sub(arr):
        return [arr[i] for i in keep] if (arr and len(arr) == n) else None
    state.media_plan, state.media_starts, state.media_offsets = sub(state.media_plan), sub(state.media_starts), sub(state.media_offsets)
    state.media_files = [files[i] for i in keep]
    if not state.media_files:
        state.media_plan = state.media_starts = state.media_offsets = None


def media_append(state: "AppState", paths: List[str]) -> None:
    """يضيف خلفيات جديدة في آخر القائمة (بدون مسح الموجود) ويحافظ على توقيتاتها اليدوية.
    دالة متزامنة (ffprobe)، تُستدعى من thread في المسارات async."""
    old_n = len(state.media_files)
    plan_ok = bool(state.media_plan) and len(state.media_plan) == old_n
    starts_ok = plan_ok and bool(state.media_starts) and len(state.media_starts) == old_n
    old_plan = list(state.media_plan or [])
    old_starts = list(state.media_starts or [])
    old_offs = list(state.media_offsets or [])
    offs_ok = plan_ok and len(old_offs) == old_n
    state.media_files.extend(paths)
    if not plan_ok:
        state.media_plan, state.media_starts, state.media_offsets = None, None, None
        return
    new_d = [_media_default_seconds(pth) for pth in paths]
    state.media_offsets = (old_offs + [0.0] * len(paths)) if offs_ok else None
    state.media_plan = old_plan + new_d
    if starts_ok:
        end = max(st + d for st, d in zip(old_starts, old_plan)) if old_plan else 0.0
        extra = []
        for d in new_d:          # الجديد يُوضع بعد آخر خلفية متتابعًا
            extra.append(round(end, 2))
            end += d
        state.media_starts = old_starts + extra
    else:
        state.media_starts = None


# ---------------------------------------------------------------------------
# قص الصوت (يدويًا من الاستوديو أو أثناء الرفع)
# ---------------------------------------------------------------------------
def trim_audio_file(src: str, dst: str, start: float, end: Optional[float]) -> None:
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", src, "-vn", "-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-t", f"{max(0.05, end - start):.3f}"]
    cmd += ["-c:a", "aac", "-b:a", "192k", dst]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) == 0:
        raise RuntimeError((res.stderr or "").strip()[-300:] or "ffmpeg فشل في قص الصوت.")


def _check_trim_range(duration: float, start: float, end: Optional[float]):
    """يتحقق من حدود القص ويرجع (بداية, نهاية|None). يرفع ValueError برسالة عربية."""
    if start is None or not math.isfinite(start) or start < 0:
        raise ValueError("وقت بداية القص غير صحيح.")
    if end is not None and (not math.isfinite(end) or end <= 0):
        end = None
    if end is not None and end >= duration - 0.05:
        end = None                                   # النهاية = نهاية الصوت
    if start >= duration - 0.5:
        raise ValueError(f"بداية القص بعد نهاية الصوت (مدته {duration:.1f} ثانية).")
    if end is not None and end - start < 0.5:
        raise ValueError("المقطع بعد القص لازم يكون نص ثانية على الأقل.")
    if start < 0.01 and end is None:
        return 0.0, None
    return start, end


def shift_segments_file(src_json: str, dst_json: str, offset: float, new_len: float) -> int:
    """يزيح توقيت المقاطع بعد قص بداية الصوت (offset) ويحذف ما خرج عن المدة الجديدة. يرجع عدد المقاطع."""
    with open(src_json, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    out: List[Dict[str, Any]] = []
    for seg in (data if isinstance(data, list) else []):
        if not isinstance(seg, dict):
            continue
        try:
            st = float(seg.get("start"))
        except (TypeError, ValueError):
            continue
        try:
            en = float(seg.get("end"))
        except (TypeError, ValueError):
            en = None
        ns = st - offset
        ne = None if en is None else en - offset
        if (ne is not None and ne <= 0.02) or ns >= new_len - 0.02:
            continue
        item = dict(seg)
        item["start"] = round(max(0.0, ns), 3)
        item["end"] = None if ne is None else round(min(ne, new_len), 3)
        ws = seg.get("word_starts")
        if isinstance(ws, list):
            try:
                item["word_starts"] = [round(max(0.0, float(x) - offset), 3) for x in ws]
            except (TypeError, ValueError):
                item.pop("word_starts", None)
        out.append(item)
    with open(dst_json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return len(out)


# --- قراءة ملفات الترجمة/النص وتحويلها إلى JSON المقاطع ---
_BIDI_RE = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]")
_T = r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?"
_ARROW_RE = re.compile(rf"({_T})\s*-->\s*({_T})")
_BRACKET_RE = re.compile(rf"^\s*\[\s*({_T})\s*\]\s*(.*)$")
_TAGS_RE = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def decode_text_bytes(raw: bytes) -> str:
    """فك ترميز ملف نصي (UTF-8 مع/بدون BOM، UTF-16، أو cp1256) وإزالة رموز الاتجاه الخفية."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = None
        for enc in ("utf-8-sig", "utf-8", "cp1256"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("تعذر قراءة الملف. احفظه بترميز UTF-8 ثم أعد المحاولة.")
    return _BIDI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def _ts_to_sec(h, m, s, frac) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + (float("0." + frac) if frac else 0.0)


def subtitle_to_segments(text: str) -> list:
    """تحويل SRT / VTT / سطور [mm:ss] إلى مقاطع {start, end, text}. الامتداد لا يهم (.srt .vtt .txt .ar ...)."""
    lines = text.split("\n")
    segs = []
    i = 0
    while i < len(lines):
        m = _ARROW_RE.search(lines[i])
        if not m:
            i += 1
            continue
        g = m.groups()  # 5 مجموعات للبداية ثم 5 للنهاية (الأولى في كل مجموعة هي النص الكامل)
        start = _ts_to_sec(*g[1:5])
        end = _ts_to_sec(*g[6:10])
        i += 1
        buf = []
        while i < len(lines) and lines[i].strip():
            if lines[i].strip().isdigit() and i + 1 < len(lines) and "-->" in lines[i + 1]:
                break
            buf.append(_TAGS_RE.sub("", lines[i]).strip())
            i += 1
        t = " ".join(x for x in buf if x).strip()
        if t and end > start:
            segs.append({"start": round(start, 3), "end": round(end, 3), "text": t})
    if segs:
        return segs

    # صيغة بسيطة: [00:12] نص ...  (النهاية = بداية السطر التالي)
    rows = []
    for ln in lines:
        m = _BRACKET_RE.match(ln)
        if m:
            g = m.groups()
            t = _TAGS_RE.sub("", g[5]).strip()
            if t:
                rows.append((_ts_to_sec(*g[1:5]), t))
    for k, (st, t) in enumerate(rows):
        en = rows[k + 1][0] if k + 1 < len(rows) else st + 3.0
        if en > st:
            segs.append({"start": round(st, 3), "end": round(en, 3), "text": t})
    return segs


def uploaded_text_to_segments(raw: bytes):
    """يرجع (segments, format_name) من JSON أو ملف ترجمة/نص بأي امتداد."""
    text = decode_text_bytes(raw)
    stripped = text.lstrip()
    if stripped[:1] in ("[", "{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"ملف JSON غير صالح: {exc}")
        if isinstance(data, dict):
            data = data.get("segments") or data.get("data") or []
        if not isinstance(data, list) or not any(isinstance(x, dict) for x in data):
            raise ValueError("ملف JSON يجب أن يحتوي على قائمة مقاطع فيها start و end و text.")
        return data, "JSON"
    segs = subtitle_to_segments(text)
    if not segs:
        raise ValueError("لم أجد توقيتات مفهومة في الملف. المطلوب ملف ترجمة بصيغة SRT/VTT "
                         "(00:00:01,000 --> 00:00:03,000) أو سطور مثل [00:12] النص.")
    return segs, "ترجمة"


@app.post("/upload/json", tags=["1. Upload Files"])
async def upload_json_file(*, state: AppState = Depends(get_state), file: UploadFile = File(..., description="ملف JSON أو ملف ترجمة (SRT/VTT/TXT/AR...) فيه النصوص والتوقيت")):
    """
    رفع ملف JSON أو ملف ترجمة بأي امتداد. يتم تحويله تلقائيًا إلى JSON المقاطع واعتماده للتوليد.
    """
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="ملف النصوص كبير جدًا.")
    try:
        segments, kind = uploaded_text_to_segments(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    stem = os.path.splitext(clean_filename(file.filename, "transcript"))[0] or "transcript"
    temp_path = os.path.join(state.temp_dir, clean_filename(stem + "_نصوص.json"))
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(segments, f, ensure_ascii=False, indent=2)

    state.json_file_path = temp_path
    db_persist(state, [("json", temp_path)], replace_first=True)
    return JSONResponse(content={"message": f"تم اعتماد ملف ({kind}) — {len(segments)} مقطع", "segments_count": len(segments), "path": temp_path})


@app.get("/filter/surahs", tags=["1. Upload Files"])
async def get_filter_surah_options():
    """إرجاع أسماء السور حتى يختار المستخدم المرجع المناسب للتفريغ."""
    surahs = get_filter_surahs()
    return {"reference": os.path.basename(FILTER_REFERENCE_PATH),
            "surahs": [{"order": item["order"], "display": item["display"], "name": item["name"]} for item in surahs]}


@app.post("/filter/transcript", tags=["1. Upload Files"])
async def filter_transcript_to_json(*, state: AppState = Depends(get_state), 
    file: Optional[UploadFile] = File(None, description="ملف التفريغ النصي (TXT أو SRT) الذي يحتوي على توقيتات"),
    surah_orders: str = Form("", description="أرقام السور المحددة مفصولة بفواصل (اتركها فارغة مع auto_surah=true للاكتشاف التلقائي)"),
    auto_surah: bool = Form(False, description="اكتشاف السورة/السور تلقائيًا من التفريغ نفسه"),
    keep_unmatched: bool = Form(False, description="إبقاء الكلام خارج المصحف كمقاطع مستقلة (لا يُدخَل داخل نص آية)"),
    use_asr: bool = Form(False, description="استخدام نتيجة التفريغ التلقائي (Whisper) بدل رفع ملف"),
    display_mode: str = Form("smart", description="طريقة عرض النص: smart (الجزء المقروء مع إكمال العبارة) | part (الجزء المقروء فقط) | ayah (الآية كاملة)"),
    merge_parts: bool = Form(True, description="جمع الأجزاء المتتالية من نفس الآية في مقطع واحد"),
    absorb_repeats: bool = Form(False, description="دمج تكرار القارئ في المقطع الظاهر بالفعل (يبقى النص ظاهرًا أثناء التكرار)"),
    keep_waqf: bool = Form(False, description="إظهار علامات الوقف (ۖ ۗ ۚ) في النص"),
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

    try:
        selected_orders = []
        for value in surah_orders.split(","):
            value = value.strip()
            if value:
                order = int(value)
                if order not in selected_orders:
                    selected_orders.append(order)
        if not selected_orders and not auto_surah:
            raise ValueError("اختر سورة واحدة على الأقل قبل بدء الفلترة.")

        if display_mode not in transcript_filter.DISPLAY_MODES:
            raise ValueError("طريقة عرض النص غير معروفة.")
        display_opts = {"mode": display_mode, "merge_parts": merge_parts,
                        "absorb_repeats": absorb_repeats, "keep_waqf": keep_waqf}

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
            transcript_text = decode_text_bytes(raw_content)

        input_tokens, untimed_lines = transcript_filter.parse_timestamped_transcript(transcript_text)
        if not input_tokens:
            raise ValueError("ملف التفريغ لا يحتوي على توقيتات مفهومة مثل [00:00] أو 00:00:01,800 --> 00:00:04,720.")

        if auto_surah and not selected_surahs:
            detected = await asyncio.to_thread(transcript_filter.detect_surahs, input_tokens, all_surahs)
            if not detected:
                raise ValueError("تعذّر اكتشاف السورة تلقائيًا من التفريغ. اختر السورة يدويًا.")
            selected_surahs = detected
        alignment = await asyncio.to_thread(transcript_filter.align_with_fallback, input_tokens, selected_surahs, all_surahs)
        if auto_surah and not alignment.get("note"):
            alignment["note"] = "تم اكتشاف السورة تلقائيًا: " + alignment["surah"]["display"]
        corrected_text = transcript_filter.render_corrected_text(
            input_tokens, alignment, keep_unmatched=keep_unmatched, **display_opts
        )
        json_segments = transcript_filter.build_json_segments(
            input_tokens, alignment, keep_unmatched=keep_unmatched, **display_opts
        )
        pass_info = transcript_filter.summarize_passes(input_tokens, alignment)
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
            "display_mode": display_mode,
            "passes": len(pass_info),
            "repeats": transcript_filter.count_repeats(pass_info),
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
def _asr_cut_points(path: str, duration: float) -> List[float]:
    """حدود التقسيم عند آخر سكتة قبل كل حد، حتى لا تنقطع كلمة."""
    cuts, pos = [0.0], 0.0
    while duration - pos > ASR_CHUNK_SECONDS * 1.2:
        target = pos + ASR_CHUNK_SECONDS
        res = subprocess.run(["ffmpeg", "-nostdin", "-ss", str(target - 60), "-t", "60", "-i", path, "-vn",
                              "-af", "silencedetect=noise=-35dB:d=0.35", "-f", "null", "-"],
                             capture_output=True, text=True, errors="replace")
        starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", res.stderr)]
        ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", res.stderr)]
        pairs = list(zip(starts, ends))
        pos = target - 60 + sum(pairs[-1]) / 2 if pairs else target
        cuts.append(pos)
    return cuts + [duration]


def _shift_times(obj: Any, offset: float) -> Any:
    if isinstance(obj, list):
        return [_shift_times(x, offset) for x in obj]
    if isinstance(obj, dict):
        return {k: (v + offset if k in ("start", "end") and isinstance(v, (int, float)) else _shift_times(v, offset))
                for k, v in obj.items()}
    return obj


def transcribe_long(state: "AppState", path: str, model_name: str, vad: bool, duration: float, progress):
    def check():
        if "asr" in state.cancel:
            raise JobCancelled()

    def run(src, dur, cb):
        return asr.transcribe_words(src, model_name, MODELS_DIR, dur, ASR_CPU_THREADS, vad, cb)

    def whole(pct, msg):
        check()
        progress(pct, msg)

    check()
    if duration <= ASR_CHUNK_SECONDS * 1.2:
        return run(path, duration, whole)
    cuts = _asr_cut_points(path, duration)
    words, segments, total = [], [], len(cuts) - 1
    piece = os.path.join(state.temp_dir, "asr_piece.wav")
    for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
        check()
        subprocess.run(["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-ss", str(a), "-t", str(b - a),
                        "-i", path, "-vn", "-ac", "1", "-ar", "16000", piece], check=True)

        def part(pct, msg, i=i):
            check()
            progress(int((i * 100 + pct) / total), f"الجزء {i + 1} من {total}: {msg}")

        result = run(piece, b - a, part)
        if any("start" not in w for w in result["words"]):
            raise RuntimeError("صيغة توقيت الكلمات في asr.py غير متوقعة.")
        words += _shift_times(result["words"], a)
        segments += _shift_times(result["segments"], a)
    if os.path.isfile(piece):
        os.remove(piece)
    return {"words": words, "segments": segments}


async def run_asr_job(state: "AppState", model_name: str, vad: bool, duration: float, vip: bool = False):
    """يعمل في الخلفية، ويشترك مع توليد الفيديو في نفس الطابور حتى لا تنفد الرام."""
    audio_path = state.audio_file_path
    try:
        cost = ASR_COST_MB.get(str(model_name).split("-")[0], 700)
        if JOB_GATE.locked(cost):
            state.asr_status = {"status": "processing", "progress": 0,
                                "message": "في الطابور: توجد عملية ثقيلة أخرى، سيبدأ التفريغ بعدها تلقائيًا..."}
        async with JOB_GATE.slot(vip, cost):
            state.asr_status = {"status": "processing", "progress": 1, "message": "بدء التفريغ..."}

            def progress(pct: int, msg: str):
                state.asr_status = {"status": "processing", "progress": pct, "message": msg}

            result = await asyncio.to_thread(
                transcribe_long, state, audio_path, model_name, vad, duration, progress,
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
    except JobCancelled:
        state.asr_status = {"status": "failed", "progress": 0, "message": "تم إيقاف التفريغ."}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        state.asr_status = {"status": "failed", "progress": 0,
                            "message": f"فشل التفريغ: {type(exc).__name__}: {exc}"}


async def run_asr_job_charged(state: "AppState", model_name: str, vad: bool, duration: float, vip: bool, charge: Dict[str, Any]):
    """يشغّل التفريغ ويستردّ النقاط تلقائيًا لو لم يكتمل."""
    try:
        await run_asr_job(state, model_name, vad, duration, vip)
    finally:
        if state.asr_status.get("status") != "completed":
            vg_refund(charge)


@app.get("/transcribe/models", tags=["1. Upload Files"])
async def transcribe_models(request: Request):
    return {
        "available": asr.is_available(),
        "default": asr.DEFAULT_MODEL,
        "models": [{"id": k, "label": v} for k, v in asr.MODELS.items()],
        "max_minutes": VIP_MAX_ASR_MINUTES if read_vip(request) is not None else MAX_ASR_MINUTES,
    }


@app.post("/transcribe/start", tags=["1. Upload Files"])
async def transcribe_start(
    background_tasks: BackgroundTasks,
    request: Request,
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
    limit = VIP_MAX_ASR_MINUTES if read_vip(request) is not None else MAX_ASR_MINUTES
    if duration > limit * 60:
        raise HTTPException(status_code=413, detail=f"الصوت أطول من الحد المسموح للتفريغ التلقائي ({limit} دقيقة). قسّم الملف.")

    vip = read_vip(request) is not None
    if not vip and duration > VG_FREE_MAX_SECONDS:
        raise HTTPException(status_code=413, detail=f"الحد الأقصى للتفريغ في الحساب العادي {VG_FREE_MAX_SECONDS // 60} دقائق. قسّم الملف أو سجّل دخول VIP.")
    charge = vg_charge(request, "ASR")

    state.cancel.discard("asr")
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "processing", "progress": 0, "message": "تم قبول الطلب..."}
    background_tasks.add_task(run_asr_job_charged, state, model, vad, duration, vip, charge)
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


VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".3gp")


def _stream_start_times(path: str) -> dict:
    """بداية كل مسار (فيديو/صوت) داخل الملف بالثواني، عبر ffprobe."""
    out = {}
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time",
                            "-of", "csv=p=0", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
        for line in r.stdout.splitlines():
            kind, _, val = line.partition(",")
            try:
                out.setdefault(kind.strip(), float(val))
            except ValueError:
                pass
    except Exception:
        pass
    return out


def extract_audio_from_video(video_path: str, out_path: str, align_to_video: bool = False):
    """استخراج مسار الصوت من فيديو إلى ملف m4a (AAC).
    align_to_video: عند استخدام الفيديو نفسه كخلفية، يُحاذى الصوت مع أول فريم من الفيديو
    (يضيف صمتًا لو الصوت يبدأ متأخرًا، أو يقص المقدمة لو يبدأ مبكرًا) فلا يسبق الفيديو الصوت بعد التصدير."""
    af = "asetpts=PTS-STARTPTS"
    if align_to_video:
        st = _stream_start_times(video_path)
        if "audio" in st and "video" in st:
            delta = st["audio"] - st["video"]
            if delta > 0.02:
                af = f"adelay={int(round(delta * 1000))}:all=1,asetpts=PTS-STARTPTS"
            elif delta < -0.02:
                af = f"atrim=start={abs(delta):.3f},asetpts=PTS-STARTPTS"
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", video_path,
           "-vn", "-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", "192k", out_path]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError((res.stderr or "").strip()[-300:] or "ffmpeg فشل في استخراج الصوت.")


@app.post("/upload/audio", tags=["1. Upload Files"])
async def upload_audio_file(
    request: Request,
    *, state: AppState = Depends(get_state),
    file: UploadFile = File(..., description="ملف الصوت أو الفيديو (يُستخرج صوته)"),
    use_video_as_background: bool = Form(False, description="عند رفع فيديو: إضافته أيضًا كخلفية للفيديو"),
    trim_start: float = Form(0.0, ge=0, description="قص الصوت أثناء الرفع: من ثانية"),
    trim_end: Optional[float] = Form(None, description="قص الصوت أثناء الرفع: إلى ثانية (فاضي = للنهاية)"),
):
    """
    تحميل ملف الصوت. لو الملف فيديو يتم استخراج الصوت منه تلقائيًا (ويُستخدم للتفريغ والفلترة)،
    ويمكن اختياريًا إضافة الفيديو نفسه كخلفية.
    """
    safe_name = clean_filename(file.filename)
    temp_path = os.path.join(state.temp_dir, safe_name)
    await save_upload(file, temp_path, VIP_MAX_UPLOAD_BYTES if read_vip(request) is not None else MAX_UPLOAD_BYTES)

    return await _finish_audio(state, safe_name, temp_path, use_video_as_background, trim_start, trim_end)


async def _finish_audio(state: "AppState", safe_name: str, temp_path: str, use_video_as_background: bool,
                        trim_start: float = 0.0, trim_end: Optional[float] = None):
    is_video = safe_name.lower().endswith(VIDEO_EXTS)
    video_added = False
    if is_video:
        if not shutil.which("ffmpeg"):
            raise HTTPException(status_code=503, detail="ffmpeg غير موجود على الخادم.")
        stem = os.path.splitext(safe_name)[0] or "audio"
        audio_path = os.path.join(state.temp_dir, clean_filename(stem + "_صوت.m4a"))
        try:
            await asyncio.to_thread(extract_audio_from_video, temp_path, audio_path, use_video_as_background)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"تعذر استخراج الصوت من الفيديو (قد لا يحتوي على صوت): {exc}")
        if use_video_as_background:
            await asyncio.to_thread(media_append, state, [temp_path])
            video_added = True
        final_audio = audio_path
    else:
        final_audio = temp_path

    trimmed, final_len = False, None
    if (trim_start and trim_start > 0) or (trim_end is not None and trim_end > 0):
        try:
            full = await asyncio.to_thread(get_media_duration, final_audio)
            t_start, t_end = _check_trim_range(full, float(trim_start or 0.0), trim_end)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if t_start > 0 or t_end is not None:
            cut_path = unique_path(state.temp_dir, clean_filename(os.path.splitext(os.path.basename(final_audio))[0] + "_مقصوص.m4a"))
            try:
                await asyncio.to_thread(trim_audio_file, final_audio, cut_path, t_start, t_end)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"تعذر قص الصوت: {exc}")
            final_audio, trimmed = cut_path, True
            final_len = (t_end if t_end is not None else full) - t_start

    state.audio_file_path = final_audio
    state.audio_trim_stack = []        # صوت جديد = لا تراجع لقص قديم
    db_persist(state, [("audio", final_audio)], replace_first=True)
    if video_added:
        db_persist(state, [("video", temp_path)])
    # صوت جديد = تفريغ قديم لم يعد صالحًا
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
    return JSONResponse(content={
        "message": "Audio file uploaded successfully" if not is_video else "تم رفع الفيديو واستخراج الصوت منه",
        "path": final_audio, "from_video": is_video, "video_added_as_background": video_added,
        "trimmed": trimmed, "duration": final_len,
    })


@app.post("/upload/chunk", tags=["1. Upload Files"])
async def upload_audio_chunk(
    request: Request,
    *, state: AppState = Depends(get_state),
    upload_id: str = Form(...), index: int = Form(...), total: int = Form(...),
    filename: str = Form(...), use_video_as_background: bool = Form(False),
    trim_start: float = Form(0.0, ge=0), trim_end: Optional[float] = Form(None),
    chunk: UploadFile = File(...),
):
    """رفع مجزّأ (أجزاء 4MB) للموبايل: كل جزء يُعاد وحده لو انقطعت الشبكة، والجزء الأخير يجمع الملف ويعالجه."""
    uid = re.sub(r"[^a-zA-Z0-9]", "", upload_id)[:40] or "u"
    if total < 1 or total > 4000 or not (0 <= index < total):
        raise HTTPException(status_code=400, detail="بيانات الرفع غير صحيحة.")
    part_dir = os.path.join(state.temp_dir, ".parts_" + uid)
    os.makedirs(part_dir, exist_ok=True)
    await save_upload(chunk, os.path.join(part_dir, f"{index:06d}"), 16 * 1024 * 1024)
    if index < total - 1:
        return JSONResponse(content={"done": False, "index": index})
    safe_name = clean_filename(filename)
    temp_path = os.path.join(state.temp_dir, safe_name)
    size = 0
    try:
        with open(temp_path, "wb") as out:
            for i in range(total):
                p = os.path.join(part_dir, f"{i:06d}")
                if not os.path.isfile(p):
                    raise HTTPException(status_code=409, detail=f"الجزء {i} ناقص، أعد الرفع.")
                size += os.path.getsize(p)
                max_up = VIP_MAX_UPLOAD_BYTES if read_vip(request) is not None else MAX_UPLOAD_BYTES
                if size > max_up:
                    raise HTTPException(status_code=413, detail=f"الملف أكبر من الحد المسموح ({max_up // (1024*1024)}MB).")
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, out, 1024 * 1024)
    except HTTPException:
        shutil.rmtree(part_dir, ignore_errors=True)
        raise
    result = await _finish_audio(state, safe_name, temp_path, use_video_as_background, trim_start, trim_end)
    shutil.rmtree(part_dir, ignore_errors=True)
    return result


# ======================= استيراد من يوتيوب =======================
YT_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be")


def yt_valid_url(url: str) -> bool:
    """يقبل روابط يوتيوب فقط (يمنع استخدام السيرفر لتحميل أي رابط آخر)."""
    from urllib.parse import urlparse
    try:
        u = urlparse((url or "").strip())
    except ValueError:
        return False
    return u.scheme in ("http", "https") and (u.hostname or "").lower() in YT_HOSTS


def yt_js_runtime_options() -> Dict[str, Any]:
    """يوتيوب الحديث يحتاج Deno 2.3+ أو Node 22+ عشان yt-dlp يفك التحديات."""
    for name, minimum in (("deno", (2, 3, 0)), ("node", (22, 0, 0))):
        path = shutil.which(name)
        if not path:
            continue
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
            nums = tuple(int(x) for x in re.findall(r"\d+", (out.stdout or out.stderr).splitlines()[0])[:3])
        except Exception:
            continue
        if out.returncode == 0 and nums >= minimum:
            return {"js_runtimes": {name: {"path": path}}, "remote_components": ["ejs:github"]}
    return {}


def yt_friendly_error(exc: Exception) -> str:
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
    low = text.lower()
    if "sign in to confirm" in low or "not a bot" in low or "cookies" in low:
        return "يوتيوب رفض الطلب من السيرفر (تحقق من البوت). ضع ملف cookies.txt وحدّد مساره في متغير YT_COOKIES_FILE ثم أعد تشغيل السيرفر."
    if "private" in low or "members-only" in low or "members only" in low:
        return "الفيديو خاص أو للأعضاء فقط."
    if "unavailable" in low or "not available" in low:
        return "الفيديو غير متاح (محذوف أو محظور في بلد السيرفر)."
    if "javascript runtime" in low or "js runtime" in low or "no supported javascript" in low:
        return "السيرفر يحتاج Deno أو Node 22+ ليقرأ يوتيوب. ثبّته في الـ Dockerfile."
    if "larger than max-filesize" in low or "max-filesize" in low:
        return f"حجم الملف أكبر من الحد المسموح ({MAX_UPLOAD_BYTES // (1024*1024)}MB)."
    return "تعذر التحميل من يوتيوب: " + (text.strip().splitlines()[-1][:300] if text.strip() else "خطأ غير معروف")


def run_youtube_import(state: "AppState", url: str, as_background: bool, vip: bool = False):
    """تحميل الصوت (أو الفيديو كخلفية) من يوتيوب إلى جلسة المستخدم — يعمل في الخلفية."""
    st = state.yt_status
    work = os.path.join(state.temp_dir, "yt_" + uuid.uuid4().hex[:8])
    os.makedirs(work, exist_ok=True)
    try:
        height = max(144, YT_MAX_HEIGHT)
        if as_background:
            fmt = (f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/b[height<={height}][ext=mp4]/"
                   f"bv*[height<={height}]+ba/b[height<={height}]/b")
        else:
            fmt = "ba[ext=m4a]/ba/b"

        def hook(d):
            if "yt" in state.cancel:
                raise JobCancelled()
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total:
                    st["progress"] = min(90, int(d.get("downloaded_bytes", 0) * 90 / total))
                st["message"] = "جاري التحميل من يوتيوب…"
            elif d.get("status") == "finished":
                st["message"] = "اكتمل التحميل… جاري المعالجة"

        opts: Dict[str, Any] = {
            "format": fmt, "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
            "outtmpl": os.path.join(work, "%(id)s.%(ext)s"), "restrictfilenames": True,
            "max_filesize": VIP_MAX_UPLOAD_BYTES if vip else MAX_UPLOAD_BYTES, "socket_timeout": 30, "retries": 5, "fragment_retries": 5,
            "concurrent_fragment_downloads": 4, "progress_hooks": [hook], "merge_output_format": "mp4",
            "windowsfilenames": True,
        }
        opts.update(yt_js_runtime_options())
        if YT_COOKIES_FILE and os.path.isfile(YT_COOKIES_FILE):
            cookie_copy = os.path.join(work, "cookies.txt")   # نسخة: yt-dlp بيكتب على الملف
            shutil.copyfile(YT_COOKIES_FILE, cookie_copy)
            opts["cookiefile"] = cookie_copy
        elif YT_COOKIES_B64:
            cookie_copy = os.path.join(work, "cookies.txt")
            with open(cookie_copy, "wb") as f:
                f.write(base64.b64decode(YT_COOKIES_B64))
            opts["cookiefile"] = cookie_copy
        if YT_PROXY:
            opts["proxy"] = YT_PROXY

        st.update({"status": "processing", "progress": 1, "message": "جاري قراءة بيانات الفيديو…"})
        max_min = VIP_YT_MAX_MINUTES if vip else YT_MAX_MINUTES
        clients = [None, ["tv"], ["web_safari"], ["mweb"], ["android_vr"]]   # لو رفض يوتيوب نجرّب عميلًا آخر
        for attempt, client in enumerate(clients):
            if "yt" in state.cancel:
                raise JobCancelled()
            if client:
                opts["extractor_args"] = {"youtube": {"player_client": client}}
                st["message"] = f"يوتيوب رفض، محاولة {attempt + 1} من {len(clients)}…"
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info.get("_type") == "playlist" and info.get("entries"):
                        info = next(e for e in info["entries"] if e)
                    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
                        raise RuntimeError("هذا بث مباشر — انتظر حتى ينتهي ثم أعد المحاولة.")
                    dur = float(info.get("duration") or 0)
                    if dur and dur > max_min * 60:
                        raise RuntimeError(f"الفيديو أطول من الحد المسموح ({max_min} دقيقة).")
                    title = info.get("title") or "youtube"
                    st["message"] = "جاري التحميل من يوتيوب…"
                    ydl.process_ie_result(info, download=True)
                    downloaded = [f for f in glob.glob(os.path.join(work, "*"))
                                  if os.path.isfile(f) and not f.endswith((".txt", ".part", ".ytdl"))]
                break
            except yt_dlp.utils.DownloadError as exc:
                low = str(exc).lower()
                if attempt == len(clients) - 1 or "private" in low or "members" in low:
                    raise
                time.sleep(3)
        if not downloaded:
            raise RuntimeError("لم يتم العثور على الملف بعد التحميل.")
        src = max(downloaded, key=os.path.getsize)

        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg غير موجود على الخادم.")
        st.update({"progress": 93, "message": "جاري تجهيز الصوت…"})
        stem = clean_filename(title.replace("/", "-").replace("\\", "-"), "youtube")
        stem = os.path.splitext(stem)[0] if stem.lower().endswith((".mp4", ".m4a", ".webm")) else stem
        audio_path = os.path.join(state.temp_dir, clean_filename(stem + "_صوت.m4a"))
        extract_audio_from_video(src, audio_path, bool(as_background))

        if as_background:
            video_path = os.path.join(state.temp_dir, clean_filename(stem + ".mp4"))
            shutil.move(src, video_path)
            media_append(state, [video_path])
        state.audio_file_path = audio_path
        state.audio_trim_stack = []
        # صوت جديد = تفريغ قديم لم يعد صالحًا (نفس سلوك /upload/audio)
        state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
        state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
        st.update({"status": "completed", "progress": 100, "message": "تم الاستيراد ✓", "title": title,
                   "path": audio_path, "video_added_as_background": bool(as_background)})
    except JobCancelled:
        st.update({"status": "failed", "message": "تم إيقاف التحميل.", "progress": 0})
    except Exception as exc:
        msg = str(exc) if isinstance(exc, RuntimeError) else yt_friendly_error(exc)
        st.update({"status": "failed", "message": msg, "progress": 0})
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/upload/youtube", tags=["1. Upload Files"])
async def upload_from_youtube(
    request: Request,
    background_tasks: BackgroundTasks,
    *, state: AppState = Depends(get_state),
    url: str = Form(..., description="رابط فيديو يوتيوب"),
    use_video_as_background: bool = Form(False, description="تنزيل الفيديو أيضًا واستخدامه كخلفية"),
):
    """بدل رفع الصوت/الفيديو: السيرفر ينزّله من يوتيوب مباشرة (نفس نتيجة /upload/audio)."""
    if yt_dlp is None:
        raise HTTPException(status_code=503, detail="مكتبة yt-dlp غير مثبتة على الخادم (pip install -U yt-dlp).")
    url = (url or "").strip()
    if not yt_valid_url(url):
        raise HTTPException(status_code=400, detail="الرابط ليس رابط يوتيوب صالح.")
    if state.yt_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="الاستيراد من يوتيوب قيد التنفيذ بالفعل.")
    if state.asr_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="انتظر انتهاء التفريغ الحالي قبل تغيير الصوت.")
    state.cancel.discard("yt")
    state.yt_status = {"status": "processing", "progress": 0, "message": "تم قبول الطلب…"}
    background_tasks.add_task(run_youtube_import, state, url, use_video_as_background, read_vip(request) is not None)
    return JSONResponse(status_code=202, content={"message": "بدأ التحميل من يوتيوب.", "check_status_url": "/upload/youtube/status"})


@app.get("/upload/youtube/status", tags=["1. Upload Files"])
async def youtube_import_status(*, state: AppState = Depends(get_state), since: int = Query(0)):
    data = dict(state.yt_status)
    data["logs"] = [[s, l] for s, l in list(state.yt_logs) if s > since][-60:]
    data["seq"] = state.yt_seq
    return JSONResponse(content=data, headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


# ---------------- تنزيل يوتيوب على السيرفر نفسه: مقاطع بالوقت + جودة + ترجمة (بدل الأداة المحلية) ----------------
def _yt_srv_check():
    if yt_dlp is None:
        raise HTTPException(status_code=503, detail="مكتبة yt-dlp غير مثبتة على الخادم (pip install -U yt-dlp).")
    if yt_server is None:
        raise HTTPException(status_code=503, detail="تعذّر تحميل محرك يوتيوب على الخادم — السبب: " + (_YT_SRV_ERR or "غير معروف"))
    if not yt_server.ffmpeg_available():
        raise HTTPException(status_code=503, detail="ffmpeg غير موجود على الخادم.")


def _yt_parse_clips(raw: str):
    try:
        data = json.loads(raw or "[]")
    except ValueError:
        raise HTTPException(status_code=400, detail="صيغة المقاطع غير صحيحة.")
    if not isinstance(data, list) or not data:
        raise HTTPException(status_code=400, detail="اكتب وقت البداية (والنهاية) لمقطع واحد على الأقل.")
    if len(data) > yt_server.MAX_CLIPS:
        raise HTTPException(status_code=400, detail=f"أقصى عدد مقاطع في المرة الواحدة {yt_server.MAX_CLIPS}.")
    clips = []
    for item in data:
        try:
            start = float(item[0])
            end = None if item[1] is None else float(item[1])
        except (TypeError, ValueError, IndexError):
            raise HTTPException(status_code=400, detail="الوقت مش صحيح.")
        if not math.isfinite(start) or start < 0 or (end is not None and not math.isfinite(end)):
            raise HTTPException(status_code=400, detail="الوقت مش صحيح.")
        if end is not None and end <= start:
            raise HTTPException(status_code=400, detail="وقت النهاية لازم يكون أكبر من وقت البداية.")
        clips.append((start, end))
    return clips


@app.post("/youtube/info", tags=["1. Upload Files"])
async def youtube_info(request: Request, *, state: AppState = Depends(get_state), url: str = Form(...)):
    """عنوان الفيديو ومدته والجودات المتاحة (من السيرفر)."""
    _yt_srv_check()
    url = (url or "").strip()
    if not yt_valid_url(url):
        raise HTTPException(status_code=400, detail="الرابط ليس رابط يوتيوب صالح.")
    try:
        info = await asyncio.to_thread(yt_server.fetch_info, url)
    except Exception as exc:
        msg = str(exc) if isinstance(exc, RuntimeError) else yt_friendly_error(exc)
        raise HTTPException(status_code=502, detail=msg)
    return {**info, "max_minutes": VIP_YT_MAX_MINUTES if read_vip(request) is not None else YT_MAX_MINUTES}


def _yt_cleanup_old(state: "AppState", keep: str):
    """امسح مجلدات التنزيلات القديمة (إلا اللي لسه الاستوديو مستخدم ملفات منها)."""
    used = [p for p in ([state.audio_file_path, state.json_file_path] + list(state.media_files or [])) if p]
    for d in glob.glob(os.path.join(glob.escape(state.temp_dir), "ytdl_*")):
        if d == keep:
            continue
        if any(os.path.abspath(p).startswith(os.path.abspath(d) + os.sep) for p in used):
            continue
        shutil.rmtree(d, ignore_errors=True)


def yt_send_to_studio(state: "AppState", media_path: str, kind: str, as_bg: bool):
    """نفس نتيجة /upload/audio: يجهّز الصوت (وربما الفيديو كخلفية) للتفريغ والتوليد."""
    is_video = kind == "video" or media_path.lower().endswith(VIDEO_EXTS)
    if is_video:
        stem = os.path.splitext(os.path.basename(media_path))[0] or "youtube"
        audio_path = os.path.join(state.temp_dir, clean_filename(stem + "_صوت.m4a"))
        extract_audio_from_video(media_path, audio_path, as_bg)
        if as_bg:
            media_append(state, [media_path])
        final_audio = audio_path
    else:
        final_audio = media_path
    state.audio_file_path = final_audio
    state.audio_trim_stack = []
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}


def yt_apply_srt(state: "AppState", srt_path: str) -> int:
    """ترجمة يوتيوب (SRT) -> نص الاستوديو (نفس /upload/json)."""
    with open(srt_path, "rb") as f:
        raw = f.read(50 * 1024 * 1024)
    txt = raw.decode("utf-8-sig", "replace").replace("\u200f", "")     # علامات الاتجاه دي للمشغّلات بس
    segments, _kind = uploaded_text_to_segments(txt.encode("utf-8"))
    stem = os.path.splitext(os.path.splitext(os.path.basename(srt_path))[0])[0] or "youtube"
    json_path = os.path.join(state.temp_dir, clean_filename(stem + "_نصوص.json"))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(segments, f, ensure_ascii=False, indent=2)
    state.json_file_path = json_path
    return len(segments)


def _yt_error_text(exc: Exception) -> str:
    return str(exc) if isinstance(exc, RuntimeError) else yt_friendly_error(exc)


def _yt_worker(state: "AppState", params: Dict[str, Any], outdir: str, vip: bool):
    st = state.yt_status
    max_bytes = VIP_MAX_UPLOAD_BYTES if vip else MAX_UPLOAD_BYTES
    try:
        res = yt_server.run_job(state, params, outdir, VIP_YT_MAX_MINUTES if vip else YT_MAX_MINUTES, yt_friendly_error)
        if res["status"] == "cancelled":
            shutil.rmtree(outdir, ignore_errors=True)
            st.update({"status": "failed", "message": "تم إيقاف التحميل.", "progress": 0})
            return
        if res["status"] == "error":
            shutil.rmtree(outdir, ignore_errors=True)
            st.update({"status": "failed", "message": res["message"], "progress": 0})
            return

        media, srts, subs = res["media"], res["srts"], res["subs"]
        too_big = [p for p in media if os.path.getsize(p) > max_bytes]
        if too_big:
            shutil.rmtree(outdir, ignore_errors=True)
            st.update({"status": "failed", "progress": 0,
                       "message": f"حجم الملف الناتج أكبر من الحد المسموح ({max_bytes // (1024 * 1024)}MB). قلّل الجودة أو قصّر المقطع."})
            return

        files, state.yt_files = [], {}
        for kind_name, paths in (("media", media), ("subs", srts)):
            for p in paths:
                fid = uuid.uuid4().hex[:16]
                state.yt_files[fid] = {"path": p, "name": os.path.basename(p), "kind": kind_name}
                files.append({"id": fid, "name": os.path.basename(p), "size": os.path.getsize(p), "kind": kind_name})

        sent, subs_applied, subs_note = False, False, (subs or {}).get("message")
        if params["send"]:
            st.update({"progress": 94, "indeterminate": True, "message": "جاري تجهيز الملف للاستوديو…"})
            yt_send_to_studio(state, media[0], params["kind"], bool(params["as_bg"]))
            sent = True
            if params["use_subs"]:
                if subs and subs.get("status") == "ok" and srts:
                    try:
                        n = yt_apply_srt(state, srts[0])
                        subs_applied, subs_note = True, f"تم اعتماد الترجمة كنص ({n} مقطع) — {subs_note or ''}".strip(" —")
                    except Exception as exc:
                        subs_note = "الترجمة اتنزّلت بس فشل اعتمادها: " + str(exc)
                elif subs is None:
                    subs_note = "مفيش ترجمة مطلوبة."
        st.update({"status": "completed", "progress": 100, "indeterminate": False,
                   "message": "تم التنزيل ✓" + (" وإرساله للاستوديو" if sent else ""),
                   "files": files, "sent": sent, "video_added_as_background": bool(sent and params["as_bg"] and params["kind"] == "video"),
                   "subs": ({**subs, "applied": subs_applied, "message": subs_note} if subs else None)})
    except JobCancelled:
        shutil.rmtree(outdir, ignore_errors=True)
        st.update({"status": "failed", "message": "تم إيقاف التحميل.", "progress": 0})
    except Exception as exc:
        shutil.rmtree(outdir, ignore_errors=True)
        st.update({"status": "failed", "message": _yt_error_text(exc), "progress": 0})
    finally:
        yt_server.release()


@app.post("/youtube/download", tags=["1. Upload Files"])
async def youtube_download(
    request: Request,
    *, state: AppState = Depends(get_state),
    url: str = Form(..., description="رابط فيديو يوتيوب"),
    scope: str = Form("full", description="full = الفيديو كله | clips = مقاطع بالوقت"),
    clips: str = Form("[]", description='JSON: [[بداية, نهاية|null], ...] بالثواني'),
    kind: str = Form("audio", description="audio | video"),
    quality: str = Form("720"),
    container: str = Form("mp4"),
    acodec: str = Form("m4a"),
    abitrate: str = Form("192"),
    precise: bool = Form(False, description="قص دقيق (بيعيد ترميز الفيديو)"),
    subs: bool = Form(False, description="تنزيل الترجمة (SRT)"),
    sub_lang: str = Form("ar"),
    sub_mt: bool = Form(True, description="قبول الترجمة الآلية"),
    fragments: int = Form(4),
    retries: int = Form(10),
    send: bool = Form(True, description="جهّز أول ملف للاستوديو (صوت/خلفية)"),
    as_bg: bool = Form(False, description="استخدم الفيديو كخلفية"),
    use_subs: bool = Form(False, description="استخدم الترجمة كنص بدل التفريغ"),
    duration: float = Form(0.0),
):
    """ينزّل من يوتيوب على السيرفر (كله أو مقاطع بالوقت) ويجهّزه للاستوديو، والملفات متاحة كمان للتنزيل على جهازك."""
    _yt_srv_check()
    url = (url or "").strip()
    if not yt_valid_url(url):
        raise HTTPException(status_code=400, detail="الرابط ليس رابط يوتيوب صالح.")
    if state.yt_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="في تنزيل من يوتيوب شغّال دلوقتي.")
    if send and state.asr_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="انتظر انتهاء التفريغ الحالي قبل تغيير الصوت.")
    full = scope != "clips"
    clip_list = [] if full else _yt_parse_clips(clips)
    kind = "video" if kind == "video" else "audio"
    if not yt_server.try_acquire():
        raise HTTPException(status_code=503, detail="السيرفر مشغول بتنزيلات تانية دلوقتي. جرّب بعد دقيقة.")
    outdir = os.path.join(state.temp_dir, "ytdl_" + uuid.uuid4().hex[:8])
    try:
        _yt_cleanup_old(state, outdir)
        os.makedirs(outdir, exist_ok=True)
        params = {
            "url": url, "full": full, "clips": clip_list, "kind": kind,
            "quality": str(quality or "720")[:6], "container": container, "acodec": acodec, "abitrate": str(abitrate),
            "precise": bool(precise), "subs": bool(subs), "sub_lang": sub_lang, "sub_mt": bool(sub_mt),
            "fragments": max(1, min(int(fragments), 16)), "retries": max(0, min(int(retries), 20)),
            "send": bool(send), "as_bg": bool(as_bg) and kind == "video" and bool(send),
            "use_subs": bool(use_subs) and bool(subs) and bool(send),
            "duration": float(duration) if duration and math.isfinite(duration) and duration > 0 else 0.0,
        }
        state.cancel.discard("yt")
        state.yt_files = {}
        state.yt_logs.clear()
        state.yt_status = {"status": "processing", "progress": 0, "message": "تم قبول الطلب…", "indeterminate": True}
        threading.Thread(target=_yt_worker, args=(state, params, outdir, read_vip(request) is not None), daemon=True).start()
    except BaseException:
        yt_server.release()
        raise
    return JSONResponse(status_code=202, content={"message": "بدأ التنزيل على السيرفر.", "check_status_url": "/upload/youtube/status"})


@app.post("/youtube/cancel", tags=["1. Upload Files"])
async def youtube_cancel(*, state: AppState = Depends(get_state)):
    if state.yt_status.get("status") != "processing":
        return {"message": "مفيش تنزيل شغّال."}
    state.cancel.add("yt")
    state.yt_status["message"] = "جاري الإيقاف…"
    job = getattr(state, "yt_job", None)
    if job is not None:
        job.cancel.set()
    return {"message": "جاري الإيقاف"}


@app.get("/youtube/file/{fid}", tags=["1. Upload Files"])
async def youtube_file(fid: str, *, state: AppState = Depends(get_state)):
    """تنزيل الملف الناتج على جهاز المستخدم (الملفات المسجّلة لجلسته بس)."""
    f = state.yt_files.get(re.sub(r"[^0-9a-f]", "", fid))
    if not f or not os.path.isfile(f["path"]):
        raise HTTPException(status_code=404, detail="الملف غير موجود (ممكن يكون اتمسح).")
    mt = mimetypes.guess_type(f["name"])[0] or "application/octet-stream"
    return FileResponse(f["path"], filename=f["name"], media_type=mt)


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
    db_persist(state, [("font", temp_path)], replace_first=True)
    return JSONResponse(content={"message": "Global font file uploaded successfully", "path": temp_path})

class FontSelect(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    text_id: Optional[int] = None   # بدون text_id = الخط الافتراضي العام لكل النصوص


@app.get("/fonts/list", tags=["1. Upload Files"])
async def fonts_list(*, state: AppState = Depends(get_state)):
    """الخطوط الجاهزة + الخط المستخدم حاليًا (عام ولكل نص). الخط المرفوع يدويًا يظهر باسم مرفوع."""
    def current(path: Optional[str]) -> str:
        if not path:
            return ""
        if os.path.dirname(os.path.abspath(path)) == os.path.abspath(fonts_dir()):
            return os.path.basename(path)
        return "__uploaded__"
    return JSONResponse(content={
        "fonts": [{"file": n, "label": font_label(n)} for n in list_bundled_fonts()],
        "default": os.path.basename(default_font_path() or ""),
        "dir": fonts_dir(), "dir_exists": os.path.isdir(fonts_dir()),
        "global": current(state.font_file_path),
        "texts": {str(t["id"]): current(t.get("font_path_specific")) for t in state.extra_texts},
    }, headers=_NO_CACHE)


@app.post("/fonts/select", tags=["1. Upload Files"])
async def fonts_select(*, state: AppState = Depends(get_state), body: FontSelect):
    """اختيار خط جاهز: للكل (بدون text_id) أو لنص واحد."""
    path = bundled_font_path(body.name)
    if not path:
        raise HTTPException(status_code=404, detail="هذا الخط غير موجود في قائمة الخطوط.")
    if body.text_id is None:
        state.font_file_path = path
        return {"message": "تم اختيار الخط الافتراضي.", "name": body.name}
    item = next((t for t in state.extra_texts if t["id"] == body.text_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="النص المطلوب غير موجود.")
    item["font_path_specific"] = path
    return {"message": "تم تطبيق الخط على النص.", "name": body.name, "text_id": body.text_id}


@app.post("/upload/media", tags=["1. Upload Files"])
async def upload_media_files(*, state: AppState = Depends(get_state), files: List[UploadFile] = File(..., description="ملفات الوسائط (صور أو فيديوهات) للخلفية")):
    """
    رفع خلفيات (صور و/أو فيديوهات). الرفع يُضيف للموجود ولا يمسحه، ويمكن خلط الصور والفيديوهات.
    """
    if not files:
        raise HTTPException(status_code=400, detail="No media files were provided.")

    allowed_video_ext = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
    extensions = [os.path.splitext(file.filename or "")[1].lower() for file in files]
    if any(ext not in IMAGE_EXTS + allowed_video_ext for ext in extensions):
        raise HTTPException(status_code=400, detail="نوع ملف غير مدعوم. استخدم صور PNG/JPG/WEBP أو فيديوهات MP4/MOV/MKV/WEBM/AVI.")

    new_paths: List[str] = []
    for file in files:
        safe_name = clean_filename(file.filename, "media")
        temp_path = unique_path(state.temp_dir, safe_name)
        await save_upload(file, temp_path)
        new_paths.append(temp_path)
    await asyncio.to_thread(media_append, state, new_paths)
    db_persist(state, [("image" if is_image_path(pth) else "video", pth) for pth in new_paths])
    return JSONResponse(content={"message": f"{len(files)} media files uploaded.", "paths": new_paths, "total": len(state.media_files)})


@app.post("/media/clear", tags=["3. Manage Texts"])
async def clear_media(*, state: AppState = Depends(get_state)):
    """يفضّي قائمة الخلفيات على السيرفر (الـ Service Worker بيستخدمه قبل ما يرفع خلفيات الجهاز وقت التصدير)."""
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لا يمكن تفريغ الخلفيات أثناء التوليد.")
    state.media_files = []
    state.media_plan = state.media_starts = state.media_offsets = None
    return {"ok": True}


@app.delete("/media/{media_index}", tags=["3. Manage Texts"])
async def delete_media_item(*, state: AppState = Depends(get_state), media_index: int):
    """حذف خلفية واحدة من القائمة (الباقي يفضل محفوظ بتوقيته)."""
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لا يمكن حذف خلفية أثناء التوليد.")
    prune_missing_media(state)
    if media_index < 0 or media_index >= len(state.media_files):
        raise HTTPException(status_code=404, detail="الخلفية غير موجودة — حدّث الصفحة وجرّب تاني.")
    n = len(state.media_files)
    removed = state.media_files.pop(media_index)
    if state.media_plan and len(state.media_plan) == n:
        state.media_plan.pop(media_index)
    else:
        state.media_plan = None
    if state.media_starts and len(state.media_starts) == n:
        state.media_starts.pop(media_index)
    else:
        state.media_starts = None
    if state.media_offsets and len(state.media_offsets) == n:
        state.media_offsets.pop(media_index)
    else:
        state.media_offsets = None
    if not state.media_files:
        state.media_plan, state.media_starts, state.media_offsets = None, None, None
    return {"ok": True, "removed": os.path.basename(removed), "left": len(state.media_files)}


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

        os.makedirs(state.pexels_temp_dir, exist_ok=True)     # لا نمسح تنزيلات سابقة: الخلفيات تتراكم

        downloaded_files = []
        for i, item in enumerate(media_list):
            if media_type == 'videos':
                link = next((f['link'] for f in item['video_files'] if f['quality'] == 'hd'), item['video_files'][0]['link'])
                ext = ".mp4"
            else:
                link = item['src']['large2x']
                ext = ".jpg"
            
            file_path = unique_path(state.pexels_temp_dir, f"pexels_{i}{ext}")
            with requests.get(link, stream=True) as r:
                r.raise_for_status()
                with open(file_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            downloaded_files.append(file_path)
        
        media_append(state, downloaded_files)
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


# ---------------------------------------------------------------------------
# خطوط المصحف QCF2: حالة الخطوط + تقديم خط الصفحة + تحويل نص المقطع إلى كلمات جلايف
# ---------------------------------------------------------------------------
class QcfResolveBody(BaseModel):
    texts: List[str] = Field(..., max_length=3000, description="نصوص المقاطع بالترتيب")


async def _qcf_index():
    if qcf2 is None:
        return None
    return await asyncio.to_thread(qcf2.get_qcf2)


@app.get("/qcf2/status", tags=["3. Manage Texts"])
async def qcf2_status():
    """هل خطوط QCF2 وبيانات الكلمات جاهزة على السيرفر؟"""
    q = await _qcf_index()
    if q is None:
        return {"available": False, "fonts": 0, "pages": 604,
                "error": (qcf2.last_error() if qcf2 is not None else "وحدة qcf2.py غير موجودة")}
    n = await asyncio.to_thread(q.fonts_ready)
    return {"available": True, "pages": q.pages, "fonts": n, "complete": n >= q.pages,
            "ayat_aligned": q.aligned_ayat, "ayat_total": q.aligned_ayat + q.fallback_ayat}


@app.get("/qcf2/font/{page}", tags=["3. Manage Texts"])
async def qcf2_font(page: int):
    """خط صفحة المصحف (1..604) للمتصفح."""
    q = await _qcf_index()
    path = q.font_path(page) if q is not None else None
    if not path:
        raise HTTPException(status_code=404, detail=f"خط QCF2 للصفحة {page} غير موجود على السيرفر.")
    return FileResponse(path, media_type="font/ttf", headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.post("/qcf2/resolve", tags=["3. Manage Texts"])
async def qcf2_resolve(body: QcfResolveBody):
    """يحوّل نصوص المقاطع (بالترتيب) إلى كلمات QCF2: [{p: صفحة, g: جلايف, m: 1 لعلامة نهاية الآية}] أو null لو لم يُعثر على النص في المصحف."""
    q = await _qcf_index()
    if q is None:
        raise HTTPException(status_code=503, detail="خطوط QCF2 غير متاحة: " + str(qcf2.last_error() if qcf2 is not None else "وحدة qcf2.py غير موجودة"))
    items = await asyncio.to_thread(q.resolve_sequence, [str(t) for t in body.texts])
    return {"items": items}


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
        "text_hex": "#FFFFFF", "outline_hex": "#000000",
        "glow_size": 0, "glow_hex": "#FFFFFF", "tashkeel_hex": "", "font_path_specific": ""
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
    
    text_to_update.update(settings.dict(exclude_none=True))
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
async def studio_page(request: Request):
    return _html_page("studio.html", request, _NO_CACHE)


def _clean_word_starts(v: Any) -> Optional[List[float]]:
    """توقيت بداية كل كلمة (قائمة أرقام منتهية) أو None."""
    if not isinstance(v, list) or not v or len(v) > 2000:
        return None
    try:
        out = [round(float(x), 3) for x in v]
    except (TypeError, ValueError):
        return None
    return out if all(math.isfinite(x) for x in out) else None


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
        ws = _clean_word_starts(seg.get("word_starts"))
        if ws:
            item["word_starts"] = ws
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
    prune_missing_media(state)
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
            item = {"index": index, "name": os.path.basename(media_path), "kind": kind}
            if kind == "video":
                try:
                    item["duration"] = await asyncio.to_thread(get_media_duration, media_path)
                except Exception:
                    item["duration"] = 0.0
            media.append(item)
    plan = state.media_plan if (state.media_plan and len(state.media_plan) == len(media)) else []
    return JSONResponse(content={
        "segments": segments,
        "audio": audio,
        "media": media,
        "media_plan": plan,
        "media_offsets": (state.media_offsets if (plan and state.media_offsets and len(state.media_offsets) == len(media)) else []),
        "media_starts": (state.media_starts if (plan and state.media_starts and len(state.media_starts) == len(media)) else []),
        "can_undo_trim": bool(state.audio_trim_stack),
        "texts": state.extra_texts,
        "has_font": bool(state.font_file_path and os.path.isfile(state.font_file_path)),
    }, headers=_NO_CACHE)


class MediaPlanBody(BaseModel):
    durations: List[float] = Field(..., min_length=1, max_length=200)
    starts: Optional[List[float]] = Field(None, max_length=200, description="بداية كل خلفية بالثواني (الوضع اليدوي)")
    offsets: Optional[List[float]] = Field(None, max_length=200, description="من أي ثانية في الفيديو الأصلي تبدأ كل خلفية (بعد القص بالموس)")


def _validate_layout(durations: List[float], starts: Optional[List[float]], offsets: Optional[List[float]], n: int) -> None:
    if len(durations) != n:
        raise HTTPException(status_code=400, detail="عدد المدد لا يطابق عدد الخلفيات.")
    if any((not math.isfinite(d)) or d < 0.3 or d > 3600 for d in durations):
        raise HTTPException(status_code=400, detail="مدة الخلفية يجب أن تكون بين 0.3 و3600 ثانية.")
    for name, arr in (("البداية", starts), ("إزاحة الفيديو", offsets)):
        if arr is None:
            continue
        if len(arr) != n:
            raise HTTPException(status_code=400, detail=f"عدد قيم {name} لا يطابق عدد الخلفيات.")
        if any((not math.isfinite(x)) or x < 0 or x > 36000 for x in arr):
            raise HTTPException(status_code=400, detail=f"قيمة {name} يجب أن تكون بين 0 و36000 ثانية.")


@app.put("/media/plan", tags=["3. Manage Texts"])
async def set_media_plan(*, state: AppState = Depends(get_state), body: MediaPlanBody):
    """مدة (وبداية اختياريًا) كل خلفية كما تُضبط من شريط الخلفيات؛ تُستخدم عند التوليد."""
    _validate_layout(body.durations, body.starts, body.offsets, len(state.media_files))
    state.media_plan = [round(float(d), 2) for d in body.durations]
    state.media_starts = [round(float(x), 2) for x in body.starts] if body.starts is not None else None
    state.media_offsets = [round(float(x), 2) for x in body.offsets] if body.offsets is not None else None
    return {"ok": True, "durations": state.media_plan, "starts": state.media_starts}


@app.delete("/media/plan", tags=["3. Manage Texts"])
async def reset_media_plan(*, state: AppState = Depends(get_state)):
    state.media_plan = None
    state.media_starts = None
    state.media_offsets = None
    return {"ok": True}


class MediaSplitBody(BaseModel):
    index: int = Field(..., ge=0)
    durations: List[float] = Field(..., min_length=2, max_length=200)
    starts: List[float] = Field(..., max_length=200)
    offsets: List[float] = Field(..., max_length=200)


@app.post("/media/split", tags=["3. Manage Texts"])
async def split_media_item(*, state: AppState = Depends(get_state), body: MediaSplitBody):
    """قص خلفية بالموس: يكرّر عنصر الخلفية (نفس الملف) بعده مباشرة، والواجهة ترسل التوقيت الجديد كاملًا."""
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لا يمكن قص الخلفية أثناء التوليد.")
    prune_missing_media(state)
    n = len(state.media_files)
    if body.index >= n:
        raise HTTPException(status_code=404, detail="الخلفية غير موجودة — حدّث الصفحة وجرّب تاني.")
    _validate_layout(body.durations, body.starts, body.offsets, n + 1)
    state.media_files.insert(body.index + 1, state.media_files[body.index])
    state.media_plan = [round(float(d), 2) for d in body.durations]
    state.media_starts = [round(float(x), 2) for x in body.starts]
    state.media_offsets = [round(float(x), 2) for x in body.offsets]
    return {"ok": True, "total": len(state.media_files)}


class MediaArrangeBody(BaseModel):
    map: List[int] = Field(..., min_length=1, max_length=200, description="لكل خلفية: رقم الملف (من الملفات المرفوعة) اللي تستخدمه")
    durations: List[float] = Field(..., min_length=1, max_length=200)
    starts: Optional[List[float]] = Field(None, max_length=200)
    offsets: Optional[List[float]] = Field(None, max_length=200)


@app.post("/media/arrange", tags=["3. Manage Texts"])
async def arrange_media(*, state: AppState = Depends(get_state), body: MediaArrangeBody):
    """يرتّب الخلفيات بعد رفع كل ملف مرة واحدة: الواجهة بتبعت الملفات الفريدة بس، وهنا نكرر الملف لكل جزء اتقص منه
    ونحط التوقيت كله في طلب صغير واحد (بدل رفع نفس الفيديو أكتر من مرة)."""
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لا يمكن ترتيب الخلفيات أثناء التوليد.")
    prune_missing_media(state)
    n = len(state.media_files)
    if any(j < 0 or j >= n for j in body.map):
        raise HTTPException(status_code=400, detail="ترتيب الخلفيات لا يطابق الملفات المرفوعة.")
    _validate_layout(body.durations, body.starts, body.offsets, len(body.map))
    state.media_files = [state.media_files[j] for j in body.map]
    state.media_plan = [round(float(d), 2) for d in body.durations]
    state.media_starts = [round(float(x), 2) for x in body.starts] if body.starts is not None else None
    state.media_offsets = [round(float(x), 2) for x in body.offsets] if body.offsets is not None else None
    return {"ok": True, "total": len(state.media_files)}


class AudioTrimBody(BaseModel):
    start: float = Field(0.0, ge=0, description="من ثانية")
    end: Optional[float] = Field(None, description="إلى ثانية (فاضي = للنهاية)")
    shift_segments: bool = Field(True, description="إزاحة توقيت النصوص ليطابق الصوت بعد القص")


@app.post("/audio/trim", tags=["3. Manage Texts"])
async def trim_audio_endpoint(*, state: AppState = Depends(get_state), body: AudioTrimBody):
    """قص الصوت الحالي (من/إلى) مع إزاحة توقيت النصوص تلقائيًا. يمكن التراجع عن آخر قص."""
    if state.busy():
        raise HTTPException(status_code=409, detail="لا يمكن قص الصوت أثناء توليد فيديو أو تفريغ.")
    src = state.audio_file_path
    if not src or not os.path.isfile(src):
        raise HTTPException(status_code=400, detail="ارفع ملف الصوت أولًا.")
    try:
        full = await asyncio.to_thread(get_media_duration, src)
        start, end = _check_trim_range(full, body.start, body.end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if start <= 0 and end is None:
        raise HTTPException(status_code=400, detail="الحدود دي هتسيب الصوت كما هو. حدّد بداية أو نهاية مختلفة.")
    stem = os.path.splitext(os.path.basename(src))[0]
    stem = re.sub(r"(_مقصوص)+$", "", stem) or "audio"
    dst = unique_path(state.temp_dir, clean_filename(stem + "_مقصوص.m4a"))
    try:
        await asyncio.to_thread(trim_audio_file, src, dst, start, end)
        new_len = await asyncio.to_thread(get_media_duration, dst)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"تعذر قص الصوت: {exc}")
    snap: Dict[str, Any] = {"audio": src, "json": state.json_file_path, "offset": start}
    kept = None
    if body.shift_segments and state.json_file_path and os.path.isfile(state.json_file_path):
        out_json = unique_path(state.temp_dir, "segments_after_trim.json")
        try:
            kept = await asyncio.to_thread(shift_segments_file, state.json_file_path, out_json, start, new_len)
            state.json_file_path = out_json
        except Exception as exc:
            print(f"[قص الصوت] تعذرت إزاحة النصوص: {exc}")
    state.audio_trim_stack.append(snap)
    del state.audio_trim_stack[:-5]
    state.audio_file_path = dst
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
    db_persist(state, [("audio", dst)], replace_first=True)
    return {"ok": True, "duration": round(new_len, 2), "segments_kept": kept, "can_undo": True}


@app.post("/audio/trim/undo", tags=["3. Manage Texts"])
async def trim_audio_undo(*, state: AppState = Depends(get_state)):
    """يرجع الصوت والنصوص لما قبل آخر قص (تعديلات النصوص بعد القص تضيع)."""
    if state.busy():
        raise HTTPException(status_code=409, detail="لا يمكن التراجع أثناء توليد فيديو أو تفريغ.")
    if not state.audio_trim_stack:
        raise HTTPException(status_code=400, detail="مفيش قص للتراجع عنه.")
    snap = state.audio_trim_stack.pop()
    if not snap["audio"] or not os.path.isfile(snap["audio"]):
        raise HTTPException(status_code=410, detail="الصوت الأصلي لم يعد موجودًا.")
    state.audio_file_path = snap["audio"]
    if snap["json"] and os.path.isfile(snap["json"]):
        state.json_file_path = snap["json"]
    state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
    state.asr_status = {"status": "idle", "message": "لم يبدأ التفريغ.", "progress": 0}
    return {"ok": True, "can_undo": bool(state.audio_trim_stack)}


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
        ws = _clean_word_starts(seg.get("word_starts"))
        if ws and len(ws) == len(text.split()):
            item["word_starts"] = ws
        cleaned.append(item)
    cleaned.sort(key=lambda x: x["start"])
    out_path = os.path.join(state.temp_dir, "studio_segments.json")
    def _write_segments():
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False, indent=2)
    await asyncio.to_thread(_write_segments)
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


@app.post("/studio/text_overlays", tags=["4. Generate Video"])
async def upload_text_overlays(*, state: AppState = Depends(get_state), meta: str = Form(...), files: List[UploadFile] = File(default=[])):
    """يستقبل صور النصوص (PNG مقصوصة) التي رسمها الاستوديو في المتصفح تمامًا كما تظهر في المعاينة."""
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لا يمكن تحديث صور النصوص أثناء التوليد.")
    try:
        info = json.loads(meta)
        width, height = int(info["width"]), int(info["height"])
        items = info["items"]
        assert 64 <= width <= 8192 and 64 <= height <= 8192 and isinstance(items, list) and len(items) <= 3000
    except Exception:
        raise HTTPException(status_code=400, detail="بيانات صور النصوص غير صالحة.")
    by_name = {f.filename: f for f in files}
    shutil.rmtree(state.overlay_dir, ignore_errors=True)
    os.makedirs(state.overlay_dir, exist_ok=True)
    table: Dict[str, Any] = {"width": width, "height": height, "main": {}, "extra": {}}
    for n, it in enumerate(items):
        try:
            kind, key, x, y, fname = it["kind"], str(it["key"]), int(it["x"]), int(it["y"]), it["file"]
            if kind not in ("main", "extra") or x < 0 or y < 0 or x >= width or y >= height:
                continue
            up = by_name.get(fname + ".png") or by_name.get(fname)
            if up is None:
                continue
            data_bytes = await up.read()
            if not data_bytes or len(data_bytes) > 25 * 1024 * 1024:
                continue
            path = os.path.join(state.overlay_dir, f"ov_{n}.png")
            with open(path, "wb") as fh:
                fh.write(data_bytes)
            with Image.open(path) as im:   # تحقق أنها صورة صالحة وضمن حدود الإطار
                im.verify()
            with Image.open(path) as im:
                if x + im.width > width or y + im.height > height:
                    os.remove(path)
                    continue
            table[kind][key] = {"path": path, "x": x, "y": y}
        except Exception:
            continue
    state.text_overlays = table
    return {"ok": True, "main": len(table["main"]), "extra": len(table["extra"])}


@app.post("/generate", tags=["4. Generate Video"])
async def generate_video_endpoint(*, request: Request, state: AppState = Depends(get_state), 
    background_tasks: BackgroundTasks,
    output_filename: str = Form("final_video.mp4", description="اسم ملف الفيديو النهائي"),
    design: Literal["يوتيوب", "تيك توك"] = Form("يوتيوب"),
    quality: Literal["SD", "HD", "FullHD", "2K", "4K"] = Form("FullHD"),
    fps: int = Form(30, ge=1),
    scale_mode: Literal["fit_center", "center_crop"] = Form("fit_center", description="طريقة تحجيم الوسائط"),
    video_mode: Literal["loop", "sequence", "manual"] = Form("loop", description="طريقة عرض الخلفيات: تكرار | تتابع | يدوي (بدون تكرار وأسود بعد آخر خلفية)"),
    video_clip_duration: int = Form(20, ge=1, description="مدة المقطع بالثواني (لوضع sequence)"),
    text_effect: Literal["none", "fade", "slide_up", "slide_down", "slide_left", "slide_right"] = Form("none", description="تأثير ظهور النصوص"),
    text_effect_dur: float = Form(0.4, ge=0.1, le=2.0, description="مدة تأثير النص بالثواني"),
    image_effect: Literal["none", "zoom_in", "zoom_out", "pan_left", "pan_right"] = Form("none", description="حركة الصور (Ken Burns)"),
    image_fade: bool = Form(False, description="مزج تدريجي بين الخلفيات (صور وفيديوهات)"),
    image_fade_dur: float = Form(1.0, ge=0.1, le=5.0, description="مدة المزج بين خلفيتين بالثواني"),
    fade_style: Literal["cross", "dip"] = Form("cross", description="نوع الانتقال: cross = ذوبان، dip = عبر الأسود"),
    bloom: int = Form(0, ge=0, le=100, description="شدة التوهج (Bloom) على الفيديو كله (0 = بدون)"),
    ambiance_fx: Literal["none", "snow", "rain", "confetti", "bubbles", "fireflies", "leaves"] = Form("none", description="تأثير جوّي فوق الفيديو"),
    ambiance_intensity: int = Form(60, ge=10, le=100, description="كثافة التأثير الجوّي"),
    use_overlays: bool = Form(False, description="استخدام صور النصوص المرسومة في الاستوديو (مطابقة للمعاينة)"),
    run_at: str = Form("", description="ميعاد التصدير ISO (للأدمن)"),
):
    """
    بدء عملية توليد الفيديو في الخلفية.
    """
    _missing = missing_required_files(state)
    if _missing:
        raise HTTPException(status_code=400, detail="ملفات ناقصة: " + "، ".join(_missing) + ". ارفعها أولًا (من الاستوديو: رفع ملفات).")
    if state.generation_status.get("status") == "processing":
        raise HTTPException(status_code=409, detail="لديك عملية توليد قيد التنفيذ بالفعل. انتظر حتى تنتهي.")

    # --- نظام VG: قيود الجودة والطول + خصم النقاط ---
    vip = read_vip(request) is not None
    if not vip:
        if quality not in VG_FREE_QUALITIES:
            raise HTTPException(status_code=403, detail=f"جودة {quality} متاحة لحسابات VIP فقط. اختر FullHD أو أقل.")
        fps = min(fps, VG_FREE_MAX_FPS)
        try:
            audio_len = await asyncio.to_thread(get_media_duration, state.audio_file_path)
        except FileNotFoundError:
            raise HTTPException(status_code=503, detail="ffprobe غير موجود على الخادم.")
        if audio_len > VG_FREE_MAX_SECONDS:
            raise HTTPException(status_code=413, detail=f"أقصى طول فيديو في الحساب العادي {VG_FREE_MAX_SECONDS // 60} دقائق. قصّ الصوت أو سجّل دخول VIP.")
    if run_at:
        if not (admin.is_admin(request) and admin_videos is not None and db_store.ENABLED):
            raise HTTPException(status_code=403, detail="الجدولة للأدمن ومحتاجة التخزين مفعّل.")
        name = clean_filename(output_filename.strip(), "final_video.mp4")
        name += "" if name.lower().endswith(".mp4") else ".mp4"
        snap = admin_videos.snapshot(state, {
            "text_effect": text_effect, "text_effect_dur": text_effect_dur, "image_effect": image_effect,
            "image_fade": image_fade, "image_fade_dur": image_fade_dur, "fade_style": fade_style, "bloom": bloom, "use_overlays": use_overlays, "ambiance_fx": ambiance_fx,
            "ambiance_intensity": ambiance_intensity, "design": design, "quality": quality, "fps": fps,
            "scale_mode": scale_mode, "video_mode": video_mode, "video_clip_duration": video_clip_duration})
        if not snap or not await asyncio.to_thread(admin_videos.archive, snap, None, name, run_at):
            raise HTTPException(status_code=502, detail="تعذر حفظ الميعاد.")
        return {"scheduled": run_at}
    charge = vg_charge(request, quality)

    output_filename = clean_filename(output_filename.strip(), "final_video.mp4")
    if not output_filename.lower().endswith(".mp4"):
        output_filename += ".mp4"

    state.cancel.discard("gen")
    state.gen_task = None
    state.lib_save = admin.is_admin(request)
    state.generation_status = {"status": "processing", "message": "Task accepted, preparing to generate...", "filename": output_filename}
    background_tasks.add_task(do_generate_video, state, output_filename, design, quality, fps, scale_mode, video_mode, video_clip_duration,
                              {"text_effect": text_effect, "text_effect_dur": text_effect_dur, "image_effect": image_effect, "image_fade": image_fade, "image_fade_dur": image_fade_dur, "fade_style": fade_style, "bloom": bloom, "use_overlays": use_overlays, "ambiance_fx": ambiance_fx, "ambiance_intensity": ambiance_intensity}, vip, charge)
    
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
    elif db_store.ENABLED and safe in state.exports:
        url = await asyncio.to_thread(db_store.presigned_download, state.exports[safe], safe)
        if url:
            return RedirectResponse(url, status_code=302)
        return JSONResponse(status_code=404, content={"message": "Video not found."})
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

@app.post("/leave", tags=["6. Status & Cleanup"])
async def leave_page(request: Request):
    st = SESSIONS.get(request.state.sid)
    if st is not None:
        st.left_at = time.time()
    return Response(status_code=204)


@app.get("/jobs", tags=["6. Status & Cleanup"])
async def jobs_status(*, state: AppState = Depends(get_state)):
    return JSONResponse(content={"gen": state.generation_status, "asr": state.asr_status, "yt": state.yt_status},
                        headers={"Cache-Control": "no-store"})


@app.post("/cancel", tags=["6. Status & Cleanup"])
async def cancel_jobs(*, state: AppState = Depends(get_state)):
    state.request_cancel()
    return {"message": "جاري الإيقاف"}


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


# --- مشاريع Neon: حفظ / قائمة / فتح / حذف ---
class ProjectSave(BaseModel):
    name: Optional[str] = Field(None, max_length=200)


def _need_db():
    if not db_store.ENABLED:
        raise HTTPException(status_code=503, detail="تخزين المشاريع غير مفعّل (DATABASE_URL / S3_* غير مضبوطة).")


@app.get("/project/status", tags=["7. Projects"])
async def project_status(*, state: AppState = Depends(get_state)):
    return {"enabled": db_store.ENABLED, "missing": db_store.missing_vars(), "project_id": state.project_id}


@app.get("/project/list", tags=["7. Projects"])
async def project_list(*, state: AppState = Depends(get_state)):
    _need_db()
    return {"projects": await asyncio.to_thread(db_store.list_projects, state.uid)}


@app.post("/project/save", tags=["7. Projects"])
async def project_save(*, state: AppState = Depends(get_state), body: ProjectSave = Body(default=ProjectSave())):
    """يحفظ النصوص وخطة الخلفيات واسم المشروع (الملفات المرفوعة تُحفظ تلقائيًا عند رفعها)."""
    _need_db()
    pid = await asyncio.to_thread(db_project_id, state)
    await asyncio.to_thread(db_store.save_project_data, pid, name=body.name,
                            texts=state.extra_texts, media_plan=state.media_plan)
    return {"project_id": pid, "message": "تم حفظ المشروع."}


@app.post("/project/open/{project_id}", tags=["7. Projects"])
async def project_open(*, state: AppState = Depends(get_state), project_id: str):
    _need_db()
    if state.busy():
        raise HTTPException(status_code=409, detail="لا يمكن فتح مشروع أثناء توليد فيديو أو تفريغ صوت.")
    proj = await asyncio.to_thread(db_store.load_project, state.uid, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="المشروع غير موجود.")
    media: List[str] = []
    for f in proj["files"]:
        dest = os.path.join(state.temp_dir, clean_filename(f["filename"]))
        await asyncio.to_thread(db_store.download_file, f["id"], dest)
        k = f["kind"]
        if k == "audio":
            state.audio_file_path = dest
        elif k == "json":
            state.json_file_path = dest
        elif k == "font":
            state.font_file_path = dest
        elif k in ("image", "video"):
            media.append(dest)
    state.media_files = media
    texts = proj.get("texts")
    if isinstance(texts, list) and texts and any(t.get("id") == 0 for t in texts if isinstance(t, dict)):
        state.extra_texts = texts
        state.next_extra_text_id = max(int(t.get("id", 0)) for t in texts) + 1
    plan = proj.get("media_plan")
    state.media_plan = plan if isinstance(plan, list) and len(plan) == len(media) else None
    state.media_starts = None
    state.media_offsets = None
    state.audio_trim_stack = []
    state.project_id = proj["id"]
    return {"project_id": proj["id"], "name": proj["name"], "files": len(proj["files"])}


@app.delete("/project/{project_id}", tags=["7. Projects"])
async def project_delete(*, state: AppState = Depends(get_state), project_id: str):
    _need_db()
    ok = await asyncio.to_thread(db_store.delete_project, state.uid, project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="المشروع غير موجود.")
    if state.project_id == project_id:
        state.project_id = None
    return {"message": "تم حذف المشروع وملفاته."}


# إضافة اختيارية: زر تحويل المشروع إلى exe (لو ملف exe_addon.py موجود)
try:
    import exe_addon
    exe_addon.setup(app, APP_DIR)
except ImportError:
    pass


try:
    import ai_director
    app.include_router(ai_director.build_router(get_state, get_filter_surahs, get_media_duration))
except ImportError as exc:     # الموقع يعمل حتى لو ملف المخرج الذكي ناقص
    print(f"[AI] المخرج القرآني معطل: {exc}")

# استوديو الصوت المدمج
@app.get("/audio_studio.js", include_in_schema=False)
async def audio_studio_script():
    return FileResponse(os.path.join(APP_DIR, "audio_studio.js"), media_type="application/javascript", headers=_HOME_NO_CACHE)

try:
    import audio_studio
    app.include_router(audio_studio.build_router(sys.modules[__name__]))
except ImportError as exc:
    print(f"[استوديو الصوت] معطل: {exc}")

admin.install(sys.modules[__name__])   # لوحة الأدمن

try:
    import admin_videos
    admin_videos.install(sys.modules[__name__])   # محفظة فيديوهات الأدمن
except ImportError as exc:
    admin_videos = None
    print(f"[LIB] محفظة الفيديوهات معطلة: {exc}")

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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
محمّل مقاطع يوتيوب  |  الأداة (بدون واجهة)
==========================================
الأداة دي مفيهاش نافذة خالص. الإضافة هي اللي بتشغّلها وبتقفلها وبتتحكم فيها كلها
(الإعدادات، المقاطع، التنزيل، الإلغاء، فتح الفولدر...) عن طريق Chrome Native Messaging.

الاستخدام العادي:
    1) شغّل  تثبيت.bat  مرة واحدة (بيسجّل الأداة في Chrome).
    2) من الإضافة اضغط «تشغيل الأداة» — وللإيقاف اضغط «إيقاف الأداة».

أوامر للمستخدم (اختيارية):
    python yt_clip_downloader_host.py --install     تسجيل الأداة في المتصفح
    python yt_clip_downloader_host.py --uninstall   إلغاء التسجيل
    python yt_clip_downloader_host.py --check       فحص المتطلبات (yt-dlp / ffmpeg / Deno)

المتطلبات:
    pip install -U "yt-dlp[default]"
    + ffmpeg (مثبّت على النظام أو ffmpeg.exe جنب الملف ده)
    + Deno 2.3+ أو Node 22+ (يوتيوب بيحتاجه)
"""

import copy
import glob
import html
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urljoin

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

HOST_NAME = "com.ytclip.downloader"
VERSION = "3.2.0"
# ID الثابت للإضافة (متحدد بالمفتاح اللي جوه manifest.json بتاع الإضافة).
DEFAULT_EXTENSION_ID = "gajfcoemfmnncnbdlnbdladeiploglhf"

HERE = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# مسارات ffmpeg / ملف السجل
# --------------------------------------------------------------------------
def _base_dirs():
    """Folders to look for ffmpeg in: next to the .exe, or bundled inside it."""
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(sys.executable))
        if hasattr(sys, "_MEIPASS"):
            dirs.append(sys._MEIPASS)
    else:
        dirs.append(HERE)
    return dirs


# Make the ffmpeg sitting next to this script visible to yt-dlp (its partial-download
# check looks in PATH and ignores the ffmpeg_location option).
for _d in _base_dirs():
    os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")


def _log_path():
    for d in (HERE, tempfile.gettempdir()):
        try:
            p = os.path.join(d, "ytclip_host.log")
            with open(p, "a", encoding="utf-8"):
                pass
            return p
        except OSError:
            continue
    return None


LOG_PATH = _log_path()


def dbg(msg):
    """Debug log file next to the script (for troubleshooting only)."""
    if not LOG_PATH:
        return
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + str(msg) + "\n")
    except Exception:  # noqa
        pass


def _trim_log():
    try:
        if LOG_PATH and os.path.getsize(LOG_PATH) > 256 * 1024:
            with open(LOG_PATH, "rb") as f:
                f.seek(-64 * 1024, os.SEEK_END)
                tail = f.read()
            with open(LOG_PATH, "wb") as f:
                f.write(tail)
    except Exception:  # noqa
        pass


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
YT_HOST_RE = re.compile(r"^https?://([\w-]+\.)*(youtube\.com|youtu\.be|youtube-nocookie\.com)(/|$|:)", re.I)


def strip_ansi(text):
    return ANSI_RE.sub("", str(text))


def fmt_time(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    if abs(s - round(s)) < 1e-9:
        return f"{h:02d}:{m:02d}:{int(round(s)):02d}"
    return f"{h:02d}:{m:02d}:{s:04.1f}"


def fmt_eta(seconds):
    """Seconds -> short Arabic 'remaining time' text."""
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return f"{seconds} ثانية"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m} دقيقة و {s} ثانية"
    h, m = divmod(m, 60)
    return f"{h} ساعة و {m} دقيقة"


def fmt_label(seconds):
    return fmt_time(seconds).replace(":", "-").replace(".", "_")


def find_ffmpeg_dir():
    if shutil.which("ffmpeg"):
        return True, None
    exe = "ffmpeg.exe" if IS_WIN else "ffmpeg"
    for here in _base_dirs():
        if os.path.isfile(os.path.join(here, exe)):
            return True, here
    return False, None


def build_video_format(height, container):
    h = f"[height<={height}]" if height else ""
    if container == "mp4":
        # Prefer H.264/AVC video + AAC audio for broad compatibility with
        # Windows' built-in players. Fall back only when an AVC stream is absent.
        return (
            f"bv*{h}[ext=mp4][vcodec^=avc1]+ba[ext=m4a]/"
            f"bv*{h}[vcodec^=avc1]+ba/"
            f"b{h}[ext=mp4][vcodec^=avc1]/"
            f"bv*{h}+ba/b{h}/b"
        )
    return f"bv*{h}+ba/b{h}/b"


def open_folder(path):
    try:
        if IS_WIN:
            os.startfile(path)  # noqa
        elif IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:  # noqa
        return False


def default_outdir():
    return os.path.join(os.path.expanduser("~"), "Downloads", "YT-Clips")


def is_youtube(url):
    return bool(YT_HOST_RE.match(url or ""))


def _version_tuple(text):
    match = re.search(r"(?:^|\s)v?(\d+)\.(\d+)\.(\d+)", str(text))
    return tuple(map(int, match.groups())) if match else None


def find_youtube_js_runtime():
    """Find a current supported JS runtime for yt-dlp's YouTube challenge solver."""
    candidates = (("deno", (2, 3, 0)), ("node", (22, 0, 0)))
    for name, minimum in candidates:
        possible_paths = [shutil.which(name)]
        if IS_WIN:
            # Installers put these here even when this process' PATH is stale
            # (Chrome keeps the PATH it was started with).
            home = os.path.expanduser("~")
            local = os.environ.get("LOCALAPPDATA", "")
            pf = os.environ.get("ProgramFiles", r"C:\Program Files")
            if name == "deno":
                possible_paths.extend([
                    os.path.join(home, ".deno", "bin", "deno.exe"),
                    os.path.join(local, "Microsoft", "WinGet", "Links", "deno.exe"),
                    os.path.join(HERE, "deno.exe"),
                ])
            else:
                possible_paths.extend([
                    os.path.join(pf, "nodejs", "node.exe"),
                    os.path.join(HERE, "node.exe"),
                ])
        seen = set()
        path = next((c for c in possible_paths
                     if c and c not in seen and not seen.add(c) and os.path.isfile(c)), None)
        if not path:
            continue
        try:
            kwargs = {"capture_output": True, "text": True, "timeout": 8}
            if IS_WIN:
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            kwargs["stdin"] = subprocess.DEVNULL
            result = subprocess.run([path, "--version"], **kwargs)
            version_text = (result.stdout or result.stderr or "").strip().splitlines()[0]
            version = _version_tuple(version_text)
            if result.returncode == 0 and version and version >= minimum:
                return name, path, version_text
        except (OSError, subprocess.SubprocessError, IndexError):
            continue
    return None, None, None


JS_RUNTIME_ERROR = (
    "يوتيوب محتاج JavaScript Runtime حديث عشان yt-dlp يقدر يقرأ بيانات الفيديو.\n\n"
    "ثبّت Deno 2.3 أو أحدث (أو Node.js 22+) بتشغيل ملف تثبيت.bat، "
    "وبعدين اقفل الأداة وشغّلها تاني من الإضافة."
)

# --------------------------------------------------------------------------
# yt-dlp (بنحمّله بحذر عشان لو ناقص نبلّغ الإضافة بدل ما الأداة تقع فجأة)
# --------------------------------------------------------------------------
YTDLP_ERROR = None
try:
    import yt_dlp
    from yt_dlp.utils import download_range_func
except Exception as _e:  # noqa
    yt_dlp = None
    download_range_func = None
    YTDLP_ERROR = str(_e)

# --------------------------------------------------------------------------
# الإعدادات (بتيجي من الإضافة، وهنا بنتأكد منها)
# --------------------------------------------------------------------------
ACODECS = ("mp3", "m4a", "opus", "wav")
ABITRATES = ("320", "256", "192", "128", "96")
CONTAINERS = ("mp4", "mkv")


def _clamp_int(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def clean_settings(s):
    s = s if isinstance(s, dict) else {}
    q = str(s.get("quality", "best"))
    height = None
    if q != "best":
        m = re.match(r"^(\d{3,4})p?$", q)
        height = int(m.group(1)) if m else None
    return {
        "kind": "audio" if s.get("kind") == "audio" else "video",
        "height": height,
        "container": s.get("container") if s.get("container") in CONTAINERS else "mp4",
        "acodec": s.get("acodec") if s.get("acodec") in ACODECS else "mp3",
        "abitrate": str(s.get("abitrate")) if str(s.get("abitrate")) in ABITRATES else "192",
        "precise": bool(s.get("precise", False)),
        "outdir": str(s.get("outdir") or "").strip(),
        "fragments": _clamp_int(s.get("concurrentFragments"), 1, 16, 8),
        "retries": _clamp_int(s.get("retries"), 0, 50, 10),
        "subs": bool(s.get("subs", False)),
        "subs_lang": (re.sub(r"[^A-Za-z-]", "", str(s.get("subLang") or "ar"))[:8] or "ar"),
        "subs_mt": bool(s.get("subsAllowMT", True)),
    }


# --------------------------------------------------------------------------
# قناة الاتصال مع Chrome (Native Messaging: 4 bytes length + JSON)
# --------------------------------------------------------------------------
class Channel:
    def __init__(self, fin, fout):
        self.fin = fin
        self.fout = fout
        self.lock = threading.Lock()

    def send(self, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        if len(data) > 900_000:  # Chrome rejects host->browser messages over 1 MB
            data = json.dumps({"event": "log", "line": "(رسالة كبيرة اتشالت)"},
                              ensure_ascii=False).encode("utf-8")
        with self.lock:
            try:
                self.fout.write(struct.pack("=I", len(data)))
                self.fout.write(data)
                self.fout.flush()
            except (OSError, ValueError):
                dbg("pipe to browser closed while sending")
                os._exit(0)

    def _read_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.fin.read(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def recv(self):
        raw = self._read_exact(4)
        if raw is None:
            return None
        (n,) = struct.unpack("=I", raw)
        body = self._read_exact(n)
        if body is None:
            return None
        return json.loads(body.decode("utf-8"))


def setup_stdio():
    """Take the real stdin/stdout for the protocol; point fd 0/1 at devnull so that
    stray prints (or child processes like ffmpeg) can never corrupt or steal the stream."""
    in_fd = os.dup(0)
    out_fd = os.dup(1)
    if IS_WIN:
        import msvcrt
        msvcrt.setmode(in_fd, os.O_BINARY)
        msvcrt.setmode(out_fd, os.O_BINARY)
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout
    return Channel(os.fdopen(in_fd, "rb"), os.fdopen(out_fd, "wb"))


def _hide_console():
    """If Windows gave us a console window, hide it — the tool must stay invisible."""
    if not IS_WIN:
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:  # noqa
        pass


def _kill_children_on_exit():
    """Make sure ffmpeg & co. die together with this process (also if Chrome kills us)."""
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class BASIC(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                            ("PerJobUserTimeLimit", ctypes.c_longlong),
                            ("LimitFlags", wintypes.DWORD),
                            ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t),
                            ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t),
                            ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class EXT(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                            ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            k32 = ctypes.windll.kernel32
            job = k32.CreateJobObjectW(None, None)
            info = EXT()
            info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())
            globals()["_JOB_HANDLE"] = job  # keep the handle alive until we exit
        except Exception as e:  # noqa
            dbg(f"job object failed: {e}")
    else:
        try:
            os.setpgrp()
        except OSError:
            pass


# --------------------------------------------------------------------------
# yt-dlp logger -> يبعت السطور للإضافة
# --------------------------------------------------------------------------
class EventLogger:
    def __init__(self, tool):
        self.tool = tool

    def debug(self, msg):
        msg = strip_ansi(msg)
        if not msg.startswith("[debug]"):
            self.tool.log(msg)

    def info(self, msg):
        self.tool.log(strip_ansi(msg))

    def warning(self, msg):
        self.tool.log("WARNING: " + strip_ansi(msg))

    def error(self, msg):
        self.tool.log("ERROR: " + strip_ansi(msg))



# --------------------------------------------------------------------------
# الترجمة
# بنجيب ترجمة يوتيوب بصيغة json3 (فيها وقت كل جملة بالمللي ثانية)، وبنقصّها
# ونزحزحها على حسب المقطع نفسه، فتطلع متقارنة مع الصوت/الفيديو اللي نزل.
# --------------------------------------------------------------------------
SUB_MIN_LEN = 0.35        # أقل مدة لظهور سطر ترجمة (ثانية)
SUB_CHUNK_CHARS = 38      # الجملة الطويلة في التفريغ التلقائي بتتقسم أسطر بالحجم ده
SUB_KIND_LABEL = {
    "manual": "ترجمة عربية يدوية (أدق نوع)",
    "auto": "تفريغ تلقائي من يوتيوب للكلام العربي",
    "machine": "ترجمة آلية من يوتيوب (دقتها أقل — راجعها)",
}
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def pick_subtitle(info, lang="ar", allow_mt=True):
    """Choose the best track. -> (key, is_auto, kind) or None.
    kind: manual (صنعها إنسان) | auto (تفريغ تلقائي لنفس لغة الكلام) | machine (ترجمة آلية)."""
    lang = (lang or "ar").lower()
    subs = info.get("subtitles") or {}
    autos = info.get("automatic_captions") or {}
    manual = [k for k in subs if k.lower() == lang or k.lower().startswith(lang + "-")]
    if manual:
        return (lang if lang in subs else sorted(manual)[0]), False, "manual"
    if f"{lang}-orig" in autos:
        return f"{lang}-orig", True, "auto"
    plain = [k for k in autos if k.lower() == lang]
    if plain:
        if str(info.get("language") or "").lower().startswith(lang):
            return plain[0], True, "auto"
        return (plain[0], True, "machine") if allow_mt else None
    return None


def _clean_text(text):
    text = html.unescape(text.replace("\u200b", "").replace("\xa0", " "))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.replace("\r", "").split("\n")]
    return "\n".join(ln for ln in lines if ln)


# cue = (start, end, text, words)  ; words = [(t, "word")] للتفريغ التلقائي (وقت كل كلمة) وإلا None
def _event_cues(e):
    segs = [sg for sg in (e.get("segs") or []) if "utf8" in sg]
    if not segs:
        return []
    base = (e.get("tStartMs") or 0) / 1000.0
    end = base + (e.get("dDurationMs") or 0) / 1000.0
    if not "".join(sg["utf8"] for sg in segs).strip():
        return []
    word_timed = len(segs) > 1 and any(sg.get("tOffsetMs") for sg in segs)
    if not word_timed:                       # ترجمة يدوية: السطر كله بتوقيت واحد
        return [(base, end, _clean_text("".join(sg["utf8"] for sg in segs)), None)]
    # تفريغ تلقائي: كل كلمة ليها وقتها، فبنقسّم الجملة الطويلة لأسطر قصيرة بتوقيتها الحقيقي
    chunks, cur, size = [], [], 0
    for sg in segs:
        t = base + (sg.get("tOffsetMs") or 0) / 1000.0
        w = sg["utf8"]
        if not w.strip():
            if cur and "\n" in w:
                chunks.append(cur); cur, size = [], 0
            continue
        cur.append((t, w)); size += len(w)
        if size >= SUB_CHUNK_CHARS:
            chunks.append(cur); cur, size = [], 0
    if cur:
        chunks.append(cur)
    out = []
    for i, ch in enumerate(chunks):
        st = ch[0][0]
        en = chunks[i + 1][0][0] if i + 1 < len(chunks) else max(end, st + 1.0)
        out.append((st, en, _clean_text("".join(w for _, w in ch)), ch))
    return out


def normalize_cues(cues):
    cues = sorted((c for c in cues if c[2]), key=lambda c: (c[0], c[1]))
    out = []
    for i, (st, en, text, words) in enumerate(cues):
        nxt = cues[i + 1][0] if i + 1 < len(cues) else None
        if en <= st:
            en = st + 2.0
        if nxt is not None and nxt > st and en > nxt:
            en = nxt                          # سطر واحد في المرة، من غير تراكب
        if en - st < SUB_MIN_LEN:
            en = st + SUB_MIN_LEN
        out.append((round(st, 3), round(en, 3), text, words))
    return out


def parse_json3(raw):
    data = json.loads(raw)
    cues = []
    for e in data.get("events", []):
        cues.extend(_event_cues(e))
    return normalize_cues(cues)


_VTT_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_VTT_LINE = re.compile(_VTT_TIME + r"\s*-->\s*" + _VTT_TIME)


def _vtt_sec(h, m, s, ms):
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_vtt(raw):
    """Fallback when json3 isn't available (also handles YouTube's rolling auto-captions)."""
    cues, prev = [], []
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        for i, ln in enumerate(lines):
            m = _VTT_LINE.search(ln)
            if not m:
                continue
            g = m.groups()
            st, en = _vtt_sec(*g[:4]), _vtt_sec(*g[4:])
            text = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in lines[i + 1:]]
            text = [x for x in text if x]
            shown = list(text)
            if prev and text and text[0] == prev[-1]:
                text = text[1:]                # السطر ده كان ظاهر في اللي قبله
            if text and shown != prev:
                cues.append((st, en, "\n".join(text), None))
            prev = shown
            break
    return normalize_cues(cues)


def cut_cues(cues, start, end):
    """Keep what is spoken inside [start, end) and shift it so 0 = the clip's first frame.
    For word-timed lines (auto captions) words spoken before the cut / after the end are removed."""
    out = []
    for st, en, text, words in cues:
        if en <= start or (end is not None and st >= end):
            continue
        if words:
            kept = [(t, w) for t, w in words if t >= start - 0.05 and (end is None or t < end)]
            if not kept:
                continue
            text, st = _clean_text("".join(w for _, w in kept)), kept[0][0]
        ns = max(st, start) - start
        ne = (min(en, end) if end is not None else en) - start
        if ne - ns < 0.1:                      # قصاصة صغيرة جدًا على الحافة
            continue
        out.append((round(ns, 3), round(ne, 3), text, None))
    return out


def srt_time(sec):
    ms = int(round(max(sec, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues, path, rtl=True):
    parts = []
    for i, (st, en, text, *_rest) in enumerate(cues, 1):
        if rtl:   # علامة اتجاه عشان علامات الترقيم تظهر صح في المشغّلات
            text = "\n".join(("\u200f" + ln) if _ARABIC_RE.search(ln) else ln for ln in text.split("\n"))
        parts.append(f"{i}\n{srt_time(st)} --> {srt_time(en)}\n{text}\n")
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write("\n".join(parts))



# --------------------------------------------------------------------------
# HLS: قراءة قايمة القطع (m3u8) وتحديد القطع اللي بتغطي المقطع المطلوب بس
# --------------------------------------------------------------------------
_M3U8_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def _m3u8_attrs(text):
    return {k: v.strip('"') for k, v in _M3U8_ATTR_RE.findall(text)}


def _byterange(spec, prev_end=0):
    """'len@offset' (offset optional) -> (first_byte, last_byte)."""
    n, _, o = str(spec).partition("@")
    off = int(o) if o else prev_end
    return off, off + int(n) - 1


def pick_variant(text, base_url):
    """If `text` is a master playlist, return the URL of its highest-bandwidth variant."""
    best, best_bw, pending = None, -1, None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            try:
                pending = int(_m3u8_attrs(line.split(":", 1)[1]).get("BANDWIDTH", "0"))
            except ValueError:
                pending = 0
        elif line and not line.startswith("#") and pending is not None:
            if pending > best_bw:
                best, best_bw = urljoin(base_url, line), pending
            pending = None
    return best


def parse_m3u8(text, base_url):
    """Media playlist -> {'init': (url, range)|None, 'segments': [{url,dur,start,rng}], 'total': seconds}.
    Raises ValueError for encrypted playlists (we don't decrypt: the caller falls back)."""
    init, segs, endlist = None, [], False
    dur, rng, t, prev_end = None, None, 0.0, 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.startswith("#EXTINF:"):
                try:
                    dur = float(line[8:].split(",", 1)[0])
                except ValueError:
                    dur = None
            elif line.startswith("#EXT-X-BYTERANGE:"):
                rng = _byterange(line.split(":", 1)[1], prev_end)
                prev_end = rng[1] + 1
            elif line.startswith("#EXT-X-MAP:"):
                a = _m3u8_attrs(line.split(":", 1)[1])
                if a.get("URI"):
                    r = _byterange(a["BYTERANGE"], 0) if a.get("BYTERANGE") else None
                    init = (urljoin(base_url, a["URI"]), r)
            elif line.startswith("#EXT-X-ENDLIST"):
                endlist = True
            elif line.startswith("#EXT-X-KEY:"):
                if _m3u8_attrs(line.split(":", 1)[1]).get("METHOD", "NONE") != "NONE":
                    raise ValueError("encrypted HLS")
            continue
        if dur is None:
            continue
        segs.append({"url": urljoin(base_url, line), "dur": dur, "start": t, "rng": rng})
        t += dur
        dur, rng = None, None
    return {"init": init, "segments": segs, "total": t, "endlist": endlist}


def select_segments(segs, start, end):
    """The segments that overlap [start, end). end=None -> until the end of the video."""
    if not segs:
        return []
    total = segs[-1]["start"] + segs[-1]["dur"]
    stop = total if end is None else min(end, total)
    return [s for s in segs if s["start"] + s["dur"] > start + 1e-6 and s["start"] < stop - 1e-6]


def fmt_size(n):
    return f"{n / 1048576:.1f} MB"


# --------------------------------------------------------------------------
# مهمة التنزيل
# --------------------------------------------------------------------------
class Job:
    def __init__(self, tool, cfg):
        self.tool = tool
        self.cfg = cfg
        self.cancel = threading.Event()
        self.prog_file = None
        self.clip_len = None
        self.outputs = []
        self.hls = None   # خطة HLS (لو متاحة)

    # ---- yt-dlp options (نفس منطق الأداة القديمة)
    def make_opts(self, start, end):
        cfg, tool = self.cfg, self.tool
        if cfg["full"]:
            label = "full"
        else:
            label = f"{fmt_label(start)}_to_{fmt_label(end) if end is not None else 'end'}"

        def hook(d):
            if self.cancel.is_set():
                raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes")
                pct = None
                if total and done:
                    pct = done / total * 100
                elif d.get("fragment_count") and d.get("fragment_index"):
                    pct = d["fragment_index"] / d["fragment_count"] * 100
                if pct is not None:
                    speed = d.get("speed")
                    eta = d.get("eta")
                    sp = f"   |   {speed / 1024 / 1024:.1f} MB/s" if speed else ""
                    et = f"   |   متبقي حوالي {fmt_eta(eta)}" if eta else ""
                    tool.set_progress(pct, f"جاري التنزيل... {pct:.0f}%{et}{sp}")
            elif d["status"] == "finished":
                tool.set_progress(100, "جاري المعالجة والدمج...")

        opts = {
            "outtmpl": os.path.join(cfg["outdir"], f"%(title).100s [%(id)s] [{label}].%(ext)s"),
            "noplaylist": True,
            "windowsfilenames": True,
            "overwrites": True,
            "progress_hooks": [hook],
            "logger": EventLogger(tool),
            "concurrent_fragment_downloads": cfg["fragments"],
            "retries": cfg["retries"],
            "fragment_retries": cfg["retries"],
            "extractor_retries": 3,
            "socket_timeout": 30,
            "noprogress": True,
            "quiet": True,
        }
        if tool.ffmpeg_dir:
            opts["ffmpeg_location"] = tool.ffmpeg_dir
        opts.update(tool.youtube_runtime_options())

        if cfg["kind"] == "video":
            fmt = build_video_format(cfg["height"], cfg["container"])
            if not cfg["full"]:
                # للمقاطع: جرّب HLS الأول (قطع صغيرة + قائمة بالأوقات = قفز سريع لنقطة البداية)
                h = f"[height<={cfg['height']}]" if cfg["height"] else ""
                fmt = f"b{h}[protocol^=m3u8][vcodec^=avc1]/" + fmt
            opts["format"] = fmt
            opts["merge_output_format"] = cfg["container"]
        else:
            opts["format"] = "ba/b"
            pp = {"key": "FFmpegExtractAudio", "preferredcodec": cfg["acodec"]}
            if cfg["acodec"] != "wav":
                pp["preferredquality"] = cfg["abitrate"]
            opts["postprocessors"] = [pp]

        if not cfg["full"]:
            # yt-dlp hands ranged downloads to ffmpeg, which gives no progress to the hook.
            # So ask ffmpeg to write its own progress to a file and we read it ourselves.
            fd, self.prog_file = tempfile.mkstemp(prefix="ytclip_", suffix=".prog")
            os.close(fd)
            precise = cfg["precise"] or (cfg["subs"] and cfg["kind"] == "video")
            ff_args = {
                "ffmpeg_i1": ["-nostats", "-progress", self.prog_file.replace("\\", "/"),
                              # لو يوتيوب قطع الاتصال أثناء القفز لنقطة البداية، كمّل بدل ما يعلّق
                              "-reconnect", "1", "-reconnect_streamed", "1",
                              "-reconnect_delay_max", "5",
                              # قراءة أقل قبل البدء (الفيديو الطويل بيتأخر في التحليل)
                              "-analyzeduration", "2000000", "-probesize", "5000000"]}
            if precise and cfg["container"] == "mp4":
                # القص الدقيق بيعيد ترميز الفيديو: preset سريع بدل الافتراضي (medium) البطيء
                ff_args["ffmpeg_o1"] = ["-preset", "veryfast", "-crf", "20"]
            opts["external_downloader_args"] = ff_args
            if end is not None:
                self.clip_len = end - start
            elif cfg.get("duration"):
                self.clip_len = max(cfg["duration"] - start, 0)
            else:
                self.clip_len = None
            range_callback = download_range_func(
                None, [(start, end if end is not None else float("inf"))])

            def range_with_duration(info, ydl):
                # yt-dlp knows the real duration here, even if we never fetched info.
                duration = info.get("duration")
                if duration:
                    try:
                        clip_end = min(float(end), float(duration)) if end is not None else float(duration)
                        self.clip_len = max(clip_end - float(start), 0.0)
                    except (TypeError, ValueError):
                        pass
                return range_callback(info, ydl)

            opts["download_ranges"] = range_with_duration
            # مع الترجمة (فيديو) القص الدقيق إجباري: من غير كده المقطع بيبدأ من أقرب إطار مفتاحي
            # قبل البداية، والترجمة تتأخر/تتقدم عن الصورة.
            opts["force_keyframes_at_cuts"] = cfg["precise"] or (cfg["subs"] and cfg["kind"] == "video")
        opts["post_hooks"] = [lambda path: self.outputs.append(path)]
        return opts

    def watch_ffmpeg(self, path, stop):
        """Tail ffmpeg's -progress file and turn it into % / ETA messages."""
        tool = self.tool
        pos, buf = 0, ""
        out_time, speed = 0.0, None
        total_size = None
        last_size = None
        last_sample = time.monotonic()
        transfer_rate = None
        t0 = time.monotonic()
        got_progress = False
        while not stop.is_set():
            time.sleep(0.5)
            if not got_progress and int(time.monotonic() - t0) % 5 == 0:
                waited = int(time.monotonic() - t0)
                if waited >= 5:
                    tool.set_state(progress=0.0, indeterminate=True, force=False,
                                   status=f"ffmpeg بيوصل لبداية المقطع ويجهّزه... ({waited} ثانية) — عادي في الفيديوهات الطويلة")
            try:
                with open(path, "r", errors="ignore") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
            except OSError:
                continue
            if not chunk:
                continue
            buf += chunk
            lines = buf.split("\n")
            buf = lines.pop()                      # keep the unfinished last line
            updated = False
            for line in lines:
                k, _, v = line.strip().partition("=")
                if k == "out_time_us" and v.lstrip("-").isdigit():
                    out_time, updated = max(int(v) / 1e6, 0.0), True
                elif k == "out_time_ms" and v.lstrip("-").isdigit() and not updated:
                    out_time, updated = max(int(v) / 1e6, 0.0), True
                elif k == "speed":
                    try:
                        speed = float(v.rstrip("x"))
                    except ValueError:
                        pass
                elif k == "total_size" and v.isdigit():
                    total_size = int(v)
            if not updated:
                continue
            got_progress = True
            now = time.monotonic()
            if total_size is not None:
                if last_size is not None and now > last_sample and total_size >= last_size:
                    transfer_rate = (total_size - last_size) / (now - last_sample)
                last_size, last_sample = total_size, now
            sp = f"   |   سرعة {transfer_rate / 1048576:.2f} MB/s" \
                if transfer_rate and transfer_rate > 0 else ""
            clip_len = self.clip_len
            if clip_len and clip_len > 0:
                pct = min(max(out_time / clip_len * 100, 0.0), 99.0)
                remaining = max(clip_len - out_time, 0.0)
                eta = f"   |   متبقي حوالي {fmt_eta(remaining / speed)}" \
                    if speed and speed > 0 else ""
                tool.set_progress(pct, f"جاري التنزيل... {pct:.0f}%{eta}{sp}")
            else:
                tool.set_state(progress=0.0, indeterminate=True,
                               status=f"تم تنزيل {fmt_time(out_time)} من المقطع...{sp}")

    # ---- الترجمة
    def prepare_subs(self):
        """Fetch + parse the best Arabic track once. -> dict(status, kind, cues, message)."""
        cfg, tool = self.cfg, self.tool
        lang = cfg["subs_lang"]
        tool.log("[الترجمة] بدوّر على ترجمة عربية للفيديو...")
        try:
            opts = {"noplaylist": True, "quiet": True, "noprogress": True, "skip_download": True,
                    "logger": EventLogger(tool), "socket_timeout": 30, "extractor_retries": 3}
            opts.update(tool.youtube_runtime_options())
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(cfg["url"], download=False)
                pick = pick_subtitle(info, lang, cfg["subs_mt"])
                if not pick:
                    only_mt = cfg["subs_mt"] is False and pick_subtitle(info, lang, True) is not None
                    msg = ("مفيش غير ترجمة آلية للفيديو ده، وإنت مقفّلها في الإعدادات."
                           if only_mt else "مفيش ترجمة عربية متاحة للفيديو ده.")
                    return {"status": "none", "message": msg}
                key, is_auto, kind = pick
                tracks = ((info.get("automatic_captions") if is_auto else info.get("subtitles")) or {}).get(key) or []
                by_ext = {t.get("ext"): t for t in tracks if t.get("url")}
                for ext, parser in (("json3", parse_json3), ("vtt", parse_vtt)):
                    t = by_ext.get(ext)
                    if not t:
                        continue
                    try:
                        raw = ydl.urlopen(t["url"]).read().decode("utf-8", "replace")
                        cues = parser(raw)
                    except Exception as e:  # noqa
                        tool.log(f"[الترجمة] فشلت قراءة {ext}: {strip_ansi(e)}")
                        continue
                    if cues:
                        tool.log(f"[الترجمة] {SUB_KIND_LABEL[kind]} — {len(cues)} سطر.")
                        return {"status": "ok", "kind": kind, "cues": cues, "message": SUB_KIND_LABEL[kind]}
                return {"status": "error", "message": "لقيت الترجمة بس معرفتش أقراها (الفيديو نزل عادي)."}
        except yt_dlp.utils.DownloadCancelled:
            raise
        except Exception as e:  # noqa
            dbg("subs error: " + repr(e))
            tool.log("[الترجمة] ERROR: " + strip_ansi(e))
            return {"status": "error", "message": "معرفتش أنزّل الترجمة (الفيديو نزل عادي)."}

    def media_path_for(self, label):
        """The file this clip produced (post-hook path, else search the output folder)."""
        for pth in reversed(self.outputs):
            if pth and os.path.isfile(pth):
                return pth
        found = [f for f in glob.glob(os.path.join(glob.escape(self.cfg["outdir"]), f"*[[]{glob.escape(label)}[]].*"))
                 if not f.lower().endswith((".srt", ".part", ".ytdl"))]
        return max(found, key=os.path.getmtime) if found else None

    def write_clip_subs(self, plan, start, end, srt_files):
        cfg, tool = self.cfg, self.tool
        start = start or 0.0
        label = "full" if cfg["full"] else f"{fmt_label(start)}_to_{fmt_label(end) if end is not None else 'end'}"
        media = self.media_path_for(label)
        if not media:
            tool.log("[الترجمة] مقدرتش أحدد ملف المقطع عشان أكتب ترجمته.")
            return
        # لو الفيديو اتقص من أوله (تصليح التجمد) الترجمة لازم تبدأ من نفس النقطة
        cues = cut_cues(plan["cues"], start + float(getattr(self, "trim_offset", 0.0) or 0.0), end)
        if not cues:
            tool.log("[الترجمة] مفيش كلام في المقطع ده.")
            return
        path = os.path.splitext(media)[0] + f".{cfg['subs_lang']}.srt"
        write_srt(cues, path)
        srt_files.append(path)
        tool.log(f"[الترجمة] اتكتب: {os.path.basename(path)}")

    def extract_shared(self):
        """Extract the video once (raw, unprocessed) so every clip can reuse it. None on failure."""
        cfg, tool = self.cfg, self.tool
        tool.set_state(progress=0.0, indeterminate=True,
                       status="جاري الاتصال بيوتيوب واستخراج بيانات الفيديو (مرة واحدة لكل المقاطع)...")
        tool.log(("[YouTube] " if is_youtube(cfg["url"]) else "") +
                 "جاري استخراج بيانات الفيديو مرة واحدة لكل المقاطع...")
        try:
            opts = {"noplaylist": True, "quiet": True, "noprogress": True, "skip_download": True,
                    "logger": EventLogger(tool), "socket_timeout": 30, "extractor_retries": 3}
            opts.update(tool.youtube_runtime_options())
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(cfg["url"], download=False, process=False)
            if isinstance(info, dict) and info.get("formats") and info.get("_type", "video") == "video":
                return info
        except yt_dlp.utils.DownloadCancelled:
            raise
        except Exception as e:  # noqa
            dbg("extract_shared error: " + repr(e))
        return None

    # ======================================================================
    # التنزيل بالقطع (HLS) — بدل ما ffmpeg يدوّر لوحده على نقطة البداية:
    #   1) نجيب قايمة القطع   2) نحدد القطع اللي بتغطي المقطع بس
    #   3) ننزّلها واحدة واحدة (تقدم حقيقي)   4) ندمج ونقص محلياً
    # ======================================================================
    def hls_format_selector(self):
        cfg = self.cfg
        if cfg["kind"] == "audio":
            return "ba[protocol^=m3u8]/b[protocol^=m3u8]"
        h = f"[height<={cfg['height']}]" if cfg["height"] else ""
        avc = "[vcodec^=avc1]" if cfg["container"] == "mp4" else ""
        return (f"bv{h}[protocol^=m3u8]{avc}+ba[protocol^=m3u8]/"
                f"b{h}[protocol^=m3u8]{avc}/"
                f"bv{h}[protocol^=m3u8]+ba[protocol^=m3u8]/"
                f"b{h}[protocol^=m3u8]")

    def http_open(self, url, headers):
        ydl = self.hls["ydl"]
        try:
            from yt_dlp.networking import Request
            req = Request(url, headers=headers)
        except ImportError:  # old yt-dlp
            import urllib.request
            req = urllib.request.Request(url, headers=headers)
        return ydl.urlopen(req)

    def http_get(self, url, headers):
        resp = self.http_open(url, headers)
        try:
            return resp.read()
        finally:
            try:
                resp.close()
            except Exception:  # noqa
                pass

    def load_playlist(self, url, headers):
        text = self.http_get(url, headers).decode("utf-8", "replace")
        if "#EXT-X-STREAM-INF" in text:            # master playlist -> أعلى جودة منه
            variant = pick_variant(text, url)
            if not variant:
                raise ValueError("empty master playlist")
            url = variant
            text = self.http_get(url, headers).decode("utf-8", "replace")
        if "#EXTM3U" not in text:
            raise ValueError("not an m3u8 playlist")
        pl = parse_m3u8(text, url)
        if not pl["segments"]:
            raise ValueError("no segments in playlist")
        if not pl["endlist"]:      # بث مباشر/غير مكتمل: الأوقات مش مضمونة -> الطريقة القديمة
            raise ValueError("live/incomplete playlist")
        return pl

    def build_hls_plan(self, info):
        """info (من yt-dlp) -> streams مع قايمة القطع الكاملة لكل واحد. يرفع استثناء لو مش HLS."""
        fmts = info.get("requested_formats") or [info]
        streams = []
        for f in fmts:
            if not str(f.get("protocol") or "").startswith("m3u8") or not f.get("url"):
                raise ValueError("format is not HLS")
            headers = dict(f.get("http_headers") or info.get("http_headers") or {})
            headers["Accept-Encoding"] = "identity"
            pl = self.load_playlist(f["url"], headers)
            has_video = f.get("vcodec") not in (None, "none")
            has_audio = f.get("acodec") not in (None, "none")
            streams.append({"fmt": f, "headers": headers, "has_video": has_video,
                            "has_audio": has_audio, **pl})
        streams.sort(key=lambda s: 0 if s["has_video"] else 1)   # الفيديو الأول
        return streams

    def prepare_hls(self):
        """Extract once + fetch the segment lists. Returns True, or False -> fallback to the old way."""
        cfg, tool = self.cfg, self.tool
        tool.set_state(progress=0.0, indeterminate=True,
                       status="جاري الاتصال بيوتيوب وجلب قايمة القطع (HLS)... (مرة واحدة لكل المقاطع)")
        tool.log(("[YouTube] " if is_youtube(cfg["url"]) else "") +
                 "[HLS] جاري جلب بيانات الفيديو وقايمة القطع...")
        ydl = None
        try:
            opts = {"noplaylist": True, "quiet": True, "noprogress": True, "skip_download": True,
                    "logger": EventLogger(tool), "socket_timeout": 30, "extractor_retries": 3,
                    "format": self.hls_format_selector()}
            opts.update(tool.youtube_runtime_options())
            ydl = yt_dlp.YoutubeDL(opts)
            info = ydl.extract_info(cfg["url"], download=False)
            self.hls = {"ydl": ydl, "info": info}
            self.hls["streams"] = self.build_hls_plan(info)
            n = sum(len(s["segments"]) for s in self.hls["streams"])
            tool.log(f"[HLS] جبت قايمة القطع: {n} قطعة في الفيديو كله "
                     f"({len(self.hls['streams'])} مسار).")
            return True
        except yt_dlp.utils.DownloadCancelled:
            self.close_hls(ydl)
            raise
        except Exception as e:  # noqa
            dbg("prepare_hls failed: " + repr(e))
            tool.log("[HLS] مش متاح للفيديو ده (" + strip_ansi(e)[:160] +
                     ") — هستخدم الطريقة القديمة (ffmpeg).")
            self.close_hls(ydl)
            return False

    def close_hls(self, ydl=None):
        ydl = ydl or (self.hls or {}).get("ydl")
        self.hls = None
        if ydl is not None:
            try:
                ydl.close()
            except Exception:  # noqa
                pass

    def hls_fetch(self, url, headers, rng, out):
        """Download one segment into the open file `out`. Retries; returns the byte count."""
        h = dict(headers)
        if rng:
            h["Range"] = f"bytes={rng[0]}-{rng[1]}"
        retries = max(self.cfg["retries"], 1)
        last = None
        for attempt in range(retries + 1):
            if self.cancel.is_set():
                raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
            buf = bytearray()          # القطعة كلها في الذاكرة: لو فشلت نعيدها من غير ما نبوّظ الملف
            try:
                resp = self.http_open(url, h)
                try:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        buf += chunk
                        if self.cancel.is_set():
                            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
                finally:
                    try:
                        resp.close()
                    except Exception:  # noqa
                        pass
                out.write(buf)
                return len(buf)
            except yt_dlp.utils.DownloadCancelled:
                raise
            except Exception as e:  # noqa
                last = e
                if attempt < retries:
                    self.tool.log(f"[HLS] قطعة فشلت ({strip_ansi(e)[:100]}) — محاولة {attempt + 2}/{retries + 1}...")
                    self.cancel.wait(min(1.0 * (attempt + 1), 5.0))
        raise RuntimeError(f"فشل تنزيل قطعة بعد {retries + 1} محاولات: {strip_ansi(last)}")

    def ffmpeg_exe(self):
        d = self.tool.ffmpeg_dir
        return os.path.join(d, "ffmpeg.exe" if IS_WIN else "ffmpeg") if d else "ffmpeg"

    def run_ffmpeg(self, args, duration, base_pct, span_pct, text):
        """Run ffmpeg locally; progress comes from `-progress pipe:1`. Cancel kills it."""
        cmd = [self.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-progress", "pipe:1", "-nostats"] + args
        dbg("ffmpeg: " + " ".join(cmd))
        kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
                  "text": True, "encoding": "utf-8", "errors": "ignore", "bufsize": 1}
        if IS_WIN:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, **kwargs)
        tail = []
        try:
            for line in proc.stdout:
                if self.cancel.is_set():
                    proc.kill()
                    raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
                k, sep, v = line.strip().partition("=")
                if sep and k in ("out_time_us", "out_time_ms") and v.lstrip("-").isdigit():
                    cur = max(int(v) / 1e6, 0.0)
                    if duration and duration > 0:
                        frac = min(cur / duration, 1.0)
                        self.tool.set_progress(base_pct + span_pct * frac, f"{text} {frac * 100:.0f}%")
                elif not sep or k not in ("frame", "fps", "stream_0_0_q", "bitrate", "total_size", "out_time",
                                          "dup_frames", "drop_frames", "speed", "progress"):
                    if line.strip():
                        tail.append(line.strip())
                        del tail[:-8]
            code = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
        if code != 0:
            raise RuntimeError("ffmpeg فشل في الدمج/القص: " + " | ".join(tail[-4:]))

    def align_av_start(self, path):
        """لو الفيديو بيبدأ متأخر عن الصوت (فريم متجمد في أول الفيديو)، نشيل الفرق ده من الاتنين.
        بنقص من غير إعادة ترميز، والفيديو بيبدأ عند أول فريم مفتاحي فمفيش خسارة جودة."""
        try:
            ffd = os.path.dirname(self.ffmpeg_exe())
            probe = os.path.join(ffd, "ffprobe.exe" if IS_WIN else "ffprobe") if ffd else "ffprobe"
            kw = {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "timeout": 60}
            if IS_WIN:
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            starts = {}
            for kind in ("v", "a"):
                r = subprocess.run([probe, "-v", "error", "-select_streams", kind + ":0",
                                    "-show_entries", "stream=start_time", "-of", "csv=p=0", path], **kw)
                starts[kind] = float((r.stdout or "").strip().splitlines()[0])
            d = starts["v"] - starts["a"]
            self.trim_offset = 0.0
            if d < 0.25:        # فرق صغير = تأخير فريمات عادي، مش محتاج تصليح
                return
            base, ext = os.path.splitext(path)
            fixed = base + ".fix" + ext
            cmd = [self.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                   "-ss", f"{starts['v']:.3f}", "-i", path, "-map", "0", "-c", "copy",
                   "-avoid_negative_ts", "make_zero"]
            if self.cfg["container"] == "mp4":
                cmd += ["-movflags", "+faststart"]
            cmd.append(fixed)
            kw2 = dict(kw, timeout=600)
            r = subprocess.run(cmd, **kw2)
            if r.returncode == 0 and os.path.isfile(fixed) and os.path.getsize(fixed) > 0:
                os.replace(fixed, path)
                self.trim_offset = starts["v"]      # الفيديو بقى يبدأ من (البداية + الفرق ده): الترجمة لازم تتزحزح بنفس القيمة
                self.tool.log(f"[HLS] اتصلّح تأخير الفيديو عن الصوت ({d:.2f} ثانية) عشان ميبقاش في فريم متجمد في الأول.")
            elif os.path.isfile(fixed):
                os.remove(fixed)
        except Exception as e:       # التصليح اختياري: لو فشل نسيب الملف زي ما هو
            dbg(f"align_av_start: {e}")

    def hls_output_path(self, label, ext):
        info = self.hls["info"]
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(info.get("title") or "video"))[:100].strip(" .") or "video"
        return os.path.join(self.cfg["outdir"], f"{title} [{info.get('id', 'video')}] [{label}].{ext}")

    def download_clip_hls(self, i, total, start, end):
        cfg, tool = self.cfg, self.tool
        streams = self.hls["streams"]
        if cfg["kind"] == "audio":
            streams = [next((s for s in streams if s["has_audio"]), streams[0])]
        label = f"{fmt_label(start)}_to_{fmt_label(end) if end is not None else 'end'}"

        # 2) تحديد القطع اللي بتغطي المقطع بس
        chosen = []
        for st in streams:
            segs = select_segments(st["segments"], start, end)
            if not segs:
                raise RuntimeError("وقت البداية بعد نهاية الفيديو.")
            chosen.append((st, segs))
        n_all = sum(len(sg) for _, sg in chosen)
        v_total = streams[0]["total"]
        end_eff = v_total if end is None else min(end, v_total)
        clip_dur = end_eff - start
        first = chosen[0][1][0]["start"]
        last = chosen[0][1][-1]
        tool.log(f"[HLS] القطع المطلوبة: {n_all} قطعة تغطي {fmt_time(first)} → {fmt_time(last['start'] + last['dur'])} "
                 f"(المقطع {fmt_time(start)} → {fmt_time(end_eff)}).")

        tmp = tempfile.mkdtemp(prefix="ytclip_hls_")
        out_path = None
        try:
            # 3) تنزيل القطع واحدة واحدة
            done, got, t0 = 0, 0, time.monotonic()
            files = []
            for si, (st, segs) in enumerate(chosen):
                kind_txt = "فيديو" if (st["has_video"] and cfg["kind"] == "video") else "صوت"
                path = os.path.join(tmp, f"stream{si}.bin")
                with open(path, "wb") as out:
                    if st["init"]:
                        got += self.hls_fetch(st["init"][0], st["headers"], st["init"][1], out)
                    for seg in segs:
                        if self.cancel.is_set():
                            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
                        got += self.hls_fetch(seg["url"], st["headers"], seg["rng"], out)
                        done += 1
                        el = max(time.monotonic() - t0, 0.001)
                        eta = el / done * (n_all - done)
                        pct = done / n_all * 85.0
                        tool.set_progress(
                            pct,
                            f"مقطع {i} من {total} — قطعة {done} من {n_all} ({kind_txt})   |   {pct:.0f}%"
                            f"   |   {fmt_size(got)}   |   سرعة {got / el / 1048576:.1f} MB/s"
                            f"   |   متبقي حوالي {fmt_eta(eta)}")
                files.append((st, segs, path))

            # 4) دمج + قص محلي
            tool.set_progress(85.0, f"مقطع {i} من {total} — تم تنزيل {n_all} قطعة ✔ — جاري الدمج والقص على جهازك...")
            precise = cfg["precise"] or (cfg["subs"] and cfg["kind"] == "video")
            args, ext = self.build_ffmpeg_args(files, start, end_eff, clip_dur, precise)
            out_path = self.hls_output_path(label, ext)
            args.append(out_path)
            self.run_ffmpeg(args, clip_dur if precise or cfg["kind"] == "audio" else (end_eff - first),
                            85.0, 15.0, f"مقطع {i} من {total} — جاري الدمج والقص على جهازك...")
            if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
                raise RuntimeError("ffmpeg ما طلّعش ملف ناتج.")
            if cfg["kind"] == "video":
                self.align_av_start(out_path)
            self.outputs.append(out_path)
            tool.set_progress(100.0, f"مقطع {i} من {total} — تم ✔")
            tool.log(f"[HLS] اتحفظ: {os.path.basename(out_path)}")
        except BaseException:
            if out_path and os.path.isfile(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            raise
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def build_ffmpeg_args(self, files, start, end_eff, clip_dur, precise):
        """-> (args بدون ملف الإخراج, امتداد الملف الناتج)."""
        cfg = self.cfg
        args = []

        def audio_codec_args(st):
            ac = str((st["fmt"].get("acodec") or "")).lower()
            if cfg["kind"] == "video" and cfg["container"] == "mp4" and not ac.startswith(("mp4a", "aac")):
                return ["-c:a", "aac", "-b:a", "192k"]
            return ["-c:a", "copy"]

        if cfg["kind"] == "audio":
            st, segs, path = files[0]
            codec = cfg["acodec"]
            ac = str((st["fmt"].get("acodec") or "")).lower()
            args += ["-ss", f"{max(start - segs[0]['start'], 0):.3f}", "-i", path,
                     "-t", f"{clip_dur:.3f}", "-vn", "-map", "0:a:0"]
            if codec == "mp3":
                args += ["-c:a", "libmp3lame", "-b:a", f"{cfg['abitrate']}k"]
            elif codec == "m4a":
                args += ["-c:a", "copy"] if ac.startswith(("mp4a", "aac")) else ["-c:a", "aac", "-b:a", f"{cfg['abitrate']}k"]
            elif codec == "opus":
                args += ["-c:a", "libopus", "-b:a", f"{cfg['abitrate']}k"]
            else:
                args += ["-c:a", "pcm_s16le"]
            return args, codec

        for st, segs, path in files:
            if precise:     # قص دقيق: كل مسار بيتقص من بداية أول قطعة له لحد وقت البداية بالظبط
                args += ["-ss", f"{max(start - segs[0]['start'], 0):.3f}"]
            args += ["-i", path]
        v_first = files[0][1][0]["start"]
        if len(files) == 1:
            args += ["-map", "0:v:0", "-map", "0:a:0?"]
        else:
            args += ["-map", "0:v:0", "-map", "1:a:0"]
        a_stream = files[-1][0] if len(files) > 1 else files[0][0]
        if precise:
            # إعادة ترميز الفيديو بس (سريعة محلياً)، والصوت بيتقص من غير إعادة ترميز
            args += ["-t", f"{clip_dur:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
        else:
            # من غير إعادة ترميز: بيبدأ من أول قطعة (أقرب نقطة بداية قبل الوقت المطلوب) وينتهي في الوقت المطلوب
            args += ["-t", f"{end_eff - v_first:.3f}", "-c:v", "copy", "-avoid_negative_ts", "make_zero"]
        args += audio_codec_args(a_stream)
        if cfg["container"] == "mp4":
            args += ["-movflags", "+faststart"]
        return args, cfg["container"]

    def run_clip_ffmpeg_range(self, i, total, start, end, shared):
        """الطريقة القديمة (احتياطي بس لو HLS مش متاح): yt-dlp + ffmpeg بيدوّر على نقطة البداية."""
        cfg, tool = self.cfg, self.tool
        opts = self.make_opts(start, end)
        stop = threading.Event()
        if self.prog_file:
            threading.Thread(target=self.watch_ffmpeg, args=(self.prog_file, stop),
                             daemon=True).start()
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                if shared is not None:
                    try:
                        ydl.process_ie_result(copy.deepcopy(shared), download=True)
                    except yt_dlp.utils.DownloadCancelled:
                        raise
                    except Exception as e:  # noqa
                        if self.cancel.is_set():
                            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
                        dbg("shared-info download failed: " + repr(e))
                        tool.log("[تنبيه] إعادة استخدام البيانات فشلت، هجرّب استخراج جديد...")
                        shared = None
                        ydl.download([cfg["url"]])
                else:
                    ydl.download([cfg["url"]])
        finally:
            stop.set()
            if self.prog_file:
                try:
                    os.remove(self.prog_file)
                except OSError:
                    pass
        return shared

    def run(self):
        cfg, tool = self.cfg, self.tool
        total = len(cfg["clips"])
        subs_plan, srt_files = None, []
        try:
            if cfg["subs"]:
                subs_plan = self.prepare_subs()
            # المقاطع (مش الفيديو الكامل): نجرّب HLS الأول — قايمة القطع بتتجاب مرة واحدة لكل المقاطع
            use_hls = False
            if not cfg["full"]:
                use_hls = self.prepare_hls()
            shared = None
            if not use_hls and total > 1 and not cfg["full"]:
                shared = self.extract_shared()
            for i, (start, end) in enumerate(cfg["clips"], 1):
                if self.cancel.is_set():
                    raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
                if cfg["full"]:
                    desc = "الفيديو كامل"
                else:
                    desc = f"{fmt_time(start)} إلى {fmt_time(end) if end is not None else 'النهاية'}"
                tool.set_state(progress=0.0, indeterminate=not use_hls, index=i, total=total,
                               status=f"مقطع {i} من {total} ({desc}) — " +
                                      ("بدأ تنزيل القطع..." if use_hls else "جاري الاتصال بيوتيوب واستخراج البيانات..."))
                tool.log(f"\n=== مقطع {i}/{total}:  {desc} ===")
                self.prog_file, self.clip_len, self.outputs = None, None, []
                self.trim_offset = 0.0
                if use_hls:
                    self.download_clip_hls(i, total, start, end)
                else:
                    if shared is not None and i > 1:
                        tool.log("بستخدم بيانات الفيديو اللي اتستخرجت قبل كده (من غير استخراج جديد).")
                    else:
                        tool.log(("[YouTube] " if is_youtube(cfg["url"]) else "") +
                                 "جاري استخراج بيانات الفيديو وتجهيز رابط التحميل...")
                    shared = self.run_clip_ffmpeg_range(i, total, start, end, shared)
                if subs_plan and subs_plan["status"] == "ok":
                    self.write_clip_subs(subs_plan, start, end, srt_files)
            extra = {}
            if subs_plan:
                rep = {"status": subs_plan["status"], "message": subs_plan["message"],
                       "kind": subs_plan.get("kind"), "files": srt_files}
                if rep["status"] == "ok" and not srt_files:
                    rep["status"], rep["message"] = "empty", "مفيش كلام مترجم جوه المقاطع دي."
                extra["subs"] = rep
            tool.finish("done", outdir=cfg["outdir"], **extra)
        except yt_dlp.utils.DownloadCancelled:
            tool.finish("cancelled")
        except Exception as e:  # noqa
            dbg("download error: " + repr(e))
            tool.finish("error", message=strip_ansi(e))
        finally:
            self.close_hls()



# --------------------------------------------------------------------------
# الأداة نفسها: بتستقبل الأوامر من الإضافة وبتبعتلها الأحداث
# --------------------------------------------------------------------------
PICK_FOLDER_SCRIPT = r"""
import sys
import tkinter as tk
from tkinter import filedialog
r = tk.Tk()
r.withdraw()
try:
    r.attributes("-topmost", True)
except Exception:
    pass
d = filedialog.askdirectory(initialdir=(sys.argv[1] or None), title="اختار فولدر الحفظ", parent=r)
sys.stdout.buffer.write((d or "").encode("utf-8"))
"""


class Tool:
    def __init__(self, chan):
        self.chan = chan
        self.lock = threading.Lock()
        self.job = None
        self.busy = False
        self.progress = 0.0
        self.status = "جاهز."
        self.indeterminate = False
        self.index = 0
        self.total = 0
        self._last_emit = 0.0
        self.ffmpeg_ok, self.ffmpeg_dir = find_ffmpeg_dir()
        self.js_name, self.js_path, self.js_version = find_youtube_js_runtime()

    # ---- events to the extension
    def emit(self, event, **kw):
        kw["event"] = event
        self.chan.send(kw)

    def log(self, line):
        self.emit("log", line=str(line).rstrip("\n"))

    def state_dict(self):
        return {"busy": self.busy, "progress": round(self.progress, 1), "status": self.status,
                "indeterminate": self.indeterminate, "index": self.index, "total": self.total}

    def set_state(self, force=True, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)
            now = time.monotonic()
            if not force and now - self._last_emit < 0.25:
                return
            self._last_emit = now
            st = self.state_dict()
        self.emit("state", **st)

    def set_progress(self, pct, text):
        pct = min(max(float(pct), 0.0), 100.0)
        self.set_state(force=(pct >= 100), progress=pct, status=text, indeterminate=False)

    def finish(self, kind, **kw):
        with self.lock:
            self.busy = False
            self.job = None
            self.indeterminate = False
            if kind == "done":
                self.progress, self.status = 100.0, "تم التنزيل بنجاح ✔"
            elif kind == "cancelled":
                self.progress, self.status = 0.0, "اتلغى."
            else:
                self.progress, self.status = 0.0, "حصل خطأ."
            st = self.state_dict()
        if kind == "done":
            self.log(f"\nخلص. الملفات في: {kw.get('outdir')}")
            if kw.get("subs"):
                self.log(f"الترجمة: {kw['subs']['message']}")
        elif kind == "error":
            self.log("ERROR: " + str(kw.get("message")))
        self.emit("state", **st)
        self.emit(kind, **kw)

    # ---- JS runtime
    def youtube_runtime_options(self):
        """Pass the detected JS runtime and allow yt-dlp to fetch its EJS scripts."""
        if not self.js_name:
            return {}
        return {
            "js_runtimes": {self.js_name: {"path": self.js_path}},
            "remote_components": ["ejs:github"],
        }

    def health(self):
        return {
            "version": VERSION,
            "ytdlp": getattr(getattr(yt_dlp, "version", None), "__version__", None) if yt_dlp else None,
            "ffmpeg": self.ffmpeg_ok,
            "js": ({"name": self.js_name, "version": self.js_version} if self.js_name else None),
            "defaultOutdir": default_outdir(),
            "platform": platform.system(),
            "pid": os.getpid(),
        }

    # ---- commands
    def handle(self, msg):
        cmd, mid = msg.get("cmd"), msg.get("id")

        def reply(**kw):
            kw["id"] = mid
            kw.setdefault("ok", True)
            self.chan.send(kw)

        def fail(text, **kw):
            self.chan.send({"id": mid, "ok": False, "error": text, **kw})

        try:
            if cmd == "hello":
                return reply(**self.health(), **self.state_dict())
            if cmd == "info":
                return self._cmd_info(msg, reply, fail)
            if cmd == "download":
                return self._cmd_download(msg, reply, fail)
            if cmd == "cancel":
                return self._cmd_cancel(reply, fail)
            if cmd == "open_folder":
                return self._cmd_open_folder(msg, reply, fail)
            if cmd == "pick_folder":
                return self._cmd_pick_folder(msg, reply, fail)
            if cmd == "quit":
                reply()
                return self.shutdown()
            fail("أمر غير معروف.")
        except Exception as e:  # noqa
            dbg("command error: " + repr(e))
            fail(f"خطأ في الأداة: {e}")

    def _cmd_info(self, msg, reply, fail):
        url = str(msg.get("url") or "").strip()
        if not url.startswith("http"):
            return fail("رابط الفيديو مش واضح.")
        if is_youtube(url) and not self.js_name:
            return fail(JS_RUNTIME_ERROR)

        def run():
            try:
                opts = {"quiet": True, "noplaylist": True, "skip_download": True,
                        "logger": EventLogger(self)}
                opts.update(self.youtube_runtime_options())
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                heights = sorted(
                    {f["height"] for f in info.get("formats", [])
                     if f.get("height") and f.get("vcodec") not in (None, "none")},
                    reverse=True)
                reply(title=info.get("title", "?"), duration=info.get("duration"), heights=heights)
            except Exception as e:  # noqa
                self.log("ERROR: " + strip_ansi(e))
                fail("مقدرتش أجيب معلومات الفيديو. اتأكد من الرابط.", detail=strip_ansi(e)[:600])

        threading.Thread(target=run, daemon=True).start()

    def _cmd_download(self, msg, reply, fail):
        with self.lock:
            if self.busy:
                return fail("في تنزيل شغال دلوقتي.")
        url = str(msg.get("url") or "").strip()
        if not url.startswith("http"):
            return fail("رابط الفيديو مش واضح.")
        if not self.ffmpeg_ok:
            return fail("ffmpeg مش موجود. ثبّته أو حط ffmpeg.exe جنب الأداة.")
        if is_youtube(url) and not self.js_name:
            return fail(JS_RUNTIME_ERROR)

        s = clean_settings(msg.get("settings"))
        outdir = s["outdir"] or default_outdir()
        full = bool(msg.get("full"))
        clips = []
        if full:
            clips = [(None, None)]
        else:
            for item in msg.get("clips") or []:
                try:
                    start = float(item[0])
                    end = None if item[1] is None else float(item[1])
                except (TypeError, ValueError, IndexError):
                    return fail("الوقت مش صحيح.")
                if not math.isfinite(start) or start < 0 or (end is not None and not math.isfinite(end)):
                    return fail("الوقت مش صحيح.")
                if end is not None and end <= start:
                    return fail("وقت النهاية لازم يكون أكبر من وقت البداية.")
                clips.append((start, end))
            if not clips:
                return fail("مفيش مقاطع. علّم البداية والنهاية واضغط إضافة.")
        try:
            duration = float(msg.get("duration"))
            duration = duration if math.isfinite(duration) and duration > 0 else None
        except (TypeError, ValueError):
            duration = None

        cfg = {"url": url, "outdir": outdir, "clips": clips, "full": full, "duration": duration,
               "kind": s["kind"], "height": s["height"], "container": s["container"],
               "acodec": s["acodec"], "abitrate": s["abitrate"], "precise": s["precise"],
               "fragments": s["fragments"], "retries": s["retries"],
               "subs": s["subs"], "subs_lang": s["subs_lang"], "subs_mt": s["subs_mt"]}
        try:
            os.makedirs(outdir, exist_ok=True)
        except OSError as e:
            return fail(f"مقدرتش أعمل فولدر الحفظ: {e}")

        job = Job(self, cfg)
        with self.lock:
            self.job, self.busy = job, True
            self.progress, self.indeterminate = 0.0, True
            self.index, self.total = 0, len(clips)
            self.status = "جاري البدء..."
        self.emit("state", **self.state_dict())
        self.log(f"[الإضافة] تم استلام طلب تنزيل {len(clips)} مقطع.")
        threading.Thread(target=job.run, daemon=True).start()
        reply(count=len(clips), outdir=outdir, message=f"بدأ تنزيل {len(clips)} مقطع ✔")

    def _cmd_cancel(self, reply, fail):
        job = self.job
        if not self.busy or not job:
            return fail("مفيش تنزيل شغال.")
        job.cancel.set()
        self.set_state(status="جاري الإلغاء... (بيتنفذ عند أقرب تحديث أو قبل المقطع اللي بعده)")
        reply()

    def _cmd_open_folder(self, msg, reply, fail):
        d = str(msg.get("path") or "").strip() or default_outdir()
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            return fail(f"مقدرتش أفتح الفولدر: {e}")
        if open_folder(d):
            reply(path=d)
        else:
            fail("مقدرتش أفتح الفولدر.")

    def _cmd_pick_folder(self, msg, reply, fail):
        initial = str(msg.get("initial") or "").strip()
        if not initial or not os.path.isdir(initial):
            initial = os.path.expanduser("~")

        def run():
            try:
                kwargs = {"capture_output": True, "timeout": 600, "stdin": subprocess.DEVNULL}
                if IS_WIN:
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                p = subprocess.run([sys.executable, "-c", PICK_FOLDER_SCRIPT, initial], **kwargs)
                if p.returncode != 0:
                    err = p.stderr.decode("utf-8", "ignore")
                    if "tkinter" in err or "No module" in err:
                        return fail("نافذة اختيار الفولدر مش متاحة (tkinter ناقص). اكتب المسار يدويًا.")
                    return fail("مقدرتش أفتح نافذة اختيار الفولدر. اكتب المسار يدويًا.")
                path = p.stdout.decode("utf-8", "ignore").strip()
                reply(path=os.path.normpath(path) if path else "", cancelled=not path)
            except Exception as e:  # noqa
                fail(f"مقدرتش أفتح نافذة اختيار الفولدر: {e}")

        threading.Thread(target=run, daemon=True).start()

    def shutdown(self):
        dbg("shutdown requested")
        job = self.job
        if job:
            job.cancel.set()
        time.sleep(0.15)  # let the reply reach the browser
        os._exit(0)       # also takes ffmpeg down with us (job object / process group)


# --------------------------------------------------------------------------
# تشغيل الأداة كـ Native Host
# --------------------------------------------------------------------------
def run_host():
    _trim_log()
    dbg(f"host starting (pid {os.getpid()}, python {platform.python_version()}, args {sys.argv[1:]})")
    _hide_console()
    _kill_children_on_exit()
    chan = setup_stdio()
    tool = Tool(chan)

    if yt_dlp is None:
        dbg("yt-dlp missing: " + str(YTDLP_ERROR))
        chan.send({"event": "ready", "ok": False,
                   "error": "مكتبة yt-dlp مش مثبّتة. شغّل ملف تثبيت.bat (أو: pip install -U \"yt-dlp[default]\")."})
        time.sleep(0.3)
        return 1

    chan.send({"event": "ready", "ok": True, **tool.health(), **tool.state_dict()})
    if not tool.ffmpeg_ok:
        tool.log("تحذير: ffmpeg مش موجود. مطلوب للقص والدمج.\n"
                 "نزّله وحط ffmpeg.exe جنب الأداة، أو ثبّته على النظام.")
    if tool.js_name:
        tool.log(f"تم اكتشاف JavaScript Runtime: {tool.js_name} ({tool.js_version})")
    else:
        tool.log("تحذير مهم: يوتيوب يحتاج Deno 2.3+ أو Node.js 22+ حتى يقدر yt-dlp يستخرج بيانات الفيديو.\n"
                 "شغّل ملف تثبيت.bat، ثم اقفل الأداة وشغّلها من جديد من الإضافة.")
    tool.log(f"الأداة شغّالة (النسخة {VERSION}).")

    while True:
        try:
            msg = chan.recv()
        except Exception as e:  # noqa
            dbg("read error: " + repr(e))
            break
        if msg is None:          # Chrome closed the pipe = الإضافة قفلت الأداة
            break
        if isinstance(msg, dict):
            tool.handle(msg)
    dbg("input closed, exiting")
    if tool.job:
        tool.job.cancel.set()
    os._exit(0)


# --------------------------------------------------------------------------
# التثبيت / الإلغاء / الفحص
# --------------------------------------------------------------------------
def _browser_manifest_dirs():
    home = os.path.expanduser("~")
    if IS_MAC:
        base = os.path.join(home, "Library", "Application Support")
        return [os.path.join(base, p, "NativeMessagingHosts") for p in
                ("Google/Chrome", "Chromium", "Microsoft Edge", "BraveSoftware/Brave-Browser")]
    base = os.path.join(home, ".config")
    return [os.path.join(base, p, "NativeMessagingHosts") for p in
            ("google-chrome", "chromium", "microsoft-edge", "BraveSoftware/Brave-Browser")]


WIN_REG_BASES = (
    r"Software\Google\Chrome\NativeMessagingHosts",
    r"Software\Microsoft\Edge\NativeMessagingHosts",
    r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    r"Software\Chromium\NativeMessagingHosts",
)


def install(ids):
    script = os.path.abspath(__file__)
    py = sys.executable
    if IS_WIN:
        launcher = os.path.join(HERE, "ytclip_host_launcher.bat")
        with open(launcher, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f'@echo off\r\nchcp 65001 >nul\r\n"{py}" -u "{script}" %*\r\n')
    else:
        launcher = os.path.join(HERE, "ytclip_host_launcher.sh")
        with open(launcher, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\nexec "{py}" -u "{script}" "$@"\n')
        os.chmod(launcher, 0o755)

    manifest = {
        "name": HOST_NAME,
        "description": "YT Clip Downloader (headless tool controlled by the extension)",
        "path": launcher,
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{i}/" for i in ids],
    }
    written = []
    if IS_WIN:
        import winreg
        manifest_path = os.path.join(HERE, HOST_NAME + ".json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        for base in WIN_REG_BASES:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + "\\" + HOST_NAME) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, manifest_path)
            written.append("HKCU\\" + base)
    else:
        for d in _browser_manifest_dirs():
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, HOST_NAME + ".json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
            written.append(p)
    print("تم تسجيل الأداة في المتصفح:")
    for w in written:
        print("  -", w)
    print("Python:", py)
    print("الأداة :", script)
    print("ID الإضافة:", ", ".join(ids))
    return 0


def uninstall():
    if IS_WIN:
        import winreg
        for base in WIN_REG_BASES:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base + "\\" + HOST_NAME)
            except OSError:
                pass
        extra = [os.path.join(HERE, HOST_NAME + ".json"), os.path.join(HERE, "ytclip_host_launcher.bat")]
    else:
        extra = [os.path.join(d, HOST_NAME + ".json") for d in _browser_manifest_dirs()]
        extra.append(os.path.join(HERE, "ytclip_host_launcher.sh"))
    for p in extra:
        try:
            os.remove(p)
        except OSError:
            pass
    print("تم إلغاء تسجيل الأداة.")
    return 0


def check():
    ok = True
    print(f"Python  : {platform.python_version()}  ({sys.executable})")
    if yt_dlp is None:
        ok = False
        print(f"yt-dlp  : ✘ ناقص ({YTDLP_ERROR})")
    else:
        print(f"yt-dlp  : ✔ {yt_dlp.version.__version__}")
    try:
        from importlib import metadata as _md
        print(f"yt-dlp-ejs: ✔ {_md.version('yt-dlp-ejs')}")
    except Exception:  # noqa
        print("yt-dlp-ejs: ✘ مش مثبّت — شغّل: py -m pip install -U \"yt-dlp[default]\" yt-dlp-ejs")
        ok = False
    ff_ok, ff_dir = find_ffmpeg_dir()
    print("ffmpeg  :", "✔" + (f" ({ff_dir})" if ff_dir else "") if ff_ok else "✘ ناقص")
    ok = ok and ff_ok
    name, path, ver = find_youtube_js_runtime()
    print("JS      :", f"✔ {name} {ver}" if name else "✘ ناقص (Deno 2.3+ أو Node 22+)")
    ok = ok and bool(name)
    return 0 if ok else 2


def main(argv):
    if "--install" in argv:
        ids = [DEFAULT_EXTENSION_ID]
        if "--extension-id" in argv:
            i = argv.index("--extension-id")
            if i + 1 < len(argv) and re.fullmatch(r"[a-p]{32}", argv[i + 1]):
                ids.append(argv[i + 1])
        return install(ids)
    if "--uninstall" in argv:
        return uninstall()
    if "--check" in argv:
        return check()
    return run_host()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

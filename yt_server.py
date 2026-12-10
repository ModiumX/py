# -*- coding: utf-8 -*-
"""
yt_server.py  |  تنزيل يوتيوب جوه السيرفر نفسه (من غير أي أداة على جهاز المستخدم)
=========================================================================
بيستخدم نفس محرّك yt_clip_downloader_host.py (قص بالوقت عن طريق HLS، ترجمة SRT،
جودة/صيغة، إلخ) لكن بدل ما يبعت الأحداث لـ Chrome بيكتبها في حالة جلسة المستخدم
(state.yt_status / state.yt_logs) وmain.py بيعرضها للواجهة.

لازم yt_clip_downloader_host.py يكون في نفس فولدر main.py.

متغيرات البيئة (كلها اختيارية، وبتتشارك مع باقي كود يوتيوب في main.py):
    YT_PROXY, YT_COOKIES_FILE, YT_COOKIES_B64   بروكسي / كوكيز لو يوتيوب رفض السيرفر
    YT_DL_MAX_HEIGHT=1080                       أعلى جودة مسموحة لشاشة تنزيل يوتيوب
    YT_MAX_CONCURRENT=2                         أقصى عدد تنزيلات يوتيوب في نفس الوقت على السيرفر
"""

import base64
import os
import re
import shutil
import tempfile
import threading
import time

import yt_clip_downloader_host as H

yt_dlp = H.yt_dlp


def _env_int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


PROXY = os.getenv("YT_PROXY", "").strip()
COOKIES_FILE = os.getenv("YT_COOKIES_FILE", "").strip()
COOKIES_B64 = os.getenv("YT_COOKIES_B64", "").strip()
DL_MAX_HEIGHT = max(144, _env_int("YT_DL_MAX_HEIGHT", 1080))
MAX_CONCURRENT = max(1, _env_int("YT_MAX_CONCURRENT", 2))
MAX_FRAGMENTS = 8
MAX_CLIPS = 20

# لو يوتيوب رفض بعميل، نجرّب اللي بعده (نفس منطق main.py)
CLIENTS = [None, ["tv"], ["web_safari"], ["mweb"], ["android_vr"]]

_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT)
_RT = {}
_ARABIC = re.compile(r"[\u0600-\u06FF]")
SKIP_EXT = (".part", ".ytdl", ".tmp", ".prog", ".fix.mp4", ".fix.mkv")


def try_acquire():
    """حجز مكان تنزيل. False = السيرفر وصل للحد الأقصى."""
    return _SLOTS.acquire(blocking=False)


def release():
    try:
        _SLOTS.release()
    except ValueError:
        pass


def ffmpeg_available():
    return bool(H.find_ffmpeg_dir()[0])


def runtime():
    """(name, path, version) لـ Deno/Node المناسب — بنفحصه مرة واحدة بس."""
    if "js" not in _RT:
        _RT["js"] = H.find_youtube_js_runtime()
    return _RT["js"]


def _prepare_cookie_copy(dest_dir):
    """yt-dlp بيكتب على ملف الكوكيز، فبنديله نسخة مؤقتة."""
    path = os.path.join(dest_dir, "cookies.txt")
    if os.path.isfile(path):
        return path
    if COOKIES_FILE and os.path.isfile(COOKIES_FILE):
        shutil.copyfile(COOKIES_FILE, path)
        return path
    if COOKIES_B64:
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode(COOKIES_B64))
            return path
        except Exception:  # noqa
            return None
    return None


def base_options(ck_dir, client=None):
    """الخيارات المشتركة لأي استدعاء yt-dlp: JS runtime + بروكسي + كوكيز + العميل."""
    o = {}
    name, path, _ver = runtime()
    if name:
        o["js_runtimes"] = {name: {"path": path}}
        o["remote_components"] = ["ejs:github"]
    if PROXY:
        o["proxy"] = PROXY
    cookie = _prepare_cookie_copy(ck_dir)
    if cookie:
        o["cookiefile"] = cookie
    if client:
        o["extractor_args"] = {"youtube": {"player_client": client}}
    return o


def _not_retryable(msg):
    low = str(msg).lower()
    return any(k in low for k in ("private", "members-only", "members only", "live event", "is live",
                                  "بث مباشر", "أطول من الحد"))


def _retryable(msg):
    low = str(msg).lower()
    return any(k in low for k in ("sign in", "not a bot", "403", "forbidden", "http error", "unable to extract",
                                  "not available", "unavailable", "requested format", "no video formats",
                                  "po token", "empty", "timed out"))


# --------------------------------------------------------------------------
# معلومات الفيديو (العنوان / المدة / الجودات المتاحة)
# --------------------------------------------------------------------------
def fetch_info(url):
    """blocking — يرجّع dict(title, duration, heights, live). يرفع الاستثناء الأصلي لو فشل."""
    if yt_dlp is None:
        raise RuntimeError("yt-dlp غير مثبت.")
    ck = tempfile.mkdtemp(prefix="ytck_")
    last = None
    try:
        for i, client in enumerate(CLIENTS):
            opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
                    "socket_timeout": 30, "extractor_retries": 2}
            opts.update(base_options(ck, client))
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if info.get("_type") == "playlist" and info.get("entries"):
                    info = next(e for e in info["entries"] if e)
                heights = sorted({f["height"] for f in info.get("formats", [])
                                  if f.get("height") and f.get("vcodec") not in (None, "none")}, reverse=True)
                live = bool(info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"))
                return {"title": info.get("title") or "?", "duration": info.get("duration"),
                        "heights": [h for h in heights if h <= DL_MAX_HEIGHT], "live": live}
            except yt_dlp.utils.DownloadError as exc:
                last = exc
                if _not_retryable(exc):
                    break
                time.sleep(1.5)
        raise last
    finally:
        shutil.rmtree(ck, ignore_errors=True)


# --------------------------------------------------------------------------
# "الأداة" بنسخة السيرفر: نفس واجهة Tool الأصلية (log / set_state / set_progress / finish)
# بس بتكتب في حالة جلسة المستخدم بدل ما تبعت لـ Chrome.
# --------------------------------------------------------------------------
class ServerTool:
    def __init__(self, state, send):
        self.state = state
        self.send = send                        # هل بعد التنزيل هنجهّز الملف للاستوديو؟ (بيحجز آخر % للتجهيز)
        self.lock = threading.Lock()
        self.ffmpeg_ok, self.ffmpeg_dir = H.find_ffmpeg_dir()
        self.js_name, self.js_path, self.js_version = runtime()
        self.ck_dir = tempfile.mkdtemp(prefix="ytck_")
        self.client = None
        self.result = None                      # ("done"|"error"|"cancelled", kwargs)
        self.progress, self.indeterminate = 0.0, True
        self.index, self.total, self.msg = 0, 0, "جاري البدء…"
        self.busy = True

    # ---- نفس أسماء الأداة الأصلية
    def log(self, line):
        st = self.state
        with self.lock:
            st.yt_seq += 1
            st.yt_logs.append((st.yt_seq, str(line).rstrip("\n")))

    def youtube_runtime_options(self):
        return base_options(self.ck_dir, self.client)

    def set_state(self, force=True, **kw):
        with self.lock:
            if "progress" in kw:
                self.progress = float(kw["progress"])
            if "indeterminate" in kw:
                self.indeterminate = bool(kw["indeterminate"])
            if "index" in kw:
                self.index = int(kw["index"])
            if "total" in kw:
                self.total = int(kw["total"])
            if "status" in kw:
                self.msg = str(kw["status"])
            self._push()

    def set_progress(self, pct, text):
        self.set_state(progress=min(max(float(pct), 0.0), 100.0), status=text, indeterminate=False)

    def finish(self, kind, **kw):
        self.result = (kind, kw)
        if kind == "done":
            self.log(f"\nخلص التنزيل على السيرفر ({kw.get('outdir', '')}).")
            if kw.get("subs"):
                self.log("الترجمة: " + str(kw["subs"].get("message")))
        elif kind == "error":
            self.log("ERROR: " + str(kw.get("message")))

    def _push(self):
        st = self.state.yt_status
        if st.get("status") != "processing":
            return
        if self.total > 1 and self.index >= 1:           # أكتر من مقطع: التقدم الكلي
            overall = ((self.index - 1) + self.progress / 100.0) / self.total * 100.0
        else:
            overall = self.progress
        top = 92.0 if self.send else 99.0                # الباقي لتجهيز الملف للاستوديو
        st["progress"] = int(min(max(overall, 0.0), 100.0) * top / 100.0)
        st["message"] = self.msg
        st["indeterminate"] = self.indeterminate
        st["index"], st["total"] = self.index, self.total

    def close(self):
        self.busy = False
        shutil.rmtree(self.ck_dir, ignore_errors=True)


# --------------------------------------------------------------------------
# تنفيذ المهمة كاملة (بتشتغل في Thread): ترجع dict بالنتيجة
# --------------------------------------------------------------------------
def _collect(outdir):
    media, srts = [], []
    try:
        names = os.listdir(outdir)
    except OSError:
        return media, srts
    for name in names:
        p = os.path.join(outdir, name)
        low = name.lower()
        if not os.path.isfile(p) or low.endswith(SKIP_EXT) or low == "cookies.txt":
            continue
        (srts if low.endswith(".srt") else media).append(p)
    media.sort(key=lambda p: (os.path.getmtime(p), p))
    srts.sort()
    return media, srts


def _wipe(outdir):
    try:
        for name in os.listdir(outdir):
            p = os.path.join(outdir, name)
            if os.path.isfile(p):
                os.remove(p)
            else:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def run_job(state, params, outdir, max_minutes, friendly):
    """
    state   : AppState (yt_status / yt_logs / yt_seq / cancel / yt_job)
    params  : dict جاهز ومتحقق منه من main.py (url, full, clips, kind, quality, ... , send)
    friendly: دالة (Exception) -> رسالة عربي مفهومة
    -> {"status": "done"|"error"|"cancelled", "message", "media": [...], "srts": [...], "subs": {...}|None}
    """
    tool = ServerTool(state, bool(params.get("send")))
    cancelled = lambda: "yt" in state.cancel   # noqa: E731

    def err(msg):
        return {"status": "error", "message": msg, "media": [], "srts": [], "subs": None}

    try:
        if yt_dlp is None:
            return err("مكتبة yt-dlp غير مثبتة على الخادم.")
        if not tool.ffmpeg_ok:
            return err("ffmpeg غير موجود على الخادم.")
        os.makedirs(outdir, exist_ok=True)

        # ---- إعدادات المهمة (نفس تنظيف الأداة الأصلية + حدود السيرفر)
        s = H.clean_settings({
            "kind": params["kind"], "quality": params["quality"], "container": params["container"],
            "acodec": params["acodec"], "abitrate": params["abitrate"], "precise": params["precise"],
            "concurrentFragments": min(params["fragments"], MAX_FRAGMENTS), "retries": params["retries"],
            "subs": params["subs"], "subLang": params["sub_lang"], "subsAllowMT": params["sub_mt"],
        })
        height = min(s["height"] or DL_MAX_HEIGHT, DL_MAX_HEIGHT)
        full = bool(params["full"])
        clips = [(None, None)] if full else [(float(a), None if b is None else float(b)) for a, b in params["clips"]]
        cfg = {"url": params["url"], "outdir": outdir, "clips": clips, "full": full,
               "duration": params.get("duration") or None,
               "kind": s["kind"], "height": height, "container": s["container"],
               "acodec": s["acodec"], "abitrate": s["abitrate"], "precise": s["precise"],
               "fragments": s["fragments"], "retries": s["retries"],
               "subs": s["subs"], "subs_lang": s["subs_lang"], "subs_mt": s["subs_mt"]}

        # ---- فحص أولي: بث مباشر؟ طويل زيادة؟ وبنختار أول عميل شغّال
        tool.set_state(progress=0.0, indeterminate=True, status="جاري الاتصال بيوتيوب من السيرفر…")
        tool.log("[السيرفر] جاري قراءة بيانات الفيديو…")
        first, info, last_exc = 0, None, None
        for i, client in enumerate(CLIENTS):
            if cancelled():
                return {"status": "cancelled", "message": "تم إيقاف التحميل.", "media": [], "srts": [], "subs": None}
            tool.client = client
            if i:
                tool.set_state(status=f"يوتيوب رفض، محاولة {i + 1} من {len(CLIENTS)}…")
            opts = {"noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
                    "skip_download": True, "socket_timeout": 30, "extractor_retries": 2}
            opts.update(tool.youtube_runtime_options())
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(cfg["url"], download=False, process=False)
                first = i
                break
            except yt_dlp.utils.DownloadError as exc:
                last_exc = exc
                if _not_retryable(exc):
                    break
                time.sleep(2)
        if info is None:
            return err(_msg(friendly, last_exc or RuntimeError("تعذر قراءة الفيديو")))
        if info.get("_type") == "playlist" and info.get("entries"):
            info = next((e for e in info["entries"] if e), info)
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            return err("هذا بث مباشر — انتظر حتى ينتهي ثم أعد المحاولة.")
        dur = float(info.get("duration") or 0)
        limit = max_minutes * 60
        wanted = _wanted(full, dur, clips)
        if wanted and wanted > limit:
            return err(f"المطلوب أطول من الحد المسموح ({max_minutes} دقيقة).")
        if not cfg["duration"] and dur:
            cfg["duration"] = dur

        # ---- التنفيذ (مع تغيير العميل لو فشل بسبب رفض يوتيوب)
        result = ("error", {"message": "حصل خطأ غير معروف."})
        for i in range(first, len(CLIENTS)):
            if cancelled():
                return {"status": "cancelled", "message": "تم إيقاف التحميل.", "media": [], "srts": [], "subs": None}
            tool.client, tool.result = CLIENTS[i], None
            if i > first:
                tool.log(f"[السيرفر] إعادة المحاولة بعميل مختلف ({i + 1}/{len(CLIENTS)})…")
                _wipe(outdir)
            job = H.Job(tool, cfg)
            state.yt_job = job
            if cancelled():
                job.cancel.set()
            job.run()
            result = tool.result or ("error", {"message": "التنزيل انتهى من غير نتيجة."})
            if result[0] != "error":
                break
            m = str(result[1].get("message") or "")
            if _not_retryable(m) or not _retryable(m):
                break
            time.sleep(2)

        kind, kw = result
        if kind == "cancelled":
            return {"status": "cancelled", "message": "تم إيقاف التحميل.", "media": [], "srts": [], "subs": None}
        if kind == "error":
            return err(_msg(friendly, kw.get("message")))
        media, srts = _collect(outdir)
        if not media:
            return err("التنزيل خلص بس معرفتش ألاقي الملف الناتج.")
        subs = kw.get("subs")
        subs_info = None
        if subs:
            subs_info = {"status": subs.get("status"), "message": subs.get("message"), "kind": subs.get("kind")}
            if subs_info["status"] == "ok" and not srts:
                subs_info["status"], subs_info["message"] = "empty", "مفيش كلام مترجم جوه المقاطع دي."
        return {"status": "done", "message": "", "media": media, "srts": srts, "subs": subs_info}
    except yt_dlp.utils.DownloadCancelled:
        return {"status": "cancelled", "message": "تم إيقاف التحميل.", "media": [], "srts": [], "subs": None}
    except Exception as exc:  # noqa
        H.dbg("yt_server.run_job error: " + repr(exc))
        return err(_msg(friendly, exc))
    finally:
        state.yt_job = None
        tool.close()


def _wanted(full, dur, clips):
    """إجمالي الثواني المطلوبة (0 = مجهول، فمنفحصش الحد)."""
    if full:
        return dur
    total = 0.0
    for a, b in clips:
        end = b if b is not None else dur
        if dur and end:
            end = min(end, dur)
        total += max((end or 0) - a, 0)
    return total


def _msg(friendly, exc):
    """رسائل الأداة العربي بتفضل زي ما هي، والإنجليزي (من yt-dlp) بيتحوّل لرسالة مفهومة."""
    text = H.strip_ansi(exc)
    if _ARABIC.search(text):
        return text
    try:
        return friendly(exc if isinstance(exc, Exception) else RuntimeError(text))
    except Exception:  # noqa
        return "تعذر التحميل من يوتيوب: " + text[:300]

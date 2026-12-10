#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
أداة يوتيوب المحلية للاستوديو  |  yt_local_agent.py
====================================================
بتشتغل على جهازك (مش على السيرفر)، فيوتيوب بيشوف IP بيتك العادي ومبيرفضش.
الاستوديو (على السيرفر) بيكلّمها من المتصفح على  http://127.0.0.1:8765 ،
هي بتنزّل المقطع (بالوقت اللي تحدده + الترجمة) باستخدام نفس كود
yt_clip_downloader_host.py ، والمتصفح بعد كده بيرفع الملف للسيرفر.

لازم yt_clip_downloader_host.py يكون في نفس الفولدر.

التشغيل:
    python yt_local_agent.py --origin https://اسم-موقع-الاستوديو-بتاعك
    (أو حط الدومين في ملف  agent_origins.txt  جنب الملف ده، سطر لكل دومين)

فحص المتطلبات:
    python yt_local_agent.py --check
"""

import argparse
import collections
import json
import os
import re
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import yt_clip_downloader_host as H
except Exception as _e:  # noqa
    print("مش لاقي yt_clip_downloader_host.py جنب الملف ده (أو فيه خطأ فيه):", _e)
    sys.exit(1)

AGENT_VERSION = "1.1.0"
DEFAULT_PORT = 8765
MAX_CHUNK = 16 * 1024 * 1024
LOCAL_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$")
STATE_KEYS = ("busy", "progress", "status", "indeterminate", "index", "total")
SKIP_EXT = (".part", ".ytdl", ".tmp", ".prog")


# --------------------------------------------------------------------------
# قناة وهمية: بدل ما الأحداث تروح لـ Chrome، بنخزّنها والصفحة بتسأل عنها
# --------------------------------------------------------------------------
class AgentChannel:
    def __init__(self, agent):
        self.agent = agent

    def send(self, obj):
        self.agent.on_event(obj)


class Agent:
    def __init__(self, outdir):
        self.lock = threading.RLock()
        self.outdir = outdir
        self.logs = collections.deque(maxlen=300)
        self.seq = 0
        self.result = None
        self.files = {}
        self.last_job = None
        self.job_started = 0.0
        self.tool = H.Tool(AgentChannel(self))
        self.state = {k: v for k, v in self.tool.state_dict().items() if k in STATE_KEYS}

    # ---- الأحداث القادمة من الأداة الأصلية
    def on_event(self, obj):
        ev = obj.get("event")
        with self.lock:
            if ev == "log":
                self.seq += 1
                self.logs.append((self.seq, str(obj.get("line", ""))))
            elif ev == "state":
                self.state = {k: obj.get(k) for k in STATE_KEYS}
            elif ev in ("done", "error", "cancelled"):
                self.result = self._build_result(ev, obj)

    def _register(self, path):
        if not path or not os.path.isfile(path):
            return None
        token = uuid.uuid4().hex
        self.files[token] = path
        return {"token": token, "name": os.path.basename(path), "size": os.path.getsize(path)}

    def _newest_since(self, folder, since):
        best, best_m = None, 0.0
        try:
            for name in os.listdir(folder):
                p = os.path.join(folder, name)
                if not os.path.isfile(p) or name.lower().endswith(SKIP_EXT + (".srt",)):
                    continue
                m = os.path.getmtime(p)
                if m >= since - 2 and m > best_m:
                    best, best_m = p, m
        except OSError:
            pass
        return best

    def _build_result(self, ev, obj):
        if ev == "cancelled":
            return {"status": "cancelled", "message": "اتلغى التنزيل."}
        if ev == "error":
            return {"status": "error", "message": str(obj.get("message") or "حصل خطأ.")}
        job = self.last_job
        paths = []
        if job is not None:
            for p in getattr(job, "_all", []):
                if p and os.path.isfile(p) and p not in paths and not p.lower().endswith(SKIP_EXT + (".srt",)):
                    paths.append(p)
        if not paths:
            newest = self._newest_since(obj.get("outdir") or self.outdir, self.job_started)
            paths = [newest] if newest else []
        files = [self._register(p) for p in paths]
        files = [f for f in files if f]
        if not files:
            return {"status": "error", "message": "التنزيل خلص بس معرفتش ألاقي الملف الناتج."}
        subs = obj.get("subs")
        subs_info = None
        if subs:
            srts = [self._register(p) for p in (subs.get("files") or []) if p and os.path.isfile(p)]
            srts = [f for f in srts if f]
            subs_info = {"status": subs.get("status"), "message": subs.get("message"),
                         "kind": subs.get("kind"), "file": srts[0] if srts else None, "files": srts}
            if subs_info["status"] == "ok" and not srts:
                subs_info["status"], subs_info["message"] = "empty", "مفيش كلام مترجم جوه المقاطع دي."
        return {"status": "done", "outdir": obj.get("outdir"), "media": files[0], "files": files, "subs": subs_info}

    # ---- أوامر
    def health(self):
        t = self.tool
        missing = []
        if H.yt_dlp is None:
            missing.append("yt-dlp")
        if not t.ffmpeg_ok:
            missing.append("ffmpeg")
        if not t.js_name:
            missing.append("Deno 2.3+ أو Node 22+")
        h = t.health()
        return {"ok": True, "agent": "studio-yt", "agentVersion": AGENT_VERSION,
                "ready": not missing, "missing": missing, "busy": t.busy,
                "ytdlp": h.get("ytdlp"), "ffmpeg": h.get("ffmpeg"), "js": h.get("js"),
                "outdir": self.outdir, "defaultOutdir": self.outdir}

    def call(self, fn, msg, timeout=60):
        box, ev = {}, threading.Event()

        def reply(**kw):
            box.update(kw)
            box.setdefault("ok", True)
            ev.set()

        def fail(text, **kw):
            box.update(kw)
            box.update(ok=False, error=text)
            ev.set()

        fn(msg, reply, fail)
        if not ev.wait(timeout):
            return {"ok": False, "error": "انتهت المهلة."}
        return box

    def info(self, body):
        url = str(body.get("url") or "").strip()
        if not H.is_youtube(url):
            return {"ok": False, "error": "الرابط مش رابط يوتيوب صالح."}
        if H.yt_dlp is None:
            return {"ok": False, "error": "yt-dlp مش مثبّت على جهازك."}
        return self.call(self.tool._cmd_info, {"url": url}, timeout=90)

    @staticmethod
    def _num(v):
        if v is None or v == "":
            return None
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            raise ValueError("bad number")
        return f

    def start_download(self, body):
        url = str(body.get("url") or "").strip()
        if not H.is_youtube(url):
            return {"ok": False, "error": "الرابط مش رابط يوتيوب صالح."}
        if H.yt_dlp is None:
            return {"ok": False, "error": "yt-dlp مش مثبّت على جهازك (pip install -U \"yt-dlp[default]\")."}
        try:
            start, end = self._num(body.get("start")), self._num(body.get("end"))
            duration = self._num(body.get("duration"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "الوقت مش صحيح."}
        if (start is not None and start < 0) or (end is not None and end < 0):
            return {"ok": False, "error": "الوقت مش صحيح."}
        full = start is None and end is None
        if not full:
            start = start or 0.0
            if end is not None and end <= start:
                return {"ok": False, "error": "وقت النهاية لازم يكون أكبر من وقت البداية."}
        if isinstance(body.get("settings"), dict):
            # الشاشة الكاملة في الاستوديو: نفس إعدادات الإضافة (الجودة/الصيغة/الترجمة/الفولدر/المقاطع)
            settings = dict(body["settings"])
            full = bool(body.get("full"))
            clips = [] if full else list(body.get("clips") or [])
        else:
            # النمط المختصر (نافذة AI): مقطع واحد
            kind = "video" if body.get("kind") == "video" else "audio"
            settings = {
                "kind": kind, "quality": str(body.get("quality") or "720"), "container": "mp4",
                "acodec": "m4a", "abitrate": "192", "precise": bool(body.get("precise", False)),
                "concurrentFragments": 8, "retries": 10, "subs": bool(body.get("subs", False)),
                "subLang": str(body.get("subLang") or "ar"), "subsAllowMT": bool(body.get("subsAllowMT", True)),
            }
            clips = [] if full else [[start, end]]
        folder = str(settings.get("outdir") or "").strip()
        settings["outdir"] = os.path.abspath(os.path.expanduser(folder)) if folder else self.outdir
        msg = {"url": url, "full": full, "clips": clips, "duration": duration, "settings": settings}
        with self.lock:
            if self.tool.busy:
                return {"ok": False, "error": "في تنزيل شغّال دلوقتي على الأداة."}
            self.result, self.files, self.last_job = None, {}, None
            self.job_started = time.time()
        return self.call(self.tool._cmd_download, msg, timeout=30)

    def open_folder(self, body):
        return self.call(self.tool._cmd_open_folder, {"path": str(body.get("path") or self.outdir)}, timeout=15)

    def pick_folder(self, body):
        return self.call(self.tool._cmd_pick_folder, {"initial": str(body.get("initial") or self.outdir)}, timeout=620)

    def cancel(self):
        return self.call(lambda m, r, f: self.tool._cmd_cancel(r, f), {}, timeout=10)

    def status(self, since):
        with self.lock:
            logs = [[s, l] for s, l in self.logs if s > since]
            return {"ok": True, "busy": self.tool.busy, "state": dict(self.state),
                    "logs": logs[-40:], "seq": self.seq, "result": self.result}


# كل Job بيتسجّل هنا عشان نعرف نجيب الملف الناتج بعد ما يخلص
def _install_job_hook(agent):
    Base = H.Job

    class _Track(list):
        def __init__(self, sink):
            super().__init__()
            self._sink = sink

        def append(self, x):
            super().append(x)
            self._sink.append(x)

    class AgentJob(Base):
        def __init__(self, tool, cfg):
            self._all = []                      # كل الملفات الناتجة من كل المقاطع
            super().__init__(tool, cfg)
            agent.last_job = self

        @property
        def outputs(self):
            return self._out

        @outputs.setter
        def outputs(self, value):               # Job.run بيصفّرها مع كل مقطع
            self._out = _Track(self._all)
            for v in value or []:
                self._out.append(v)

    H.Job = AgentJob


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "StudioYT/" + AGENT_VERSION
    protocol_version = "HTTP/1.1"
    agent = None
    allowed = set()
    _origin = None

    def log_message(self, fmt, *args):  # noqa
        H.dbg("http: " + (fmt % args))

    # ---- أمان: Host + Origin
    def _guard(self):
        port = self.server.server_port
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            self._send(403, {"ok": False, "error": "host not allowed"})
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if origin in self.allowed or LOCAL_ORIGIN_RE.match(origin):
            self._origin = origin
            return True
        self._send(403, {"ok": False, "error": "origin not allowed: " + origin})
        return False

    def _cors(self):
        if self._origin:
            self.send_header("Access-Control-Allow-Origin", self._origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send(self, code, obj=None, raw=None, ctype="application/json; charset=utf-8"):
        data = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_OPTIONS(self):  # noqa
        if not self._guard():
            return
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Access-Control-Max-Age", "600")
        self._cors()
        self.end_headers()

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > 65536:
            return {}
        try:
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            return d if isinstance(d, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):  # noqa
        if not self._guard():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/ping":
            return self._send(200, self.agent.health())
        if u.path == "/status":
            try:
                since = int((q.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            return self._send(200, self.agent.status(since))
        if u.path.startswith("/file/"):
            return self._serve_file(u.path[6:], q)
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):  # noqa
        if not self._guard():
            return
        path = urlparse(self.path).path
        body = self._body()
        if path == "/info":
            res = self.agent.info(body)
        elif path == "/download":
            res = self.agent.start_download(body)
        elif path == "/cancel":
            res = self.agent.cancel()
        elif path == "/open_folder":
            res = self.agent.open_folder(body)
        elif path == "/pick_folder":
            res = self.agent.pick_folder(body)
        else:
            return self._send(404, {"ok": False, "error": "not found"})
        self._send(200 if res.get("ok", True) else 400, res)

    def _serve_file(self, token, q):
        path = self.agent.files.get(token)      # بس الملفات اللي الأداة نزّلتها — مفيش قراءة لأي مسار تاني
        if not path or not os.path.isfile(path):
            return self._send(404, {"ok": False, "error": "file not found"})
        size = os.path.getsize(path)
        try:
            offset = max(int((q.get("offset") or ["0"])[0]), 0)
            length = int((q.get("length") or [str(size)])[0])
        except ValueError:
            return self._send(400, {"ok": False, "error": "bad range"})
        offset = min(offset, size)
        length = max(0, min(length, size - offset, MAX_CHUNK))
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read(length)
        self._send(200, raw=data, ctype="application/octet-stream")


def load_origins(cli):
    origins = set(o.strip().rstrip("/") for o in cli if o.strip())
    origins.update(o.strip().rstrip("/") for o in os.getenv("AGENT_ORIGINS", "").split(",") if o.strip())
    p = os.path.join(HERE, "agent_origins.txt")
    if os.path.isfile(p):
        with open(p, encoding="utf-8-sig") as f:
            for line in f:
                line = line.split("#", 1)[0].strip().rstrip("/")
                if line:
                    origins.add(line)
    return origins


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa
        pass
    ap = argparse.ArgumentParser(description="Studio YouTube local agent")
    ap.add_argument("--port", type=int, default=int(os.getenv("AGENT_PORT", DEFAULT_PORT)))
    ap.add_argument("--origin", action="append", default=[], help="دومين الاستوديو (مثلاً https://my-studio.onrender.com)")
    ap.add_argument("--outdir", default=os.getenv("AGENT_OUTDIR", ""))
    ap.add_argument("--check", action="store_true", help="فحص yt-dlp / ffmpeg / Deno ثم الخروج")
    args = ap.parse_args()
    if args.check:
        return H.check()

    outdir = os.path.abspath(args.outdir) if args.outdir else H.default_outdir()
    os.makedirs(outdir, exist_ok=True)
    agent = Agent(outdir)
    _install_job_hook(agent)
    Handler.agent = agent
    Handler.allowed = load_origins(args.origin)

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("=" * 60)
    print(f" أداة يوتيوب المحلية للاستوديو — النسخة {AGENT_VERSION}")
    print(f" شغّالة على: http://127.0.0.1:{args.port}   (لجهازك بس)")
    print(f" فولدر الحفظ: {outdir}")
    if Handler.allowed:
        print(" المواقع المسموح لها:", ", ".join(sorted(Handler.allowed)))
    else:
        print(" ⚠ مفيش دومين استوديو متسجّل! شغّلها بـ  --origin https://دومينك")
        print("   أو اكتب الدومين في ملف agent_origins.txt جنب الملف ده.")
    h = agent.health()
    print(" yt-dlp :", h["ytdlp"] or "✘ ناقص")
    print(" ffmpeg :", "✔" if h["ffmpeg"] else "✘ ناقص")
    print(" JS     :", f"✔ {h['js']['name']} {h['js']['version']}" if h["js"] else "✘ ناقص (Deno 2.3+ أو Node 22+)")
    print("=" * 60)
    print(" سيب النافذة دي مفتوحة وإنت بتستخدم الاستوديو. Ctrl+C للإيقاف.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nاتقفلت.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

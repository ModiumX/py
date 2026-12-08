"""
تأثيرات جوّية (ثلج، مطر، كونفيتي، فقاعات، يراعات، أوراق خريف) للفيديو.

تُرسم كحلقة فيديو قصيرة (8 ثوانٍ) قابلة للتكرار بدون قفزة، ثم تُدمج فوق الفيديو
في ffmpeg بوضع screen (الخلفية سوداء فتبقى الجسيمات فقط).
كل الحركة دورية: عدد صحيح من اللفّات خلال الحلقة، لذلك يتصل آخر إطار بأول إطار.
"""
import math
import subprocess
from typing import Callable, Dict, Tuple

import numpy as np
from PIL import Image, ImageDraw

KINDS = ("none", "snow", "rain", "confetti", "bubbles", "fireflies", "leaves")
LOOP_SECONDS = 8

_CACHE: Dict[Tuple, Image.Image] = {}


def _sprite(r: int, level: int, core: float) -> Image.Image:
    """دائرة ناعمة (قناع شفافية) بنصف قطر r وسطوع level من 0 إلى 7."""
    key = (r, level, core)
    s = _CACHE.get(key)
    if s is None:
        ax = np.arange(-r, r + 1, dtype=np.float32)
        d = np.sqrt(ax[None, :] ** 2 + ax[:, None] ** 2) / max(r, 1)
        a = np.clip((1.0 - d) / max(1e-3, 1.0 - core), 0, 1)
        s = Image.fromarray((a * 255 * level / 7.0).astype(np.uint8), "L")
        _CACHE[key] = s
    return s


def _scale(c, a):
    return (int(c[0] * a), int(c[1] * a), int(c[2] * a))


def _build(kind: str, w: int, h: int, intensity: int, seed: int, T: float) -> Callable:
    rs = np.random.RandomState(seed)
    u = min(w, h) / 1080.0                       # مقياس نسبي للدقة
    m = 80 * u                                   # هامش خارج الشاشة
    sx, sy = w + 2 * m, h + 2 * m
    k = max(0.1, intensity / 60.0) * (w * h) / (1080 * 1920.0)

    def cnt(base):
        return max(1, int(base * k))

    def ky_for(speed):                           # عدد لفّات الشاشة الرأسية خلال الحلقة (صحيح ≥ 1)
        return np.maximum(1, np.round(speed * T / sy)).astype(int)

    TAU = 2 * math.pi

    if kind == "snow":
        N = cnt(260)
        x0, y0 = rs.uniform(0, sx, N), rs.uniform(0, sy, N)
        r = np.maximum(1, np.round(rs.uniform(2, 7, N) * u)).astype(int)
        ky = ky_for(rs.uniform(70, 170, N) * u)
        amp, ns, ph = rs.uniform(10, 40, N) * u, rs.randint(1, 3, N), rs.uniform(0, TAU, N)
        lvl = rs.randint(3, 8, N)

        def draw(img, d, p):
            for i in range(N):
                y = (y0[i] + ky[i] * p * sy) % sy - m
                x = (x0[i] + amp[i] * math.sin(TAU * ns[i] * p + ph[i])) % sx - m
                rr = int(r[i])
                img.paste((255, 255, 255), (int(x) - rr, int(y) - rr), _sprite(rr, int(lvl[i]), 0.45))
        return draw

    if kind == "rain":
        N = cnt(480)
        x0, y0 = rs.uniform(0, sx, N), rs.uniform(0, sy, N)
        ln = rs.uniform(40, 110, N) * u
        ky = ky_for(rs.uniform(1100, 1900, N) * u)
        a = rs.uniform(0.35, 0.9, N)
        wd = max(1, int(round(1.6 * u)))
        vx = sx / T                              # لفّة أفقية واحدة = ميلان خفيف نحو اليمين

        def draw(img, d, p):
            for i in range(N):
                y = (y0[i] + ky[i] * p * sy) % sy - m
                x = (x0[i] + p * sx) % sx - m
                vy = ky[i] * sy / T
                nrm = math.hypot(vx, vy)
                d.line((x, y, x - vx / nrm * ln[i], y - vy / nrm * ln[i]),
                       fill=_scale((190, 205, 235), a[i]), width=wd)
        return draw

    if kind == "confetti":
        N = cnt(120)
        pal = [(255, 80, 90), (255, 200, 60), (80, 200, 120), (70, 150, 255), (200, 100, 255), (255, 140, 60)]
        x0, y0 = rs.uniform(0, sx, N), rs.uniform(0, sy, N)
        size = rs.uniform(9, 17, N) * u
        ky = ky_for(rs.uniform(170, 330, N) * u)
        amp, ns, ph = rs.uniform(30, 80, N) * u, rs.randint(1, 3, N), rs.uniform(0, TAU, N)
        nr = rs.randint(1, 4, N) * rs.choice([-1, 1], N)
        nf = rs.randint(1, 4, N)
        ph2, col = rs.uniform(0, TAU, N), rs.randint(0, len(pal), N)

        def draw(img, d, p):
            for i in range(N):
                y = (y0[i] + ky[i] * p * sy) % sy - m
                x = (x0[i] + amp[i] * math.sin(TAU * ns[i] * p + ph[i])) % sx - m
                th = TAU * nr[i] * p + ph[i]
                fl = math.cos(TAU * nf[i] * p + ph2[i])
                a_, b_ = size[i], size[i] * 0.55 * fl
                c, s = math.cos(th), math.sin(th)
                pts = [(x + px * c - py * s, y + px * s + py * c)
                       for px, py in ((-a_, -b_), (a_, -b_), (a_, b_), (-a_, b_))]
                d.polygon(pts, fill=_scale(pal[col[i]], 0.55 + 0.45 * abs(fl)))
        return draw

    if kind == "bubbles":
        N = cnt(45)
        x0, y0 = rs.uniform(0, sx, N), rs.uniform(0, sy, N)
        r = rs.uniform(8, 38, N) * u
        ky = ky_for(rs.uniform(90, 220, N) * u)
        amp, ns, ph = rs.uniform(15, 45, N) * u, rs.randint(1, 3, N), rs.uniform(0, TAU, N)
        a = rs.uniform(0.45, 0.95, N)
        wd = max(1, int(round(2 * u)))

        def draw(img, d, p):
            for i in range(N):
                y = (y0[i] - ky[i] * p * sy) % sy - m            # تصعد لأعلى
                x = (x0[i] + amp[i] * math.sin(TAU * ns[i] * p + ph[i])) % sx - m
                rr = r[i]
                d.ellipse((x - rr, y - rr, x + rr, y + rr), outline=_scale((170, 210, 245), a[i]), width=wd)
                hr = max(1.0, rr * 0.18)
                d.ellipse((x - rr * 0.45 - hr, y - rr * 0.45 - hr, x - rr * 0.45 + hr, y - rr * 0.45 + hr),
                          fill=_scale((210, 235, 255), a[i]))
        return draw

    if kind == "fireflies":
        N = cnt(50)
        x0, y0 = rs.uniform(0, w, N), rs.uniform(0, h, N)
        ax_, ay_ = rs.uniform(30, 110, N) * u, rs.uniform(20, 80, N) * u
        n1, n2 = rs.randint(1, 3, N), rs.randint(1, 3, N)
        ph1, ph2, ph3 = rs.uniform(0, TAU, N), rs.uniform(0, TAU, N), rs.uniform(0, TAU, N)
        nb = rs.randint(1, 4, N)
        R = np.maximum(4, np.round(rs.uniform(14, 34, N) * u)).astype(int)

        def draw(img, d, p):
            for i in range(N):
                x = x0[i] + ax_[i] * math.sin(TAU * n1[i] * p + ph1[i])
                y = y0[i] + ay_[i] * math.sin(TAU * n2[i] * p + ph2[i])
                b = (0.5 + 0.5 * math.sin(TAU * nb[i] * p + ph3[i])) ** 2
                lv = int(round(b * 7))
                if lv <= 0:
                    continue
                rr = int(R[i])
                img.paste((255, 235, 120), (int(x) - rr, int(y) - rr), _sprite(rr, lv, 0.0))
                cr = max(1.0, rr * 0.14)
                d.ellipse((x - cr, y - cr, x + cr, y + cr), fill=_scale((255, 250, 200), 0.4 + 0.6 * b))
        return draw

    if kind == "leaves":
        N = cnt(50)
        pal = [(214, 90, 30), (230, 140, 30), (180, 60, 25), (200, 170, 40), (140, 70, 30)]
        x0, y0 = rs.uniform(0, sx, N), rs.uniform(0, sy, N)
        size = rs.uniform(14, 26, N) * u
        ky = ky_for(rs.uniform(90, 200, N) * u)
        amp, ns, ph = rs.uniform(50, 140, N) * u, rs.randint(1, 3, N), rs.uniform(0, TAU, N)
        nr = rs.randint(1, 3, N) * rs.choice([-1, 1], N)
        nf = rs.randint(1, 3, N)
        ph2, col = rs.uniform(0, TAU, N), rs.randint(0, len(pal), N)
        ring = [TAU * j / 12 for j in range(12)]

        def draw(img, d, p):
            for i in range(N):
                y = (y0[i] + ky[i] * p * sy) % sy - m
                x = (x0[i] + amp[i] * math.sin(TAU * ns[i] * p + ph[i])) % sx - m
                th = TAU * nr[i] * p + ph[i]
                fl = math.cos(TAU * nf[i] * p + ph2[i])
                a_, b_ = size[i], size[i] * 0.5 * fl
                c, s = math.cos(th), math.sin(th)
                pts = []
                for t in ring:
                    px, py = a_ * math.cos(t), b_ * math.sin(t)
                    pts.append((x + px * c - py * s, y + px * s + py * c))
                shade = 0.55 + 0.45 * abs(fl)
                d.polygon(pts, fill=_scale(pal[col[i]], shade))
                d.line((x - a_ * c, y - a_ * s, x + a_ * c, y + a_ * s),
                       fill=_scale(pal[col[i]], shade * 0.55), width=1)
        return draw

    raise ValueError(f"تأثير غير معروف: {kind}")


def render_loop(kind: str, w: int, h: int, fps: int, out_path: str,
                intensity: int = 60, seconds: float = LOOP_SECONDS, seed: int = 11) -> int:
    """يرسم حلقة التأثير إلى ملف mkv (ffv1 بلا فقد) ويرجع عدد إطاراتها."""
    if kind not in KINDS or kind == "none":
        raise ValueError(f"تأثير غير مدعوم: {kind}")
    w -= w % 2
    h -= h % 2
    intensity = max(10, min(100, int(intensity)))
    n = max(2, int(round(seconds * fps)))
    draw = _build(kind, w, h, intensity, seed, n / float(fps))
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
           "-an", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gbrp", "-f", "matroska", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(n):
            img = Image.new("RGB", (w, h))
            draw(img, ImageDraw.Draw(img), f / float(n))
            proc.stdin.write(img.tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "ignore").strip()
        rc = proc.wait()
    except BrokenPipeError:
        err = proc.stderr.read().decode("utf-8", "ignore").strip()
        rc = proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if rc != 0:
        raise RuntimeError(f"فشل رسم التأثير: {err[-300:]}")
    return n

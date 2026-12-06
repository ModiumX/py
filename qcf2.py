"""
qcf2.py — دعم خطوط QCF2 (مجمع الملك فهد) في مولّد فيديو القرآن.

الفكرة: في QCF2 لكل صفحة من المصحف (1..604) خط خاص بها (p1.ttf ... p604.ttf)، وكل كلمة تُكتب
بكود جلايف واحد (من نطاق Arabic Presentation Forms) لا بحروف عربية عادية.

المصادر:
  - qpc-v2.json : لكل كلمة (سورة:آية:كلمة) كود الجلايف. رقم الصفحة يُستنتج من أن أكواد الجلايف تبدأ
                  من U+FC41 مع كل صفحة جديدة (604 صفحة بالضبط)، وآخر كلمة في كل آية هي علامة الآية.
  - ARQURAN.TXT : النص العربي المشكّل (نفس مرجع الفلترة) ويُستخدم لمطابقة نص المقطع بكلمات المصحف.

الاستخدام:
    q = get_qcf2()                      # تحميل كسول (مرة واحدة)
    runs = q.resolve_sequence(texts)    # قائمة نصوص مرتبة -> لكل نص: قائمة كلمات [{"p":صفحة,"g":جلايف}] أو None
    create_qcf2_image(runs, ...)        # رسم PIL (احتياطي عند غياب صور الاستوديو)
"""
import glob
import json
import os
import re
import threading
import zipfile
from bisect import bisect_left
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

APP_DIR = os.path.dirname(os.path.abspath(__file__))

# ------------------------------------------------------------------ تطبيع النص العربي
_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u08D3-\u08FF]")


def norm(word: str) -> str:
    w = _MARKS.sub("", word)
    w = re.sub("[إأآٱ]", "ا", w).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub(r"[^\u0621-\u064A]", "", w)


_BASMALA = ["بسم", "الله", "الرحمن", "الرحيم"]
# كلمات يكتبها ARQURAN منفصلة بينما QPC تدمجها مع التالية في كلمة واحدة
_JOIN_WITH_NEXT = {"يا", "ها", "ويا", "فيا", "ايها"}


# ------------------------------------------------------------------ تحليل ARQURAN
def _parse_arquran(path: str, counts: Dict[Tuple[int, int], int], n_ayat: Dict[int, int]) -> Dict[Tuple[int, int], List[str]]:
    """يرجع {(سورة,آية): [كلمات]} بالنص الأصلي. يتحمل العلامات الناقصة/الخاطئة ورؤوس السور غير المرقمة."""
    raw = open(path, encoding="utf-8", errors="replace").read().replace("\r", "")
    lines = raw.split("\n")
    start = next((i for i, l in enumerate(lines) if l.startswith("*2*")), 0)
    ay: Dict[Tuple[int, int], List[str]] = {}
    st = {"surah": 0, "cur": [], "nxt": 1, "name": None}

    def take(n_words: Optional[int]):
        s, k = st["surah"], st["nxt"]
        ay[(s, k)] = st["cur"] if n_words is None else st["cur"][:n_words]
        st["cur"] = [] if n_words is None else st["cur"][n_words:]
        st["nxt"] += 1

    def close_surah():
        s = st["surah"]
        while s and st["nxt"] <= n_ayat.get(s, 0):
            last = st["nxt"] == n_ayat[s]
            take(None if last else counts.get((s, st["nxt"]), 0))
        st["cur"] = []

    skip = False
    for l in lines[start:]:
        l = l.strip()
        if not l:
            continue
        if l.startswith("*2*"):
            name = re.sub(r"[\d\.\*\s]|سورة", "", l)
            if name != st["name"]:            # رقم السورة في الرأس غير موثوق؛ تغيّر الاسم = سورة جديدة
                close_surah()
                st["surah"] += 1
                st["nxt"] = 1
                st["name"] = name
            continue
        if l.startswith("*"):
            continue
        if l == "@":                          # البسملة في السطر التالي (ما عدا الفاتحة فهي آية 1)
            skip = st["surah"] != 1
            continue
        if skip:
            skip = False
            continue
        at = l.startswith("@")
        if at:
            l = l[1:].strip()
        l = re.sub(r"\{\s*س\s*\}", "", l)     # علامات السجدة
        first = True
        for part in re.split(r"(\{\s*\d+\s*\})", l):
            m = re.fullmatch(r"\{\s*(\d+)\s*\}", part)
            if m:
                n = int(m.group(1))
                # أرقام العلامات في الملف فيها أخطاء مطبعية (مثل {181} مكرر مكان {180})، وفيه علامات ناقصة.
                # نعتمد الترتيب، ولا نعتبر العلامة «ناقصة» إلا إذا لم يطابق عدد الكلمات الجارية آية واحدة.
                while n > st["nxt"]:
                    exp = counts.get((st["surah"], st["nxt"]), 0)
                    have = len([t for t in st["cur"] if norm(t)])
                    if abs(have - exp) <= max(2, int(exp * 0.25)):
                        break                  # رقم خاطئ فقط: هذه نهاية الآية الحالية
                    take(exp)
                take(None)
            else:
                toks = part.split()
                if at and first and st["surah"] != 1 and [norm(t) for t in toks[:4]] == _BASMALA:
                    toks = toks[4:]
                if toks:
                    first = False
                st["cur"] += toks
    close_surah()
    return ay


def _merge_groups(toks: List[str], n: int) -> List[str]:
    """يدمج «يا/ها» مع الكلمة التالية بمقدار الفرق بين عدد كلمات ARQURAN وعدد كلمات QPC."""
    need = len(toks) - n
    out: List[str] = []
    i = 0
    while i < len(toks):
        if need > 0 and toks[i] in _JOIN_WITH_NEXT and i + 1 < len(toks):
            out.append(toks[i] + toks[i + 1])
            i += 2
            need -= 1
        else:
            out.append(toks[i])
            i += 1
    return out


def _merge_query(toks: List[str]) -> List[str]:
    out: List[str] = []
    i = 0
    while i < len(toks):
        if toks[i] in _JOIN_WITH_NEXT and i + 1 < len(toks):
            out.append(toks[i] + toks[i + 1])
            i += 2
        else:
            out.append(toks[i])
            i += 1
    return out


# ------------------------------------------------------------------ الفهرس الرئيسي
class QCF2:
    def __init__(self, qpc_path: str, arquran_path: str, fonts_dir: str):
        self.fonts_dir = fonts_dir
        d = json.load(open(qpc_path, encoding="utf-8"))
        items = sorted(d.values(), key=lambda x: x["id"])
        # الصفحة: يزيد الرقم كلما نزل كود الجلايف عن السابق (كل صفحة تبدأ من U+FC41)
        page, prev = 1, 0
        by_ayah: Dict[Tuple[int, int], List[Tuple[str, int]]] = defaultdict(list)
        for it in items:
            cp = ord(it["text"][0])
            if prev and cp < prev:
                page += 1
            prev = cp
            by_ayah[(int(it["surah"]), int(it["ayah"]))].append((it["text"], page))
        self.pages = page
        self.glyphs: Dict[Tuple[int, int], List[Tuple[str, int]]] = {}   # كلمات الآية (بدون علامة النهاية)
        self.marker: Dict[Tuple[int, int], Tuple[str, int]] = {}         # علامة نهاية الآية
        n_ayat: Dict[int, int] = defaultdict(int)
        for k, v in by_ayah.items():
            self.glyphs[k] = v[:-1]
            self.marker[k] = v[-1]
            n_ayat[k[0]] = max(n_ayat[k[0]], k[1])
        counts = {k: len(v) for k, v in self.glyphs.items()}
        ar = _parse_arquran(arquran_path, counts, n_ayat)

        # تسطيح: كل كلمة QPC لها مفتاح تطبيع (نربط كلمات ARQURAN بها مع دمج "يا" بما بعدها)
        self.flat: List[Tuple[int, int, int]] = []     # (سورة, آية, فهرس كلمة QPC)
        self.keys: List[str] = []
        self.aligned_ayat = 0
        self.fallback_ayat = 0
        for k in sorted(self.glyphs):
            n = len(self.glyphs[k])
            toks = [norm(t) for t in ar.get(k, [])]
            toks = [t for t in toks if t]
            groups = _merge_groups(toks, n)
            if len(groups) == n:
                self.aligned_ayat += 1
            else:
                self.fallback_ayat += 1
                # عدم تطابق: نوزّع نسبيًا حتى لا ينهار الفهرس (المطابقة تتحمل فروقًا صغيرة)
                if groups:
                    groups = [groups[min(len(groups) - 1, int(j * len(groups) / n))] for j in range(n)]
                else:
                    groups = [""] * n
            for wi in range(n):
                self.flat.append((k[0], k[1], wi))
                self.keys.append(groups[wi])
        # فهرس الكلمة -> مواضعها
        self.pos: Dict[str, List[int]] = defaultdict(list)
        for i, key in enumerate(self.keys):
            self.pos[key].append(i)
        self.ayah_last: Dict[Tuple[int, int], int] = {}     # فهرس آخر كلمة في كل آية داخل flat
        for i, (s, a, wi) in enumerate(self.flat):
            if wi == len(self.glyphs[(s, a)]) - 1:
                self.ayah_last[(s, a)] = i

    # ---------------- المطابقة
    def _match_at(self, toks: List[str], i: int) -> int:
        """عدد الكلمات المتطابقة بدءًا من الموضع i في flat (مع تسامح بكلمة واحدة مختلفة)."""
        n, miss = 0, 0
        for j, t in enumerate(toks):
            if i + j >= len(self.keys):
                break
            k = self.keys[i + j]
            if k == t or (k and t and (k.startswith(t) or t.startswith(k)) and min(len(k), len(t)) >= 3):
                n += 1
            else:
                miss += 1
                if miss > 1 or j < 2:
                    break
                n += 1
        return n

    def _locate_toks(self, toks: List[str], hint: int) -> Optional[Tuple[int, int]]:
        for first in (toks[0], toks[0][:3]):
            cands = self.pos.get(first, []) if first == toks[0] else \
                [i for k, lst in self.pos.items() if k.startswith(first) for i in lst]
            if not cands:
                continue
            scored = []
            for c in sorted(cands):
                m = self._match_at(toks, c)
                if m >= max(1, int(len(toks) * 0.85)):
                    scored.append((c, m))
            if scored:
                full = [s for s in scored if s[1] >= len(toks)] or scored
                after = [s for s in full if s[0] >= hint]
                c, m = (after[0] if after else full[0])
                return (c, c + m)
        return None

    def locate(self, text: str, hint: int = 0) -> Optional[Tuple[int, int]]:
        """يرجع (بداية, نهاية) فهارس flat لنص مقطع، أو None لو لم يُطابق (نص معدّل/غير قرآني)."""
        toks = [norm(t) for t in re.split(r"\s+", text) if norm(t)]
        if not toks:
            return None
        merged = _merge_query(toks)
        for variant in ([merged, toks] if merged != toks else [toks]):
            loc = self._locate_toks(variant, hint)
            if loc:
                return loc
        return None

    def resolve(self, text: str, hint: int = 0, with_marker: bool = True):
        toks = [norm(t) for t in re.split(r"\s+", text) if norm(t)]
        if toks == _BASMALA:    # البسملة المستقلة (قبل السور) = كلمات الآية 1:1 بخط الصفحة 1، بلا علامة آية
            g = self.glyphs[(1, 1)]
            return [{"p": p, "g": gl} for gl, p in g[:4]], hint
        loc = self.locate(text, hint)
        if not loc:
            return None, hint
        a, b = loc
        words = []
        for i in range(a, b):
            s, ay, wi = self.flat[i]
            g, p = self.glyphs[(s, ay)][wi]
            words.append({"p": p, "g": g})
            if with_marker and self.ayah_last.get((s, ay)) == i:
                mg, mp = self.marker[(s, ay)]
                words.append({"p": mp, "g": mg, "m": 1})
        return words, b

    def resolve_sequence(self, texts: List[str], with_marker: bool = True):
        """نصوص المقاطع بالترتيب؛ كل مقطع يبحث بعد نهاية السابق (يحل التكرارات مثل «فبأي آلاء ربكما»)."""
        out, hint = [], 0
        for t in texts:
            words, nh = self.resolve(str(t), hint, with_marker)
            out.append(words)
            if words:
                hint = nh
        return out

    # ---------------- الخطوط
    def font_path(self, page: int) -> Optional[str]:
        if not 1 <= int(page) <= self.pages:
            return None
        for pat in (f"p{page}.ttf", f"p{page:03d}.ttf", f"QCF2{page:03d}.ttf", f"QCF2_{page:03d}.ttf", f"qcf2_p{page:03d}.ttf"):
            p = os.path.join(self.fonts_dir, pat)
            if os.path.isfile(p):
                return p
        return None

    def fonts_ready(self) -> int:
        return sum(1 for p in range(1, self.pages + 1) if self.font_path(p))


# ------------------------------------------------------------------ التحميل الكسول
_lock = threading.Lock()
_inst: Optional[QCF2] = None
_err: Optional[str] = None


def _find(names: List[str], dirs: List[str]) -> Optional[str]:
    for d in dirs:
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    return None


def qcf2_fonts_dir() -> str:
    cands = [os.getenv("QCF2_FONTS_DIR", "").strip(), os.path.join(APP_DIR, "qcf2"), "/app/qcf2", os.path.join(os.getcwd(), "qcf2")]
    for c in cands:
        if c and os.path.isdir(c) and glob.glob(os.path.join(c, "*.ttf")):
            return c
    return next((c for c in cands if c), os.path.join(APP_DIR, "qcf2"))


def ensure_qpc_json() -> Optional[str]:
    dirs = [APP_DIR, os.getcwd(), "/app"]
    p = _find(["qpc-v2.json"], dirs)
    if p:
        return p
    z = _find(["qpc-v2_json.zip"], dirs)
    if z:
        with zipfile.ZipFile(z) as zf:
            name = next((n for n in zf.namelist() if n.endswith("qpc-v2.json")), None)
            if name:
                out = os.path.join(os.path.dirname(z), "qpc-v2.json")
                with open(out, "wb") as f:
                    f.write(zf.read(name))
                return out
    return None


def get_qcf2() -> Optional[QCF2]:
    """يرجع الفهرس أو None إن لم تتوفر ملفات البيانات (والسبب في last_error())."""
    global _inst, _err
    if _inst is not None:
        return _inst
    with _lock:
        if _inst is not None:
            return _inst
        try:
            qpc = ensure_qpc_json()
            ar = _find(["ARQURAN.TXT"], [APP_DIR, os.getcwd(), "/app"])
            if not qpc:
                raise FileNotFoundError("qpc-v2.json غير موجود بجوار main.py")
            if not ar:
                raise FileNotFoundError("ARQURAN.TXT غير موجود بجوار main.py")
            _inst = QCF2(qpc, ar, qcf2_fonts_dir())
            _err = None
            print(f"[QCF2] جاهز: {_inst.pages} صفحة، خطوط متاحة {_inst.fonts_ready()}، "
                  f"آيات متطابقة {_inst.aligned_ayat}/{_inst.aligned_ayat + _inst.fallback_ayat}")
        except Exception as exc:    # لا نكسر التطبيق إن غابت الملفات
            _err = f"{type(exc).__name__}: {exc}"
            print("[QCF2] تعذر التحميل:", _err)
    return _inst


def last_error() -> Optional[str]:
    return _err


# ------------------------------------------------------------------ رسم PIL (احتياطي)
def create_qcf2_image(words, output_path, width, height, font_size, outline_size, text_hex, outline_hex,
                      x_ratio, y_ratio, glow_size=0, glow_hex="#FFFFFF"):
    """يرسم كلمات QCF2 (كل كلمة بخط صفحتها) في صورة شفافة، من اليمين لليسار مع التفاف الأسطر."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    q = get_qcf2()
    if q is None:
        raise RuntimeError("QCF2 غير متاح: " + str(last_error()))
    fonts: Dict[int, "ImageFont.FreeTypeFont"] = {}

    def fnt(p):
        if p not in fonts:
            path = q.font_path(p)
            if not path:
                raise FileNotFoundError(f"خط الصفحة {p} غير موجود في {q.fonts_dir}")
            fonts[p] = ImageFont.truetype(path, int(font_size), layout_engine=ImageFont.Layout.BASIC)
        return fonts[p]

    space = int(font_size * 0.28)
    max_w = int(width * 0.94)
    ws = [(w, fnt(w["p"]).getlength(w["g"])) for w in words]
    lines, cur, cur_w = [], [], 0.0
    for w, wl in ws:
        add = wl if not cur else wl + space
        if cur and cur_w + add > max_w:
            lines.append((cur, cur_w))
            cur, cur_w = [(w, wl)], wl
        else:
            cur.append((w, wl))
            cur_w += add
    if cur:
        lines.append((cur, cur_w))
    lh = int(font_size * 1.5)
    cx, cy = x_ratio * width, y_ratio * height
    top = cy - lh * len(lines) / 2 + lh / 2
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    def paint(draw, fill, stroke=0, ofs=(0, 0)):
        for li, (ln, lw) in enumerate(lines):
            right = cx + lw / 2
            y = top + li * lh
            for w, wl in ln:                       # الكلمة الأولى عند اليمين
                draw.text((right - wl / 2 + ofs[0], y + ofs[1]), w["g"], font=fnt(w["p"]), fill=fill,
                          anchor="mm", stroke_width=stroke)
                right -= wl + space

    glow_size = int(glow_size or 0)
    if glow_size > 0:
        mask = Image.new("L", (width, height), 0)
        paint(ImageDraw.Draw(mask), 255, stroke=max(0, int(outline_size)))
        box = mask.getbbox()
        if box:
            sigma = max(0.5, glow_size / 2.0)
            pad = int(sigma * 3) + 2
            l, t = max(0, box[0] - pad), max(0, box[1] - pad)
            r, b = min(width, box[2] + pad), min(height, box[3] + pad)
            bl = mask.crop((l, t, r, b)).filter(ImageFilter.GaussianBlur(sigma))
            bl = bl.point(lambda v: int(255 * (1 - (1 - v / 255.0) ** 2)))
            rgb = tuple(int(glow_hex[i:i + 2], 16) for i in (1, 3, 5))
            tile = Image.new("RGBA", bl.size, rgb + (0,))
            tile.putalpha(bl)
            img.paste(tile, (l, t))
    d = ImageDraw.Draw(img)
    if outline_size > 0:
        paint(d, outline_hex, stroke=int(outline_size))
    paint(d, text_hex)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    img.save(output_path)

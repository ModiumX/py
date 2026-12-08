"""AI Quran Director: بحث ذكي بالمعنى والمفاهيم داخل الآيات المثبتة، قص، ومراجعة."""
import asyncio, json, os, re, shutil, subprocess, uuid, zipfile
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import transcript_filter as tf


def norm_words(text):
    return [n for n in (tf.normalize_arabic(w) for w in str(text or "").split()) if n]


def _clean_surah_name(name):
    s = str(name or "").strip()
    s = re.sub(r"^\s*\d+\s*[-–—.]\s*", "", s)
    s = re.sub(r"^\s*سورة\s+", "", s)
    return s.strip()


class QuranReferenceEngine:
    """النص المرجعي فوق نفس بنية transcript_filter.load_surahs."""
    def __init__(self, surahs):
        self.by_order = {s["order"]: s for s in surahs}
        self.by_name = {s["name"]: s for s in surahs}
        self.by_norm = {tf.normalize_arabic(s["name"]): s for s in surahs}
        self.spans = {}
        for s in surahs:
            for j, a in enumerate(s["ayahs"]):
                if a is not None:
                    lo, _ = self.spans.get((s["order"], a), (j, j))
                    self.spans[(s["order"], a)] = (lo, j)

    def surah_by_name(self, name):
        if name is None:
            return None
        if isinstance(name, int) or (isinstance(name, str) and name.strip().isdigit()):
            return self.by_order.get(int(str(name).strip()))
        raw = str(name).strip()
        if raw in self.by_name:
            return self.by_name[raw]
        cleaned = _clean_surah_name(raw)
        if cleaned in self.by_name:
            return self.by_name[cleaned]
        return self.by_norm.get(tf.normalize_arabic(cleaned))

    def surah_name(self, order):
        return self.by_order[order]["name"]

    def ayah_span(self, order, ayah):
        return self.spans.get((order, ayah))

    def iter_ayahs(self):
        return iter(self.spans)

    def ayah_norm_words(self, order, ayah):
        span = self.ayah_span(order, ayah)
        return self.by_order[order]["normalized"][span[0]:span[1] + 1] if span else []

    def ayah_text(self, order, ayah, with_marks=False):
        span, s, out = self.ayah_span(order, ayah), self.by_order[order], []
        for j in range(span[0], span[1] + 1) if span else []:
            out.append(s["original"][j])
            if with_marks and s["marks"][j]:
                out.append(s["marks"][j])
        return " ".join(out)

    def find_in_ayah(self, order, ayah, words):
        span, n = self.ayah_span(order, ayah), len(words)
        if span and n:
            ref = self.by_order[order]["normalized"]
            for j in range(span[0], span[1] - n + 2):
                if ref[j:j + n] == words:
                    return j, j + n - 1
        return None


MODEL_NAME = os.getenv("AI_EMBED_MODEL", "intfloat/multilingual-e5-small")
AI_ENABLE_EMBED = os.getenv("AI_ENABLE_EMBED", "0") == "1"
_model, _vectors = None, {}


class Search(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    count: int = Field(5, ge=1, le=20)
    min_s: float = Field(0, ge=0)
    max_s: float = Field(90, gt=0)
    pad: float = Field(0.25, ge=0, le=3)


class Clip(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)


FILLER = set(norm_words(
    "طلع طلعلي طلعهم هات هاتلي هاتهم عايز عايزه عايزها عاوز عاوزه اريد ابحث دور لي ليا "
    "في فى المقطع الصوتي الصوطي المقط التسجيل دا ده دي عن على ايات آيات الايات الآيات "
    "اية آية اللي الي بتتكلم بيتكلم قص قصه قصها قصهم قصلي وقص وقصه وقصها وقصهم "
    "من كام لكام لحد الى إلى و يا ريت لو سمحت عرفني يعرفني قولي وقولي قول لي ايه إيه"
))
CUT = set(norm_words("قص قصه قصها قصهم قصلي وقص وقصه وقصها وقصهم اقطع اقطعهم"))


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=300)
    count: int = Field(8, ge=1, le=20)
    max_s: float = Field(600, gt=0)


class Clips(BaseModel):
    clips: list[Clip] = Field(min_length=1, max_length=20)


# قاموس مفاهيم ومرادفات قرآنية للبحث بالمعنى بسرعة فائقة وبدون استهلاك رام
_CONCEPTS_RAW = {
    "عذاب": "عذاب يعذب معذبين جهنم نار سعير جحيم حميم عقاب اليم شديد مهين خزي سقر لظى حطمه غساق زقوم ضريع سلاسل اغلال",
    "رحمه": "رحمه رحيم رحمن يرحم رحمنا غفور مغفره يغفر عفو يعفو تواب لطيف رؤوف ودود بر كريم حنان",
    "جنه": "جنه جنات نعيم فردوس عدن انهار خلد خالدين سندس استبرق حور كوثر طوبى مأوى قرار متكئين ايكه قطوفها",
    "دعاء": "ربنا رب اغفر ارحم اهدنا اتنا ادعوني ادعو دعاء تضرع استجب نسالك توفنا اعف انصرنا ارزقنا",
    "صبر": "صبر صابرين اصبر تصبر صبرا صبار احتسب عزم ثبات",
    "توبه": "توب تاب تواب توبه يتوب اناب منيب استغفر غفران",
    "تقوى": "تقوى متقين اتقوا يتق يتقون اتق خاف خشيه",
    "رزق": "رزق يرزق رزقنا رازقين فضل يبسط يقدر خزائن نعمه انعام",
    "قيامه": "قيامه ساعه بعث نشور حساب ميزان صراط نفخ صور حشر طامه صاخه قارعه زلزله",
    "شكر": "شكر شاكرين شكور تشكرون حمد حامدين نعمه الاء",
    "خوف": "خوف خائفين يخافون خشيه يخشى وجل رهب تقاه",
    "صلاه": "صلاه صلوات صلوا مصلين اقم ركوع سجود ساجدين قانتين",
    "قران": "قران كتاب ايات تنزيل ذكر فرقان هدى بينات موعظه شفاء",
    "ظلم": "ظلم ظالمين يظلمون طغيان عدوان بغى فاسقين مجرمين",
    "نصر": "نصر ينصر نصرنا فتح عزيز غالب جند مؤيد",
}


def stem(w):
    w = tf.normalize_arabic(w)
    for p in ("وال", "بال", "فال", "كال", "لل", "ال", "و", "ف", "ب", "ل"):
        if w.startswith(p) and len(w) - len(p) > 2:
            w = w[len(p):]
            break
    for s in ("ون", "ين", "ات", "ان", "هم", "هن", "كم", "نا", "ها", "يه", "ه", "ا"):
        if w.endswith(s) and len(w) - len(s) > 2:
            w = w[:-len(s)]
            break
    return w


_CONCEPT_STEMS = {
    stem(k): {stem(w) for w in norm_words(v)} | {stem(k)}
    for k, v in _CONCEPTS_RAW.items()
}


def expand_query_stems(query):
    """توسيع الاستعلام بجذور الكلمات والمفاهيم القرآنية القريبة."""
    base = {stem(w) for w in norm_words(query)}
    expanded = set(base)
    for s in base:
        if s in _CONCEPT_STEMS:
            expanded |= _CONCEPT_STEMS[s]
        else:
            for ck, cvals in _CONCEPT_STEMS.items():
                if s in cvals:
                    expanded |= cvals
    return base, expanded


def parse(message, vocab):
    """فهم الأمر بقواعد بسيطة، مع تصحيح إبدال العامية (العزاب ← العذاب)."""
    words = norm_words(re.sub(r"[؟،,!?.:؛]", " ", message))
    topic = []
    for w in (w for w in words if w not in FILLER and w not in CUT):
        if stem(w) not in vocab:
            for a, b in (("ز", "ذ"), ("ز", "ظ"), ("ت", "ث"), ("د", "ذ"), ("د", "ض")):
                if stem(w.replace(a, b)) in vocab:
                    w = w.replace(a, b)
                    break
        topic.append(w)
    return " ".join(topic), any(w in CUT for w in words)


def merge(results):
    """دمج الآيات المتتالية في مقطع واحد."""
    out = []
    for r in sorted(results, key=lambda r: r["start"]):
        p = out[-1] if out else None
        if (p and p.get("surah") and p["surah"] == r.get("surah")
                and isinstance(p.get("ayah_to"), int) and isinstance(r.get("ayah"), int)
                and r["ayah"] == p["ayah_to"] + 1 and r["start"] - p["end"] < 3):
            p.update(
                end=r["end"], ayah_to=r["ayah"],
                text=p["text"] + " ۝ " + r["text"],
                score=max(p["score"], r["score"]),
                coverage=min(p["coverage"], r["coverage"]),
                warnings=p["warnings"] + r["warnings"],
            )
        else:
            out.append(dict(r, ayah_to=r.get("ayah", 0)))
    return out


def _enough_ram_for_embed():
    if not AI_ENABLE_EMBED:
        return False
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return kb >= 1100 * 1024
    except OSError:
        pass
    return False


def encode(texts):
    global _model
    if not _enough_ram_for_embed():
        raise ImportError("Embedding disabled or insufficient RAM")
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME, device="cpu")
    return _model.encode(texts, normalize_embeddings=True)


def occurrences(segs, ref):
    """كل مرور متصل على آية، مع الكلمات المثبتة فعلًا (مع مسار احتياطي للنصوص غير الموسومة)."""
    out = []
    for idx, s in enumerate(segs):
        try:
            st_t = float(s.get("start", 0))
            en_t = float(s.get("end") if s.get("end") is not None else st_t + 2.0)
        except (TypeError, ValueError):
            continue
        if en_t <= st_t:
            continue

        su = ref.surah_by_name(s.get("surah"))
        ayah_val = s.get("ayah")
        if not su or ayah_val is None:
            w = norm_words(s.get("text", ""))
            if w:
                out.append({
                    "o": None, "a": None, "raw_idx": idx,
                    "raw_text": str(s.get("text", "")),
                    "start": st_t, "end": en_t, "coverage": 1.0,
                })
            else:
                out.append(None)
            continue

        try:
            o, a = su["order"], int(ayah_val)
        except (TypeError, ValueError):
            out.append(None)
            continue

        span = ref.ayah_span(o, a)
        if not span:
            out.append(None)
            continue

        last = out[-1] if out else None
        if not last or (last["o"], last["a"]) != (o, a):
            last = {"o": o, "a": a, "start": st_t, "end": en_t, "seen": set()}
            out.append(last)
        last["end"] = max(last["end"], en_t)

        w = norm_words(s.get("text", ""))
        hit = ref.find_in_ayah(o, a, w)
        if hit:
            last["seen"].update(range(hit[0], hit[1] + 1))
        elif w:
            ayah_w = ref.ayah_norm_words(o, a)
            lo = span[0]
            w_set = set(w)
            for j, aw in enumerate(ayah_w):
                if aw in w_set:
                    last["seen"].add(lo + j)

    res = []
    for x in filter(None, out):
        if x["o"] is None:
            res.append(x)
            continue
        lo, hi = ref.ayah_span(x["o"], x["a"])
        x["coverage"] = len(x["seen"]) / max(1, (hi - lo + 1))
        if x["coverage"] > 0:
            res.append(x)
    return res


def scores(query, occ, ref):
    keys = []
    text_map = {}
    for x in occ:
        if x["o"] is not None:
            k = (x["o"], x["a"])
            if k not in text_map:
                text_map[k] = " ".join(ref.ayah_norm_words(*k))
                keys.append(k)
        else:
            k = ("raw", x["raw_idx"])
            if k not in text_map:
                text_map[k] = " ".join(norm_words(x["raw_text"]))
                keys.append(k)

    try:
        new_quran = [k for k in keys if isinstance(k[0], int) and k not in _vectors]
        if new_quran:
            _vectors.update(zip(new_quran, encode(["passage: " + text_map[k] for k in new_quran])))
        raw_keys = [k for k in keys if not isinstance(k[0], int)]
        raw_vecs = dict(zip(raw_keys, encode(["passage: " + text_map[k] for k in raw_keys]))) if raw_keys else {}
        q = encode(["query: " + query])[0]
        sim = {}
        for k in keys:
            vec = _vectors[k] if k in _vectors else raw_vecs[k]
            sim[k] = float(q @ vec)
        out = {}
        for k in keys:
            if isinstance(k[0], int):
                o, a = k
                near = [sim[(o, n)] for n in (a - 1, a + 1) if (o, n) in sim]
                out[k] = 0.85 * sim[k] + 0.15 * (sum(near) / len(near) if near else sim[k])
            else:
                out[k] = sim[k]
        return out, "semantic"
    except (ImportError, OSError, MemoryError):
        base_qw, exp_qw = expand_query_stems(query)
        out = {}
        for k in keys:
            doc_stems = {stem(w) for w in text_map[k].split()}
            exact_hits = len(base_qw & doc_stems)
            concept_hits = len(exp_qw & doc_stems)
            if concept_hits == 0:
                out[k] = 0.0
            else:
                # ترجيح المطابقة المباشرة مع دعم المرادفات والمفاهيم القرآنية
                out[k] = min(1.0, (exact_hits * 1.0 + (concept_hits - exact_hits) * 0.65) / max(len(base_qw), 1))
        return out, "smart"


def recommend(req, segs, ref):
    occ = occurrences(segs, ref)
    if not occ:
        return {"mode": None, "results": []}
    sc, mode = scores(req.query, occ, ref)
    res = []
    valid_bounds = [(float(s.get("start", 0)), float(s.get("end") if s.get("end") is not None else s.get("start", 0)))
                    for s in segs if s.get("start") is not None]
    for x in occ:
        k = (x["o"], x["a"]) if x["o"] is not None else ("raw", x["raw_idx"])
        score, dur = sc[k], x["end"] - x["start"]
        if score <= 0 or not req.min_s <= dur <= req.max_s:
            continue
        before = max([en for _, en in valid_bounds if en <= x["start"] + 0.01], default=0)
        after = min([st for st, _ in valid_bounds if st >= x["end"] - 0.01], default=x["end"] + req.pad)
        if x["o"] is not None:
            warn = [] if x["coverage"] == 1 else [f"المثبت من كلمات الآية {x['coverage']:.0%} فقط؛ راجعها سماعيًا"]
            surah_label = ref.surah_name(x["o"])
            ayah_num = x["a"]
            txt = ref.ayah_text(x["o"], x["a"], True)
        else:
            warn = ["مقطع غير موسوم بسورة/آية (بحث نصي مباشر)"]
            surah_label = "مقطع نصي"
            ayah_num = x["raw_idx"] + 1
            txt = x["raw_text"]
        res.append({
            "surah": surah_label, "ayah": ayah_num, "text": txt,
            "start": round(max(before, x["start"] - req.pad), 3),
            "end": round(min(after, x["end"] + req.pad), 3),
            "score": round(score, 3), "coverage": round(x["coverage"], 2), "warnings": warn,
        })
    res.sort(key=lambda r: (r["score"] * (0.7 + 0.3 * r["coverage"])), reverse=True)
    return {"mode": mode, "results": res[:req.count]}


def audit(segs, ref, duration):
    issues, prev_end = [], None

    def add(level, st_t, txt, msg):
        issues.append({"level": level, "start": st_t, "text": txt, "message": msg})

    for s in segs:
        try:
            st_t = float(s.get("start"))
        except (TypeError, ValueError):
            add("مؤكد", 0.0, str(s.get("text", "")), "توقيت بداية غير صالح")
            continue
        raw_end = s.get("end")
        try:
            en_t = float(raw_end) if raw_end is not None else None
        except (TypeError, ValueError):
            en_t = None

        su = ref.surah_by_name(s.get("surah"))
        ayah_val = s.get("ayah")
        if not su or ayah_val is None:
            add("محتمل", st_t, str(s.get("text", "")), "نص غير مرتبط بآية")
        else:
            try:
                a_num = int(ayah_val)
                if not ref.find_in_ayah(su["order"], a_num, norm_words(s.get("text", ""))):
                    add("مؤكد", st_t, str(s.get("text", "")),
                        "لا يطابق كلمات متتالية من الآية: " + ref.ayah_text(su["order"], a_num, True))
            except (TypeError, ValueError):
                add("محتمل", st_t, str(s.get("text", "")), "رقم آية غير صالح")

        if en_t is None or en_t <= st_t or (duration > 0 and en_t > duration + 0.1):
            add("مؤكد", st_t, str(s.get("text", "")), "توقيت غير صالح أو خارج الصوت")
        if prev_end is not None:
            d = st_t - prev_end
            if d < -0.05:
                add("مؤكد", st_t, str(s.get("text", "")), f"تداخل {-d:.2f} ث")
            elif d > 2:
                add("محتمل", st_t, str(s.get("text", "")), f"فجوة بلا نص {d:.2f} ث")
        if en_t is not None:
            prev_end = en_t
    return issues



def clean_segment_repeats(segs, ref):
    """دمج تكرارات القارئ المتتالية مع الحفاظ على التوقيت الدقيق للكلمات (word_starts)."""
    if not segs:
        return []

    def norm_list(words):
        return [tf.normalize_arabic(w) for w in words]

    def valid_ws(s, n_words):
        ws = s.get("word_starts")
        if isinstance(ws, list) and len(ws) == n_words:
            try:
                return [float(x) for x in ws]
            except (TypeError, ValueError):
                return None
        return None

    # 1) تنظيف التكرار المتلاصق داخل نفس المقطع إذا خالف نص الآية المرجعي
    pre = []
    for s in segs:
        s = dict(s)
        try:
            st_t = float(s.get("start", 0))
            en_t = float(s.get("end") if s.get("end") is not None else st_t + 1.0)
        except (TypeError, ValueError):
            continue
        if en_t <= st_t:
            continue
        s["start"], s["end"] = round(st_t, 3), round(en_t, 3)
        words = str(s.get("text", "")).split()
        ws = valid_ws(s, len(words))
        su = ref.surah_by_name(s.get("surah"))
        if su and s.get("ayah") is not None and len(words) > 1:
            try:
                a_num = int(s["ayah"])
                nw = norm_list(words)
                if not ref.find_in_ayah(su["order"], a_num, nw):
                    # إزالة التكرار المتتالي لكلمة أو كلمتين إذا كان ذلك يطابق الآية
                    dedup_w, dedup_ws = [], []
                    i = 0
                    while i < len(words):
                        if dedup_w and tf.normalize_arabic(words[i]) == tf.normalize_arabic(dedup_w[-1]):
                            i += 1
                            continue
                        dedup_w.append(words[i])
                        if ws:
                            dedup_ws.append(ws[i])
                        i += 1
                    if len(dedup_w) < len(words) and ref.find_in_ayah(su["order"], a_num, norm_list(dedup_w)):
                        s["text"] = " ".join(dedup_w)
                        if ws:
                            s["word_starts"] = [round(x, 3) for x in dedup_ws]
            except (TypeError, ValueError):
                pass
        pre.append(s)

    # 2) دمج المقاطع المتتالية المكررة (نفس النص / بداية ناقصة / نهاية مكررة / تداخل جزئي)
    out = []
    for cur in pre:
        if not out:
            out.append(cur)
            continue
        prev = out[-1]
        gap = cur["start"] - prev["end"]
        if gap > 3.5:
            out.append(cur)
            continue

        pw_raw = str(prev.get("text", "")).split()
        cw_raw = str(cur.get("text", "")).split()
        pw = norm_list(pw_raw)
        cw = norm_list(cw_raw)
        pws = valid_ws(prev, len(pw_raw))
        cws = valid_ws(cur, len(cw_raw))

        is_same = bool(pw) and pw == cw
        is_prefix = bool(pw) and len(cw) >= len(pw) and cw[:len(pw)] == pw
        is_suffix = bool(cw) and len(pw) >= len(cw) and pw[len(pw) - len(cw):] == cw

        overlap_k = 0
        if not (is_same or is_prefix or is_suffix) and pw and cw:
            max_k = min(len(pw), len(cw))
            for k in range(max_k, 0, -1):
                if pw[-k:] == cw[:k]:
                    overlap_k = k
                    break

        if is_same:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            if cws:
                cws_fixed = list(cws)
                cws_fixed[0] = prev["start"]
                prev["word_starts"] = [round(x, 3) for x in cws_fixed]
            elif pws:
                prev["word_starts"] = [round(x, 3) for x in pws]
        elif is_prefix:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            prev["text"] = cur["text"]
            if cws:
                cws_fixed = list(cws)
                cws_fixed[0] = prev["start"]
                prev["word_starts"] = [round(x, 3) for x in cws_fixed]
            else:
                prev.pop("word_starts", None)
        elif is_suffix:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            if pws:
                prev["word_starts"] = [round(x, 3) for x in pws]
            else:
                prev.pop("word_starts", None)
        elif overlap_k > 0:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            merged_words = pw_raw + cw_raw[overlap_k:]
            prev["text"] = " ".join(merged_words)
            if pws and cws:
                prev["word_starts"] = [round(x, 3) for x in (pws + cws[overlap_k:])]
            else:
                prev.pop("word_starts", None)
        else:
            out.append(cur)

    # 3) ضمان عدم وجود تداخل زمني بين المقاطع المتتالية
    for i in range(len(out) - 1):
        if out[i]["end"] > out[i + 1]["start"]:
            mid = round((out[i]["end"] + out[i + 1]["start"]) / 2, 3)
            if mid > out[i]["start"] + 0.05 and out[i + 1]["end"] > mid + 0.05:
                out[i]["end"] = mid
                out[i + 1]["start"] = mid
                if "word_starts" in out[i + 1] and out[i + 1]["word_starts"]:
                    out[i + 1]["word_starts"][0] = mid
    return out



def _complete_phrase_bounds(j_lo, j_hi, ref_items):
    """إكمال العبارة (مثل الوضع الذكي): يكمل بداية/نهاية الآية أو حتى أقرب علامة وقف."""
    o, a = ref_items[j_lo]["o"], ref_items[j_lo]["a"]
    ayah_lo = j_lo
    while ayah_lo > 0 and (ref_items[ayah_lo - 1]["o"], ref_items[ayah_lo - 1]["a"]) == (o, a):
        ayah_lo -= 1
    ayah_hi = j_hi
    while ayah_hi + 1 < len(ref_items) and (ref_items[ayah_hi + 1]["o"], ref_items[ayah_hi + 1]["a"]) == (o, a):
        ayah_hi += 1

    if j_lo - ayah_lo <= 2:
        j_lo = ayah_lo
    if ayah_hi - j_hi <= 2:
        j_hi = ayah_hi
    else:
        for k in range(j_hi, min(ayah_hi + 1, j_hi + 3)):
            if ref_items[k]["mark"]:
                j_hi = k
                break
    return j_lo, j_hi


def complete_segments_from_ref(segs, ref):
    """إكمال العبارات الناقصة في المقاطع الحالية بسرعة فائقة وبدون تشغيل Whisper."""
    out = []
    for s in segs:
        s = dict(s)
        su = ref.surah_by_name(s.get("surah"))
        if not su or s.get("ayah") is None:
            out.append(s)
            continue
        try:
            o, a = su["order"], int(s["ayah"])
        except (TypeError, ValueError):
            out.append(s)
            continue
        span = ref.ayah_span(o, a)
        w = norm_words(s.get("text", ""))
        hit = ref.find_in_ayah(o, a, w) if span and w else None
        if not hit:
            out.append(s)
            continue
        s_obj = ref.by_order[o]
        lo, hi = span
        j_lo, j_hi = hit
        if j_lo - lo <= 2:
            j_lo = lo
        if hi - j_hi <= 2:
            j_hi = hi
        else:
            for k in range(j_hi, min(hi + 1, j_hi + 3)):
                if s_obj["marks"][k]:
                    j_hi = k
                    break
        if (j_lo, j_hi) != hit:
            words_txt = [s_obj["original"][k] for k in range(j_lo, j_hi + 1)]
            mk = s_obj["marks"][j_hi]
            if mk and " " not in str(mk).strip():
                words_txt[-1] = words_txt[-1] + mk.strip()
            s["text"] = " ".join(words_txt)
            st_t = float(s.get("start", 0))
            en_t = float(s.get("end") if s.get("end") is not None else st_t + 1.0)
            n_w = len(words_txt)
            dur = max(0.1, en_t - st_t)
            s["word_starts"] = [round(st_t + dur * i / max(1, n_w), 3) for i in range(n_w)]
        out.append(s)
    return out


def sync_repeats_with_asr(segs, asr_words, ref):
    """إعادة مزامنة المقاطع مع كلمات التفريغ (asr_words) مع إكمال العبارات وتتبع كل تكرار."""
    if not asr_words:
        return None
    ayah_keys = []
    for s in segs:
        su = ref.surah_by_name(s.get("surah"))
        if su and s.get("ayah") is not None:
            try:
                k = (su["order"], int(s["ayah"]))
                if k not in ayah_keys and ref.ayah_span(*k):
                    ayah_keys.append(k)
            except (TypeError, ValueError):
                pass
    if not ayah_keys:
        return None

    ref_items = []
    for o, a in ayah_keys:
        lo, hi = ref.ayah_span(o, a)
        s_obj = ref.by_order[o]
        for j in range(lo, hi + 1):
            ref_items.append({
                "o": o, "a": a, "surah": s_obj["name"],
                "norm": s_obj["normalized"][j],
                "orig": s_obj["original"][j],
                "mark": s_obj["marks"][j] or "",
            })
    if not ref_items:
        return None

    aligned = []
    cur_idx = 0
    n_ref = len(ref_items)

    def sim(w1, w2):
        if not w1 or not w2:
            return 0.0
        if w1 == w2:
            return 1.0
        if w1 in w2 or w2 in w1:
            return 0.8
        s1, s2 = set(w1), set(w2)
        return len(s1 & s2) / max(len(s1), len(s2), 1) * 0.6

    for aw in asr_words:
        w_txt = str(aw.get("word") or aw.get("text") or "").strip()
        nw = tf.normalize_arabic(w_txt)
        if not nw:
            continue
        try:
            st_t = float(aw["start"])
            en_t = float(aw.get("end", st_t + 0.3))
        except (TypeError, ValueError, KeyError):
            continue
        if en_t <= st_t:
            en_t = st_t + 0.2

        best_j, best_sc = None, 0.0
        for j in range(cur_idx, min(n_ref, cur_idx + 8)):
            sc = sim(nw, ref_items[j]["norm"])
            if sc > best_sc:
                best_sc, best_j = sc, j

        if best_sc < 0.75:
            back_j, back_sc = None, 0.0
            for j in range(0, cur_idx):
                sc = sim(nw, ref_items[j]["norm"])
                if sc > back_sc:
                    back_sc, back_j = sc, j
            if back_sc >= 0.8 and (best_j is None or back_sc > best_sc + 0.1):
                best_j, best_sc = back_j, back_sc

        if best_j is not None and best_sc >= 0.55:
            aligned.append({"j": best_j, "start": st_t, "end": en_t})
            cur_idx = best_j + 1

    if not aligned:
        return None

    # تقسيم فقط عند الرجوع للخلف (تكرار فعلي) أو تغيير الآية أو توقف طويل > 5 ثوانٍ
    passes = []
    cur_pass = [aligned[0]]
    for item in aligned[1:]:
        prev = cur_pass[-1]
        is_repeat_jump = item["j"] <= prev["j"]
        same_ayah = (ref_items[item["j"]]["o"], ref_items[item["j"]]["a"]) == (ref_items[prev["j"]]["o"], ref_items[prev["j"]]["a"])
        big_gap = item["start"] - prev["end"] > 5.0
        if is_repeat_jump or not same_ayah or big_gap:
            passes.append(cur_pass)
            cur_pass = [item]
        else:
            cur_pass.append(item)
    passes.append(cur_pass)

    orig_end_max = max((float(s.get("end") or 0) for s in segs), default=0.0)
    out = []
    for idx, p in enumerate(passes):
        j_lo, j_hi = _complete_phrase_bounds(p[0]["j"], p[-1]["j"], ref_items)
        # منع سقوط كلمات بين هذا المقطع والمقطع التالي (مثل: توبة [نصوحا] عسى)
        if idx + 1 < len(passes):
            next_lo = passes[idx + 1][0]["j"]
            if j_hi < next_lo <= j_hi + 5:
                j_hi = next_lo - 1
        else:
            # في المقطع الأخير: إذا تبقى <= 5 كلمات حتى نهاية آخر آية، أكملها ولا تقصها
            if len(ref_items) - 1 - j_hi <= 5:
                j_hi = len(ref_items) - 1

        if j_hi < j_lo:
            continue
        by_j = {}
        for x in p:
            if x["j"] not in by_j:
                by_j[x["j"]] = x["start"]

        pass_end = p[-1]["end"]
        if idx + 1 < len(passes):
            next_st = passes[idx + 1][0]["start"]
            if next_st > pass_end:
                pass_end = max(pass_end, next_st - 0.05)
        elif orig_end_max > pass_end and orig_end_max - pass_end <= 5.0:
            pass_end = orig_end_max

        words_txt = []
        word_starts = []
        last_t = p[0]["start"]
        for k in range(j_lo, j_hi + 1):
            ri = ref_items[k]
            words_txt.append(ri["orig"])
            t = by_j.get(k)
            if t is None:
                rem = max(1, (j_hi - k + 1))
                t = last_t + max(0.05, (pass_end - last_t) / (rem + 1))
            t = max(last_t, min(t, pass_end - 0.04))
            word_starts.append(round(t, 3))
            last_t = t
        if ref_items[j_hi]["mark"] and " " not in str(ref_items[j_hi]["mark"]).strip():
            words_txt[-1] = words_txt[-1] + ref_items[j_hi]["mark"].strip()
        out.append({
            "surah": ref_items[j_lo]["surah"],
            "ayah": ref_items[j_lo]["a"],
            "start": round(p[0]["start"], 3),
            "end": round(max(pass_end, last_t + 0.1), 3),
            "text": " ".join(words_txt),
            "word_starts": word_starts,
        })
    return out


def clean_segment_repeats(segs, ref):
    """دمج تكرارات القارئ المتتالية مع الحفاظ على التوقيت الدقيق للكلمات (word_starts)."""
    if not segs:
        return []

    def norm_list(words):
        return [tf.normalize_arabic(w) for w in words]

    def valid_ws(s, n_words):
        ws = s.get("word_starts")
        if isinstance(ws, list) and len(ws) == n_words:
            try:
                return [float(x) for x in ws]
            except (TypeError, ValueError):
                return None
        return None

    # 1) تنظيف التكرار المتلاصق داخل نفس المقطع إذا خالف نص الآية المرجعي
    pre = []
    for s in segs:
        s = dict(s)
        try:
            st_t = float(s.get("start", 0))
            en_t = float(s.get("end") if s.get("end") is not None else st_t + 1.0)
        except (TypeError, ValueError):
            continue
        if en_t <= st_t:
            continue
        s["start"], s["end"] = round(st_t, 3), round(en_t, 3)
        words = str(s.get("text", "")).split()
        ws = valid_ws(s, len(words))
        su = ref.surah_by_name(s.get("surah"))
        if su and s.get("ayah") is not None and len(words) > 1:
            try:
                a_num = int(s["ayah"])
                nw = norm_list(words)
                if not ref.find_in_ayah(su["order"], a_num, nw):
                    # إزالة التكرار المتتالي لكلمة أو كلمتين إذا كان ذلك يطابق الآية
                    dedup_w, dedup_ws = [], []
                    i = 0
                    while i < len(words):
                        if dedup_w and tf.normalize_arabic(words[i]) == tf.normalize_arabic(dedup_w[-1]):
                            i += 1
                            continue
                        dedup_w.append(words[i])
                        if ws:
                            dedup_ws.append(ws[i])
                        i += 1
                    if len(dedup_w) < len(words) and ref.find_in_ayah(su["order"], a_num, norm_list(dedup_w)):
                        s["text"] = " ".join(dedup_w)
                        if ws:
                            s["word_starts"] = [round(x, 3) for x in dedup_ws]
            except (TypeError, ValueError):
                pass
        pre.append(s)

    # 2) دمج المقاطع المتتالية المكررة (نفس النص / بداية ناقصة / نهاية مكررة / تداخل جزئي)
    out = []
    for cur in pre:
        if not out:
            out.append(cur)
            continue
        prev = out[-1]
        gap = cur["start"] - prev["end"]
        if gap > 3.5:
            out.append(cur)
            continue

        pw_raw = str(prev.get("text", "")).split()
        cw_raw = str(cur.get("text", "")).split()
        pw = norm_list(pw_raw)
        cw = norm_list(cw_raw)
        pws = valid_ws(prev, len(pw_raw))
        cws = valid_ws(cur, len(cw_raw))

        is_same = bool(pw) and pw == cw
        is_prefix = bool(pw) and len(cw) >= len(pw) and cw[:len(pw)] == pw
        is_suffix = bool(cw) and len(pw) >= len(cw) and pw[len(pw) - len(cw):] == cw

        overlap_k = 0
        if not (is_same or is_prefix or is_suffix) and pw and cw:
            max_k = min(len(pw), len(cw))
            for k in range(max_k, 0, -1):
                if pw[-k:] == cw[:k]:
                    overlap_k = k
                    break

        if is_same:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            if cws:
                cws_fixed = list(cws)
                cws_fixed[0] = prev["start"]
                prev["word_starts"] = [round(x, 3) for x in cws_fixed]
            elif pws:
                prev["word_starts"] = [round(x, 3) for x in pws]
        elif is_prefix:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            prev["text"] = cur["text"]
            if cws:
                cws_fixed = list(cws)
                cws_fixed[0] = prev["start"]
                prev["word_starts"] = [round(x, 3) for x in cws_fixed]
            else:
                prev.pop("word_starts", None)
        elif is_suffix:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            if pws:
                prev["word_starts"] = [round(x, 3) for x in pws]
            else:
                prev.pop("word_starts", None)
        elif overlap_k > 0:
            prev["end"] = round(max(prev["end"], cur["end"]), 3)
            merged_words = pw_raw + cw_raw[overlap_k:]
            prev["text"] = " ".join(merged_words)
            if pws and cws:
                prev["word_starts"] = [round(x, 3) for x in (pws + cws[overlap_k:])]
            else:
                prev.pop("word_starts", None)
        else:
            out.append(cur)

    # 3) ضمان عدم وجود تداخل زمني بين المقاطع المتتالية
    for i in range(len(out) - 1):
        if out[i]["end"] > out[i + 1]["start"]:
            mid = round((out[i]["end"] + out[i + 1]["start"]) / 2, 3)
            if mid > out[i]["start"] + 0.05 and out[i + 1]["end"] > mid + 0.05:
                out[i]["end"] = mid
                out[i + 1]["start"] = mid
                if "word_starts" in out[i + 1] and out[i + 1]["word_starts"]:
                    out[i + 1]["word_starts"][0] = mid
    return out



def sync_repeats_with_asr(segs, asr_words, ref):
    """إعادة مزامنة المقاطع مع كلمات التفريغ (asr_words) بحيث يتبع النص كل تكرار للقارئ بتوقيته الحقيقي."""
    if not asr_words:
        return None
    # جمع الآيات الموجودة في المقاطع الحالية بالترتيب
    ayah_keys = []
    for s in segs:
        su = ref.surah_by_name(s.get("surah"))
        if su and s.get("ayah") is not None:
            try:
                k = (su["order"], int(s["ayah"]))
                if k not in ayah_keys and ref.ayah_span(*k):
                    ayah_keys.append(k)
            except (TypeError, ValueError):
                pass
    if not ayah_keys:
        return None

    # بناء قائمة الكلمات المرجعية للآيات المستهدفة
    ref_items = []
    for o, a in ayah_keys:
        lo, hi = ref.ayah_span(o, a)
        s_obj = ref.by_order[o]
        for j in range(lo, hi + 1):
            w_disp = s_obj["original"][j]
            if s_obj["marks"][j]:
                w_disp = w_disp + " " + s_obj["marks"][j]
            ref_items.append({
                "o": o, "a": a, "surah": s_obj["name"],
                "norm": s_obj["normalized"][j],
                "orig": s_obj["original"][j],
                "mark": s_obj["marks"][j] or "",
            })
    if not ref_items:
        return None

    # مطابقة كل كلمة منطوقة في asr_words مع أقرب موضع متوقع أو بداية إعادة جديدة
    aligned = []
    cur_idx = 0
    n_ref = len(ref_items)

    def sim(w1, w2):
        if not w1 or not w2:
            return 0.0
        if w1 == w2:
            return 1.0
        if w1 in w2 or w2 in w1:
            return 0.8
        # تشابه الأحرف البسيط
        s1, s2 = set(w1), set(w2)
        return len(s1 & s2) / max(len(s1), len(s2), 1) * 0.6

    for aw in asr_words:
        w_txt = str(aw.get("word") or aw.get("text") or "").strip()
        nw = tf.normalize_arabic(w_txt)
        if not nw:
            continue
        try:
            st_t = float(aw["start"])
            en_t = float(aw.get("end", st_t + 0.3))
        except (TypeError, ValueError, KeyError):
            continue
        if en_t <= st_t:
            en_t = st_t + 0.2

        # 1) ابحث للأمام في نافذة قريبة (التقدم الطبيعي)
        best_j, best_sc = None, 0.0
        for j in range(cur_idx, min(n_ref, cur_idx + 6)):
            sc = sim(nw, ref_items[j]["norm"])
            if sc > best_sc:
                best_sc, best_j = sc, j

        # 2) إذا لم نجد تطابقًا جيدًا للأمام، ابحث عن رجوع للخلف (تكرار القارئ!)
        if best_sc < 0.75:
            back_j, back_sc = None, 0.0
            for j in range(0, cur_idx):
                sc = sim(nw, ref_items[j]["norm"])
                # نفضّل أقرب إعادة لنفس الآية أو بداية الآية
                if sc > back_sc:
                    back_sc, back_j = sc, j
            if back_sc >= 0.8 and (best_j is None or back_sc > best_sc + 0.1):
                best_j, best_sc = back_j, back_sc

        if best_j is not None and best_sc >= 0.55:
            aligned.append({"j": best_j, "start": st_t, "end": en_t})
            cur_idx = best_j + 1

    if not aligned:
        return None

    # تقسيم aligned إلى مقاطع عند كل رجوع للخلف (best_j <= prev_j) أو تغيير آية أو فجوة > 2 ث
    passes = []
    cur_pass = [aligned[0]]
    for item in aligned[1:]:
        prev = cur_pass[-1]
        is_repeat_jump = item["j"] <= prev["j"]
        same_ayah = (ref_items[item["j"]]["o"], ref_items[item["j"]]["a"]) == (ref_items[prev["j"]]["o"], ref_items[prev["j"]]["a"])
        big_gap = item["start"] - prev["end"] > 2.5
        if is_repeat_jump or not same_ayah or big_gap:
            passes.append(cur_pass)
            cur_pass = [item]
        else:
            cur_pass.append(item)
    passes.append(cur_pass)

    # تحويل كل pass إلى مقطع متكامل مع word_starts لكل كلمة في النطاق
    out = []
    for p in passes:
        j_lo = p[0]["j"]
        j_hi = p[-1]["j"]
        if j_hi < j_lo:
            continue
        by_j = {}
        for x in p:
            if x["j"] not in by_j:
                by_j[x["j"]] = x["start"]
        words_txt = []
        word_starts = []
        last_t = p[0]["start"]
        for k in range(j_lo, j_hi + 1):
            ri = ref_items[k]
            words_txt.append(ri["orig"])
            t = by_j.get(k)
            if t is None:
                t = last_t + 0.05
            t = max(last_t, t)
            word_starts.append(round(t, 3))
            last_t = t
        # إلحاق علامة الوقف في آخر الكلمة الأخيرة إن وجدت
        if ref_items[j_hi]["mark"] and " " not in str(ref_items[j_hi]["mark"]).strip():
            words_txt[-1] = words_txt[-1] + ref_items[j_hi]["mark"].strip()
        out.append({
            "surah": ref_items[j_lo]["surah"],
            "ayah": ref_items[j_lo]["a"],
            "start": round(p[0]["start"], 3),
            "end": round(max(p[-1]["end"], last_t + 0.1), 3),
            "text": " ".join(words_txt),
            "word_starts": word_starts,
        })
    return out



def verify_and_fix_segments(segs, ref, duration=0.0):
    """فحص وإصلاح أرقام السور/الآيات الخاطئة والكلام الناقص داخل المقاطع أو بينها."""
    issues = []
    fixed = []

    def _seg_ayah(seg_item):
        try:
            return int(seg_item.get("ayah"))
        except (TypeError, ValueError):
            return None

    def _build_repaired(base_seg, s_obj, a_num, j0, j1, st_t, en_t):
        words_txt = [s_obj["original"][k] for k in range(j0, j1 + 1)]
        mk = s_obj["marks"][j1]
        if mk and " " not in str(mk).strip():
            words_txt[-1] = words_txt[-1] + mk.strip()
        rep = dict(base_seg)
        rep["surah"] = s_obj["name"]
        rep["ayah"] = a_num
        rep["text"] = " ".join(words_txt)
        n_w = len(words_txt)
        dur = max(0.1, en_t - st_t)
        rep["word_starts"] = [round(st_t + dur * i / max(1, n_w), 3) for i in range(n_w)]
        return rep

    def best_ayah_match(w_list, hint_order=None, hint_ayah=None):
        if not w_list:
            return None
        w_set = set(w_list)
        cands = []
        if hint_order and hint_order in ref.by_order:
            if hint_ayah is not None:
                for da in range(-5, 6):
                    a2 = hint_ayah + da
                    if ref.ayah_span(hint_order, a2):
                        cands.append((hint_order, a2))
            for o, a in ref.iter_ayahs():
                if o == hint_order and (o, a) not in cands:
                    cands.append((o, a))
        else:
            cands = list(ref.iter_ayahs())

        best_k, best_sc = None, 0.0
        for o, a in cands:
            aw = ref.ayah_norm_words(o, a)
            if not aw:
                continue
            inter = len(w_set & set(aw))
            if inter == 0:
                continue
            sc = inter / max(len(w_set), 1)
            if ref.find_in_ayah(o, a, w_list):
                sc += 0.5
            if sc > best_sc:
                best_sc, best_k = sc, (o, a)
        return (best_k, best_sc) if best_k and best_sc >= 0.55 else None

    for idx, s in enumerate(segs):
        s_fix = dict(s)
        try:
            st_t = float(s.get("start", 0))
            en_t = float(s.get("end") if s.get("end") is not None else st_t + 1.0)
        except (TypeError, ValueError):
            st_t, en_t = 0.0, 1.0
        txt_str = str(s.get("text", "")).strip()
        w_list = norm_words(txt_str)

        su = ref.surah_by_name(s.get("surah"))
        a_num = _seg_ayah(s)

        cur_ok = bool(su and a_num is not None and w_list and ref.find_in_ayah(su["order"], a_num, w_list))
        if not cur_ok and w_list:
            m = best_ayah_match(w_list, su["order"] if su else None, a_num)
            if m:
                (bo, ba), sc = m
                b_surah = ref.surah_name(bo)
                if not su or su["order"] != bo or a_num != ba:
                    old_lbl = f"{s.get('surah') or 'غير محدد'} آية {a_num if a_num is not None else '?'}"
                    s_fix["surah"] = b_surah
                    s_fix["ayah"] = ba
                    su, a_num = ref.by_order[bo], ba
                    issues.append({
                        "type": "ayah_fix", "level": "مؤكد", "start": st_t, "seg_idx": idx,
                        "text": txt_str,
                        "message": f"رقم السورة/الآية غير مطابق ({old_lbl}) ← الصحيح: {b_surah} آية {ba}",
                        "fix_seg": dict(s_fix),
                    })

        if su and a_num is not None and w_list:
            span = ref.ayah_span(su["order"], a_num)
            hit = ref.find_in_ayah(su["order"], a_num, w_list)
            if span and hit:
                lo, hi = span
                j_lo, j_hi = hit
                s_obj = ref.by_order[su["order"]]

                prev_same_hit = None
                if idx > 0 and fixed[-1].get("surah") == su["name"] and _seg_ayah(fixed[-1]) == a_num:
                    prev_same_hit = ref.find_in_ayah(su["order"], a_num, norm_words(fixed[-1].get("text", "")))

                next_same_hit = None
                if idx + 1 < len(segs):
                    nsu = ref.surah_by_name(segs[idx + 1].get("surah"))
                    if nsu and nsu["order"] == su["order"] and _seg_ayah(segs[idx + 1]) == a_num:
                        next_same_hit = ref.find_in_ayah(su["order"], a_num, norm_words(segs[idx + 1].get("text", "")))

                miss_start = (j_lo > lo) and (prev_same_hit is None or prev_same_hit[1] + 1 < j_lo)
                gap_to_next = (next_same_hit[0] - j_hi - 1) if next_same_hit else (hi - j_hi)
                miss_end = (j_hi < hi) and (next_same_hit is None or gap_to_next > 0)

                if miss_start or miss_end:
                    missing_parts = []
                    new_lo, new_hi = j_lo, j_hi
                    if miss_start:
                        start_target = (prev_same_hit[1] + 1) if prev_same_hit else lo
                        if start_target < j_lo:
                            missing_parts.append("من البداية: " + " ".join(s_obj["original"][start_target:j_lo]))
                            new_lo = start_target
                    if miss_end:
                        end_target = (next_same_hit[0] - 1) if next_same_hit else hi
                        if end_target > j_hi:
                            missing_parts.append("كلمات ناقصة: " + " ".join(s_obj["original"][j_hi + 1:end_target + 1]))
                            new_hi = end_target
                    if (new_lo, new_hi) != (j_lo, j_hi):
                        s_fix = _build_repaired(s_fix, s_obj, a_num, new_lo, new_hi, st_t, en_t)
                        issues.append({
                            "type": "missing_words", "level": "محتمل", "start": st_t, "seg_idx": idx,
                            "text": txt_str,
                            "message": f"نقص في {su['name']} آية {a_num}: " + " | ".join(missing_parts),
                            "fix_seg": dict(s_fix),
                        })
            elif span and not hit:
                lo, hi = span
                s_obj = ref.by_order[su["order"]]
                # مطابقة أوسع نطاق من الكلمات لإكمال أي كلمة سقطت من المنتصف
                w_set = set(w_list)
                matched_js = [j for j in range(lo, hi + 1) if s_obj["normalized"][j] in w_set]
                if matched_js:
                    j0, j1 = matched_js[0], matched_js[-1]
                    if j0 - lo <= 3:
                        j0 = lo
                    if hi - j1 <= 3:
                        j1 = hi
                    s_fix = _build_repaired(s_fix, s_obj, a_num, j0, j1, st_t, en_t)
                    issues.append({
                        "type": "mismatch", "level": "مؤكد", "start": st_t, "seg_idx": idx,
                        "text": txt_str,
                        "message": f"كلمات المقطع غير مكتملة في {su['name']} آية {a_num} — يمكن استكمالها تلقائيًا: {s_fix['text']}",
                        "fix_seg": dict(s_fix),
                    })
                else:
                    issues.append({
                        "type": "mismatch", "level": "مؤكد", "start": st_t, "seg_idx": idx,
                        "text": txt_str,
                        "message": f"كلمات المقطع لا تطابق {su['name']} آية {a_num}: " + ref.ayah_text(su["order"], a_num, True),
                    })
        fixed.append(s_fix)

    # فحص سقوط آية كاملة بين مقطعين متتاليين
    for i in range(len(fixed) - 1):
        a1, a2 = fixed[i], fixed[i + 1]
        ay1, ay2 = _seg_ayah(a1), _seg_ayah(a2)
        if a1.get("surah") and a1.get("surah") == a2.get("surah") and ay1 is not None and ay2 is not None and ay2 - ay1 > 1:
            su = ref.surah_by_name(a1.get("surah"))
            if su and ref.ayah_span(su["order"], ay1 + 1):
                g_start = float(a1.get("end", 0))
                g_end = float(a2.get("start", g_start + 2.0))
                if g_end - g_start < 0.5:
                    g_end = g_start + 2.0
                ayah_txt = ref.ayah_text(su["order"], ay1 + 1, False)
                n_w = len(ayah_txt.split())
                dur = g_end - g_start
                ins_seg = {
                    "surah": su["name"], "ayah": ay1 + 1,
                    "start": round(g_start, 3), "end": round(g_end, 3),
                    "text": ayah_txt,
                    "word_starts": [round(g_start + dur * k / max(1, n_w), 3) for k in range(n_w)],
                }
                issues.append({
                    "type": "missing_ayah", "level": "محتمل", "start": g_start,
                    "text": f"بين آية {ay1} وآية {ay2}: {ayah_txt}",
                    "message": f"الآية {ay1 + 1} غير موجودة بين المقطعين في {su['name']}",
                    "insert_seg": ins_seg,
                })
    return {"issues": issues, "fixed_segments": fixed}


def build_router(get_state, get_surahs, get_duration):
    router = APIRouter(prefix="/ai", tags=["8. AI Quran Director"])
    cache = {}

    def engine():
        if "ref" not in cache:
            cache["ref"] = QuranReferenceEngine(get_surahs())
        return cache["ref"]

    def source(st):
        """(الصوت، JSON) الأصليان، حتى لو كان المشروع يعرض مقطعًا مقصوصًا."""
        orig = getattr(st, "ai_orig", None)
        if orig and st.audio_file_path in getattr(st, "ai_clips", set()):
            return orig["audio_file_path"], orig["json_file_path"]
        st.ai_orig = None
        return st.audio_file_path, st.json_file_path

    def load(path):
        if not path or not os.path.isfile(path):
            raise HTTPException(400, "ارفع التسجيل وطابق النصوص أولًا (من زر 🤖 AI أو قائمة الرفع)")
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)

    @router.get("/audio")
    async def original_audio(state=Depends(get_state)):
        path = source(state)[0]
        if not path or not os.path.isfile(path):
            raise HTTPException(404, "لا يوجد صوت")
        return FileResponse(path)

    @router.post("/chat")
    async def chat(req: Message, state=Depends(get_state)):
        ref = engine()
        if "vocab" not in cache:
            cache["vocab"] = {stem(w) for k in ref.iter_ayahs() for w in ref.ayah_norm_words(*k)}
        topic, cut = parse(req.message, cache["vocab"])
        if len(topic) < 2:
            return {"topic": "", "cut": cut, "results": [], "mode": None}
        segs = load(source(state)[1])
        found = await asyncio.to_thread(
            recommend, Search(query=topic, count=req.count, max_s=req.max_s), segs, ref
        )
        return {"topic": topic, "cut": cut, "mode": found["mode"], "results": merge(found["results"])}

    @router.post("/export-clips")
    async def export(req: Clips, state=Depends(get_state)):
        audio = source(state)[0]
        if not audio or not os.path.isfile(audio):
            raise HTTPException(400, "ارفع التسجيل أولًا")
        work = os.path.join(state.temp_dir, "ai_exp_" + uuid.uuid4().hex[:8])
        os.makedirs(work, exist_ok=True)
        zip_path = os.path.join(state.temp_dir, f"ai_clips_{uuid.uuid4().hex[:8]}.zip")

        def build():
            try:
                with zipfile.ZipFile(zip_path, "w") as z:
                    for i, c in enumerate(req.clips, 1):
                        if c.end <= c.start:
                            raise HTTPException(400, "توقيت القص غير صالح")
                        part = os.path.join(work, f"ai_part_{i}.m4a")
                        p = subprocess.run(
                            ["ffmpeg", "-v", "error", "-y", "-ss", str(c.start), "-i", audio,
                             "-t", str(c.end - c.start), "-vn", "-c:a", "aac", "-b:a", "192k", part],
                            capture_output=True, timeout=600,
                        )
                        if p.returncode:
                            raise HTTPException(500, "فشل القص")
                        z.write(part, f"clip_{i}.m4a")
            finally:
                shutil.rmtree(work, ignore_errors=True)

        await asyncio.to_thread(build)
        return FileResponse(zip_path, filename="quran_clips.zip")

    @router.post("/find-best-clips")
    async def find(req: Search, state=Depends(get_state)):
        segs = load(source(state)[1])
        return await asyncio.to_thread(recommend, req, segs, engine())

    @router.post("/create-clips")
    async def create(req: Clip, state=Depends(get_state)):
        if state.busy() or getattr(state, "ai_cutting", False):
            raise HTTPException(409, "توجد مهمة جارية")
        audio, js = source(state)
        segs = load(js)
        if not audio or req.end <= req.start or req.end - req.start < 0.5 or req.end > get_duration(audio) + 0.5:
            raise HTTPException(400, "توقيت القص غير صالح")
        base = os.path.join(state.temp_dir, "ai_clip_" + uuid.uuid4().hex[:8])
        state.ai_cutting = True
        try:
            p = await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-v", "error", "-y", "-ss", str(req.start), "-i", audio,
                 "-t", str(req.end - req.start), "-vn", "-c:a", "aac", "-b:a", "192k", base + ".m4a"],
                capture_output=True, timeout=600,
            )
        finally:
            state.ai_cutting = False
        if p.returncode:
            raise HTTPException(500, "فشل القص")
        rel = lambda t: round(min(max(t, req.start), req.end) - req.start, 3)
        new = []
        for s in segs:
            try:
                st_t = float(s.get("start", 0))
                en_t = float(s.get("end") if s.get("end") is not None else st_t)
            except (TypeError, ValueError):
                continue
            if en_t > req.start + 0.05 and st_t < req.end - 0.05:
                n = dict(s, start=rel(st_t), end=rel(en_t))
                if "word_starts" in n:
                    n["word_starts"] = [rel(t) for t in n["word_starts"]]
                new.append(n)
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False, indent=2)
        if not state.ai_orig:
            state.ai_orig = {k: getattr(state, k) for k in
                             ("audio_file_path", "json_file_path", "asr_words", "asr_segments", "asr_srt_text")}
        orig_words = (state.ai_orig or {}).get("asr_words") or getattr(state, "asr_words", []) or []
        clipped_words = []
        for w in orig_words:
            try:
                ws_t, we_t = float(w["start"]), float(w.get("end", w["start"]))
            except (TypeError, ValueError, KeyError):
                continue
            if we_t > req.start + 0.02 and ws_t < req.end - 0.02:
                clipped_words.append(dict(w, start=rel(ws_t), end=rel(we_t)))
        state.ai_clips = getattr(state, "ai_clips", set()) | {base + ".m4a"}
        state.audio_file_path, state.json_file_path = base + ".m4a", base + ".json"
        state.asr_words, state.asr_segments, state.asr_srt_text = clipped_words, [], ""
        state.text_overlays = None
        return {"ok": True}

    @router.post("/restore")
    async def restore(state=Depends(get_state)):
        source(state)
        if state.busy() or getattr(state, "ai_cutting", False) or not state.ai_orig:
            raise HTTPException(409, "لا يوجد أصل لاستعادته أو توجد مهمة جارية")
        for k, v in state.ai_orig.items():
            setattr(state, k, v)
        state.ai_orig, state.text_overlays = None, None
        return {"ok": True}



    @router.post("/sync-repeats")
    async def sync_repeats_ep(state=Depends(get_state)):
        segs = load(state.json_file_path)
        asr_words = getattr(state, "asr_words", None) or []
        if not asr_words and os.path.isdir(state.temp_dir):
            import glob
            cand = sorted(glob.glob(os.path.join(state.temp_dir, "*_كلمات.json")), key=os.path.getmtime, reverse=True)
            if cand:
                try:
                    with open(cand[0], encoding="utf-8-sig") as f:
                        loaded_w = json.load(f)
                    if isinstance(loaded_w, list) and loaded_w:
                        asr_words = loaded_w
                        state.asr_words = asr_words
                except Exception:
                    pass
        if asr_words:
            synced = await asyncio.to_thread(sync_repeats_with_asr, segs, asr_words, engine())
            if synced:
                return {"before": len(segs), "after": len(synced), "mode": "asr", "segments": synced}
        # مسار فوري بدون أي ضغط أو وقت على السيرفر: إكمال العبارات الناقصة من المصحف
        completed = await asyncio.to_thread(complete_segments_from_ref, segs, engine())
        return {"before": len(segs), "after": len(completed), "mode": "ref", "segments": completed}

    @router.post("/clean-repeats")
    async def clean_repeats_ep(state=Depends(get_state)):
        segs = load(state.json_file_path)
        cleaned = clean_segment_repeats(segs, engine())
        return {"before": len(segs), "after": len(cleaned), "merged": len(segs) - len(cleaned), "segments": cleaned}

    @router.post("/verify-fix")
    async def verify_fix_ep(state=Depends(get_state)):
        segs = load(state.json_file_path)
        dur = get_duration(state.audio_file_path) if state.audio_file_path else 0
        res = await asyncio.to_thread(verify_and_fix_segments, segs, engine(), dur)
        changed = res["fixed_segments"] != segs
        return {"issues": res["issues"], "fixed_segments": res["fixed_segments"], "has_fixes": changed}

    @router.post("/audit-transcript")
    async def check(state=Depends(get_state)):
        segs = load(state.json_file_path)
        dur = get_duration(state.audio_file_path) if state.audio_file_path else 0
        return {"issues": audit(segs, engine(), dur)}

    return router

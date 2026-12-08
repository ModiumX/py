"""AI Quran Director: بحث بالمعنى داخل الآيات المثبتة في التسجيل، قص، ومراجعة."""
import asyncio, json, os, subprocess, uuid, zipfile
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import transcript_filter as tf


def norm_words(text):
    return [n for n in (tf.normalize_arabic(w) for w in str(text or "").split()) if n]


class QuranReferenceEngine:
    """النص المرجعي فوق نفس بنية transcript_filter.load_surahs."""
    def __init__(self, surahs):
        self.by_order = {s["order"]: s for s in surahs}
        self.by_name = {s["name"]: s for s in surahs}
        self.spans = {}
        for s in surahs:
            for j, a in enumerate(s["ayahs"]):
                if a is not None:
                    lo, _ = self.spans.get((s["order"], a), (j, j))
                    self.spans[(s["order"], a)] = (lo, j)

    def surah_by_name(self, name):
        return self.by_name.get(name)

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

FILLER = set(norm_words("طلع طلعلي هات هاتلي عايز عايزه عاوز عاوزه اريد ابحث دور لي ليا في فى المقطع الصوتي الصوطي المقط التسجيل دا ده دي عن على ايات آيات الايات الآيات اية آية اللي الي بتتكلم بيتكلم قص قصه قصها قصهم قصلي وقص وقصهم من كام لحد الى إلى و يا ريت لو سمحت عرفني يعرفني"))
CUT = set(norm_words("قص قصه قصها قصهم قصلي وقص وقصه وقصها وقصهم اقطع اقطعهم"))

class Message(BaseModel):
    message: str = Field(min_length=1, max_length=300)

class Clips(BaseModel):
    clips: list[Clip] = Field(min_length=1, max_length=20)

def stem(w):
    for p in ("وال", "بال", "فال", "ال", "و"):
        if w.startswith(p) and len(w) - len(p) > 2:
            return w[len(p):]
    return w

def parse(message, vocab):
    """فهم الأمر بقواعد بسيطة، مع تصحيح إبدال العامية (العزاب ← العذاب)."""
    words = norm_words(message.replace("؟", " ").replace("،", " "))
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
        if p and p["surah"] == r["surah"] and r["ayah"] == p["ayah_to"] + 1 and r["start"] - p["end"] < 3:
            p.update(end=r["end"], ayah_to=r["ayah"], text=p["text"] + " ۝ " + r["text"],
                     score=max(p["score"], r["score"]), coverage=min(p["coverage"], r["coverage"]),
                     warnings=p["warnings"] + r["warnings"])
        else:
            out.append(dict(r, ayah_to=r["ayah"]))
    return out

def encode(texts):
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME, device="cpu")
    return _model.encode(texts, normalize_embeddings=True)

def occurrences(segs, ref):
    """كل مرور متصل على آية، مع الكلمات المثبتة فعلًا."""
    out = []
    for s in segs:
        su = ref.surah_by_name(s.get("surah"))
        if not su or s.get("ayah") is None:
            out.append(None)          # يقطع التتابع
            continue
        o, a = su["order"], int(s["ayah"])
        last = out[-1] if out else None
        if not last or (last["o"], last["a"]) != (o, a):
            last = {"o": o, "a": a, "start": s["start"], "end": s["end"], "seen": set()}
            out.append(last)
        last["end"] = max(last["end"], s["end"])
        w = norm_words(s["text"])
        hit = ref.find_in_ayah(o, a, w)
        if hit:
            last["seen"].update(range(hit[0], hit[1] + 1))
    for x in filter(None, out):
        lo, hi = ref.ayah_span(x["o"], x["a"])
        x["coverage"] = len(x["seen"]) / (hi - lo + 1)
    return [x for x in out if x and x["coverage"] > 0]

def scores(query, occ, ref):
    keys = list({(x["o"], x["a"]) for x in occ})
    text = lambda k: " ".join(ref.ayah_norm_words(*k))
    try:
        new = [k for k in keys if k not in _vectors]
        if new:
            _vectors.update(zip(new, encode(["passage: " + text(k) for k in new])))
        q = encode(["query: " + query])[0]
        sim = {k: float(q @ _vectors[k]) for k in keys}
        # سياق خفيف من الآية السابقة واللاحقة
        out = {}
        for o, a in keys:
            near = [sim[(o, n)] for n in (a - 1, a + 1) if (o, n) in sim]
            out[(o, a)] = 0.85 * sim[(o, a)] + 0.15 * (sum(near) / len(near) if near else sim[(o, a)])
        return out, "semantic"
    except (ImportError, OSError):
        qw = {stem(w) for w in norm_words(query)}
        return {k: len(qw & {stem(w) for w in text(k).split()}) / max(len(qw), 1) for k in keys}, "literal"

def recommend(req, segs, ref):
    occ = occurrences(segs, ref)
    if not occ:
        return {"mode": None, "results": []}
    sc, mode = scores(req.query, occ, ref)
    res = []
    for x in occ:
        score, dur = sc[(x["o"], x["a"])], x["end"] - x["start"]
        if (mode == "literal" and score == 0) or not req.min_s <= dur <= req.max_s:
            continue
        before = max([s["end"] for s in segs if s["end"] <= x["start"] + 0.01], default=0)
        after = min([s["start"] for s in segs if s["start"] >= x["end"] - 0.01], default=x["end"] + req.pad)
        warn = [] if x["coverage"] == 1 else [f"المثبت من كلمات الآية {x['coverage']:.0%} فقط؛ راجعها سماعيًا"]
        res.append({"surah": ref.surah_name(x["o"]), "ayah": x["a"],
                    "text": ref.ayah_text(x["o"], x["a"], True),
                    "start": round(max(before, x["start"] - req.pad), 3),
                    "end": round(min(after, x["end"] + req.pad), 3),
                    "score": round(score, 3), "coverage": round(x["coverage"], 2), "warnings": warn})
    res.sort(key=lambda r: (r["score"] * (0.7 + 0.3 * r["coverage"])), reverse=True)
    return {"mode": mode, "results": res[:req.count]}

def audit(segs, ref, duration):
    issues, prev = [], None
    def add(level, s, msg):
        issues.append({"level": level, "start": s["start"], "text": s.get("text", ""), "message": msg})
    for s in segs:
        su = ref.surah_by_name(s.get("surah"))
        if not su or s.get("ayah") is None:
            add("محتمل", s, "نص غير مرتبط بآية")
        elif not ref.find_in_ayah(su["order"], int(s["ayah"]), norm_words(s["text"])):
            add("مؤكد", s, "لا يطابق كلمات متتالية من الآية: " + ref.ayah_text(su["order"], int(s["ayah"]), True))
        if s["end"] <= s["start"] or (duration > 0 and s["end"] > duration + 0.1):
            add("مؤكد", s, "توقيت غير صالح أو خارج الصوت")
        if prev:
            d = s["start"] - prev["end"]
            if d < -0.05:
                add("مؤكد", s, f"تداخل {-d:.2f} ث")
            elif d > 2:
                add("محتمل", s, f"فجوة بلا نص {d:.2f} ث")
        prev = s
    return issues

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
            raise HTTPException(400, "ارفع التسجيل وطابق النصوص أولًا")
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
        found = await asyncio.to_thread(recommend, Search(query=topic, count=8, max_s=600), segs, ref)
        return {"topic": topic, "cut": cut, "mode": found["mode"], "results": merge(found["results"])}

    @router.post("/export-clips")
    async def export(req: Clips, state=Depends(get_state)):
        audio = source(state)[0]
        if not audio or not os.path.isfile(audio):
            raise HTTPException(400, "ارفع التسجيل أولًا")
        path = os.path.join(state.temp_dir, "ai_clips.zip")

        def build():
            with zipfile.ZipFile(path, "w") as z:
                for i, c in enumerate(req.clips, 1):
                    if c.end <= c.start:
                        raise HTTPException(400, "توقيت القص غير صالح")
                    part = os.path.join(state.temp_dir, f"ai_part_{i}.m4a")
                    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(c.start), "-i", audio,
                                        "-t", str(c.end - c.start), "-vn", "-c:a", "aac", "-b:a", "192k", part],
                                       capture_output=True, timeout=600)
                    if p.returncode:
                        raise HTTPException(500, "فشل القص")
                    z.write(part, f"clip_{i}.m4a")

        await asyncio.to_thread(build)
        return FileResponse(path, filename="quran_clips.zip")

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
        if not audio or req.end - req.start < 0.5 or req.end > get_duration(audio) + 0.5:
            raise HTTPException(400, "توقيت القص غير صالح")
        base = os.path.join(state.temp_dir, "ai_clip_" + uuid.uuid4().hex[:8])
        state.ai_cutting = True
        try:
            p = await asyncio.to_thread(subprocess.run, [
                "ffmpeg", "-v", "error", "-y", "-ss", str(req.start), "-i", audio,
                "-t", str(req.end - req.start), "-vn", "-c:a", "aac", "-b:a", "192k", base + ".m4a"],
                capture_output=True, timeout=600)
        finally:
            state.ai_cutting = False
        if p.returncode:
            raise HTTPException(500, "فشل القص")
        rel = lambda t: round(min(max(t, req.start), req.end) - req.start, 3)
        new = []
        for s in segs:
            if s["end"] > req.start + 0.05 and s["start"] < req.end - 0.05:
                n = dict(s, start=rel(s["start"]), end=rel(s["end"]))
                if "word_starts" in n:
                    n["word_starts"] = [rel(t) for t in n["word_starts"]]
                new.append(n)
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False, indent=2)
        if not state.ai_orig:
            state.ai_orig = {k: getattr(state, k) for k in
                             ("audio_file_path", "json_file_path", "asr_words", "asr_segments", "asr_srt_text")}
        state.ai_clips = getattr(state, "ai_clips", set()) | {base + ".m4a"}
        state.audio_file_path, state.json_file_path = base + ".m4a", base + ".json"
        state.asr_words, state.asr_segments, state.asr_srt_text = [], [], ""
        state.text_overlays = None
        return {"ok": True}

    @router.post("/restore")
    async def restore(state=Depends(get_state)):
        source(state)
        if state.busy() or not state.ai_orig:
            raise HTTPException(409, "لا يوجد أصل لاستعادته أو توجد مهمة جارية")
        for k, v in state.ai_orig.items():
            setattr(state, k, v)
        state.ai_orig, state.text_overlays = None, None
        return {"ok": True}

    @router.post("/audit-transcript")
    async def check(state=Depends(get_state)):
        segs = load(state.json_file_path)
        dur = get_duration(state.audio_file_path) if state.audio_file_path else 0
        return {"issues": audit(segs, engine(), dur)}

    return router

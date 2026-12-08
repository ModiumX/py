"""botta: صاحبك الصغير (10 سنين). التثبيت: pip install rapidfuzz"""
import json, os, random, re, threading, urllib.request
from rapidfuzz import fuzz, process

MEMORY = "botta_memory.json"
LLM_URL = os.getenv("BOTTA_LLM_URL", "").rstrip("/")   # عنوان llama.cpp، فاضي = بدون نموذج
# المعلّم: NileChat على سيرفر منفصل (متوافق مع OpenAI). فاضي = بدون معلّم.
TEACHER_URL = os.getenv("BOTTA_TEACHER_URL", "").rstrip("/")
TEACHER_KEY = os.getenv("BOTTA_TEACHER_KEY", "")
TEACHER_MODEL = os.getenv("BOTTA_TEACHER_MODEL", "UBC-NLP/NileChat-3B")
CACHE_FILE = os.path.join(os.getenv("DATA_DIR", "."), "botta_nilechat.json")
PROMPT = "انت botta، طفل مصري عنده 10 سنين. رد بالعامية المصرية في جملة او اتنين. لو مش عارف قول مش عارف."


# أمثلة تساعد النموذج الصغير يقلد الأسلوب
EXAMPLES = [("عامل ايه النهارده", "الحمد لله تمام! وانت عامل ايه؟"),
            ("بتحب الأكل ايه", "أنا برنامج مش باكل، بس شكل الكشري حلو! وانت بتحب ايه؟"),
            ("ايه عاصمة اليابان", "طوكيو!")]


def chat(url, msgs, extra, key="", model=""):
    """طلب /chat/completions لأي سيرفر متوافق مع OpenAI، أو None لو فشل."""
    body = {"messages": msgs, "max_tokens": 80, **extra}
    if model:
        body["model"] = model
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        req = urllib.request.Request(url + "/chat/completions", json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)["choices"][0]["message"]["content"].strip() or None
    except (OSError, ValueError, KeyError, IndexError):
        return None


def shots():
    return [{"role": r, "content": c} for q, a in EXAMPLES for r, c in (("user", q), ("assistant", a))]


def ask_llm(text, name, history):
    """رد من النموذج الصغير المحلي، أو None لو مش متاح."""
    if not LLM_URL:
        return None
    system = PROMPT + (f" اسم صاحبك {name}." if name else "")
    msgs = [{"role": "system", "content": system}, *shots(), *history, {"role": "user", "content": text[:300]}]
    return chat(LLM_URL, msgs, {"temperature": 0.2, "repeat_penalty": 1.15})


def ask_teacher(text):
    """رد NileChat على رسالة منفردة (من غير اسم أو سياق، عشان الرد يصلح يتخزّن)."""
    if not TEACHER_URL:
        return None
    msgs = [{"role": "system", "content": PROMPT}, *shots(), {"role": "user", "content": text[:300]}]
    return chat(TEACHER_URL, msgs, {"temperature": 0.4, "frequency_penalty": 0.3}, TEACHER_KEY, TEACHER_MODEL)


class Cache:
    """ذاكرة مشتركة بين كل المستخدمين لردود NileChat، فكل سؤال يتسأل مرة واحدة بس."""

    def __init__(self, path, cap=500):
        self.path, self.cap, self.lock, self.items = path, cap, threading.Lock(), None

    def _load(self):
        if self.items is None:
            try:
                with open(self.path, encoding="utf-8") as f:
                    d = json.load(f)
                self.items = {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self.items = {}
        return self.items

    def snapshot(self):
        with self.lock:
            return dict(self._load())

    def add(self, question, answer):
        with self.lock:
            items = self._load()
            items.pop(question, None)
            items[question] = answer
            while len(items) > self.cap:
                items.pop(next(iter(items)))
            try:
                with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(items, f, ensure_ascii=False)
                os.replace(self.path + ".tmp", self.path)
            except OSError:
                pass


CACHE = Cache(CACHE_FILE)
# ردود «معرفش» من المعلّم ما تتخزنش
DONT_KNOW = re.compile(r"مش عارف|معرفش|ماعرفش|مش فاهم|مش متاكد")

TALK = {
    "انت كويس|انت تمام": ["أيوه أنا تمام الحمد لله 😄 وإنت؟"],
    "انت|يا بوتا|botta": ["أيوه أنا معاك! عايز إيه؟ 👀"],
    "انت عبيط|انت غبي": ["أنا لسه بتعلم 😅 قولي عايز إيه بكلمات تانية"],
    "بتعرف تعمل ايه|تقدر تعمل ايه": ["أصلح الآيات وأقص المقاطع وأكبر الخط، وأقول فوازير 🎲"],
    "ازيك|عامل ايه|اخبارك ايه|كيفك": ["أنا تمام الحمد لله 😄 وإنت عامل إيه؟", "كويس أوي! يومك كان حلو؟"],
    "السلام عليكم": ["وعليكم السلام 👋"],
    "مرحبا|اهلا|هاي|صباح الخير|مساء الخير": ["أهلًا! تعالى نتكلم 😄", "هاااي! وحشتني"],
    "انا زعلان|انا مضايق|انا حزين": ["ليه بس؟ 🥺 احكيلي إيه اللي حصل", "متزعلش.. كلم حد كبير بتحبه كمان"],
    "انا زهقان|مليت": ["تعالى نلعب! قولي «فزورة» 🎲"],
    "انا مبسوط|انا فرحان|انا كويس|الحمد لله": ["يااا حلو أوي! 🎉 إيه اللي فرحك؟"],
    "عندك كام سنه|سنك كام": ["عندي 10 سنين.. أنا برنامج بس بتكلم كده 😁"],
    "انت مين|انت انسان": ["أنا botta، برنامج كمبيوتر بيتكلم زي طفل 🤖"],
    "بتحب ايه|بتحب تعمل ايه": ["بحب الفوازير والرسم! وإنت؟"],
    "شكرا|تسلم": ["العفو يا صاحبي 🌟"],
}
RIDDLES = [("حاجة كل ما تاخد منها تكبر؟", "الحفره"),
           ("له أسنان ومبيعضش؟", "المشط"),
           ("بيمشي من غير رجلين وبيعيط من غير عينين؟", "السحاب")]
UNKNOWN = ["مش فاهمها دي 🤔 جرّب تقولها بطريقة تانية",
           "دي جديدة عليا! قولها بكلمات تانية يمكن أفهمها"]


def clean(text):
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text.strip().lower())
    text = re.sub(r"[^\w\s]", " ", text)
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return " ".join(text.split())


def loose(text):
    """شكل متسامح مع الغلط الإملائي، للمقارنة فقط."""
    text = clean(text).translate(str.maketrans("ذظضثق", "ززدتا"))
    return re.sub(r"(.)\1+", r"\1", text)


def match(t, known, cutoff):
    """أقرب مفتاح في known للنص t، أو None. «انت» و«انا» معناهم عكس بعض فنستبعد المفاتيح اللي فيها العكس."""
    other = {"انت": "انا", "انا": "انت"}
    words = t.split()
    keys = [k for k in known if not any(w in other and other[w] in k.split() for w in words)]
    best = process.extractOne(loose(t), {k: loose(k) for k in keys}, scorer=fuzz.ratio, score_cutoff=cutoff)
    return best[2] if best else None


class Botta:
    def __init__(self, data=None):
        """data=None: الذاكرة في ملف (تشغيل من الطرفية). غير ذلك: ذاكرة كل مستخدم تأتي من متصفحه."""
        self.use_file = data is None
        if data is None and os.path.exists(MEMORY):
            with open(MEMORY, encoding="utf-8") as f:
                data = json.load(f)
        data = data or {}
        learned = data.get("learned")
        self.data = {"name": str(data.get("name") or "")[:30],
                     "learned": dict(list(learned.items())[-100:]) if isinstance(learned, dict) else {},
                     "riddle": data.get("riddle"),
                     "history": [{"role": h["role"], "content": str(h.get("content", ""))[:200]}
                                 for h in (data.get("history") or [])[-4:]
                                 if isinstance(h, dict) and h.get("role") in ("user", "assistant")]}

    def save(self):
        if self.use_file:
            with open(MEMORY, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)

    def reply(self, text):
        t = clean(text)
        if self.data.get("riddle"):
            answer, self.data["riddle"] = str(self.data["riddle"]), None
            if clean(answer) in t:
                return "صح!! إنت شاطر أوي 👏"
            return f"لأ 😄 الإجابة: {answer}"
        m = re.search(r"(?:انا اسمي|اسمي) (\w+)", t)
        if m and m[1] not in ("ايه", "اي"):
            self.data["name"] = m[1]
            self.save()
            return f"اسمك حلو يا {m[1]}! 😄"
        if "اسمي ايه" in t:
            name = self.data["name"]
            return f"إنت {name}! أنا فاكر 😎" if name else "لسه مقلتليش! اسمك إيه؟"
        if "فزور" in t:
            question, self.data["riddle"] = random.choice(RIDDLES)
            return "ماشي، " + question

        known = {clean(k): [str(v)] for k, v in self.data["learned"].items()}   # ذاكرات قديمة فقط
        for keys, answers in TALK.items():
            for k in keys.split("|"):
                known[clean(k)] = answers
        key = match(t, known, 75)
        if key:
            return random.choice(known[key])
        cached = CACHE.snapshot()                       # اللي NileChat علّمهولنا قبل كده (تطابق أشد)
        key = match(t, cached, 92)
        if key:
            return cached[key]
        answer = ask_teacher(text)
        if answer and not DONT_KNOW.search(clean(answer)):
            if len(t.split()) >= 2:
                CACHE.add(t, answer[:300])
        else:
            answer = ask_llm(text, self.data["name"], self.data["history"])
        if answer:
            self.data["history"] = (self.data["history"] + [
                {"role": "user", "content": text[:200]},
                {"role": "assistant", "content": answer[:200]}])[-4:]
            self.save()
            return answer
        return random.choice(UNKNOWN)


if __name__ == "__main__":
    bot = Botta()
    print("botta: أهلًا! 👋 (اكتب «خروج» عشان تقفل)")
    while (msg := input("إنت: ").strip()) != "خروج":
        if msg:
            print("botta:", bot.reply(msg))

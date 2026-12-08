"""botta: صاحبك الصغير (10 سنين). التثبيت: pip install rapidfuzz"""
import json, os, random, re, urllib.request
from rapidfuzz import fuzz, process

MEMORY = "botta_memory.json"
LLM_URL = os.getenv("BOTTA_LLM_URL", "").rstrip("/")   # عنوان llama.cpp، فاضي = بدون نموذج
PROMPT = "انت botta، طفل مصري عنده 10 سنين. رد بالعامية المصرية في جملة او اتنين. لو مش عارف قول مش عارف."


# أمثلة تساعد النموذج الصغير يقلد الأسلوب
EXAMPLES = [("عامل ايه النهارده", "الحمد لله تمام! وانت عامل ايه؟"),
            ("بتحب الأكل ايه", "أنا برنامج مش باكل، بس شكل الكشري حلو! وانت بتحب ايه؟"),
            ("ايه عاصمة اليابان", "طوكيو!")]


def ask_llm(text, name, history):
    """رد من النموذج المحلي، أو None لو مش متاح."""
    if not LLM_URL:
        return None
    system = PROMPT + (f" اسم صاحبك {name}." if name else "")
    shots = [{"role": r, "content": c} for q, a in EXAMPLES for r, c in (("user", q), ("assistant", a))]
    msgs = [{"role": "system", "content": system}, *shots, *history, {"role": "user", "content": text[:300]}]
    body = json.dumps({"messages": msgs, "max_tokens": 80, "temperature": 0.2,
                       "repeat_penalty": 1.15}).encode()
    try:
        req = urllib.request.Request(LLM_URL + "/chat/completions", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)["choices"][0]["message"]["content"].strip() or None
    except (OSError, ValueError, KeyError, IndexError):
        return None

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
UNKNOWN = ["مش فاهمها دي 🤔 لو عايز تعلمني اكتب: قول وبعدها الرد",
           "دي جديدة عليا! علمني بإنك تكتب: قول وبعدها الرد"]


def clean(text):
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text.strip().lower())
    text = re.sub(r"[^\w\s]", " ", text)
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return " ".join(text.split())


def loose(text):
    """شكل متسامح مع الغلط الإملائي، للمقارنة فقط."""
    text = clean(text).translate(str.maketrans("ذظضثق", "ززدتا"))
    return re.sub(r"(.)\1+", r"\1", text)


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
                     "riddle": data.get("riddle"), "waiting": data.get("waiting"),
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
        question, self.data["waiting"] = self.data.get("waiting"), None
        if question and t.startswith("قول "):          # يتعلم فقط لما تطلب منه
            self.data["learned"][str(question)] = text.split(None, 1)[1]
            self.save()
            return "حفظتها خلاص 🧠"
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

        known = {clean(k): [str(v)] for k, v in self.data["learned"].items()}
        for keys, answers in TALK.items():
            for k in keys.split("|"):
                known[clean(k)] = answers
        # «انت» و«انا» حرف واحد فرق بس المعنى عكس بعض
        other = {"انت": "انا", "انا": "انت"}
        choices = [k for k in known if not any(w in other and other[w] in k.split() for w in t.split())]
        loose_keys = {k: loose(k) for k in choices}
        best = process.extractOne(loose(t), loose_keys, scorer=fuzz.ratio, score_cutoff=75)
        if best:
            return random.choice(known[best[2]])
        answer = ask_llm(text, self.data["name"], self.data["history"])
        if answer:
            self.data["history"] = (self.data["history"] + [
                {"role": "user", "content": text[:200]},
                {"role": "assistant", "content": answer[:200]}])[-4:]
            self.save()
            return answer
        self.data["waiting"] = t
        return random.choice(UNKNOWN)


if __name__ == "__main__":
    bot = Botta()
    print("botta: أهلًا! 👋 (اكتب «خروج» عشان تقفل)")
    while (msg := input("إنت: ").strip()) != "خروج":
        if msg:
            print("botta:", bot.reply(msg))

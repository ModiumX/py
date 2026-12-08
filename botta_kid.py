"""botta: صاحبك الصغير (10 سنين). التثبيت: pip install rapidfuzz"""
import json, os, random, re
from rapidfuzz import fuzz, process

MEMORY = "botta_memory.json"

TALK = {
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
UNKNOWN = ["مش فاهمها دي 🤔 لو قلتلي أرد أقول إيه هحفظها. اكتب الرد، أو «لا»",
           "دي جديدة عليا! علمني: أرد أقول إيه؟ (أو «لا»)"]


def clean(text):
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text.strip().lower())
    text = re.sub(r"[^\w\s]", " ", text)
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return " ".join(text.split())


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
                     "riddle": data.get("riddle"), "waiting": data.get("waiting")}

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
        if self.data.get("waiting"):
            question, self.data["waiting"] = str(self.data["waiting"]), None
            if t != "لا":
                self.data["learned"][question] = text
                self.save()
                return "حفظتها خلاص 🧠"
            return "ماشي، ولا يهمك"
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
        best = process.extractOne(t, known.keys(), scorer=fuzz.ratio, score_cutoff=75)
        if best:
            return random.choice(known[best[0]])
        self.data["waiting"] = t
        return random.choice(UNKNOWN)


if __name__ == "__main__":
    bot = Botta()
    print("botta: أهلًا! 👋 (اكتب «خروج» عشان تقفل)")
    while (msg := input("إنت: ").strip()) != "خروج":
        if msg:
            print("botta:", bot.reply(msg))

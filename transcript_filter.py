# -*- coding: utf-8 -*-
"""مصحح التفريغ القرآني بالتوقيتات اعتمادًا على quran-uthmani.sql.

ضع هذا الملف بجانب quran-uthmani.sql ثم شغّله ببايثون 3.
لا يحتاج إلى مكتبات خارجية.
"""

import json
import os
import re
import sys
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # يسمح باستيراد وظائف الفلترة داخل خادم الويب دون واجهة رسومية
    tk = None
    filedialog = messagebox = ttk = None
from bisect import bisect_right
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache

APP_TITLE = "مصحح التفريغ القرآني الذكي"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REFERENCE_FILES = ("quran-uthmani.sql", "ARQURAN.TXT")   # الأول مفضّل (رسم عثماني كامل)


def find_reference(folder=None):
    """أول ملف مرجع موجود بجانب الأداة: quran-uthmani.sql ثم ARQURAN.TXT القديم."""
    folder = folder or SCRIPT_DIR
    for name in REFERENCE_FILES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return os.path.join(folder, REFERENCE_FILES[0])


ARQURAN_PATH = find_reference()
SURAH_NAMES = ['الفاتحة', 'البقرة', 'آل عمران', 'النساء', 'المائدة', 'الأنعام', 'الأعراف', 'الأنفال', 'التوبة', 'يونس', 'هود', 'يوسف', 'الرعد', 'إبراهيم', 'الحجر', 'النحل', 'الإسراء', 'الكهف', 'مريم', 'طه', 'الأنبياء', 'الحج', 'المؤمنون', 'النور', 'الفرقان', 'الشعراء', 'النمل', 'القصص', 'العنكبوت', 'الروم', 'لقمان', 'السجدة', 'الأحزاب', 'سبأ', 'فاطر', 'يس', 'الصافات', 'ص', 'الزمر', 'غافر', 'فصلت', 'الشورى', 'الزخرف', 'الدخان', 'الجاثية', 'الأحقاف', 'محمد', 'الفتح', 'الحجرات', 'ق', 'الذاريات', 'الطور', 'النجم', 'القمر', 'الرحمن', 'الواقعة', 'الحديد', 'المجادلة', 'الحشر', 'الممتحنة', 'الصف', 'الجمعة', 'المنافقون', 'التغابن', 'الطلاق', 'التحريم', 'الملك', 'القلم', 'الحاقة', 'المعارج', 'نوح', 'الجن', 'المزمل', 'المدثر', 'القيامة', 'الإنسان', 'المرسلات', 'النبأ', 'النازعات', 'عبس', 'التكوير', 'الانفطار', 'المطففين', 'الانشقاق', 'البروج', 'الطارق', 'الأعلى', 'الغاشية', 'الفجر', 'البلد', 'الشمس', 'الليل', 'الضحى', 'الشرح', 'التين', 'العلق', 'القدر', 'البينة', 'الزلزلة', 'العاديات', 'القارعة', 'التكاثر', 'العصر', 'الهمزة', 'الفيل', 'قريش', 'الماعون', 'الكوثر', 'الكافرون', 'النصر', 'المسد', 'الإخلاص', 'الفلق', 'الناس']

# تكتب أسماء الحروف المقطعة أحيانًا بأسماء حروفها المنطوقة في التفريغ.
INITIAL_WORDS = {
    "الم", "المص", "الر", "المر", "كهيعص", "طه", "طسم", "طس",
    "يس", "ص", "حم", "حم عسق", "ق", "ن", "عسق"
}
INITIAL_PARTS = {
    "طا": "ط", "سا": "س", "ما": "م", "يا": "ي", "حا": "ح",
    "كا": "ك", "ها": "ه", "را": "ر", "نا": "ن", "قا": "ق",
    "صا": "ص", "عا": "ع",
    "الف": "ا", "لام": "ل", "ميم": "م", "صاد": "ص", "قاف": "ق",
    "نون": "ن", "عين": "ع", "سين": "س", "كاف": "ك", "راء": "ر",
}

HEADER_RE = re.compile(r"^\*2\*\s*\.?\s*(\d{1,3})\s*[.\s]*\s*(.*?)\s*$")
# صيغة SRT: 00:00:01,800 --> 00:00:04,720
SRT_TIME_RE = re.compile(
    r"^\s*(\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,3})?)\s*-->\s*(\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,3})?)"
)
# وسوم مثل [موسيقى] [غناء] وعلامات HTML داخل الترجمة، وعلامات الاتجاه الخفية.
SRT_NOISE_RE = re.compile(r"\[[^\]]*\]|<[^>]+>|\{\\[^}]*\}")
INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
TIMECODE_RE = re.compile(r"^\s*\[(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)\]\s*(.*?)\s*$")


def normalize_arabic(text):
    """توحيد الرسم للمقارنة فقط، مع الاحتفاظ بالنص القرآني الأصلي في الناتج."""
    text = INVISIBLE_RE.sub("", str(text or "")).strip()
    text = re.sub(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]", "", text)
    text = re.sub(r"[۞۩۝ۣۚۛۜ۟۠ۡۢۤۥۦۧۨ]", "", text)
    text = text.translate(str.maketrans({
        "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
        "ى": "ي", "ؤ": "و", "ئ": "ي", "ة": "ه", "ء": None,
    }))
    text = re.sub(r"[\u060C\u061B\u061F,.!?;:()\[\]{}«»\"'ـ…،؛؟\-—_ـ]", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def read_text_file(path):
    for encoding in ("utf-8-sig", "utf-8", "cp1256"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    raise UnicodeError("تعذر قراءة الملف. احفظه بترميز UTF-8 ثم حاول مرة أخرى.")


def load_surahs_txt(arquran_path):
    """استخراج السور بحسب ترتيب ظهورها في ARQURAN، وليس الرقم المطبوع فقط.

    ملف ARQURAN المرفق به خطأ مطبعي في رقم سورة الجن، لذلك نعتمد ترتيب
    السور في الملف ونحتفظ بالاسم المكتوب فيه.
    """
    raw_lines = read_text_file(arquran_path).splitlines()
    headers = []
    for line_no, line in enumerate(raw_lines):
        match = HEADER_RE.match(line)
        if match:
            printed_num = int(match.group(1))
            if 1 <= printed_num <= 114:
                headers.append((line_no, match.group(2).strip(), printed_num))

    if len(headers) < 114:
        raise ValueError(
            f"لم أتمكن من استخراج السور كاملة من quran-uthmani.sql (وجدت {len(headers)} عنوانًا فقط)."
        )

    surahs = []
    for index, (start_line, raw_name, printed_num) in enumerate(headers[:114]):
        end_line = headers[index + 1][0] if index + 1 < len(headers) else len(raw_lines)
        original_tokens = []
        normalized_tokens = []
        ayah_tokens = []
        current_ayah = None
        first_content = True

        def add_reference_chunk(chunk, chunk_ayah):
            for token in chunk.split():
                norm = normalize_arabic(token)
                if norm:
                    original_tokens.append(token)
                    normalized_tokens.append(norm)
                    ayah_tokens.append(chunk_ayah)

        for line in raw_lines[start_line + 1:end_line]:
            stripped = line.strip()
            if not stripped or stripped.startswith("*"):
                continue
            stripped = stripped.lstrip("@").strip()
            cursor = 0
            markers = list(re.finditer(r"\{(\d+)\}", stripped))
            for marker in markers:
                chunk = stripped[cursor:marker.start()].strip()
                marker_ayah = int(marker.group(1))
                chunk_ayah = current_ayah if current_ayah is not None else marker_ayah

                # البسملة الافتتاحية ليست آية من السورة، عدا سورة الفاتحة.
                if first_content and index + 1 != 1 and chunk:
                    words = chunk.split()
                    normalized = [normalize_arabic(w) for w in words]
                    bismillah = [normalize_arabic(w) for w in ("بسم", "الله", "الرحمن", "الرحيم")]
                    if normalized[:4] == bismillah:
                        add_reference_chunk(" ".join(words[:4]), None)
                        chunk = " ".join(words[4:])
                add_reference_chunk(chunk, chunk_ayah)
                current_ayah = marker_ayah + 1
                cursor = marker.end()
                first_content = False

            tail = stripped[cursor:].strip()
            if tail:
                # ما يأتي بعد رقم الآية يتبع الآية التالية حتى يظهر رقم جديد.
                add_reference_chunk(tail, current_ayah)
                first_content = False

        name = re.sub(r"^سورة\s*", "", raw_name).strip() or f"السورة {index + 1}"
        if not normalized_tokens:
            continue
        surahs.append({
            "order": index + 1,
            "printed_num": printed_num,
            "name": name,
            "display": f"{index + 1:03d} - {name}",
            "original": original_tokens,
            "normalized": normalized_tokens,
            "ayahs": ayah_tokens,
            "marks": [""] * len(original_tokens),
        })

    if len(surahs) != 114:
        raise ValueError(f"عدد السور المقروءة غير صحيح: {len(surahs)}")
    return surahs


SQL_ROW_RE = re.compile(r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*'((?:[^'\\]|\\.|'')*)'\s*\)")
BISMILLAH_NORM = [normalize_arabic(w) for w in ("بسم", "الله", "الرحمن", "الرحيم")]
WAQF_CHARS = set("\u06d6\u06d7\u06d8\u06d9\u06da\u06db\u06dc")


def load_surahs_sql(path):
    """قراءة مصحف Tanzil (quran-uthmani.sql): رسم عثماني كامل بالتشكيل وعلامات الوقف.

    - علامات الوقف (ۖ ۗ ۚ ...) تأتي في الملف كلمات مستقلة؛ نربط كل علامة بالكلمة قبلها
      (marks) فلا تدخل في المقارنة ويمكن إظهارها اختياريًا.
    - البسملة في أول كل سورة (عدا الفاتحة) ليست آية: تُوسَم بلا رقم آية.
    """
    sql = read_text_file(path)
    by_sura = {}
    for _idx, sura, aya, text in SQL_ROW_RE.findall(sql):
        by_sura.setdefault(int(sura), []).append((int(aya), text.replace("''", "'").replace("\\'", "'")))
    if len(by_sura) != 114:
        raise ValueError(f"لم أتمكن من قراءة السور كاملة من ملف المصحف (وجدت {len(by_sura)} سورة).")

    surahs = []
    for order in range(1, 115):
        original, normalized, ayah_tokens, marks = [], [], [], []

        def add_word(word, ayah):
            norm = normalize_arabic(word)
            if norm:
                original.append(word)
                normalized.append(norm)
                ayah_tokens.append(ayah)
                marks.append("")
            elif word and all(ch in WAQF_CHARS for ch in word) and marks:
                marks[-1] += word

        for ayah, text in sorted(by_sura[order]):
            words = text.split()
            if ayah == 1 and order != 1 and [normalize_arabic(w) for w in words[:4]] == BISMILLAH_NORM:
                for word in words[:4]:
                    add_word(word, None)
                words = words[4:]
            for word in words:
                add_word(word, ayah)

        name = SURAH_NAMES[order - 1]
        surahs.append({
            "order": order,
            "printed_num": order,
            "name": name,
            "display": f"{order:03d} - {name}",
            "original": original,
            "normalized": normalized,
            "ayahs": ayah_tokens,
            "marks": marks,
        })
    return surahs


def load_surahs(path):
    """يختار القارئ المناسب لملف المرجع: SQL (Tanzil) أو ARQURAN.TXT القديم."""
    if str(path).lower().endswith(".sql"):
        return load_surahs_sql(path)
    return load_surahs_txt(path)


def parse_srt_transcript(text):
    """قراءة ملف SRT: كل كلمات المقطع تأخذ وقت بداية المقطع (بدل [MM:SS] القديم)."""
    tokens = []
    untimed_lines = []
    current_time = None
    current_end = None
    for line_no, line in enumerate(text.splitlines(), start=1):
        clean = INVISIBLE_RE.sub("", line).strip()
        if not clean:
            current_time = None
            continue
        match = SRT_TIME_RE.match(clean)
        if match:
            current_time = match.group(1)
            current_end = match.group(2)
            continue
        if current_time is None:
            # رقم تسلسل المقطع أو سطر لا ينتمي لمقطع؛ الأرقام تُتجاهل بصمت.
            if not clean.isdigit():
                untimed_lines.append((line_no, clean))
            continue
        content = SRT_NOISE_RE.sub(" ", clean)
        for raw_word in content.split():
            norm = normalize_arabic(raw_word)
            if norm:
                tokens.append({
                    "time": current_time,
                    "end": current_end,
                    "raw": INVISIBLE_RE.sub("", raw_word),
                    "norm": norm,
                    "line": line_no,
                })
    return tokens, untimed_lines


def parse_timestamped_transcript(text):
    """إرجاع الكلمات مع وقت كل كلمة كما ظهر في ملف التفريغ (يدعم [MM:SS] وSRT)."""
    if any(SRT_TIME_RE.match(INVISIBLE_RE.sub("", l)) for l in text.splitlines()):
        return parse_srt_transcript(text)
    tokens = []
    untimed_lines = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = TIMECODE_RE.match(line)
        if not match:
            untimed_lines.append((line_no, line.strip()))
            continue
        timestamp, content = match.groups()
        for raw_word in content.split():
            norm = normalize_arabic(raw_word)
            if norm:
                tokens.append({
                    "time": timestamp,
                    "raw": raw_word,
                    "norm": norm,
                    "line": line_no,
                })
    return tokens, untimed_lines


def _ratio_upper_bound(a, b):
    """حد أعلى لنسبة SequenceMatcher: 2 × (الحروف المشتركة) / (مجموع الطولين)."""
    total = len(a) + len(b)
    if not total:
        return 0.0
    common = sum((Counter(a) & Counter(b)).values())
    return 2.0 * common / total


def _make_similarity_function(input_tokens, ref_norm):
    @lru_cache(maxsize=250000)
    def similarity(i_start, i_end, j_start, j_end):
        in_words = [input_tokens[k]["norm"] for k in range(i_start, i_end)]
        ref_words = ref_norm[j_start:j_end]
        left = "".join(in_words)
        right = "".join(ref_words)
        if not left or not right:
            return 0.0

        # مثال: "طا س م" تقابل "طسم"؛ نحذف ألف المد من أسماء الحروف هنا فقط.
        if len(ref_words) == 1 and right in INITIAL_WORDS:
            initial_left = "".join(INITIAL_PARTS.get(word, word) for word in in_words)
            if initial_left == right:
                return 1.0

        # تقييم كتابي + تقييم محافظ للأخطاء الصوتية الشائعة في التفريغ.
        phonetic_map = str.maketrans({"ث": "س", "ذ": "ز", "ظ": "ض"})
        phonetic_left = left.translate(phonetic_map)
        phonetic_right = right.translate(phonetic_map)
        # رفض سريع: حد أعلى رخيص لنسبة التشابه؛ أقل عتبة قبول في المحاذاة 0.70
        # فلا حاجة لحساب SequenceMatcher الثقيل لما لا يمكن أن ينجح (تسريع كبير).
        bound = (0.78 * _ratio_upper_bound(left, right)
                 + 0.22 * _ratio_upper_bound(phonetic_left, phonetic_right))
        if bound < 0.69:
            return 0.0
        direct = SequenceMatcher(None, left, right, autojunk=False).ratio()
        phonetic = SequenceMatcher(None, phonetic_left, phonetic_right, autojunk=False).ratio()
        # لا نعتمد التحويل الصوتي وحده؛ يبقى الرسم الأصلي هو الأساس.
        return (direct * 0.78) + (phonetic * 0.22)

    return similarity


# تكلفة القفز في المصحف (إعادة آية/رجوع/تقدم). أعلى = أقل ميلًا لاعتبار كلمة مفردة تكرارًا.
JUMP_PENALTY = 3.4
MIN_ISOLATED_PASS_WORDS = 5   # مرور أقل من هذا العدد وبعيد عن جيرانه يُعد تطابقًا عابرًا
PASS_NEAR_WORDS = 80          # أقصى بُعد (بالكلمات في المصحف) يُعد "قريبًا" من التلاوة


def align_to_surah(input_tokens, surah):
    """محاذاة مرنة للتفريغ مع السورة، وتسمح بتقسيم الكلمة أو دمج كلمتين."""
    n = len(input_tokens)
    ref_original = surah["original"]
    ref_norm = surah["normalized"]
    m = len(ref_norm)
    if not n or not m:
        return None

    cell_count = (n + 1) * (m + 1)
    if cell_count > 8_000_000:
        raise ValueError(
            f"التفريغ طويل جدًا للمحاذاة مع سورة {surah['name']}. "
            "جرّب تقسيم ملف التفريغ إلى أجزاء أصغر."
        )

    # الأكواد: 1 تخطي كلمة من التفريغ، 2 تخطي كلمة من المرجع،
    # 3..6 دمج 1..4 كلمات من التفريغ في كلمة قرآنية، 7..8 كلمة تفريغ تقابل 2..3 كلمات.
    width = m + 1
    actions = bytearray((n + 1) * width)
    gap_input = 0.95
    gap_ref = 0.24
    similarity = _make_similarity_function(input_tokens, ref_norm)
    jump_from = [0] * (n + 1)   # مصدر القفزة في كل صف

    # السماح ببداية المحاذاة من أي موضع في السورة؛ قد يبدأ الصوت من منتصفها.
    score_rows = {0: [0.0] * width}
    for i in range(1, n + 1):
        previous = score_rows[i - 1]
        current = [0.0] * width
        current[0] = previous[0] - gap_input
        base = i * width

        for j in range(1, m + 1):
            best_score = previous[j] - gap_input
            best_action = 1

            candidate = current[j - 1] - gap_ref
            if candidate > best_score:
                best_score = candidate
                best_action = 2

            # من كلمة إلى كلمة، أو من عدة أجزاء صوتية إلى كلمة واحدة.
            for k in range(1, min(4, i) + 1):
                joined_input = "".join(t["norm"] for t in input_tokens[i-k:i])
                joined_ref = ref_norm[j - 1]
                if k > 1:
                    # تجميع الأجزاء الصوتية: تشابه قوي لتجنب دمج كلمات بالخطأ.
                    threshold = 0.84
                    max_length_difference = 1
                else:
                    shortest = min(len(joined_input), len(joined_ref))
                    if shortest <= 2:
                        threshold, max_length_difference = 0.98, 0
                    elif shortest <= 4:
                        threshold, max_length_difference = 0.82, 1
                    else:
                        threshold, max_length_difference = 0.70, 2
                length_ok = abs(len(joined_input) - len(joined_ref)) <= max_length_difference
                # أسماء الحروف المقطعة (ألف لام ميم = الم) أطول من رسمها المكتوب.
                if (k > 1 and joined_ref in INITIAL_WORDS and "".join(
                        INITIAL_PARTS.get(t["norm"], t["norm"]) for t in input_tokens[i-k:i]) == joined_ref):
                    length_ok = True
                # لا ندمج كلمتين كاملتين في كلمة واحدة؛ التجميع مخصص لتقطيع الكلمة صوتيًا.
                fragments_ok = k == 1 or all(len(t["norm"]) <= 3 for t in input_tokens[i-k:i])
                if not (length_ok and fragments_ok):
                    continue   # شروط رخيصة أولًا: نتجنب حساب التشابه الثقيل لما سيُرفض
                sim = similarity(i - k, i, j - 1, j)
                if sim >= threshold:
                    prior_row = score_rows[i - k]
                    exact_bonus = 0.30 if joined_input == joined_ref else 0.0
                    # مكافأة صغيرة للاستمرار المتصل في المرجع، لتفضيل سياق الآية
                    # على التطابق المنفرد مع كلمة بعيدة أو متكررة.
                    context_bonus = 0.12 if (k == 1 and i > 1 and j > 1 and actions[(i - 1) * width + (j - 1)] in (3, 4, 5, 6, 7, 8)) else 0.0
                    score = prior_row[j - 1] + (2.0 * sim) + exact_bonus + context_bonus
                    if score > best_score:
                        best_score = score
                        best_action = 2 + k  # 3..6

            # كلمة واحدة في التفريغ قد تكون في الحقيقة كلمتين أو ثلاثًا.
            for k in (2, 3):
                if j >= k:
                    input_len = len(input_tokens[i - 1]["norm"])
                    ref_len = len("".join(ref_norm[j-k:j]))
                    threshold = 0.84 if k > 1 else (0.98 if min(input_len, ref_len) <= 2 else (0.82 if min(input_len, ref_len) <= 4 else 0.70))
                    length_ok = abs(input_len - ref_len) <= 1
                    if not length_ok:
                        continue
                    sim = similarity(i - 1, i, j - k, j)
                    if sim >= threshold:
                        prior_row = score_rows[i - 1]
                        exact_bonus = 0.30 if input_tokens[i - 1]["norm"] == "".join(ref_norm[j-k:j]) else 0.0
                        score = prior_row[j - k] + (2.0 * sim) + exact_bonus
                        if score > best_score:
                            best_score = score
                            best_action = 5 + k  # 7..8

            current[j] = best_score
            actions[base + j] = best_action

        # القفز: يستطيع القارئ أن يعيد الآية أو يرجع لموضع سابق (أو يتخطى للأمام) بدفع
        # غرامة ثابتة، فيبدأ "مرور" جديد بدل أن تُحشر الكلمات المكررة في غير موضعها.
        row_best_j = max(range(width), key=current.__getitem__)
        jump_floor = current[row_best_j] - JUMP_PENALTY
        jump_from[i] = row_best_j
        for j in range(width):
            if current[j] < jump_floor:
                current[j] = jump_floor
                actions[base + j] = 9

        score_rows[i] = current
        old_row = i - 4
        if old_row in score_rows:
            del score_rows[old_row]

    final_scores = score_rows[n]
    end_j = max(range(width), key=lambda j: final_scores[j])
    final_score = final_scores[end_j]

    events = {}  # بداية مجموعة الإدخال -> الكلمات المرجعية المصححة
    ref_positions = {}  # مواضع كلمات المرجع لربط كل كلمة برقم الآية
    consumed = set()
    boundaries = []     # أماكن بدء مرور جديد (قفزة في المصحف)
    matches = []        # (بداية مجموعة الإدخال، عدد كلماتها، مواضع المرجع)
    i, j = n, end_j
    matched_input = 0
    matched_groups = 0

    while i > 0:
        action = actions[i * width + j]
        if action == 9:
            boundaries.append(i)
            j = jump_from[i]
        elif action == 1:
            i -= 1
        elif action == 2:
            if j == 0:
                i -= 1
            else:
                j -= 1
        elif 3 <= action <= 6:
            k = action - 2
            start_i = i - k
            events[start_i] = [ref_original[j - 1]]
            ref_positions[start_i] = [j - 1]
            matches.append((start_i, k, [j - 1]))
            for pos in range(start_i, i):
                consumed.add(pos)
            matched_input += k
            matched_groups += 1
            i = start_i
            j -= 1
        elif action in (7, 8):
            k = action - 5
            start_i = i - 1
            events[start_i] = ref_original[j - k:j]
            ref_positions[start_i] = list(range(j - k, j))
            matches.append((start_i, 1, list(range(j - k, j))))
            consumed.add(start_i)
            matched_input += 1
            matched_groups += 1
            i -= 1
            j -= k
        else:
            # حماية من أي خلية غير مهيأة.
            i -= 1

    # مرور قصير ومنعزل وبعيد عن باقي التلاوة (مثل «أعوذ بالله من الشيطان» أو دعاء) غالبًا
    # تطابق عابر مع آية بعيدة وليس تلاوة؛ نعيده كلامًا غير مطابق بدل أن نلصقه بتلك الآية.
    passes = {}
    for m_start, m_k, m_pos in matches:
        p = passes.setdefault(bisect_right(sorted(boundaries), m_start), [0, m_pos[0], m_pos[-1], []])
        p[0] += len(m_pos)
        p[1] = min(p[1], m_pos[0])
        p[2] = max(p[2], m_pos[-1])
        p[3].append((m_start, m_k, m_pos))
    anchors = [p for p in passes.values() if p[0] >= MIN_ISOLATED_PASS_WORDS]
    if anchors:
        for p in list(passes.values()):
            if p[0] >= MIN_ISOLATED_PASS_WORDS:
                continue
            gap = min(max(0, p[1] - a[2], a[1] - p[2]) for a in anchors)
            if gap > PASS_NEAR_WORDS:
                for m_start, m_k, m_pos in p[3]:
                    matches.remove((m_start, m_k, m_pos))
                    events.pop(m_start, None)
                    ref_positions.pop(m_start, None)
                    for pos in range(m_start, m_start + m_k):
                        consumed.discard(pos)
                    matched_input -= m_k
                    matched_groups -= 1

    # الكلمات غير المطابقة تبقى قابلة للمراجعة، ولا تُحذف بصمت.
    for pos, token in enumerate(input_tokens):
        if pos not in consumed:
            events[pos] = [token["raw"]]
            ref_positions[pos] = []

    return {
        "events": events,
        "ref_positions": ref_positions,
        "consumed": consumed,
        "boundaries": sorted(boundaries),
        "matches": sorted(matches),
        "matched_input": matched_input,
        "matched_groups": matched_groups,
        "score": final_score,
        "coverage": matched_input / max(1, n),
        "surah": surah,
    }


def timestamp_to_seconds(timestamp):
    """تحويل [MM:SS] أو [HH:MM:SS] إلى ثوانٍ رقمية."""
    value = str(timestamp).replace(",", ".")
    parts = value.split(":")
    try:
        if len(parts) == 2:
            minutes, seconds = parts
            return float(minutes) * 60 + float(seconds)
        if len(parts) == 3:
            hours, minutes, seconds = parts
            return float(hours) * 3600 + float(minutes) * 60 + float(seconds)
    except ValueError:
        pass
    raise ValueError(f"صيغة التوقيت غير مفهومة: {timestamp}")


def format_seconds(seconds):
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}" if h else f"{m:02d}:{s:02d}.{ms:03d}"


# ---------------------------------------------------------------------------
# بناء المقاطع
#
# "المرور" (pass) = تلاوة متصلة تمشي للأمام في المصحف. كلما أعاد القارئ آية أو
# رجع لموضع سابق يبدأ مرور جديد. كل مرور يتحول إلى مقاطع (مقطع لكل آية)،
# ونص المقطع دائمًا يؤخذ من المصحف نفسه (متصل بلا ثغرات ولا كلمات دخيلة).
# ---------------------------------------------------------------------------
DISPLAY_MODES = ("smart", "part", "ayah")
SMART_FULL_RATIO = 0.8    # إن غطّى المقروء هذه النسبة من الآية تُعرض الآية كاملة
SNAP_STOP_MAX = 2         # أقصى كلمات تُضاف للوصول إلى موضع وقف قريب
SNAP_FIX_MAX = 4          # أقصى كلمات تُضاف لإكمال عبارة مقطوعة
UNMATCHED_SPLIT = 5       # كلمات غير مطابقة متتالية أكثر من هذا تقطع المقطع

# علامات يجوز الوقف عندها (ۖ ۗ ۘ ۚ ۛ)؛ أما ۙ (لا) فممنوع الوقف عندها.
STOP_OK_MARKS = set("\u06d6\u06d7\u06d8\u06da\u06db")

# كلمات وظيفية لا يصح قطع العبارة بعدها مباشرة (حروف جر/عطف/موصولات...).
NO_BREAK_AFTER = {
    "من", "في", "على", "الى", "عن", "ما", "لا", "ان", "لم", "لن", "ثم", "او",
    "بل", "قد", "هل", "كل", "بعد", "قبل", "بين", "مع", "عند", "حتى", "اذا",
    "اذ", "لو", "كي", "الذين", "الذي", "التي", "و", "ف", "ب", "ل", "ك", "يا",
    "انما", "ولا", "وما", "فلا", "فما", "ومن", "وان", "فان", "ليس", "كان",
}


def _tok_start(token):
    return timestamp_to_seconds(token["time"])


def _tok_end(token):
    return timestamp_to_seconds(token["end"]) if token.get("end") else None


def _ref_helpers(surah):
    """دوال مساعدة على المرجع: اسم السورة، مفتاح الآية، وحدود كل آية."""
    names = surah.get("surah_names")
    ayahs = surah.get("ayahs") or [None] * len(surah["original"])
    m = len(surah["original"])

    def sname(j):
        return names[j] if names and j < len(names) else surah["name"]

    def key(j):
        return (sname(j), ayahs[j])

    ayah_lo = [0] * m
    ayah_hi = [0] * m
    start = 0
    for j in range(m + 1):
        if j == m or key(j) != key(start):
            for t in range(start, j):
                ayah_lo[t], ayah_hi[t] = start, j - 1
            start = j
    return sname, key, ayah_lo, ayah_hi


def _is_genitive_allah(surah, j):
    """«ٱللَّهِ» بالكسر مضاف إليه؛ لا يصح فصلها عن المضاف قبلها (عهدَ | الله)."""
    if j < 0 or j >= len(surah["normalized"]):
        return False
    return surah["normalized"][j] == "الله" and surah["original"][j].endswith("\u0650")


def _bad_break_after(surah, j, ayah_hi):
    if j >= ayah_hi:
        return False
    if surah["normalized"][j] in NO_BREAK_AFTER:
        return True
    return _is_genitive_allah(surah, j + 1)


def _can_stop_after(marks, j):
    return any(ch in STOP_OK_MARKS for ch in (marks[j] if j < len(marks) else ""))


def _expand_range(surah, marks, lo, hi, ayah_lo, ayah_hi, mode):
    """يحدد المدى النهائي للنص المعروض داخل الآية حسب وضع العرض."""
    if mode == "ayah":
        return ayah_lo, ayah_hi
    if mode == "part":
        return lo, hi

    # الوضع الذكي: الجزء المقروء مع إكمال العبارة المقطوعة وتقريبه لأقرب وقف.
    steps = 0
    while hi < ayah_hi and steps < SNAP_FIX_MAX and _bad_break_after(surah, hi, ayah_hi):
        hi += 1
        steps += 1
    steps = 0
    while (lo > ayah_lo and steps < SNAP_FIX_MAX
           and (_is_genitive_allah(surah, lo) or surah["normalized"][lo - 1] in NO_BREAK_AFTER)):
        lo -= 1
        steps += 1
    for e in range(hi, min(ayah_hi, hi + SNAP_STOP_MAX) + 1):
        if e == ayah_hi or _can_stop_after(marks, e):
            hi = e
            break
    for s in range(lo, max(ayah_lo, lo - SNAP_STOP_MAX) - 1, -1):
        if s == ayah_lo or _can_stop_after(marks, s - 1):
            lo = s
            break
    if (hi - lo + 1) >= SMART_FULL_RATIO * (ayah_hi - ayah_lo + 1):
        return ayah_lo, ayah_hi
    return lo, hi


def _collect_groups(input_tokens, alignment):
    """يجمّع الكلمات المطابقة في مجموعات: (مرور، آية) متصلة."""
    surah = alignment["surah"]
    _, key, _, _ = _ref_helpers(surah)
    bounds = alignment.get("boundaries") or []
    groups = []
    cur = None
    prev_end_tok = None
    for start_i, k, positions in alignment.get("matches") or []:
        pid = bisect_right(bounds, start_i)
        t0 = _tok_start(input_tokens[start_i])
        t1 = _tok_end(input_tokens[start_i + k - 1])
        per = len(positions)
        gap_words = (start_i - prev_end_tok) if prev_end_tok is not None else 0
        for q, j in enumerate(positions):
            t = t0 if (per == 1 or t1 is None or t1 <= t0) else t0 + (t1 - t0) * q / per
            k_ayah = key(j)
            if (cur is None or cur["pid"] != pid or cur["key"] != k_ayah
                    or j <= cur["js"][-1] or (q == 0 and gap_words > UNMATCHED_SPLIT)):
                cur = {"pid": pid, "key": k_ayah, "js": [], "ts": [],
                       "first_tok": start_i, "last_tok": start_i + k - 1, "t_end": t1}
                groups.append(cur)
            cur["js"].append(j)
            cur["ts"].append(t)
            cur["last_tok"] = start_i + k - 1
            cur["t_end"] = t1
        prev_end_tok = start_i + k
    return groups


def summarize_passes(input_tokens, alignment):
    """ملخص المرور المكتشفة (للتقرير والواجهة): كل مرور = تلاوة متصلة في اتجاه واحد."""
    groups = _collect_groups(input_tokens, alignment)
    passes = {}
    for g in groups:
        p = passes.setdefault(g["pid"], {"start": g["ts"][0], "words": 0, "first_ref": g["js"][0],
                                         "last_ref": g["js"][-1], "ayahs": [], "surahs": []})
        p["words"] += len(g["js"])
        p["last_ref"] = g["js"][-1]
        name, ayah = g["key"]
        if ayah is not None:
            p["ayahs"].append(ayah)
            if name not in p["surahs"]:
                p["surahs"].append(name)
    return [passes[pid] for pid in sorted(passes)]


def count_repeats(pass_info):
    """عدد المرور التي رجعت فيها التلاوة إلى موضع سبق (إعادة/تكرار)."""
    repeats = 0
    for prev, cur in zip(pass_info, pass_info[1:]):
        if cur["first_ref"] <= prev["last_ref"]:
            repeats += 1
    return repeats


def build_json_segments(input_tokens, alignment, keep_unmatched=False, mode="smart",
                        merge_parts=True, absorb_repeats=False, keep_waqf=False):
    """إنشاء JSON بنفس بنية ملفات المقاطع: start/end/text/surah/ayah[/word_starts].

    mode:
      ayah  → الآية كاملة دائمًا.
      part  → الجزء المقروء فقط كما نُطق (من المصحف بتشكيله).
      smart → الجزء المقروء مع إكمال العبارة المقطوعة، وآية كاملة إن قاربت الكل.
    merge_parts   → جمع جزأين متتاليين من نفس الآية في مقطع واحد.
    absorb_repeats → التكرار داخل نص ظاهر بالفعل يُدمج فيه (يبقى النص ظاهرًا أثناء التكرار).
    keep_unmatched → الكلام خارج المصحف يظهر كمقاطع مستقلة ولا يُدخَل أبدًا داخل نص آية.
    keep_waqf     → إظهار علامات الوقف (ۖ ۗ ۚ ...).
    """
    if mode not in DISPLAY_MODES:
        raise ValueError(f"وضع العرض غير معروف: {mode}")
    if not input_tokens:
        return []
    surah = alignment["surah"]
    ref = surah["original"]
    marks = surah.get("marks") or [""] * len(ref)
    sname, _key, ayah_lo, ayah_hi = _ref_helpers(surah)

    groups = _collect_groups(input_tokens, alignment)
    items = []
    for g in groups:
        lo, hi = g["js"][0], g["js"][-1]
        rlo, rhi = _expand_range(surah, marks, lo, hi, ayah_lo[lo], ayah_hi[lo], mode)
        items.append({
            "kind": "q", "pid": g["pid"], "key": g["key"], "lo": rlo, "hi": rhi,
            "known": dict(zip(g["js"], g["ts"])), "start": g["ts"][0],
            "first_tok": g["first_tok"], "last_tok": g["last_tok"],
        })

    # الكلام خارج المصحف: مقاطع مستقلة، وما وقع بين كلمتين من نفس المقطع يُسقط (غطّاه ملء الثغرات).
    if keep_unmatched:
        consumed = alignment["consumed"]
        n = len(input_tokens)
        i = 0
        while i < n:
            if i in consumed:
                i += 1
                continue
            end = i
            while end < n and end not in consumed:
                end += 1
            inside = any(g["first_tok"] < i and g["last_tok"] >= end for g in groups)
            if not inside:
                run = input_tokens[i:end]
                starts = [round(_tok_start(t), 3) for t in run]
                item = {"kind": "u", "start": starts[0], "first_tok": i,
                        "text": " ".join(t["raw"] for t in run)}
                if len(run) > 1 and len(set(starts)) > 1:
                    item["word_starts"] = starts
                items.append(item)
            i = end

    items.sort(key=lambda it: it["first_tok"])

    # جمع الأجزاء المتتالية من نفس الآية + دمج التكرار داخل نص ظاهر.
    merged = []
    last_q = None
    for item in items:
        if item["kind"] == "q":
            prev = merged[-1] if merged else None
            if (merge_parts and prev is not None and prev["kind"] == "q" and prev["key"] == item["key"]
                    and ((item["pid"] == prev["pid"] and prev["lo"] < item["lo"] <= prev["hi"] + 1
                          and item["hi"] > prev["hi"])
                         or item["lo"] == prev["hi"] + 1)):
                prev["hi"] = max(prev["hi"], item["hi"])
                for j, t in item["known"].items():
                    prev["known"].setdefault(j, t)
                prev["last_tok"] = item["last_tok"]
                last_q = prev
                continue
            if (absorb_repeats and last_q is not None and last_q["key"] == item["key"]
                    and item["pid"] != last_q["pid"]
                    and last_q["lo"] <= item["lo"] and item["hi"] <= last_q["hi"]):
                continue
            last_q = item
        merged.append(item)
    items = merged
    if not items:
        return []

    # نص كل مقطع (من المصحف) وعدد كلماته.
    for item in items:
        if item["kind"] != "q":
            item["wcount"] = max(1, len(item["text"].split()))
            continue
        tokens = []
        for j in range(item["lo"], item["hi"] + 1):
            tokens.append((ref[j], j))
            if keep_waqf and marks[j]:
                tokens.append((marks[j], j))
        item["tokens"] = tokens
        item["text"] = " ".join(t for t, _ in tokens)
        item["wcount"] = len(tokens)

    # نهاية آخر مقطع: نهاية آخر مقطع SRT إن وُجدت، وإلا تقدير من متوسط الفواصل.
    last_token_time = max(_tok_start(t) for t in input_tokens)
    cue_ends = [_tok_end(t) for t in input_tokens if t.get("end")]
    if cue_ends:
        file_end = max(cue_ends)
    else:
        unique_times = sorted({_tok_start(t) for t in input_tokens})
        gaps = sorted(b - a for a, b in zip(unique_times, unique_times[1:]) if b > a)
        if gaps:
            middle = len(gaps) // 2
            tail = gaps[middle] if len(gaps) % 2 else (gaps[middle - 1] + gaps[middle]) / 2
            tail = min(10.0, max(0.5, tail))
        else:
            tail = 3.0
        file_end = last_token_time + tail
    file_end = max(file_end, last_token_time + 0.5)

    # لا يظهر مقطعان معًا: المقاطع التي تبدأ في نفس اللحظة تتقاسم الزمن بنسبة الكلمات.
    index = 0
    while index < len(items):
        group_end = index
        while group_end + 1 < len(items) and items[group_end + 1]["start"] == items[index]["start"]:
            group_end += 1
        start = items[index]["start"]
        window_end = next((it["start"] for it in items[group_end + 1:] if it["start"] > start), file_end)
        window_end = max(window_end, start + 0.3)
        group = items[index:group_end + 1]
        total = sum(it["wcount"] for it in group)
        done = 0
        for it in group:
            it["shared"] = len(group) > 1
            it["t0"] = start + (window_end - start) * done / total
            done += it["wcount"]
            it["t1"] = start + (window_end - start) * done / total
        index = group_end + 1

    segments = []
    for it in items:
        seg = {"start": round(it["t0"], 3), "end": round(it["t1"], 3), "text": it["text"]}
        if it["kind"] == "q":
            name, ayah = it["key"]
            seg["surah"] = name if ayah is not None else "غير محدد"
            seg["ayah"] = ayah
            ws = None if it["shared"] else _word_starts(it, seg["start"], seg["end"])
        else:
            seg["surah"], seg["ayah"] = "غير محدد", None
            ws = None if it["shared"] else it.get("word_starts")
        if ws and len(ws) == it["wcount"] and len(set(ws)) > 1:
            seg["word_starts"] = ws
        segments.append(seg)
    return segments


def _word_starts(item, seg_start, seg_end):
    """توقيت بداية كل كلمة معروضة: المطابقة بتوقيتها، والبقية بالاستيفاء بين جاراتها."""
    known = item["known"]
    known_js = sorted(known)
    times = {}
    last_known = known_js[-1]
    tail_count = 0
    for j in range(item["lo"], item["hi"] + 1):
        if j in known:
            times[j] = known[j]
            continue
        before = [x for x in known_js if x < j]
        after = [x for x in known_js if x > j]
        if before and after:
            b, a = before[-1], after[0]
            times[j] = known[b] + (known[a] - known[b]) * (j - b) / (a - b)
        elif after:
            times[j] = seg_start               # كلمات أُكملت قبل بداية المقروء
        else:
            tail_count += 1                    # كلمات أُكملت بعد نهاية المقروء
            step = min(0.45, max(0.15, (seg_end - known[last_known]) / (tail_count + 2)))
            times[j] = min(seg_end - 0.01, known[last_known] + step * (j - last_known))
    out = []
    running = seg_start
    for _, j in item["tokens"]:
        running = max(running, times[j])
        out.append(round(running, 3))
    return out


def render_corrected_text(input_tokens, alignment, keep_unmatched=False, **opts):
    """نسخة نصية للمراجعة: سطر لكل مقطع بنفس نتيجة JSON."""
    segments = build_json_segments(input_tokens, alignment, keep_unmatched=keep_unmatched, **opts)
    lines = [f"[{format_seconds(seg['start'])}] {seg['text']}" for seg in segments]
    return "\n".join(lines) + ("\n" if lines else "")


def build_report(input_tokens, alignment, untimed_lines):
    unmatched = [
        (token["time"], token["raw"], token["line"])
        for i, token in enumerate(input_tokens)
        if i not in alignment["consumed"]
    ]
    pass_info = summarize_passes(input_tokens, alignment)
    lines = ([f"تنبيه: {alignment['note']}", ""] if alignment.get("note") else []) + [
        f"السورة التي حققت أفضل تطابق: {alignment['surah']['display']}",
        f"نسبة الكلمات التي تمت محاذاتها: {alignment['coverage'] * 100:.1f}%",
        f"الكلمات التي تمت محاذاتها: {alignment['matched_input']} من {len(input_tokens)}",
        f"عدد مرات التكرار/الرجوع المكتشفة: {count_repeats(pass_info)}",
        "",
        "مسار التلاوة (كل سطر تلاوة متصلة؛ سطر جديد = رجوع أو قفز في المصحف):",
    ]
    for number, p in enumerate(pass_info, start=1):
        if p["ayahs"]:
            span = f"{p['ayahs'][0]}" if p["ayahs"][0] == p["ayahs"][-1] else f"{p['ayahs'][0]} → {p['ayahs'][-1]}"
            where = f"{'، '.join(p['surahs'])} آية {span}"
        else:
            where = "البسملة"
        lines.append(f"{number}. [{format_seconds(p['start'])}] {where} ({p['words']} كلمة)")
    lines.extend([
        "",
        "الكلمات التي لم تجد تطابقًا (لا تدخل داخل نص الآية؛ تظهر كمقاطع مستقلة فقط إن فعّلت الاحتفاظ بها):",
    ])
    if unmatched:
        lines.extend(f"السطر {line_no} | [{time}] {word}" for time, word, line_no in unmatched)
    else:
        lines.append("لا توجد كلمات غير مطابقة.")
    if untimed_lines:
        lines.extend(["", "أسطر لم تحتوي على توقيت ولم تدخل في التصحيح:"])
        lines.extend(f"السطر {line_no}: {line}" for line_no, line in untimed_lines)
    return "\n".join(lines) + "\n"


def unique_output_path(input_path, output_ext=None, suffix="_مصحح"):
    folder, filename = os.path.split(input_path)
    stem, source_ext = os.path.splitext(filename)
    ext = output_ext or source_ext or ".txt"
    candidate = os.path.join(folder, stem + suffix + ext)
    counter = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem}{suffix}_{counter}{ext}")
        counter += 1
    return candidate


def combine_selected_surahs(selected_surahs):
    """دمج السور المختارة بترتيب المصحف لملفات التفريغ التي تنتقل بين سور."""
    if len(selected_surahs) == 1:
        return selected_surahs[0]

    combined = {
        "order": selected_surahs[0]["order"],
        "printed_num": selected_surahs[0]["printed_num"],
        "name": "السور المحددة",
        "display": " + ".join(s["name"] for s in selected_surahs),
        "original": [],
        "normalized": [],
        "ayahs": [],
        "marks": [],
        "surah_names": [],
    }
    for surah in sorted(selected_surahs, key=lambda item: item["order"]):
        combined["original"].extend(surah["original"])
        combined["normalized"].extend(surah["normalized"])
        combined["ayahs"].extend(surah.get("ayahs", [None] * len(surah["original"])))
        combined["marks"].extend(surah.get("marks", [""] * len(surah["original"])))
        combined["surah_names"].extend([surah["name"]] * len(surah["original"]))
    return combined


SHINGLE_SIZE = 8


def detect_surahs(input_tokens, surahs, min_share=0.06):
    """اكتشاف السور المحتملة من التفريغ نفسه بمطابقة مقاطع حروف (8 حروف) مع كل السور.

    الكلمات المشتركة بين سور كثيرة (مثل البسملة) يقل وزنها، فتبرز السور الفريدة.
    """
    text = "".join(t["norm"] for t in input_tokens)
    if len(text) < SHINGLE_SIZE:
        return []
    grams = {text[p:p + SHINGLE_SIZE] for p in range(len(text) - SHINGLE_SIZE + 1)}
    found = {}
    for surah in surahs:
        ref = "".join(surah["normalized"])
        for p in range(len(ref) - SHINGLE_SIZE + 1):
            gram = ref[p:p + SHINGLE_SIZE]
            if gram in grams:
                found.setdefault(gram, set()).add(surah["order"])
    scores = {}
    for orders in found.values():
        weight = 1.0 / len(orders)
        for order in orders:
            scores[order] = scores.get(order, 0.0) + weight
    needed = max(3.0, min_share * len(grams))
    return [s for s in surahs if scores.get(s["order"], 0.0) >= needed]


def align_with_fallback(input_tokens, selected_surahs, all_surahs=None, min_coverage=0.6):
    """المحاذاة مع السور المختارة؛ وإن كان التطابق ضعيفًا (اختيار سورة خاطئة غالبًا)
    تُكتشف السور الصحيحة تلقائيًا وتُعاد المحاذاة، ويُعتمد الأفضل."""
    best = align_to_surah(input_tokens, combine_selected_surahs(selected_surahs))
    best["note"] = None
    if all_surahs and best["coverage"] < min_coverage:
        detected = detect_surahs(input_tokens, all_surahs)
        chosen = {s["order"] for s in selected_surahs}
        if detected and {s["order"] for s in detected} != chosen:
            try:
                alt = align_to_surah(input_tokens, combine_selected_surahs(detected))
            except ValueError:
                alt = None
            if alt and alt["coverage"] > best["coverage"]:
                alt["note"] = (
                    f"التطابق مع السور المختارة ضعيف ({best['coverage'] * 100:.0f}%)، "
                    f"فتم اكتشاف السور تلقائيًا: {alt['surah']['display']}"
                )
                return alt
    return best


def process_one_file(path, selected_surahs, keep_unmatched=False, all_surahs=None, **display_opts):
    content = read_text_file(path)
    input_tokens, untimed_lines = parse_timestamped_transcript(content)
    if not input_tokens:
        raise ValueError(f"الملف لا يحتوي أسطرًا بتوقيت مثل [00:00] أو 00:00:01,800 --> 00:00:04,720:\n{path}")

    best = align_with_fallback(input_tokens, selected_surahs, all_surahs)

    corrected = render_corrected_text(input_tokens, best, keep_unmatched=keep_unmatched, **display_opts)
    json_segments = build_json_segments(input_tokens, best, keep_unmatched=keep_unmatched, **display_opts)
    report = build_report(input_tokens, best, untimed_lines)

    # JSON هو الملف الأساسي بنفس البنية التي أرسلها المستخدم، مع TXT إضافي للمراجعة.
    json_path = unique_output_path(path, output_ext=".json")
    text_path = unique_output_path(path, output_ext=".txt")
    report_path = unique_output_path(path, output_ext="_تقرير.txt", suffix="_مصحح")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(json_segments, f, ensure_ascii=False, indent=2)
    with open(text_path, "w", encoding="utf-8") as f:
        f.write(corrected)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)
    return json_path, text_path, report_path, best


def choose_surahs(root, surahs):
    win = tk.Toplevel(root)
    win.title("اختر السورة أو السور")
    win.geometry("570x650")
    win.transient(root)
    win.grab_set()

    result = {"selected": None}
    tk.Label(win, text="حدد السورة التي ينتمي إليها التفريغ", font=("Tahoma", 13, "bold")).pack(pady=(12, 4))
    tk.Label(win, text="يمكن تحديد أكثر من سورة باستخدام Ctrl أو Shift؛ تحديد سورة واحدة أدق وأسرع.", font=("Tahoma", 10)).pack(pady=(0, 8))

    search_var = tk.StringVar()
    search_frame = tk.Frame(win)
    search_frame.pack(fill="x", padx=12, pady=5)
    tk.Label(search_frame, text="بحث:").pack(side="right", padx=5)
    search_entry = tk.Entry(search_frame, textvariable=search_var, justify="right")
    search_entry.pack(side="right", fill="x", expand=True)

    list_frame = tk.Frame(win)
    list_frame.pack(fill="both", expand=True, padx=12, pady=6)
    scrollbar = tk.Scrollbar(list_frame)
    scrollbar.pack(side="left", fill="y")
    listbox = tk.Listbox(list_frame, selectmode=tk.EXTENDED, yscrollcommand=scrollbar.set,
                         font=("Tahoma", 11), activestyle="dotbox", exportselection=False)
    listbox.pack(side="right", fill="both", expand=True)
    scrollbar.config(command=listbox.yview)

    visible_surahs = []
    selected_orders = set()

    def sync_visible_selection():
        visible_orders = {s["order"] for s in visible_surahs}
        current_orders = {
            visible_surahs[i]["order"] for i in listbox.curselection()
            if i < len(visible_surahs)
        }
        selected_orders.difference_update(visible_orders)
        selected_orders.update(current_orders)

    def refresh_list(*_):
        nonlocal visible_surahs
        sync_visible_selection()
        query = search_var.get().strip()
        visible_surahs = [s for s in surahs if not query or query in s["display"]]
        listbox.delete(0, tk.END)
        for surah in visible_surahs:
            listbox.insert(tk.END, surah["display"])
        for i, surah in enumerate(visible_surahs):
            if surah["order"] in selected_orders:
                listbox.selection_set(i)

    def selection_changed(_event=None):
        sync_visible_selection()

    listbox.bind("<<ListboxSelect>>", selection_changed)
    search_var.trace_add("write", refresh_list)
    refresh_list()

    button_frame = tk.Frame(win)
    button_frame.pack(fill="x", padx=12, pady=12)

    def select_visible():
        listbox.selection_set(0, tk.END)
        sync_visible_selection()

    def clear_selection():
        selected_orders.clear()
        listbox.selection_clear(0, tk.END)

    def accept():
        sync_visible_selection()
        result["selected"] = [s for s in surahs if s["order"] in selected_orders]
        if not result["selected"]:
            messagebox.showwarning("تنبيه", "اختر سورة واحدة على الأقل.", parent=win)
            return
        win.destroy()

    tk.Button(button_frame, text="تحديد الظاهر", command=select_visible).pack(side="right", padx=4)
    tk.Button(button_frame, text="إلغاء التحديد", command=clear_selection).pack(side="right", padx=4)
    tk.Button(button_frame, text="متابعة", command=accept, width=12).pack(side="left", padx=4)
    win.protocol("WM_DELETE_WINDOW", lambda: (result.update(selected=None), win.destroy()))
    root.wait_window(win)
    return result["selected"]


def main():
    if tk is None:
        raise RuntimeError("مكتبة Tkinter غير متاحة؛ استخدم وظائف الفلترة من لوحة الفيديو.")
    # نافذة رئيسية ظاهرة دائمًا؛ لا نخفي Tk قبل فتح نوافذ اختيار الملفات.
    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("570x265")
    root.resizable(False, False)
    root.configure(bg="#f4f6f8")

    try:
        root.attributes("-topmost", True)
        root.after(900, lambda: root.attributes("-topmost", False))
    except tk.TclError:
        pass

    tk.Label(
        root, text="مصحح التفريغ القرآني الذكي",
        font=("Tahoma", 17, "bold"), bg="#f4f6f8", fg="#17324d"
    ).pack(pady=(18, 8))

    tk.Label(
        root,
        text="المرجع الثابت: quran-uthmani.sql  |  ملف التفريغ TXT",
        font=("Tahoma", 11, "bold"), bg="#f4f6f8", fg="#263238"
    ).pack(pady=3)

    tk.Label(
        root,
        text="اضغط الزر لبدء اختيار ملف التفريغ. يمكنك إضافة ملف ثانٍ اختياريًا،\nثم تختار السورة أو السور قبل بدء التصحيح.",
        font=("Tahoma", 10), bg="#f4f6f8", fg="#455a64", justify="center"
    ).pack(pady=8)

    status_var = tk.StringVar(value="جاهز. لم يبدأ التصحيح بعد.")
    status_label = tk.Label(
        root, textvariable=status_var, font=("Tahoma", 9),
        bg="#f4f6f8", fg="#455a64", wraplength=520, justify="center"
    )
    status_label.pack(pady=(3, 10))

    # نقرأ المرجع عند فتح البرنامج، ونُظهر أي مشكلة في النافذة بدل أن يظل البرنامج صامتًا.
    surahs = None
    reference_error = None
    if not os.path.isfile(ARQURAN_PATH):
        reference_error = (
            "لم أجد quran-uthmani.sql بجانب ملف الأداة.\n"
            "ضع الملفين في نفس المجلد ثم افتح الأداة مرة أخرى."
        )
    else:
        try:
            surahs = load_surahs(ARQURAN_PATH)
        except Exception as exc:
            reference_error = f"تعذر قراءة quran-uthmani.sql: {exc}"

    def launch_workflow():
        if reference_error:
            messagebox.showerror("مشكلة في ملف المرجع", reference_error, parent=root)
            status_var.set("تعذر البدء: راجع مكان ملف quran-uthmani.sql أو محتواه.")
            return

        try:
            root.lift()
            root.focus_force()
            try:
                root.attributes("-topmost", True)
                root.update_idletasks()
                root.after(500, lambda: root.attributes("-topmost", False))
            except tk.TclError:
                pass

            messagebox.showinfo(
                APP_TITLE,
                "تنبيه قبل البدء:\n\n"
                "سيتم استخدام quran-uthmani.sql الموجود بجانب الأداة كمرجع ثابت.\n"
                "اختر ملف التفريغ الأول، ويمكنك إضافة ملف TXT ثاني اختياريًا.\n"
                "بعد ذلك حدد السورة أو السور التي ينتمي إليها التفريغ.\n\n"
                "سيتم إنشاء ملف JSON بنفس شكل النموذج، وملف TXT للمراجعة، وتقرير منفصل.\n"
                "لن يتم استبدال الملفات الأصلية.",
                parent=root
            )

            first_path = filedialog.askopenfilename(
                parent=root,
                title="اختر ملف التفريغ الأول (مطلوب)",
                filetypes=[("ملفات التفريغ", "*.txt *.srt"), ("كل الملفات", "*.*")]
            )
            if not first_path:
                status_var.set("لم يتم اختيار ملف. البرنامج جاهز للمحاولة مرة أخرى.")
                return

            second_path = None
            if messagebox.askyesno(
                "ملف ثانٍ اختياري",
                "هل تريد إضافة ملف TXT ثانٍ للتصحيح أيضًا؟",
                parent=root
            ):
                second_path = filedialog.askopenfilename(
                    parent=root,
                    title="اختر ملف التفريغ الثاني (اختياري)",
                    filetypes=[("ملفات التفريغ", "*.txt *.srt"), ("كل الملفات", "*.*")]
                ) or None
                if second_path and os.path.abspath(second_path) == os.path.abspath(first_path):
                    second_path = None
                    messagebox.showinfo(
                        "تنبيه", "الملف الثاني هو نفس الملف الأول، لذلك سيتم تجاهله.", parent=root
                    )

            status_var.set("اختر السورة أو السور التي يحتويها التفريغ...")
            root.update_idletasks()
            selected_surahs = choose_surahs(root, surahs)
            if not selected_surahs:
                status_var.set("تم إلغاء اختيار السور. البرنامج جاهز للمحاولة مرة أخرى.")
                return

            files = [first_path] + ([second_path] if second_path else [])
            surah_names = "، ".join(s["display"] for s in selected_surahs)
            files_text = "\n".join(os.path.basename(p) for p in files)
            confirmed = messagebox.askyesno(
                "تأكيد بدء التصحيح",
                f"السور المحددة:\n{surah_names}\n\nالملفات:\n{files_text}\n\n"
                "سيتم حفظ ملف JSON المصحح وملف TXT للمراجعة بجانب كل ملف، ولن يتم تغيير الأصل.\n"
                "هل أبدأ الآن؟",
                parent=root
            )
            if not confirmed:
                status_var.set("لم يبدأ التصحيح. يمكنك المحاولة مرة أخرى.")
                return

            keep_unmatched = messagebox.askyesno(
                "الكلمات غير المطابقة",
                "هل تريد الاحتفاظ بالكلمات التي لم أجد لها تطابقًا؟\n\n"
                "نعم: تبقى كما هي وتظهر في التقرير.\n"
                "لا: تُحذف من النسخة المصححة وتظل مسجلة في التقرير.",
                parent=root
            )

            status_var.set("جاري التصحيح الآن... لا تغلق البرنامج.")
            root.update_idletasks()

            results = []
            errors = []
            for path in files:
                try:
                    json_path, text_path, report_path, alignment = process_one_file(
                        path, selected_surahs, keep_unmatched=keep_unmatched, all_surahs=surahs
                    )
                    results.append(
                        f"{os.path.basename(path)}\n"
                        f"السورة الأقرب: {alignment['surah']['display']}\n"
                        f"نسبة المحاذاة: {alignment['coverage'] * 100:.1f}%\n"
                        f"ملف JSON المصحح: {json_path}\n"
                        f"ملف TXT للمراجعة: {text_path}\n"
                        f"التقرير: {report_path}"
                    )
                except Exception as exc:
                    errors.append(f"{os.path.basename(path)}: {exc}")

            summary = "\n\n".join(results) if results else "لم يتم إنشاء أي ملف."
            if errors:
                summary += "\n\nأخطاء:\n" + "\n".join(errors)
            status_var.set("انتهى التصحيح. ستجد الملفات الجديدة بجانب الملفات الأصلية.")
            messagebox.showinfo("انتهى التصحيح", summary, parent=root)

        except Exception as exc:
            status_var.set("حدث خطأ أثناء تجهيز التصحيح.")
            messagebox.showerror("خطأ غير متوقع", str(exc), parent=root)

    button = tk.Button(
        root, text="اختيار ملف التفريغ وبدء التجهيز",
        command=launch_workflow, font=("Tahoma", 12, "bold"),
        bg="#176b52", fg="white", activebackground="#12543f",
        activeforeground="white", padx=18, pady=9, cursor="hand2"
    )
    button.pack(pady=(0, 12))

    if reference_error:
        status_var.set("مشكلة في المرجع: " + reference_error)
        button.configure(state="disabled")

    tk.Label(
        root, text="إغلاق البرنامج من علامة × أعلى النافذة",
        font=("Tahoma", 8), bg="#f4f6f8", fg="#78909c"
    ).pack(pady=(0, 8))

    root.mainloop()


if __name__ == "__main__":
    main()

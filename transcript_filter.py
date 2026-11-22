# -*- coding: utf-8 -*-
"""مصحح التفريغ القرآني بالتوقيتات اعتمادًا على ARQURAN.TXT.

ضع هذا الملف بجانب ARQURAN.TXT ثم شغّله ببايثون 3.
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
from difflib import SequenceMatcher
from functools import lru_cache

APP_TITLE = "مصحح التفريغ القرآني الذكي"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ARQURAN_PATH = os.path.join(SCRIPT_DIR, "ARQURAN.TXT")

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
        "ى": "ي", "ؤ": "و", "ئ": "ي", "ة": "ه",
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


def load_surahs(arquran_path):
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
            f"لم أتمكن من استخراج السور كاملة من ARQURAN.TXT (وجدت {len(headers)} عنوانًا فقط)."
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
        })

    if len(surahs) != 114:
        raise ValueError(f"عدد السور المقروءة غير صحيح: {len(surahs)}")
    return surahs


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
        direct = SequenceMatcher(None, left, right, autojunk=False).ratio()
        phonetic_map = str.maketrans({"ث": "س", "ذ": "ز", "ظ": "ض"})
        phonetic_left = left.translate(phonetic_map)
        phonetic_right = right.translate(phonetic_map)
        phonetic = SequenceMatcher(None, phonetic_left, phonetic_right, autojunk=False).ratio()
        # لا نعتمد التحويل الصوتي وحده؛ يبقى الرسم الأصلي هو الأساس.
        return (direct * 0.78) + (phonetic * 0.22)

    return similarity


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
                sim = similarity(i - k, i, j - 1, j)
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
                if sim >= threshold and length_ok and fragments_ok:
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
                    sim = similarity(i - 1, i, j - k, j)
                    input_len = len(input_tokens[i - 1]["norm"])
                    ref_len = len("".join(ref_norm[j-k:j]))
                    threshold = 0.84 if k > 1 else (0.98 if min(input_len, ref_len) <= 2 else (0.82 if min(input_len, ref_len) <= 4 else 0.70))
                    length_ok = abs(input_len - ref_len) <= 1
                    if sim >= threshold and length_ok:
                        prior_row = score_rows[i - 1]
                        exact_bonus = 0.30 if input_tokens[i - 1]["norm"] == "".join(ref_norm[j-k:j]) else 0.0
                        score = prior_row[j - k] + (2.0 * sim) + exact_bonus
                        if score > best_score:
                            best_score = score
                            best_action = 5 + k  # 7..8

            current[j] = best_score
            actions[base + j] = best_action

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
    i, j = n, end_j
    matched_input = 0
    matched_groups = 0

    while i > 0:
        action = actions[i * width + j]
        if action == 1:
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
            consumed.add(start_i)
            matched_input += 1
            matched_groups += 1
            i -= 1
            j -= k
        else:
            # حماية من أي خلية غير مهيأة.
            i -= 1

    # الكلمات غير المطابقة تبقى قابلة للمراجعة، ولا تُحذف بصمت.
    for pos, token in enumerate(input_tokens):
        if pos not in consumed:
            events[pos] = [token["raw"]]
            ref_positions[pos] = []

    return {
        "events": events,
        "ref_positions": ref_positions,
        "consumed": consumed,
        "matched_input": matched_input,
        "matched_groups": matched_groups,
        "score": final_score,
        "coverage": matched_input / max(1, n),
        "surah": surah,
    }


def render_corrected_text(input_tokens, alignment, keep_unmatched=True):
    events = alignment["events"]
    consumed = alignment["consumed"]
    lines = []
    for index, token in enumerate(input_tokens):
        if index in consumed and index not in events:
            continue
        words = events.get(index, [])
        if not words:
            continue
        # الأحداث المحفوظة للكلمات غير المطابقة تكون كلمة خام واحدة.
        if not keep_unmatched and index not in consumed:
            continue
        phrase = " ".join(words).strip()
        if not phrase:
            continue
        timestamp = token["time"]
        if lines and lines[-1][0] == timestamp:
            lines[-1][1].append(phrase)
        else:
            lines.append((timestamp, [phrase]))
    return "\n".join(f"[{time}] {' '.join(parts)}" for time, parts in lines) + ("\n" if lines else "")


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


def build_json_segments(input_tokens, alignment, keep_unmatched=True):
    """إنشاء JSON بنفس بنية ملفات المقاطع: start/end/text/surah/ayah.

    - الكلمات غير المطابقة (مثل تكرار القارئ) تتبع آية جاراتها بدل أن تصنع مقطعًا
      منفصلًا يتداخل مع غيره في نفس الوقت.
    - لا يوجد مقطعان يظهران معًا: إذا بدأ أكثر من مقطع في نفس التوقيت يُقسَّم
      الزمن بينهم بنسبة عدد الكلمات.
    """
    events = alignment["events"]
    ref_positions = alignment["ref_positions"]
    consumed = alignment["consumed"]
    surah = alignment["surah"]
    ref_ayahs = surah.get("ayahs", [])

    units = []
    for index, token in enumerate(input_tokens):
        if index in consumed and index not in events:
            continue
        words = events.get(index, [])
        if not words:
            continue
        if index not in consumed and not keep_unmatched:
            continue

        positions = ref_positions.get(index, [])
        if positions and len(positions) == len(words):
            for word, ref_index in zip(words, positions):
                ayah = ref_ayahs[ref_index] if ref_index < len(ref_ayahs) else None
                ref_surah_names = surah.get("surah_names")
                word_surah = (
                    ref_surah_names[ref_index]
                    if ref_surah_names and ref_index < len(ref_surah_names)
                    else surah["name"]
                )
                units.append({
                    "time": timestamp_to_seconds(token["time"]),
                    "text": word,
                    "surah": word_surah if ayah is not None else "غير محدد",
                    "ayah": ayah,
                    "matched": True,
                })
        else:
            for word in words:
                units.append({
                    "time": timestamp_to_seconds(token["time"]),
                    "text": word,
                    "surah": "غير محدد",
                    "ayah": None,
                    "matched": False,
                })

    # الكلمة غير المطابقة تأخذ آية الكلمة المطابقة السابقة (أو التالية إن كانت في البداية).
    last_key = None
    for unit in units:
        if unit["matched"]:
            last_key = (unit["surah"], unit["ayah"]) if unit["ayah"] is not None else None
        elif last_key:
            unit["surah"], unit["ayah"] = last_key
    next_key = None
    for unit in reversed(units):
        if unit["matched"]:
            next_key = (unit["surah"], unit["ayah"]) if unit["ayah"] is not None else None
        elif unit["ayah"] is None and next_key:
            unit["surah"], unit["ayah"] = next_key

    segments = []
    for unit in units:
        key = (unit["surah"], unit["ayah"])
        n_words = max(1, len(unit["text"].split()))
        if segments and (segments[-1]["surah"], segments[-1]["ayah"]) == key:
            segments[-1]["text"] += " " + unit["text"]
            segments[-1]["word_starts"].extend([round(unit["time"], 3)] * n_words)
        else:
            segments.append({
                "start": round(unit["time"], 3),
                "end": None,
                "text": unit["text"],
                "surah": unit["surah"],
                "ayah": unit["ayah"],
                "word_starts": [round(unit["time"], 3)] * n_words,
            })

    if not segments:
        return []

    # نهاية آخر مقطع: نهاية آخر مقطع SRT إن وُجدت، وإلا تقدير من متوسط الفواصل.
    last_token_time = max(timestamp_to_seconds(t["time"]) for t in input_tokens)
    cue_ends = [timestamp_to_seconds(t["end"]) for t in input_tokens if t.get("end")]
    if cue_ends:
        file_end = max(cue_ends)
    else:
        unique_times = sorted({timestamp_to_seconds(t["time"]) for t in input_tokens})
        gaps = sorted(b - a for a, b in zip(unique_times, unique_times[1:]) if b > a)
        if gaps:
            middle = len(gaps) // 2
            tail_duration = gaps[middle] if len(gaps) % 2 else (gaps[middle - 1] + gaps[middle]) / 2
            tail_duration = min(10.0, max(0.5, tail_duration))
        else:
            tail_duration = 3.0
        file_end = last_token_time + tail_duration
    file_end = max(file_end, last_token_time + 0.5)

    # المقاطع المتتالية التي تبدأ في نفس اللحظة تتقاسم الزمن حتى لا تتداخل.
    index = 0
    while index < len(segments):
        group_end = index
        while (group_end + 1 < len(segments)
               and segments[group_end + 1]["start"] == segments[index]["start"]):
            group_end += 1
        start = segments[index]["start"]
        window_end = next(
            (item["start"] for item in segments[group_end + 1:] if item["start"] > start),
            file_end,
        )
        window_end = max(window_end, start + 0.3)
        group = segments[index:group_end + 1]
        if len(group) > 1:   # توقيتات الكلمات هنا مشتركة (متطابقة) فلا فائدة منها
            for item in group:
                item.pop("word_starts", None)
        weights = [max(1, len(item["text"].split())) for item in group]
        total = sum(weights)
        done = 0
        for item, weight in zip(group, weights):
            item["start"] = round(start + (window_end - start) * done / total, 3)
            done += weight
            item["end"] = round(start + (window_end - start) * done / total, 3)
        index = group_end + 1
    for item in segments:
        ws = item.get("word_starts")
        if ws is not None and (len(ws) != len(item["text"].split()) or len(set(ws)) < 2):
            item.pop("word_starts", None)
    return segments


def build_report(input_tokens, alignment, untimed_lines):
    unmatched = [
        (token["time"], token["raw"], token["line"])
        for i, token in enumerate(input_tokens)
        if i not in alignment["consumed"]
    ]
    lines = ([f"تنبيه: {alignment['note']}", ""] if alignment.get("note") else []) + [
        f"السورة التي حققت أفضل تطابق: {alignment['surah']['display']}",
        f"نسبة الكلمات التي تمت محاذاتها: {alignment['coverage'] * 100:.1f}%",
        f"الكلمات التي تمت محاذاتها: {alignment['matched_input']} من {len(input_tokens)}",
        "",
        "الكلمات التي لم تجد تطابقًا (تم إبقاؤها كما هي في الملف المصحح افتراضيًا):",
    ]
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
        "surah_names": [],
    }
    for surah in sorted(selected_surahs, key=lambda item: item["order"]):
        combined["original"].extend(surah["original"])
        combined["normalized"].extend(surah["normalized"])
        combined["ayahs"].extend(surah.get("ayahs", [None] * len(surah["original"])))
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


def process_one_file(path, selected_surahs, keep_unmatched=True, all_surahs=None):
    content = read_text_file(path)
    input_tokens, untimed_lines = parse_timestamped_transcript(content)
    if not input_tokens:
        raise ValueError(f"الملف لا يحتوي أسطرًا بتوقيت مثل [00:00] أو 00:00:01,800 --> 00:00:04,720:\n{path}")

    best = align_with_fallback(input_tokens, selected_surahs, all_surahs)

    corrected = render_corrected_text(input_tokens, best, keep_unmatched=keep_unmatched)
    json_segments = build_json_segments(input_tokens, best, keep_unmatched=keep_unmatched)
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
        text="المرجع الثابت: ARQURAN.TXT  |  ملف التفريغ TXT",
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
            "لم أجد ARQURAN.TXT بجانب ملف الأداة.\n"
            "ضع الملفين في نفس المجلد ثم افتح الأداة مرة أخرى."
        )
    else:
        try:
            surahs = load_surahs(ARQURAN_PATH)
        except Exception as exc:
            reference_error = f"تعذر قراءة ARQURAN.TXT: {exc}"

    def launch_workflow():
        if reference_error:
            messagebox.showerror("مشكلة في ملف المرجع", reference_error, parent=root)
            status_var.set("تعذر البدء: راجع مكان ملف ARQURAN.TXT أو محتواه.")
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
                "سيتم استخدام ARQURAN.TXT الموجود بجانب الأداة كمرجع ثابت.\n"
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

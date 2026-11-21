"""
تفريغ الصوت تلقائيًا (Whisper عبر faster-whisper) مع توقيت لكل كلمة.

الناتج يُحوَّل إلى SRT (كلمة لكل مقطع) ليدخل مباشرة في أداة الفلترة القرآنية
بدقة توقيت الكلمة الواحدة، أو يُحوَّل إلى JSON مباشرة (بدون فلترة).
"""
import gc
import os
from typing import Callable, Dict, List, Optional

# الموديلات المتاحة في الواجهة (الأول = الافتراضي = الأعلى جودة)
MODELS: Dict[str, str] = {
    "large-v3": "large-v3 — أعلى جودة (الأبطأ، يحتاج ~3GB رام)",
    "large-v3-turbo": "large-v3-turbo — جودة قريبة وأسرع بكثير",
    "medium": "medium — أخف وأسرع، جودة أقل",
}
DEFAULT_MODEL = "large-v3"


def is_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _load_model(name: str, models_dir: str, cpu_threads: int):
    from faster_whisper import WhisperModel
    os.makedirs(models_dir, exist_ok=True)
    # int8 على المعالج: أقل رام وأسرع بكثير مع فرق جودة شبه معدوم.
    return WhisperModel(name, device="cpu", compute_type="int8",
                        cpu_threads=cpu_threads, download_root=models_dir)


def transcribe_words(
    audio_path: str,
    model_name: str,
    models_dir: str,
    duration: float,
    cpu_threads: int = 0,
    vad: bool = True,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    model_loader: Callable = _load_model,
) -> Dict:
    """يرجع {"words": [...], "segments": [...], "language": ..}. كل كلمة: word/start/end."""
    progress = progress_cb or (lambda pct, msg: None)

    progress(2, "جاري تحميل النموذج (أول مرة قد يستغرق عدة دقائق للتنزيل)...")
    model = model_loader(model_name, models_dir, cpu_threads)
    try:
        progress(8, "بدأ تحويل الصوت إلى نص...")
        segments, info = model.transcribe(
            audio_path,
            language="ar",
            task="transcribe",
            beam_size=5,
            best_of=5,
            temperature=[0.0, 0.2, 0.4],
            word_timestamps=True,
            # التلاوة فيها تكرار كثير؛ هذا الخيار يمنع الدخول في حلقة تكرار/هلوسة.
            condition_on_previous_text=False,
            hallucination_silence_threshold=2.0,
            vad_filter=vad,
            vad_parameters={"min_silence_duration_ms": 700, "speech_pad_ms": 300},
        )

        words: List[Dict] = []
        segs: List[Dict] = []
        last_start = 0.0
        for seg in segments:  # مولّد: يعالج أثناء التكرار
            seg_text = (seg.text or "").strip()
            if seg_text:
                segs.append({"start": round(float(seg.start), 3),
                             "end": round(float(seg.end), 3), "text": seg_text})
            for w in (seg.words or []):
                text = (w.word or "").strip()
                if not text:
                    continue
                start = max(float(w.start), last_start)   # ترتيب زمني غير متراجع
                end = max(float(w.end), start + 0.02)
                words.append({"word": text, "start": round(start, 3), "end": round(end, 3)})
                last_start = start
            if duration > 0:
                pct = 8 + int(min(1.0, float(seg.end) / duration) * 90)
                progress(min(98, pct), f"جاري التفريغ: {len(words)} كلمة حتى الآن...")
    finally:
        del model
        gc.collect()   # تحرير الرام بعد الانتهاء حتى لا تُحسب عليك أثناء الخمول

    return {"words": words, "segments": segs, "language": getattr(info, "language", "ar")}


def _srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def words_to_srt(words: List[Dict]) -> str:
    """مقطع SRT لكل كلمة بتوقيتها الدقيق (تقرؤه أداة الفلترة كما هو)."""
    blocks = []
    for i, w in enumerate(words, start=1):
        blocks.append(f"{i}\n{_srt_time(w['start'])} --> {_srt_time(w['end'])}\n{w['word']}\n")
    return "\n".join(blocks)


def words_to_json_segments(words: List[Dict], segments: List[Dict], words_per_segment: int = 0) -> List[Dict]:
    """نفس بنية أداة نصوص.py: إما مقاطع Whisper كما هي، أو تقسيم كل N كلمة."""
    out: List[Dict] = []
    if words_per_segment and words_per_segment > 0:
        for i in range(0, len(words), words_per_segment):
            chunk = words[i:i + words_per_segment]
            out.append({
                "start": chunk[0]["start"],
                "end": chunk[-1]["end"],
                "text": " ".join(w["word"] for w in chunk).strip(),
                "surah": "غير محدد",
                "ayah": None,
            })
    else:
        for seg in segments:
            out.append({"start": seg["start"], "end": seg["end"], "text": seg["text"],
                        "surah": "غير محدد", "ayah": None})
    return out

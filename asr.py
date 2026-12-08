"""
تفريغ الصوت تلقائيًا (Whisper عبر faster-whisper) مع توقيت لكل كلمة.

الناتج يُحوَّل إلى SRT (كلمة لكل مقطع) ليدخل مباشرة في أداة الفلترة القرآنية
بدقة توقيت الكلمة الواحدة، أو يُحوَّل إلى JSON مباشرة (بدون فلترة).
"""
import gc
import os
import subprocess
from bisect import bisect_left
from typing import Callable, Dict, List, Optional

# موديلات محلية (محوّلة أثناء البناء) تُعرض فقط إن وُجدت فعلًا
LOCAL_MODELS = {"quran-base"}
_MODELS_DIR_ENV = os.getenv("MODELS_DIR", "/opt/models")

# كل الموديلات المعروفة (الرام تقريبية مع int8 على المعالج)
ALL_MODELS: Dict[str, str] = {
    "quran-base": "quran-base — مدرَّب على التلاوة القرآنية (الأدق للقرآن، خفيف ~0.4GB رام)",
    "small": "small — عام، جودة جيدة (~0.5GB رام)",
    "base": "base — أخف وأسرع، جودة أقل",
    "medium": "medium — جودة أعلى، يحتاج ~2GB رام",
    "large-v3-turbo": "large-v3-turbo — جودة عالية وسريع، يحتاج ~3GB رام",
    "large-v3": "large-v3 — أعلى جودة (الأبطأ)، يحتاج ~4GB رام",
}


def _local_path(name: str, models_dir: str = "") -> str:
    return os.path.join(models_dir or _MODELS_DIR_ENV, name)


def _local_ready(name: str, models_dir: str = "") -> bool:
    return os.path.isfile(os.path.join(_local_path(name, models_dir), "model.bin"))


# المعروض في الواجهة يُحدَّد بمتغير ASR_MODELS؛ الافتراضي ما يناسب 1GB رام.
_enabled = [m.strip() for m in os.getenv("ASR_MODELS", "quran-base,small,base").split(",")
            if m.strip() in ALL_MODELS and (m.strip() not in LOCAL_MODELS or _local_ready(m.strip()))]
MODELS: Dict[str, str] = {m: ALL_MODELS[m] for m in (_enabled or ["small"])}
DEFAULT_MODEL = os.getenv("ASR_DEFAULT_MODEL", "")
if DEFAULT_MODEL not in MODELS:
    DEFAULT_MODEL = next(iter(MODELS))   # الأول: quran-base إن وُجد وإلا small
BEAM_SIZE = max(1, int(os.getenv("ASR_BEAM_SIZE", "5")))

# يوجّه Whisper لرسم المصحف والمفردات القرآنية (يُطبَّق على النافذة الأولى)
QURAN_PROMPT = "بسم الله الرحمن الرحيم الحمد لله رب العالمين الرحمن الرحيم مالك يوم الدين"


def is_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _is_cached(name: str, models_dir: str) -> bool:
    """هل الموديل موجود محليًا (مدمج في الصورة) دون تنزيل؟"""
    if name in LOCAL_MODELS:
        return _local_ready(name, models_dir)
    try:
        from faster_whisper.utils import download_model
        download_model(name, cache_dir=models_dir, local_files_only=True)
        return True
    except Exception:
        return False


def _decode_audio(path: str):
    """فك الصوت عبر ffmpeg إلى 16kHz mono float32 (بدل مكتبة av التي سببت الخطأ)."""
    import numpy as np
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", path,
           "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", "ignore").strip()[-300:]
        raise RuntimeError(f"تعذر فك ملف الصوت عبر ffmpeg: {err}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _load_model(name: str, models_dir: str, cpu_threads: int):
    from faster_whisper import WhisperModel
    os.makedirs(models_dir, exist_ok=True)
    if name in LOCAL_MODELS:
        return WhisperModel(_local_path(name, models_dir), device="cpu", compute_type="int8",
                            cpu_threads=cpu_threads)
    # int8 على المعالج: أقل رام وأسرع بكثير مع فرق جودة شبه معدوم.
    try:   # لو الموديل منزَّل من قبل نحمّله محليًا بدون أي اتصال بالنت
        return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=cpu_threads,
                            download_root=models_dir, local_files_only=True)
    except Exception:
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

    audio = _decode_audio(audio_path)
    if _is_cached(model_name, models_dir):
        progress(2, "جاري تجهيز النموذج...")
    else:
        progress(2, f"النموذج {model_name} غير مدمج في الصورة، يتم تنزيله الآن (قد يستغرق عدة دقائق)...")
    model = model_loader(model_name, models_dir, cpu_threads)
    try:
        progress(8, "بدأ تحويل الصوت إلى نص...")
        segments, info = model.transcribe(
            audio,
            language="ar",
            task="transcribe",
            beam_size=BEAM_SIZE,
            best_of=BEAM_SIZE,
            temperature=[0.0, 0.2, 0.4],
            word_timestamps=True,
            initial_prompt=QURAN_PROMPT,
            # التلاوة فيها تكرار ومدود طويلة: لا نربط النوافذ ببعض ولا نُسقط المقاطع منخفضة الثقة،
            # وإلا يقفز Whisper فوق أجزاء كاملة (وهذا سبب ضياع نصف التلاوة سابقًا).
            condition_on_previous_text=False,
            no_speech_threshold=None,
            log_prob_threshold=None,
            compression_ratio_threshold=2.4,
            vad_filter=vad,
            vad_parameters={"threshold": 0.3, "min_silence_duration_ms": 2500,
                            "speech_pad_ms": 500, "min_speech_duration_ms": 100},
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
    """نفس بنية أداة نصوص.py: إما مقاطع Whisper كما هي، أو تقسيم كل N كلمة.
    كل مقطع يحمل word_starts: توقيت بداية كل كلمة (يستعمله الاستوديو للتقسيم الدقيق)."""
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
                "word_starts": [round(float(w["start"]), 3) for w in chunk],
            })
    else:
        starts = [w["start"] for w in words]   # مرتبة زمنيًا
        for seg in segments:
            item = {"start": seg["start"], "end": seg["end"], "text": seg["text"],
                    "surah": "غير محدد", "ayah": None}
            # بحث ثنائي بدل المرور على كل الكلمات لكل مقطع (مهم للملفات الطويلة)
            lo = bisect_left(starts, seg["start"] - 0.02)
            inside = words[lo:bisect_left(starts, seg["end"] - 0.001, lo)]
            if len(inside) == len(seg["text"].split()):
                item["word_starts"] = [round(float(w["start"]), 3) for w in inside]
            out.append(item)
    return out

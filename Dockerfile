# ---- مرحلة 1: تحويل موديل القرآن (tarteel) إلى CTranslate2 ----
# اختيارية: لو فشل التحويل لأي سبب يكمل البناء بدونه ويعمل التطبيق بموديل small.
FROM python:3.12-slim AS quran
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir transformers ctranslate2 sentencepiece
RUN mkdir -p /out && ( \
      ct2-transformers-converter --model tarteel-ai/whisper-base-ar-quran --output_dir /out/quran-base \
        --copy_files tokenizer.json preprocessor_config.json --quantization int8 --force \
      || ct2-transformers-converter --model tarteel-ai/whisper-base-ar-quran --output_dir /out/quran-base \
        --quantization int8 --force \
      || (echo "WARN: quran model conversion failed, skipping" && rm -rf /out/quran-base && mkdir -p /out) )

# ---- مرحلة 2: التطبيق ----
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libraqm0 libfribidi0 libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

# مضبوط لخطة 1GB رام / 2 vCPU. MODELS_DIR خارج /data حتى لا يغطّي عليه أي Volume.
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data \
    MODELS_DIR=/opt/models HF_HUB_DISABLE_TELEMETRY=1 \
    ASR_CPU_THREADS=2 ASR_MODELS="quran-base,small,base" \
    MALLOC_ARENA_MAX=2
WORKDIR /app

RUN pip install --no-cache-dir "faster-whisper>=1.1.0" fastapi uvicorn python-multipart Pillow arabic-reshaper python-bidi requests

# موديلات عامة تُنزَّل وقت البناء
ARG WHISPER_MODELS="small base"
RUN mkdir -p /opt/models && python -c "\
from faster_whisper.utils import download_model; \
[download_model(m, cache_dir='/opt/models') for m in '${WHISPER_MODELS}'.split()]; \
print('models ready')"

# موديل القرآن المحوَّل (إن نجح التحويل)
COPY --from=quran /out/ /opt/models/

COPY main.py asr.py transcript_filter.py index.html studio.html mobile.html vg.js tiktok_vip.js ARQURAN.TXT ./
# هوية الموقع (القمر) + العلامة المائية للحساب المجاني
COPY watermark.png favicon.ico apple-touch-icon.png icon-192.png icon-512.png og-image.png ./

RUN mkdir -p /data
CMD ["python", "main.py"]

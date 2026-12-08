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
    ffmpeg libraqm0 libfribidi0 libharfbuzz0b ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# MODELS_DIR و HF_HOME خارج /data حتى لا يغطّي عليهما أي Volume.
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data \
    MODELS_DIR=/opt/models HF_HOME=/opt/models/hf HF_HUB_DISABLE_TELEMETRY=1 \
    ASR_CPU_THREADS=2 ASR_MODELS="quran-base,small,base" \
    AI_EMBED_MODEL="intfloat/multilingual-e5-small" \
    MALLOC_ARENA_MAX=2
# Deno: مطلوب لـ yt-dlp عشان يقرأ يوتيوب (Node في Debian قديم)
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
WORKDIR /app

RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir "faster-whisper>=1.1.0" fastapi uvicorn python-multipart numpy Pillow arabic-reshaper python-bidi requests "yt-dlp[default]" sentence-transformers

# موديلات عامة + موديل البحث الدلالي تُنزَّل وقت البناء
ARG WHISPER_MODELS="small base"
RUN mkdir -p /opt/models /opt/models/hf && python -c "\
from faster_whisper.utils import download_model; \
[download_model(m, cache_dir='/opt/models') for m in '${WHISPER_MODELS}'.split()]; \
from sentence_transformers import SentenceTransformer; \
SentenceTransformer('${AI_EMBED_MODEL}', device='cpu'); \
print('models ready')"

# موديل القرآن المحوَّل (إن نجح التحويل)
COPY --from=quran /out/ /opt/models/

# بيانات كلمات المصحف QPC v2 (qcf2.py بيقرأ qpc-v2.json مباشرة)
COPY main.py ai_director.py exe_addon.py asr.py ambiance.py transcript_filter.py qcf2.py fetch_qcf2.py index.html studio.html mobile.html vg.js tiktok_vip.js guide.js ARQURAN.TXT qpc-v2.json ./

# خطوط QCF2 (مجمع الملك فهد): خط لكل صفحة من المصحف، تُنزَّل وقت البناء إلى /app/qcf2 (لا يفشل البناء لو تعذر التنزيل)
ENV QCF2_FONTS_DIR=/app/qcf2
RUN python fetch_qcf2.py
# الخطوط جنب main.py مباشرة (بدون فولدر)
COPY *.ttf ./

# مجلد لقطات شرح التطبيق (اختياري): ضع صور 1..7 بجوار main.py في مجلد guide وأضف السطر التالي
# COPY guide/ ./guide/
RUN mkdir -p /data /app/guide
CMD ["python", "main.py"]

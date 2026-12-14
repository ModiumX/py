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

# ---- بناء llama.cpp (عقل botta) ----
FROM python:3.12-slim AS llama
RUN apt-get update && apt-get install -y --no-install-recommends git cmake g++ make ca-certificates
ARG LLAMA_REF=v1.1.1
RUN git clone --depth 1 --branch ${LLAMA_REF} https://github.com/ggml-org/llama.cpp /src \
    && cmake -S /src -B /src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
       -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DLLAMA_CURL=OFF \
    && cmake --build /src/build --target llama-server -j2

# ---- مرحلة 2: التطبيق ----
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libgomp1 libraqm0 libfribidi0 libharfbuzz0b ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# مضبوط لخطة 1GB رام / 2 vCPU. MODELS_DIR خارج /data حتى لا يغطّي عليه أي Volume.
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data \
    MODELS_DIR=/opt/models HF_HUB_DISABLE_TELEMETRY=1 \
    ASR_CPU_THREADS=2 ASR_MODELS="quran-base,small,base" \
    AI_ENABLE_EMBED=0 MALLOC_ARENA_MAX=2
# النموذج المحلي شغال؛ BOTTA_LOCAL=0 يقفله لو الرام مكفتش
ENV BOTTA_LOCAL=1
# مخرج Gemini (بوته): المفتاح GEMINI_API_KEY يتضبط من متغيرات البيئة في الاستضافة (مش هنا).
# gemini-4-hydrogen هو الافتراضي؛ GEMINI_THINKING: low (أسرع) | medium | high | xhigh؛ GEMINI_FALLBACK_MODEL احتياطي لو فشل.
# GEMINI_AGENT_THINKING: مستوى التفكير أثناء المهام متعددة الخطوات (medium افتراضي)
ENV GEMINI_MODEL=gemini-4-hydrogen GEMINI_THINKING=low GEMINI_AGENT_THINKING=medium GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite
# معلّم botta: NileChat على سيرفر منفصل (متوافق مع OpenAI). يتضبط من متغيرات البيئة في الاستضافة، مش هنا:
#   BOTTA_TEACHER_URL=http://HOST:8000/v1  BOTTA_TEACHER_KEY=...  BOTTA_TEACHER_MODEL=UBC-NLP/NileChat-3B
COPY --from=llama /src/build/bin/llama-server /usr/local/bin/llama-server
# Deno: مطلوب لـ yt-dlp عشان يقرأ يوتيوب (Node في Debian قديم)
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
WORKDIR /app

RUN pip install --no-cache-dir "faster-whisper>=1.1.0" fastapi uvicorn python-multipart numpy Pillow arabic-reshaper python-bidi requests "yt-dlp[default]" rapidfuzz "psycopg[binary]>=3.2" boto3

# استوديو الصوت: موديل فصل خفيف (ONNX) بدل Demucs
RUN pip install --no-cache-dir onnxruntime scipy nara_wpe noisereduce
ADD https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR_MDXNET_9482.onnx /opt/models/vocals.onnx
# DeepFilterNet (ملف تنفيذي جاهز)
ADD https://github.com/Rikorose/DeepFilterNet/releases/download/v0.5.6/deep-filter-0.5.6-x86_64-unknown-linux-musl /usr/local/bin/deep-filter
RUN chmod +x /usr/local/bin/deep-filter

# موديلات عامة تُنزَّل وقت البناء
ARG WHISPER_MODELS="small base"
RUN mkdir -p /opt/models && python -c "\
from faster_whisper.utils import download_model; \
[download_model(m, cache_dir='/opt/models') for m in '${WHISPER_MODELS}'.split()]; \
print('models ready')"

# نموذج الدردشة الصغير (حوالي 229MB)
RUN python -c "import urllib.request as u; u.urlretrieve('https://huggingface.co/LiquidAI/LFM2.5-350M-GGUF/resolve/main/LFM2.5-350M-Q4_K_M.gguf', '/opt/models/botta.gguf')"

# موديل القرآن المحوَّل (إن نجح التحويل)
COPY --from=quran /out/ /opt/models/

# بيانات كلمات المصحف QPC v2 (qcf2.py بيقرأ qpc-v2.json مباشرة)
# yt_server.py و yt_clip_downloader_host.py: محرك يوتيوب (لازم يتنسخوا جنب main.py)
COPY audio_engine.py audio_studio.py audio_studio.js main.py db_store.py ai_director.py botta_kid.py exe_addon.py asr.py ambiance.py transcript_filter.py qcf2.py fetch_qcf2.py yt_server.py yt_clip_downloader_host.py index.html studio.html mobile.html vg.js tiktok_vip.js guide.js ARQURAN.TXT qpc-v2.json admin.py admin.html admin_videos.py admin_videos.html gate.html support.html sw.js ./

# خطوط QCF2 (مجمع الملك فهد): خط لكل صفحة من المصحف، تُنزَّل وقت البناء إلى /app/qcf2 (لا يفشل البناء لو تعذر التنزيل)
ENV QCF2_FONTS_DIR=/app/qcf2
RUN python fetch_qcf2.py
# الخطوط جنب main.py مباشرة (بدون فولدر)
COPY *.ttf ./

# مجلد لقطات شرح التطبيق (اختياري): ضع صور 1..7 بجوار main.py في مجلد guide وأضف السطر التالي
# COPY guide/ ./guide/
RUN mkdir -p /data /app/guide
CMD ["sh", "-c", "if [ \"$BOTTA_LOCAL\" = 1 ]; then llama-server -m /opt/models/botta.gguf -c 1024 -t 1 -np 1 --host 127.0.0.1 --port 8081 & echo 1000 > /proc/$!/oom_score_adj; export BOTTA_LLM_URL=http://127.0.0.1:8081/v1; fi; exec python main.py"]

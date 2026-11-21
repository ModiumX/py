FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libraqm0 libfribidi0 libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

# مضبوط لخطة 1GB رام / 2 vCPU. MODELS_DIR خارج /data حتى لا يغطّي عليه أي Volume.
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data \
    MODELS_DIR=/opt/models HF_HUB_DISABLE_TELEMETRY=1 \
    ASR_CPU_THREADS=2 ASR_MODELS="small,base" ASR_DEFAULT_MODEL=small \
    MALLOC_ARENA_MAX=2
WORKDIR /app

RUN pip install --no-cache-dir "faster-whisper>=1.1.0" fastapi uvicorn python-multipart Pillow arabic-reshaper python-bidi requests

# تنزيل الموديلات أثناء البناء (Build) بدل وقت التشغيل.
ARG WHISPER_MODELS="small base"
RUN mkdir -p /opt/models && python -c "\
from faster_whisper.utils import download_model; \
[download_model(m, cache_dir='/opt/models') for m in '${WHISPER_MODELS}'.split()]; \
print('models ready')"

COPY main.py asr.py transcript_filter.py index.html ARQURAN.TXT ./

RUN mkdir -p /data
CMD ["python", "main.py"]

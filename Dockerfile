FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libraqm0 libfribidi0 libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

# MODELS_DIR خارج /data عمدًا: لو ركّبت Volume على /data ما يغطّي على الموديل المدمج في الصورة.
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data \
    MODELS_DIR=/opt/models HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn python-multipart Pillow arabic-reshaper python-bidi requests faster-whisper

# تنزيل موديل Whisper أثناء البناء (Build) بدل أول تشغيل.
# لإضافة موديلات: WHISPER_MODELS="large-v3 large-v3-turbo" (من Variables في Railway أو --build-arg)
ARG WHISPER_MODELS="large-v3"
RUN mkdir -p /opt/models && python -c "\
import os; \
from faster_whisper.utils import download_model; \
[download_model(m, cache_dir='/opt/models') for m in os.environ.get('WHISPER_MODELS', '${WHISPER_MODELS}').split()]; \
print('models ready')"

COPY main.py asr.py transcript_filter.py index.html ARQURAN.TXT ./

RUN mkdir -p /data
CMD ["python", "main.py"]

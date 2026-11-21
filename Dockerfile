FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libraqm0 libfribidi0 libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data
WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn python-multipart Pillow arabic-reshaper python-bidi requests

COPY main.py transcript_filter.py index.html ARQURAN.TXT ./

RUN useradd -m app && mkdir -p /data && chown app /data
USER app

CMD ["python", "main.py"]

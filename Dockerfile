FROM python:3.12-slim

# ffmpeg للترميز + libraqm/fribidi/harfbuzz لتشكيل النص العربي بشكل صحيح داخل الفيديو
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg libraqm0 libfribidi0 libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 HOST=0.0.0.0 DATA_DIR=/data
WORKDIR /app

# المكتبات مكتوبة هنا مباشرة حتى لا يعتمد البناء على ملف requirements.txt
RUN pip install --no-cache-dir \
    "fastapi>=0.110" "uvicorn>=0.29" "python-multipart>=0.0.9" \
    "Pillow>=10.0" "arabic-reshaper>=3.0" "python-bidi>=0.4.2" "requests>=2.31"

COPY server.py transcript_filter.py index.html ARQURAN.TXT ./

RUN useradd -m app && mkdir -p /data && chown app /data
USER app
VOLUME /data
EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8010')+'/health')" || exit 1
CMD ["python", "server.py"]

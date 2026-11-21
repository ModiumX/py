نشر مشروع توليد الفيديو على سيرفر
=================================
المتطلبات: سيرفر Linux (VPS) فيه Docker. يُفضّل 2 vCPU و 4GB رام على الأقل؛ الترميز يستهلك المعالج.

1) ارفع المجلد كله للسيرفر (git أو scp).
2) cp .env.example .env   ثم عدّل APP_PASSWORD (إجباري) وباقي القيم.
3) docker compose up -d --build
4) للوصول المباشر: احذف "127.0.0.1:" من ports في docker-compose.yml ثم افتح http://IP-السيرفر:8010
   سيطلب المتصفح اسم المستخدم والباسورد.
5) للدومين و HTTPS: استخدم Caddyfile.example (أسهل حل) أو nginx بنفس الفكرة.
   مهم في nginx:  client_max_body_size 600M;  و proxy_read_timeout 600s;

بدون Docker:
   sudo apt install ffmpeg libraqm0 libfribidi0 python3-pip
   pip install -r requirements.txt
   APP_PASSWORD=xxx HOST=0.0.0.0 PORT=8010 python3 main.py
   (ويُفضّل تشغيله كخدمة systemd)

ملاحظات:
- كل مستخدم له جلسة منفصلة وملفاته تُحذف تلقائيًا بعد SESSION_TTL_HOURS ساعات خمول.
- MAX_CONCURRENT_JOBS=1 يعني فيديو واحد يُولَّد في كل مرة والباقي في الطابور.
- /docs مقفول افتراضيًا (ENABLE_DOCS=1 لتفعيله).
- محليًا: python main.py يشتغل على 127.0.0.1 فقط كما كان.

نشر على Railway
---------------
1) ارفع المجلد على repo خاص في GitHub (الـ .env و data مستبعدين تلقائيًا).
2) Railway ← New Project ← Deploy from GitHub repo ← اختر الـ repo (يكتشف Dockerfile تلقائيًا).
3) من تبويب Variables أضف: APP_USER و APP_PASSWORD و PEXELS_API_KEY (اختياري).
   لا تضبط PORT ولا HOST: Railway يحقن PORT والـ Dockerfile يضبط HOST.
4) Settings ← Networking ← Generate Domain، ثم افتح الرابط.
5) لا تحتاج Volume: الجلسات مؤقتة أصلًا وتُحذف تلقائيًا.

التفريغ التلقائي (Whisper)
--------------------------
- في الخطوة 1: ارفع الصوت ← "ابدأ التفريغ التلقائي" ← اختر السورة ← "تصحيح التفريغ".
- الموديل الافتراضي large-v3 (أعلى جودة). يُنزَّل أول مرة (~3GB) من الإنترنت.
  أضف Volume في Railway على المسار /data حتى لا يُعاد تنزيله مع كل نشر جديد.
- المتغيرات: MAX_ASR_MINUTES (افتراضي 20) و ASR_CPU_THREADS و MODELS_DIR.
- التفريغ وتوليد الفيديو يشتركان في نفس الطابور (عملية ثقيلة واحدة في كل مرة).

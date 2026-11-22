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

التفريغ التلقائي (Whisper) — مضبوط لخطة 1GB رام
-----------------------------------------------
- quran-base: موديل مدرَّب على التلاوة القرآنية (tarteel-ai) يُحوَّل في مرحلة البناء الأولى في Dockerfile؛ لو فشل التحويل يكمل البناء ويستخدم small.
- الموديلات small و base تُنزَّل وقت البناء وتكون داخل الصورة (لا تنزيل عند التشغيل، ولا Volume مطلوب).
- الافتراضي quran-base إن وُجد وإلا small (~0.5GB رام) ليناسب 1GB. الموديلات الكبيرة مخفية حتى لا ينهار السيرفر (OOM).
- لو رفعت الرام: غيّر في Variables:
    ASR_MODELS=small,medium,large-v3-turbo,large-v3
    وفي البناء: WHISPER_MODELS="small medium large-v3-turbo" (Build Arg)
  (medium ~2GB رام، large-v3-turbo ~3GB، large-v3 ~4GB).
- ASR_BEAM_SIZE (افتراضي 5): أقل = أسرع وأخف، أكثر = أدق. ASR_CPU_THREADS (افتراضي 2).
- MAX_ASR_MINUTES (افتراضي 20) يحدد أقصى طول للصوت.
- التفريغ وتوليد الفيديو يشتركان في نفس الطابور (عملية ثقيلة واحدة في كل مرة).
- دقة small على التلاوة أقل من large، لكن أداة الفلترة بالمصحف تصحّح أغلب الأخطاء.

استوديو التصميم (صفحة مستقلة)
-----------------------------
- الرابط: /studio  (يشارك نفس الجلسة والملفات المرفوعة من الصفحة الرئيسية، ويمكنك رفع الملفات منه مباشرة).
- تعديل نص أي مقطع، وتقصير/إطالة مدته بسحب حوافه أو بالأرقام، وتقسيم/دمج/حذف/إضافة مقاطع، مع تراجع وإعادة.
- تشغيل الصوت مع الخلفية (فيديو أو صورة) والنص يظهر في توقيته؛ تكبير المعاينة وملء الشاشة.
- الحفظ تلقائي: يُكتب JSON جديد (studio_segments.json) في الجلسة ويُعتمد للتوليد، والملف الأصلي لا يتغير.
- من الاستوديو اضغط «توليد الفيديو» للانتقال لتبويب التوليد.

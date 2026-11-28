/* guide.js — زرار «شرح التطبيق» + نافذة شرح بالصور
   يُضاف بجوار زراير تيك توك/VIP (#vgSlot) في الاستوديو وصفحة الموبايل.
   لاستبدال الرسوم التوضيحية بلقطات شاشة حقيقية: ضع صور بأسماء 1 .. 6
   (png / jpg / webp) داخل مجلد guide بجوار main.py. */
(function () {
  'use strict';
  if (window.__appGuideLoaded) return;
  window.__appGuideLoaded = true;

  var AC = 'var(--accent2,var(--a,#2fbf8a))';
  var BL = '#4f8cff';

  /* ---------- رسوم توضيحية (تظهر لو مفيش لقطة شاشة حقيقية) ---------- */
  function frame(inner) {
    return '<svg viewBox="0 0 320 180" xmlns="http://www.w3.org/2000/svg" role="img" style="width:100%;height:100%;display:block">' +
      '<rect width="320" height="180" rx="14" fill="#171a23"/>' +
      '<rect x="0" y="0" width="320" height="26" rx="14" fill="#1e2230"/><rect x="0" y="14" width="320" height="12" fill="#1e2230"/>' +
      '<circle cx="16" cy="13" r="3.5" fill="#e5534b"/><circle cx="28" cy="13" r="3.5" fill="#f0b429"/><circle cx="40" cy="13" r="3.5" fill="' + AC + '"/>' +
      inner + '</svg>';
  }
  var ART = [
    function () { // رفع
      return frame('<rect x="70" y="46" width="180" height="92" rx="12" fill="none" stroke="' + AC + '" stroke-width="2" stroke-dasharray="6 5"/>' +
        '<path d="M160 118V78m0 0l-14 14m14-14l14 14" stroke="' + AC + '" stroke-width="4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>' +
        '<text x="160" y="154" fill="#e8eaf2" font-size="13" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">ارفع الصوت أو الفيديو</text>' +
        '<rect x="116" y="34" width="88" height="0" fill="none"/>');
    },
    function () { // تفريغ AI
      var rows = '';
      for (var i = 0; i < 4; i++) {
        rows += '<rect x="46" y="' + (48 + i * 26) + '" width="228" height="20" rx="6" fill="#2b3042"/>' +
          '<rect x="' + (210 - i * 12) + '" y="' + (54 + i * 26) + '" width="' + (52 + i * 12) + '" height="8" rx="4" fill="' + (i === 1 ? AC : '#9aa1b8') + '"/>';
      }
      return frame(rows + '<text x="160" y="164" fill="' + AC + '" font-size="12" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">🤖 تفريغ تلقائي + فلترة</text>');
    },
    function () { // تعديل النصوص والتوقيت
      return frame('<rect x="24" y="40" width="272" height="74" rx="10" fill="#1e2230"/>' +
        '<rect x="34" y="52" width="150" height="14" rx="5" fill="#9aa1b8"/><rect x="34" y="74" width="210" height="14" rx="5" fill="#9aa1b8"/>' +
        '<rect x="24" y="126" width="272" height="34" rx="8" fill="#171a23" stroke="#2b3042"/>' +
        '<rect x="40" y="134" width="70" height="18" rx="6" fill="' + AC + '"/><rect x="116" y="134" width="96" height="18" rx="6" fill="' + BL + '"/><rect x="218" y="134" width="60" height="18" rx="6" fill="' + AC + '" opacity=".6"/>' +
        '<rect x="195" y="124" width="2.5" height="38" fill="#fff"/>');
    },
    function () { // خلفيات
      return frame('<rect x="26" y="42" width="78" height="96" rx="8" fill="#2a3a6a"/><rect x="121" y="42" width="78" height="96" rx="8" fill="#1d5c4a"/><rect x="216" y="42" width="78" height="96" rx="8" fill="#5a3a6a"/>' +
        '<circle cx="65" cy="76" r="10" fill="#f0b429"/><path d="M26 138l30-34 22 22 26-28v40z" fill="#0f1117" opacity=".45"/>' +
        '<text x="160" y="162" fill="#e8eaf2" font-size="12" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">صور أو فيديوهات — أو ابحث في Pexels</text>');
    },
    function () { // تنسيق
      return frame('<rect x="40" y="38" width="240" height="84" rx="10" fill="#0f1117"/>' +
        '<text x="160" y="88" fill="#fff" font-size="26" font-weight="700" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif" style="filter:drop-shadow(0 0 6px ' + '#2fbf8a' + ')">بسم الله</text>' +
        '<rect x="40" y="134" width="240" height="6" rx="3" fill="#2b3042"/><rect x="40" y="134" width="150" height="6" rx="3" fill="' + AC + '"/><circle cx="190" cy="137" r="7" fill="#fff"/>' +
        '<rect x="40" y="152" width="40" height="14" rx="5" fill="#f0b429"/><rect x="86" y="152" width="40" height="14" rx="5" fill="' + BL + '"/><rect x="132" y="152" width="40" height="14" rx="5" fill="#e5534b"/>');
    },
    function () { // تصدير
      return frame('<rect x="40" y="38" width="62" height="108" rx="8" fill="#1e2230" stroke="' + AC + '" stroke-width="2"/>' +
        '<rect x="116" y="62" width="110" height="62" rx="8" fill="#1e2230" stroke="#2b3042" stroke-width="2"/>' +
        '<text x="71" y="96" fill="#e8eaf2" font-size="11" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">9:16</text>' +
        '<text x="171" y="98" fill="#e8eaf2" font-size="11" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">16:9</text>' +
        '<rect x="240" y="62" width="48" height="26" rx="8" fill="' + AC + '"/><text x="264" y="79" fill="#06231a" font-size="11" font-weight="700" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">🚀 ابدأ</text>' +
        '<rect x="116" y="138" width="172" height="8" rx="4" fill="#2b3042"/><rect x="116" y="138" width="110" height="8" rx="4" fill="' + AC + '"/>');
    },
    function () { // VIP تيك توك
      return frame('<rect x="30" y="40" width="260" height="38" rx="10" fill="#1e2230"/><text x="44" y="64" fill="#9aa1b8" font-size="12" font-family="Cairo,Tahoma,sans-serif" direction="ltr">@your_username</text>' +
        '<rect x="30" y="88" width="260" height="38" rx="10" fill="#1e2230" stroke="' + AC + '" stroke-dasharray="5 4"/><text x="160" y="112" fill="' + AC + '" font-size="13" font-weight="700" text-anchor="middle" direction="ltr">VG-7K2P9</text>' +
        '<rect x="90" y="136" width="140" height="28" rx="9" fill="' + AC + '"/><text x="160" y="155" fill="#06231a" font-size="12" font-weight="700" text-anchor="middle" font-family="Cairo,Tahoma,sans-serif">✓ تحقق وفعّل VIP</text>');
    }
  ];

  /* ---------- محتوى الشرح (الأرقام تُقرأ من إعدادات السيرفر لو متاحة) ---------- */
  function cfg() {
    var c = (window.VG && window.VG.c) || {};
    return {
      daily: c.daily || 10,
      asr: (c.costs && c.costs.ASR) || 2,
      followers: (c.tiktok && c.tiktok.min_followers) || 10000
    };
  }
  function steps() {
    var k = cfg();
    return [
      { t: 'ارفع الصوت أو الفيديو', d: 'ابدأ من «رفع» (أو تبويب 🤖 AI في الموبايل) واختار ملف الصوت أو الفيديو. تقدر كمان ترفع ملف JSON جاهز فيه النصوص والتوقيت، أو ترفع الصوت لوحده وتكتب النص بنفسك.' },
      { t: 'التفريغ والفلترة بالذكاء الاصطناعي', d: 'اختار «AI — تفريغ وفلترة تلقائية» وحدد الجودة، وهيطلّع النص بتوقيته ويختار السورة تلقائيًا. التشغيل بيخصم ' + k.asr + ' نقطة للحساب العادي، ومجاني بدون خصم لحسابات VIP.' },
      { t: 'راجع النصوص والتوقيت', d: 'عدّل أي كلمة، وحرّك بداية ونهاية كل مقطع من المقابض على الخط الزمني، أو قسّم المقطع بزرار ✂️. تقدر تضيف نص إضافي وتتراجع عن أي تعديل بسهولة.' },
      { t: 'اختار الخلفيات', d: 'ارفع صور أو فيديوهات (نوع واحد في المرة)، أو اجلب من Pexels بالبحث. حدد مدة كل خلفية من المقبض الأصفر، وفعّل حركة الصور (تقريب / تبعيد / تحريك) لو تحب.' },
      { t: 'نسّق شكل النص', d: 'غيّر الخط وحجمه ولونه، وسمك الحواف، والتوهج (Glow) وتوهج الفيديو كله (Bloom). اسحب النص بإصبعك أو الماوس داخل المعاينة لتغيير مكانه.' },
      { t: 'صدّر الفيديو', d: 'اختار المقاس: طولي 9:16 لتيك توك والريلز، أو عرضي 16:9 ليوتيوب. بعدين الجودة (SD / HD / FullHD، و2K و4K لـ VIP) وتأثير ظهور النص، واضغط «🚀 ابدأ التصدير». الحساب العادي عنده ' + k.daily + ' نقاط يوميًا ومدة الفيديو محدودة.' },
      { t: 'فعّل VIP عن طريق تيك توك', d: 'اكتب يوزر حسابك على تيك توك، هيطلعلك كود حطه في البايو، وبعدين اضغط «تحقق». لو حسابك عدد متابعينه ' + k.followers.toLocaleString('en-US') + ' أو أكتر هتتفعّل VIP: بدون خصم نقاط، وجودات 2K و4K، وبدون علامة مائية.' }
    ];
  }

  /* ---------- أنماط ---------- */
  var css = '' +
    '#appGuideBtn{white-space:nowrap}' +
    '#gdOv{position:fixed;inset:0;z-index:99999;background:rgba(5,7,12,.78);display:none;align-items:center;justify-content:center;padding:14px;direction:rtl;font-family:Cairo,"Noto Naskh Arabic",Tahoma,system-ui,sans-serif}' +
    '#gdOv.o{display:flex}' +
    '#gdBox{background:var(--panel,var(--p,#171a23));color:var(--text,var(--t,#e8eaf2));border:1px solid var(--line,#2b3042);border-radius:18px;width:min(520px,100%);max-height:94dvh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 20px 60px rgba(0,0,0,.55);animation:gdUp .22s ease}' +
    '@keyframes gdUp{from{transform:translateY(24px);opacity:0}}' +
    '#gdHead{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid var(--line,#2b3042)}' +
    '#gdHead b{font-size:16px}' +
    '#gdX{background:var(--panel2,var(--p2,#1e2230));border:1px solid var(--line,#2b3042);color:inherit;border-radius:10px;width:36px;height:36px;font-size:16px;cursor:pointer}' +
    '#gdBody{overflow-y:auto;padding:14px 16px}' +
    '#gdImg{aspect-ratio:16/9;border-radius:12px;overflow:hidden;background:#0f1117;border:1px solid var(--line,#2b3042)}' +
    '#gdImg img{width:100%;height:100%;object-fit:contain;display:block;background:#0f1117}' +
    '#gdNum{display:inline-block;margin-top:14px;background:' + AC + ';color:#06231a;font-weight:800;font-size:12px;border-radius:20px;padding:2px 10px}' +
    '#gdT{margin:8px 0 6px;font-size:18px}' +
    '#gdD{margin:0;color:var(--muted,var(--m,#9aa1b8));line-height:1.9;font-size:14px}' +
    '#gdFoot{display:flex;align-items:center;gap:10px;padding:12px 16px;border-top:1px solid var(--line,#2b3042)}' +
    '#gdFoot button{flex:none;min-width:84px;min-height:42px;border-radius:11px;border:1px solid var(--line,#2b3042);background:var(--panel2,var(--p2,#1e2230));color:inherit;font:inherit;font-weight:700;cursor:pointer}' +
    '#gdFoot button.g{background:' + AC + ';border-color:transparent;color:#06231a}' +
    '#gdFoot button:disabled{opacity:.4;cursor:default}' +
    '#gdDots{flex:1;display:flex;justify-content:center;gap:6px;flex-wrap:wrap}' +
    '#gdDots i{width:8px;height:8px;border-radius:50%;background:#2b3042;cursor:pointer;transition:.2s}' +
    '#gdDots i.on{background:' + AC + ';width:22px;border-radius:6px}';

  var cur = 0, S = [];
  var el = {};

  function build() {
    var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
    var ov = document.createElement('div'); ov.id = 'gdOv'; ov.setAttribute('role', 'dialog'); ov.setAttribute('aria-modal', 'true');
    ov.innerHTML =
      '<div id="gdBox">' +
      '<div id="gdHead"><b>📖 شرح التطبيق</b><button id="gdX" type="button" aria-label="إغلاق">✕</button></div>' +
      '<div id="gdBody"><div id="gdImg"></div><span id="gdNum"></span><h3 id="gdT"></h3><p id="gdD"></p></div>' +
      '<div id="gdFoot"><button id="gdPrev" type="button">→ السابق</button><div id="gdDots"></div><button id="gdNext" class="g" type="button">التالي ←</button></div>' +
      '</div>';
    document.body.appendChild(ov);
    el = { ov: ov, img: ov.querySelector('#gdImg'), num: ov.querySelector('#gdNum'), t: ov.querySelector('#gdT'), d: ov.querySelector('#gdD'),
      prev: ov.querySelector('#gdPrev'), next: ov.querySelector('#gdNext'), dots: ov.querySelector('#gdDots') };
    ov.querySelector('#gdX').onclick = close;
    ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
    el.prev.onclick = function () { go(cur - 1); };
    el.next.onclick = function () { if (cur >= S.length - 1) close(); else go(cur + 1); };
    document.addEventListener('keydown', function (e) {
      if (!ov.classList.contains('o')) return;
      if (e.key === 'Escape') close();
      else if (e.key === 'ArrowLeft') el.next.click();
      else if (e.key === 'ArrowRight') go(cur - 1);
    });
    var tx = 0;
    ov.addEventListener('touchstart', function (e) { tx = e.changedTouches[0].clientX; }, { passive: true });
    ov.addEventListener('touchend', function (e) {
      var dx = e.changedTouches[0].clientX - tx;
      if (Math.abs(dx) < 60) return;
      if (dx < 0) el.next.click(); else go(cur - 1);   // سحب لليسار = التالي (RTL)
    }, { passive: true });
  }

  function showArt(i) {
    var box = el.img;
    box.innerHTML = ART[i] ? ART[i]() : '';
    // لو فيه لقطة شاشة حقيقية للخطوة دي، نعرضها بدل الرسم
    var im = new Image();
    im.alt = S[i].t;
    im.onload = function () { if (cur === i) { box.innerHTML = ''; box.appendChild(im); } };
    im.src = '/guide-img/' + (i + 1);
  }

  function go(i) {
    if (i < 0 || i > S.length - 1) return;
    cur = i;
    var s = S[i];
    el.num.textContent = 'الخطوة ' + (i + 1) + ' من ' + S.length;
    el.t.textContent = s.t;
    el.d.textContent = s.d;
    el.prev.disabled = i === 0;
    el.next.textContent = i === S.length - 1 ? 'تم ✓' : 'التالي ←';
    el.dots.innerHTML = '';
    S.forEach(function (_, n) {
      var d = document.createElement('i'); if (n === i) d.className = 'on';
      d.onclick = function () { go(n); }; el.dots.appendChild(d);
    });
    showArt(i);
    el.ov.querySelector('#gdBody').scrollTop = 0;
  }

  function open() {
    if (!el.ov) build();
    S = steps();
    el.ov.classList.add('o');
    go(0);
  }
  function close() { if (el.ov) el.ov.classList.remove('o'); }
  window.openAppGuide = open;

  /* ---------- الزرار: جنب زراير تيك توك/VIP ---------- */
  function mount() {
    if (document.getElementById('appGuideBtn')) return;
    var slot = document.getElementById('vgSlot');
    var b = document.createElement('button');
    b.id = 'appGuideBtn'; b.type = 'button';
    b.className = 'btn sm small';
    b.innerHTML = '📖 <span class="t">شرح التطبيق</span>';
    b.title = 'شرح استخدام التطبيق خطوة بخطوة بالصور';
    b.onclick = open;
    if (slot && slot.parentNode) slot.parentNode.insertBefore(b, slot);
    else document.body.appendChild(b);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})();

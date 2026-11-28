/* VIP عبر تيك توك — واجهة التسجيل (تعمل بجوار vg.js ولا تعدّل عليه)
   1) المستخدم يكتب يوزر تيك توك  2) يحصل على كود ويضعه في البايو  3) نضغط "تحقق" فيقرأ الخادم البروفايل
   ويفعّل VIP لو الكود موجود وعدد المتابعين كافٍ. كل منطق التحقق على الخادم (main.py: /auth/tiktok/*). */
(function () {
  if (window.__ttVip) return; window.__ttVip = 1;

  var css = '\
.ttb{display:inline-flex;align-items:center;gap:6px;border:1px solid #f0b429;background:#f0b42922;color:#f0b429;border-radius:10px;padding:5px 10px;font:600 12px/1.2 Cairo,Tahoma,system-ui,sans-serif;cursor:pointer;white-space:nowrap}\
.ttb:active{transform:scale(.97)}\
.ttf{position:fixed;top:calc(8px + env(safe-area-inset-top,0px));left:8px;z-index:9998}\
.ttov{position:fixed;inset:0;z-index:99999;background:#000a;display:flex;align-items:center;justify-content:center;padding:14px;direction:rtl;font-family:Cairo,Tahoma,system-ui,sans-serif}\
.ttm{width:100%;max-width:400px;max-height:92vh;overflow:auto;background:#161a23;color:#e8eaf2;border:1px solid #2b3042;border-radius:16px;padding:18px 16px;box-shadow:0 20px 60px #000a}\
.ttm h3{margin:0 0 6px;font-size:16px}\
.ttm p{margin:6px 0;font-size:12.5px;line-height:1.7;color:#9aa1b8}\
.ttm label{display:block;margin:12px 0 4px;font-size:12px;color:#9aa1b8}\
.ttin{display:flex;direction:ltr;border:1px solid #2b3042;border-radius:10px;background:#0f1117;overflow:hidden}\
.ttin span{padding:10px 0 10px 12px;color:#9aa1b8}\
.ttin input{flex:1;min-width:0;background:transparent;border:0;outline:0;color:#e8eaf2;font-size:15px;padding:10px 12px 10px 2px;direction:ltr}\
.ttbtn{width:100%;margin-top:12px;border:0;border-radius:10px;padding:11px;background:#4f8cff;color:#fff;font:700 14px Cairo,Tahoma,system-ui,sans-serif;cursor:pointer}\
.ttbtn[disabled]{opacity:.55;cursor:default}\
.ttbtn.g{background:#2fbf8a}.ttbtn.x{background:#2b3042;color:#e8eaf2}\
.ttcode{display:flex;align-items:center;gap:8px;margin:10px 0;background:#0f1117;border:1px dashed #4f8cff;border-radius:10px;padding:10px 12px;direction:ltr}\
.ttcode b{flex:1;font:700 20px/1 ui-monospace,Consolas,monospace;letter-spacing:1px;text-align:center;user-select:all}\
.ttcode button{border:0;background:#2b3042;color:#e8eaf2;border-radius:8px;padding:6px 10px;cursor:pointer;font:600 12px Cairo,Tahoma,system-ui,sans-serif}\
.ttmsg{margin-top:10px;padding:9px 11px;border-radius:10px;font-size:12.5px;line-height:1.7;display:none}\
.ttmsg.err{display:block;background:#e5534b22;color:#ff9b94;border:1px solid #e5534b66}\
.ttmsg.ok{display:block;background:#2fbf8a22;color:#7ee3bb;border:1px solid #2fbf8a66}\
.ttmsg.inf{display:block;background:#4f8cff22;color:#a9c6ff;border:1px solid #4f8cff66}\
.ttol{margin:8px 0 0;padding:0 18px 0 0;font-size:12.5px;line-height:1.9;color:#cfd4e6}';

  var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  function el(tag, cls, txt) { var e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; }
  function post(path, body) {
    return fetch(path, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return null; }).then(function (d) { if (!r.ok) throw new Error((d && d.detail) || ('خطأ ' + r.status)); return d; }); });
  }

  function openDialog(minFollowers) {
    var ov = el('div', 'ttov'), m = el('div', 'ttm'); ov.appendChild(m);
    var close = function () { ov.remove(); };
    ov.addEventListener('click', function (e) { if (e.target === ov) close(); });

    m.appendChild(el('h3', '', '⭐ التسجيل في VIP عبر تيك توك'));
    m.appendChild(el('p', '', 'حساب VIP بدون علامة مائية وبكل الجودات ومن غير خصم نقاط. شرطه أن يكون حساب تيك توك الخاص بك عليه ' +
      Number(minFollowers).toLocaleString('en-US') + ' متابع أو أكثر، وأن تثبت أنك صاحب الحساب.'));
    m.appendChild(el('p', '', 'التسجيل والاستخدام مجاني لكل الحسابات هنا — الحساب المجاني متاح للجميع بنقاط يومية.'));

    m.appendChild(el('label', '', 'يوزر تيك توك'));
    var wrap = el('div', 'ttin'); wrap.appendChild(el('span', '', '@'));
    var inp = el('input'); inp.type = 'text'; inp.placeholder = 'username'; inp.autocapitalize = 'off'; inp.autocomplete = 'off'; inp.spellcheck = false; inp.maxLength = 120;
    wrap.appendChild(inp); m.appendChild(wrap);

    var step2 = el('div'); step2.style.display = 'none';
    var codeBox = el('div', 'ttcode'), codeTxt = el('b', '', ''), copy = el('button', '', 'نسخ');
    codeBox.appendChild(codeTxt); codeBox.appendChild(copy);
    var ol = el('ol', 'ttol');
    ['افتح تيك توك ← الملف الشخصي ← تعديل الملف الشخصي ← السيرة الذاتية (Bio).',
     'أضف الكود أعلاه في أي مكان داخل البايو واحفظ.',
     'ارجع هنا واضغط "تحقق وفعّل VIP". (لو لم يظهر الكود، انتظر دقيقة وأعد المحاولة)'].forEach(function (t) { ol.appendChild(el('li', '', t)); });
    var btnV = el('button', 'ttbtn g', 'تحقق وفعّل VIP');
    step2.appendChild(el('p', '', 'ضع هذا الكود في البايو (السيرة الذاتية) لحسابك على تيك توك:'));
    step2.appendChild(codeBox); step2.appendChild(ol); step2.appendChild(btnV);

    var btnS = el('button', 'ttbtn', 'احصل على الكود');
    var msg = el('div', 'ttmsg'), btnC = el('button', 'ttbtn x', 'إغلاق');
    m.appendChild(btnS); m.appendChild(step2); m.appendChild(msg); m.appendChild(btnC);
    btnC.addEventListener('click', close);

    function say(kind, t) { msg.className = 'ttmsg ' + kind; msg.textContent = t; }
    function busy(b, on, label) { b.disabled = on; if (label) b.textContent = label; }

    btnS.addEventListener('click', function () {
      var u = inp.value.trim(); if (!u) { say('err', 'اكتب يوزر تيك توك أولًا.'); return; }
      busy(btnS, true, 'جاري التجهيز…'); msg.className = 'ttmsg';
      post('/auth/tiktok/start', { username: u }).then(function (d) {
        inp.value = d.username; codeTxt.textContent = d.code; step2.style.display = '';
        say('inf', 'الكود صالح لمدة ' + d.minutes + ' دقيقة تقريبًا.');
      }).catch(function (e) { say('err', e.message); }).then(function () { busy(btnS, false, 'احصل على كود جديد'); });
    });

    copy.addEventListener('click', function () {
      var t = codeTxt.textContent;
      (navigator.clipboard && navigator.clipboard.writeText ? navigator.clipboard.writeText(t) : Promise.reject())
        .then(function () { copy.textContent = 'تم ✓'; }, function () {
          var r = document.createRange(); r.selectNodeContents(codeTxt); var s = getSelection(); s.removeAllRanges(); s.addRange(r); copy.textContent = 'حدّده وانسخه';
        });
      setTimeout(function () { copy.textContent = 'نسخ'; }, 1800);
    });

    btnV.addEventListener('click', function () {
      busy(btnV, true, 'جاري التحقق من تيك توك…'); msg.className = 'ttmsg';
      post('/auth/tiktok/verify', { username: inp.value }).then(function (d) {
        say('ok', 'تم تفعيل VIP للحساب ' + d.user + ' ✓ — جاري تحديث الصفحة…');
        window.__vgNoReset = true;                       // إعادة تحميل مقصودة: لا تمسح عمل المستخدم
        setTimeout(function () { location.reload(); }, 1200);
      }).catch(function (e) { say('err', e.message); busy(btnV, false, 'تحقق وفعّل VIP'); });
    });

    document.body.appendChild(ov);
    setTimeout(function () { inp.focus(); }, 50);
  }

  function mount(minFollowers) {
    var b = el('button', 'ttb', '⭐ VIP عبر تيك توك'); b.type = 'button';
    b.addEventListener('click', function () { openDialog(minFollowers); });
    var slot = document.getElementById('vgSlot');
    if (slot && slot.parentNode) { slot.parentNode.insertBefore(b, slot); return; }
    b.className += ' ttf'; document.body.appendChild(b);
  }

  fetch('/credits', { cache: 'no-store', credentials: 'same-origin' })
    .then(function (r) { return r.json(); })
    .then(function (c) { if (!c.vip) mount((c.tiktok && c.tiktok.min_followers) || 10000); })
    .catch(function () { mount(10000); });
})();

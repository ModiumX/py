/* vg.js — مشترك بين نسخة الهاتف والكمبيوتر: النقاط + دخول VIP + قيود الجودة */
(function () {
  const VG = window.VG = { c: null, cbs: [] };
  const css = document.createElement('style');
  css.textContent = `#vgChip{display:inline-flex;align-items:center;gap:6px;background:#1f2430;color:#f2f4f8;border:1px solid #2b3242;border-radius:20px;padding:6px 12px;font:600 13px system-ui,Tahoma,sans-serif;cursor:pointer;white-space:nowrap}
#vgChip.vip{background:linear-gradient(135deg,#f5c542,#e08a1e);color:#2a1a00;border:0}#vgChip.low{border-color:#ff5d6c;color:#ff9aa4}
#vgChip.fix{position:fixed;top:calc(env(safe-area-inset-top,0px) + 8px);left:8px;z-index:50}
#vgM{position:fixed;inset:0;background:#000a;z-index:99;display:none;align-items:center;justify-content:center;padding:16px;direction:rtl;font-family:system-ui,Tahoma,sans-serif}
#vgM.o{display:flex}#vgM .b{background:#161a23;color:#f2f4f8;border-radius:18px;max-width:380px;width:100%;padding:18px;max-height:90vh;overflow:auto}
#vgM h3{margin:0 0 10px}#vgM .r{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid #2b3242;font-size:14px}#vgM .r span{color:#8d97ab}
#vgM input{width:100%;box-sizing:border-box;background:#1f2430;border:1px solid #2b3242;border-radius:12px;min-height:46px;padding:8px 12px;color:#f2f4f8;font:inherit;margin-top:8px}
#vgM button{width:100%;min-height:46px;border:0;border-radius:12px;font:600 15px inherit;margin-top:10px;cursor:pointer;background:#1f2430;color:#f2f4f8}#vgM button.g{background:#2de2a6;color:#032}
html:not(.vg-admin) #aiFab,html:not(.vg-admin) #aiSheet{display:none!important}
html:not(.vg-vip) #asBtn,html:not(.vg-vip) #as{display:none!important}
#vgM .e{color:#ff9aa4;font-size:13px;min-height:18px;margin-top:6px}`;
  document.head.appendChild(css);
  const chip = document.createElement('button'); chip.id = 'vgChip'; chip.textContent = '⭐ ...';
  const modal = document.createElement('div'); modal.id = 'vgM'; modal.innerHTML = '<div class="b"></div>';
  const mount = () => { const s = document.getElementById('vgSlot'); if (s) s.appendChild(chip); else { chip.classList.add('fix'); document.body.appendChild(chip); } document.body.appendChild(modal); };
  const fmtT = s => { s = Math.max(0, s | 0); return (s / 3600 | 0) + ' ساعة و ' + ((s % 3600) / 60 | 0) + ' دقيقة'; };
  const body = () => modal.firstChild;
  async function jf(p, o) { const r = await fetch(p, o); let d = null; try { d = await r.json(); } catch (_) {} if (!r.ok) throw new Error((d && d.detail) || 'خطأ'); return d; }
  VG.refresh = async function () {
    try { const c = VG.c = await jf('/credits'); render(c); VG.cbs.forEach(f => { try { f(c); } catch (_) {} }); } catch (_) {}
  };
  function render(c) {
    document.documentElement.classList.toggle('vg-admin', !!c.admin);
    document.documentElement.classList.toggle('vg-vip', !!c.vip);
    chip.className = (c.vip ? 'vip' : (c.remaining < c.costs.HD ? 'low' : '')) + (chip.classList.contains('fix') ? ' fix' : '');
    chip.textContent = c.vip ? '👑 VIP' : '⭐ ' + c.remaining + '/' + c.daily;
    document.querySelectorAll('select#q,select#quality').forEach(sel => [...sel.options].forEach(o => {
      if (!o.dataset.t) o.dataset.t = o.textContent.replace(/\s*[(🔒].*$/, '');
      const ok = c.qualities.includes(o.value), cost = c.costs[o.value];
      o.disabled = !ok; o.textContent = o.dataset.t + (ok ? (c.vip ? '' : ' (' + cost + ' نقطة)') : ' 🔒 VIP');
      if (!ok && sel.value === o.value) sel.value = c.qualities.includes('FullHD') ? 'FullHD' : c.qualities[0];
    }));
  }
  function panel() {
    const c = VG.c; if (!c) return;
    const q = c.queue.running + c.queue.waiting;
    let h = '<h3>' + (c.vip ? '👑 حساب VIP' : '⭐ نقاطك اليوم') + '</h3>';
    if (c.vip) h += '<div class="r"><span>المستخدم</span><b>' + (c.user || '') + '</b></div><div class="r"><span>النقاط</span><b>غير محدودة</b></div><div class="r"><span>الجودة</span><b>حتى 4K</b></div><div class="r"><span>الأولوية في الطابور</span><b>نعم</b></div>';
    else h += '<div class="r"><span>المتبقي</span><b>' + c.remaining + ' / ' + c.daily + '</b></div><div class="r"><span>فيديو FullHD</span><b>' + c.costs.FullHD + ' نقطة</b></div><div class="r"><span>فيديو HD</span><b>' + c.costs.HD + ' نقطة</b></div><div class="r"><span>فيديو SD</span><b>' + c.costs.SD + ' نقطة</b></div><div class="r"><span>🤖 AI (تفريغ وفلترة تلقائية)</span><b>' + c.costs.ASR + ' نقطة</b></div><div class="r"><span>أقصى طول للفيديو</span><b>' + (c.max_seconds / 60) + ' دقيقة</b></div><div class="r"><span>2K / 4K</span><b>VIP فقط</b></div><div class="r"><span>تتجدد بعد</span><b>' + fmtT(c.reset_in) + '</b></div>';
    h += '<div class="r"><span>الطابور الآن</span><b>' + (q ? q + ' طلب' : 'فاضي') + '</b></div>';
    if (c.vip) h += '<button id="vgOut">تسجيل الخروج</button>';
    else h += '<div style="margin-top:14px;color:#8d97ab;font-size:13px">لديك حساب VIP؟ سجّل الدخول:</div><input id="vgU" placeholder="اسم المستخدم" autocomplete="username"><input id="vgP" type="password" placeholder="كلمة المرور" autocomplete="current-password"><div class="e" id="vgE"></div><button class="g" id="vgIn">دخول VIP</button>';
    if (c.admin) h += '<button class="g" onclick="location.href=\'/admin\'">لوحة الأدمن</button>';
    h += '<button id="vgX">إغلاق</button>';
    body().innerHTML = h; modal.classList.add('o');
    const $ = i => document.getElementById(i);
    $('vgX').onclick = () => modal.classList.remove('o');
    if ($('vgOut')) $('vgOut').onclick = async () => { await jf('/auth/logout', { method: 'POST' }); location.reload(); };
    if ($('vgIn')) $('vgIn').onclick = async () => {
      try { await jf('/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ user: $('vgU').value.trim(), password: $('vgP').value }) }); location.reload(); }
      catch (e) { $('vgE').textContent = e.message; }
    };
  }
  chip.onclick = async () => { await VG.refresh(); panel(); };
  modal.onclick = e => { if (e.target === modal) modal.classList.remove('o'); };
  let t = 0; const of = window.fetch;
  window.fetch = function (u, o) {
    const p = String(u), r = of.apply(this, arguments);
    if (/\/(generate|transcribe\/start|generation-status|transcribe\/status)/.test(p)) { clearTimeout(t); t = setTimeout(VG.refresh, 2500); }
    return r;
  };
  const start = () => { mount(); VG.refresh(); setInterval(VG.refresh, 60000); };
  document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', start) : start();
})();

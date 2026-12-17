/* الخلفيات (فيديو/صور) تفضل على جهاز المستخدم وتترفع وقت التصدير فقط.
   نفس الملف يعمل كسكربت في الصفحة وكـ Service Worker. */
if (typeof window !== 'undefined') {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(console.warn);
  const realFetch = window.fetch.bind(window);
  addEventListener('DOMContentLoaded', () => {
    const a = document.createElement('a');
    a.href = '/support'; a.textContent = 'الدعم الفني';
    a.style.cssText = 'position:fixed;left:150px;bottom:12px;z-index:9999;font-size:12px;padding:6px 10px;border-radius:14px;background:#333;color:#fff';
    document.body.append(a);
    realFetch('/admin/data').then(r => {          // أدوات الأدمن تختفي لغيره
      if (r.ok) {                                   // زرار لوحة الأدمن يظهر للأدمن فقط
        const b = document.createElement('a');
        b.href = '/admin'; b.textContent = '⚙ دخول اللوحة';
        b.style.cssText = 'display:inline-block;font-size:14px;padding:10px 14px;margin:0 6px;border-radius:12px;background:#b45309;color:#fff;text-decoration:none;white-space:nowrap';
        const near = [...document.querySelectorAll('button')].find(x => x.textContent.includes('استوديو الصوت'));
        if (near) near.before(b);                   // في الشريط العلوي
        else { b.style.cssText += ';position:fixed;top:8px;left:50%;transform:translateX(-50%);z-index:9999'; document.body.append(b); }
        return;
      }
      const st = document.createElement('style');
      st.textContent = '#aiFab,.ai-fab,[data-up="youtube"],#aYt,#aYtBgRow,.admin-only-hidden{display:none!important}';
      document.head.append(st);
      const hide = () => {                          // أي زرار أو خانة يوتيوب في أي صفحة
        document.querySelectorAll('button,a,summary,[role="tab"],.hint,input').forEach(e => {
          const t = e.tagName === 'INPUT' ? e.placeholder : e.textContent;
          if (t && t.length < 90 && /يوتيوب|youtu/i.test(t)) e.classList.add('admin-only-hidden');
        });
      };
      hide();
      new MutationObserver(hide).observe(document.body, { childList: true, subtree: true });
    }).catch(() => {});
  });
  const duration = f => new Promise(done => {          // مدة الفيديو تُحسب في المتصفح
    if (!f.type.startsWith('video/')) return done(0);
    const v = document.createElement('video'), url = URL.createObjectURL(f);
    const end = d => { URL.revokeObjectURL(url); done(d || 0); };
    v.preload = 'metadata'; v.onloadedmetadata = () => end(v.duration); v.onerror = () => end(0);
    setTimeout(() => end(0), 5000); v.src = url;
  });
  const xOpen = XMLHttpRequest.prototype.open, xSend = XMLHttpRequest.prototype.send;   // الرفع بالنسبة المئوية يستخدم XHR
  XMLHttpRequest.prototype.open = function (m, u) { this.__vgUrl = String(u); return xOpen.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function (body) {
    if (this.__vgUrl === '/upload/media' && body instanceof FormData) {
      const self = this, files = body.getAll('files');
      (async () => { for (const f of files) body.append('dur', String(await duration(f))); })().then(() => xSend.call(self, body));
      return;
    }
    return xSend.apply(this, arguments);
  };
  window.fetch = async (input, opts) => {
    if (input === '/upload/media' && opts && opts.body instanceof FormData)
      for (const f of opts.body.getAll('files')) opts.body.append('dur', String(await duration(f)));
    const res = await realFetch(input, opts);
    if (input === '/auth/login' && res.ok && (await res.clone().json()).admin) location.reload();   // يظهر زرار اللوحة فوق
    return res;
  };
} else {
  const BOX = 'local-media';
  const json = (d, status = 200) => new Response(JSON.stringify(d), { status, headers: { 'Content-Type': 'application/json' } });
  const al = (a, n) => Array.isArray(a) && a.length === n;
  const VID = /\.(mp4|mov|mkv|webm|avi|m4v)$/i;
  // القائمة: items[{index (الترتيب), key (مفتاح الملف في التخزين), name, kind, duration?}] + plan/starts/offsets بنفس ترتيبها
  const read = async () => {
    const r = await (await caches.open(BOX)).match('/_lm/list'); if (!r) return null;
    const m = await r.json(); m.items = m.items || []; m.plan = m.plan || []; m.starts = m.starts || []; m.offsets = m.offsets || [];
    m.items.forEach((it, i) => { if (it.key === undefined) it.key = it.index; it.index = i; });
    if (m.next === undefined) m.next = Math.max(-1, ...m.items.map(x => x.key)) + 1;
    return m;
  };
  const write = async m => { m.items.forEach((it, i) => { it.index = i; }); await (await caches.open(BOX)).put('/_lm/list', json(m)); };
  const clear = () => caches.delete(BOX);
  const fresh = () => ({ items: [], plan: [], starts: [], offsets: [], next: 0 });

  // يضيف خلفيات للقايمة بدون مسح الموجود (والتوقيت اليدوي يفضل زي ما هو)
  async function addItems(m, entries) {
    const box = await caches.open(BOX), n0 = m.items.length, aligned = n0 > 0 && al(m.plan, n0);
    const sAl = aligned && al(m.starts, n0), oAl = aligned && al(m.offsets, n0);
    let end = sAl ? Math.max(0, ...m.items.map((_, i) => m.starts[i] + m.plan[i])) : 0;
    for (const e of entries) {
      const key = m.next++;
      await box.put('/_lm/' + key, new Response(e.blob, { headers: { 'Content-Type': e.blob.type || '' } }));
      m.items.push({ index: m.items.length, key, name: e.name, kind: e.kind, ...(e.kind === 'video' && e.duration ? { duration: e.duration } : {}) });
      if (aligned) {
        const d = e.kind === 'video' ? (e.duration || 10) : 5; m.plan.push(+d.toFixed(2));
        if (sAl) { m.starts.push(+end.toFixed(2)); end += d; }
        if (oAl) m.offsets.push(0);
      }
    }
    if (!aligned) { m.plan = []; m.starts = []; m.offsets = []; } else { if (!sAl) m.starts = []; if (!oAl) m.offsets = []; }
  }

  async function save(req) {
    const fd = await req.formData(), files = fd.getAll('files'), durs = fd.getAll('dur');
    const m = (await read()) || fresh();
    await addItems(m, files.map((f, i) => ({ blob: f, name: f.name, kind: (f.type.startsWith('video/') || VID.test(f.name)) ? 'video' : 'image', duration: +durs[i] || 0 })));
    await write(m);
    return json({ message: files.length + ' media files saved on device.', total: m.items.length });
  }

  async function studio(req) {
    const res = await fetch(req), m = await read();
    if (!m || !res.ok) return res;
    const d = await res.json(), n = m.items.length;
    d.media = m.items.map(({ key, ...rest }) => rest);
    d.media_plan = al(m.plan, n) ? m.plan : [];
    d.media_starts = d.media_plan.length && al(m.starts, n) ? m.starts : [];
    d.media_offsets = d.media_plan.length && al(m.offsets, n) ? m.offsets : [];
    return json(d);
  }

  async function media(req, i) {                       // يدعم Range حتى يشتغل التقديم في الفيديو
    const m = await read(), it = m && m.items[+i];
    const hit = it && await (await caches.open(BOX)).match('/_lm/' + it.key);
    if (!hit) return fetch(req);
    const blob = await hit.blob(), range = /bytes=(\d+)-(\d*)/.exec(req.headers.get('range') || '');
    const head = { 'Content-Type': blob.type, 'Accept-Ranges': 'bytes' };
    if (!range) return new Response(blob, { headers: head });
    const a = +range[1], b = range[2] ? Math.min(+range[2], blob.size - 1) : blob.size - 1;
    head['Content-Range'] = `bytes ${a}-${b}/${blob.size}`;
    return new Response(blob.slice(a, b + 1, blob.type), { status: 206, headers: head });
  }

  async function delItem(i, req) {
    const m = await read(); if (!m) return fetch(req);
    if (i < 0 || i >= m.items.length) return json({ detail: 'الخلفية غير موجودة — حدّث الصفحة وجرّب تاني.' }, 404);
    const n = m.items.length, [it] = m.items.splice(i, 1);
    for (const k of ['plan', 'starts', 'offsets']) { if (al(m[k], n)) m[k].splice(i, 1); else m[k] = []; }
    if (!m.items.length) { await clear(); return json({ ok: true, left: 0 }); }
    if (!m.items.some(x => x.key === it.key)) await (await caches.open(BOX)).delete('/_lm/' + it.key);
    await write(m);
    return json({ ok: true, left: m.items.length });
  }

  async function split(req) {                          // قص خلفية بالموس: نسخة ثانية من نفس الملف بعدها
    const m = await read(); if (!m) return fetch(req);
    const b = await req.json(), n = m.items.length;
    if (!(b.index >= 0 && b.index < n)) return json({ detail: 'الخلفية غير موجودة — حدّث الصفحة وجرّب تاني.' }, 404);
    if (!(al(b.durations, n + 1) && al(b.starts, n + 1) && al(b.offsets, n + 1))) return json({ detail: 'توقيت القص غير مطابق لعدد الخلفيات.' }, 400);
    m.items.splice(b.index + 1, 0, { ...m.items[b.index] });
    m.plan = b.durations; m.starts = b.starts; m.offsets = b.offsets;
    await write(m);
    return json({ ok: true, total: m.items.length });
  }

  async function plan(req) {
    const m = await read();
    if (!m) return fetch(req);
    const n = m.items.length;
    if (req.method === 'DELETE') { m.plan = []; m.starts = []; m.offsets = []; }
    else {
      const b = await req.json();
      if (!al(b.durations, n)) return json({ detail: 'عدد المدد لا يطابق عدد الخلفيات.' }, 400);
      m.plan = b.durations; m.starts = al(b.starts, n) ? b.starts : []; m.offsets = al(b.offsets, n) ? b.offsets : [];
    }
    await write(m);
    return json({ ok: true, durations: m.plan, starts: m.starts });
  }

  async function exportVideo(req) {                    // هنا فقط تترفع الخلفيات للسيرفر
    const m = await read();
    if (m) {
      const box = await caches.open(BOX), fd = new FormData();
      for (const it of m.items) {
        const hit = await box.match('/_lm/' + it.key);
        if (!hit) return json({ detail: 'ملف خلفية مفقود من الجهاز، اختاره تاني.' }, 400);
        fd.append('files', await hit.blob(), it.name);
      }
      await fetch('/media/clear', { method: 'POST' }).catch(() => {});   // السيرفر بيضيف على القديم، فنبدأ بقايمة فاضية
      const up = await fetch('/upload/media', { method: 'POST', body: fd });
      if (!up.ok) return json({ detail: 'فشل رفع الخلفيات، حاول تاني.' }, up.status);
      const n = m.items.length;
      if (al(m.plan, n)) {
        const body = { durations: m.plan }; if (al(m.starts, n)) body.starts = m.starts; if (al(m.offsets, n)) body.offsets = m.offsets;
        await fetch('/media/plan', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      }
    }
    return fetch(req);
  }

  // خلفيات جت من السيرفر (Pexels / يوتيوب / فيديو مرفوع مع الصوت): نمتصها في القايمة المحلية بدل ما تتمسح
  async function absorb() {
    const sd = await (await fetch('/studio/data')).json(), m = (await read()) || fresh(), entries = [];
    for (const it of (sd.media || [])) {
      const r = await fetch('/preview/media/' + it.index); if (!r.ok) continue;
      entries.push({ blob: await r.blob(), name: it.name, kind: it.kind, duration: it.duration || 0 });
    }
    if (entries.length) { await addItems(m, entries); await write(m); }
  }
  async function serverBg(req, wants) {
    if (!(await read())) return fetch(req);            // مفيش خلفيات محلية: السيرفر هو المرجع
    await fetch('/media/clear', { method: 'POST' }).catch(() => {});
    const res = await fetch(req);
    if (res.ok && (await wants(res.clone()))) await absorb();
    return res;
  }
  const pexels = req => serverBg(req, async () => true);
  const youtube = async req => { const bg = (await req.clone().formData()).get('as_bg') === 'true'; return bg ? serverBg(req, async () => true) : fetch(req); };
  const audioUp = req => serverBg(req, async r => { try { return !!(await r.json()).video_added_as_background; } catch (_) { return false; } });
  async function reset(req) { const res = await fetch(req); if (res.ok) await clear(); return res; }   // إعادة تعيين / فتح مشروع

  self.addEventListener('install', () => self.skipWaiting());
  self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
  self.addEventListener('fetch', e => {
    const r = e.request, u = new URL(r.url), p = u.pathname;
    if (u.origin !== location.origin) return;
    const pv = /^\/preview\/media\/(\d+)$/.exec(p), md = /^\/media\/(\d+)$/.exec(p);
    if (r.method === 'POST' && p === '/upload/media') e.respondWith(save(r));
    else if (p === '/studio/data') e.respondWith(studio(r));
    else if (pv) e.respondWith(media(r, pv[1]));
    else if (r.method === 'POST' && p === '/generate') e.respondWith(exportVideo(r));
    else if (p === '/media/plan') e.respondWith(plan(r));
    else if (r.method === 'DELETE' && md) e.respondWith(delItem(+md[1], r));
    else if (r.method === 'POST' && p === '/media/split') e.respondWith(split(r));
    else if (r.method === 'POST' && (p === '/upload/audio' || p === '/upload/chunk')) e.respondWith(audioUp(r));
    else if (r.method === 'POST' && p === '/fetch/pexels') e.respondWith(pexels(r));
    else if (r.method === 'POST' && p === '/youtube/download') e.respondWith(youtube(r));
    else if (r.method === 'POST' && (p === '/cleanup' || p.startsWith('/project/open/'))) e.respondWith(reset(r));
  });
}

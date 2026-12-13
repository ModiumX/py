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
  const read = async () => { const r = await (await caches.open(BOX)).match('/_lm/list'); return r ? r.json() : null; };
  const write = async m => (await caches.open(BOX)).put('/_lm/list', json(m));
  const clear = () => caches.delete(BOX);

  async function save(req) {
    const fd = await req.formData(), files = fd.getAll('files'), durs = fd.getAll('dur');
    await clear();
    const box = await caches.open(BOX), items = [];
    for (let i = 0; i < files.length; i++) {
      await box.put('/_lm/' + i, new Response(files[i], { headers: { 'Content-Type': files[i].type } }));
      const video = files[i].type.startsWith('video/');
      items.push({ index: i, name: files[i].name, kind: video ? 'video' : 'image', ...(video && +durs[i] ? { duration: +durs[i] } : {}) });
    }
    await write({ items, plan: [] });
    return json({ message: files.length + ' media files saved on device.' });
  }

  async function studio(req) {
    const res = await fetch(req), m = await read();
    if (!m || !res.ok) return res;
    const d = await res.json();
    d.media = m.items; d.media_plan = m.plan;
    return json(d);
  }

  async function media(req, i) {                       // يدعم Range حتى يشتغل التقديم في الفيديو
    const hit = await (await caches.open(BOX)).match('/_lm/' + i);
    if (!hit) return fetch(req);
    const blob = await hit.blob(), range = /bytes=(\d+)-(\d*)/.exec(req.headers.get('range') || '');
    const head = { 'Content-Type': blob.type, 'Accept-Ranges': 'bytes' };
    if (!range) return new Response(blob, { headers: head });
    const a = +range[1], b = range[2] ? Math.min(+range[2], blob.size - 1) : blob.size - 1;
    head['Content-Range'] = `bytes ${a}-${b}/${blob.size}`;
    return new Response(blob.slice(a, b + 1, blob.type), { status: 206, headers: head });
  }

  async function exportVideo(req) {                    // هنا فقط تترفع الخلفيات للسيرفر
    const m = await read();
    if (m) {
      const box = await caches.open(BOX), fd = new FormData();
      for (const it of m.items) {
        const hit = await box.match('/_lm/' + it.index);
        if (!hit) return json({ detail: 'ملف خلفية مفقود من الجهاز، اختاره تاني.' }, 400);
        fd.append('files', await hit.blob(), it.name);
      }
      const up = await fetch('/upload/media', { method: 'POST', body: fd });
      if (!up.ok) return json({ detail: 'فشل رفع الخلفيات، حاول تاني.' }, up.status);
      if (m.plan.length === m.items.length)
        await fetch('/media/plan', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ durations: m.plan }) });
    }
    return fetch(req);
  }

  async function plan(req) {
    const m = await read();
    if (!m) return fetch(req);
    m.plan = req.method === 'DELETE' ? [] : (await req.json()).durations;
    await write(m);
    return json({ ok: true, durations: m.plan });
  }

  async function replaced(req) {                       // السيرفر بقى عنده خلفيات أحدث
    let drop = true;
    if (req.url.endsWith('/youtube/download')) drop = (await req.clone().formData()).get('as_bg') === 'true';
    const res = await fetch(req);
    if (res.ok && drop) await clear();
    return res;
  }

  self.addEventListener('install', () => self.skipWaiting());
  self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
  self.addEventListener('fetch', e => {
    const r = e.request, u = new URL(r.url), p = u.pathname;
    if (u.origin !== location.origin) return;
    const pv = /^\/preview\/media\/(\d+)$/.exec(p);
    if (r.method === 'POST' && p === '/upload/media') e.respondWith(save(r));
    else if (p === '/studio/data') e.respondWith(studio(r));
    else if (pv) e.respondWith(media(r, pv[1]));
    else if (r.method === 'POST' && p === '/generate') e.respondWith(exportVideo(r));
    else if (p === '/media/plan') e.respondWith(plan(r));
    else if (r.method === 'POST' && (p === '/fetch/pexels' || p === '/cleanup' || p === '/youtube/download' || p.startsWith('/project/open/'))) e.respondWith(replaced(r));
  });
}

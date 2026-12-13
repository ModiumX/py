(()=>{"use strict";
const G=[["🧹 إزالة الشوائب والمؤثرات",[["hum_freq","طنين الكهرباء",[[0,"إيقاف"],[50,"50 Hz"],[60,"60 Hz"]]],["declick","إزالة الطقطقة",[[0,"إيقاف"],[1,"تشغيل"]]],
["nr_strength","قوة إزالة الضوضاء",0,1,.05],["nr_mode","نوع الضوضاء",[[0,"ثابتة (مراوح/هسهسة)"],[1,"متغيّرة (جمهور - قد تؤثر على المدود الطويلة)"]]],
["dereverb","قوة إزالة الصدى",0,1,.05],["dereverb_rt60","زمن صدى المكان (ث)",.5,8,.1],
["lowpass_hz","قطع الهسهسة العالية",[[0,"إيقاف"],[16000,"16 kHz"],[12000,"12 kHz"],[10000,"10 kHz"],[8000,"8 kHz"]]],
["ai_vocals","فصل الموسيقى/الخلفية (AI)",[[0,"إيقاف"],[1,"تشغيل - AI خفيف"]]],["ai_denoise","تنظيف بالذكاء الاصطناعي",[[0,"إيقاف"],[1,"تشغيل - DeepFilterNet"]]]]],
["التنظيف",[["pre_gain","خفض مبدئي (dB)",-12,0,.5],["highpass","قطع الرمبل (Hz)",20,200,5],["denoise","إزالة الضوضاء",0,30,1]]],
["الإيكولايزر",[["warmth","دفء الجهير 140Hz",-3,8,.5],["mud_cut","تخفيف الاحتقان 250Hz",-6,3,.5],["presence","وضوح الصوت 3kHz",-3,6,.5],["harsh_cut","تخفيف الحدة 6.5kHz",-6,3,.5],["air","لمعة 9kHz+",-3,6,.5],["deesser","De-esser",0,1,.05]]],
["الضغط",[["comp_ratio","نسبة الضغط",1,6,.1],["comp_threshold","عتبة الضغط (dB)",-40,-6,1],["saturation","تشبّع دافئ",0,12,.5]]],
["الصدى (Reverb) 🕌",[["reverb_mix","كمية الصدى",0,1,.01],["reverb_time","زمن الصدى (ث)",.5,8,.1],["reverb_predelay","تأخير مبدئي (ms)",0,120,5],["reverb_damping","نعومة الذيل (Hz)",1500,12000,100],["reverb_lowcut","قطع جهير الصدى (Hz)",80,600,10]]],
["الصوت المجسّم",[["width","اتساع الستيريو",1,2.5,.05]]],
["🎧 8D ذكي",[["eight_d","قوة الحركة",0,1,.05],["eight_d_speed","مدة الانتقال (ث)",4,15,1]]],
["مستوى الصوت",[["target_lufs","الارتفاع المطلوب (LUFS)",-24,-6,.5],["true_peak","أعلى قمة (dB)",-6,-0.1,.1]]]];
const CK=["hum_freq", "declick", "nr_strength", "nr_mode", "dereverb", "dereverb_rt60", "lowpass_hz", "ai_vocals", "ai_denoise"];const CG=[["🟢 خفيف", {"تنظيف لطيف": {"nr_strength": 0.5}, "بدون إزالة (تعطيل)": {}}], ["🟡 حسب نوع المشكلة", {"ضوضاء غرفة وموبايل": {"nr_strength": 0.6, "nr_mode": 0}, "مراوح وتكييف": {"nr_strength": 0.7, "nr_mode": 0}, "هسهسة كاسيت قديم": {"nr_strength": 0.7, "nr_mode": 0, "lowpass_hz": 11000, "declick": 1}, "طنين كهرباء 50Hz": {"hum_freq": 50, "nr_strength": 0.3}, "طنين كهرباء 60Hz": {"hum_freq": 60, "nr_strength": 0.3}, "طقطقة وفرقعة": {"declick": 1, "nr_strength": 0.4}, "جمهور وسعال وضجيج متقطع": {"nr_strength": 0.6, "nr_mode": 1}}], ["🟠 إزالة الصدى", {"صدى خفيف": {"dereverb": 0.4, "dereverb_rt60": 1.5}, "صدى مسجد": {"dereverb": 0.7, "dereverb_rt60": 2.5}, "صدى حرم قوي": {"dereverb": 1, "dereverb_rt60": 4, "nr_strength": 0.3}}], ["🔴 قوي جداً", {"موسيقى وأناشيد خلفية (AI)": {"ai_vocals": 1, "nr_strength": 0.3}, "شامل للتسجيلات الملغمة": {"hum_freq": 50, "declick": 1, "nr_strength": 0.6, "nr_mode": 0, "dereverb": 0.6, "dereverb_rt60": 2.5}, "الأقوى (AI + كل شيء)": {"ai_vocals": 1, "ai_denoise": 1, "hum_freq": 50, "declick": 1, "nr_strength": 0.6, "nr_mode": 0, "dereverb": 0.8, "dereverb_rt60": 3}}]];const C={};CG.forEach(g=>Object.assign(C,g[1]));
const PG=[["🟢 عادي وطبيعي", {"الافتراضي": {}, "أصلي نظيف": {"reverb_mix": 0, "target_lufs": -16, "comp_ratio": 1.5, "presence": 1}, "هادئ طبيعي": {"reverb_mix": 0.08, "reverb_time": 1.4, "target_lufs": -15, "warmth": 1}, "إذاعة واضحة": {"presence": 3, "deesser": 0.5, "comp_ratio": 2.2, "reverb_mix": 0.06, "reverb_time": 1.2, "target_lufs": -14}}], ["🟡 متوسط", {"مسجد صغير": {"reverb_mix": 0.18, "reverb_time": 2.2, "reverb_predelay": 25, "warmth": 1.5, "target_lufs": -13}, "تلاوة دافئة": {"reverb_mix": 0.2, "reverb_time": 2.6, "reverb_damping": 4200, "warmth": 3, "saturation": 2, "mud_cut": -2, "target_lufs": -12}, "صلاة التراويح": {"reverb_mix": 0.25, "reverb_time": 3, "reverb_predelay": 35, "warmth": 2, "width": 1.3, "target_lufs": -12}, "يوتيوب متوازن": {"reverb_mix": 0.15, "reverb_time": 2, "width": 1.2, "comp_ratio": 2.2, "target_lufs": -14}, "استوديو القراء": {"reverb_mix": 0.22, "reverb_time": 2.8, "reverb_predelay": 28, "warmth": 2, "presence": 2.5, "air": 2.5, "comp_ratio": 2.2, "width": 1.3, "saturation": 2, "target_lufs": -12}, "صدى ناعم طويل": {"reverb_mix": 0.3, "reverb_time": 3, "reverb_damping": 6000, "width": 1.4, "target_lufs": -12}}], ["🟠 قوي", {"مسجد كبير": {"reverb_mix": 0.3, "reverb_time": 3.8, "reverb_predelay": 40, "reverb_damping": 4500, "warmth": 2.5, "width": 1.5, "saturation": 2, "target_lufs": -11}, "الحرم المكي": {"reverb_mix": 0.38, "reverb_time": 4.8, "reverb_predelay": 45, "reverb_damping": 4000, "reverb_lowcut": 280, "warmth": 2.5, "width": 1.7, "saturation": 3, "comp_ratio": 2.2, "target_lufs": -11}, "الحرم النبوي": {"reverb_mix": 0.34, "reverb_time": 4, "reverb_predelay": 40, "reverb_damping": 5200, "warmth": 3, "width": 1.6, "presence": 2, "target_lufs": -11}, "فيديو قصير عالي": {"reverb_mix": 0.15, "reverb_time": 2, "presence": 2.5, "comp_ratio": 2.8, "saturation": 4, "width": 1.3, "target_lufs": -9}}], ["🔴 أوفر", {"صوت سينمائي": {"reverb_mix": 0.45, "reverb_time": 5.5, "reverb_predelay": 55, "reverb_damping": 3800, "warmth": 3.5, "width": 1.9, "saturation": 4, "comp_ratio": 2.5, "presence": 2, "target_lufs": -10}, "كاتدرائية ضخمة": {"reverb_mix": 0.55, "reverb_time": 7, "reverb_predelay": 60, "reverb_damping": 3200, "reverb_lowcut": 300, "warmth": 3, "width": 2, "target_lufs": -11}, "جهير عميق مهيب": {"warmth": 6, "mud_cut": -3, "harsh_cut": -3, "presence": 1, "air": 0.5, "reverb_mix": 0.35, "reverb_time": 4.2, "reverb_damping": 3800, "saturation": 5, "width": 1.6, "target_lufs": -10}, "نقاء كريستالي": {"denoise": 12, "presence": 4, "air": 4, "harsh_cut": -3, "deesser": 0.6, "reverb_mix": 0.3, "reverb_time": 3.5, "reverb_damping": 8000, "reverb_predelay": 35, "width": 1.7, "target_lufs": -11}}], ["🟣 خرافي - قشعريرة", {"قشعريرة الحرم": {"reverb_mix": 0.42, "reverb_time": 5, "reverb_predelay": 50, "reverb_damping": 4200, "reverb_lowcut": 260, "warmth": 4, "width": 1.9, "saturation": 4, "comp_ratio": 2.4, "comp_threshold": -26, "presence": 2.5, "air": 2.5, "target_lufs": -10}, "خشوع الليل": {"reverb_mix": 0.5, "reverb_time": 6, "reverb_predelay": 70, "reverb_damping": 3500, "warmth": 4.5, "width": 2, "saturation": 3, "comp_ratio": 2, "presence": 1, "harsh_cut": -3, "air": 0.5, "target_lufs": -12}, "ليلة القدر": {"reverb_mix": 0.48, "reverb_time": 6.2, "reverb_predelay": 65, "reverb_damping": 3600, "warmth": 4, "width": 2, "presence": 2, "air": 2, "saturation": 4, "comp_ratio": 2.2, "target_lufs": -11}, "هيبة وجلال": {"warmth": 5, "reverb_mix": 0.45, "reverb_time": 5.5, "reverb_predelay": 55, "reverb_damping": 3800, "width": 2, "saturation": 6, "comp_ratio": 3, "comp_threshold": -28, "presence": 3, "target_lufs": -9.5}, "روحاني هادئ": {"reverb_mix": 0.52, "reverb_time": 7, "reverb_predelay": 80, "reverb_damping": 3300, "warmth": 3, "width": 1.8, "comp_ratio": 1.6, "presence": 1.5, "air": 1, "target_lufs": -14}, "ملحمي أقصى": {"reverb_mix": 0.6, "reverb_time": 8, "reverb_predelay": 65, "reverb_damping": 3000, "warmth": 5, "width": 2.3, "saturation": 7, "comp_ratio": 3.2, "comp_threshold": -30, "presence": 3, "air": 3, "target_lufs": -9}, "أعلى صوت ممكن": {"reverb_mix": 0.2, "reverb_time": 2.5, "saturation": 6, "comp_ratio": 3.5, "width": 1.4, "presence": 2, "target_lufs": -8, "true_peak": -0.8}}]];const P={};PG.forEach(g=>Object.assign(P,g[1]));

let V={},D={},I={},busy=false,tab=0,pStart=0,picked={};
const css=`#as{position:fixed;inset:0;z-index:105;background:#0b1512;color:#eef5f1;display:flex;flex-direction:column;direction:rtl}#as[hidden]{display:none}
#as header,#as footer{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px 14px;background:#11201b}#as h2{margin:0;font-size:18px;flex:1}
#as .h8{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin:18px 0 8px}#as .h8 h3{margin:0}#as .segs{display:flex;flex-wrap:wrap;gap:8px;max-height:220px;overflow:auto;margin-top:8px}#as .segs>div{display:flex;gap:2px;direction:rtl}
#as button,#as select{background:#18302a;border:1px solid #2a4a40;color:inherit;border-radius:10px;padding:9px 14px;font:inherit;cursor:pointer}
#as button.on{background:#d8b45a;border-color:#d8b45a;color:#1c1503;font-weight:700}#as button:disabled{opacity:.4}
#as main{display:block;flex:1;overflow:auto;padding:14px;max-width:860px;width:100%;margin:auto}#as h3{font-size:14px;color:#d8b45a;margin:18px 0 8px}
#as .chips{display:flex;gap:8px;flex-wrap:wrap}#as .r{display:grid;grid-template-columns:minmax(110px,170px) 1fr 52px;gap:10px;align-items:center;margin:6px 0}#as .r b{direction:ltr;font-weight:400;opacity:.7}
#as audio{width:100%;height:40px}#as .st{flex-basis:100%;min-height:20px;font-size:13px;opacity:.85}#as progress{width:100%;accent-color:#d8b45a}`;
document.head.insertAdjacentHTML('beforeend',`<style>${css}</style>`);
document.body.insertAdjacentHTML('beforeend',`<div id="as" hidden role="dialog" aria-label="استوديو الصوت">
<header><h2>🎚️ استوديو الصوت</h2><button id="asUp">رفع صوت</button><button id="asX">رجوع للمونتاج</button><input type="file" id="asF" accept="audio/*,video/*" hidden></header>
<header id="asTabs">${['قوالب الصوت والصدى','إزالة الشوائب والذكاء الاصطناعي','تحكم يدوي'].map((t,i)=>`<button data-t="${i}">${t}</button>`).join('')}</header>
<main id="asM"></main>
<footer><div class="st" id="asS" aria-live="polite"></div><progress id="asP" max="100" hidden></progress>
<button id="asA">▶ الأصلي</button><button id="asB" disabled>▶ بعد التعديل</button><audio id="asAu" controls></audio>
<label>بداية المعاينة (ث) <input type="number" id="asT" min="0" value="0" style="width:80px"></label>
<button data-m="preview">معاينة 30 ثانية</button><button data-m="apply" class="on">تطبيق على المونتاج</button><button data-m="export" data-f="mp3">تنزيل MP3</button><button data-m="export" data-f="wav">تنزيل WAV</button>
<button id="asR">استرجاع الأصلي</button><button id="asC" hidden>إيقاف</button></footer></div>`);
const $=i=>document.getElementById(i),au=$('asAu'),say=t=>$('asS').textContent=t;
async function api(u,o){const r=await fetch(u,o);const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.detail||'خطأ '+r.status);return j}
const defOf=(k,o)=>o[k]!==undefined?o[k]:D[k];
function apply(map,name,clean){const o=map[name];Object.keys(D).filter(k=>CK.includes(k)===clean&&!k.startsWith('eight_d')).forEach(k=>V[k]=defOf(k,o));picked[clean]=name;draw();say('تم اختيار: '+name)}
let segs=null,segKey='',stopAt=null;
const clock=t=>Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
const sel=()=>new Set(String(V.eight_d_ranges||'').split(',').filter(Boolean));
const id=([a,b])=>a.toFixed(2)+'-'+b.toFixed(2);
const PICK={'الصوت كله':()=>[],'كل الجمل':s=>s,'الجمل الطويلة':s=>s.filter(([a,b])=>b-a>=5),'جملة وجملة':s=>s.filter((_,i)=>i%2===0),'أطول 3 جمل':s=>[...s].sort((x,y)=>(y[1]-y[0])-(x[1]-x[0])).slice(0,3).sort((x,y)=>x[0]-y[0])};
// نفس طريقة اكتشاف الجمل في محرك 8D
async function findPhrases(){const r=await fetch('/audio/file/original?'+Date.now());if(!r.ok)throw new Error('تعذر تحميل الصوت');
 const buf=await new OfflineAudioContext(1,1,8000).decodeAudioData(await r.arrayBuffer()),ch=[...Array(buf.numberOfChannels)].map((_,c)=>buf.getChannelData(c)),H=400,env=[];
 for(let a=0;a<buf.length;a+=H){let e=0;for(let i=a;i<a+H;i++){let v=0;for(const c of ch)v+=c[i]||0;v/=ch.length;e+=v*v}env.push(10*Math.log10(e/H+1e-12))}
 const s=[...env].sort((x,y)=>x-y),q=p=>s[Math.floor((s.length-1)*p)],top=q(.95),th=Math.min(Math.max(top-28,q(.1)+6),top-10),runs=[];
 env.forEach((v,i)=>{if(v<=th)return;const l=runs[runs.length-1];if(l&&i-l[1]<=7)l[1]=i+1;else runs.push([i,i+1])});
 return runs.map(([a,b])=>[a/20,b/20]).filter(([a,b])=>b-a>=1.5)}
function paint(){const s=sel();document.querySelectorAll('[data-s]').forEach(b=>b.classList.toggle('on',s.has(id(segs[+b.dataset.s]))));
 document.querySelectorAll('[data-d]').forEach(b=>b.classList.toggle('on',+V.eight_d===+b.dataset.d&&!+V.eight_d_delay));
 $('asN').textContent=s.size?`8D على ${s.size} جملة بس`:'مفيش تحديد: 8D الذكي على الصوت كله'}
function choose(list){V.eight_d_ranges=list.map(id).join(',');if(list.length&&!+V.eight_d&&!+V.eight_d_delay){V.eight_d=.8;V.eight_d_speed=7}paint()}
function playSeg([a,b]){side='A';isPrev=false;stopAt=b;play('/audio/file/original?'+Date.now(),a)}
function phrases(){const box=$('asG');if(!box)return;
 if(!I.has_audio){box.innerHTML='<p>ارفع صوت الأول</p>';return}
 const key=I.name+'|'+I.duration;if(segKey!==key){if(segKey)V.eight_d_ranges='';segKey=key;segs=null}
 if(!segs){box.innerHTML='<button id="asFind">اعرض جمل الصوت</button>';
  $('asFind').onclick=async e=>{const k=segKey;e.target.disabled=true;e.target.textContent='جاري تحليل الصوت...';try{const s=await findPhrases();if(k===segKey)segs=s}catch(x){say('خطأ: '+x.message)}if(tab===0)phrases()};paint();return}
 if(!segs.length){box.innerHTML='<p>مفيش جمل واضحة أطول من ثانية ونص</p>';return}
 box.innerHTML=`<div class="chips">${Object.keys(PICK).map(n=>`<button data-q="${n}">${n}</button>`).join('')}</div><div class="segs">${segs.map(([a,b],i)=>`<div><button data-s="${i}">${i+1}) ${clock(a)} - ${clock(b)}</button><button data-l="${i}" aria-label="اسمع الجملة ${i+1}">▶</button></div>`).join('')}</div>`;
 box.querySelectorAll('[data-q]').forEach(b=>b.onclick=()=>choose(PICK[b.dataset.q](segs)));
 box.querySelectorAll('[data-s]').forEach(b=>b.onclick=()=>{const s=sel(),k=id(segs[+b.dataset.s]);s.has(k)?s.delete(k):s.add(k);choose(segs.filter(g=>s.has(id(g))))});
 box.querySelectorAll('[data-l]').forEach(b=>b.onclick=()=>playSeg(segs[+b.dataset.l]));paint()}
const ai=k=>(k==='ai_vocals'&&!I.caps.demucs)||(k==='ai_denoise'&&!I.caps.deepfilter);
function draw(){if(!I.defaults)return;document.querySelectorAll('#asTabs button').forEach(b=>b.classList.toggle('on',+b.dataset.t===tab));
 const m=$('asM');
 if(tab<2){const groups=tab?CG:PG;m.innerHTML=(tab?`<p>فصل الصوت (AI خفيف): ${I.caps.demucs?'جاهز ✅':'غير مثبت ❌'} | DeepFilterNet: ${I.caps.deepfilter?'جاهز ✅':'غير مثبت ❌'}</p>`:`<div class="h8"><h3>🎧 8D ذكي (البس السماعة)</h3><button id="asE" aria-pressed="${!!+V.eight_d_target}" class="${+V.eight_d_target?'on':''}">${+V.eight_d_target?'✓ ':''}8D على الصدى بس</button></div>${+V.eight_d_target?`<p>${+V.reverb_mix>0?'الصدى بيتحرك والصوت ثابت':'⚠️ مفيش صدى: اختار قالب فيه صدى من تحت'}</p>`:''}<div class="chips">`+[[0,'إيقاف',7],[.6,'هادي',10],[.8,'متوسط',7],[1,'واضح',5]].map(([v,n,sp])=>`<button data-d="${v}" data-sp="${sp}" class="${+V.eight_d===v&&!+V.eight_d_delay?'on':''}">${n}</button>`).join('')+'</div><p>ناحية قبل ناحية (بتبدّل مع الجمل)</p><div class="chips">'+[[15,'خفيف'],[25,'الأفضل'],[40,'واضح']].map(([v,n])=>`<button data-h="${v}" class="${+V.eight_d_delay===v?'on':''}">${n}</button>`).join('')+'</div>'+'<p id="asN"></p><div id="asG"></div>')+groups.map(([t,o])=>`<h3>${t}</h3><div class="chips">${Object.keys(o).map(n=>`<button data-p="${n}" class="${picked[!!tab]===n?'on':''}">${n}</button>`).join('')}</div>`).join('');
  if(!tab)$('asE').onclick=()=>{V.eight_d_target=+V.eight_d_target?0:1;if(V.eight_d_target){if(!+V.eight_d&&!+V.eight_d_delay)V.eight_d=.8;if(!+V.reverb_mix){V.reverb_mix=.25;V.reverb_time=2.6;say('ضفت صدى متوسط، وتقدر تغيره من القوالب')}}draw()};
  m.querySelectorAll('[data-h]').forEach(b=>b.onclick=()=>{V.eight_d_delay=+V.eight_d_delay===+b.dataset.h?0:+b.dataset.h;if(V.eight_d_delay)V.eight_d=0;draw()});
  m.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{V.eight_d=+b.dataset.d;V.eight_d_speed=+b.dataset.sp;V.eight_d_delay=0;draw()});m.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>apply(tab?C:P,b.dataset.p,!!tab));if(!tab)phrases();return}
 m.innerHTML=G.map(([t,rows])=>`<h3>${t}</h3>`+rows.map(([k,l,a,b,s])=>`<label class="r"><span>${l}</span>${Array.isArray(a)?`<select data-k="${k}" ${ai(k)?'disabled':''}>${a.map(o=>`<option value="${o[0]}" ${+o[0]===+V[k]?'selected':''}>${o[1]}</option>`).join('')}</select>`:`<input type="range" data-k="${k}" min="${a}" max="${b}" step="${s}" value="${V[k]}">`}<b>${V[k]}</b></label>`).join('')).join('');
 m.querySelectorAll('[data-k]').forEach(e=>e.oninput=()=>{V[e.dataset.k]=+e.value;e.parentNode.querySelector('b').textContent=e.value;picked={}})}
function lock(v){busy=v;document.querySelectorAll('#as [data-m],#asR,#asUp').forEach(b=>b.disabled=v||(!I.has_audio&&b.id!=='asUp'));$('asC').hidden=$('asP').hidden=!v}
async function refresh(){I=await api('/audio/info');D=I.defaults;if(!Object.keys(V).length)V={...D};$('asR').hidden=!I.applied;lock(false);draw();say(I.has_audio?`الملف: ${I.name} (${Math.round(I.duration)} ثانية)${I.applied?' — النسخة المحسنة مطبقة':''}`:'ارفع ملف صوت أو فيديو للبدء')}
function play(src,t){const keep=t??au.currentTime;au.src=src;au.onloadedmetadata=()=>{au.currentTime=Math.min(keep,au.duration||0);au.play()}}
let isPrev=false,side='';
au.ontimeupdate=()=>{if(stopAt!==null&&au.currentTime>=stopAt){stopAt=null;au.pause()}};
$('asA').onclick=()=>{stopAt=null;const t=au.currentTime+(side==='B'&&isPrev?pStart:0);side='A';play('/audio/file/original?'+Date.now(),t)};
$('asB').onclick=()=>{stopAt=null;const t=Math.max(0,au.currentTime-(side==='A'&&isPrev?pStart:0));side='B';play('/audio/file/result?'+Date.now(),t)};
async function watch(mode,fmt){lock(true);let j;try{do{await new Promise(r=>setTimeout(r,1200));j=await api('/audio/status');$('asP').value=j.progress||0;say(j.message||'')}while(j.status==='processing');
 if(j.status!=='completed')throw new Error(j.message);const info=`الارتفاع: قبل ${j.lufs_in??'?'} ← بعد ${j.lufs_out??'?'} LUFS`;
 if(mode==='export'){const a=document.createElement('a');a.href='/audio/file/result';a.download='mastered.'+fmt;a.click()}
 if(mode==='apply'&&window.__studioReload)await window.__studioReload();
 await refresh();isPrev=mode==='preview';$('asB').disabled=false;say((mode==='apply'?'تم تطبيق الصوت على المونتاج. ':'')+info);if(isPrev){side='B';play('/audio/file/result?'+Date.now(),0)}
}catch(e){lock(false);say('خطأ: '+e.message)}}
document.querySelectorAll('#as [data-m]').forEach(b=>b.onclick=async()=>{au.pause();const mode=b.dataset.m,fmt=b.dataset.f||'mp3';lock(true);
 try{const r=await api('/audio/render',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode,fmt,params:V,start:+$('asT').value})});if(mode==='preview')pStart=r.start;watch(mode,fmt)}catch(e){lock(false);say(e.message)}});
$('asC').onclick=()=>api('/audio/cancel',{method:'POST'});
$('asR').onclick=async()=>{try{await api('/audio/revert',{method:'POST'});window.__studioReload&&await window.__studioReload();await refresh()}catch(e){say(e.message)}};
$('asUp').onclick=()=>$('asF').click();
$('asF').onchange=async e=>{const f=e.target.files[0];if(!f)return;V.eight_d_ranges='';segs=null;segKey='';const fd=new FormData();fd.append('file',f);lock(true);say('جاري الرفع...');
 try{await api('/upload/audio',{method:'POST',body:fd});au.removeAttribute('src');$('asB').disabled=true;window.__studioReload&&await window.__studioReload();await refresh()}catch(x){lock(false);say(x.message)}e.target.value=''};
async function open(){window.__studioPause&&window.__studioPause();$('as').hidden=false;try{await refresh();if(I.job.status==='processing')watch('preview')}catch(e){say(e.message)}}
$('asX').onclick=()=>{au.pause();$('as').hidden=true};
addEventListener('keydown',e=>{if($('as').hidden)return;e.stopImmediatePropagation();if(e.key==='Escape')$('asX').click()},true);
const btn=document.createElement('button');btn.type='button';btn.id='asBtn';btn.className='btn';btn.textContent='🎚️ استوديو الصوت';btn.onclick=open;
const bar=document.getElementById('actions');if(bar)bar.insertBefore(btn,document.getElementById('btnSettings'));else{btn.style.cssText='position:fixed;bottom:80px;right:12px;z-index:90;padding:12px;border-radius:12px';document.body.appendChild(btn)}
document.querySelectorAll('#asTabs button').forEach(b=>b.onclick=()=>{tab=+b.dataset.t;draw()});
})();

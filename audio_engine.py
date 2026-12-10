"""محرك استوديو الصوت (منقول من studio.py). يعمل في عملية منفصلة: python audio_engine.py job.json"""
import os, re, sys, json, glob, shutil, subprocess, tempfile, importlib.util
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, oaconvolve

SR = 48000
DEFAULTS = dict(
    pre_gain=-6, highpass=70, denoise=8, mud_cut=-1.5, presence=1.5,
    harsh_cut=-2, air=1.5, deesser=0.35, comp_ratio=1.8, comp_threshold=-24,
    reverb_mix=0.0, reverb_time=2.5, reverb_predelay=30, reverb_damping=5000,
    reverb_lowcut=250, target_lufs=-11, true_peak=-1.0,
    warmth=0, width=1.0, saturation=0,
    hum_freq=0, declick=0, nr_strength=0, nr_mode=0, dereverb=0, dereverb_rt60=2.5,
    lowpass_hz=0, ai_vocals=0, ai_denoise=0,
)

def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr[-800:])
    return r.stderr

def measure_lufs(path, cut=()):
    out = run(["ffmpeg", "-hide_banner", *cut, "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"])
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
    return float(m[-1]) if m else None

def clean_chain(p):
    f = [f"volume={p['pre_gain']}dB", "adeclip", f"highpass=f={p['highpass']}:poles=2"]
    if p["denoise"] > 0: f.append(f"afftdn=nr={p['denoise']}:nf=-50:tn=1")
    for freq, w, g in ((250, 1.0, p["mud_cut"]), (3200, 0.9, p["presence"]), (6500, 1.2, p["harsh_cut"])):
        if g: f.append(f"equalizer=f={freq}:t=q:w={w}:g={g}")
    if p["air"]: f.append(f"highshelf=f=9000:g={p['air']}")
    if p["warmth"]: f.append(f"lowshelf=f=140:g={p['warmth']}")
    if p["saturation"] > 0: f.append(f"volume={p['saturation']}dB,asoftclip=type=tanh,volume=-{p['saturation']}dB")
    if p["deesser"] > 0: f.append(f"deesser=i={p['deesser']}:m=0.5:f=0.5")
    if p["comp_ratio"] > 1:
        f.append(f"acompressor=threshold={p['comp_threshold']}dB:ratio={p['comp_ratio']}:attack=25:release=250:makeup=2")
    return ",".join(f)

def make_ir(rt60, predelay_ms, damping, lowcut, channels):
    rng = np.random.default_rng(7)
    n = int(rt60 * SR); t = np.arange(n) / SR
    ir = rng.standard_normal((channels, n)) * (10 ** (-3 * t / rt60))   # decay 60dB خلال rt60
    ir *= (1 - np.exp(-t / 0.02))                                       # دخول ناعم للذيل
    ir = sosfilt(butter(2, damping, "low", fs=SR, output="sos"), ir, axis=1)
    ir = sosfilt(butter(2, lowcut, "high", fs=SR, output="sos"), ir, axis=1)
    ir = np.pad(ir, ((0, 0), (int(predelay_ms / 1000 * SR), 0)))
    return ir / np.sqrt((ir ** 2).sum(axis=1, keepdims=True))

def add_reverb(src, dst, p):
    sr, x = wavfile.read(src); x = x.astype(np.float32)
    if x.ndim == 1: x = x[:, None]
    x = x.T; mix = float(p["reverb_mix"])
    ir = make_ir(p["reverb_time"], p["reverb_predelay"], p["reverb_damping"], p["reverb_lowcut"], x.shape[0])
    tail = ir.shape[1]
    xp = np.pad(x, ((0, 0), (0, tail)))
    wet = np.stack([fftconvolve(xp[c], ir[c])[: xp.shape[1]] for c in range(x.shape[0])])
    wet *= (np.sqrt((x ** 2).mean()) / (np.sqrt((wet ** 2).mean()) + 1e-9))  # نفس مستوى الأصل
    out = xp + wet * mix
    wavfile.write(dst, sr, out.T.astype(np.float32))


# ===================== إزالة الشوائب والمؤثرات =====================
CLEAN_KEYS = ["hum_freq", "declick", "nr_strength", "nr_mode", "dereverb", "dereverb_rt60", "lowpass_hz", "ai_vocals", "ai_denoise"]

def ai_caps():
    return {"demucs": importlib.util.find_spec("demucs") is not None,
            "deepfilter": bool(shutil.which("deepFilter") or shutil.which("deepfilter"))}

def _load(path):
    x = wavfile.read(path)[1].astype(np.float32)
    return (x[:, None] if x.ndim == 1 else x).T

def _save(path, x): wavfile.write(path, SR, np.ascontiguousarray(x.T.astype(np.float32)))

def _per_channel(x, fn):
    """لو التسجيل مونو تقريباً نعالج قناة واحدة وننسخها (أسرع وأنظف)."""
    if x.shape[0] == 2 and np.corrcoef(x[0], x[1])[0, 1] > 0.98:
        y = fn(x[0]); return np.stack([y, y])
    return np.stack([fn(c) for c in x])

def dereverb_ch(c, strength, rt60):
    """مرحلتان: (1) WPE الإحصائي يشيل الصدى المتأخر، (2) تقصير الذيل الباقي بنموذج التحلل الأسي."""
    from nara_wpe.wpe import wpe_v8
    from scipy.signal import stft, istft
    from scipy.ndimage import uniform_filter
    n, hop = 2048, 512
    _, _, Z = stft(c, SR, nperseg=n, noverlap=n - hop)
    nb = int(12000 / (SR / n)); taps = int(12 + 20 * strength)
    Y = Z[:nb][:, None, :]; out = Y.copy()
    for a in range(0, Y.shape[2], 1500):
        seg = Y[:, :, a:a + 1500]
        if seg.shape[2] > taps + 8:
            out[:, :, a:a + 1500] = wpe_v8(seg, taps=taps, delay=2, iterations=3, statistics_mode="full")
    Z2 = Z.copy(); Z2[:nb] = out[:, 0, :]
    P = np.abs(Z2) ** 2; Psm = P.copy()
    for i in range(1, P.shape[1]): Psm[:, i] = .6 * Psm[:, i - 1] + .4 * P[:, i]
    Tl = .10; nl = max(1, int(round(Tl * SR / hop)))
    late = np.zeros_like(P); late[:, nl:] = np.exp(-2 * (3 * np.log(10) / max(rt60, .2)) * Tl) * Psm[:, :-nl]
    r = P / (late + 1e-12)                                 # قريب من 1 = ذيل متحلل، أكبر = صوت مباشر
    floor = 10 ** (-(4 + 8 * strength) / 20)
    G = np.clip((r - .8) / .35, floor, 1.0)
    G = uniform_filter(G, size=(3, 3))
    _, y = istft(Z2 * G, SR, nperseg=n, noverlap=n - hop)
    y = y[:len(c)]; return np.pad(y, (0, len(c) - len(y))).astype(np.float32)

def denoise_ch(c, strength, adaptive):
    import noisereduce as nr
    kw = dict(y=c, sr=SR, prop_decrease=float(strength), n_fft=2048, stationary=not adaptive)
    if not adaptive:   # نبحث عن أهدأ نصف ثانية كعيّنة للضوضاء
        w = SR // 20; e = np.sqrt(np.convolve(c[:len(c) // w * w] ** 2, np.ones(w) / w, "valid")[::w // 2])
        k = 10; roll = np.convolve(e, np.ones(k) / k, "valid")
        if len(roll): a = int(np.argmin(roll)) * (w // 2); kw["y_noise"] = c[a:a + SR // 2]
    else:
        kw.update(time_constant_s=1.0, thresh_n_mult_nonstationary=2.0)
    return nr.reduce_noise(**kw).astype(np.float32)

def _to_48k(src, dst): run(["ffmpeg", "-y", "-i", src, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", dst])

def demucs_vocals(path, d):
    import glob
    run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs", "--float32", "-o", os.path.join(d, "dm"), path])
    f = glob.glob(os.path.join(d, "dm", "htdemucs", "*", "vocals.wav"))
    if not f: raise RuntimeError("Demucs لم ينتج ملف الصوت")
    o = os.path.join(d, "c_voc.wav"); _to_48k(f[0], o); return o

def deepfilter(path, d):
    import glob
    exe = shutil.which("deepFilter") or shutil.which("deepfilter"); out = os.path.join(d, "df"); os.makedirs(out, exist_ok=True)
    run([exe, path, "-o", out]); f = glob.glob(os.path.join(out, "*.wav"))
    if not f: raise RuntimeError("DeepFilterNet لم ينتج ملف الصوت")
    o = os.path.join(d, "c_df.wav"); _to_48k(f[0], o); return o

def cleanup(src, dst, p, d, cut=()):
    """يرجع True لو تم تنظيف الملف وكتب النتيجة في dst."""
    if not any([p["hum_freq"], p["declick"], p["nr_strength"] > 0, p["dereverb"] > 0, p["lowpass_hz"], p["ai_vocals"], p["ai_denoise"]]):
        return False
    caps = ai_caps()
    if p["ai_vocals"] and not caps["demucs"]: raise RuntimeError("فصل الموسيقى بالذكاء الاصطناعي يحتاج Demucs - شغّل install_ai.bat أولاً")
    if p["ai_denoise"] and not caps["deepfilter"]: raise RuntimeError("DeepFilterNet غير مثبت - شغّل install_deepfilter.bat أولاً")
    f = []
    if p["hum_freq"]: f += [f"bandreject=f={int(p['hum_freq'] * k)}:width_type=h:w=3" for k in range(1, 7) if p["hum_freq"] * k < 16000]
    if p["declick"]: f.append("adeclick")
    if p["lowpass_hz"]: f.append(f"lowpass=f={int(p['lowpass_hz'])}")
    c0 = os.path.join(d, "c0.wav")
    run(["ffmpeg", "-y", *cut, "-i", src, *(["-af", ",".join(f)] if f else []), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", c0])
    cur = demucs_vocals(c0, d) if p["ai_vocals"] else c0
    x = _load(cur)
    if p["dereverb"] > 0: x = _per_channel(x, lambda c: dereverb_ch(c, p["dereverb"], p["dereverb_rt60"]))
    if p["ai_denoise"]:
        tmp = os.path.join(d, "c_pre_df.wav"); _save(tmp, x); x = _load(deepfilter(tmp, d))
    if p["nr_strength"] > 0: x = _per_channel(x, lambda c: denoise_ch(c, p["nr_strength"], p["nr_mode"] >= 1))
    _save(dst, x); return True


# ===================== تحسينات المستوى الأعلى =====================
RANGES = dict(pre_gain=(-12,0), highpass=(20,200), denoise=(0,30), mud_cut=(-6,3), presence=(-3,6), harsh_cut=(-6,3), air=(-3,6),
    deesser=(0,1), comp_ratio=(1,6), comp_threshold=(-40,-6), reverb_mix=(0,1), reverb_time=(.5,8), reverb_predelay=(0,120),
    reverb_damping=(1500,12000), reverb_lowcut=(80,600), target_lufs=(-24,-6), true_peak=(-6,-.1), warmth=(-3,8), width=(1,2.5),
    saturation=(0,12), hum_freq=(0,60), declick=(0,1), nr_strength=(0,1), nr_mode=(0,1), dereverb=(0,1), dereverb_rt60=(.5,8),
    lowpass_hz=(0,16000), ai_vocals=(0,1), ai_denoise=(0,1))

def say(pct, msg): print(f"@@{int(pct)}|{msg}", flush=True)

def df_exe(): return shutil.which("deep-filter") or shutil.which("deepFilter") or shutil.which("deepfilter")

def ai_caps():
    return {"demucs": importlib.util.find_spec("demucs") is not None, "deepfilter": bool(df_exe())}

def chunked(x, fn, secs=60, over=1.0):
    """معالجة على أجزاء مع تداخل ناعم، حتى لا تمتلئ الرام."""
    n, size, o = x.shape[1], int(secs * SR), int(over * SR)
    if n <= size + o: return fn(x)
    out = np.zeros_like(x)
    for a in range(0, n, size):
        y = fn(x[:, a:a + size + o]); m = y.shape[1]
        if a: 
            k = min(o, m); y[:, :k] *= np.linspace(0, 1, k, dtype=np.float32)
        if a + size < n and m > size: y[:, size:] *= np.linspace(1, 0, m - size, dtype=np.float32)
        out[:, a:a + m] += y
    return out

def denoise_ch(c, strength, adaptive):
    import noisereduce as nr
    kw = dict(y=c, sr=SR, prop_decrease=float(strength), n_fft=2048, stationary=not adaptive)
    if adaptive: kw.update(time_constant_s=1.0, thresh_n_mult_nonstationary=2.0)
    elif len(c) > SR:   # أهدأ نصف ثانية كعينة ضوضاء (حساب سريع)
        h = SR // 20; e = (c[:len(c) // h * h].reshape(-1, h) ** 2).mean(axis=1)
        a = int(np.argmin(np.convolve(e, np.ones(10) / 10, "valid"))) * h; kw["y_noise"] = c[a:a + SR // 2]
    return nr.reduce_noise(**kw).astype(np.float32)

def demucs_vocals(path, d):
    x = _load(path); n = x.shape[1]; size, o = 60 * SR, 2 * SR; parts = []
    for i, a in enumerate(range(0, n, size)):
        p = os.path.join(d, f"dm{i:04d}.wav"); _save(p, x[:, a:a + size + o]); parts.append((a, p))
    del x
    out = np.zeros((2, n), np.float32)
    for i, (a, p) in enumerate(parts):
        say(10 + 40 * i / len(parts), f"الذكاء الاصطناعي يفصل الصوت: جزء {i+1} من {len(parts)}")
        run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs", "--float32", "--segment", "7", "-o", os.path.join(d, "dm"), p])
        v = os.path.join(d, "v.wav"); _to_48k(os.path.join(d, "dm", "htdemucs", f"dm{i:04d}", "vocals.wav"), v)
        y = _load(v)[:, :n - a].copy(); m = y.shape[1]
        if a: k = min(o, m); y[:, :k] *= np.linspace(0, 1, k, dtype=np.float32)
        if a + size < n and m > size: y[:, size:] *= np.linspace(1, 0, m - size, dtype=np.float32)
        out[:, a:a + m] += y
    res = os.path.join(d, "c_voc.wav"); _save(res, out); return res

def deepfilter(path, d):
    out = os.path.join(d, "df"); os.makedirs(out, exist_ok=True)
    run([df_exe(), "-D", "-o", out, path])
    o = os.path.join(d, "c_df.wav"); _to_48k(os.path.join(out, os.path.basename(path)), o); return o

def cleanup(src, dst, p, d, cut=()):
    if not any([p["hum_freq"], p["declick"], p["nr_strength"] > 0, p["dereverb"] > 0, p["lowpass_hz"], p["ai_vocals"], p["ai_denoise"]]):
        return False
    caps = ai_caps()
    if p["ai_vocals"] and not caps["demucs"]: raise RuntimeError("Demucs غير مثبت على السيرفر")
    if p["ai_denoise"] and not caps["deepfilter"]: raise RuntimeError("DeepFilterNet غير مثبت على السيرفر")
    f = []
    if p["hum_freq"]: f += [f"bandreject=f={int(p['hum_freq']*k)}:width_type=h:w=3" for k in range(1, 7)]
    if p["declick"]: f.append("adeclick")
    if p["lowpass_hz"]: f.append(f"lowpass=f={int(p['lowpass_hz'])}")
    c0 = os.path.join(d, "c0.wav"); say(5, "تجهيز الملف")
    run(["ffmpeg", "-y", *cut, "-i", src, "-vn", *(["-af", ",".join(f)] if f else []), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", c0])
    x = _load(demucs_vocals(c0, d) if p["ai_vocals"] else c0)
    if p["dereverb"] > 0:
        say(52, "إزالة الصدى"); x = chunked(x, lambda s: _per_channel(s, lambda c: dereverb_ch(c, p["dereverb"], p["dereverb_rt60"])))
    if p["ai_denoise"]:
        say(62, "تنظيف بالذكاء الاصطناعي"); t = os.path.join(d, "pre_df.wav"); _save(t, x); x = _load(deepfilter(t, d))
    if p["nr_strength"] > 0:
        say(68, "إزالة الضوضاء"); x = chunked(x, lambda s: _per_channel(s, lambda c: denoise_ch(c, p["nr_strength"], p["nr_mode"] >= 1)))
    _save(dst, x); return True

def add_reverb(src, dst, p):
    x = _load(src)
    ir = make_ir(p["reverb_time"], p["reverb_predelay"], p["reverb_damping"], p["reverb_lowcut"], x.shape[0]).astype(np.float32)
    out = np.pad(x, ((0, 0), (0, ir.shape[1])))
    for c in range(x.shape[0]):
        wet = oaconvolve(out[c], ir[c])[:out.shape[1]].astype(np.float32)
        wet *= np.sqrt(np.mean(x[c] ** 2)) / (np.sqrt(np.mean(wet ** 2)) + 1e-9)
        out[c] += wet * float(p["reverb_mix"])
    _save(dst, out)

def master(src_path, out_path, params, start=None, duration=None):
    p = dict(DEFAULTS)
    for k, v in params.items():
        if k in RANGES and np.isfinite(float(v)): p[k] = float(np.clip(float(v), *RANGES[k]))
    with tempfile.TemporaryDirectory() as d:
        s0, s1, s2, s3 = (os.path.join(d, f"s{i}.wav") for i in range(4))
        cut = ["-ss", str(start), "-t", str(duration)] if duration else []
        cleaned = cleanup(src_path, s0, p, d, cut)
        say(75, "الإيكولايزر والضغط")
        run(["ffmpeg", "-y", *([] if cleaned else cut), "-i", s0 if cleaned else src_path, "-vn", "-af", clean_chain(p), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_f32le", s1])
        lufs_in = measure_lufs(src_path, cut)
        if p["reverb_mix"] > 0: say(82, "إضافة الصدى"); add_reverb(s1, s2, p)
        else: s2 = s1
        now = measure_lufs(s2)
        if now is None or now <= -69: raise RuntimeError("الصوت صامت أو قصير جدًا")
        say(90, "ضبط مستوى الصوت")
        lim = 10 ** (p["true_peak"] / 20); gain = p["target_lufs"] - now
        wide = f"extrastereo=m={p['width']}:c=false," if p["width"] > 1.01 else ""
        for _ in range(3):   # ليميتر بمعدل 192k لحماية القمم الحقيقية
            run(["ffmpeg", "-y", "-i", s2, "-af", f"{wide}volume={gain}dB,aresample=192000,alimiter=limit={lim:.4f}:attack=5:release=60:level=false,aresample={SR}", "-c:a", "pcm_f32le", s3])
            diff = p["target_lufs"] - measure_lufs(s3)
            if abs(diff) < 0.3: break
            gain += diff
        ext = out_path.rsplit(".", 1)[-1]
        enc = {"mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], "m4a": ["-c:a", "aac", "-b:a", "320k"], "wav": ["-c:a", "pcm_s24le"]}[ext]
        run(["ffmpeg", "-y", "-i", s3, *enc, out_path])
        return {"lufs_in": lufs_in, "lufs_out": measure_lufs(out_path)}

if __name__ == "__main__":
    job = json.load(open(sys.argv[1], encoding="utf-8"))
    try:
        info = master(job["src"], job["out"], job["params"], job.get("start"), job.get("duration"))
        print("@@OK" + json.dumps(info), flush=True)
    except Exception as e:
        print("@@ERR" + str(e)[-500:].replace("\n", " "), flush=True); sys.exit(1)

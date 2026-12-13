"""محرك استوديو الصوت: كل المعالجة على أجزاء من الهارد، فالرام لا تزيد مع طول المقطع."""
import os, re, sys, json, shutil, subprocess, tempfile, importlib.util
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"): os.environ.setdefault(_k, "2")
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, oaconvolve, resample_poly

SR = 48000

DEFAULTS = dict(
    pre_gain=-6, highpass=70, denoise=8, mud_cut=-1.5, presence=1.5,
    harsh_cut=-2, air=1.5, deesser=0.35, comp_ratio=1.8, comp_threshold=-24,
    reverb_mix=0.0, reverb_time=2.5, reverb_predelay=30, reverb_damping=5000,
    reverb_lowcut=250, target_lufs=-11, true_peak=-1.0,
    warmth=0, width=1.0, saturation=0,
    hum_freq=0, declick=0, nr_strength=0, nr_mode=0, dereverb=0, dereverb_rt60=2.5,
    lowpass_hz=0, ai_vocals=0, ai_denoise=0,
    eight_d=0.0, eight_d_speed=7, eight_d_target=0, eight_d_delay=0,
    phrase_level=0, reverb_breathe=0, early_reflect=0,
)

RANGES = dict(pre_gain=(-12,0), highpass=(20,200), denoise=(0,30), mud_cut=(-6,3), presence=(-3,6), harsh_cut=(-6,3), air=(-3,6),
    deesser=(0,1), comp_ratio=(1,6), comp_threshold=(-40,-6), reverb_mix=(0,1), reverb_time=(.5,8), reverb_predelay=(0,120),
    reverb_damping=(1500,12000), reverb_lowcut=(80,600), target_lufs=(-24,-6), true_peak=(-6,-.1), warmth=(-3,8), width=(1,2.5),
    saturation=(0,12), hum_freq=(0,60), declick=(0,1), nr_strength=(0,1), nr_mode=(0,1), dereverb=(0,1), dereverb_rt60=(.5,8),
    lowpass_hz=(0,16000), ai_vocals=(0,1), ai_denoise=(0,1),
    eight_d=(0,1), eight_d_speed=(4,15), eight_d_target=(0,1), eight_d_delay=(0,45),
    phrase_level=(0,1), reverb_breathe=(0,1), early_reflect=(0,1))

def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr[-800:])
    return r.stderr

def say(pct, msg): print(f"@@{int(pct)}|{msg}", flush=True)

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
            for b in range(0, nb, 64):   # مجموعات ترددات صغيرة لتوفير الرام
                out[b:b + 64, :, a:a + 1500] = wpe_v8(seg[b:b + 64], taps=taps, delay=2, iterations=3, statistics_mode="full")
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

def _per_channel(x, fn):
    """لو التسجيل مونو تقريباً نعالج قناة واحدة وننسخها (أسرع وأنظف)."""
    if x.shape[0] == 2 and np.corrcoef(x[0], x[1])[0, 1] > 0.98:
        y = fn(x[0]); return np.stack([y, y])
    return np.stack([fn(c) for c in x])

def df_exe(): return shutil.which("deep-filter") or shutil.which("deepFilter") or shutil.which("deepfilter")

MODEL = os.getenv("MDX_MODEL", os.path.join(os.getenv("MODELS_DIR", os.path.dirname(os.path.abspath(__file__))), "vocals.onnx"))
RAW = ["-f", "f32le", "-ar", str(SR), "-ac", "2"]      # ملفات وسيطة خام: ستيريو float32
FRAME = 8

def ai_caps():
    return {"demucs": os.path.isfile(MODEL) and importlib.util.find_spec("onnxruntime") is not None, "deepfilter": bool(df_exe())}

def frames(path): return os.path.getsize(path) // FRAME

def read(path, start, count):
    return np.fromfile(path, np.float32, count * 2, offset=start * FRAME).reshape(-1, 2).T.copy()

def blocks(src, dst, fn, pct, msg, secs=20, over=1.0):
    """يقرأ جزءًا، يعالجه، يكتبه، مع تداخل ناعم بين الأجزاء."""
    n, size, o = frames(src), int(secs * SR), int(over * SR)
    carry = None
    with open(dst, "wb") as out:
        for a in range(0, n, size):
            say(pct + 10 * a / n, f"{msg} ({int(100 * a / n)}%)")
            x = read(src, a, size + o); m = x.shape[1]
            y = np.asarray(fn(x), np.float32)[:, :m]
            if y.shape[1] < m: y = np.pad(y, ((0, 0), (0, m - y.shape[1])))
            if carry is not None:
                k = min(carry.shape[1], m); r = np.linspace(0, 1, k, dtype=np.float32)
                y[:, :k] = y[:, :k] * r + carry[:, :k] * (1 - r)
            done = a + size >= n
            (y if done else y[:, :size]).T.tofile(out)
            carry = None if done else y[:, size:]

# ---------- فصل الصوت بموديل MDX الخفيف (بدون PyTorch) ----------
NFFT, HOP, DIMF, DIMT = 6144, 1024, 2048, 256
SEG = HOP * (DIMT - 1); TRIM = NFFT // 2; GEN = SEG - 2 * TRIM
WIN = np.hanning(NFFT + 1)[:-1].astype(np.float32)
_sess = None

def mdx_segment(w):
    global _sess
    if _sess is None:
        import onnxruntime as ort
        o = ort.SessionOptions(); o.enable_cpu_mem_arena = False; o.enable_mem_pattern = False
        o.intra_op_num_threads = 2; o.log_severity_level = 3
        _sess = ort.InferenceSession(MODEL, o, providers=["CPUExecutionProvider"])
    p = np.pad(w, ((0, 0), (TRIM, TRIM)), mode="reflect")
    spec = np.stack([np.fft.rfft(np.stack([c[i * HOP:i * HOP + NFFT] for i in range(DIMT)]) * WIN, axis=1)[:, :DIMF].T for c in p])
    inp = np.stack([spec[0].real, spec[0].imag, spec[1].real, spec[1].imag])[None].astype(np.float32)
    inp[:, :, :3] = 0
    res = _sess.run(None, {_sess.get_inputs()[0].name: inp})[0][0]
    out = np.zeros_like(p); norm = np.zeros(p.shape[1], np.float32)
    for ch in range(2):
        z = np.zeros((DIMT, NFFT // 2 + 1), np.complex64); z[:, :DIMF] = (res[2 * ch] + 1j * res[2 * ch + 1]).T
        t = np.fft.irfft(z, NFFT, axis=1) * WIN
        for i in range(DIMT): out[ch, i * HOP:i * HOP + NFFT] += t[i]
    for i in range(DIMT): norm[i * HOP:i * HOP + NFFT] += WIN ** 2
    return (out / np.maximum(norm, 1e-8))[:, TRIM:-TRIM] * 1.035

def separate(x):
    y = resample_poly(x, 147, 160, axis=1).astype(np.float32); n = y.shape[1]
    pad = GEN - n % GEN
    p = np.pad(y, ((0, 0), (TRIM, pad + TRIM)))
    v = np.concatenate([mdx_segment(p[:, i:i + SEG])[:, TRIM:-TRIM] for i in range(0, n + pad, GEN)], axis=1)[:, :n]
    return resample_poly(v, 160, 147, axis=1)

def deepfilter_block(x, d):
    i, o = os.path.join(d, "df_in.wav"), os.path.join(d, "df")
    wavfile.write(i, SR, np.ascontiguousarray(x.T))
    run([df_exe(), "-D", "-o", o, i])
    y = wavfile.read(os.path.join(o, "df_in.wav"))[1]
    if y.dtype == np.int16: y = y / 32768.0
    return np.atleast_2d(y.astype(np.float32).T)

def noise_sample(path):
    """أهدأ نصف ثانية في الملف كله (عينة ضوضاء واحدة لكل الأجزاء)."""
    best, at, step = None, 0, SR // 2
    for a in range(0, frames(path) - step + 1, step):
        e = float(np.mean(read(path, a, step) ** 2))
        if e > 1e-9 and (best is None or e < best): best, at = e, a
    return read(path, at, step).mean(axis=0)

def denoise(x, strength, adaptive, noise):
    import noisereduce as nr
    def one(c):
        kw = dict(y=c, sr=SR, prop_decrease=float(strength), n_fft=2048, stationary=not adaptive)
        if adaptive: kw.update(time_constant_s=1.0, thresh_n_mult_nonstationary=2.0)
        else: kw["y_noise"] = noise
        return nr.reduce_noise(**kw).astype(np.float32)
    return _per_channel(x, one)

def add_reverb(src, dst, p, wet_only=False):
    ir = make_ir(p["reverb_time"], p["reverb_predelay"], p["reverb_damping"], p["reverb_lowcut"], 2).astype(np.float32)
    n, L, size = frames(src), ir.shape[1], 10 * SR
    total = n + L; wetf = dst + ".wet"; tail = np.zeros((2, L), np.float32); dry = wet = 0.0
    with open(wetf, "wb") as f:
        for a in range(0, total, size):
            m = min(size, total - a)
            x = read(src, a, m) if a < n else np.zeros((2, 0), np.float32)
            dry += float(np.sum(x ** 2, dtype=np.float64))
            x = np.pad(x, ((0, 0), (0, m - x.shape[1])))
            y = np.zeros((2, m + L), np.float32); y[:, :L] = tail
            for c in range(2): y[c, :m + L - 1] += oaconvolve(x[c], ir[c])
            wet += float(np.sum(y[:, :m] ** 2, dtype=np.float64))
            y[:, :m].T.tofile(f); tail = y[:, m:].copy()
    g = np.sqrt((dry / n) / (wet / total + 1e-18)) * float(p["reverb_mix"])
    with open(dst, "wb") as f:
        for a in range(0, total, size):
            y = read(wetf, a, size) * g
            if a < n and not wet_only:
                x = read(src, a, size); y[:, :x.shape[1]] += x
            y.T.astype(np.float32).tofile(f)
    os.remove(wetf)

def mix_into(dry, wet, dst):
    """يجمع الصوت الأساسي مع الصدى (الصدى أطول بسبب الذيل)."""
    n, size = frames(dry), 10 * SR
    with open(dst, "wb") as f:
        for a in range(0, frames(wet), size):
            y = read(wet, a, size)
            if a < n:
                x = read(dry, a, size); y[:, :x.shape[1]] += x
            y.T.astype(np.float32).tofile(f)

# ---------- اندماج: تثبيت الجمل، انعكاسات المكان، صدى بيتنفس ----------
def apply_gain(src, dst, g):
    """يضرب الصوت في منحنى علو (قيمة لكل 50ms)."""
    t = (np.arange(len(g)) + .5) * (SR // 20); size = 10 * SR
    with open(dst, "wb") as out:
        for a in range(0, frames(src), size):
            x = read(src, a, size)
            (x * np.interp(np.arange(a, a + x.shape[1]), t, g)).T.astype(np.float32).tofile(out)

def level_curve(path, strength):
    """الجملة الواطية تعلى والعالية تهدى (بحد أقصى 6dB)، والتغيير في الوقفات."""
    runs, n = phrase_runs(path); hop = SR // 20; db = np.zeros(n)
    loud = [10 * np.log10(np.mean(read(path, a * hop, (b - a) * hop) ** 2) + 1e-12) for a, b in runs]
    if not runs: return np.ones(n)
    target = np.median(loud); start = 0
    for k, (a, b) in enumerate(runs):
        end = (b + runs[k + 1][0]) // 2 if k + 1 < len(runs) else n
        db[start:end] = np.clip((target - loud[k]) * strength, -6, 6); start = end
    return 10 ** (np.convolve(np.pad(db, 4, mode="edge"), np.ones(9) / 9, "valid") / 20)

def breathe_curve(dry, total, amount):
    """الصدى يوطى أثناء الكلام ويفتح بالتدريج في الوقفات."""
    runs, _ = phrase_runs(dry); g = np.ones(-(-total // (SR // 20)))
    for a, b in runs: g[a:b] = 1 - .65 * amount
    for i in range(1, len(g)):                      # ينزل بسرعة ويطلع على مهله
        k = .6 if g[i] < g[i - 1] else .15
        g[i] = g[i - 1] + k * (g[i] - g[i - 1])
    return g

def early_reflections(src, dst, amount):
    """انعكاسات سريعة من الحيطان يمين وشمال، تحسس المستمع إنه جوه المكان."""
    taps = (((11, .5), (23, .35), (37, .25)), ((17, .5), (29, .35), (43, .22)))
    irs = []
    for side in taps:
        ir = np.zeros(int(.05 * SR))
        for ms, gain in side: ir[int(ms * SR / 1000)] = gain * amount * .6
        irs.append(sosfilt(butter(1, 5000, "low", fs=SR, output="sos"), ir))
    hist = np.zeros(len(irs[0]) - 1); size = 10 * SR
    with open(dst, "wb") as out:
        for a in range(0, frames(src), size):
            x = read(src, a, size); buf = np.concatenate([hist, x.mean(axis=0)]); hist = buf[-len(hist):]
            y = x + np.stack([oaconvolve(buf, ir, "full")[len(hist):len(buf)] for ir in irs])
            y.T.astype(np.float32).tofile(out)

# ---------- 8D ذكي: الحركة تتبع جمل الصوت ووقفاته ----------
HOP8 = SR // 20   # إطار 50ms

def phrase_runs(path):
    """بداية ونهاية كل جملة (بالإطارات)، وعدد الإطارات الكلي."""
    env = []
    for a in range(0, frames(path), HOP8 * 200):
        m = read(path, a, HOP8 * 200).mean(axis=0)
        m = np.pad(m, (0, -len(m) % HOP8)).reshape(-1, HOP8)
        env.extend(10 * np.log10(np.mean(m ** 2, axis=1) + 1e-12))
    env = np.array(env)
    top = np.percentile(env, 95)
    on = env > min(max(top - 28, np.percentile(env, 10) + 6), top - 10)   # يشتغل حتى لو الوقفات قليلة
    runs = []
    for i in np.flatnonzero(on):
        if runs and i - runs[-1][1] <= 7: runs[-1][1] = i + 1    # وقفة أقل من 0.35ث = نفس الجملة
        else: runs.append([i, i + 1])
    return runs, len(env)

def motion_8d(path, swing, tail=0.0):
    """موضع الصوت لكل إطار من -1 (شمال) إلى 1 (يمين). كل جملة تبدأ من النص وترجع له."""
    runs, total = phrase_runs(path)
    if tail:
        for i, r in enumerate(runs): r[1] = min(r[1] + int(tail * 20), runs[i + 1][0] if i + 1 < len(runs) else total)
    pos = np.zeros(total); side = 1
    for a, b in runs:
        sec = (b - a) / 20
        depth = np.clip((sec - 1.5) / 2.5, 0, 1)                 # الجمل القصيرة تفضل في النص
        if not depth: continue
        k = max(1, int(round(sec / swing)))
        pos[a:b] = side * depth * np.sin(np.pi * k * np.linspace(0, 1, b - a))
        side *= (-1) ** k
    return np.convolve(np.pad(pos, 5, mode="edge"), np.ones(11) / 11, "valid")

def parse_ranges(text):
    """يحوّل "0:30-1:10, 2:00-2:20" إلى [(30, 70), (120, 140)] بالثواني، ويدمج المتداخل."""
    out = []
    for part in filter(None, (s.strip() for s in re.split(r"[,،;\n]+", str(text or "")))):
        m = re.fullmatch(r"([\d:.]+)\s*[-–]\s*([\d:.]+)", part)
        try:
            a, b = (sum(float(v) * 60 ** i for i, v in enumerate(reversed(t.split(":")))) for t in m.groups())
            if not b > a: raise ValueError
        except (AttributeError, ValueError):
            raise RuntimeError(f"فترة 8D غير مفهومة: {part} (اكتبها كده 0:30-1:10)")
        out.append((a, b))
    merged = []
    for a, b in sorted(out):
        if merged and a <= merged[-1][1]: merged[-1][1] = max(merged[-1][1], b)
        else: merged.append([a, b])
    return merged

def motion_ranges(count, ranges, swing, offset=0.0, tail=0.0):
    """حركة 8D داخل الفترات المختارة فقط. offset = بداية المقطع (للمعاينة). يرجّع الموضع وقناع الفترات."""
    n = -(-count // HOP8); t = offset + (np.arange(n) + .5) / 20
    pos, mask = np.zeros(n), np.zeros(n)
    side = 1
    for i, (a, b) in enumerate(ranges):
        b = min(b + tail, ranges[i + 1][0] if i + 1 < len(ranges) else b + tail)
        inside = (t >= a) & (t < b)
        k = max(1, int(round((b - a) / swing)))
        depth = np.clip((b - a) / 4, .5, 1)                      # الجملة الأطول حركتها أوسع
        pos[inside] = side * depth * np.sin(np.pi * k * (t[inside] - a) / (b - a))   # يبدأ من النص ويرجع له
        side *= (-1) ** k
        mask[inside] = 1
    smooth = lambda v: np.convolve(np.pad(v, 5, mode="edge"), np.ones(11) / 11, "valid")
    return smooth(pos), smooth(mask)

def lead_weight(path, ranges, offset=0.0):
    """ناحية قبل ناحية: +1 الشمال يسبق، -1 اليمين يسبق. التبديل في الوقفات بين الجمل."""
    n = -(-frames(path) // HOP8); w = np.zeros(n); side = 1; held = 0.0
    if ranges:
        for a, b in ranges:
            i, j = (max(0, int((v - offset) * 20)) for v in (a - .15, b + .15))
            w[i:j] = side; side = -side
    else:
        runs, _ = phrase_runs(path); start = 0
        for k, (a, b) in enumerate(runs):
            end = (b + runs[k + 1][0]) // 2 if k + 1 < len(runs) else n
            w[start:end] = side; held += (end - start) / 20; start = end
            if held >= 2: side, held = -side, 0.0      # مانبدلش بسرعة مع الجمل القصيرة
    return np.convolve(np.pad(w, 2, mode="edge"), np.ones(5) / 5, "valid")

def apply_delay(src, dst, w, ms):
    """الأذن التانية تسمع بعد الأولى بفرق ثابت، مع رفع بسيط ليها عشان الناحيتين يتوازنوا."""
    d = int(ms / 1000 * SR); hist = np.zeros((2, d), np.float32); size = 10 * SR
    t = (np.arange(len(w)) + .5) * HOP8
    with open(dst, "wb") as out:
        for a in range(0, frames(src), size):
            x = read(src, a, size); n = x.shape[1]
            buf = np.concatenate([hist, x], axis=1); late = buf[:, :n]; hist = buf[:, n:]
            v = np.interp(np.arange(a, a + n), t, w)
            mix = np.stack([np.clip(-v, 0, 1), np.clip(v, 0, 1)])
            y = (x * (1 - mix) + late * mix) * np.stack([1 - .07 * v, 1 + .07 * v])
            y.T.astype(np.float32).tofile(out)

def keep_level(ref, out):
    """يخلي العلو المسموع ثابت: اللي يقل من ناحية يتعوّض، على حسب إحساس الودن (شدة^0.3 لكل ودن)."""
    def loud(x):
        p = np.pad(x ** 2, ((0, 0), (0, -x.shape[1] % HOP8))).reshape(2, -1, HOP8).sum(axis=2)
        return sum(np.convolve(np.pad(c, 3, mode="edge"), np.ones(7) / 7, "valid") ** 0.3 for c in p)
    g = np.clip(((loud(ref) + 1e-9) / (loud(out) + 1e-9)) ** (1 / 0.6), .8, 1.5)
    return out * np.interp(np.arange(out.shape[1]), (np.arange(len(g)) + .5) * HOP8, g)

def apply_8d(src, dst, pos, amount, mask=None, width=1.0, focus=0.0):
    bass, shade = butter(2, 180, "low", fs=SR, output="sos"), butter(1, 2500, "low", fs=SR, output="sos")
    zb = np.zeros((len(bass), 2)); zs = [np.zeros((len(shade), 2)) for _ in range(2)]
    hist = np.zeros(64); size = 10 * SR
    t = (np.arange(len(pos)) + .5) * HOP8
    with open(dst, "wb") as out:
        for a in range(0, frames(src), size):
            x = read(src, a, size); n = x.shape[1]
            mid, side = (x[0] + x[1]) / 2, (x[0] - x[1]) / 2
            low, zb = sosfilt(bass, mid, zi=zb)                  # الجهير ثابت في النص
            buf = np.concatenate([hist, mid - low]); hist = buf[-64:]
            p = np.interp(np.arange(a, a + n), t, pos) * amount
            ang = (0.75 * p + 1) * np.pi / 4
            if mask is not None and width > 1.01:               # اتساع الستيريو خارج فترات 8D
                side = side * (1 + (width - 1) * (1 - np.interp(np.arange(a, a + n), t, mask)))
            side = side * (1 - focus * np.abs(p))              # يخلي حركة الصدى أوضح
            ears = []
            for e, (gain, far) in enumerate(((np.cos(ang), np.clip(p, 0, 1)), (np.sin(ang), np.clip(-p, 0, 1)))):
                y = np.interp(np.arange(n) + 64 - far * 0.00065 * SR, np.arange(n + 64), buf)   # فرق وصول الصوت بين الودنين
                dull, zs[e] = sosfilt(shade, y, zi=zs[e])        # الرأس يكتم الودن البعيدة
                y += (dull - y) * far * 0.8
                ears.append(low + y * gain * np.sqrt(2) + (side if e == 0 else -side))
            keep_level(x, np.stack(ears)).T.astype(np.float32).tofile(out)

def master(src_path, out_path, params, start=None, duration=None):
    p = dict(DEFAULTS)
    for k, v in params.items():
        if k in RANGES and np.isfinite(float(v)): p[k] = float(np.clip(float(v), *RANGES[k]))
    ranges = parse_ranges(params.get("eight_d_ranges"))
    echo = (p["eight_d"] > 0 or p["eight_d_delay"] > 0) and p["eight_d_target"] >= 1
    if echo and p["reverb_mix"] <= 0: raise RuntimeError("8D على الصدى محتاج صدى: اختار قالب فيه صدى")
    caps = ai_caps()
    if p["ai_vocals"] and not caps["demucs"]: raise RuntimeError("موديل فصل الصوت غير موجود على السيرفر")
    if p["ai_denoise"] and not caps["deepfilter"]: raise RuntimeError("DeepFilterNet غير مثبت على السيرفر")
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(out_path))) as d:
        cur = os.path.join(d, "0.raw"); step = [0]
        def new(): step[0] += 1; return os.path.join(d, f"{step[0]}.raw")
        def advance(nxt): nonlocal cur; os.remove(cur); cur = nxt
        cut = ["-ss", str(start), "-t", str(duration)] if duration else []
        f = []
        if p["hum_freq"]: f += [f"bandreject=f={int(p['hum_freq'] * k)}:width_type=h:w=3" for k in range(1, 7)]
        if p["declick"]: f.append("adeclick")
        if p["lowpass_hz"]: f.append(f"lowpass=f={int(p['lowpass_hz'])}")
        say(3, "تجهيز الملف")
        run(["ffmpeg", "-y", *cut, "-i", src_path, "-vn", *(["-af", ",".join(f)] if f else []), *RAW, cur])
        if not frames(cur): raise RuntimeError("الملف لا يحتوي على صوت")
        def stage(fn, pct, msg):
            nxt = new(); blocks(cur, nxt, fn, pct, msg); advance(nxt)
        if p["ai_vocals"]: stage(separate, 5, "الذكاء الاصطناعي يفصل الصوت")
        if p["dereverb"] > 0: stage(lambda x: _per_channel(x, lambda c: dereverb_ch(c, p["dereverb"], p["dereverb_rt60"])), 45, "إزالة الصدى")
        if p["ai_denoise"]: stage(lambda x: deepfilter_block(x, d), 55, "تنظيف بالذكاء الاصطناعي")
        if p["nr_strength"] > 0:
            noise = noise_sample(cur)
            stage(lambda x: denoise(x, p["nr_strength"], p["nr_mode"] >= 1, noise), 65, "إزالة الضوضاء")
        say(75, "الإيكولايزر والضغط"); nxt = new()
        run(["ffmpeg", "-y", *RAW, "-i", cur, "-af", clean_chain(p), *RAW, nxt]); advance(nxt)
        if p["phrase_level"] > 0:
            say(77, "تثبيت مستوى الجمل"); nxt = new(); apply_gain(cur, nxt, level_curve(cur, p["phrase_level"])); advance(nxt)
        if p["early_reflect"] > 0:
            say(79, "إحساس المكان"); nxt = new(); early_reflections(cur, nxt, p["early_reflect"]); advance(nxt)
        pos = mask = None
        tail = min(p["reverb_time"] * .5, 2.0) if echo else 0.0
        if p["eight_d"] > 0:
            if ranges: pos, mask = motion_ranges(frames(cur), ranges, p["eight_d_speed"], float(start or 0) if duration else 0.0, tail)
            else: pos = motion_8d(cur, p["eight_d_speed"], tail)
        lead = lead_weight(cur, ranges, float(start or 0) if duration else 0.0) if p["eight_d_delay"] > 0 else None
        def move(src):
            """يطبق القالب المختار (ناحية قبل ناحية أو الحركة) ويرجع الملف الجديد."""
            res = new()
            if lead is not None: apply_delay(src, res, lead, p["eight_d_delay"])
            else: apply_8d(src, res, pos, p["eight_d"], mask, p["width"], 0.8 if echo else 0.0)
            return res
        if p["reverb_mix"] > 0:
            say(82, "إضافة الصدى"); wet = new(); add_reverb(cur, wet, p, True)
            if p["reverb_breathe"] > 0:
                nxt = new(); apply_gain(wet, nxt, breathe_curve(cur, frames(wet), p["reverb_breathe"])); os.remove(wet); wet = nxt
            if echo:                   # الصدى لوحده يتحرك والصوت الأساسي ثابت
                say(86, "8D على الصدى بس"); moved = move(wet); os.remove(wet); wet = moved
            nxt = new(); mix_into(cur, wet, nxt); os.remove(wet); advance(nxt)
        if (pos is not None or lead is not None) and not echo:
            say(86, "تأثير 8D الذكي"); advance(move(cur))
        def lufs(path):
            m = re.findall(r"I:\s+(-?[\d.]+) LUFS", run(["ffmpeg", "-hide_banner", "-nostats", *RAW, "-i", path, "-af", "ebur128=framelog=quiet", "-f", "null", "-"]))
            return float(m[-1]) if m else None
        now = lufs(cur)
        if now is None or now <= -69: raise RuntimeError("الصوت صامت أو قصير جدًا")
        say(90, "ضبط مستوى الصوت")
        lim = 10 ** (p["true_peak"] / 20); gain = p["target_lufs"] - now; final = new()
        wide = f"extrastereo=m={p['width']}:c=false," if p["width"] > 1.01 and pos is None and lead is None else ""
        for _ in range(3):
            run(["ffmpeg", "-y", "-nostats", *RAW, "-i", cur, "-af", f"{wide}volume={gain}dB,aresample=192000,alimiter=limit={lim:.4f}:attack=5:release=60:level=false,aresample={SR}", *RAW, final])
            diff = p["target_lufs"] - lufs(final)
            if abs(diff) < 0.3: break
            gain += diff
        os.remove(cur)
        enc = {"mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], "m4a": ["-c:a", "aac", "-b:a", "320k"], "wav": ["-c:a", "pcm_s24le"]}[out_path.rsplit(".", 1)[-1]]
        run(["ffmpeg", "-y", "-nostats", *RAW, "-i", final, *enc, out_path])
        return {"lufs_in": measure_lufs(src_path, cut), "lufs_out": measure_lufs(out_path)}

if __name__ == "__main__":
    try:
        with open("/proc/self/oom_score_adj", "w") as f: f.write("900")   # لو الرام خلصت تقف المعالجة لا الموقع
    except OSError: pass
    job = json.load(open(sys.argv[1], encoding="utf-8"))
    try:
        info = master(job["src"], job["out"], job["params"], job.get("start"), job.get("duration"))
        print("@@OK" + json.dumps(info), flush=True)
    except Exception as e:
        print("@@ERR" + str(e)[-500:].replace("\n", " "), flush=True); sys.exit(1)

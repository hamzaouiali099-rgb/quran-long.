import os, math, wave, subprocess, unicodedata, time
import numpy as np, requests, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter, features

SURAH = int(os.environ.get("SURAH") or 1)
FROM = int(os.environ.get("FROM_AYAH") or 1)
TO = int(os.environ.get("TO_AYAH") or 0)
TITLE = (os.environ.get("TITLE") or "").strip()
BASMALA = (os.environ.get("BASMALA") or "1").strip() == "1"
VERT = (os.environ.get("LAYOUT") or "v").strip().lower() != "h"

FPS = 24
W, H = (1080, 1920) if VERT else (1920, 1080)
GOLD = (212, 175, 55)
CREAM = (235, 228, 205)
RECITER = "Alafasy_128kbps"
BPS = 44100 * 4
DARK = 0.6
MAXF = 190
WORD_Y = int(H * 0.34)
VERSE_TOP = int(H * (0.55 if VERT else 0.58))
VERSE_H = int(H * (0.28 if VERT else 0.26))
CIRC_Y = int(H * (0.88 if VERT else 0.90))
TITLE_Y = int(H * 0.075)
PAL = [np.array(c, np.float32) for c in
       [(255, 215, 100), (120, 255, 220), (255, 140, 200), (140, 190, 255), (255, 170, 90)]]

# ---------- خط ونص ----------
def find_font():
    if os.path.exists("assets/font.ttf"):
        return "assets/font.ttf"
    out = subprocess.run(["fc-list", ":lang=ar", "file"], capture_output=True, text=True).stdout
    paths = [l.split(":")[0].strip() for l in out.splitlines() if l.strip()]
    for key in ("AmiriQuran", "Amiri-Regular", "Amiri", "NotoNaskhArabic-Regular", "Naskh", "Scheherazade"):
        for p in paths:
            if key.lower() in p.lower():
                return p
    if paths:
        return paths[0]
    raise SystemExit("لا يوجد خط عربي")

FONT = find_font()
RAQM = features.check("raqm")
KW = dict(direction="rtl", language="ar") if RAQM else {}
print("font:", FONT, "raqm:", RAQM)

def fnt(size):
    return ImageFont.truetype(FONT, int(size),
        layout_engine=ImageFont.Layout.RAQM if RAQM else ImageFont.Layout.BASIC)

def prep(t):
    if RAQM:
        return t
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(t))

D = ImageDraw.Draw(Image.new("L", (8, 8)))

def bbox(t, f):
    return D.textbbox((0, 0), prep(t), font=f, **KW)

def base(w):
    return "".join(c for c in w if unicodedata.category(c) == "Lo")

def split_words(text):
    out = []
    for w in text.replace("\u200f", "").replace("\u200e", "").split():
        if base(w):
            out.append(w)
        elif out:
            out[-1] += " " + w  # علامات الوقف المنفردة تلتصق بما قبلها
    return out

def ar_digits(n):
    return str(n).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))

# ---------- شبكة ----------
def get(url, n=4):
    for k in range(n):
        try:
            r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                return r
            print("status", r.status_code, url)
        except Exception as e:
            print(e)
        time.sleep(2 * (k + 1))
    raise SystemExit("فشل التحميل: " + url)

def audio(s, a):
    os.makedirs("cache", exist_ok=True)
    p = f"cache/{s:03d}{a:03d}.mp3"
    if not os.path.exists(p):
        open(p, "wb").write(get(f"https://everyayah.com/data/{RECITER}/{s:03d}{a:03d}.mp3").content)
    b = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-f", "s16le", "-ar", "44100", "-ac", "2", "-"],
                       capture_output=True, check=True).stdout
    return b[: len(b) - len(b) % 4]

def surah_data(n):
    return get(f"https://api.alquran.cloud/v1/surah/{n}/quran-uthmani").json()["data"]

# ---------- جلب البيانات ----------
j = surah_data(SURAH)
ay = j["ayahs"]
if TO <= 0 or TO > len(ay):
    TO = len(ay)
j1 = j if SURAH == 1 else surah_data(1)
bis_words = split_words(j1["ayahs"][0]["text"])
if not TITLE:
    TITLE = j["name"]

items = []
if BASMALA and SURAH not in (1, 9):
    items.append(dict(words=bis_words, num=None, pcm=audio(1, 1)))
for a in ay:
    n = a["numberInSurah"]
    if n < FROM or n > TO:
        continue
    ws = split_words(a["text"])
    if n == 1 and SURAH not in (1, 9):
        if [base(w) for w in ws[:4]] == [base(w) for w in bis_words]:
            ws = ws[4:]
        else:
            print("تنبيه: لم أجد البسملة في أول الآية")
    if ws:
        items.append(dict(words=ws, num=n, pcm=audio(SURAH, n)))
if not items:
    raise SystemExit("لا توجد آيات")

# ---------- الصوت والتوقيت ----------
segs, t, g = [], 0.0, 0
for ii, it in enumerate(items):
    dur = len(it["pcm"]) / BPS
    wt = [len(base(w)) + 1.5 for w in it["words"]]
    tot = sum(wt)
    c = t
    for wi, w in enumerate(it["words"]):
        d = dur * wt[wi] / tot
        segs.append(dict(item=ii, w=wi, t0=c, t1=c + d, g=g))
        c += d
        g += 1
    t += dur
TAIL = 0.7
total = t + TAIL
segs[-1]["t1"] = total + 1
pcm = b"".join(it["pcm"] for it in items) + b"\x00" * (int(TAIL * 44100) * 4)
with wave.open("audio.wav", "wb") as wf:
    wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(44100)
    wf.writeframes(pcm)
N = int(math.ceil(total * FPS))
print("duration:", round(total, 1), "s frames:", N)

# ---------- طبقات ثابتة ----------
def over(P, A, mask, color, op=1.0):
    m = (mask * op).astype(np.float32)
    P *= (1 - m)[..., None]
    P += m[..., None] * np.array(color, np.float32)
    A *= (1 - m)
    A += m

def draw_center(d, text, f, cx, y):
    l, tp, r, b = bbox(text, f)
    d.text((cx - (r - l) / 2 - l, y), prep(text), font=f, fill=255, **KW)

def wrap(words, f, maxw):
    lines, cur = [], []
    for w in words:
        t = " ".join(cur + [w])
        l, _, r, _ = bbox(t, f)
        if cur and (r - l) > maxw:
            lines.append(cur); cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(cur)
    return lines

def verse_mask(words):
    size = 62
    while True:
        f = fnt(size)
        lines = wrap(words, f, W * 0.84)
        lh = size * 1.75
        if len(lines) * lh <= VERSE_H or size <= 26:
            break
        size -= 3
    img = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(img)
    y = VERSE_TOP
    for ln in lines:
        draw_center(d, " ".join(ln), f, W / 2, y)
        y += lh
    return np.asarray(img, np.float32) / 255

def circle_mask(n):
    img = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(img)
    r = 46
    d.ellipse([W / 2 - r, CIRC_Y - r, W / 2 + r, CIRC_Y + r], outline=255, width=4)
    f = fnt(40)
    t = ar_digits(n)
    l, tp, rr, b = bbox(t, f)
    d.text((W / 2 - (rr - l) / 2 - l, CIRC_Y - (b - tp) / 2 - tp), prep(t), font=f, fill=255, **KW)
    return np.asarray(img, np.float32) / 255

P0 = np.zeros((H, W, 3), np.float32)
A0 = np.zeros((H, W), np.float32)
bi = Image.new("L", (W, H), 0)
bd = ImageDraw.Draw(bi)
bd.rectangle([36, 36, W - 36, H - 36], outline=255, width=6)
bd.rectangle([58, 58, W - 58, H - 58], outline=255, width=2)
over(P0, A0, np.asarray(bi, np.float32) / 255, GOLD, 0.95)
ti = Image.new("L", (W, H), 0)
draw_center(ImageDraw.Draw(ti), TITLE, fnt(46), W / 2, TITLE_Y)
over(P0, A0, np.asarray(ti, np.float32) / 255, GOLD, 0.9)

def build_overlay(it):
    P, A = P0.copy(), A0.copy()
    over(P, A, verse_mask(it["words"]), CREAM, 0.42)
    if it["num"]:
        over(P, A, circle_mask(it["num"]), GOLD, 0.95)
    return P, (1 - A)[..., None].astype(np.float32)

def word_sprite(text):
    size = MAXF
    while True:
        f = fnt(size)
        l, tp, r, b = bbox(text, f)
        if (r - l) <= W * 0.9 or size <= 40:
            break
        size -= 6
    bh = int(size * 2.6) // 2 * 2
    cv = Image.new("L", (W, bh), 0)
    ImageDraw.Draw(cv).text(((W - (r - l)) / 2 - l, (bh - (b - tp)) / 2 - tp),
                            prep(text), font=f, fill=255, **KW)
    m = np.asarray(cv, np.float32) / 255
    g1 = np.asarray(cv.filter(ImageFilter.GaussianBlur(size * 0.05)), np.float32) / 255
    g2 = np.asarray(cv.filter(ImageFilter.GaussianBlur(size * 0.18)), np.float32) / 255
    glow = np.clip(g1 * 1.6 + g2 * 1.8, 0, 1)
    y0 = min(max(int(WORD_Y - bh / 2), 0), H - bh)
    return m, glow, y0

# ---------- الخلفية ----------
def cover(im):
    h, w = im.shape[:2]
    sc = max(W / w, H / h)
    im = cv2.resize(im, (int(w * sc) + 1, int(h * sc) + 1))
    y = (im.shape[0] - H) // 2
    x = (im.shape[1] - W) // 2
    return im[y:y + H, x:x + W]

def default_bg():
    yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    xx = np.linspace(-1, 1, W, dtype=np.float32)[None, :]
    top = np.array([10, 58, 40], np.float32)
    bot = np.array([3, 22, 15], np.float32)
    gr = top * (1 - yy[..., None]) + bot * yy[..., None]
    vig = 1 - 0.45 * np.clip(xx ** 2 + ((yy - 0.4) * 1.3) ** 2, 0, 1)
    return np.clip(gr * vig[..., None], 0, 255).astype(np.uint8)

class BG:
    def __init__(s):
        s.cap = None; s.acc = 0.0; s.last = None; s.img = None
        if os.path.exists("assets/bg.mp4"):
            s.cap = cv2.VideoCapture("assets/bg.mp4")
            s.step = (s.cap.get(cv2.CAP_PROP_FPS) or 30) / FPS
            return
        for p in ("assets/bg.jpg", "assets/bg.png"):
            if os.path.exists(p):
                im = cv2.cvtColor(cv2.imread(p), cv2.COLOR_BGR2RGB)
                s.img = (cover(im).astype(np.float32) * DARK).astype(np.uint8)
                return
        s.img = default_bg()

    def get(s, t):
        if s.cap is None:
            z = 1.04 + 0.03 * math.sin(2 * math.pi * t / 40)
            cw, ch = int(W / z), int(H / z)
            x0, y0 = (W - cw) // 2, (H - ch) // 2
            return cv2.resize(s.img[y0:y0 + ch, x0:x0 + cw], (W, H))
        s.acc += s.step
        k = int(s.acc)
        s.acc -= k
        if k == 0 and s.last is not None:
            return s.last
        fr = None
        for _ in range(max(k, 1)):
            ok, x = s.cap.read()
            if not ok:
                s.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, x = s.cap.read()
            if ok:
                fr = x
        if fr is not None:
            s.last = (cover(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)).astype(np.float32) * DARK).astype(np.uint8)
        if s.last is None:
            s.last = np.zeros((H, W, 3), np.uint8)
        return s.last

# ---------- التصيير ----------
def ss(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)

bgm = BG()
cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
       "-r", str(FPS), "-i", "-", "-i", "audio.wav", "-c:v", "libx264", "-preset", "veryfast",
       "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest",
       "-movflags", "+faststart", "out.mp4"]
proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

si, key, ik = 0, None, -1
P = invA = mask = glow = None
y0 = 0
for i in range(N):
    t = i / FPS
    while si < len(segs) - 1 and t >= segs[si]["t1"]:
        si += 1
    sg = segs[si]
    if sg["item"] != ik:
        ik = sg["item"]
        P, invA = build_overlay(items[ik])
    if (sg["item"], sg["w"]) != key:
        key = (sg["item"], sg["w"])
        mask, glow, y0 = word_sprite(items[ik]["words"][sg["w"]])
    bh = mask.shape[0]

    f = bgm.get(t).astype(np.float32) * invA + P
    lt = t - sg["t0"]
    fa = min(1.0, lt / 0.09)
    u = ss(lt / max(sg["t1"] - sg["t0"], 1e-3))
    col = PAL[sg["g"] % 5] * (1 - u) + PAL[(sg["g"] + 1) % 5] * u
    rng = np.random.default_rng(i)
    dy, dx = (int(v) for v in rng.integers(-3, 4, 2))
    gl = np.roll(glow, (dy, dx), (0, 1)) * (0.9 + 0.1 * math.sin(t * 9)) * rng.uniform(0.88, 1.0)
    band = f[y0:y0 + bh]
    band += (gl * fa)[..., None] * col
    m3 = (mask * fa)[..., None]
    wc = col * 0.45 + 255 * 0.55
    band[:] = band * (1 - m3) + wc * m3
    proc.stdin.write(np.clip(f, 0, 255).astype(np.uint8).tobytes())
    if i % 600 == 0:
        print(f"{i}/{N}", flush=True)

proc.stdin.close()
proc.wait()
print("done: out.mp4")

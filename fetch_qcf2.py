"""ينزّل خطوط QCF2 (مجمع الملك فهد) وقت بناء الصورة ويرتّبها في /app/qcf2 بأسماء p1.ttf ... p604.ttf.
لا يفشل البناء لو تعذر التنزيل: يطبع تحذيرًا ويكمل (وتعمل الأداة بالخط العادي)."""
import io
import os
import re
import sys
import urllib.request
import zipfile

URL = os.getenv("QCF2_URL", "https://github.com/ModiumX/py/releases/download/1/default.zip")
OUT = os.getenv("QCF2_FONTS_DIR", "/app/qcf2")
QPC_URL = os.getenv("QPC_URL", "https://github.com/ModiumX/py/releases/download/1/qpc-v2_json.zip")
APP = os.path.dirname(os.path.abspath(__file__))


def fetch_qpc() -> None:
    """لو qpc-v2_json.zip / qpc-v2.json مش موجودين جنب main.py ينزّله من QPC_URL."""
    for n in ("qpc-v2.json", "qpc-v2_json.zip"):
        if os.path.isfile(os.path.join(APP, n)):
            print(f"QPC: {n} موجود، لا حاجة للتنزيل")
            return
    try:
        req = urllib.request.Request(QPC_URL, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=180).read()
        with open(os.path.join(APP, "qpc-v2_json.zip"), "wb") as fh:
            fh.write(data)
        print(f"QPC: تم تنزيل qpc-v2_json.zip ({len(data)} بايت)")
    except Exception as exc:
        print(f"WARN: تعذر تنزيل qpc-v2_json.zip من {QPC_URL}: {exc}")


def main() -> int:
    fetch_qpc()
    os.makedirs(OUT, exist_ok=True)
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=180).read()
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:
        print(f"WARN: تعذر تنزيل خطوط QCF2 من {URL}: {exc}")
        return 0
    n, seen = 0, set()
    for name in zf.namelist():
        if not name.lower().endswith(".ttf"):
            continue
        stem = os.path.splitext(os.path.basename(name))[0]
        # أسماء مجمع الملك فهد: QCF2001.ttf ... QCF2604.ttf (البادئة QCF2 فيها رقم 2 لازم يتشال)،
        # وQCF2BSML.ttf خط البسملة (غير مستخدم هنا) فيتخطّى.
        m = re.fullmatch(r"(?i)qcf2?[_\-]?(\d{1,3})", stem) or re.fullmatch(r"(?i)p0*(\d{1,3})", stem)
        if not m:
            continue
        page = int(m.group(1))
        if not 1 <= page <= 604 or page in seen:
            continue
        seen.add(page)
        with open(os.path.join(OUT, f"p{page}.ttf"), "wb") as f:
            f.write(zf.read(name))
        n += 1
    print(f"QCF2: تم تثبيت {n} خط في {OUT}")
    if n < 604:
        print("WARN: أقل من 604 خط؛ ستعمل الصفحات المتوفرة فقط وباقي الصفحات يرجع للخط العادي.")
        print("أسماء أول ملفات في الأرشيف:", zf.namelist()[:8])
    return 0


if __name__ == "__main__":
    sys.exit(main())

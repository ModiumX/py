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


def main() -> int:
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
        nums = re.findall(r"\d+", stem)
        if not nums:
            continue
        page = int(nums[-1])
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

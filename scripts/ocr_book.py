"""Dev helper: OCR a whole PDF into the cache. Usage: python scripts/ocr_book.py <pdf> [dpi]"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from smartbook.ocr import ocr_pdf  # noqa: E402

pdf = Path(sys.argv[1])
dpi = int(sys.argv[2]) if len(sys.argv) > 2 else 130
t0 = time.time()


def prog(i, n):
    if i % 10 == 0 or i == n:
        print(f"{i}/{n} pages  {time.time() - t0:.0f}s", flush=True)


ocr_pdf(pdf, dpi=dpi, progress=prog)
print("done")

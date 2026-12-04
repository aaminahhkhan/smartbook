"""Dev helper: OCR a syllabus PDF/image and print what the parser understood."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from smartbook.ocr import ocr_pdf  # noqa: E402
from smartbook.syllabus_parser import parse_syllabus_pages  # noqa: E402

pdf = Path(sys.argv[1])
ocr = ocr_pdf(pdf, dpi=200)
parsed = parse_syllabus_pages([ocr[p] for p in sorted(ocr)])
print("CHAPTERS", parsed.detected_chapters)
for e in parsed.entries:
    print(f"T {e.section_no:6} pp={e.printed_pages!s:22} {e.title}")
for x in parsed.exercises:
    print(f"E ch{x.chapter} {x.label}: {x.numbers}")
print("WARNINGS", *parsed.warnings, sep="\n  ")

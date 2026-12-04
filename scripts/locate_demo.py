"""Dev helper: parse syllabus, locate in book, print results."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from smartbook.locator import build_index, locate_rules  # noqa: E402
from smartbook.ocr import ocr_pdf  # noqa: E402
from smartbook.syllabus_parser import parse_syllabus_pages, syllabus_to_rules  # noqa: E402

syl, book = Path(sys.argv[1]), Path(sys.argv[2])
so = ocr_pdf(syl, dpi=200)
parsed = parse_syllabus_pages([so[p] for p in sorted(so)])
rules = syllabus_to_rules(parsed)
bo = ocr_pdf(book, dpi=130)
idx = build_index(bo)
print("offset", idx.offset, f"{idx.offset_confidence:.0%}", "chapters", idx.chapters, "headings", len(idx.headings))
print("exercise chapters", sorted(idx.exercise_start))
warns = locate_rules(rules, idx)
for r in rules:
    pgs = r.matched_pages
    print(f"{r.id} {r.confidence[:4]} {r.scope:8} {r.target[:44]:44} pdf={pgs} | {r.note[:110]}")
print("WARN", warns)
print(sum(r.confidence == "confirmed" for r in rules), "confirmed /", len(rules))

"""Syllabus marking summary report (JSON + printable HTML)."""

from __future__ import annotations

import html
from datetime import datetime, timezone

from .models import Rule
from .page_parser import format_page_list

ACCURACY_NOTICE = (
    "Notice: These marks are a study aid only and MUST be checked against your "
    "official exam syllabus before final exam preparation. Never rely on unreviewed "
    "or unlocated items without verifying them manually."
)


def _summarize_rule(rule: Rule) -> dict:
    pages = sorted(set(rule.matched_pages) | {r.page for r in rule.matched_regions})
    return {
        "id": rule.id,
        "action": rule.action,
        "scope": rule.scope,
        "target": rule.target,
        "source_text": rule.source_text,
        "confidence": rule.confidence,
        "mark_style": rule.mark_style,
        "matched_pages": pages,
        "pages_summary": format_page_list(pages),
        "region_count": len(rule.matched_regions),
        "note": rule.note,
    }


def build_report(
    book_filename: str,
    page_count: int,
    rules: list[Rule],
    warnings: list[str] | None = None,
) -> dict:
    """Build a structured verification report grouping excluded, included, and needs-review items."""
    excluded_confirmed: list[dict] = []
    included_confirmed: list[dict] = []
    needs_review_located: list[dict] = []
    needs_review_unlocated: list[dict] = []
    marked_pages: set[int] = set()

    for rule in rules:
        item = _summarize_rule(rule)
        if rule.confidence == "confirmed":
            marked_pages.update(item["matched_pages"])
            if rule.action == "include":
                included_confirmed.append(item)
            else:
                excluded_confirmed.append(item)
        else:
            if item["matched_pages"]:
                needs_review_located.append(item)
            else:
                needs_review_unlocated.append(item)

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "book_filename": book_filename,
        "page_count": page_count,
        "notice": ACCURACY_NOTICE,
        "warnings": list(warnings or []),
        "summary": {
            "total_rules": len(rules),
            "excluded_confirmed": len(excluded_confirmed),
            "included_confirmed": len(included_confirmed),
            "needs_review_located": len(needs_review_located),
            "needs_review_unlocated": len(needs_review_unlocated),
            "confirmed_marked_pages_count": len(marked_pages),
            "confirmed_marked_pages_summary": format_page_list(sorted(marked_pages)),
        },
        "excluded_confirmed": excluded_confirmed,
        "included_confirmed": included_confirmed,
        "needs_review": {
            "located": needs_review_located,
            "unlocated": needs_review_unlocated,
        },
    }


def _render_table(rows: list[dict], empty_msg: str) -> str:
    if not rows:
        return f"<p class='empty'>{html.escape(empty_msg)}</p>"
    trs = []
    for r in rows:
        trs.append(
            "<tr>"
            f"<td><code>{html.escape(r['id'])}</code></td>"
            f"<td>{html.escape(r['scope'])}</td>"
            f"<td><strong>{html.escape(r['target'])}</strong>"
            + (f"<div class='note'>{html.escape(r['note'])}</div>" if r["note"] else "")
            + "</td>"
            f"<td>{html.escape(r['pages_summary'])}</td>"
            f"<td>{html.escape(r['mark_style'])}</td>"
            f"<td class='src'>{html.escape(r['source_text'])}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        "<th>ID</th><th>Scope</th><th>Target &amp; Notes</th><th>PDF Pages</th><th>Style</th><th>Original Syllabus Wording</th>"
        "</tr></thead><tbody>"
        + "".join(trs)
        + "</tbody></table>"
    )


def render_report_html(report: dict) -> str:
    """Render a standalone printable HTML report from `build_report(...)`."""
    s = report["summary"]
    warns = report.get("warnings", [])
    warn_html = ""
    if warns:
        items = "".join(f"<li>{html.escape(w)}</li>" for w in warns)
        warn_html = f"<section class='warn'><h2>Warnings</h2><ul>{items}</ul></section>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>SmartBook Report — {html.escape(report['book_filename'])}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 1080px; margin: 28px auto; padding: 0 18px; color: #162032; }}
  h1 {{ margin: 0 0 4px; }}
  .meta {{ color: #5b677c; font-size: 0.9rem; margin-bottom: 16px; }}
  .notice {{ background: #fffbeb; border: 1px solid #fcd34d; color: #78350f; padding: 12px 14px; border-radius: 8px; margin-bottom: 16px; }}
  .warn {{ background: #fef2f2; border: 1px solid #fca5a5; color: #991b1b; padding: 12px 14px; border-radius: 8px; margin-bottom: 16px; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin-bottom: 22px; }}
  .stat {{ background: #f8fafc; border: 1px solid #dde3ee; border-radius: 8px; padding: 10px 12px; }}
  .stat strong {{ display: block; font-size: 1.3rem; }}
  h2 {{ margin-top: 24px; border-bottom: 1px solid #dde3ee; padding-bottom: 6px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.88rem; }}
  th, td {{ border: 1px solid #dde3ee; padding: 7px 9px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; }}
  .note {{ font-size: 0.8rem; color: #92400e; margin-top: 3px; }}
  .src {{ color: #475569; font-size: 0.82rem; }}
  .empty {{ color: #64748b; font-style: italic; }}
</style>
</head>
<body>
  <h1>SmartBook Syllabus Marking Report</h1>
  <div class="meta">
    Book: <strong>{html.escape(report['book_filename'])}</strong> ({report['page_count']} pages) · Generated: {html.escape(report['generated_at'])}
  </div>
  <div class="notice">{html.escape(report['notice'])}</div>
  {warn_html}
  <div class="stats">
    <div class="stat"><span>Total Rules</span><strong>{s['total_rules']}</strong></div>
    <div class="stat"><span>Confirmed Excluded</span><strong>{s['excluded_confirmed']}</strong></div>
    <div class="stat"><span>Confirmed Included</span><strong>{s['included_confirmed']}</strong></div>
    <div class="stat"><span>Needs Review (Located)</span><strong>{s['needs_review_located']}</strong></div>
    <div class="stat"><span>Needs Review (Unlocated)</span><strong>{s['needs_review_unlocated']}</strong></div>
    <div class="stat"><span>Confirmed Marked Pages</span><strong>{s['confirmed_marked_pages_count']}</strong></div>
  </div>

  <h2>Needs Review — Unlocated ({s['needs_review_unlocated']})</h2>
  {_render_table(report['needs_review']['unlocated'], 'None — every rule was located.')}

  <h2>Needs Review — Located, Please Check ({s['needs_review_located']})</h2>
  {_render_table(report['needs_review']['located'], 'No located items waiting for review.')}

  <h2>Confirmed Excluded ({s['excluded_confirmed']})</h2>
  {_render_table(report['excluded_confirmed'], 'No confirmed excluded items.')}

  <h2>Confirmed Included ({s['included_confirmed']})</h2>
  {_render_table(report['included_confirmed'], 'No confirmed included items.')}
</body>
</html>
"""

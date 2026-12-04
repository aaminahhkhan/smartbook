"""Generator for a realistic scanned (image-only) sample textbook PDF.

Every page is rasterized with Pillow and inserted as an image with zero
selectable text, mirroring scanned PECTAA / board textbooks for testing.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont


def _load_font(size: int) -> ImageFont.ImageFont:
    """Load a readable TrueType font if available, else fall back to Pillow default."""
    for font_name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(font_name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def create_sample_scanned_pdf(
    output_path: Path,
    num_pages: int = 25,
    include_rotated_page: bool = False,
) -> Path:
    """Create an image-only sample textbook PDF at `output_path`.

    Pages simulate a 9th-grade science/math textbook divided into chapters
    with diagrams and exercises, stored purely as raster images (no text layer).
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Standard A4-ish aspect ratio at ~110 DPI for crisp yet fast generation.
    img_w, img_h = 820, 1160
    page_w_pt, page_h_pt = 595.0, 842.0  # A4 in PDF points

    title_font = _load_font(30)
    heading_font = _load_font(22)
    body_font = _load_font(16)
    small_font = _load_font(14)

    chapter_starts = {1: "Chapter 1: Physical Quantities", 10: "Chapter 2: Kinematics", 21: "Chapter 3: Dynamics"}

    with pymupdf.open() as doc:
        current_chapter = "Chapter 1: Physical Quantities"
        for page_num in range(1, num_pages + 1):
            if page_num in chapter_starts:
                current_chapter = chapter_starts[page_num]

            # Slightly off-white paper tone like a real scanned textbook.
            img = Image.new("RGB", (img_w, img_h), color=(250, 249, 244))
            draw = ImageDraw.Draw(img)

            # Top header line
            draw.text((55, 36), f"Sample Board Textbook  |  {current_chapter}", fill=(95, 95, 95), font=small_font)
            draw.line([(55, 62), (img_w - 55, 62)], fill=(170, 170, 170), width=2)

            y = 92
            if page_num in chapter_starts:
                draw.rectangle([(55, y), (img_w - 55, y + 66)], fill=(232, 238, 248), outline=(70, 100, 150), width=2)
                draw.text((75, y + 16), current_chapter, fill=(25, 45, 90), font=title_font)
                y += 96

            # Section heading
            section_no = ((page_num - 1) % 4) + 1
            draw.text((55, y), f"Section {page_num}.{section_no}: Key Concepts & Worked Example", fill=(30, 30, 30), font=heading_font)
            y += 42

            # Simulated paragraph lines
            for line_idx in range(7):
                draw.text(
                    (55, y),
                    f"Line {line_idx + 1}: This is scanned image text on page {page_num} simulating a textbook paragraph.",
                    fill=(45, 45, 45),
                    font=body_font,
                )
                y += 28

            # Simulated diagram box (verifies marks do not obliterate diagrams)
            y += 20
            diagram_box = [(85, y), (img_w - 85, y + 210)]
            draw.rectangle(diagram_box, fill=(240, 247, 244), outline=(50, 120, 95), width=2)
            draw.ellipse([(140, y + 40), (270, y + 170)], outline=(30, 90, 150), width=3)
            draw.line([(270, y + 105), (500, y + 105)], fill=(180, 60, 40), width=3)
            draw.rectangle([(500, y + 60), (670, y + 150)], outline=(90, 60, 150), width=3)
            draw.text((285, y + 175), f"Figure {page_num}.1 — Sample Diagram", fill=(40, 80, 70), font=small_font)
            y += 245

            # Simulated exercise questions block
            draw.text((55, y), f"Exercise {page_num}.1", fill=(30, 30, 30), font=heading_font)
            y += 38
            for q in range(1, 6):
                draw.text(
                    (70, y),
                    f"Q{q}. Explain concept {q} from page {page_num} and solve the related numerical problem.",
                    fill=(45, 45, 45),
                    font=body_font,
                )
                y += 30

            # Bottom page number
            draw.line([(55, img_h - 68), (img_w - 55, img_h - 68)], fill=(170, 170, 170), width=1)
            draw.text((img_w // 2 - 25, img_h - 52), f"— {page_num} —", fill=(70, 70, 70), font=body_font)

            # Encode page as compressed JPEG (small & realistic) and embed into PDF page.
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=82)
            page = doc.new_page(width=page_w_pt, height=page_h_pt)
            page.insert_image(page.rect, stream=buf.getvalue())

            # Optional rotated page (e.g., page 3 rotated 90 degrees) for geometry tests.
            if include_rotated_page and page_num == 3:
                page.set_rotation(90)

        doc.save(str(output_path), deflate=True)

    return output_path

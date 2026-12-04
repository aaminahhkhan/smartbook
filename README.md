# SmartBook v2

SmartBook helps students, teachers, and academies mark **excluded (or included) syllabus material** directly on top of textbook PDFs — including **scanned image-based PDFs** (such as Punjab Textbook Board / PECTAA books) — without ever modifying the original book.

## What Works Now

### 1. Any Textbook PDF + Original Safety Guarantee
- Upload any scanned image PDF or digital PDF (tested on the 204-page **10th Class Physics PECTAA** textbook), or click **Load 25-Page Sample Scanned Book** to try immediately.
- The original uploaded PDF is stored separately under `.smartbook_tmp/<session>/original/`, never modified or overwritten, and verified by SHA-256 checksum on export.

### 2. Supply Syllabus Rules in Any Format
- **Upload Syllabus File (PDF, Photo/Image, Text, or JSON):**
  - **Scanned Smart Syllabus PDFs & photos** (e.g., CamScanner PECTAA Smart Syllabus tables, PNG/JPG/WEBP screenshots): read automatically with local RapidOCR (`extract_pdf_lines` / `ocr_image_bytes`), learning table columns and extracting topics, printed page numbers, examples, and exercise questions.
  - **Digital syllabus PDFs & `.txt` lists:** native PDF text is extracted directly without slow OCR.
- **Type or Paste Rules:**
  - Supports natural lines such as:
    - `Exclude Chapter 3`
    - `Exclude 10.2 Specific heat capacity`
    - `MCQs: 10.3, 10.4, 10.5`
    - `Exclude Exercise 4.2 Q1 to Q5, 7`
    - `Pages 45 to 60 not included`
    - `Include 10.1 Thermal Expansion`
- **Manual Form:** Page ranges, whole chapters (with red `"EXCLUDED"` banner + first-page box), selected pages, or dragging boxes directly on the page preview.
- **JSON Rule List Import/Export:** Save and reuse or share rules for the same textbook.

### 3. Automatic Locating, Confidence & Safe Review
- Builds a page-by-page OCR index of the textbook (cached under `.smartbook_tmp/ocr_cache/` so re-uploading or adding more rules is instant).
- Detects printed-page-to-PDF offsets, section headings, examples, and exercise groups/questions.
- **Confidence badges:**
  - **Confirmed** (green badge; red mark for exclude, green highlight for include) — book location and syllabus agree.
  - **Needs Review** (amber badge & amber preview mark) — uncertain, partial note (e.g. `(Radiation is excluded)`), estimated end, or mismatch. Excluded from final PDF export by default until approved!
- **Mismatch warnings:** Alerts you if the syllabus chapters do not match the uploaded textbook.
- **Safe Include-Only Mode:** Matched included topics highlight in green and unmatched pages are never automatically crossed out.
- **Verification Report:** Download a standalone printable HTML (or JSON) report listing confirmed excluded/included items, `Needs Review` items, and original syllabus wording.

### 4. Real PDF Annotations + Optional Flattening
- Marks are written as real PDF annotations (`Ink`, `Square`, `Highlight`, `FreeText`) with rule attribution in metadata, or optionally flattened (`Flatten marks into page`) into a locked PDF copy.

---

## Setup & Run Locally (Windows / PowerShell)

### Prerequisites
- Python **3.11+** (100% free & open-source tools only; no paid APIs)

### 1. Create virtual environment and install dependencies
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Start the app
```powershell
.venv\Scripts\python.exe app.py
```
Open your browser to: **http://127.0.0.1:8000**

### 3. Run automated tests
```powershell
.venv\Scripts\pytest.exe -v
```

---

## Project Structure
```text
smart_book/
├── app.py                        # Local launcher (FastAPI + Uvicorn)
├── requirements.txt              # Pinned Python dependencies
├── pytest.ini                    # Pytest configuration
├── src/smartbook/
│   ├── models.py                 # Shared Rule, Region, and MarkRecord models
│   ├── page_parser.py            # Page number & range parsing/formatting
│   ├── text_parser.py            # Typed/pasted natural-language rule parser
│   ├── ocr.py                    # Local RapidOCR + digital PDF extraction + disk cache
│   ├── syllabus_parser.py        # Smart Syllabus table OCR parser
│   ├── syllabus_ingest.py        # Unified PDF / image / text / JSON syllabus reader
│   ├── locator.py                # Book indexer & coordinate/confidence matcher
│   ├── marker.py                 # PyMuPDF annotation, preview & flattening engine
│   ├── report.py                 # Verification report generator (JSON + HTML)
│   ├── storage.py                # Safe local session storage (original untouched)
│   ├── sample_pdf.py             # Sample scanned (image-only) textbook generator
│   └── api.py                    # FastAPI REST API + PWA static routes
├── static/                       # PWA-ready responsive web interface
└── tests/                        # Unit, OCR, locator, and API test suite
```

## Disclaimer
SmartBook marks are a study aid only. Always verify marked exclusions against your official exam syllabus.

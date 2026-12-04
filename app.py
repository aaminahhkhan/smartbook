"""Local launcher for SmartBook v2.

Run with:
    .venv/Scripts/python.exe app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add `src/` to sys.path so running `python app.py` works without installing the package.
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import uvicorn


if __name__ == "__main__":
    print("Starting SmartBook v2 at http://127.0.0.1:8000")
    uvicorn.run("smartbook.api:app", host="127.0.0.1", port=8000, reload=False)

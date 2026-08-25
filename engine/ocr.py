"""
engine/ocr.py
=============
OCR helpers built on Tesseract via pytesseract.

Provides page-level text extraction with image pre-processing tuned for
scanned tax documents (high contrast, sharpening).

The routing function extract_text_from_page() returns native PDF text
when available and falls back to Tesseract OCR when the native text
layer is absent or too short to be meaningful.
"""

import io
import os
import sys

import fitz
import pytesseract
from PIL import Image, ImageFilter, ImageEnhance


# ── Tesseract path setup ──────────────────────────────────────────────────
# In a frozen PyInstaller bundle the runtime_hook.py already sets this.
# In a normal Python environment we auto-detect from common system paths.

def _configure_tesseract() -> None:
    """Set tesseract_cmd and TESSDATA_PREFIX if not already configured."""

    # 1. Already set by runtime hook (frozen bundle) or environment
    if os.environ.get("TESSDATA_PREFIX"):
        return

    # 2. Find the tessdata directory containing eng.traineddata.
    #    TESSDATA_PREFIX must point directly TO the tessdata/ directory.
    #    (Tesseract 4+ reads TESSDATA_PREFIX/eng.traineddata directly.)
    tessdata_candidates = [
        # Debian/Ubuntu — Tesseract 5.x
        "/usr/share/tesseract-ocr/5/tessdata",
        "/usr/share/tesseract-ocr/4.00/tessdata",
        # Generic Linux
        "/usr/share/tessdata",
        "/usr/local/share/tessdata",
        # macOS Homebrew
        "/opt/homebrew/share/tessdata",
        "/usr/local/Cellar/tesseract/tessdata",
        # Windows Tesseract installer
        r"C:\Program Files\Tesseract-OCR\tessdata",
        r"C:\Program Files (x86)\Tesseract-OCR\tessdata",
    ]
    for tessdata_dir in tessdata_candidates:
        if os.path.isfile(os.path.join(tessdata_dir, "eng.traineddata")):
            os.environ["TESSDATA_PREFIX"] = tessdata_dir
            break

    # 3. Windows: set tesseract_cmd if not on PATH
    if sys.platform == "win32" and not os.environ.get("TESSERACT_CMD"):
        for candidate in [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]:
            if os.path.isfile(candidate):
                pytesseract.pytesseract.tesseract_cmd = candidate
                break


_configure_tesseract()


# Minimum native-text length before we conclude the page is scanned.
_NATIVE_TEXT_THRESHOLD = 200


def preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """
    Prepare a PIL image for Tesseract.

    Steps:
      1. Convert to grayscale
      2. Boost contrast (2.5×) — improves faint ink on scanned forms
      3. Sharpen — helps with slightly out-of-focus scans
    """
    img = img.convert("L")
    img = ImageEnhance.Contrast(img).enhance(2.5)
    return img.filter(ImageFilter.SHARPEN)


def ocr_page(page: fitz.Page, dpi: int = 300) -> str:
    """
    Rasterize a PDF page at high DPI and run Tesseract OCR.
    Returns the extracted plain text string.

    Uses --psm 6 (uniform block of text) which works better than --psm 3
    on structured forms like W-2, 1040, and other IRS documents that have
    well-defined rectangular field areas.
    """
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    return pytesseract.image_to_string(
        preprocess_for_ocr(img),
        config="--psm 6",
    )


def ocr_page_with_boxes(page: fitz.Page, dpi: int = 300):
    """
    Rasterize a PDF page and run Tesseract with word-level bounding boxes.

    Returns (text: str, word_boxes: list[dict]) where each word_box has:
      word: str
      rect: fitz.Rect  (in PDF points, not pixels)
      conf: int        (Tesseract confidence 0-100)
    """
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    processed = preprocess_for_ocr(img)

    data = pytesseract.image_to_data(
        processed,
        output_type=pytesseract.Output.DICT,
        config="--psm 6",
    )

    # Scale from pixel coords → PDF point coords
    sx = page.rect.width  / processed.width
    sy = page.rect.height / processed.height

    word_boxes = []
    full_words  = []
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        conf = int(data["conf"][i])
        if conf < 10:   # skip very low-confidence tokens (noise)
            continue
        x, y, w, h = (
            data["left"][i], data["top"][i],
            data["width"][i], data["height"][i],
        )
        word_boxes.append({
            "word": word,
            "conf": conf,
            "rect": fitz.Rect(
                x * sx, y * sy,
                (x + w) * sx, (y + h) * sy,
            ),
        })
        full_words.append(word)

    text = " ".join(full_words)
    return text, word_boxes


def extract_text_from_page(page: fitz.Page) -> str:
    """
    Return the best available text for a page.

    Strategy:
      - Read native PDF text layer.
      - If it has enough content (> _NATIVE_TEXT_THRESHOLD chars after
        stripping whitespace), return it — this is a native/digital PDF.
      - Otherwise run OCR — this is a scanned PDF or a form where the
        filled values are in an image layer (common for scanned W-2s).
    """
    native = page.get_text("text").strip()
    if len(native) > _NATIVE_TEXT_THRESHOLD:
        return native
    return ocr_page(page)

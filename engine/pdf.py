"""
engine/pdf.py
=============
PDF scanning and redaction.

Two redaction strategies:
  _redact_native_page  — text-layer PDFs (PyMuPDF native)
  _redact_ocr_page     — scanned/image-only PDFs (Tesseract OCR)

Key design decisions
--------------------
- Word-level bounding boxes (get_text "words") give exact per-glyph rects,
  preventing the redaction box from bleeding into adjacent labels.
- Duplicate word objects (same text at identical coords) are deduplicated
  before searching, preventing double-annotation visual corruption.
- Each redaction box is inset 0.5pt on all sides to avoid sub-pixel bleed.
- Font size is sampled from the original span, so replacement text visually
  matches the surrounding content.
- Boilerplate detection: names that appear inside known IRS form boilerplate
  lines are skipped in the registry sweep even if NER found them.
- Pass 3 (token sweep) only fires when the full name was NOT found as a
  phrase — prevents short tokens hitting form field labels.
"""

import io
import re
from typing import Callable

import fitz
import pytesseract
import usaddress
from PIL import Image

from engine.detector import PIIHit, detect_pii, US_STATE_ABBRS
from engine.ocr import extract_text_from_page, ocr_page_with_boxes, preprocess_for_ocr
from engine.registry import EntityRegistry


# ─────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────

# ─────────────────────────────────────────────
#  NATIVE PAGE REDACTION
# ─────────────────────────────────────────────

# IRS boilerplate lines that contain placeholder names — DO NOT redact
_BOILERPLATE_RE = [
    re.compile(r'IF\s+NOT\s+COMPLETED.*?WILL\s+BE\s+RETURNED', re.I | re.S),
    re.compile(r"DON'?T\s+SIGN.*?INCOMPLETE", re.I | re.S),
]


def _boilerplate_spans(page_text: str) -> list[tuple[int, int]]:
    """Return (start, end) char spans of boilerplate zones in page text."""
    spans = []
    for pat in _BOILERPLATE_RE:
        for m in pat.finditer(page_text):
            spans.append((m.start(), m.end()))
    return spans


def _in_boilerplate(token: str, page_text: str, bp_spans: list) -> bool:
    """True if token appears ONLY within boilerplate zones."""
    if not bp_spans:
        return False
    pat = re.compile(r'(?<![A-Za-z])' + re.escape(token) + r'(?![A-Za-z])', re.I)
    for m in pat.finditer(page_text):
        # If any occurrence is OUTSIDE all boilerplate spans, it's real PII
        in_bp = any(s <= m.start() and m.end() <= e for s, e in bp_spans)
        if not in_bp:
            return False
    return True


def _redact_native_page(
    page: fitz.Page,
    hits: list[PIIHit],
    registry: EntityRegistry = None,
):
    """
    Redact a native (text-layer) PDF page.
    """
    page_text = page.get_text("text")
    bp_spans  = _boilerplate_spans(page_text)

    # Build word list — deduplicate objects at identical positions
    # (some PDFs store each word twice at the same coordinates)
    seen_positions: set[tuple] = set()
    _words = []
    for w in page.get_text("words"):
        key = (round(w[0], 1), round(w[1], 1), w[4].strip())
        if key not in seen_positions:
            seen_positions.add(key)
            _words.append(w)

    def _get_span_info(rect: fitz.Rect) -> dict:
        """
        Sample font name, size, and baseline from the text span at rect.
        Returns a dict with: size, origin_x, baseline_y, fontname, color.
        """
        best = {
            "size": 0,
            "origin_x": rect.x0,
            "baseline_y": rect.y1 - 1,
            "fontname": "helv",
            "color": (0, 0, 0),
        }
        for expand in (1, 4, 8):
            clip = fitz.Rect(
                rect.x0 - expand, rect.y0 - expand,
                rect.x1 + expand, rect.y1 + expand,
            )
            try:
                for b in page.get_text("rawdict", clip=clip)["blocks"]:
                    for line in b.get("lines", []):
                        for span in line.get("spans", []):
                            sz = span.get("size", 0)
                            if sz > best["size"]:
                                best["size"] = sz
                                orig = span.get("origin", [rect.x0, rect.y1])
                                best["origin_x"]   = orig[0]
                                best["baseline_y"] = orig[1]
                                # Use the original font name so replacement text
                                # matches the form's typeface exactly
                                raw_font = span.get("font", "helv")
                                # Map to a PDF base-14 font we can actually use
                                # (embedded fonts can't be referenced by name)
                                fn_lower = raw_font.lower()
                                if "bold" in fn_lower and "italic" in fn_lower:
                                    best["fontname"] = "helv-bi"
                                elif "bold" in fn_lower or "black" in fn_lower \
                                        or "bd" in fn_lower or "demi" in fn_lower:
                                    best["fontname"] = "helv-b"
                                elif "italic" in fn_lower or "oblique" in fn_lower:
                                    best["fontname"] = "helv-o"
                                else:
                                    best["fontname"] = "helv"
                                # Capture text colour
                                col = span.get("color", 0)
                                if isinstance(col, int):
                                    r = ((col >> 16) & 0xFF) / 255
                                    g = ((col >> 8)  & 0xFF) / 255
                                    b_ = (col & 0xFF) / 255
                                    best["color"] = (r, g, b_)
            except Exception:
                pass
            if best["size"] >= 5:
                break
        derived = max(6.0, min(11.0, rect.height * 0.72))
        if best["size"] < 5:
            best["size"] = derived
        else:
            best["size"] = max(6.0, min(best["size"], rect.height * 0.85, 12.0))
        return best

    def _paint_redaction(rect: fitz.Rect, pseudonym: str):
        """
        Erase original text and queue pseudonym insertion at same position/font.

        Expansion is proportional to font size so ascenders and descenders
        are always covered. Pseudonym is clipped to available width.
        """
        span = _get_span_info(rect)
        fs       = span["size"]
        origin_x = span["origin_x"]
        baseline = span["baseline_y"]
        fontname = span["fontname"]
        color    = span["color"]

        pad_v = max(3.0, fs * 0.40)
        pad_h = 1.5
        erase = fitz.Rect(
            rect.x0 - pad_h, rect.y0 - pad_v,
            rect.x1 + pad_h, rect.y1 + pad_v,
        ) & page.rect
        page.add_redact_annot(erase, text="", fill=(1, 1, 1))

        # Fit pseudonym into available width
        avail_w   = max(erase.x1 - origin_x, rect.width)
        char_w    = fs * 0.52
        max_chars = max(3, int(avail_w / char_w))
        display   = pseudonym if len(pseudonym) <= max_chars \
                    else pseudonym[:max_chars - 1] + "…"

        _insertions.append((origin_x, baseline, display, fs, fontname, color))

    # Deduplication sets
    redacted_phrases: set[str] = set()
    redacted_tokens:  set[str] = set()
    # Insertions deferred until after apply_redactions()
    _insertions: list[tuple] = []

    def _is_whole_word_in_text(token: str) -> bool:
        return bool(re.search(
            r'(?<![A-Za-z])' + re.escape(token) + r'(?![A-Za-z])',
            page_text, re.IGNORECASE,
        ))

    def _word_rects_for_phrase(phrase: str) -> list[list[fitz.Rect]]:
        """
        Return all non-overlapping matches of phrase as word-rect lists.
        Deduplicates matches at identical y-coordinates (same line, same text)
        to prevent double-annotating duplicate PDF text objects.
        """
        phrase_words = phrase.strip().split()
        n = len(phrase_words)
        if n == 0:
            return []

        results = []
        seen_y: set[float] = set()

        for i in range(len(_words) - n + 1):
            chunk = _words[i:i + n]
            if all(
                chunk[j][4].strip().lower() == phrase_words[j].lower()
                for j in range(n)
            ):
                y_coords = [w[1] for w in chunk]
                if max(y_coords) - min(y_coords) >= 8:
                    continue  # words on different lines — not a phrase match
                # Deduplicate: skip if we already matched at this y-position
                y_key = round(y_coords[0], 0)
                if y_key in seen_y:
                    continue
                seen_y.add(y_key)
                results.append([fitz.Rect(w[0], w[1], w[2], w[3]) for w in chunk])
        return results

    def _annotate(original: str, pseudonym: str, is_token: bool = False):
        """
        Core annotation: find original text, apply redaction annotation.

        - Deduplicates by y-position to handle PDFs with duplicate text objects.
        - Skips tokens that appear only in IRS boilerplate lines.
        - For tokens (single words from the split-name sweep), enforces a
          minimum length of 4 chars to avoid hitting form labels.
        - Falls back to page.search_for() for patterns (SSNs, phones, etc.)
          that may not align with word boundaries.
        """
        key = original.strip().lower()

        if is_token:
            if key in redacted_tokens:
                return
            if len(key) < 2:
                return
        else:
            if key in redacted_phrases:
                return

        if not _is_whole_word_in_text(original.strip()):
            return

        # Skip if this token only appears in boilerplate
        if _in_boilerplate(original.strip(), page_text, bp_spans):
            return

        found_any = False
        variants = {original, original.upper(), original.title()}

        for variant in variants:
            matches = _word_rects_for_phrase(variant)
            if matches:
                for word_rects in matches:
                    combined = word_rects[0]
                    for wr in word_rects[1:]:
                        combined = combined | wr
                    _paint_redaction(combined, pseudonym)
                    found_any = True
            else:
                # Fallback: search_for for SSNs, phones, EINs, etc.
                seen_y: set[float] = set()
                for rect in page.search_for(variant, quads=False):
                    y_key = round(rect.y0, 0)
                    if y_key in seen_y:
                        continue
                    seen_y.add(y_key)
                    _paint_redaction(rect, pseudonym)
                    found_any = True

        # Fuzzy prefix fallback for truncated words (e.g. "Smi-" from "Smith")
        # Only fires if nothing was found and the original is a single word ≥5 chars
        if not found_any and not is_token:
            orig_words = original.strip().split()
            for orig_word in orig_words:
                if len(orig_word) < 5:
                    continue
                # Look for words in the PDF that start with the first N chars
                prefix = orig_word[:4].lower()
                for w in _words:
                    pdf_word = w[4].strip()
                    if (pdf_word.lower().startswith(prefix) and
                            pdf_word.endswith('-') and
                            len(pdf_word) >= 4):
                        rect = fitz.Rect(w[0], w[1], w[2], w[3])
                        y_key = round(rect.y0, 0)
                        # Find the matching pseudonym word
                        pseudo_words = pseudonym.strip().split()
                        idx = orig_words.index(orig_word)
                        pseudo_word = pseudo_words[idx] if idx < len(pseudo_words) \
                                      else pseudo_words[-1]
                        _paint_redaction(rect, pseudo_word)
                        found_any = True

        if found_any:
            if is_token:
                redacted_tokens.add(key)
            else:
                redacted_phrases.add(key)

    # ── Pass 1: NER hits ──────────────────────────────────────────────────
    for hit in hits:
        _annotate(hit.original, hit.pseudonym)

    if not registry:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
        return

    # ── Pass 2: Full-name phrase sweep ────────────────────────────────────
    from engine.detector import _FP_WORDS
    for original, pseudonym in sorted(
        registry.names.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        tokens = original.strip().split()
        if all(t.lower() in _FP_WORDS for t in tokens):
            continue
        _annotate(original, pseudonym)

    # ── Pass 3: Token sweep (split PDF text objects only) ─────────────────
    # Only fires when the full phrase was NOT already found in Pass 2.
    # Minimum token length is 2 — allows short surnames like Yin, Ng, Li, Wu.
    # The is_token=True flag in _annotate enforces whole-word boundary matching
    # so short tokens don't hit form field labels or abbreviations.
    for original, pseudonym in sorted(
        registry.names.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        if original.strip().lower() in redacted_phrases:
            continue

        orig_tokens   = original.strip().split()
        pseudo_tokens = pseudonym.strip().split()

        if len(orig_tokens) >= 2 and len(pseudo_tokens) >= 2:
            first_orig   = orig_tokens[0]
            last_orig    = " ".join(orig_tokens[1:])
            first_pseudo = pseudo_tokens[0]
            last_pseudo  = " ".join(pseudo_tokens[1:])

            if len(first_orig) >= 2:
                _annotate(first_orig, first_pseudo, is_token=True)
            if len(last_orig) >= 2:
                _annotate(last_orig, last_pseudo, is_token=True)

    # ── Pass 4: Address sweep ─────────────────────────────────────────────
    _zip_pat = re.compile(r'(?<![0-9])(\d{5}(?:-\d{4})?)(?![0-9])')

    for original, pseudonym in sorted(
        registry.addresses.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        is_multiline = '\n' in original.strip()

        try:
            parsed, _ = usaddress.tag(original)
        except Exception:
            parsed = {}

        orig_street = " ".join(filter(None, [
            parsed.get("AddressNumber", ""),
            parsed.get("StreetNamePreDirectional", ""),
            parsed.get("StreetName", ""),
            parsed.get("StreetNamePostType", "").rstrip(),  # strip trailing \n
        ])).strip()

        orig_city = parsed.get("PlaceName", "").strip()
        orig_state = parsed.get("StateName", "").strip()
        orig_zip_m = _zip_pat.search(original)

        # Parse pseudonym components
        try:
            pseudo_parsed, _ = usaddress.tag(pseudonym)
        except Exception:
            pseudo_parsed = {}

        pseudo_street = " ".join(filter(None, [
            pseudo_parsed.get("AddressNumber", ""),
            pseudo_parsed.get("StreetNamePreDirectional", ""),
            pseudo_parsed.get("StreetName", ""),
            pseudo_parsed.get("StreetNamePostType", ""),
        ])).strip() or pseudonym.split(",")[0].strip()

        pseudo_city  = pseudo_parsed.get("PlaceName", "").strip()
        pseudo_state = pseudo_parsed.get("StateName", "").strip()
        pseudo_zip_m = _zip_pat.search(pseudonym)
        pseudo_zip   = pseudo_zip_m.group(1) if pseudo_zip_m else ""

        if not is_multiline:
            # Single-line address: annotate the full phrase first
            _annotate(original, pseudonym)

        # Always annotate components separately (handles split PDF text objects
        # and multi-line addresses where each component is on its own line)
        if orig_street and len(orig_street) > 5:
            _annotate(orig_street, pseudo_street)

        if orig_city and len(orig_city) > 2 and pseudo_city:
            # City + state + zip on same line: redact as one unit
            orig_city_line = orig_city
            if orig_state:
                orig_city_line += f" {orig_state}"
            if orig_zip_m:
                orig_city_line_with_zip = f"{orig_city_line} {orig_zip_m.group(1)}"
                pseudo_city_line = f"{pseudo_city}, {pseudo_state} {pseudo_zip}" \
                                   if pseudo_state else pseudo_city
                _annotate(orig_city_line_with_zip, pseudo_city_line)
            # Also try city alone
            _annotate(orig_city, pseudo_city)

        # ZIP standalone (e.g. on its own line)
        if orig_zip_m and pseudo_zip and orig_zip_m.group(1) != pseudo_zip:
            _annotate(orig_zip_m.group(1), pseudo_zip)

    # ── Pass 5: SSNs, phones, emails, accounts, DOBs, EINs ───────────────
    for store in [
        registry.ssns,
        registry.phones,
        registry.emails,
        registry.account_numbers,
        registry.dobs,
        registry.eins,
    ]:
        for original, pseudonym in store.items():
            _annotate(original, pseudonym)

    # We painted all replacements directly via draw_rect + insert_text.
    # apply_redactions cleans up any pre-existing redaction annotations
    # that may have been in the original source PDF.
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

    # Insert pseudonym text at original positions using original font/color
    for (x, y, text, size, fontname, color) in _insertions:
        y = max(size, min(y, page.rect.height - 2))
        try:
            page.insert_text(
                (x, y), text,
                fontname=fontname, fontsize=size,
                color=color, overlay=True,
            )
        except Exception:
            # Fallback to helv if the font name isn't accepted
            page.insert_text(
                (x, y), text,
                fontname="helv", fontsize=size,
                color=color, overlay=True,
            )


# ─────────────────────────────────────────────
#  OCR PAGE REDACTION
# ─────────────────────────────────────────────

def _normalise_ocr(s: str) -> str:
    """
    Normalise a string for fuzzy OCR comparison.
    Strips punctuation, lowercases, collapses whitespace.
    Applies common OCR substitutions so misread characters still match:
      0 ↔ O,  1 ↔ l ↔ I,  5 ↔ S,  8 ↔ B,  rn ↔ m
    """
    s = re.sub(r'[^\w\s]', '', s.lower())
    s = re.sub(r'\s+', ' ', s).strip()
    # Normalise common OCR confusion pairs to a canonical form
    s = s.replace('0', 'o')
    s = s.replace('l', '1').replace('i', '1')
    s = re.sub(r'\brn\b', 'm', s)
    return s


def _words_match(ocr_words: list[str], hit_words: list[str]) -> bool:
    """
    Fuzzy word-sequence comparison that tolerates:
      - Punctuation differences (OCR may add/drop commas, periods)
      - Case differences
      - Common OCR substitutions (0↔O, 1↔l, rn↔m)
    """
    if len(ocr_words) != len(hit_words):
        return False
    for ow, hw in zip(ocr_words, hit_words):
        on = _normalise_ocr(ow)
        hn = _normalise_ocr(hw)
        if on == hn:
            continue
        # OCR substitution tolerance
        on2 = on.replace('0', 'o').replace('1', 'l').replace('rn', 'm')
        hn2 = hn.replace('0', 'o').replace('1', 'l').replace('rn', 'm')
        if on2 == hn2:
            continue
        # Allow one character difference (Levenshtein-1) for short words
        if len(on) >= 3 and len(hn) >= 3:
            diffs = sum(a != b for a, b in zip(on, hn)) + abs(len(on) - len(hn))
            if diffs <= 1:
                continue
        return False
    return True


def _redact_ocr_page(page: fitz.Page, hits: list[PIIHit], full_text: str):
    """
    Redact a scanned page:

    1. Re-run Tesseract with word-level bounding boxes.
    2. For each hit, find the matching word sequence using fuzzy matching.
    3. Paint a white filled rect over the matched words on the PDF canvas.
    4. Insert pseudonym text at the correct position and font size.

    For scanned PDFs the content IS the image, so draw_rect (visual
    overlay) is the correct approach — there is no separate text layer
    to remove. For mixed PDFs (image + text layer), we also apply
    add_redact_annot to handle any text layer overlay.
    """
    _, word_boxes = ocr_page_with_boxes(page)
    if not word_boxes:
        return

    # Track which word-box regions have been redacted (avoid double-painting)
    redacted_rects: list[fitz.Rect] = []

    def already_redacted(rect: fitz.Rect) -> bool:
        return any(
            not (rect.x1 <= r.x0 or rect.x0 >= r.x1 or
                 rect.y1 <= r.y0 or rect.y0 >= r.y1)
            for r in redacted_rects
        )

    def paint(rect: fitz.Rect, pseudonym: str):
        """White-out + pseudonym text overlay."""
        if already_redacted(rect):
            return
        redacted_rects.append(rect)
        # Expand rect slightly to fully cover the original text
        expanded = fitz.Rect(
            rect.x0 - 1, rect.y0 - 1,
            rect.x1 + 1, rect.y1 + 1,
        )
        page.draw_rect(expanded, color=(1, 1, 1), fill=(1, 1, 1))
        fs = max(6, min(int(rect.height * 0.75), 12))
        page.insert_text(
            (rect.x0, rect.y1 - 1),
            pseudonym,
            fontname="helv", fontsize=fs, color=(0, 0, 0),
        )
        # Also mark as redaction annotation in case there's a text layer
        try:
            page.add_redact_annot(expanded, text="", fill=(1, 1, 1))
        except Exception:
            pass

    for hit in hits:
        if hit.skipped:
            continue

        # Split hit original into words, trying both space and newline splits
        # OCR text and the detected text may differ in whitespace
        orig_words = hit.original.split()
        if not orig_words:
            continue

        matched = False

        # Pass 1: exact sliding-window word match with fuzzy comparison
        for i in range(len(word_boxes) - len(orig_words) + 1):
            window = [wb["word"] for wb in word_boxes[i:i + len(orig_words)]]
            if _words_match(window, orig_words):
                rects = [word_boxes[i + j]["rect"]
                         for j in range(len(orig_words))]
                combined = fitz.Rect(
                    min(r.x0 for r in rects), min(r.y0 for r in rects),
                    max(r.x1 for r in rects), max(r.y1 for r in rects),
                )
                paint(combined, hit.pseudonym)
                matched = True
                break

        if matched:
            continue

        # Pass 2: partial match — try each word of the hit individually
        # Useful for multi-line addresses where OCR breaks across lines
        if len(orig_words) > 1:
            matched_rects = []
            for orig_word in orig_words:
                for wb in word_boxes:
                    if _words_match([wb["word"]], [orig_word]):
                        if not already_redacted(wb["rect"]):
                            matched_rects.append(wb["rect"])
                            break

            # If we matched at least half the words, redact each individually
            if len(matched_rects) >= max(1, len(orig_words) // 2):
                for rect in matched_rects:
                    # Use a placeholder for partial matches
                    paint(rect, "")
                matched = True

        if not matched and len(orig_words) == 1:
            # Pass 3: single-word fallback — normalised substring search
            norm_orig = _normalise_ocr(orig_words[0])
            for wb in word_boxes:
                if norm_orig and _normalise_ocr(wb["word"]) == norm_orig:
                    paint(wb["rect"], hit.pseudonym)
                    matched = True
                    break

    # Apply any redaction annotations added for text-layer cleanup
    try:
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
    except Exception:
        pass


# ─────────────────────────────────────────────
#  RASTER PAGE REDACTION
# ─────────────────────────────────────────────

# Font paths searched in order — first found wins.
# LiberationSans is metric-compatible with Arial/Helvetica (used in IRS forms).
_FONT_PATHS = {
    "regular": [
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/opt/homebrew/share/fonts/liberation-fonts/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ],
    "bold": [
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "/opt/homebrew/share/fonts/liberation-fonts/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ],
}

import os as _os

def _find_font(bold: bool = False) -> str | None:
    paths = _FONT_PATHS["bold"] if bold else _FONT_PATHS["regular"]
    for p in paths:
        if _os.path.isfile(p):
            return p
    return None


def _redact_raster_page(
    page: fitz.Page,
    hits: list[PIIHit],
    registry: EntityRegistry,
    dpi: int = 200,
) -> fitz.Page | None:
    """
    Render the page to a high-DPI image, paint white boxes over every PII
    region, draw pseudonym text over each box, then return a new page
    containing the patched image.

    This approach is visually perfect regardless of the original PDF's
    embedded fonts or text rendering quirks, because we work at the pixel
    level on the rendered output rather than manipulating the text layer.

    Returns None if rasterization fails (caller falls back to native redaction).
    """
    from PIL import Image, ImageDraw, ImageFont

    try:
        # ── 1. Render page to image ───────────────────────────────────────
        scale = dpi / 72.0
        mat = fitz.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        draw = ImageDraw.Draw(img)
        page_w = page.rect.width
        page_h = page.rect.height

        # ── 2. Build set of (rect, pseudonym, font_size_pt) to redact ────
        # Collect from all registry stores, same as _redact_native_page
        page_text = page.get_text("text")
        bp_spans  = _boilerplate_spans(page_text)

        redaction_jobs: list[tuple[fitz.Rect, str, float, bool]] = []
        # (rect, pseudonym, font_size_pt, is_bold)

        def _add_jobs_for(original: str, pseudonym: str):
            """Find all occurrences of original in the PDF word list
            and queue a redaction job for each."""
            if not original.strip() or not pseudonym.strip():
                return
            if _in_boilerplate(original.strip(), page_text, bp_spans):
                return

            variants = {original, original.upper(), original.title()}
            for variant in variants:
                # Use PyMuPDF's own text search (handles font encoding)
                rects = page.search_for(variant, quads=False)
                if rects:
                    for rect in rects:
                        # Sample font size from original span
                        info = _sample_span(rect)
                        redaction_jobs.append(
                            (rect, pseudonym, info["size"], info["bold"]))
                    return

                # Word-by-word fallback for split text objects
                words = variant.strip().split()
                if len(words) >= 2:
                    word_list = page.get_text("words")
                    for i in range(len(word_list) - len(words) + 1):
                        window = [word_list[i+j][4].strip()
                                  for j in range(len(words))]
                        if [w.lower() for w in window] == \
                           [w.lower() for w in words]:
                            rects_w = [fitz.Rect(word_list[i+j][:4])
                                       for j in range(len(words))]
                            combined = fitz.Rect(
                                min(r.x0 for r in rects_w),
                                min(r.y0 for r in rects_w),
                                max(r.x1 for r in rects_w),
                                max(r.y1 for r in rects_w),
                            )
                            info = _sample_span(combined)
                            redaction_jobs.append(
                                (combined, pseudonym,
                                 info["size"], info["bold"]))
                            return

        def _sample_span(rect: fitz.Rect) -> dict:
            """Sample font size and weight from the span at rect."""
            result = {"size": 10.0, "bold": False}
            clip = fitz.Rect(rect.x0-2, rect.y0-2, rect.x1+2, rect.y1+2)
            try:
                for b in page.get_text("rawdict", clip=clip)["blocks"]:
                    for line in b.get("lines", []):
                        for span in line.get("spans", []):
                            sz = span.get("size", 0)
                            if sz > result["size"]:
                                result["size"] = sz
                                fn = span.get("font", "").lower()
                                result["bold"] = "bold" in fn or "black" in fn
            except Exception:
                pass
            if result["size"] < 5:
                result["size"] = max(7.0, rect.height * 0.72)
            return result

        # Add jobs for all detected hits
        for hit in hits:
            if not hit.skipped:
                _add_jobs_for(hit.original, hit.pseudonym)

        # Add registry sweeps for split text objects not caught by phrase search
        if registry:
            # Names — catches first/last name split across PDF text objects
            for original, pseudonym in registry.names.items():
                tokens_o = original.strip().split()
                tokens_p = pseudonym.strip().split()
                if len(tokens_o) >= 2 and len(tokens_p) >= 2:
                    # Try first name alone
                    _add_jobs_for(tokens_o[0], tokens_p[0])
                    # Try last name alone
                    _add_jobs_for(" ".join(tokens_o[1:]), " ".join(tokens_p[1:]))

            # Format-based PII — these are unambiguous
            for store in [registry.ssns, registry.phones, registry.emails,
                          registry.eins, registry.dobs, registry.account_numbers]:
                for original, pseudonym in store.items():
                    _add_jobs_for(original, pseudonym)

            # Address components (each line may be a separate text object)
            _zip_pat_r = re.compile(r'(?<![0-9])(\d{5}(?:-\d{4})?)(?![0-9])')
            for original, pseudonym in registry.addresses.items():
                try:
                    import usaddress as _usa
                    parsed, _ = _usa.tag(original)
                    street = " ".join(filter(None, [
                        parsed.get("AddressNumber",""),
                        parsed.get("StreetName",""),
                        parsed.get("StreetNamePostType","").rstrip(),
                    ])).strip()
                    city = parsed.get("PlaceName","").strip()
                    pp, _ = _usa.tag(pseudonym)
                    pseudo_street = " ".join(filter(None, [
                        pp.get("AddressNumber",""),
                        pp.get("StreetName",""),
                        pp.get("StreetNamePostType",""),
                    ])).strip() or pseudonym.split(",")[0].strip()
                    pseudo_city = pp.get("PlaceName","").strip()
                    if street:
                        _add_jobs_for(street, pseudo_street)
                    if city and pseudo_city:
                        _add_jobs_for(city, pseudo_city)
                    oz = _zip_pat_r.search(original)
                    pz = _zip_pat_r.search(pseudonym)
                    if oz and pz and oz.group(1) != pz.group(1):
                        _add_jobs_for(oz.group(1), pz.group(1))
                except Exception:
                    pass

        if not redaction_jobs:
            return None  # nothing to do — skip rasterization for this page

        # ── 3. Paint redactions on the image ─────────────────────────────
        font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}

        def _get_font(size_pt: float, bold: bool) -> ImageFont.FreeTypeFont:
            key = (round(size_pt), bold)
            if key not in font_cache:
                size_px = max(8, int(size_pt * scale))
                path = _find_font(bold)
                try:
                    font_cache[key] = ImageFont.truetype(path, size=size_px) \
                                      if path else ImageFont.load_default()
                except Exception:
                    font_cache[key] = ImageFont.load_default()
            return font_cache[key]

        drawn_rects: set[tuple] = set()

        for rect, pseudonym, fs_pt, bold in redaction_jobs:
            # Expand rect to cover ascenders/descenders
            pad_v = max(2.0, fs_pt * 0.35)
            expanded = fitz.Rect(
                rect.x0 - 1, rect.y0 - pad_v,
                rect.x1 + 1, rect.y1 + pad_v,
            ) & page.rect

            # Convert PDF points → image pixels
            ix0 = int(expanded.x0 * scale)
            iy0 = int(expanded.y0 * scale)
            ix1 = int(expanded.x1 * scale)
            iy1 = int(expanded.y1 * scale)

            key = (ix0, iy0, ix1, iy1)
            if key in drawn_rects:
                continue
            drawn_rects.add(key)

            # Paint white box
            draw.rectangle([ix0, iy0, ix1, iy1], fill=(255, 255, 255))

            # Draw pseudonym text — fit to available width
            font = _get_font(fs_pt, bold)
            avail_w_px = ix1 - ix0
            display = pseudonym
            while len(display) > 3:
                try:
                    bbox = font.getbbox(display)
                    if (bbox[2] - bbox[0]) <= avail_w_px:
                        break
                except Exception:
                    break
                display = display[:-1]

            # Position text at baseline (bottom of box minus small margin)
            text_y = iy1 - int(fs_pt * scale * 0.25) - 2
            try:
                draw.text((ix0 + 1, text_y), display,
                          fill=(0, 0, 0), font=font, anchor="ls")
            except Exception:
                draw.text((ix0 + 1, iy0 + 2), display,
                          fill=(0, 0, 0), font=font)

        # ── 4. Replace page content with the patched image ───────────────
        # Eliminate the original text layer, then insert our patched image.
        img_bytes = io.BytesIO()
        img.save(img_bytes, format="JPEG", quality=92, optimize=True)
        img_bytes.seek(0)

        # Apply a full-page redaction annotation to wipe the text layer.
        # Do NOT draw_rect before this — that would blank the canvas before
        # insert_image has a chance to fill it, producing white pages.
        page.clean_contents()
        page.add_redact_annot(page.rect, fill=(1, 1, 1))
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE)

        # Insert the patched image to fill the page exactly
        img_bytes.seek(0)
        page.insert_image(
            page.rect,
            stream=img_bytes.read(),
            keep_proportion=False,
            overlay=False,
        )
        return page

    except Exception as exc:
        import traceback
        traceback.print_exc()
        return None


# Public API

def scan_pdf(
    pdf_path: str,
    registry: EntityRegistry,
    progress_cb: Callable[[str], None] | None = None,
) -> list[PIIHit]:
    """
    Scan a PDF for PII and return a list of hits.

    Detection strategy per page (in order, results merged):
    1. Layout-aware: if the page matches a known IRS form template, extract
       values directly from field coordinates — highest accuracy on known forms.
    2. Text-based: run the full detect_pii pipeline on the page text.
    Both results are merged with deduplication.
    """
    from engine.form_detector import identify_form, extract_field_values

    doc  = fitz.open(pdf_path)
    hits = []
    seen_keys: set[tuple] = set()

    def _add_hit(h: PIIHit) -> None:
        key = (h.pii_type, h.original.strip().lower())
        if key not in seen_keys:
            seen_keys.add(key)
            hits.append(h)

    for page_num, page in enumerate(doc, start=1):
        if progress_cb:
            progress_cb(f"Scanning page {page_num}/{len(doc)}…")

        # ── Pass A: Layout-aware form field extraction ──────────────────
        form_name = identify_form(page)
        if form_name:
            layout_hits = extract_field_values(page, form_name, registry)
            for h in layout_hits:
                h.page = page_num
                h.file = pdf_path
                _add_hit(h)

        # ── Pass B: Text-based detection ────────────────────────────────
        text = extract_text_from_page(page)
        page_hits = detect_pii(text, registry)
        for h in page_hits:
            h.page = page_num
            h.file = pdf_path
            _add_hit(h)

    doc.close()
    return hits


def redact_pdf(
    src_path:   str,
    dst_path:   str,
    hits:       list[PIIHit],
    registry:   EntityRegistry,
    progress_cb: Callable[[str], None] | None = None,
) -> int:
    """
    Apply redactions to src_path, save to dst_path. Returns replaced count.

    Redaction strategy per page:
      1. Rasterization (primary) — render page to image, paint white boxes,
         draw pseudonym text, insert back as image. Visually perfect output
         with no font mismatch, bleed-through, or text-layer artifacts.
      2. OCR path (scanned PDFs) — for pages with minimal native text,
         OCR locates word positions and paints white boxes on the image.
      3. Native fallback — if rasterization fails for any reason, fall back
         to the annotation-based text-layer approach.
    """
    doc = fitz.open(src_path)

    hits_by_page: dict[int, list[PIIHit]] = {}
    for h in hits:
        hits_by_page.setdefault(h.page, []).append(h)

    replaced = 0
    for page_num, page in enumerate(doc, start=1):
        page_hits = [h for h in hits_by_page.get(page_num, []) if not h.skipped]
        replaced += len(page_hits)
        if progress_cb:
            progress_cb(f"Redacting page {page_num}/{len(doc)}…")

        native_text = page.get_text("text").strip()

        if len(native_text) > 200:
            # Native/digital PDF — rasterize for clean visual output
            result = _redact_raster_page(page, page_hits, registry, dpi=200)
            if result is None:
                # Rasterization failed — fall back to annotation-based
                _redact_native_page(page, page_hits, registry)
        else:
            # Scanned PDF — OCR path (already image-based)
            full_text = extract_text_from_page(page)
            _redact_ocr_page(page, page_hits, full_text)

    doc.save(dst_path, deflate=True, garbage=4)
    doc.close()
    return replaced

"""
engine/form_detector.py
=======================
Layout-aware PII detection using IRS AcroForm field coordinates.

Strategy
--------
When a PDF page's field rectangles closely match a known IRS form template,
we use the template's coordinate-to-PII-type mapping to extract values
directly from those positions — bypassing text-based label matching entirely.

This handles:
  • Forms where PyMuPDF extracts labels/values interleaved (W-2, 1099s)
  • Forms where text is in unusual encoding or order
  • Forms where field labels are graphical (not selectable text)
  • Multi-column form layouts

The coordinate matching uses proportional coordinates (0-1 range) so it
works regardless of whether the PDF has been scaled or printed at different
paper sizes.

Returns a list of PIIHit objects, same interface as detect_pii().
"""

import json
import os
import re
from typing import Optional

import fitz

_DATA_DIR = os.path.join(os.path.dirname(__file__), '..', 'data')
_TEMPLATES: Optional[dict] = None


def _load_templates() -> dict:
    global _TEMPLATES
    if _TEMPLATES is not None:
        return _TEMPLATES

    path = os.path.normpath(os.path.join(_DATA_DIR, 'form_templates.json'))
    if not os.path.isfile(path):
        _TEMPLATES = {}
        return _TEMPLATES

    with open(path, encoding='utf-8') as f:
        _TEMPLATES = json.load(f)
    return _TEMPLATES


def _normalise_rect(rect: list[float], page_w: float, page_h: float) -> tuple[float, float, float, float]:
    """Convert absolute PDF coordinates to proportional (0-1) coordinates."""
    return (
        rect[0] / page_w,
        rect[1] / page_h,
        rect[2] / page_w,
        rect[3] / page_h,
    )


def _rect_overlap(r1, r2, tolerance: float = 0.015) -> bool:
    """Return True if two normalised rects overlap within tolerance."""
    return not (
        r1[2] < r2[0] - tolerance or
        r1[0] > r2[2] + tolerance or
        r1[3] < r2[1] - tolerance or
        r1[1] > r2[3] + tolerance
    )


def identify_form(page: fitz.Page, threshold: float = 0.55) -> Optional[str]:
    """
    Identify which IRS form a page belongs to by comparing its AcroForm
    field layout against known form templates.

    Returns the form name (e.g. "W-2", "2848") or None if no match.
    """
    templates = _load_templates()
    if not templates:
        return None

    page_w = page.rect.width
    page_h = page.rect.height

    # Get the page's actual field rectangles (normalised)
    page_fields = []
    for widget in page.widgets():
        nr = _normalise_rect(list(widget.rect), page_w, page_h)
        page_fields.append(nr)

    if not page_fields:
        return None

    best_form = None
    best_score = 0.0

    for form_name, template_fields in templates.items():
        # Only consider fields on the same page number (usually page 0)
        t_fields_0 = [f for f in template_fields if f['page'] == 0]
        if not t_fields_0:
            continue

        # Count how many template fields match a page field
        matched = 0
        for tf in t_fields_0:
            tpw = tf.get('page_w', 612)
            tph = tf.get('page_h', 792)
            tnr = _normalise_rect(tf['rect'], tpw, tph)
            if any(_rect_overlap(tnr, pf) for pf in page_fields):
                matched += 1

        score = matched / max(len(t_fields_0), 1)
        if score > best_score and score >= threshold:
            best_score = score
            best_form = form_name

    return best_form


def extract_field_values(
    page: fitz.Page,
    form_name: str,
    registry,
) -> list:
    """
    Extract PII values from a page using the form template's field coordinates.

    For each template field that has a PII type, find text at that location
    in the filled form and create a PIIHit.

    Returns list of PIIHit objects.
    """
    from engine.detector import PIIHit

    templates = _load_templates()
    template_fields = templates.get(form_name, [])
    if not template_fields:
        return []

    page_w = page.rect.width
    page_h = page.rect.height
    hits = []
    seen_rects: set[tuple] = set()

    for tf in template_fields:
        tpw = tf.get('page_w', 612)
        tph = tf.get('page_h', 792)

        # Scale template rect to this page's dimensions
        scale_x = page_w / tpw
        scale_y = page_h / tph
        scaled_rect = fitz.Rect(
            tf['rect'][0] * scale_x,
            tf['rect'][1] * scale_y,
            tf['rect'][2] * scale_x,
            tf['rect'][3] * scale_y,
        )

        # Skip if we already processed a nearly identical rect
        key = (round(scaled_rect.x0), round(scaled_rect.y0))
        if key in seen_rects:
            continue
        seen_rects.add(key)

        # Expand slightly to catch text that bleeds outside the field box
        clip = fitz.Rect(
            scaled_rect.x0 - 2,
            scaled_rect.y0 - 2,
            scaled_rect.x1 + 2,
            scaled_rect.y1 + 2,
        )

        # Extract text from that region
        try:
            raw = page.get_text('text', clip=clip).strip()
        except Exception:
            continue

        if not raw or len(raw) < 2:
            continue

        # Skip values that look like form boilerplate or are clearly not PII
        if re.match(r'^\d{1,2}[a-z]?$', raw, re.IGNORECASE):
            continue
        # Skip if value looks like a label (ends with colon, contains common label words)
        if raw.endswith(':') or re.match(
            r'^(?:name|address|ssn|ein|phone|date|city|state|zip|'
            r'number|amount|wages|tax|total|check|box|see|form)\b',
            raw, re.IGNORECASE
        ):
            continue
        # Skip very short values that are likely field labels or empty
        if len(raw.strip()) < 3:
            continue

        pii_type = tf['pii_type']

        # Generate pseudonym based on PII type
        try:
            if pii_type == 'SSN':
                if re.search(r'\d{3}[-\s]\d{2}[-\s]\d{4}', raw):
                    pseudo = registry.pseudonym_for_ssn(raw)
                else:
                    continue
            elif pii_type == 'EIN':
                if re.search(r'\d{2}-\d+', raw):
                    pseudo = registry.pseudonym_for_ein(raw)
                else:
                    continue
            elif pii_type == 'PHONE':
                if len(re.sub(r'\D', '', raw)) >= 7:
                    pseudo = registry.pseudonym_for_phone(raw)
                else:
                    continue
            elif pii_type == 'EMAIL':
                if '@' in raw:
                    pseudo = registry.pseudonym_for_email(raw)
                else:
                    continue
            elif pii_type == 'DOB':
                if re.search(r'\d', raw):
                    pseudo = registry.pseudonym_for_dob(raw)
                else:
                    continue
            elif pii_type in ('PERSON', 'ORG'):
                # Validate: at least one token starting with uppercase
                tokens = [t for t in raw.split()
                          if t and t[0].isupper() and t.isalpha() and len(t) >= 2]
                if not tokens:
                    continue
                if len(tokens) >= 2:
                    f, l = registry.pseudonym_for_name(tokens[0], ' '.join(tokens[1:]))
                    pseudo = f'{f} {l}'
                else:
                    pseudo = registry.pseudonym_for_single_name(tokens[0])
            elif pii_type == 'ADDRESS':
                if len(raw) < 5:
                    continue
                state = 'CA'
                import engine.detector as det
                for abbr in det.US_STATE_ABBRS:
                    if re.search(r'\b' + abbr + r'\b', raw):
                        state = abbr
                        break
                pseudo = registry.pseudonym_for_address(raw, state)
            elif pii_type == 'ACCOUNT':
                pseudo = registry.pseudonym_for_account(re.sub(r'\s', '', raw))
            else:
                continue

        except Exception:
            continue

        # Find character offset in full page text (approximate)
        page_text = page.get_text('text')
        offset = page_text.find(raw)
        if offset == -1:
            offset = 0

        hits.append(PIIHit(
            start=offset,
            end=offset + len(raw),
            pii_type=pii_type,
            original=raw,
            pseudonym=pseudo,
            page=page.number + 1,
            confidence='high',
        ))

    return hits

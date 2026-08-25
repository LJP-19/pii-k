"""
engine/names.py
===============
Name registry backed by real-world data.

Sources:
  - US Census Bureau 2010 Surname list (162,253 surnames)
  - International surname databases (Chinese, Hispanic, global — 220,570 total)
  - US + global first name databases (19,933 entries)

Loaded once at startup. Used to validate single-token PERSON entities
that NER/Presidio would otherwise discard (short surnames, non-English names).

Also used for OCR substitution-tolerant matching (0↔O, 1↔I etc.)
"""

import json
import os
import re
from functools import lru_cache

_DATA_DIR = os.path.join(os.path.dirname(__file__), '..', 'data')

# Compiled at module load
_surnames:   frozenset[str] = frozenset()
_firstnames: frozenset[str] = frozenset()
_loaded = False


def _load() -> None:
    global _surnames, _firstnames, _loaded
    if _loaded:
        return

    path = os.path.normpath(os.path.join(_DATA_DIR, 'names.json'))
    if not os.path.isfile(path):
        # Graceful degradation — fall back to empty sets
        _surnames   = frozenset()
        _firstnames = frozenset()
        _loaded = True
        return

    with open(path, encoding='utf-8') as f:
        data = json.load(f)

    # Lowercase for fast case-insensitive lookup
    _surnames   = frozenset(n.lower() for n in data.get('surnames',   []))
    _firstnames = frozenset(n.lower() for n in data.get('firstnames', []))
    _loaded = True


def is_surname(token: str) -> bool:
    """Return True if token is a known surname (case-insensitive)."""
    _load()
    return token.lower() in _surnames


def is_firstname(token: str) -> bool:
    """Return True if token is a known first name (case-insensitive)."""
    _load()
    return token.lower() in _firstnames


def is_name(token: str) -> bool:
    """Return True if token is any known name."""
    return is_surname(token) or is_firstname(token)


def surname_count() -> int:
    _load()
    return len(_surnames)


def firstname_count() -> int:
    _load()
    return len(_firstnames)


# ── OCR substitution helpers ───────────────────────────────────────────────
# Common OCR misreads for digits and letters

_OCR_SUBS = [
    ('0', 'O'), ('O', '0'),
    ('1', 'I'), ('1', 'l'), ('I', '1'), ('l', '1'),
    ('5', 'S'), ('S', '5'),
    ('8', 'B'), ('B', '8'),
    ('6', 'G'), ('G', '6'),
    ('rn', 'm'), ('m', 'rn'),
    ('vv', 'w'), ('w', 'vv'),
]


def ocr_variants(text: str) -> list[str]:
    """
    Generate OCR substitution variants of a string.
    Used when Tesseract may have misread characters.

    Returns the original plus up to 3 single-substitution variants
    that are most likely OCR errors.
    """
    variants = {text}
    for old, new in _OCR_SUBS:
        if old in text:
            variant = text.replace(old, new, 1)
            if variant != text:
                variants.add(variant)
        if len(variants) >= 4:
            break
    return list(variants)

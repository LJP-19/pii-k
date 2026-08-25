"""
engine/processor.py
===================
Batch-level orchestration utilities that sit above the per-file PDF
functions but below the UI layer.

Includes:
  - discover_batches()        — scan a root folder for PDF batches
  - export_entity_map()       — write a CSV entity map for audit
  - save_overrides()          — persist user overrides to JSON
  - load_overrides()          — reload overrides from JSON
  - pseudonymize_filename()   — apply registry substitutions to filenames
"""

import csv
import json
import os
import re
from datetime import datetime
from pathlib import Path

from engine.registry import EntityRegistry


# ─────────────────────────────────────────────
#  BATCH DISCOVERY
# ─────────────────────────────────────────────

def discover_batches(root_folder: str) -> dict[str, list[str]]:
    """
    Walk root_folder and group PDFs into batches.

    Convention:
      - PDFs directly in root_folder → batch key "__root__"
      - PDFs in each immediate subfolder → batch key = subfolder name

    Returns an ordered dict (root first, then subfolders alphabetically).
    """
    batches: dict[str, list[str]] = {}
    root = Path(root_folder)

    root_pdfs = sorted(str(f) for f in root.glob("*.pdf"))
    if root_pdfs:
        batches["__root__"] = root_pdfs

    for sub in sorted(root.iterdir()):
        if sub.is_dir():
            pdfs = sorted(str(f) for f in sub.glob("*.pdf"))
            if pdfs:
                batches[sub.name] = pdfs

    return batches


# ─────────────────────────────────────────────
#  EXPORT
# ─────────────────────────────────────────────

def export_entity_map(
    registry: EntityRegistry,
    output_dir: str,
    batch_name: str,
) -> str:
    """
    Write a CSV audit trail mapping original PII values to pseudonyms.

    Returns the path of the written file.
    """
    ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r'[^\w]', '_', batch_name)
    path = os.path.join(output_dir, f"entity_map_{safe}_{ts}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["type", "original", "pseudonym"])
        w.writeheader()
        w.writerows(registry.to_export_rows())
    return path


# ─────────────────────────────────────────────
#  OVERRIDE PERSISTENCE
# ─────────────────────────────────────────────

def save_overrides(overrides: list[dict], path: str) -> None:
    """Persist user overrides and manual additions to a JSON file."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(overrides, f, indent=2)


def load_overrides(path: str) -> list[dict]:
    """Load overrides from JSON. Returns an empty list if the file does not exist."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ─────────────────────────────────────────────
#  FILENAME PSEUDONYMIZATION
# ─────────────────────────────────────────────

def pseudonymize_filename(filename: str, registry: EntityRegistry) -> str:
    """
    Apply the same pseudonym mappings to a filename stem.

    Preserves the file extension unchanged. Detects the dominant separator
    character (_ or -) and restores it after substitution.

    Order of operations:
      1. SSNs / phones / accounts (contain their own separators)
      2. Full names (space-separated, concatenated, and LAST_FIRST reversed)
      3. Single first names
      4. Single last names
    """
    stem, ext = os.path.splitext(filename)

    # Detect dominant separator
    sep = "_"
    if stem.count("-") >= stem.count("_") and stem.count("-") > 0:
        sep = "-"

    # ── Pass 1: SSNs / phones / accounts on raw stem ──────────────────────
    for original, pseudonym in registry.ssns.items():
        stem = stem.replace(original, pseudonym)
    for original, pseudonym in registry.phones.items():
        stem = stem.replace(original, pseudonym)
    for original, pseudonym in registry.account_numbers.items():
        stem = stem.replace(original, pseudonym)

    # Build working copy with spaces replacing separators
    working = stem.replace("_", " ").replace("-", " ")

    # ── Pass 2: Names ─────────────────────────────────────────────────────
    name_pairs = sorted(
        registry.names.items(), key=lambda kv: len(kv[0]), reverse=True
    )
    for original, pseudonym in name_pairs:
        # Space-separated: "John Smith" → "Robert Jones"
        pattern = re.compile(re.escape(original), re.IGNORECASE)
        working = pattern.sub(pseudonym, working)

        # Concatenated: "JohnSmith" → "RobertJones"
        orig_nospace   = original.replace(" ", "")
        pseudo_nospace = pseudonym.replace(" ", "")
        pattern2 = re.compile(re.escape(orig_nospace), re.IGNORECASE)
        working = pattern2.sub(pseudo_nospace, working)

        # LAST_FIRST reversed: "Smith_John" → "Jones_Robert"
        parts = original.split()
        if len(parts) == 2:
            orig_rev     = f"{parts[1]} {parts[0]}"
            pseudo_parts = pseudonym.split()
            if len(pseudo_parts) == 2:
                pseudo_rev = f"{pseudo_parts[1]} {pseudo_parts[0]}"
                pattern3 = re.compile(re.escape(orig_rev), re.IGNORECASE)
                working  = pattern3.sub(pseudo_rev, working)

    # ── Pass 3: Single first names ────────────────────────────────────────
    for original, pseudonym in sorted(
        registry.firstnames.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        pattern = re.compile(
            r"(?<![A-Za-z])" + re.escape(original) + r"(?![A-Za-z])",
            re.IGNORECASE,
        )
        working = pattern.sub(pseudonym, working)

    # ── Pass 4: Single last names ─────────────────────────────────────────
    for original, pseudonym in sorted(
        registry.lastnames.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        pattern = re.compile(
            r"(?<![A-Za-z])" + re.escape(original) + r"(?![A-Za-z])",
            re.IGNORECASE,
        )
        working = pattern.sub(pseudonym, working)

    # Restore separator style
    result_stem = working.replace(" ", sep)
    result_stem = re.sub(r'[<>:"/\\|?*]', "", result_stem)
    result_stem = result_stem.strip(". ")

    if not result_stem:
        result_stem = "redacted"

    return result_stem + ext

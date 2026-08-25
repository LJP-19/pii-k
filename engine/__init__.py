"""
engine — PII detection and redaction engine
============================================
Public surface area for callers (services, UI workers):

    from engine import (
        EntityRegistry, PIIHit, detect_pii,
        scan_pdf_for_pii, process_pdf,
        discover_batches, export_entity_map,
        save_overrides, load_overrides,
        pseudonymize_filename, load_spacy,
    )

Internal sub-modules (ocr, models, detector internals) are not part of
the public API and may change without notice.
"""

from engine.models    import load_spacy
from engine.registry  import EntityRegistry
from engine.detector  import PIIHit, detect_pii
from engine.ocr       import extract_text_from_page
from engine.pdf       import scan_pdf, redact_pdf
from engine.processor import (
    discover_batches,
    export_entity_map,
    save_overrides,
    load_overrides,
    pseudonymize_filename,
)

__all__ = [
    "load_spacy",
    "EntityRegistry",
    "PIIHit",
    "detect_pii",
    "extract_text_from_page",
    "scan_pdf_for_pii",
    "process_pdf",
    "discover_batches",
    "export_entity_map",
    "save_overrides",
    "load_overrides",
    "pseudonymize_filename",
]

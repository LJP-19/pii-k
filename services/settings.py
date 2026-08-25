"""
services/settings.py
====================
Persistent user preferences stored via Qt's QSettings mechanism.

QSettings on macOS writes to ~/Library/Preferences/com.yourorg.PIIRedactor.plist
On Windows it uses the registry under HKCU.
On Linux it writes an INI file under ~/.config/.

All access is through the module-level get() / set() helpers so callers
never have to construct a QSettings object themselves.
"""

from pathlib import Path
from PySide6.QtCore import QSettings

_ORG  = "PIIRedactor"
_APP  = "PIIRedactor"


def _q() -> QSettings:
    return QSettings(_ORG, _APP)


# ── Typed helpers ──────────────────────────────────────────────────────────

def get_last_input_folder() -> str:
    return _q().value("paths/last_input_folder", "", type=str)

def set_last_input_folder(path: str) -> None:
    q = _q(); q.setValue("paths/last_input_folder", path); q.sync()


def get_output_folder() -> str:
    default = str(Path.home() / "Documents" / "PII_Redacted")
    return _q().value("paths/output_folder", default, type=str)

def set_output_folder(path: str) -> None:
    q = _q(); q.setValue("paths/output_folder", path); q.sync()


def get_export_entity_map() -> bool:
    return _q().value("options/export_entity_map", True, type=bool)

def set_export_entity_map(value: bool) -> None:
    q = _q(); q.setValue("options/export_entity_map", value); q.sync()


def get_save_overrides() -> bool:
    return _q().value("options/save_overrides", True, type=bool)

def set_save_overrides(value: bool) -> None:
    q = _q(); q.setValue("options/save_overrides", value); q.sync()


def get_spacy_model() -> str:
    return _q().value("engine/spacy_model", "en_core_web_lg", type=str)

def set_spacy_model(model: str) -> None:
    q = _q(); q.setValue("engine/spacy_model", model); q.sync()


def get_window_geometry() -> bytes:
    return _q().value("ui/window_geometry", b"", type=bytes)

def set_window_geometry(data: bytes) -> None:
    q = _q(); q.setValue("ui/window_geometry", data); q.sync()

"""
ui/theme.py
===========
Visual design tokens for PII Redactor.

IMPORTANT: This module is imported before QApplication exists (it is
pulled in transitively when main.py imports launcher.app).  Therefore
NO Qt function calls may appear at module level — not QFont(), not
QFontDatabase(), not QColor(), nothing.

Font constants (FONT_HEAD etc.) are plain strings at module level.
The font() helper constructs a real QFont only when called, which only
happens after QApplication exists.  Call sites that need a QFont at
widget-build time (which is always after QApplication) use font()
directly or call get_font(name) to retrieve a cached instance.
"""

from __future__ import annotations
from functools import lru_cache

# ── Palette (plain strings — safe at module level) ────────────────────────

DARK_BG    = "#1E2130"
PANEL_BG   = "#262B3D"
ACCENT     = "#4A90D9"
ACCENT2    = "#3ECF8E"
TEXT_LIGHT = "#E8EBF4"
TEXT_DIM   = "#8B92A5"
DANGER     = "#E05C5C"
WARN       = "#E09B3D"

TYPE_COLORS: dict[str, str] = {
    "PERSON" : "#7B9FE8",
    "SSN"    : DANGER,
    "EIN"    : "#D97BCE",
    "PHONE"  : "#5BC8AF",
    "EMAIL"  : "#5BAF8E",
    "DOB"    : WARN,
    "ADDRESS": "#C8A45B",
    "ACCOUNT": "#C85B7B",
}

# ── Step names (plain strings — safe at module level) ─────────────────────

STEP_NAMES = [
    "1. Select Input",
    "2. Configure",
    "3. Batches",
    "4. Scan",
    "5. Preview & Override",
    "6. Process",
    "7. Done",
]

# ── Font family stacks ────────────────────────────────────────────────────
# These are plain string lists — safe at module level.
# Resolution against installed fonts happens inside font(), called only
# after QApplication exists.

_PROP_STACK = ["SF Pro Text", "Segoe UI", "Ubuntu", "Noto Sans",
               "Helvetica", "Arial"]
_MONO_STACK = ["Menlo", "Cascadia Mono", "Consolas", "Ubuntu Mono",
               "DejaVu Sans Mono", "Courier New"]


@lru_cache(maxsize=None)
def _resolve(stack_key: str) -> str:
    """
    Return the first font family in the given stack that Qt can find.
    Called only after QApplication exists — QFontDatabase is safe here.
    Result is cached so QFontDatabase is only queried once per stack.
    """
    from PySide6.QtGui import QFontDatabase  # import inside function — safe
    stacks = {"prop": _PROP_STACK, "mono": _MONO_STACK}
    stack = stacks[stack_key]
    available = set(QFontDatabase.families())
    for name in stack:
        if name in available:
            return name
    return stack[-1]


def font(size: int = 11, bold: bool = False, mono: bool = False):
    """
    Construct and return a QFont.  Safe to call only after QApplication
    exists.  Never call this at module level.
    """
    from PySide6.QtGui import QFont  # import inside function — safe
    family = _resolve("mono" if mono else "prop")
    f = QFont(family, size)
    f.setBold(bold)
    return f


# ── Named font accessors ──────────────────────────────────────────────────
# Use these everywhere instead of the old FONT_* module-level constants.
# Each is a zero-argument callable that returns a cached QFont instance.
# Caching means the QFont object is created once and reused.

@lru_cache(maxsize=None)
def FONT_HEAD():  return font(18, bold=True)   # noqa: E704

@lru_cache(maxsize=None)
def FONT_SUB():   return font(15, bold=True)   # noqa: E704

@lru_cache(maxsize=None)
def FONT_BODY():  return font(11)              # noqa: E704

@lru_cache(maxsize=None)
def FONT_SMALL(): return font(9)               # noqa: E704

@lru_cache(maxsize=None)
def FONT_MONO():  return font(10, mono=True)   # noqa: E704


# ── Dark palette ──────────────────────────────────────────────────────────

def apply_dark_palette(app) -> None:
    from PySide6.QtGui import QColor, QPalette
    palette = QPalette()
    def c(h): return QColor(h)
    CR = QPalette.ColorRole
    CG = QPalette.ColorGroup
    palette.setColor(CR.Window,          c(DARK_BG))
    palette.setColor(CR.WindowText,      c(TEXT_LIGHT))
    palette.setColor(CR.Base,            c(PANEL_BG))
    palette.setColor(CR.AlternateBase,   c(DARK_BG))
    palette.setColor(CR.Text,            c(TEXT_LIGHT))
    palette.setColor(CR.BrightText,      c(TEXT_LIGHT))
    palette.setColor(CR.Button,          c(PANEL_BG))
    palette.setColor(CR.ButtonText,      c(TEXT_LIGHT))
    palette.setColor(CR.Highlight,       c(ACCENT))
    palette.setColor(CR.HighlightedText, c(TEXT_LIGHT))
    palette.setColor(CR.Link,            c(ACCENT2))
    palette.setColor(CR.PlaceholderText, c(TEXT_DIM))
    palette.setColor(CG.Disabled, CR.Text,       c(TEXT_DIM))
    palette.setColor(CG.Disabled, CR.ButtonText, c(TEXT_DIM))
    palette.setColor(CG.Disabled, CR.WindowText, c(TEXT_DIM))
    app.setPalette(palette)


# ── Stylesheets ───────────────────────────────────────────────────────────

def _mono_css() -> str:
    # Safe to call after QApplication exists (called only from widget code)
    return f'"{_resolve("mono")}", monospace'

def input_style() -> str:
    return f"""
        QLineEdit {{
            background-color: #1A1E2D; color: {TEXT_LIGHT};
            border: 1px solid #3A4260; border-radius: 4px;
            padding: 6px 8px; font-family: {_mono_css()};
        }}
        QLineEdit:focus {{ border: 1px solid {ACCENT}; }}
    """

def primary_button_style() -> str:
    return f"""
        QPushButton {{
            background-color: {ACCENT}; color: {TEXT_LIGHT};
            border: none; border-radius: 5px; padding: 7px 18px; font-size: 11px;
        }}
        QPushButton:hover {{ background-color: {ACCENT2}; color: {DARK_BG}; }}
        QPushButton:disabled {{ background-color: #3A4260; color: {TEXT_DIM}; }}
    """

def secondary_button_style() -> str:
    return f"""
        QPushButton {{
            background-color: {PANEL_BG}; color: {TEXT_LIGHT};
            border: 1px solid #3A4260; border-radius: 5px;
            padding: 7px 18px; font-size: 11px;
        }}
        QPushButton:hover {{ background-color: #3A4260; }}
        QPushButton:disabled {{ color: {TEXT_DIM}; }}
    """

def success_button_style() -> str:
    return f"""
        QPushButton {{
            background-color: {ACCENT2}; color: {DARK_BG};
            border: none; border-radius: 5px; padding: 7px 18px;
            font-size: 11px; font-weight: bold;
        }}
        QPushButton:hover {{ background-color: #2EBF7E; }}
        QPushButton:disabled {{ background-color: #3A4260; color: {TEXT_DIM}; }}
    """

def table_style() -> str:
    return f"""
        QTableView {{
            background-color: {PANEL_BG}; color: {TEXT_LIGHT};
            gridline-color: #3A4260; border: none;
            font-family: {_mono_css()}; font-size: 10px;
            selection-background-color: #3A4260;
        }}
        QHeaderView::section {{
            background-color: {DARK_BG}; color: {TEXT_DIM};
            font-size: 10px; font-weight: bold; padding: 4px;
            border: none; border-right: 1px solid #3A4260;
        }}
        QScrollBar:vertical   {{ background: {DARK_BG}; width:  10px; border-radius: 5px; }}
        QScrollBar:horizontal {{ background: {DARK_BG}; height: 10px; border-radius: 5px; }}
        QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
            background: #3A4260; border-radius: 5px;
        }}
    """

def log_view_style() -> str:
    return f"""
        QPlainTextEdit {{
            background-color: {PANEL_BG}; color: {TEXT_LIGHT};
            border: none; font-family: {_mono_css()}; font-size: 10px;
        }}
    """

def combo_style() -> str:
    return f"""
        QComboBox {{
            background-color: #1A1E2D; color: {TEXT_LIGHT};
            border: 1px solid #3A4260; border-radius: 4px; padding: 4px 8px;
        }}
        QComboBox::drop-down {{ border: none; }}
        QComboBox QAbstractItemView {{
            background-color: {PANEL_BG}; color: {TEXT_LIGHT};
            selection-background-color: {ACCENT};
        }}
    """

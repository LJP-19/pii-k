"""
ui/widgets.py
=============
Small reusable widget components shared across multiple wizard steps.

All Qt enums use fully-qualified PySide6 6.x forms.
"""

import os

from PySide6.QtCore    import Qt, Signal
from PySide6.QtGui     import QColor, QDragEnterEvent, QDropEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QFrame, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout,
)

from ui.theme import (
    ACCENT2, DANGER, PANEL_BG, TEXT_DIM, TEXT_LIGHT, WARN,
    FONT_MONO,
    log_view_style,
)


# ─────────────────────────────────────────────
#  SEPARATOR
# ─────────────────────────────────────────────

class HRule(QFrame):
    """A 1-px horizontal rule."""
    def __init__(self, color: str = "#3A4260", parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.HLine)
        self.setFrameShadow(QFrame.Shadow.Plain)
        self.setStyleSheet(f"color: {color}; background-color: {color};")
        self.setFixedHeight(1)


# ─────────────────────────────────────────────
#  CARD PANEL
# ─────────────────────────────────────────────

class Card(QFrame):
    """
    A slightly raised panel with rounded corners, used for grouping
    related controls on each wizard step.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setStyleSheet(f"""
            QFrame#Card {{
                background-color: {PANEL_BG};
                border-radius: 6px;
            }}
        """)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 14, 16, 14)
        self._layout.setSpacing(8)

    def layout(self):
        return self._layout


# ─────────────────────────────────────────────
#  LOG VIEW
# ─────────────────────────────────────────────

_LOG_COLORS = {
    "ok"  : ACCENT2,
    "err" : DANGER,
    "warn": WARN,
    "info": TEXT_DIM,
    ""    : TEXT_LIGHT,
}


class LogView(QPlainTextEdit):
    """
    Read-only log pane with per-message colour coding.

      append_line(msg, level)  — level: "ok" | "err" | "warn" | "info" | ""
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setStyleSheet(log_view_style())
        self.setFont(FONT_MONO())
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def append_line(self, msg: str, level: str = "") -> None:
        color = _LOG_COLORS.get(level, TEXT_LIGHT)
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.insertText(msg + "\n", fmt)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()


# ─────────────────────────────────────────────
#  DRAG-AND-DROP ZONE
# ─────────────────────────────────────────────

class DropZone(QLabel):
    """
    A labelled drop-target area that accepts folder drag-and-drop.
    Emits folderDropped(path: str) when a folder is dropped.
    """
    folderDropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setText("Drop a folder here\nor click Browse…")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAcceptDrops(True)
        self.setMinimumHeight(90)
        self._set_normal_style()

    def _set_normal_style(self):
        self.setStyleSheet(f"""
            QLabel {{
                border: 2px dashed #3A4260;
                border-radius: 8px;
                color: {TEXT_DIM};
                font-size: 12px;
                background-color: #1A1E2D;
                padding: 16px;
            }}
        """)

    def _set_hover_style(self):
        self.setStyleSheet(f"""
            QLabel {{
                border: 2px dashed {ACCENT2};
                border-radius: 8px;
                color: {ACCENT2};
                font-size: 12px;
                background-color: #1A2030;
                padding: 16px;
            }}
        """)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_hover_style()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_normal_style()

    def dropEvent(self, event: QDropEvent):
        self._set_normal_style()
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if os.path.isdir(path):
                self.folderDropped.emit(path)

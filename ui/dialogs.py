"""
ui/dialogs.py
=============
Modal dialogs used by the application.

All Qt enums use fully-qualified PySide6 6.x forms.
"""

from PySide6.QtCore    import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QVBoxLayout, QHBoxLayout, QApplication, QProgressBar,
)

from engine.detector  import PIIHit
from engine.registry  import EntityRegistry
from ui.theme import (
    ACCENT, ACCENT2, DARK_BG, PANEL_BG, TEXT_DIM, TEXT_LIGHT, WARN,
    TYPE_COLORS, FONT_MONO, FONT_BODY, FONT_SMALL,
    primary_button_style, secondary_button_style, log_view_style,
)


class EditHitDialog(QDialog):
    """
    Let the user change the pseudonym for a PIIHit, or toggle its skip flag.

    With "cascade" enabled (default), the change is applied to every hit
    with the same (pii_type, original) pair in the batch via the registry.
    The cascade also propagates shared last-name relationships.
    """

    def __init__(
        self,
        hit: PIIHit,
        registry: EntityRegistry,
        file_hits: dict,      # {pdf_path: [PIIHit]}
        batch_name: str,
        parent=None,
    ):
        super().__init__(parent)
        self._hit       = hit
        self._registry  = registry
        self._file_hits = file_hits
        self._batch     = batch_name

        self.setWindowTitle("Edit PII Entry")
        self.setFixedSize(520, 310)
        self.setStyleSheet(f"background-color: {DARK_BG}; color: {TEXT_LIGHT};")

        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(10)

        # Type badge
        type_color = TYPE_COLORS.get(self._hit.pii_type, TEXT_LIGHT)
        type_label = QLabel(f"Type: {self._hit.pii_type}")
        type_label.setStyleSheet(f"color: {type_color}; font-weight: bold;")
        layout.addWidget(type_label)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(8)

        # Original (read-only display)
        orig_lbl = QLabel(self._hit.original)
        orig_lbl.setFont(FONT_MONO())
        orig_lbl.setWordWrap(True)
        orig_lbl.setStyleSheet(f"color: {TEXT_LIGHT};")
        form.addRow(QLabel("Original:"), orig_lbl)

        # Pseudonym (editable)
        self._pseudo_edit = QLineEdit(self._hit.pseudonym)
        self._pseudo_edit.setFont(FONT_MONO())
        self._pseudo_edit.setStyleSheet(f"""
            QLineEdit {{
                background-color: {PANEL_BG};
                color: {TEXT_LIGHT};
                border: 1px solid #3A4260;
                border-radius: 4px;
                padding: 5px 7px;
            }}
            QLineEdit:focus {{ border-color: {ACCENT}; }}
        """)
        form.addRow(QLabel("Pseudonym:"), self._pseudo_edit)

        layout.addLayout(form)

        # Cascade checkbox
        self._cascade = QCheckBox(
            "Cascade — apply to all occurrences in this batch"
        )
        self._cascade.setChecked(True)
        self._cascade.setStyleSheet(f"color: {TEXT_LIGHT};")
        layout.addWidget(self._cascade)

        # Skip checkbox
        self._skip = QCheckBox("Skip — do NOT redact this item")
        self._skip.setChecked(self._hit.skipped)
        self._skip.setStyleSheet(f"color: {WARN};")
        layout.addWidget(self._skip)

        # Tip
        tip = QLabel(
            "Tip: changing a name with cascade on updates all people "
            "sharing the same last name too."
        )
        tip.setStyleSheet(f"color: {TEXT_DIM}; font-size: 9px;")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        # Buttons
        buttons = QDialogButtonBox()
        save_btn   = buttons.addButton("Save",   QDialogButtonBox.ButtonRole.AcceptRole)
        cancel_btn = buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        save_btn.setStyleSheet(primary_button_style())
        cancel_btn.setStyleSheet(secondary_button_style())
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self):
        new_pseudo = self._pseudo_edit.text().strip()
        new_skip   = self._skip.isChecked()

        if self._cascade.isChecked():
            self._registry.apply_override(
                self._hit.pii_type, self._hit.original, new_pseudo
            )
            for hits_list in self._file_hits.values():
                for h in hits_list:
                    if (h.pii_type == self._hit.pii_type
                            and h.original == self._hit.original):
                        h.pseudonym = new_pseudo
                        h.skipped   = new_skip
        else:
            self._hit.pseudonym = new_pseudo
            self._hit.skipped   = new_skip

        self.accept()


# ─────────────────────────────────────────────
#  DIAGNOSTIC REPORT DIALOG
# ─────────────────────────────────────────────

class _CollectWorker(QThread):
    """Collects the diagnostic report in a background thread."""
    done = Signal(str)

    def run(self):
        try:
            from services.diagnostics import collect
            self.done.emit(collect())
        except Exception as e:
            self.done.emit(f"Failed to collect diagnostics:\n{e}")


class DiagnosticDialog(QDialog):
    """
    Shows a plain-text diagnostic report the user can copy and send
    to support. Collecting the report runs in a background thread so
    the UI stays responsive while dependency versions are checked.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Diagnostic Report")
        self.setMinimumSize(680, 520)
        self.setStyleSheet(f"background-color: {DARK_BG}; color: {TEXT_LIGHT};")
        self._build_ui()
        self._collect()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        # Instructions
        intro = QLabel(
            "This report contains your app version, system information, and recent "
            "log entries. It contains <b>no client data or PII</b>.<br>"
            "Copy it and paste it into an email to send to support."
        )
        intro.setFont(FONT_BODY())
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color: {TEXT_LIGHT};")
        layout.addWidget(intro)

        # Report text area
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setFont(FONT_MONO())
        self._text.setStyleSheet(log_view_style())
        self._text.setPlainText("Collecting system information…")
        layout.addWidget(self._text, stretch=1)

        # Progress bar (hidden once done)
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)   # indeterminate
        self._progress.setFixedHeight(6)
        self._progress.setTextVisible(False)
        self._progress.setStyleSheet(f"""
            QProgressBar {{ background: {PANEL_BG}; border: none; border-radius: 3px; }}
            QProgressBar::chunk {{ background: {ACCENT2}; border-radius: 3px; }}
        """)
        layout.addWidget(self._progress)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self._copy_btn = QPushButton("Copy to Clipboard")
        self._copy_btn.setStyleSheet(primary_button_style())
        self._copy_btn.setEnabled(False)
        self._copy_btn.clicked.connect(self._copy)
        btn_row.addWidget(self._copy_btn)

        self._save_btn = QPushButton("Save to File…")
        self._save_btn.setStyleSheet(secondary_button_style())
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self._save)
        btn_row.addWidget(self._save_btn)

        btn_row.addStretch()

        close_btn = QPushButton("Close")
        close_btn.setStyleSheet(secondary_button_style())
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)

        layout.addLayout(btn_row)

    def _collect(self):
        self._worker = _CollectWorker(self)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    @Slot(str)
    def _on_done(self, report: str):
        self._report = report
        self._text.setPlainText(report)
        self._progress.setVisible(False)
        self._copy_btn.setEnabled(True)
        self._save_btn.setEnabled(True)

    def _copy(self):
        QApplication.clipboard().setText(self._report)
        self._copy_btn.setText("✓  Copied!")
        self._copy_btn.setStyleSheet(self._copy_btn.styleSheet())

    def _save(self):
        from PySide6.QtWidgets import QFileDialog
        from pathlib import Path
        from datetime import datetime
        default = str(
            Path.home() / "Desktop" /
            f"pii_redactor_diagnostic_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Diagnostic Report", default, "Text files (*.txt)"
        )
        if path:
            Path(path).write_text(self._report, encoding="utf-8")
            self._save_btn.setText("✓  Saved!")


# ─────────────────────────────────────────────
#  ABOUT DIALOG
# ─────────────────────────────────────────────

class AboutDialog(QDialog):
    """Simple About box with version and privacy statement."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About PII Redactor")
        self.setFixedSize(420, 280)
        self.setStyleSheet(f"background-color: {DARK_BG}; color: {TEXT_LIGHT};")
        self._build_ui()

    def _build_ui(self):
        from services.updater import get_version

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 16)
        layout.setSpacing(10)

        title = QLabel("⚿  PII Redactor")
        title.setFont(FONT_BODY())
        f = title.font(); f.setPointSize(18); f.setBold(True); title.setFont(f)
        title.setStyleSheet(f"color: {TEXT_LIGHT};")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        ver = QLabel(f"Version {get_version()}")
        ver.setFont(FONT_SMALL())
        ver.setStyleSheet(f"color: {TEXT_DIM};")
        ver.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(ver)

        layout.addSpacing(8)

        desc = QLabel(
            "Pseudonymizes and redacts personally identifiable information\n"
            "from PDF documents using NLP and OCR.\n\n"
            "100% local processing — no data ever leaves your machine.\n"
            "No internet connection required after installation."
        )
        desc.setFont(FONT_SMALL())
        desc.setStyleSheet(f"color: {TEXT_DIM};")
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setWordWrap(True)
        layout.addWidget(desc)

        layout.addStretch()

        close_btn = QPushButton("Close")
        close_btn.setStyleSheet(secondary_button_style())
        close_btn.clicked.connect(self.accept)
        close_btn.setFixedWidth(100)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

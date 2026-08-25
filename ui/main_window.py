"""
ui/main_window.py
=================
Main application window — a 7-step linear wizard.

Font constants from ui.theme are callables (e.g. FONT_HEAD()) not values.
They construct a QFont on first call and cache the result.  This avoids
any QFont/QFontDatabase call at import time, which would crash because
QApplication does not yet exist when modules are imported.
"""

import os
import re
from pathlib import Path

from PySide6.QtCore    import Qt, QThread, QUrl, Slot
from PySide6.QtGui     import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenuBar, QMessageBox,
    QProgressBar, QPushButton, QScrollArea,
    QStackedWidget, QTableView, QVBoxLayout, QWidget,
)

from engine import PIIHit, discover_batches, load_overrides, save_overrides
from services.jobs     import ScanWorker, WriteWorker
from services.logging  import get_logger
from services.settings import (
    get_export_entity_map, get_last_input_folder,
    get_output_folder,    get_save_overrides,
    get_window_geometry,  set_export_entity_map,
    set_last_input_folder, set_output_folder,
    set_save_overrides,   set_window_geometry,
)
from ui.dialogs   import AboutDialog, DiagnosticDialog, EditHitDialog
from ui.hit_model import COL_WIDTHS, HitFilterProxy, HitTableModel
from ui.theme import (
    ACCENT, ACCENT2, DARK_BG, PANEL_BG, STEP_NAMES, TEXT_DIM, TEXT_LIGHT,
    FONT_BODY, FONT_HEAD, FONT_MONO, FONT_SMALL, FONT_SUB,
    combo_style, input_style, primary_button_style,
    secondary_button_style, success_button_style, table_style,
)
from ui.widgets import Card, DropZone, HRule, LogView

log = get_logger("ui")


# ── Label helpers ─────────────────────────────────────────────────────────
# FONT_* are callables — call them to get a QFont instance.

def _label(text: str, font_fn=None, color: str = TEXT_LIGHT) -> QLabel:
    lbl = QLabel(text)
    lbl.setFont((font_fn or FONT_BODY)())
    lbl.setStyleSheet(f"color: {color};")
    return lbl

def _dim(text: str) -> QLabel:
    return _label(text, FONT_SMALL, TEXT_DIM)


# ── Main window ───────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    """7-step wizard window."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PII Redactor")
        self.setMinimumSize(960, 660)

        geom = get_window_geometry()
        if geom:
            self.restoreGeometry(geom)
        else:
            self.resize(1060, 720)

        self._input_folder   = get_last_input_folder()
        self._output_folder  = get_output_folder()
        self._export_map     = get_export_entity_map()
        self._save_overrides = get_save_overrides()
        self._batches:       dict[str, list[str]] = {}
        self._batch_enabled: dict[str, bool]      = {}
        self._scan_results:  dict[str, tuple]     = {}
        self._summary_data:  list                 = []
        self._scan_worker    = None
        self._write_worker   = None
        self._scan_done      = False

        self._build_ui()
        self._show_step(0)

    # ──────────────────────────────────────────
    #  UI SKELETON
    # ──────────────────────────────────────────

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        root.setStyleSheet(f"background-color: {DARK_BG};")

        vbox = QVBoxLayout(root)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)

        bar = QFrame()
        bar.setFixedHeight(4)
        bar.setStyleSheet(f"background-color: {ACCENT};")
        vbox.addWidget(bar)

        # ── Menu bar ──────────────────────────────────────────────────────
        self._build_menu()

        hdr = QWidget()
        hdr.setFixedHeight(54)
        hdr.setStyleSheet(f"background-color: {DARK_BG};")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(24, 0, 24, 0)
        hl.addWidget(_label("⚿  PII Redactor", FONT_HEAD))
        hl.addWidget(_dim("100% local · zero transmission"))
        hl.addStretch()
        vbox.addWidget(hdr)

        step_bar = QWidget()
        step_bar.setFixedHeight(36)
        step_bar.setStyleSheet(f"background-color: {PANEL_BG};")
        sl = QHBoxLayout(step_bar)
        sl.setContentsMargins(24, 0, 24, 0)
        sl.setSpacing(0)
        self._step_labels: list[QLabel] = []
        for name in STEP_NAMES:
            lbl = QLabel(name)
            lbl.setFont(FONT_SMALL())
            lbl.setStyleSheet(f"color: {TEXT_DIM}; padding: 0 10px;")
            sl.addWidget(lbl)
            self._step_labels.append(lbl)
        sl.addStretch()
        vbox.addWidget(step_bar)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {ACCENT};")
        vbox.addWidget(sep)

        self._stack = QStackedWidget()
        self._stack.setStyleSheet(f"background-color: {DARK_BG};")
        vbox.addWidget(self._stack, stretch=1)

        nav = QWidget()
        nav.setFixedHeight(52)
        nav.setStyleSheet(f"background-color: {DARK_BG};")
        nl = QHBoxLayout(nav)
        nl.setContentsMargins(24, 8, 24, 8)

        self._btn_back = QPushButton("← Back")
        self._btn_back.setStyleSheet(secondary_button_style())
        self._btn_back.clicked.connect(self._back)
        nl.addWidget(self._btn_back)
        nl.addStretch()

        self._btn_next = QPushButton("Next →")
        self._btn_next.setStyleSheet(primary_button_style())
        nl.addWidget(self._btn_next)
        vbox.addWidget(nav)

        self._steps = [
            self._build_step0(),
            self._build_step1(),
            self._build_step2(),
            self._build_step3(),
            self._build_step4(),
            self._build_step5(),
            self._build_step6(),
        ]
        for step in self._steps:
            self._stack.addWidget(step)

    # ──────────────────────────────────────────
    #  NAVIGATION
    # ──────────────────────────────────────────

    def _rewire_next(self, slot):
        try:
            self._btn_next.clicked.disconnect()
        except RuntimeError:
            pass
        self._btn_next.clicked.connect(slot)

    def _show_step(self, step: int):
        self._current_step = step
        self._stack.setCurrentIndex(step)

        for i, lbl in enumerate(self._step_labels):
            if i < step:
                lbl.setStyleSheet(f"color: {ACCENT2}; padding: 0 10px;")
            elif i == step:
                lbl.setStyleSheet(
                    f"color: {TEXT_LIGHT}; font-weight: bold; padding: 0 10px;")
            else:
                lbl.setStyleSheet(f"color: {TEXT_DIM}; padding: 0 10px;")

        self._btn_back.setEnabled(step > 0)
        self._btn_next.setEnabled(True)
        self._btn_next.setText("Next →")

        if step == 3:
            if not self._scan_done:
                self._start_scan()
            else:
                self._btn_back.setEnabled(True)
                self._btn_next.setEnabled(True)
                self._btn_next.setText("Review →")
                self._rewire_next(lambda: self._show_step(4))
        elif step == 4:
            self._refresh_preview()
            self._btn_next.setText("Confirm & Process →")
            self._rewire_next(self._confirm_and_process)
        elif step == 5:
            self._start_write()
        elif step == 6:
            self._btn_next.setEnabled(False)
            self._btn_next.setText("Done")
            self._rewire_next(lambda: None)
        else:
            self._rewire_next(self._next)

    def _next(self):
        s = self._current_step
        if s == 0:
            if not self._input_folder:
                QMessageBox.warning(self, "No folder", "Please select an input folder.")
                return
            self._batches = discover_batches(self._input_folder)
            if not self._batches:
                QMessageBox.warning(self, "No PDFs", "No PDF files found in that folder.")
                return
            self._batch_enabled = {k: True for k in self._batches}
            self._scan_done    = False
            self._scan_results = {}
            self._populate_batch_list()
        elif s == 1:
            if not self._output_folder:
                QMessageBox.warning(self, "No output", "Please select an output folder.")
                return
        elif s == 2:
            self._scan_done    = False
            self._scan_results = {}
        if s < len(STEP_NAMES) - 1:
            self._show_step(s + 1)

    def _back(self):
        if self._current_step > 0:
            self._show_step(self._current_step - 1)

    def closeEvent(self, event):
        set_window_geometry(bytes(self.saveGeometry()))
        super().closeEvent(event)

    def _overrides_path(self, batch_name: str) -> str:
        safe = re.sub(r'[^\w]', '_', batch_name)
        return str(Path(self._output_folder) / f"overrides_{safe}.json")

    # ──────────────────────────────────────────
    #  MENU BAR
    # ──────────────────────────────────────────

    def _build_menu(self):
        """
        Adds a native menu bar with Help → About and Diagnostic Report.
        On macOS the menu bar appears at the top of the screen.
        On Linux/Windows it appears at the top of the window.
        """
        menu_bar = self.menuBar()
        menu_bar.setStyleSheet(f"""
            QMenuBar {{
                background-color: {DARK_BG};
                color: {TEXT_LIGHT};
                font-size: 11px;
            }}
            QMenuBar::item:selected {{
                background-color: {PANEL_BG};
            }}
            QMenu {{
                background-color: {PANEL_BG};
                color: {TEXT_LIGHT};
                border: 1px solid #3A4260;
            }}
            QMenu::item:selected {{
                background-color: {ACCENT};
            }}
        """)

        help_menu = menu_bar.addMenu("Help")

        about_action = help_menu.addAction("About PII Redactor")
        about_action.triggered.connect(self._show_about)

        help_menu.addSeparator()

        diag_action = help_menu.addAction("Send Diagnostic Report…")
        diag_action.triggered.connect(self._show_diagnostics)

    def _show_about(self):
        dlg = AboutDialog(parent=self)
        dlg.exec()

    def _show_diagnostics(self):
        dlg = DiagnosticDialog(parent=self)
        dlg.exec()

    # ──────────────────────────────────────────
    #  STEP 0 — Select Input
    # ──────────────────────────────────────────

    def _build_step0(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        layout.addWidget(_label("Select Input Folder", FONT_SUB))
        layout.addWidget(_dim(
            "Choose a root folder.  Each subfolder becomes a separate batch.  "
            "PDFs directly in the root folder form their own batch."
        ))

        self._drop_zone = DropZone()
        self._drop_zone.folderDropped.connect(self._set_input_folder)
        layout.addWidget(self._drop_zone)

        card = Card()
        row = QHBoxLayout()
        row.setSpacing(8)
        self._input_edit = QLineEdit(self._input_folder)
        self._input_edit.setPlaceholderText("/path/to/client-tax-docs/")
        self._input_edit.setStyleSheet(input_style())
        self._input_edit.setFont(FONT_MONO())
        self._input_edit.textChanged.connect(self._set_input_folder)
        row.addWidget(self._input_edit, stretch=1)

        browse_btn = QPushButton("Browse…")
        browse_btn.setStyleSheet(primary_button_style())
        browse_btn.clicked.connect(self._browse_input)
        row.addWidget(browse_btn)
        card.layout().addLayout(row)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _browse_input(self):
        path = QFileDialog.getExistingDirectory(
            self, "Select input folder",
            self._input_folder or str(Path.home()),
        )
        if path:
            self._set_input_folder(path)

    def _set_input_folder(self, path: str):
        self._input_folder = path
        self._input_edit.setText(path)
        self._drop_zone.setText(
            f"📁  {os.path.basename(path)}" if path
            else "Drop a folder here\nor click Browse…"
        )
        set_last_input_folder(path)

    # ──────────────────────────────────────────
    #  STEP 1 — Configure
    # ──────────────────────────────────────────

    def _build_step1(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        layout.addWidget(_label("Configure Output", FONT_SUB))

        card = Card()
        card.layout().addWidget(_label("Output folder:"))
        out_row = QHBoxLayout()
        self._output_edit = QLineEdit(self._output_folder)
        self._output_edit.setStyleSheet(input_style())
        self._output_edit.setFont(FONT_MONO())
        self._output_edit.textChanged.connect(self._set_output_folder)
        out_row.addWidget(self._output_edit, stretch=1)

        out_browse = QPushButton("Browse…")
        out_browse.setStyleSheet(primary_button_style())
        out_browse.clicked.connect(self._browse_output)
        out_row.addWidget(out_browse)
        card.layout().addLayout(out_row)

        card.layout().addWidget(HRule())

        self._chk_export = QCheckBox("Export entity map CSV per batch")
        self._chk_export.setChecked(self._export_map)
        self._chk_export.setStyleSheet(f"color: {TEXT_LIGHT};")
        self._chk_export.toggled.connect(self._toggle_export)
        card.layout().addWidget(self._chk_export)

        self._chk_overrides = QCheckBox(
            "Save override config (re-apply on re-runs of the same batch)")
        self._chk_overrides.setChecked(self._save_overrides)
        self._chk_overrides.setStyleSheet(f"color: {TEXT_LIGHT};")
        self._chk_overrides.toggled.connect(self._toggle_save_overrides)
        card.layout().addWidget(self._chk_overrides)

        layout.addWidget(card)
        layout.addStretch()
        return page

    def _browse_output(self):
        path = QFileDialog.getExistingDirectory(
            self, "Select output folder",
            self._output_folder or str(Path.home()),
        )
        if path:
            self._set_output_folder(path)

    def _set_output_folder(self, path: str):
        self._output_folder = path
        self._output_edit.setText(path)
        set_output_folder(path)

    def _toggle_export(self, checked: bool):
        self._export_map = checked
        set_export_entity_map(checked)

    def _toggle_save_overrides(self, checked: bool):
        self._save_overrides = checked
        set_save_overrides(checked)

    # ──────────────────────────────────────────
    #  STEP 2 — Batch Review
    # ──────────────────────────────────────────

    def _build_step2(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(10)

        outer.addWidget(_label("Review Batches", FONT_SUB))
        outer.addWidget(_dim("Uncheck batches to exclude them from scanning."))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea {{ border: none; background: {DARK_BG}; }}")
        self._batch_list_widget = QWidget()
        self._batch_list_widget.setStyleSheet(f"background-color: {DARK_BG};")
        self._batch_list_layout = QVBoxLayout(self._batch_list_widget)
        self._batch_list_layout.setContentsMargins(0, 0, 0, 0)
        self._batch_list_layout.setSpacing(6)
        self._batch_list_layout.addStretch()
        scroll.setWidget(self._batch_list_widget)
        outer.addWidget(scroll, stretch=1)
        return page

    def _populate_batch_list(self):
        layout = self._batch_list_layout
        while layout.count() > 1:
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for name, paths in self._batches.items():
            display = "Root folder" if name == "__root__" else name
            card = Card()
            chk = QCheckBox(
                f"📁  {display}  ({len(paths)} PDF{'s' if len(paths) != 1 else ''})")
            chk.setChecked(self._batch_enabled.get(name, True))
            chk.setStyleSheet(f"color: {TEXT_LIGHT}; font-size: 11px;")
            chk.toggled.connect(
                lambda checked, n=name: self._batch_enabled.update({n: checked}))
            card.layout().addWidget(chk)
            for p in paths:
                card.layout().addWidget(_dim(f"    · {os.path.basename(p)}"))
            layout.insertWidget(layout.count() - 1, card)

    # ──────────────────────────────────────────
    #  STEP 3 — Scan
    # ──────────────────────────────────────────

    def _build_step3(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)

        layout.addWidget(_label("Scanning for PII…", FONT_SUB))

        self._scan_status = _label("Starting…", FONT_BODY, ACCENT2)
        layout.addWidget(self._scan_status)

        self._scan_progress = QProgressBar()
        self._scan_progress.setRange(0, 100)
        self._scan_progress.setValue(0)
        self._scan_progress.setTextVisible(False)
        self._scan_progress.setFixedHeight(10)
        self._scan_progress.setStyleSheet(f"""
            QProgressBar {{ background: {PANEL_BG}; border-radius: 5px; border: none; }}
            QProgressBar::chunk {{ background: {ACCENT2}; border-radius: 5px; }}
        """)
        layout.addWidget(self._scan_progress)

        self._scan_log = LogView()
        layout.addWidget(self._scan_log, stretch=1)

        self._scan_cancel_btn = QPushButton("Cancel")
        self._scan_cancel_btn.setStyleSheet(secondary_button_style())
        self._scan_cancel_btn.setFixedWidth(90)
        self._scan_cancel_btn.clicked.connect(self._cancel_scan)
        cancel_row = QHBoxLayout()
        cancel_row.addStretch()
        cancel_row.addWidget(self._scan_cancel_btn)
        layout.addLayout(cancel_row)
        return page

    def _cancel_scan(self):
        if self._scan_worker:
            self._scan_worker.cancel()
            self._scan_cancel_btn.setEnabled(False)
            self._scan_cancel_btn.setText("Cancelling…")
            self._scan_log.append_line(
                "  ⚠  Cancellation requested — finishing current file…", "warn")

    def _start_scan(self):
        self._btn_next.setEnabled(False)
        self._btn_next.setText("Scanning…")
        self._btn_back.setEnabled(False)
        self._scan_log.clear()
        self._scan_progress.setValue(0)
        self._scan_status.setText("Starting…")
        self._scan_cancel_btn.setEnabled(True)
        self._scan_cancel_btn.setText("Cancel")
        self._scan_results = {}
        self._scan_done    = False

        selected = {k: v for k, v in self._batches.items()
                    if self._batch_enabled.get(k, True)}

        worker = ScanWorker(
            selected, self._output_folder,
            lambda bn: load_overrides(self._overrides_path(bn)),
        )
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_scan_progress)
        worker.log_message.connect(self._scan_log.append_line)
        worker.batch_done.connect(self._on_scan_batch_done)
        worker.finished.connect(thread.quit)
        worker.finished.connect(self._on_scan_finished)
        worker.error.connect(self._on_scan_error)
        thread.finished.connect(thread.deleteLater)
        self._scan_worker = worker
        thread.start()

    @Slot(float, str)
    def _on_scan_progress(self, pct: float, status: str):
        self._scan_progress.setValue(int(pct))
        self._scan_status.setText(status)

    @Slot(str, object, object)
    def _on_scan_batch_done(self, batch_name: str, registry, file_hits: dict):
        self._scan_results[batch_name] = (registry, file_hits)
        saved = load_overrides(self._overrides_path(batch_name))
        if saved:
            self._scan_log.append_line(
                f"  ↩  Restoring {len(saved)} saved overrides", "info")
            self._apply_saved_overrides(batch_name, saved)

    @Slot()
    def _on_scan_finished(self):
        self._scan_done = True
        self._scan_progress.setValue(100)
        self._scan_cancel_btn.setEnabled(False)
        self._scan_cancel_btn.setText("Cancel")
        self._btn_back.setEnabled(True)
        self._btn_next.setEnabled(True)
        self._btn_next.setText("Review →")
        self._rewire_next(lambda: self._show_step(4))

    @Slot(str)
    def _on_scan_error(self, msg: str):
        self._scan_log.append_line(f"FATAL: {msg}", "err")
        QMessageBox.critical(self, "Scan Error", msg[:500])

    def _apply_saved_overrides(self, batch_name: str, saved: list[dict]):
        registry, file_hits = self._scan_results[batch_name]
        for row in saved:
            ptype    = row.get("type", "")
            original = row.get("original", "")
            pseudo   = row.get("pseudonym", "")
            skipped  = row.get("skipped", False)
            registry.apply_override(ptype, original, pseudo)
            for hits in file_hits.values():
                for h in hits:
                    if h.pii_type == ptype and h.original == original:
                        h.pseudonym = pseudo
                        h.skipped   = skipped

    # ──────────────────────────────────────────
    #  STEP 4 — Preview & Override
    # ──────────────────────────────────────────

    def _build_step4(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 14, 24, 8)
        layout.setSpacing(6)

        layout.addWidget(_label("Preview & Override", FONT_SUB))
        desc = _dim(
            "Review every detected PII item.  Double-click a row to edit its "
            "pseudonym or skip it.  Changes cascade across the entire batch.")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        filter_card = Card()
        filter_card.setMaximumHeight(56)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(_label("Filter:", color=TEXT_DIM))

        self._filter_batch = QComboBox()
        self._filter_batch.setStyleSheet(combo_style())
        self._filter_batch.currentIndexChanged.connect(self._apply_filters)
        filter_row.addWidget(self._filter_batch)

        self._filter_type = QComboBox()
        self._filter_type.addItems(
            ["All types", "PERSON", "SSN", "EIN", "PHONE",
             "EMAIL", "DOB", "ADDRESS", "ACCOUNT"])
        self._filter_type.setStyleSheet(combo_style())
        self._filter_type.currentIndexChanged.connect(self._apply_filters)
        filter_row.addWidget(self._filter_type)

        self._filter_conf = QComboBox()
        self._filter_conf.addItems(["All", "High confidence", "Low confidence"])
        self._filter_conf.setStyleSheet(combo_style())
        self._filter_conf.currentIndexChanged.connect(self._apply_filters)
        filter_row.addWidget(self._filter_conf)

        filter_row.addWidget(_label("Search:", color=TEXT_DIM))
        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("name, SSN, …")
        self._search_edit.setStyleSheet(input_style())
        self._search_edit.setMaximumWidth(200)
        self._search_edit.returnPressed.connect(self._apply_filters)
        self._search_edit.textChanged.connect(self._apply_filters)
        filter_row.addWidget(self._search_edit)
        filter_row.addStretch()
        filter_card.layout().addLayout(filter_row)
        layout.addWidget(filter_card)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        add_row.addWidget(_label("Add missed PII:", color=TEXT_DIM))
        self._add_orig = QLineEdit()
        self._add_orig.setPlaceholderText("original text…")
        self._add_orig.setStyleSheet(input_style())
        self._add_orig.setMaximumWidth(220)
        add_row.addWidget(self._add_orig)
        self._add_pseudo = QLineEdit()
        self._add_pseudo.setPlaceholderText("replacement…")
        self._add_pseudo.setStyleSheet(input_style())
        self._add_pseudo.setMaximumWidth(220)
        add_row.addWidget(self._add_pseudo)
        self._add_type = QComboBox()
        self._add_type.addItems(
            ["PERSON", "SSN", "EIN", "PHONE", "EMAIL", "DOB", "ADDRESS", "ACCOUNT"])
        self._add_type.setStyleSheet(combo_style())
        self._add_type.setMaximumWidth(120)
        add_row.addWidget(self._add_type)
        add_btn = QPushButton("+ Add")
        add_btn.setStyleSheet(success_button_style())
        add_btn.clicked.connect(self._add_manual_entry)
        add_row.addWidget(add_btn)
        add_row.addStretch()
        layout.addLayout(add_row)

        self._hit_model = HitTableModel()
        self._hit_proxy = HitFilterProxy()
        self._hit_proxy.setSourceModel(self._hit_model)

        self._table = QTableView()
        self._table.setModel(self._hit_proxy)
        self._table.setStyleSheet(table_style())
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(False)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setStretchLastSection(False)
        self._table.setShowGrid(False)
        self._table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._table.doubleClicked.connect(self._on_table_double_click)

        hdr = self._table.horizontalHeader()
        for i, w in enumerate(COL_WIDTHS):
            hdr.resizeSection(i, w)
        layout.addWidget(self._table, stretch=1)

        self._preview_status = _label("", FONT_SMALL, TEXT_DIM)
        layout.addWidget(self._preview_status)
        return page

    def _refresh_preview(self):
        rows: list[tuple[str, str, PIIHit]] = []
        for batch_name, (registry, file_hits) in self._scan_results.items():
            for pdf_path, hits in file_hits.items():
                for h in hits:
                    rows.append((batch_name, pdf_path, h))
        self._hit_model.load(rows)

        all_batches = ["All batches"] + [
            ("Root folder" if k == "__root__" else k)
            for k in self._scan_results]
        self._filter_batch.blockSignals(True)
        self._filter_batch.clear()
        self._filter_batch.addItems(all_batches)
        self._filter_batch.blockSignals(False)
        self._apply_filters()

    def _apply_filters(self):
        batch_val  = self._filter_batch.currentText()
        type_val   = self._filter_type.currentText()
        conf_val   = self._filter_conf.currentText()
        search_val = self._search_edit.text()

        batch = "" if batch_val == "All batches" else batch_val
        ptype = "" if type_val  == "All types"   else type_val
        conf  = ""
        if conf_val == "High confidence": conf = "high"
        elif conf_val == "Low confidence": conf = "low"

        self._hit_proxy.set_filters(batch=batch, ptype=ptype,
                                    conf=conf, search=search_val)

        total   = self._hit_model.rowCount()
        visible = self._hit_proxy.rowCount()
        skipped = sum(1 for i in range(total)
                      if self._hit_model.hit_at(i)[2].skipped)
        self._preview_status.setText(
            f"Showing {visible} of {total} items  ·  "
            f"{skipped} skipped  ·  Double-click a row to edit")

    def _on_table_double_click(self, proxy_index):
        source_index = self._hit_proxy.mapToSource(proxy_index)
        row = source_index.row()
        batch_name, pdf_path, hit = self._hit_model.hit_at(row)
        registry, file_hits = self._scan_results[batch_name]
        dlg = EditHitDialog(hit, registry, file_hits, batch_name, parent=self)
        if dlg.exec():
            self._persist_overrides(batch_name)
            self._hit_model.refresh_row(row)
            self._apply_filters()

    def _add_manual_entry(self):
        orig   = self._add_orig.text().strip()
        pseudo = self._add_pseudo.text().strip()
        ptype  = self._add_type.currentText()
        if not orig:
            QMessageBox.warning(self, "Missing", "Enter the original text to replace.")
            return
        if not pseudo:
            QMessageBox.warning(self, "Missing", "Enter the replacement text.")
            return
        for batch_name, (registry, file_hits) in self._scan_results.items():
            registry.apply_override(ptype, orig, pseudo)
            for pdf_path, hits in file_hits.items():
                synthetic = PIIHit(
                    start=0, end=0, pii_type=ptype, original=orig,
                    pseudonym=pseudo, file=os.path.basename(pdf_path),
                    page=0, confidence="high")
                synthetic._is_manual = True
                hits.append(synthetic)
            self._persist_overrides(batch_name)
        self._add_orig.clear()
        self._add_pseudo.clear()
        self._refresh_preview()

    def _persist_overrides(self, batch_name: str):
        if not self._save_overrides:
            return
        registry, file_hits = self._scan_results[batch_name]
        rows = []
        seen: set[tuple] = set()
        for hits_list in file_hits.values():
            for h in hits_list:
                key = (h.pii_type, h.original)
                if key not in seen:
                    seen.add(key)
                    rows.append({"type": h.pii_type, "original": h.original,
                                 "pseudonym": h.pseudonym, "skipped": h.skipped})
        Path(self._output_folder).mkdir(parents=True, exist_ok=True)
        save_overrides(rows, self._overrides_path(batch_name))

    def _confirm_and_process(self):
        total   = self._hit_model.rowCount()
        skipped = sum(1 for i in range(total)
                      if self._hit_model.hit_at(i)[2].skipped)
        active  = total - skipped
        reply = QMessageBox.question(
            self, "Confirm",
            f"{active} items will be pseudonymized, {skipped} skipped.\n\n"
            "Proceed to write redacted PDFs?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._show_step(5)

    # ──────────────────────────────────────────
    #  STEP 5 — Process / Write
    # ──────────────────────────────────────────

    def _build_step5(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)

        layout.addWidget(_label("Writing Redacted PDFs…", FONT_SUB))
        self._write_status = _label("Starting…", FONT_BODY, ACCENT2)
        layout.addWidget(self._write_status)

        self._write_progress = QProgressBar()
        self._write_progress.setRange(0, 100)
        self._write_progress.setValue(0)
        self._write_progress.setTextVisible(False)
        self._write_progress.setFixedHeight(10)
        self._write_progress.setStyleSheet(f"""
            QProgressBar {{ background: {PANEL_BG}; border-radius: 5px; border: none; }}
            QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
        """)
        layout.addWidget(self._write_progress)

        self._write_log = LogView()
        layout.addWidget(self._write_log, stretch=1)

        self._write_cancel_btn = QPushButton("Cancel")
        self._write_cancel_btn.setStyleSheet(secondary_button_style())
        self._write_cancel_btn.setFixedWidth(90)
        self._write_cancel_btn.clicked.connect(self._cancel_write)
        cancel_row = QHBoxLayout()
        cancel_row.addStretch()
        cancel_row.addWidget(self._write_cancel_btn)
        layout.addLayout(cancel_row)
        return page

    def _cancel_write(self):
        if self._write_worker:
            self._write_worker.cancel()
            self._write_cancel_btn.setEnabled(False)
            self._write_cancel_btn.setText("Cancelling…")
            self._write_log.append_line(
                "  ⚠  Cancellation requested — finishing current file…", "warn")

    def _start_write(self):
        self._btn_next.setEnabled(False)
        self._btn_next.setText("Writing…")
        self._btn_back.setEnabled(False)
        self._write_log.clear()
        self._write_progress.setValue(0)
        self._write_status.setText("Starting…")
        self._write_cancel_btn.setEnabled(True)
        self._write_cancel_btn.setText("Cancel")
        self._summary_data = []

        worker = WriteWorker(self._scan_results, self._output_folder, self._export_map)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_write_progress)
        worker.log_message.connect(self._write_log.append_line)
        worker.batch_summary.connect(self._on_batch_summary)
        worker.finished.connect(thread.quit)
        worker.finished.connect(self._on_write_finished)
        worker.error.connect(self._on_write_error)
        thread.finished.connect(thread.deleteLater)
        self._write_worker = worker
        thread.start()

    @Slot(float, str)
    def _on_write_progress(self, pct: float, status: str):
        self._write_progress.setValue(int(pct))
        self._write_status.setText(status)

    @Slot(str, int, int)
    def _on_batch_summary(self, batch_name: str, file_count: int, replaced: int):
        self._summary_data.append((batch_name, file_count, replaced))

    @Slot()
    def _on_write_finished(self):
        self._write_progress.setValue(100)
        self._write_cancel_btn.setEnabled(False)
        self._write_cancel_btn.setText("Cancel")
        self._btn_back.setEnabled(True)
        self._btn_next.setEnabled(True)
        self._btn_next.setText("View Summary →")
        self._rewire_next(lambda: self._show_step(6))
        self._populate_summary()

    @Slot(str)
    def _on_write_error(self, msg: str):
        self._write_log.append_line(f"FATAL: {msg}", "err")
        QMessageBox.critical(self, "Write Error", msg[:500])

    # ──────────────────────────────────────────
    #  STEP 6 — Done
    # ──────────────────────────────────────────

    def _build_step6(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet(f"background-color: {DARK_BG};")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(10)

        self._done_title = _label("✅  Complete", FONT_HEAD, ACCENT2)
        outer.addWidget(self._done_title)
        self._done_output_lbl = _label("", FONT_MONO, TEXT_DIM)
        self._done_output_lbl.setWordWrap(True)
        outer.addWidget(self._done_output_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea {{ border: none; background: {DARK_BG}; }}")
        self._summary_widget = QWidget()
        self._summary_widget.setStyleSheet(f"background-color: {DARK_BG};")
        self._summary_layout = QVBoxLayout(self._summary_widget)
        self._summary_layout.setContentsMargins(0, 0, 0, 0)
        self._summary_layout.setSpacing(6)
        self._summary_layout.addStretch()
        scroll.setWidget(self._summary_widget)
        outer.addWidget(scroll, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        open_btn = QPushButton("Open Output Folder")
        open_btn.setStyleSheet(primary_button_style())
        open_btn.clicked.connect(self._open_output_folder)
        btn_row.addWidget(open_btn)
        restart_btn = QPushButton("Start Over")
        restart_btn.setStyleSheet(secondary_button_style())
        restart_btn.clicked.connect(self._start_over)
        btn_row.addWidget(restart_btn)
        btn_row.addStretch()
        outer.addLayout(btn_row)
        return page

    def _open_output_folder(self):
        if self._output_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._output_folder))

    def _start_over(self):
        self._scan_done    = False
        self._scan_results = {}
        self._summary_data = []
        self._show_step(0)

    def _populate_summary(self):
        self._done_output_lbl.setText(f"Output: {self._output_folder}")
        layout = self._summary_layout
        while layout.count() > 1:
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for batch_name, fc, replaced in (self._summary_data or []):
            card = Card()
            row  = QHBoxLayout()
            row.addWidget(_label(f"📁  {batch_name}"))
            row.addStretch()
            row.addWidget(_label(
                f"{fc} file{'s' if fc != 1 else ''} · {replaced} items replaced",
                FONT_SMALL, ACCENT2))
            card.layout().addLayout(row)
            layout.insertWidget(layout.count() - 1, card)

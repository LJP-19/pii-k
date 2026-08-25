"""
ui/hit_model.py
===============
QAbstractTableModel wrapping the flat list of (batch_name, pdf_path, PIIHit)
tuples for display in the review table (Step 5).

Using model/view architecture:
  - The table can be sorted and filtered without copying data.
  - PIIHit objects are the source of truth; the model only presents them.
  - Edits happen in-place on PIIHit objects; dataChanged signals refresh rows.

All Qt enums use fully-qualified PySide6 6.x forms.
"""

import os
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, Qt, QSortFilterProxyModel,
)
from PySide6.QtGui import QColor, QFont

from engine.detector import PIIHit
from ui.theme import (
    ACCENT2, DANGER, TEXT_DIM, TEXT_LIGHT, WARN, TYPE_COLORS, FONT_MONO,
)


# Column indices
COL_BATCH  = 0
COL_FILE   = 1
COL_PAGE   = 2
COL_TYPE   = 3
COL_ORIG   = 4
COL_PSEUDO = 5
COL_CONF   = 6
COL_SKIP   = 7

HEADERS    = ["Batch", "File", "Pg", "Type", "Original", "Pseudonym", "Conf", "Skip?"]
COL_WIDTHS = [120, 150, 35, 75, 180, 180, 55, 50]

_DR  = Qt.ItemDataRole.DisplayRole
_FR  = Qt.ItemDataRole.ForegroundRole
_FNR = Qt.ItemDataRole.FontRole
_UR  = Qt.ItemDataRole.UserRole


class HitTableModel(QAbstractTableModel):
    """
    Flat table model for all PII hits across all batches.

    Source data: list of (batch_name: str, pdf_path: str, hit: PIIHit)
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[tuple[str, str, PIIHit]] = []

    def load(self, rows: list[tuple[str, str, PIIHit]]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = _DR) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == _DR:
            return HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = _DR) -> Any:
        if not index.isValid():
            return None
        batch_name, pdf_path, hit = self._rows[index.row()]
        col = index.column()

        if role == _DR:
            display_batch = "Root" if batch_name == "__root__" else batch_name
            mapping = {
                COL_BATCH : display_batch,
                COL_FILE  : os.path.basename(pdf_path),
                COL_PAGE  : str(hit.page),
                COL_TYPE  : hit.pii_type,
                COL_ORIG  : hit.original[:70],
                COL_PSEUDO: hit.pseudonym[:70],
                COL_CONF  : "⚠ low" if hit.confidence == "low" else "✓",
                COL_SKIP  : "SKIP" if hit.skipped else "",
            }
            return mapping.get(col, "")

        if role == _FR:
            if hit.skipped:
                return QColor(TEXT_DIM)
            if col == COL_TYPE:
                return QColor(TYPE_COLORS.get(hit.pii_type, TEXT_LIGHT))
            if col == COL_CONF and hit.confidence == "low":
                return QColor(WARN)
            return QColor(TEXT_LIGHT)

        if role == _FNR:
            if col in (COL_ORIG, COL_PSEUDO):
                return FONT_MONO()
            return None

        if role == _UR:
            return (batch_name, pdf_path, hit)

        return None

    def hit_at(self, row: int) -> tuple[str, str, PIIHit]:
        return self._rows[row]

    def refresh_row(self, row: int) -> None:
        self.dataChanged.emit(
            self.index(row, 0), self.index(row, COL_SKIP)
        )


class HitFilterProxy(QSortFilterProxyModel):
    """
    Proxy that filters HitTableModel by batch, type,
    confidence, and a free-text search string.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._batch  = ""
        self._type   = ""
        self._conf   = ""
        self._search = ""

    def set_filters(
        self,
        batch:  str = "",
        ptype:  str = "",
        conf:   str = "",
        search: str = "",
    ) -> None:
        self._batch  = batch
        self._type   = ptype
        self._conf   = conf
        self._search = search.lower().strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model: HitTableModel = self.sourceModel()
        batch_name, pdf_path, hit = model.hit_at(source_row)
        display_batch = "Root folder" if batch_name == "__root__" else batch_name

        if self._batch and self._batch != display_batch:
            return False
        if self._type and hit.pii_type != self._type:
            return False
        if self._conf == "high" and hit.confidence != "high":
            return False
        if self._conf == "low" and hit.confidence != "low":
            return False
        if self._search:
            haystack = (hit.original + " " + hit.pseudonym).lower()
            if self._search not in haystack:
                return False
        return True

"""
launcher/app.py
===============
Application entry point.

CRITICAL IMPORT ORDER
---------------------
QApplication must be constructed before any Qt GUI class is instantiated,
including QFont and QFontDatabase.  Therefore:

  - Only PySide6.QtWidgets/QtCore/QtGui classes needed to BUILD the
    QApplication itself are imported at module level.
  - Everything from ui.* is imported INSIDE run(), after QApplication
    exists.  This is the only way to guarantee QFontDatabase is available
    when theme.py creates its font constants.
"""

import sys

from PySide6.QtCore    import Qt
from PySide6.QtWidgets import QApplication, QSplashScreen, QMessageBox
from PySide6.QtGui     import QPixmap, QColor, QPainter, QFont

# Non-Qt imports are safe at module level
from services.logging  import configure_logging, get_logger
from services.updater  import check_for_updates, get_version
from services.settings import get_spacy_model
from engine.models     import load_spacy

# ── NO ui.* imports here ──────────────────────────────────────────────────
# All ui imports happen inside run(), after QApplication is created.


def _make_splash() -> QSplashScreen:
    """Build splash screen. Must be called after QApplication exists."""
    from ui.theme import DARK_BG, ACCENT, ACCENT2, TEXT_LIGHT, FONT_HEAD, FONT_BODY, FONT_MONO

    w, h = 500, 220
    px = QPixmap(w, h)
    px.fill(QColor(DARK_BG))

    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(0, 0, w, 5, QColor(ACCENT))

    name_font = QFont(FONT_HEAD())
    name_font.setPointSize(22)
    painter.setFont(name_font)
    painter.setPen(QColor(TEXT_LIGHT))
    painter.drawText(0, 50, w, 50, Qt.AlignmentFlag.AlignCenter, "⚿  PII Redactor")

    painter.setFont(FONT_BODY())
    painter.setPen(QColor(ACCENT2))
    painter.drawText(0, 95, w, 30, Qt.AlignmentFlag.AlignCenter,
                     "100% local · zero transmission")

    ver_font = QFont(FONT_MONO())
    ver_font.setPointSize(9)
    painter.setFont(ver_font)
    painter.setPen(QColor("#5A6080"))
    painter.drawText(0, 185, w - 12, 20,
                     Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                     f"v{get_version()}")

    painter.end()
    return QSplashScreen(px, Qt.WindowType.WindowStaysOnTopHint)


def run() -> int:
    configure_logging()
    log = get_logger("launcher")
    log.info("PII Redactor v%s starting", get_version())

    # ── Step 1: QApplication first — nothing Qt-GUI before this line ──────
    app = QApplication(sys.argv)
    app.setApplicationName("PII Redactor")
    app.setApplicationVersion(get_version())
    app.setOrganizationName("PIIRedactor")

    # ── Step 2: UI imports — now safe because QApplication exists ─────────
    # theme.py executes QFontDatabase.families() at module level to build
    # font constants; that requires QGuiApplication to already exist.
    from ui.theme       import apply_dark_palette, ACCENT2
    from ui.main_window import MainWindow

    apply_dark_palette(app)

    # ── Step 3: Splash ────────────────────────────────────────────────────
    splash = _make_splash()
    splash.show()
    splash.showMessage(
        "Loading NLP model…",
        Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
        QColor(ACCENT2),
    )
    app.processEvents()

    # ── Step 4: Load spaCy ────────────────────────────────────────────────
    try:
        load_spacy(get_spacy_model())
    except Exception as exc:
        log.error("Failed to load spaCy model: %s", exc)
        splash.hide()
        QMessageBox.critical(
            None, "Startup Error",
            f"Could not load the NLP model '{get_spacy_model()}'.\n\n"
            f"Details: {exc}\n\n"
            "The bundled installation may be corrupt.  Please reinstall.",
        )
        return 1

    # ── Step 5: Update check, main window ─────────────────────────────────
    check_for_updates(silent=True)

    window = MainWindow()
    window.show()
    splash.finish(window)

    log.info("Main window open")
    result = app.exec()
    log.info("PII Redactor exiting (code %d)", result)
    return result


if __name__ == "__main__":
    sys.exit(run())

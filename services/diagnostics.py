"""
services/diagnostics.py
========================
Collects system information, application version, and recent log entries
into a plain-text diagnostic report that a non-technical user can copy
and paste into an email or support ticket.

IMPORTANT: This module must NEVER include PDF content, extracted text,
detected entity values, or any other PII from processed documents.
It only reports on the application environment and error logs.
"""

import os
import platform
import sys
from datetime import datetime
from pathlib import Path

from services.logging import _resolve_log_dir
from services.updater import get_version


def collect() -> str:
    """
    Build and return the full diagnostic report as a plain string.
    Safe to display to the user and send via email.
    """
    lines: list[str] = []

    def section(title: str):
        lines.append("")
        lines.append(f"── {title} {'─' * (50 - len(title))}")

    # ── Header ────────────────────────────────────────────────────────────
    lines.append("╔══════════════════════════════════════════════════════╗")
    lines.append("║         PII Redactor — Diagnostic Report             ║")
    lines.append("╚══════════════════════════════════════════════════════╝")
    lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # ── Application ───────────────────────────────────────────────────────
    section("Application")
    lines.append(f"Version:   {get_version()}")
    lines.append(f"Frozen:    {'Yes (installed app)' if getattr(sys, 'frozen', False) else 'No (running from source)'}")

    # ── Platform ──────────────────────────────────────────────────────────
    section("Platform")
    lines.append(f"OS:        {platform.system()} {platform.release()}")
    lines.append(f"Version:   {platform.version()}")
    lines.append(f"Machine:   {platform.machine()}")
    lines.append(f"Python:    {sys.version.split()[0]}")

    # ChromeOS / Crostini detection
    if platform.system() == "Linux":
        cros_markers = [
            "/dev/.cros_milestone",
            "/etc/chrome_dev.conf",
            "/run/cros_containers",
        ]
        is_crostini = any(Path(p).exists() for p in cros_markers)
        if is_crostini:
            lines.append("Container: ChromeOS Linux (Crostini)")
        else:
            # Try to read /etc/os-release
            try:
                os_release = Path("/etc/os-release").read_text()
                for line in os_release.splitlines():
                    if line.startswith(("PRETTY_NAME", "VERSION_ID")):
                        lines.append(f"Distro:    {line.split('=', 1)[1].strip('\"')}")
            except Exception:
                pass

    # ── Dependencies ──────────────────────────────────────────────────────
    section("Key Dependencies")

    dep_checks = [
        ("PySide6",     "PySide6",         "__version__"),
        ("PyMuPDF",     "fitz",            "__version__"),
        ("spaCy",       "spacy",           "__version__"),
        ("Faker",       "faker",           "VERSION"),
        ("pytesseract", "pytesseract",     "__version__"),
        ("Pillow",      "PIL",             "__version__"),
        ("usaddress",   "usaddress",       "__version__"),
    ]

    for display, module, attr in dep_checks:
        try:
            mod = __import__(module)
            ver = getattr(mod, attr, "unknown")
            lines.append(f"{display:<14} {ver}")
        except ImportError:
            lines.append(f"{display:<14} NOT INSTALLED")

    # spaCy model
    try:
        import spacy
        import spacy.util
        model_path = spacy.util.get_package_path("en_core_web_lg")
        lines.append(f"{'spaCy model':<14} en_core_web_lg (found)")
    except Exception:
        lines.append(f"{'spaCy model':<14} en_core_web_lg NOT FOUND")

    # Tesseract binary
    try:
        import pytesseract
        tess_ver = pytesseract.get_tesseract_version()
        lines.append(f"{'Tesseract':<14} {tess_ver}")
    except Exception as e:
        lines.append(f"{'Tesseract':<14} NOT FOUND ({e})")

    # ── Environment ───────────────────────────────────────────────────────
    section("Environment")
    for env_var in ["QT_QPA_PLATFORM", "QT_QPA_PLATFORMTHEME",
                    "DISPLAY", "WAYLAND_DISPLAY",
                    "TESSERACT_CMD", "TESSDATA_PREFIX",
                    "PII_REDACTOR_LOG_DIR"]:
        val = os.environ.get(env_var, "(not set)")
        lines.append(f"{env_var:<28} {val}")

    # ── Recent log entries ────────────────────────────────────────────────
    section("Recent Log (last 60 lines)")
    log_dir  = _resolve_log_dir()
    log_file = log_dir / "pii_redactor.log"

    if log_file.exists():
        try:
            all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            recent    = all_lines[-60:]
            lines.extend(recent)
            if len(all_lines) > 60:
                lines.insert(
                    lines.index("") + 1 if "" in lines else len(lines),
                    f"  (showing last 60 of {len(all_lines)} log lines)"
                )
        except Exception as e:
            lines.append(f"  Could not read log file: {e}")
    else:
        lines.append(f"  Log file not found: {log_file}")

    # ── Footer ────────────────────────────────────────────────────────────
    lines.append("")
    lines.append("─" * 54)
    lines.append("End of diagnostic report.")
    lines.append("Note: this report contains no client data or PII.")

    return "\n".join(lines)

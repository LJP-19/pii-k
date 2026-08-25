"""
services/logging.py
===================
Structured application logging.

Design constraints:
  - Log files must NEVER contain raw PII values (names, SSNs, etc.).
  - Counts and file-level events (filename, page count, hit count) are safe.
  - Log location adapts to both development and bundled-app environments.
  - The logger namespace is "pii_redactor" — callers use child loggers:

        import logging
        log = logging.getLogger("pii_redactor.engine")

Initialise once at startup via configure_logging().
"""

import logging
import logging.handlers
import os
import sys
from pathlib import Path


def _resolve_log_dir() -> Path:
    """
    Return the appropriate log directory for the current environment.

    Priority:
      1. PII_REDACTOR_LOG_DIR env var (set by the PyInstaller runtime hook).
      2. Platform-conventional user data location.
      3. Fallback: logs/ next to the project root.
    """
    env_override = os.environ.get("PII_REDACTOR_LOG_DIR", "")
    if env_override:
        return Path(env_override)

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "PIIRedactor"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA", str(Path.home()))
        return Path(appdata) / "PIIRedactor" / "Logs"
    else:
        return Path.home() / ".local" / "share" / "PIIRedactor" / "logs"


# Maximum log file size (5 MB) before rotation; keep 3 backups.
_MAX_BYTES    = 5 * 1024 * 1024
_BACKUP_COUNT = 3
_FMT          = "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s"
_DATE_FMT     = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: int = logging.INFO) -> None:
    """
    Set up the root 'pii_redactor' logger with a rotating file handler
    and an optional stderr handler (development mode only).
    """
    log_dir  = _resolve_log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "pii_redactor.log"

    formatter    = logging.Formatter(_FMT, datefmt=_DATE_FMT)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger("pii_redactor")
    root.setLevel(level)
    root.addHandler(file_handler)

    # In development (not frozen by PyInstaller) also log to stderr.
    if not getattr(sys, "frozen", False):
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setFormatter(formatter)
        root.addHandler(stderr_handler)


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the 'pii_redactor' namespace."""
    return logging.getLogger(f"pii_redactor.{name}")

"""
services/jobs.py
================
Background workers for the two long-running phases:

  ScanWorker   — runs scan_pdf_for_pii() across a batch in a QThread,
                 emitting progress and result signals.

  WriteWorker  — runs process_pdf() across a batch, emitting progress
                 and per-file completion signals.

Both workers inherit QObject (not QRunnable) so they can own signals.
They are moved onto a QThread by the UI:

    thread = QThread()
    worker = ScanWorker(...)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    thread.start()

Signal payloads use only plain Python types so they cross the thread
boundary safely without custom metatype registration.
"""

import os
import pathlib
import traceback

from PySide6.QtCore import QObject, Signal

from engine import (
    EntityRegistry, PIIHit,
    scan_pdf, redact_pdf,
    export_entity_map, pseudonymize_filename,
)
from services.logging import get_logger

log = get_logger("jobs")


# ─────────────────────────────────────────────
#  SCAN WORKER
# ─────────────────────────────────────────────

class ScanWorker(QObject):
    """
    Scans a dict of {batch_name: [pdf_paths]} for PII.

    Emits:
      progress(pct: float, status: str)   — 0.0–100.0, human-readable status
      log_message(msg: str, level: str)   — "ok" | "info" | "err"
      batch_done(batch_name, registry, file_hits)
      finished()
      error(msg: str)
    """
    progress    = Signal(float, str)
    log_message = Signal(str, str)
    batch_done  = Signal(str, object, object)   # batch_name, registry, file_hits dict
    finished    = Signal()
    error       = Signal(str)

    def __init__(
        self,
        selected: dict[str, list[str]],
        output_folder: str,
        saved_overrides_loader,   # callable(batch_name) -> list[dict]
        parent=None,
    ):
        super().__init__(parent)
        self._selected = selected
        self._output_folder = output_folder
        self._load_overrides = saved_overrides_loader
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            self._run()
        except Exception:
            msg = traceback.format_exc()
            log.error("ScanWorker unhandled exception:\n%s", msg)
            self.error.emit(msg)
        finally:
            self.finished.emit()

    def _run(self):
        total = sum(len(v) for v in self._selected.values())
        done  = 0

        for batch_name, paths in self._selected.items():
            if self._cancelled:
                break

            display = "Root folder" if batch_name == "__root__" else batch_name
            self.log_message.emit(f"\n── Batch: {display} ──", "info")
            registry = EntityRegistry()
            file_hits: dict[str, list[PIIHit]] = {}

            for pdf_path in paths:
                if self._cancelled:
                    break

                fname = os.path.basename(pdf_path)
                self.log_message.emit(f"  Scanning: {fname}", "info")

                def cb(status: str, _d=done, _t=total):
                    pct = (_d / max(_t, 1)) * 100
                    self.progress.emit(pct, status)

                try:
                    hits = scan_pdf(pdf_path, registry, progress_cb=cb)
                    file_hits[pdf_path] = hits
                    self.log_message.emit(
                        f"    ✓  {len(hits)} PII items found", "ok"
                    )
                    log.info("Scan: %s — %d items", fname, len(hits))
                except Exception as e:
                    msg = f"    ✗  ERROR: {e}"
                    self.log_message.emit(msg, "err")
                    log.error("Scan error on %s: %s", fname, e)
                    file_hits[pdf_path] = []

                done += 1
                self.progress.emit(done / max(total, 1) * 100, fname)

            # Emit batch result before loading overrides so the UI can
            # build the registry reference, then the caller applies overrides.
            self.batch_done.emit(batch_name, registry, file_hits)

        if not self._cancelled:
            self.log_message.emit(
                "\n✅  Scan complete — review detections.", "ok"
            )


# ─────────────────────────────────────────────
#  WRITE WORKER
# ─────────────────────────────────────────────

class WriteWorker(QObject):
    """
    Writes redacted PDFs for a set of batches.

    Emits:
      progress(pct: float, status: str)
      log_message(msg: str, level: str)
      file_done(batch_name: str, in_path: str, out_path: str, count: int)
      batch_summary(batch_name: str, file_count: int, replaced_count: int)
      finished()
      error(msg: str)
    """
    progress      = Signal(float, str)
    log_message   = Signal(str, str)
    file_done     = Signal(str, str, str, int)
    batch_summary = Signal(str, int, int)
    finished      = Signal()
    error         = Signal(str)

    def __init__(
        self,
        scan_results: dict,   # {batch_name: (registry, file_hits)}
        output_folder: str,
        export_map: bool,
        parent=None,
    ):
        super().__init__(parent)
        self._scan_results   = scan_results
        self._output_folder  = output_folder
        self._export_map     = export_map
        self._cancelled      = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            self._run()
        except Exception:
            msg = traceback.format_exc()
            log.error("WriteWorker unhandled exception:\n%s", msg)
            self.error.emit(msg)
        finally:
            self.finished.emit()

    def _run(self):
        out_root = pathlib.Path(self._output_folder)
        out_root.mkdir(parents=True, exist_ok=True)

        total = sum(len(fh) for _, (_, fh) in self._scan_results.items())
        done  = 0

        for batch_name, (registry, file_hits) in self._scan_results.items():
            if self._cancelled:
                break

            display   = "Root folder" if batch_name == "__root__" else batch_name
            batch_out = out_root / (batch_name if batch_name != "__root__" else "root")
            batch_out.mkdir(parents=True, exist_ok=True)
            batch_replaced = 0

            self.log_message.emit(f"\n── Batch: {display} ──", "info")

            for pdf_path, hits in file_hits.items():
                if self._cancelled:
                    break

                fname     = os.path.basename(pdf_path)
                out_fname = pseudonymize_filename(fname, registry)
                out_pdf   = str(batch_out / out_fname)

                label = (f"  Writing: {fname}  →  {out_fname}"
                         if out_fname != fname
                         else f"  Writing: {fname}")
                self.log_message.emit(label, "info")

                def cb(status: str, _d=done, _t=total):
                    pct = (_d / max(_t, 1)) * 100
                    self.progress.emit(pct, status)

                file_specific = [
                    h for h in hits if not getattr(h, '_is_manual', False)
                ]
                try:
                    n = redact_pdf(pdf_path, out_pdf, file_specific, registry,
                                   progress_cb=cb)
                    batch_replaced += n
                    self.log_message.emit(f"    ✓  {n} items replaced", "ok")
                    self.file_done.emit(batch_name, pdf_path, out_pdf, n)
                    log.info("Write: %s → %s  (%d replaced)", fname, out_fname, n)
                except Exception as e:
                    self.log_message.emit(f"    ✗  ERROR: {e}", "err")
                    log.error("Write error on %s: %s", fname, e)

                done += 1
                self.progress.emit(done / max(total, 1) * 100, fname)

            if self._export_map:
                try:
                    mp = export_entity_map(registry, str(batch_out), batch_name)
                    self.log_message.emit(
                        f"  📄 Entity map: {os.path.basename(mp)}", "ok"
                    )
                except Exception as e:
                    log.error("Entity map export failed: %s", e)

            self.batch_summary.emit(display, len(file_hits), batch_replaced)

        if not self._cancelled:
            self.log_message.emit("\n✅  All done!", "ok")

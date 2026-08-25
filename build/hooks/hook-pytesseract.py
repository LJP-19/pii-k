"""
build/hooks/hook-pytesseract.py
================================
Ensure pytesseract and its data files are included in the bundle.
The actual binary path is patched at runtime by build/runtime_hook.py.
"""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("pytesseract")
hiddenimports = ["pytesseract", "pytesseract.pytesseract"]

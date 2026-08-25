"""
build/hooks/hook-usaddress.py
==============================
usaddress ships a pre-trained CRF model as a data file.
Without this hook, the bundled app raises FileNotFoundError on first use.
"""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("usaddress")
hiddenimports = ["usaddress", "pycrfsuite"]

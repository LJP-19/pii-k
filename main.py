#!/usr/bin/env python3
"""
PII Redactor — entry point
==========================
Run from the project root:

    python main.py

Or after packaging:

    ./PII_Redactor.app         (macOS)
    PII_Redactor.exe           (Windows)
"""

import sys
import os

# Ensure the project root is on sys.path when run as a script
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from launcher.app import run

if __name__ == "__main__":
    sys.exit(run())

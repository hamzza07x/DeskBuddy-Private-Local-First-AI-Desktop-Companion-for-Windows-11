#!/usr/bin/env python3
"""Convenience launcher: ``python run_deskbuddy.py`` (see ``app/main.py`` for options)."""

from __future__ import annotations

import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())

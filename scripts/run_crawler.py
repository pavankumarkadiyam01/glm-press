#!/usr/bin/env python3
"""Thin wrapper for schedulers/cron: python scripts/run_crawler.py [args...]

Equivalent to `python -m crawler.cli crawl` (pass extra CLI args through)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crawler.cli import main

if __name__ == "__main__":
    argv = sys.argv[1:] or ["crawl"]
    raise SystemExit(main(argv))

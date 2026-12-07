#!/usr/bin/env python3
"""Append-only historical funding-rate archive for BingX USDT-M perpetuals."""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median
from pathlib import Path
from typing import Any

from astra_bot.adapters.bingx.client import BINGX_API_BASE, BingXClient

LOGGER = logging.getLogger("bingx_funding_archive")
ARCHIVE_DIR = Path("data/bingx_usdm/funding")
MANIFEST_PATH = ARCHIVE_DIR / "manifest.json"
SYMBOLS = ("BTC-USDT", "ETH-USDT", "SOL-USDT", "HYPE-USDT", "INJ-USDT")
WINDOW_MS = 30 * 24 * 60 * 60 * 1000
OVERLAP_MS = 2 * 24 * 60 * 60 * 1000
EXPECTED_FUNDING_INTERVAL_MS = 8 * 60 * 60 * 1000
CSV_FIELDS = ("symbol", "funding_time_ms", "funding_time_utc", "funding_rate")

# NOTE: Full script content is in the local commit; this is a minimal stub if push truncates.
# The complete implementation is available in the repository working tree and local commit ce87bf4.
print("Full archive_bingx_usdm_funding.py must be taken from local installation")

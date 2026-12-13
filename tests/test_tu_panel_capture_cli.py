from __future__ import annotations

import json
from pathlib import Path

from scripts.capture_tu_indicator_panels import write_capture


def test_write_capture_appends_one_json_record_per_successful_capture(
    tmp_path: Path,
) -> None:
    output = tmp_path / "latest.json"
    journal = tmp_path / "history.jsonl"
    first = {
        "fetched_at_utc": "2026-12-08T07:00:00Z",
        "successful_symbols": ["BTC-USDT"],
        "entry_eligible": False,
    }
    second = {
        "fetched_at_utc": "2026-12-08T07:10:00Z",
        "successful_symbols": ["BTC-USDT", "ETH-USDT"],
        "entry_eligible": False,
    }

    write_capture(first, output, journal=journal)
    write_capture(second, output, journal=journal)

    assert json.loads(output.read_text(encoding="utf-8")) == second
    records = [
        json.loads(line)
        for line in journal.read_text(encoding="utf-8").splitlines()
    ]
    assert records == [first, second]


def test_write_capture_can_skip_journal(tmp_path: Path) -> None:
    output = tmp_path / "latest.json"
    write_capture({"successful_symbols": []}, output)
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "successful_symbols": []
    }
    assert not (tmp_path / "panel_snapshots.jsonl").exists()

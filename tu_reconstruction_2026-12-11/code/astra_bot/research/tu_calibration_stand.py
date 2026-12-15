"""Manual TU snapshot calibration stand (research-only).

Compares ASTRA's BingX-candle reconstruction with panels the owner typed by
hand from the Traders Union technical-analysis interface. There is no network
access, no automated collection from the TU site, and no trading effect here:
a snapshot is evidence for calibration only, never an entry signal.

TU candle-close time is frequently unknown in a manual capture. The stand
never fabricates it: when the capture does not state
``last_closed_candle_time_utc``, synchronization stays explicitly
unconfirmed in the report.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from astra_bot.research.tu_indicator_reconstruction import (
    MA_PERIODS,
    TU_TECHNICAL_PANEL_ORDER,
    _canonical_asset,
    _utc_iso_timestamp,
    compare_tu_panel_snapshot,
)

MA_ROW_NAMES = tuple(
    f"{prefix}{period}" for period in MA_PERIODS for prefix in ("SMA", "EMA")
)
TECHNICAL_ROW_NAMES = TU_TECHNICAL_PANEL_ORDER
ALLOWED_OBSERVED_STATUSES = ("Buy", "Sell", "Neutral")
OPTIONAL_OBSERVED_STATUSES = ("Unverified", "InsufficientData")
SNAPSHOT_META_FIELDS = (
    "symbol",
    "timeframe",
    "observed_time_utc",
    "last_closed_candle_time_utc",
    "source",
    "price",
    "manual_entry",
)
CSV_COLUMNS = (*SNAPSHOT_META_FIELDS, "group", "name", "value", "status")
VALID_GROUPS = {"moving_averages": MA_ROW_NAMES, "technical_indicators": TECHNICAL_ROW_NAMES}

#: Alignment verdicts, from strongest to weakest.
ALIGNMENT_ANCHORED = "tu_close_time_anchored"
ALIGNMENT_UNCONFIRMED_OBSERVED_TIME = "observed_time_anchor_synchronization_unconfirmed"
ALIGNMENT_UNCONFIRMED_NOW = "wall_clock_anchor_synchronization_unconfirmed"


def _fail(message: str) -> ValueError:
    return ValueError(message)


def normalise_observed_status(raw: Any) -> str:
    """Validate one manually observed status against TU's vocabulary."""
    if not isinstance(raw, str):
        raise _fail("observed_status_must_be_string")
    status = raw.strip()
    if not status:
        raise _fail("observed_status_empty")
    canonical = status[0].upper() + status[1:].lower()
    if canonical in ALLOWED_OBSERVED_STATUSES:
        return canonical
    if canonical in OPTIONAL_OBSERVED_STATUSES:
        return canonical
    raise _fail(f"unknown_observed_status:{status}")


def _clean_meta(raw: dict[str, Any]) -> dict[str, Any]:
    symbol = str(raw.get("symbol") or "").strip().upper()
    if not symbol:
        raise _fail("snapshot_symbol_missing")
    timeframe = str(raw.get("timeframe") or "").strip().lower()
    if not timeframe:
        raise _fail("snapshot_timeframe_missing")
    manual_entry = raw.get("manual_entry")
    if isinstance(manual_entry, str):
        lowered = manual_entry.strip().lower()
        if lowered in ("true", "1", "yes"):
            manual_entry = True
        elif lowered in ("false", "0", "no", ""):
            manual_entry = False
        else:
            raise _fail("snapshot_manual_entry_must_be_boolean")
    if not (manual_entry is None or isinstance(manual_entry, bool)):
        raise _fail("snapshot_manual_entry_must_be_boolean")
    price = raw.get("price")
    if price not in (None, ""):
        try:
            price = float(price)
        except (TypeError, ValueError):
            raise _fail("snapshot_price_not_numeric") from None
    else:
        price = None
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "observed_time_utc": _utc_iso_timestamp(raw.get("observed_time_utc")),
        "last_closed_candle_time_utc": _utc_iso_timestamp(
            raw.get("last_closed_candle_time_utc")
        ),
        "source": str(raw.get("source") or "tu_manual_capture").strip() or "tu_manual_capture",
        "price": price,
        "manual_entry": True if manual_entry is None else manual_entry,
    }


def _clean_rows(group: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if group not in VALID_GROUPS:
        raise _fail(f"unknown_snapshot_group:{group}")
    expected_names = VALID_GROUPS[group]
    seen: list[str] = []
    cleaned: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise _fail(f"{group}_row_not_object:{index}")
        name = str(row.get("name") or "").strip()
        if not name:
            raise _fail(f"{group}_row_name_missing:{index}")
        if name not in expected_names:
            raise _fail(f"{group}_unknown_row_name:{name}")
        if name in seen:
            raise _fail(f"{group}_duplicate_row_name:{name}")
        seen.append(name)
        raw_value = row.get("value")
        value = None
        if raw_value not in (None, ""):
            try:
                value = float(raw_value)
            except (TypeError, ValueError):
                raise _fail(f"{group}_value_not_numeric:{name}") from None
        status = normalise_observed_status(row.get("status"))
        cleaned.append({"name": name, "value": value, "status": status})
    missing = [name for name in expected_names if name not in seen]
    if missing:
        raise _fail(f"{group}_rows_missing:{','.join(missing)}")
    return cleaned


def build_observed_panel(
    meta: dict[str, Any],
    moving_averages: list[dict[str, Any]],
    technical_indicators: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the normalized observed-panel payload for comparisons."""
    clean_meta = _clean_meta(meta)
    panel = {
        "source": clean_meta["source"],
        "symbol": clean_meta["symbol"],
        "timeframe": clean_meta["timeframe"],
        "observed_time_utc": clean_meta["observed_time_utc"],
        "last_closed_candle_time_utc": clean_meta["last_closed_candle_time_utc"],
        "price": clean_meta["price"],
        "manual_entry": clean_meta["manual_entry"],
        "alignment_verified": False,
        "moving_averages": _clean_rows("moving_averages", moving_averages),
        "technical_indicators": _clean_rows("technical_indicators", technical_indicators),
    }
    return panel


def load_manual_snapshot_json(path: str | Path) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise _fail("snapshot_json_must_be_object")
    return build_observed_panel(
        payload,
        payload.get("moving_averages") or [],
        payload.get("technical_indicators") or [],
    )


def load_manual_snapshot_csv(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        for column in CSV_COLUMNS:
            if column not in columns:
                raise _fail(f"snapshot_csv_column_missing:{column}")
        rows = list(reader)
    if not rows:
        raise _fail("snapshot_csv_empty")
    meta: dict[str, Any] = {}
    ma_rows: list[dict[str, Any]] = []
    tech_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        meta_row = {field: row[field] for field in SNAPSHOT_META_FIELDS}
        if not meta:
            meta = meta_row
        elif any(
            (meta[field] or "") != (meta_row[field] or "")
            for field in SNAPSHOT_META_FIELDS
            if field != "price"
        ) or (
            meta.get("price") not in (None, "")
            and meta_row.get("price") not in (None, "")
            and float(meta["price"]) != float(meta_row["price"])
        ):
            raise _fail(f"snapshot_csv_meta_mismatch_at_row:{index + 2}")
        entry = {
            "name": row["name"],
            "value": row["value"],
            "status": row["status"],
        }
        group = row["group"].strip()
        if group == "moving_averages":
            ma_rows.append(entry)
        elif group == "technical_indicators":
            tech_rows.append(entry)
        else:
            raise _fail(f"unknown_snapshot_group:{group}")
    return build_observed_panel(meta, ma_rows, tech_rows)


def load_manual_snapshot(path: str | Path) -> dict[str, Any]:
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        return load_manual_snapshot_json(path)
    if suffix == ".csv":
        return load_manual_snapshot_csv(path)
    raise _fail(f"unsupported_snapshot_format:{suffix or 'none'}")


def resolve_alignment(
    analysis_manifest: dict[str, Any], observed_panel: dict[str, Any]
) -> dict[str, Any]:
    """Decide the decision-time anchor without fabricating a TU close time.

    Priority: explicit TU candle-close time > manual capture time > wall
    clock. Anything without the TU close time is reported as an unconfirmed
    synchronization, never as verified alignment.
    """
    observed_close = _utc_iso_timestamp(
        observed_panel.get("last_closed_candle_time_utc")
    )
    observed_time = _utc_iso_timestamp(observed_panel.get("observed_time_utc"))
    analysis_close = _utc_iso_timestamp(
        (analysis_manifest or {}).get("last_closed_candle_time_utc")
    )
    checks: dict[str, Any] = {}
    if observed_close is not None:
        anchor = observed_close
        mode = ALIGNMENT_ANCHORED
        requested = True
        checks["last_closed_candle_time_utc"] = {
            "analysis": analysis_close,
            "observed": observed_close,
            "matched": analysis_close == observed_close,
        }
    elif observed_time is not None:
        anchor = observed_time
        mode = ALIGNMENT_UNCONFIRMED_OBSERVED_TIME
        requested = False
    else:
        anchor = None
        mode = ALIGNMENT_UNCONFIRMED_NOW
        requested = False
    verified = (
        requested
        and mode == ALIGNMENT_ANCHORED
        and checks.get("last_closed_candle_time_utc", {}).get("matched") is True
    )
    return {
        "requested": requested,
        "verified": verified,
        "anchor_mode": mode,
        "decision_anchor_utc": anchor,
        "checks": checks,
        "note": (
            "TU candle-close time was not captured; synchronization is unconfirmed "
            "and numeric agreement cannot prove formula equivalence"
        ) if mode != ALIGNMENT_ANCHORED else "decision anchored to captured TU candle-close time",
    }


def run_calibration(analysis: dict[str, Any], observed_panel: dict[str, Any]) -> dict[str, Any]:
    """Compare one ASTRA analysis with one manual TU capture.

    Wraps the snapshot comparator with alignment resolution. The result never
    changes calibration state and never makes a row entry-eligible.
    """
    comparison = compare_tu_panel_snapshot(analysis, observed_panel)
    alignment = resolve_alignment(analysis.get("manifest") or {}, observed_panel)
    symbol_match = _canonical_asset(analysis.get("symbol")) == _canonical_asset(
        observed_panel.get("symbol")
    )
    timeframe_match = str(analysis.get("timeframe") or "").lower() == str(
        observed_panel.get("timeframe") or ""
    ).lower()
    return {
        **comparison,
        "alignment": alignment,
        "alignment_verified": alignment["verified"],
        "symbol_timeframe_match": symbol_match and timeframe_match,
        "observed_manual_entry": observed_panel.get("manual_entry") is True,
        "calibration_changed": False,
        "entry_eligible": False,
        "warning": (
            "manual_snapshot_comparison_is_evidence_only;"
            "calibration_requires_many_aligned_samples_per_indicator"
        ),
    }

"""Collector: WTI crude oil spot prices from EIA/FRED (series DCOILWTICO).

Fetches daily Cushing, OK WTI spot prices (USD/barrel) from FRED and writes
them to ``data/raw/wti_crude_prices.csv`` using the PetroTwin V2 16-column
crude oil schema. Never fabricates OHLC/volume and preserves valid negative
spot observations (e.g., 2020-04-20 = -36.98 USD/barrel).

Usage::

    python -m petrotwin.collectors.wti
    python -m petrotwin.collectors.wti --backfill --start-date 2018-08-21
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import logging
import os
import re
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

import requests
import yaml

from petrotwin.collectors.locks import file_lock

SERIES_ID = "DCOILWTICO"
SYMBOL = "USOIL"
CURRENCY = "USD"
UNIT = "USD/barrel"
INSTRUMENT_TYPE = "spot_eia_fred"
PROVIDER = "EIA_FRED"
MARKET_TIMEZONE = "America/New_York"
SOURCE_URL = "https://fred.stlouisfed.org/data/DCOILWTICO"
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILWTICO"
FRED_TEXT_URL = "https://fred.stlouisfed.org/data/DCOILWTICO"
REQUEST_TIMEOUT = 30
MISSING_MARKER = "."

WTI_COLUMNS: list[str] = [
    "date",
    "symbol",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "currency",
    "unit",
    "instrument_type",
    "provider",
    "source_url",
    "market_timezone",
    "available_at",
    "retrieved_at",
    "verification_status",
]

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(event: str, **kwargs: object) -> None:
    log.info(json.dumps({"event": event, "ts": _utcnow_iso(), **kwargs}, ensure_ascii=False))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _raw_dir() -> Path:
    override = os.environ.get("PETROTWIN_DATA_DIR")
    if override:
        p = Path(override).expanduser()
        return p if p.is_absolute() else (_repo_root() / p).resolve()
    return _repo_root() / "data" / "raw"


def _csv_path() -> Path:
    return _raw_dir() / "wti_crude_prices.csv"


def _wti_settings() -> dict[str, object]:
    cfg_path = _repo_root() / "configs" / "collectors.yaml"
    try:
        with cfg_path.open(encoding="utf-8") as fh:
            return (yaml.safe_load(fh) or {}).get("wti", {}) or {}
    except (OSError, yaml.YAMLError, AttributeError):
        return {}


def _get_with_retries(url: str) -> requests.Response:
    settings = _wti_settings()
    timeout = max(1.0, float(settings.get("request_timeout_seconds", REQUEST_TIMEOUT)))
    retries = max(0, int(settings.get("retry_count", 2)))
    delay = max(0.0, float(settings.get("retry_delay_seconds", 3.0)))
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt >= retries:
                raise
            _log("fetch_retryable_error", collector="wti", attempt=attempt + 1, error=str(exc))
            time.sleep(delay)
    raise requests.RequestException(f"WTI fetch exhausted retries for {url}")


def parse_fred_csv(
    text: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, str]]:
    """Parse FRED DCOILWTICO CSV/text lines into (date, raw_value) pairs.

    Preserves negative spot prices (e.g. 2020-04-20 = -36.98) and skips
    non-trading missing markers ('.') rather than interpolating them.
    """
    rows: list[dict[str, str]] = []
    pat = re.compile(r"^(\d{4}-\d{2}-\d{2})[\t,](.+)$")
    for line in text.splitlines():
        m = pat.match(line.strip())
        if not m:
            continue
        obs_str, raw_val = m.group(1), m.group(2).strip()
        try:
            obs_date = date.fromisoformat(obs_str)
        except ValueError:
            continue
        if start_date is not None and obs_date < start_date:
            continue
        if end_date is not None and obs_date > end_date:
            continue
        rows.append({"date": obs_str, "raw_value": raw_val})
    return rows


def build_v2_rows(
    raw_rows: Sequence[dict[str, str]],
    *,
    retrieved_at: str,
    symbol: str = SYMBOL,
    source_url: str = SOURCE_URL,
) -> list[dict[str, str]]:
    """Convert raw FRED rows into V2 16-column crude oil CSV rows (never fabricates OHLC/volume)."""
    result: list[dict[str, str]] = []
    for r in raw_rows:
        raw_val = r["raw_value"].strip()
        if raw_val == MISSING_MARKER or raw_val == "":
            # Market closed / EIA holiday marker: record as unverified/blank close without fabricating
            continue
        close_val = str(float(raw_val))
        obs_date = date.fromisoformat(r["date"])
        # EIA publishes daily spot close on the next business day (conservative T+1 UTC availability)
        avail_date = (obs_date + timedelta(days=1)).isoformat() + "T21:00:00Z"
        result.append({
            "date": r["date"],
            "symbol": symbol,
            "open": "",
            "high": "",
            "low": "",
            "close": close_val,
            "volume": "",
            "currency": CURRENCY,
            "unit": UNIT,
            "instrument_type": INSTRUMENT_TYPE,
            "provider": PROVIDER,
            "source_url": source_url,
            "market_timezone": MARKET_TIMEZONE,
            "available_at": avail_date,
            "retrieved_at": retrieved_at,
            "verification_status": "verified",
        })
    return result


def _existing_dates(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return {(r.get("date") or "").strip() for r in csv.DictReader(fh) if (r.get("date") or "").strip()}


def write_rows_idempotently(path: Path, new_rows: Sequence[dict[str, str]]) -> int:
    """Atomically insert missing dates chronologically without overwriting existing verified rows."""
    existing_dates = _existing_dates(path)
    to_insert: list[dict[str, str]] = []
    seen_new: set[str] = set()
    for row in new_rows:
        d = row["date"].strip()
        if d in existing_dates or d in seen_new:
            continue
        seen_new.add(d)
        to_insert.append(row)

    if not to_insert:
        return 0

    existing_rows: list[dict[str, str]] = []
    if path.is_file():
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            existing_rows = list(csv.DictReader(fh))

    merged = existing_rows + to_insert
    merged.sort(key=lambda r: r["date"].strip())

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".csv")
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=WTI_COLUMNS, extrasaction="ignore", lineterminator="\n")
            writer.writeheader()
            writer.writerows(merged)
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return len(to_insert)


def backfill(
    *,
    start_date: date = date(2018, 8, 21),
    end_date: date | None = None,
    dry_run: bool = False,
) -> list[dict[str, str]]:
    """Backfill historical WTI (DCOILWTICO) observations from FRED."""
    lock_ctx = contextlib.nullcontext(True) if dry_run else file_lock("wti")
    with lock_ctx as acquired:
        if not acquired:
            _log("lock_busy", collector="wti")
            return []
        resp = _get_with_retries(FRED_CSV_URL)
        raw_rows = parse_fred_csv(resp.text, start_date=start_date, end_date=end_date)
        v2_rows = build_v2_rows(raw_rows, retrieved_at=_utcnow_iso())
        if dry_run:
            _log("wti_backfill_dry_run", rows=len(v2_rows))
            return v2_rows
        inserted = write_rows_idempotently(_csv_path(), v2_rows)
        _log("wti_backfill_done", new_rows=inserted, total_fetched=len(v2_rows), path=str(_csv_path()))
        return v2_rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WTI crude oil collector (EIA/FRED DCOILWTICO)")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--start-date", type=date.fromisoformat, default=date(2018, 8, 21))
    parser.add_argument("--end-date", type=date.fromisoformat, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    backfill(start_date=args.start_date, end_date=args.end_date, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

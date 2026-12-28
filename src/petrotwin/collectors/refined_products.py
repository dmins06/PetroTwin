"""Free public Refined Product & Crack Spread collector (RBOB Gasoline & ULSD Heating Oil).

Serves as an observable refined-product proxy for Singapore MOPS when commercial
Platts MOPS subscriptions are unavailable:
  - RBOB Gasoline futures (`RB=F`, USD/gallon -> USD/bbl via x42.0) for gasoline crack spread
  - Heating Oil / ULSD futures (`HO=F`, USD/gallon -> USD/bbl via x42.0) for diesel crack spread

Computes daily `crack_spread_usd_bbl = refined_usd_bbl - brent_usd_bbl` when aligned
with `data/raw/brent_crude_prices.csv`.

Usage (run on a host with outbound internet):
    python3 -m petrotwin.collectors.refined_products
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GALLONS_PER_BARREL = 42.0
SYMBOLS: dict[str, str] = {
    "rbob_gasoline": "RB=F",
    "ulsd_diesel": "HO=F",
}
CSV_COLUMNS = [
    "date",
    "product_proxy",
    "symbol",
    "price_usd_per_gallon",
    "price_usd_per_barrel",
    "brent_usd_per_barrel",
    "crack_spread_usd_per_barrel",
    "provider",
    "source_url",
    "retrieved_at_utc",
]


def _fetch_yahoo_daily(symbol: str, start_ts: int, end_ts: int, timeout_s: int = 20) -> list[tuple[str, float]]:
    """Fetch daily adjusted closes from Yahoo Finance chart JSON endpoint."""
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        f"?period1={start_ts}&period2={end_ts}&interval=1d&events=history"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "PetroTwin-Research/3.0 (+educational-project)"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        return []
    timestamps = result[0].get("timestamp") or []
    closes = ((result[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    out: list[tuple[str, float]] = []
    for ts, close in zip(timestamps, closes):
        if ts is None or close is None:
            continue
        d_str = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
        val = float(close)
        if val > 0:
            out.append((d_str, val))
    return out


def _load_brent_map(brent_csv: Path) -> dict[str, float]:
    if not brent_csv.is_file():
        return {}
    out: dict[str, float] = {}
    with brent_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            d = (r.get("date") or "").strip()[:10]
            v = (r.get("price_usd_per_barrel") or "").strip()
            if d and v:
                try:
                    out[d] = float(v)
                except ValueError:
                    pass
    return out


def _atomic_write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".csv")
    tmp_path = Path(tmp_str)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def collect_refined_products(
    repo_root: Path,
    *,
    start_date: str = "2018-08-21",
    output_rel: str = "data/raw/refined_product_prices.csv",
) -> Path:
    """Download RBOB/ULSD daily history and compute crack spreads vs Brent."""
    brent_map = _load_brent_map(repo_root / "data/raw/brent_crude_prices.csv")
    start_ts = int(datetime.fromisoformat(f"{start_date}T00:00:00+00:00").timestamp())
    end_ts = int(datetime.now(timezone.utc).timestamp())
    retrieved = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows: list[dict[str, Any]] = []
    for proxy_name, symbol in SYMBOLS.items():
        series = _fetch_yahoo_daily(symbol, start_ts=start_ts, end_ts=end_ts)
        source_url = f"https://finance.yahoo.com/quote/{symbol}/history"
        for d_str, usd_gal in series:
            usd_bbl = round(usd_gal * GALLONS_PER_BARREL, 4)
            brent_val = brent_map.get(d_str)
            crack = round(usd_bbl - brent_val, 4) if brent_val is not None else ""
            rows.append({
                "date": d_str,
                "product_proxy": proxy_name,
                "symbol": symbol,
                "price_usd_per_gallon": round(usd_gal, 4),
                "price_usd_per_barrel": usd_bbl,
                "brent_usd_per_barrel": round(brent_val, 4) if brent_val is not None else "",
                "crack_spread_usd_per_barrel": crack,
                "provider": "YahooFinance_Futures_Proxy",
                "source_url": source_url,
                "retrieved_at_utc": retrieved,
            })

    rows.sort(key=lambda r: (r["date"], r["product_proxy"]))
    out_path = repo_root / output_rel
    _atomic_write_csv(out_path, rows, CSV_COLUMNS)
    return out_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[3]
    out = collect_refined_products(root)
    print(f"Saved refined product crack spread dataset to: {out}")

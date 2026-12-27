# PetroTwin V2 — Crude Oil Source Migration & WTI Integration Report

**Date:** `2026-12-27`
**Branch:** `feat/v2-historical-tax-data`
**Approved Data Source (Option A):** Official U.S. EIA Spot Prices via FRED (`DCOILBRENTEU` Brent Europe + `DCOILWTICO` WTI Cushing, OK)

---

## 1. Web Giá / TradingView Blocker & Source Decision

- Inspection of `https://webgia.com/gia-xang-dau/dau-tho/` confirmed Web Giá embeds TradingView client-side JS widgets (`TVC:UKOIL` and `TVC:USOIL`, derived CFD feeds) and provides **no historical API, CSV, or raw table**.
- TradingView provides **no free, sanctioned bulk historical export API** (`2018-08-21` → `2026-12-27`).
- Following user approval of **Option A**, PetroTwin V2 standardizes both crude oil benchmarks on official **EIA/FRED Spot** (`DCOILBRENTEU` mapped to symbol `UKOIL`, `DCOILWTICO` mapped to symbol `USOIL`), preserving full backward compatibility with the active Champion model (`petrotwin-m4-v1`) and zero ToS/licensing risk.

## 2. Source Reconciliation & Validation Summary

*Note: This is a data-source reconciliation benchmark, NOT a model forecast accuracy evaluation.*

| Comparison | Common Trading Days | Date Range | Correlation | MAE (USD/bbl) | RMSE (USD/bbl) | Max Abs Diff | Max Diff Date |
|---|---:|---|---:|---:|---:|---:|---|
| **Legacy Brent Archive vs. Current Brent (`DCOILBRENTEU`)** | 2,113 | `2018-08-22` → `2026-12-22` | `1.000000` | `0.0000` | `0.0000` | `0.0000` | `2018-08-22` |
| **Brent (`DCOILBRENTEU`) vs. WTI (`DCOILWTICO`)** | 2,052 | `2018-08-22` → `2026-12-22` | `0.981114` | `5.2653` | `6.6331` | `54.3400` | `2020-04-20` |

- **Legacy Brent Archive:** Saved to `data/archive/legacy_brent/brent_crude_prices_legacy_eia_fred.csv` (`2,175` rows, SHA-256 `aa70edf105070cdde921d0351aaec2e187648252b600c10cf3f7fabbed9bbcf5`) + `metadata.json`.
- **April 2020 WTI Anomaly Audit:** WTI Cushing spot close of **`-36.98 USD/barrel`** on **`2020-04-20`** is a genuine historical market observation and is explicitly **preserved** (never dropped or overwritten).
- **No Fabricated OHLC/Volume:** EIA/FRED spot publishes daily closing prices only; `open`, `high`, `low`, and `volume` are strictly left blank.

## 3. Deliverables & Readiness for Hybrid Forecasting

- **Raw Datasets:** `data/raw/brent_crude_prices.csv` (preserved, backward-compatible), `data/raw/wti_crude_prices.csv` (`2,084` verified WTI observations, 16-column V2 schema), `data/archive/legacy_brent/`.
- **Collectors & Config:** `src/petrotwin/collectors/wti.py`, `src/petrotwin/crude_oil/`, `configs/collectors.yaml` (`wti` section).
- **Aligned Processed Datasets (past-only features, zero leakage):**
  - `data/processed/crude_oil_daily.csv` (`3,051` calendar days, `brent_wti_spread`, 1-session returns, 7-day rolling volatility, explicit `age_days` metadata).
  - `data/processed/crude_oil_fuel_cycle.csv` (`1,490` official Vietnam fuel regulation cycles, strictly prior `observation_date < effective_date`).
  - `data/processed/crude_oil_validation_report.json`.
- **TiDB Migration:** `database/mysql/009_wti_and_crude_oil_tables.sql` (adds `wti_cushing_usd_bbl` seed + aligned feature tables without altering production serving tables).
- **Production Safety:** Champion model `petrotwin-m4-v1`, existing USD/VND, domestic fuel prices, and verified tax datasets are **untouched**.

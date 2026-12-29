"""Deterministic packager & integrity verifier for PetroTwin Unified Adaptive (V3.2).

Packages the leakage-safe Unified Adaptive model (V2 + V3.1 Direct Δy_t + Shock-Aware Blend
+ E10/E5 Spread-Pooling + Conformal PI80/PI90 residual pools) into a versioned artifact directory
matching PetroTwin's manifest + SHA-256 convention:

    artifacts/models/petrotwin-unified-v3.2/
      - model_weights.json      (fitted Ridge betas per product & regime + conformal residual pools)
      - feature_schema.json     (strictly prior-day feature contract & blending rules)
      - evaluation_report.json  (exact benchmark report from reports/v3_direct/v3_benchmark_report.json)
      - metadata.json           (package ID, version, base V2 dependency, reproducibility metadata)
      - manifest.json           (SHA-256 checksums + byte sizes for every artifact file)

Zero external dependencies (Python stdlib only). Uses LF line endings so SHA-256 matches
identically across Linux, macOS, and Windows (with `.gitattributes` `eol=lf`).

Usage:
    python3 src/petrotwin/models/package_unified.py            # build package + verify
    python3 src/petrotwin/models/package_unified.py --verify   # verify existing package checksums
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Support direct execution via `python3 src/petrotwin/models/package_unified.py`
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from v3_benchmark import (  # noqa: E402
    TARGET_PRODUCTS,
    _build_features,
    _load_crack_spreads,
    _load_daily_market,
    _load_domestic_history,
    _quantile,
    _solve_ridge,
    run_benchmark,
)

PACKAGE_ID = "petrotwin-unified-v3.2"
PACKAGE_VERSION = "3.2.0"
PACKAGE_REL_DIR = "artifacts/models/petrotwin-unified-v3.2"
BASE_V2_PACKAGE_ID = "petrotwin-v2-sarimax-candidate"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json_lf(path: Path, payload: Any) -> tuple[str, int]:
    """Write deterministic UTF-8 JSON with LF line endings and return (sha256, size_bytes)."""
    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    raw = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return _sha256_bytes(raw), len(raw)


def _fit_product_weights(repo_root: Path, crack_spread_active: bool) -> dict[str, Any]:
    dates, brents, fxs = _load_daily_market(repo_root / "data/processed/crude_oil_daily.csv")
    gas_c_dates, gas_c_vals, dsl_c_dates, dsl_c_vals = _load_crack_spreads(
        repo_root / "data/raw/refined_product_prices.csv"
    )
    history = _load_domestic_history(repo_root)

    v2_by_prod_date: dict[tuple[str, str], dict[str, Any]] = {}
    v2_csv = repo_root / "reports/v2_sarimax/window_optimization/forecast_predictions.csv"
    if v2_csv.is_file():
        with v2_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                v2_by_prod_date[(r["product_id"], r["target_date"][:10])] = r

    # Residual pools strictly from reports/v3_direct/v3_predictions_2026.csv
    resids_by_prod: dict[str, list[float]] = {}
    pred_csv = repo_root / "reports/v3_direct/v3_predictions_2026.csv"
    if pred_csv.is_file():
        with pred_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                pid = (r.get("product_id") or "").strip()
                try:
                    err = abs(float(r["unified_pred"]) - float(r["y_true"]))
                except (KeyError, ValueError, TypeError):
                    continue
                resids_by_prod.setdefault(pid, []).append(round(err, 2))

    # E5 delta history for E10 spread-drift estimate
    e5_series = history.get("gasoline_e5_ron92_ii", [])
    e5_delta_by_date = {
        e5_series[i][0]: e5_series[i][1] - e5_series[i - 1][1]
        for i in range(1, len(e5_series))
    }

    products_bundle: dict[str, Any] = {}
    for pid in TARGET_PRODUCTS:
        series = history.get(pid, [])
        if len(series) < 20:
            continue
        is_gasoline = pid.startswith("gasoline_")
        is_e10 = pid == "gasoline_e10_ron95_iii"
        c_dates = gas_c_dates if is_gasoline else dsl_c_dates
        c_vals = gas_c_vals if is_gasoline else dsl_c_vals
        use_crack = bool(crack_spread_active and c_dates and c_vals)

        train_x: list[list[float]] = []
        train_y: list[float] = []
        spread_deltas: list[float] = []
        for idx in range(1, len(series)):
            cur_d, cur_p = series[idx]
            prev_d, prev_p = series[idx - 1]
            prev_prev_d = series[idx - 2][0] if idx >= 2 else None
            feat = _build_features(
                dates,
                brents,
                fxs,
                prev_d,
                cur_d,
                prev_prev_d,
                crack_dates=c_dates if use_crack else None,
                crack_vals=c_vals if use_crack else None,
            )
            v2_row = v2_by_prod_date.get((pid, cur_d.isoformat()))
            e5_tax_row = (
                v2_by_prod_date.get(("gasoline_e5_ron92_ii", cur_d.isoformat()))
                if is_e10
                else None
            )
            known_tax = (
                float(v2_row.get("tax_delta_vnd") or 0.0)
                if v2_row is not None
                else float((e5_tax_row or {}).get("tax_delta_vnd") or 0.0)
            )
            train_x.append(feat)
            train_y.append((cur_p - prev_p) - known_tax)
            if is_e10 and cur_d in e5_delta_by_date:
                spread_deltas.append((cur_p - prev_p) - e5_delta_by_date[cur_d])

        calm_x, calm_y = train_x[-104:], train_y[-104:]
        calm_w = [0.97 ** (len(calm_x) - 1 - j) for j in range(len(calm_x))]
        calm_beta = _solve_ridge(calm_x, calm_y, lam=25.0, weights=calm_w)

        shock_x, shock_y = train_x[-36:], train_y[-36:]
        shock_w = [0.90 ** (len(shock_x) - 1 - j) for j in range(len(shock_x))]
        shock_lam = 25.0 if is_e10 else 15.0
        shock_beta = _solve_ridge(shock_x, shock_y, lam=shock_lam, weights=shock_w)

        pool = resids_by_prod.get(pid, [])[-40:]
        pi80_half = _quantile(pool, 0.80)
        pi90_half = _quantile(pool, 0.90)

        entry: dict[str, Any] = {
            "product_id": pid,
            "training_samples_total": len(train_x),
            "last_observed_date": series[-1][0].isoformat(),
            "last_observed_price_vnd": round(series[-1][1], 2),
            "uses_crack_spread": use_crack,
            "calm_regime": {
                "window": len(calm_x),
                "decay": 0.97,
                "ridge_lambda": 25.0,
                "beta": [round(b, 6) for b in calm_beta],
            },
            "shock_regime": {
                "window": len(shock_x),
                "decay": 0.90,
                "ridge_lambda": shock_lam,
                "beta": [round(b, 6) for b in shock_beta],
            },
            "conformal_residual_pool": {
                "window_size": len(pool),
                "pi80_half_width_vnd": round(pi80_half, 2) if pi80_half is not None else None,
                "pi90_half_width_vnd": round(pi90_half, 2) if pi90_half is not None else None,
                "recent_abs_residuals_vnd": pool,
            },
        }
        if is_e10:
            recent_spreads = spread_deltas[-12:]
            entry["spread_pooling"] = {
                "anchor_product_id": "gasoline_e5_ron92_ii",
                "blend_weight_pooled": 0.50,
                "drift_window": len(recent_spreads),
                "spread_drift_vnd": (
                    round(sum(recent_spreads) / len(recent_spreads), 2)
                    if recent_spreads
                    else 0.0
                ),
            }
        products_bundle[pid] = entry
    return products_bundle


def package_unified(repo_root: Path) -> Path:
    pkg_dir = repo_root / PACKAGE_REL_DIR
    pkg_dir.mkdir(parents=True, exist_ok=True)

    # Always refresh benchmark report first so packaged metrics match weights exactly
    report = run_benchmark(repo_root)
    crack_active = bool(report.get("crack_spread_active", False))
    products_bundle = _fit_product_weights(repo_root, crack_spread_active=crack_active)

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    features = ["intercept", "brent_cycle_pct", "brent_momentum_pct", "fx_cycle_pct"]
    if crack_active:
        features.append("crack_spread_delta_usd_bbl")

    feature_schema = {
        "schema_version": "petrotwin-unified-feature-schema-v1",
        "package_id": PACKAGE_ID,
        "strictly_prior_day": True,
        "crack_spread_active": crack_active,
        "features": features,
        "blending_rule": {
            "rule_type": "shock_aware_piecewise",
            "driver": "abs(brent_cycle_pct)",
            "calm_lt_5pct_w_v3": 0.50,
            "moderate_5_to_10pct_w_v3": 0.65,
            "shock_ge_10pct_w_v3": 0.80,
            "e10_fallback_w_v3": 1.00,
        },
        "conformal_intervals": {
            "method": "empirical_past_residual_quantile",
            "window": 40,
            "min_samples": 5,
            "levels": [0.80, 0.90],
        },
    }

    model_weights = {
        "schema_version": "petrotwin-unified-weights-v1",
        "package_id": PACKAGE_ID,
        "package_version": PACKAGE_VERSION,
        "generated_at_utc": now_utc,
        "features": features,
        "products": products_bundle,
    }

    metadata = {
        "package_id": PACKAGE_ID,
        "package_version": PACKAGE_VERSION,
        "model_family": "unified_adaptive_ensemble",
        "components": [
            "sarimax-v2 (W4_fixed_state_update + Tax Policy Engine V2)",
            "v3.1-direct-dy-adaptive (Regime-Aware Ridge + Intra-Cycle Features)",
            "e10-spread-pooling (50% standalone + 50% E5 ex-ante Δŷ + drift)",
            "conformal-pi (empirical PI80 / PI90 residual quantile)",
        ],
        "base_v2_package_id": BASE_V2_PACKAGE_ID,
        "crack_spread_active": crack_active,
        "leakage_safe": True,
        "reproducibility_command": "python3 src/petrotwin/models/package_unified.py",
        "created_at_utc": now_utc,
    }

    artifacts_meta: dict[str, dict[str, Any]] = {}
    for fname, payload in (
        ("model_weights.json", model_weights),
        ("feature_schema.json", feature_schema),
        ("evaluation_report.json", report),
        ("metadata.json", metadata),
    ):
        sha, size = _write_json_lf(pkg_dir / fname, payload)
        artifacts_meta[fname] = {"sha256": sha, "size_bytes": size}

    manifest = {
        "package_id": PACKAGE_ID,
        "package_version": PACKAGE_VERSION,
        "approved_for_production_promotion": False,
        "compatibility": {
            "loader_contract": "petrotwin-unified-json-v1",
            "requires_external_packages": False,
            "base_v2_package_id": BASE_V2_PACKAGE_ID,
        },
        "forecast": {
            "horizon": 1,
            "timezone": "Asia/Ho_Chi_Minh",
        },
        "crack_spread_active": crack_active,
        "artifacts": artifacts_meta,
        "created_at_utc": now_utc,
    }
    manifest_sha, _ = _write_json_lf(pkg_dir / "manifest.json", manifest)

    # Register safely as candidate without altering registry["active"]
    reg_path = repo_root / "artifacts/models/registry.json"
    if reg_path.is_file():
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        candidates = reg.setdefault("candidates", {})
        candidates[PACKAGE_ID] = {
            "package_id": PACKAGE_ID,
            "package_version": PACKAGE_VERSION,
            "package_dir": PACKAGE_REL_DIR,
            "manifest_sha256": manifest_sha,
            "crack_spread_active": crack_active,
            "registered_at_utc": now_utc,
            "notes": (
                "Packaged PetroTwin Unified Adaptive V3.2 (Shock-Aware V2+V3.1 + "
                "E10 Spread-Pooling + Conformal PI80/PI90). Kept in candidates so "
                "active V2 joblib contract stays intact until explicit promotion."
            ),
        }
        _write_json_lf(reg_path, reg)

    return pkg_dir


def verify_package(repo_root: Path) -> bool:
    pkg_dir = repo_root / PACKAGE_REL_DIR
    manifest_path = pkg_dir / "manifest.json"
    if not manifest_path.is_file():
        print(f"FAIL: missing {manifest_path}")
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ok = True
    for fname, meta in sorted(manifest.get("artifacts", {}).items()):
        fp = pkg_dir / fname
        if not fp.is_file():
            print(f"FAIL: missing artifact {fname}")
            ok = False
            continue
        raw = fp.read_bytes()
        sha = _sha256_bytes(raw)
        if sha != meta["sha256"] or len(raw) != meta["size_bytes"]:
            print(
                f"FAIL: checksum mismatch for {fname} "
                f"(got {sha[:12]} / {len(raw)}B, expected {meta['sha256'][:12]} / {meta['size_bytes']}B)"
            )
            ok = False
        else:
            print(f"OK: {fname} ({len(raw)} bytes, sha256={sha[:12]}...)")
    manifest_sha = _sha256_bytes(manifest_path.read_bytes())
    print(f"Manifest SHA-256: {manifest_sha}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Package or verify PetroTwin Unified V3.2 artifacts.")
    parser.add_argument("--verify", action="store_true", help="Verify checksums of existing package.")
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[3]
    if args.verify:
        return 0 if verify_package(repo_root) else 1
    pkg_dir = package_unified(repo_root)
    print(f"Packaged -> {pkg_dir}")
    return 0 if verify_package(repo_root) else 1


if __name__ == "__main__":
    raise SystemExit(main())

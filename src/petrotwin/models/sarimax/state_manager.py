"""Thread-safe, idempotent, restart-deterministic W4 SARIMAX & EW1 E10 State Update Managers.

Enforces production W4 / EW1 invariants:
1. Updates Kalman state via `.append(..., refit=False)` ONLY when a verified official
   ACTUAL retail price (`actual_price > 0`, `observation_type == 'actual'`) arrives.
2. NEVER refits SARIMAX parameters in W4 (`params` remain bit-for-bit identical to base bundle).
3. NEVER appends the same `(product_id, effective_at_local)` cycle twice (idempotent).
4. NEVER accepts predicted/synthetic prices, future observations, or market-only updates.
5. Persists a versioned JSON checkpoint ledger AND optional database ledger (TiDB/SQLite)
   so ephemeral container restarts (e.g. Render) replay exact actual observations
   deterministically (`0.0` prediction drift) and support rollback.
6. Protects concurrent requests with an RLock (zero race conditions); read-only `forecast_next`
   never mutates historical state during what-if simulations.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np

logger = logging.getLogger("petrotwin.models.sarimax.state_manager")

E10_FIRST_VALID_DATE = "2025-07-31"


def _parse_iso_dt(value: str) -> datetime:
    cleaned = str(value).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True)
class StateUpdateOutcome:
    product_id: str
    effective_at_local: str
    updated: bool
    reason: str
    state_version: int
    applied_events_count: int


class SARIMAXStateManager:
    """Runtime W4 state manager for a packaged SARIMAX V2 product bundle."""

    def __init__(
        self,
        bundle_path: str | Path,
        checkpoint_path: str | Path | None = None,
        *,
        package_id: str | None = None,
        state_update_strategy: str = "W4_fixed_state_update",
        training_cutoff: str | None = None,
        ledger_store: Any | None = None,
    ) -> None:
        self.bundle_path = Path(bundle_path)
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path is not None else None
        self.package_id: str = package_id or "petrotwin-v2-sarimax-candidate"
        self.state_update_strategy: str = str(state_update_strategy or "W4_fixed_state_update")
        self.training_cutoff: str = str(training_cutoff or "2026-01-01")
        self._ledger_store = ledger_store
        self._lock = threading.RLock()
        self._persist_lock = threading.Lock()

        self._base_sha256 = hashlib.sha256(self.bundle_path.read_bytes()).hexdigest()
        self._base_bundle = joblib.load(self.bundle_path)
        self.product_id: str = str(self._base_bundle["product_id"])
        self.exog_cols: list[str] = list(self._base_bundle["exog_cols"])
        self.medians: dict[str, float] = {k: float(v) for k, v in dict(self._base_bundle["medians"]).items()}
        self.scaler = self._base_bundle["scaler"]
        self.base_last_observed_date: str = str(self._base_bundle["last_observed_date"])
        self.base_last_observed_price: float = float(self._base_bundle["last_observed_price"])
        self._base_last_dt = _parse_iso_dt(self.base_last_observed_date)

        self._res = self._base_bundle["fitted_result"]
        self._base_params: np.ndarray = np.asarray(self._res.params, dtype=float).copy()
        self._state_version: int = 0
        self._applied_events: list[dict[str, Any]] = []
        self._applied_keys: set[str] = set()
        self._last_observed_date: str = self.base_last_observed_date
        self._last_actual_price: float = self.base_last_observed_price
        self._last_state_update_at: str | None = None
        self._last_persistence_error: str | None = None
        self._last_forecast_meta: dict[str, Any] = {}

        self._restore_persistent_state()

    @property
    def last_persistence_error(self) -> str | None:
        with self._lock:
            return self._last_persistence_error

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def applied_events_count(self) -> int:
        with self._lock:
            return len(self._applied_events)

    @property
    def last_observed_date(self) -> str:
        with self._lock:
            return self._last_observed_date

    @property
    def last_actual_price(self) -> float:
        with self._lock:
            return self._last_actual_price

    @property
    def last_state_update_at(self) -> str | None:
        with self._lock:
            return self._last_state_update_at

    @property
    def base_params(self) -> np.ndarray:
        return self._base_params.copy()

    @property
    def current_params(self) -> np.ndarray:
        with self._lock:
            return np.asarray(self._res.params, dtype=float).copy()

    def _scale_row(self, exog_values: dict[str, float | None]) -> np.ndarray:
        row = []
        for col in self.exog_cols:
            raw = exog_values.get(col)
            if raw is not None:
                fval = float(raw)
                val = fval if np.isfinite(fval) else float(self.medians.get(col, 0.0))
            else:
                val = float(self.medians.get(col, 0.0))
            row.append(val)
        return self.scaler.transform(np.array([row], dtype=float))

    def _save_checkpoint(self) -> None:
        with self._persist_lock:
            with self._lock:
                state_version = self._state_version
                last_observed_date = self._last_observed_date
                last_actual_price = self._last_actual_price
                applied_events_snapshot = [dict(ev) for ev in self._applied_events]

            errors: list[str] = []
            if self.checkpoint_path is not None:
                try:
                    self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
                    payload = {
                        "package_id": self.package_id,
                        "product_id": self.product_id,
                        "base_artifact_sha256": self._base_sha256,
                        "state_update_strategy": self.state_update_strategy,
                        "state_version": state_version,
                        "last_observed_date": last_observed_date,
                        "last_actual_price": last_actual_price,
                        "updated_at_utc": datetime.now(UTC).isoformat(),
                        "applied_events": applied_events_snapshot,
                    }
                    tmp = self.checkpoint_path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    tmp.replace(self.checkpoint_path)
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"checkpoint_write_failed({type(exc).__name__}: {exc})"
                    errors.append(err_msg)
                    logger.warning("Local checkpoint save failed for %s: %s", self.product_id, err_msg)

            if self._ledger_store is not None and hasattr(self._ledger_store, "save_state_ledger_events"):
                try:
                    self._ledger_store.save_state_ledger_events(
                        package_id=self.package_id,
                        product_id=self.product_id,
                        base_artifact_sha256=self._base_sha256,
                        events=applied_events_snapshot,
                    )
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"ledger_write_failed({type(exc).__name__}: {exc})"
                    errors.append(err_msg)
                    logger.warning(
                        "Persistent state ledger save failed for %s (%s: %s); local checkpoint retained.",
                        self.product_id,
                        type(exc).__name__,
                        exc,
                    )
            with self._lock:
                self._last_persistence_error = "; ".join(errors) if errors else None

    def _replay_events(self, events: list[dict[str, Any]]) -> None:
        """Deterministically rebuild Kalman state from frozen base bundle + ordered actuals."""
        ordered = sorted(events, key=lambda e: _parse_iso_dt(str(e["effective_at_local"])))
        fresh_bundle = joblib.load(self.bundle_path)
        cur_res = fresh_bundle["fitted_result"]
        deduped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for ev in ordered:
                key = str(ev.get("event_key") or f"{self.product_id}::{ev['effective_at_local']}")
                if key in seen_keys:
                    continue
                if _parse_iso_dt(str(ev["effective_at_local"])) <= self._base_last_dt:
                    continue
                x_scaled = self._scale_row(ev["exog_values"])
                cur_res = cur_res.append(
                    endog=np.array([float(ev["actual_price"])], dtype=float),
                    exog=x_scaled,
                    refit=False,
                )
                seen_keys.add(key)
                deduped.append({**ev, "event_key": key})

        if not np.allclose(np.asarray(cur_res.params, dtype=float), self._base_params, rtol=0.0, atol=1e-12):
            raise RuntimeError(
                f"W4 invariant violated for {self.product_id}: SARIMAX parameters mutated during replay."
            )

        self._res = cur_res
        self._applied_events = deduped
        self._applied_keys = seen_keys
        self._state_version = len(deduped)
        if deduped:
            self._last_observed_date = str(deduped[-1]["effective_at_local"])
            self._last_actual_price = float(deduped[-1]["actual_price"])
            self._last_state_update_at = str(deduped[-1].get("applied_at_utc") or datetime.now(UTC).isoformat())
        else:
            self._last_observed_date = self.base_last_observed_date
            self._last_actual_price = self.base_last_observed_price
            self._last_state_update_at = None

    def _restore_persistent_state(self) -> None:
        """Restore state from DB ledger (preferred for ephemeral containers) or local JSON checkpoint."""
        restored = False
        if self._ledger_store is not None and hasattr(self._ledger_store, "load_state_ledger_events"):
            try:
                db_events = self._ledger_store.load_state_ledger_events(
                    package_id=self.package_id,
                    product_id=self.product_id,
                    base_artifact_sha256=self._base_sha256,
                )
                if db_events:
                    self._replay_events(db_events)
                    restored = True
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Persistent state ledger load failed for %s (%s: %s); falling back to local checkpoint.",
                    self.product_id,
                    type(exc).__name__,
                    exc,
                )

        if not restored and self.checkpoint_path is not None and self.checkpoint_path.is_file():
            self._restore_from_checkpoint()

    def _restore_from_checkpoint(self) -> None:
        assert self.checkpoint_path is not None
        data = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        if data.get("product_id") != self.product_id:
            raise ValueError(f"Checkpoint product mismatch: {data.get('product_id')} != {self.product_id}")
        if data.get("base_artifact_sha256") != self._base_sha256:
            raise ValueError("Checkpoint base_artifact_sha256 mismatch; refusing incompatible state restore.")
        self._replay_events(data.get("applied_events", []))

    def _apply_one_locked(
        self,
        *,
        effective_at_local: str,
        actual_price: float | None,
        exog_values: dict[str, float | None],
        observation_type: str = "actual",
        persist: bool = True,
    ) -> StateUpdateOutcome:
        if observation_type != "actual":
            raise ValueError(
                f"W4 state update only accepts observation_type='actual', got {observation_type!r}. "
                "Predicted or synthetic prices must never update model state."
            )
        if actual_price is None or not np.isfinite(float(actual_price)) or float(actual_price) <= 0:
            raise ValueError(
                "W4 state update requires a strictly positive official actual_price; "
                "market-only updates without actual fuel prices do not mutate state."
            )

        obs_dt = _parse_iso_dt(effective_at_local)
        if obs_dt <= self._base_last_dt:
            return StateUpdateOutcome(
                product_id=self.product_id,
                effective_at_local=effective_at_local,
                updated=False,
                reason="before_or_at_training_cutoff",
                state_version=self._state_version,
                applied_events_count=len(self._applied_events),
            )

        event_key = f"{self.product_id}::{effective_at_local}"
        if event_key in self._applied_keys:
            return StateUpdateOutcome(
                product_id=self.product_id,
                effective_at_local=effective_at_local,
                updated=False,
                reason="duplicate_event_ignored",
                state_version=self._state_version,
                applied_events_count=len(self._applied_events),
            )

        last_dt = _parse_iso_dt(self._last_observed_date)
        if obs_dt < last_dt:
            raise ValueError(
                f"Out-of-order observation for {self.product_id}: {effective_at_local} < "
                f"last_observed_date {self._last_observed_date}. Use sync_actual_observations for sorted replay."
            )

        x_scaled = self._scale_row(exog_values)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            next_res = self._res.append(
                endog=np.array([float(actual_price)], dtype=float),
                exog=x_scaled,
                refit=False,
            )

        if not np.allclose(np.asarray(next_res.params, dtype=float), self._base_params, rtol=0.0, atol=1e-12):
            raise RuntimeError(
                f"W4 invariant violated for {self.product_id}: SARIMAX parameters mutated during append."
            )

        now_iso = datetime.now(UTC).isoformat()
        self._res = next_res
        self._applied_events.append({
            "event_key": event_key,
            "effective_at_local": effective_at_local,
            "actual_price": float(actual_price),
            "exog_values": {
                k: (None if exog_values.get(k) is None else float(exog_values[k]))
                for k in self.exog_cols
            },
            "applied_at_utc": now_iso,
        })
        self._applied_keys.add(event_key)
        self._state_version += 1
        self._last_observed_date = effective_at_local
        self._last_actual_price = float(actual_price)
        self._last_state_update_at = now_iso
        if persist:
            self._save_checkpoint()

        return StateUpdateOutcome(
            product_id=self.product_id,
            effective_at_local=effective_at_local,
            updated=True,
            reason="state_updated_refit_false",
            state_version=self._state_version,
            applied_events_count=len(self._applied_events),
        )

    def apply_actual_observation(
        self,
        *,
        effective_at_local: str,
        actual_price: float | None,
        exog_values: dict[str, float | None],
        observation_type: str = "actual",
    ) -> StateUpdateOutcome:
        """Apply one verified official actual observation via W4 `.append(..., refit=False)`."""
        with self._lock:
            outcome = self._apply_one_locked(
                effective_at_local=effective_at_local,
                actual_price=actual_price,
                exog_values=exog_values,
                observation_type=observation_type,
                persist=False,
            )
        if outcome.updated:
            self._save_checkpoint()
        return outcome

    def sync_actual_observations(
        self,
        observations: Iterable[dict[str, Any]],
        *,
        as_of_utc: datetime | None = None,
    ) -> list[StateUpdateOutcome]:
        """Deterministically replay all new verified actual observations in chronological order.

        Filters strictly `effective_at_local > base_last_observed_date`, skips duplicates,
        and never ingests observations with `effective_at_utc > as_of_utc` (anti-leakage).
        Persists checkpoint/ledger atomically once at the end of the batch if any event was applied.
        """
        cutoff_utc = as_of_utc.astimezone(UTC) if as_of_utc is not None else None
        candidates: list[tuple[datetime, dict[str, Any]]] = []
        for obs in observations:
            if obs.get("observation_type", "actual") != "actual":
                continue
            eff = str(obs.get("effective_at_local") or "").strip()
            if not eff:
                continue
            obs_dt = _parse_iso_dt(eff)
            if obs_dt <= self._base_last_dt:
                continue
            if cutoff_utc is not None and obs_dt > cutoff_utc:
                continue
            candidates.append((obs_dt, obs))

        candidates.sort(key=lambda item: item[0])

        outcomes: list[StateUpdateOutcome] = []
        any_updated = False
        with self._lock:
            for _, obs in candidates:
                outcome = self._apply_one_locked(
                    effective_at_local=str(obs["effective_at_local"]),
                    actual_price=obs.get("actual_price"),
                    exog_values=dict(obs.get("exog_values") or {}),
                    observation_type=str(obs.get("observation_type", "actual")),
                    persist=False,
                )
                outcomes.append(outcome)
                if outcome.updated:
                    any_updated = True
        if any_updated:
            self._save_checkpoint()
        return outcomes

    def rollback_to_version(self, target_version: int) -> int:
        """Roll back state deterministically to any previous checkpoint version (0 = base bundle)."""
        with self._lock:
            if target_version < 0 or target_version > self._state_version:
                raise ValueError(f"Invalid rollback target_version={target_version} (current={self._state_version}).")
            self._replay_events(self._applied_events[:target_version])
            version = self._state_version
        self._save_checkpoint()
        return version

    def forecast_next(self, exog_values: dict[str, float | None]) -> dict[str, Any]:
        """Produce 1-step-ahead conditional SARIMAX forecast + 95% PI (read-only, never mutates state)."""
        with self._lock:
            x_scaled = self._scale_row(exog_values)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fc = self._res.get_forecast(steps=1, exog=x_scaled)
                yhat = float(fc.predicted_mean[0])
                ci = fc.conf_int(alpha=0.05)
                lo, hi = float(ci[0, 0]), float(ci[0, 1])
            return {
                "product_id": self.product_id,
                "y_pred": round(yhat, 2),
                "pi95_low": round(lo, 2),
                "pi95_high": round(hi, 2),
                "state_version": self._state_version,
                "last_observed_date": self._last_observed_date,
                "last_actual_price": self._last_actual_price,
                "state_update_strategy": self.state_update_strategy,
                "interval_note": "Conditional SARIMAX 95% prediction interval (excludes unquantified policy uncertainty).",
            }

    def record_last_forecast_diagnostics(
        self,
        *,
        tax_reference_date: str | None,
        tax_adjustment_vnd: float | None,
        baseline_forecast_vnd: float | None,
        final_forecast_vnd: float | None,
    ) -> None:
        with self._lock:
            self._last_forecast_meta = {
                "tax_reference_date": tax_reference_date,
                "tax_adjustment_vnd": tax_adjustment_vnd,
                "baseline_forecast_vnd": baseline_forecast_vnd,
                "final_forecast_vnd": final_forecast_vnd,
            }

    def get_diagnostics(self, *, state_lag_cycles: int = 0) -> dict[str, Any]:
        """Return MLOps monitoring metadata for this product's W4 state."""
        with self._lock:
            lag = max(0, int(state_lag_cycles))
            if self._last_persistence_error:
                freshness_status = "persistence_error"
            elif lag == 0 and self._state_version > 0:
                freshness_status = "up_to_date"
            elif lag == 0 and self._state_version == 0:
                freshness_status = "at_training_cutoff"
            else:
                freshness_status = "lagging"
            return {
                "product_id": self.product_id,
                "training_cutoff": self.training_cutoff,
                "last_observed_date": self._last_observed_date,
                "last_actual_price": self._last_actual_price,
                "state_version": self._state_version,
                "applied_events_count": len(self._applied_events),
                "state_update_strategy": self.state_update_strategy,
                "state_lag_cycles": lag,
                "model_package_id": self.package_id,
                "last_state_update_at": self._last_state_update_at,
                "tax_reference_date": self._last_forecast_meta.get("tax_reference_date")
                or self._last_observed_date[:10],
                "tax_adjustment_vnd": self._last_forecast_meta.get("tax_adjustment_vnd"),
                "baseline_forecast_vnd": self._last_forecast_meta.get("baseline_forecast_vnd"),
                "final_forecast_vnd": self._last_forecast_meta.get("final_forecast_vnd"),
                "state_freshness_status": freshness_status,
                "persistence_error": self._last_persistence_error,
            }


class E10TransferStateManager:
    """Thread-safe, idempotent EW1 state manager for provisional E10 RON95 cold-start transfer.

    Implements the exact E10-T4 / EW1 (`EW1_fixed_transfer_state_update`) equations from
    `e10_cold_start.py` and `window_optimization.py`:
    - Uses fixed calibrated transfer weights `beta_e10_calibrated` and RON95 `StandardScaler`
      fitted strictly <= 2025-12-31.
    - Updates state ONLY using verified actual E10 retail prices (`effective_date >= 2025-07-31`).
    - NEVER fabricates E10 history, NEVER uses future RON95, NEVER applies hardcoded price offsets.
    """

    def __init__(
        self,
        bundle_path: str | Path,
        checkpoint_path: str | Path | None = None,
        *,
        package_id: str | None = None,
        state_update_strategy: str = "EW1_fixed_transfer_state_update",
        ledger_store: Any | None = None,
    ) -> None:
        self.bundle_path = Path(bundle_path)
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path is not None else None
        self.package_id: str = package_id or "petrotwin-v2-sarimax-candidate"
        self.state_update_strategy: str = str(state_update_strategy or "EW1_fixed_transfer_state_update")
        self._ledger_store = ledger_store
        self._lock = threading.RLock()
        self._persist_lock = threading.Lock()

        self._base_sha256 = hashlib.sha256(self.bundle_path.read_bytes()).hexdigest()
        self._base_bundle = joblib.load(self.bundle_path)
        self.product_id: str = str(self._base_bundle["product_id"])
        self.exog_cols: list[str] = list(self._base_bundle["exog_cols"])
        self.medians: dict[str, float] = {
            k: float(v) for k, v in dict(self._base_bundle["ron95_medians"]).items()
        }
        self.scaler = self._base_bundle["ron95_scaler"]
        self.beta_e10_calibrated: np.ndarray = np.asarray(
            self._base_bundle["beta_e10_calibrated"], dtype=float
        )
        self.sigma_step: float = float(self._base_bundle.get("sigma_step", 500.0))
        self.training_cutoff: str = str(self._base_bundle.get("ron95_train_cutoff", "2025-12-31"))
        self.provisional: bool = bool(self._base_bundle.get("provisional", True))

        self._first_valid_dt = _parse_iso_dt(f"{E10_FIRST_VALID_DATE}T00:00:00+07:00")
        self._state_version: int = 0
        self._applied_events: list[dict[str, Any]] = []
        self._applied_keys: set[str] = set()
        self._last_observed_date: str | None = None
        self._last_actual_price: float | None = None
        self._last_exog_values: dict[str, float | None] | None = None
        self._last_state_update_at: str | None = None
        self._last_persistence_error: str | None = None
        self._last_forecast_meta: dict[str, Any] = {}

        self._restore_persistent_state()

    @property
    def last_persistence_error(self) -> str | None:
        with self._lock:
            return self._last_persistence_error

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def applied_events_count(self) -> int:
        with self._lock:
            return len(self._applied_events)

    @property
    def last_observed_date(self) -> str | None:
        with self._lock:
            return self._last_observed_date

    @property
    def last_actual_price(self) -> float | None:
        with self._lock:
            return self._last_actual_price

    @property
    def last_state_update_at(self) -> str | None:
        with self._lock:
            return self._last_state_update_at

    def _scale_row(self, exog_values: dict[str, float | None]) -> np.ndarray:
        row = []
        for col in self.exog_cols:
            raw = exog_values.get(col)
            if raw is not None:
                fval = float(raw)
                val = fval if np.isfinite(fval) else float(self.medians.get(col, 0.0))
            else:
                val = float(self.medians.get(col, 0.0))
            row.append(val)
        return self.scaler.transform(np.array([row], dtype=float))

    def _save_checkpoint(self) -> None:
        with self._persist_lock:
            with self._lock:
                state_version = self._state_version
                last_observed_date = self._last_observed_date
                last_actual_price = self._last_actual_price
                applied_events_snapshot = [dict(ev) for ev in self._applied_events]

            errors: list[str] = []
            if self.checkpoint_path is not None:
                try:
                    self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
                    payload = {
                        "package_id": self.package_id,
                        "product_id": self.product_id,
                        "base_artifact_sha256": self._base_sha256,
                        "state_update_strategy": self.state_update_strategy,
                        "provisional": self.provisional,
                        "state_version": state_version,
                        "last_observed_date": last_observed_date,
                        "last_actual_price": last_actual_price,
                        "updated_at_utc": datetime.now(UTC).isoformat(),
                        "applied_events": applied_events_snapshot,
                    }
                    tmp = self.checkpoint_path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    tmp.replace(self.checkpoint_path)
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"checkpoint_write_failed({type(exc).__name__}: {exc})"
                    errors.append(err_msg)
                    logger.warning("Local checkpoint save failed for %s: %s", self.product_id, err_msg)

            if self._ledger_store is not None and hasattr(self._ledger_store, "save_state_ledger_events"):
                try:
                    self._ledger_store.save_state_ledger_events(
                        package_id=self.package_id,
                        product_id=self.product_id,
                        base_artifact_sha256=self._base_sha256,
                        events=applied_events_snapshot,
                    )
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"ledger_write_failed({type(exc).__name__}: {exc})"
                    errors.append(err_msg)
                    logger.warning(
                        "Persistent state ledger save failed for %s (%s: %s).",
                        self.product_id,
                        type(exc).__name__,
                        exc,
                    )
            with self._lock:
                self._last_persistence_error = "; ".join(errors) if errors else None

    def _replay_events(self, events: list[dict[str, Any]]) -> None:
        ordered = sorted(events, key=lambda e: _parse_iso_dt(str(e["effective_at_local"])))
        deduped: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for ev in ordered:
            key = str(ev.get("event_key") or f"{self.product_id}::{ev['effective_at_local']}")
            if key in seen_keys:
                continue
            if _parse_iso_dt(str(ev["effective_at_local"])) < self._first_valid_dt:
                continue
            seen_keys.add(key)
            deduped.append({**ev, "event_key": key})

        self._applied_events = deduped
        self._applied_keys = seen_keys
        self._state_version = len(deduped)
        if deduped:
            last = deduped[-1]
            self._last_observed_date = str(last["effective_at_local"])
            self._last_actual_price = float(last["actual_price"])
            self._last_exog_values = dict(last["exog_values"])
            self._last_state_update_at = str(last.get("applied_at_utc") or datetime.now(UTC).isoformat())
        else:
            self._last_observed_date = None
            self._last_actual_price = None
            self._last_exog_values = None
            self._last_state_update_at = None

    def _restore_persistent_state(self) -> None:
        restored = False
        if self._ledger_store is not None and hasattr(self._ledger_store, "load_state_ledger_events"):
            try:
                db_events = self._ledger_store.load_state_ledger_events(
                    package_id=self.package_id,
                    product_id=self.product_id,
                    base_artifact_sha256=self._base_sha256,
                )
                if db_events:
                    self._replay_events(db_events)
                    restored = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("E10 ledger load failed (%s: %s).", type(exc).__name__, exc)

        if not restored and self.checkpoint_path is not None and self.checkpoint_path.is_file():
            data = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            if data.get("product_id") != self.product_id:
                raise ValueError(f"E10 checkpoint product mismatch: {data.get('product_id')} != {self.product_id}")
            if data.get("base_artifact_sha256") != self._base_sha256:
                raise ValueError("E10 checkpoint base_artifact_sha256 mismatch.")
            self._replay_events(data.get("applied_events", []))

    def _apply_one_locked(
        self,
        *,
        effective_at_local: str,
        actual_price: float | None,
        exog_values: dict[str, float | None],
        observation_type: str = "actual",
        persist: bool = True,
    ) -> StateUpdateOutcome:
        if observation_type != "actual":
            raise ValueError(
                f"EW1 E10 state update only accepts observation_type='actual', got {observation_type!r}."
            )
        if actual_price is None or not np.isfinite(float(actual_price)) or float(actual_price) <= 0:
            raise ValueError("EW1 E10 state update requires a strictly positive official actual_price.")

        obs_dt = _parse_iso_dt(effective_at_local)
        if obs_dt < self._first_valid_dt:
            raise ValueError(
                f"E10 observation {effective_at_local} predates first valid E10 date ({E10_FIRST_VALID_DATE}); "
                "synthetic E10 history is strictly forbidden."
            )

        event_key = f"{self.product_id}::{effective_at_local}"
        if event_key in self._applied_keys:
            return StateUpdateOutcome(
                product_id=self.product_id,
                effective_at_local=effective_at_local,
                updated=False,
                reason="duplicate_event_ignored",
                state_version=self._state_version,
                applied_events_count=len(self._applied_events),
            )

        if self._last_observed_date is not None and obs_dt < _parse_iso_dt(self._last_observed_date):
            raise ValueError(
                f"Out-of-order E10 observation: {effective_at_local} < {self._last_observed_date}."
            )

        now_iso = datetime.now(UTC).isoformat()
        clean_exog = {
            k: (None if exog_values.get(k) is None else float(exog_values[k]))
            for k in self.exog_cols
        }
        self._applied_events.append({
            "event_key": event_key,
            "effective_at_local": effective_at_local,
            "actual_price": float(actual_price),
            "exog_values": clean_exog,
            "applied_at_utc": now_iso,
        })
        self._applied_keys.add(event_key)
        self._state_version += 1
        self._last_observed_date = effective_at_local
        self._last_actual_price = float(actual_price)
        self._last_exog_values = clean_exog
        self._last_state_update_at = now_iso
        if persist:
            self._save_checkpoint()

        return StateUpdateOutcome(
            product_id=self.product_id,
            effective_at_local=effective_at_local,
            updated=True,
            reason="e10_ew1_state_updated",
            state_version=self._state_version,
            applied_events_count=len(self._applied_events),
        )

    def apply_actual_observation(
        self,
        *,
        effective_at_local: str,
        actual_price: float | None,
        exog_values: dict[str, float | None],
        observation_type: str = "actual",
    ) -> StateUpdateOutcome:
        with self._lock:
            outcome = self._apply_one_locked(
                effective_at_local=effective_at_local,
                actual_price=actual_price,
                exog_values=exog_values,
                observation_type=observation_type,
                persist=False,
            )
        if outcome.updated:
            self._save_checkpoint()
        return outcome

    def sync_actual_observations(
        self,
        observations: Iterable[dict[str, Any]],
        *,
        as_of_utc: datetime | None = None,
    ) -> list[StateUpdateOutcome]:
        """Replay verified actual E10 observations (>= 2025-07-31) in chronological order."""
        cutoff_utc = as_of_utc.astimezone(UTC) if as_of_utc is not None else None
        candidates: list[tuple[datetime, dict[str, Any]]] = []
        for obs in observations:
            if obs.get("observation_type", "actual") != "actual":
                continue
            eff = str(obs.get("effective_at_local") or "").strip()
            if not eff:
                continue
            obs_dt = _parse_iso_dt(eff)
            if obs_dt < self._first_valid_dt:
                continue
            if cutoff_utc is not None and obs_dt > cutoff_utc:
                continue
            candidates.append((obs_dt, obs))

        candidates.sort(key=lambda item: item[0])
        outcomes: list[StateUpdateOutcome] = []
        any_updated = False
        with self._lock:
            for _, obs in candidates:
                outcome = self._apply_one_locked(
                    effective_at_local=str(obs["effective_at_local"]),
                    actual_price=obs.get("actual_price"),
                    exog_values=dict(obs.get("exog_values") or {}),
                    observation_type=str(obs.get("observation_type", "actual")),
                    persist=False,
                )
                outcomes.append(outcome)
                if outcome.updated:
                    any_updated = True
        if any_updated:
            self._save_checkpoint()
        return outcomes

    def rollback_to_version(self, target_version: int) -> int:
        with self._lock:
            if target_version < 0 or target_version > self._state_version:
                raise ValueError(f"Invalid E10 rollback target_version={target_version} (current={self._state_version}).")
            self._replay_events(self._applied_events[:target_version])
            version = self._state_version
        self._save_checkpoint()
        return version

    def forecast_next(self, exog_values: dict[str, float | None]) -> dict[str, Any]:
        """Produce 1-step-ahead E10 EW1 calibrated transfer forecast (read-only, never mutates state)."""
        with self._lock:
            if self._last_actual_price is None or self._last_exog_values is None or self._last_observed_date is None:
                raise RuntimeError(
                    "E10 EW1 state manager has no verified actual E10 observations; "
                    "sync actual E10 observations (>= 2025-07-31) before forecasting."
                )
            x_new = self._scale_row(exog_values)
            x_prev = self._scale_row(self._last_exog_values)
            dx = x_new[0] - x_prev[0]
            yhat = max(1.0, float(self._last_actual_price + float(dx @ self.beta_e10_calibrated)))
            lo = yhat - 1.96 * self.sigma_step
            hi = yhat + 1.96 * self.sigma_step
            return {
                "product_id": self.product_id,
                "y_pred": round(yhat, 2),
                "pi95_low": round(lo, 2),
                "pi95_high": round(hi, 2),
                "state_version": self._state_version,
                "last_observed_date": self._last_observed_date,
                "last_actual_price": self._last_actual_price,
                "state_update_strategy": self.state_update_strategy,
                "provisional": self.provisional,
                "interval_note": "Provisional E10 EW1 calibrated transfer 95% interval (excludes policy uncertainty).",
            }

    def record_last_forecast_diagnostics(
        self,
        *,
        tax_reference_date: str | None,
        tax_adjustment_vnd: float | None,
        baseline_forecast_vnd: float | None,
        final_forecast_vnd: float | None,
    ) -> None:
        with self._lock:
            self._last_forecast_meta = {
                "tax_reference_date": tax_reference_date,
                "tax_adjustment_vnd": tax_adjustment_vnd,
                "baseline_forecast_vnd": baseline_forecast_vnd,
                "final_forecast_vnd": final_forecast_vnd,
            }

    def get_diagnostics(self, *, state_lag_cycles: int = 0) -> dict[str, Any]:
        with self._lock:
            lag = max(0, int(state_lag_cycles))
            if self._last_persistence_error:
                freshness_status = "persistence_error"
            elif self._last_observed_date is None:
                freshness_status = "uninitialized"
            elif lag == 0:
                freshness_status = "up_to_date"
            else:
                freshness_status = "lagging"
            return {
                "product_id": self.product_id,
                "training_cutoff": self.training_cutoff,
                "last_observed_date": self._last_observed_date,
                "last_actual_price": self._last_actual_price,
                "state_version": self._state_version,
                "applied_events_count": len(self._applied_events),
                "state_update_strategy": self.state_update_strategy,
                "state_lag_cycles": lag,
                "model_package_id": self.package_id,
                "last_state_update_at": self._last_state_update_at,
                "tax_reference_date": self._last_forecast_meta.get("tax_reference_date")
                or (self._last_observed_date[:10] if self._last_observed_date else None),
                "tax_adjustment_vnd": self._last_forecast_meta.get("tax_adjustment_vnd"),
                "baseline_forecast_vnd": self._last_forecast_meta.get("baseline_forecast_vnd"),
                "final_forecast_vnd": self._last_forecast_meta.get("final_forecast_vnd"),
                "state_freshness_status": freshness_status,
                "persistence_error": self._last_persistence_error,
                "provisional": self.provisional,
            }

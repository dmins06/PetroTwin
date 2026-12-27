"""Thread-safe, idempotent, restart-deterministic W4 SARIMAX State Update Manager.

Enforces production W4 invariants:
1. Updates Kalman state via `.append(..., refit=False)` ONLY when a verified official
   ACTUAL retail price (`actual_price > 0`, `observation_type == 'actual'`) arrives.
2. NEVER refits SARIMAX parameters outside scheduled periodic refits.
3. NEVER appends the same `(product_id, effective_at_local)` cycle twice (idempotent).
4. NEVER accepts predicted/synthetic prices or market-only updates without an actual target.
5. Persists a versioned JSON checkpoint ledger so container restarts (e.g. Render) replay
   exact actual observations deterministically (`0.0` prediction drift) and support rollback.
6. Protects concurrent requests with an RLock (zero race conditions).
"""

from __future__ import annotations

import hashlib
import json
import threading
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np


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
    ) -> None:
        self.bundle_path = Path(bundle_path)
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path is not None else None
        self._lock = threading.RLock()
        self._base_sha256 = hashlib.sha256(self.bundle_path.read_bytes()).hexdigest()
        self._base_bundle = joblib.load(self.bundle_path)
        self.product_id: str = str(self._base_bundle["product_id"])
        self.exog_cols: list[str] = list(self._base_bundle["exog_cols"])
        self.medians: dict[str, float] = dict(self._base_bundle["medians"])
        self.scaler = self._base_bundle["scaler"]

        self._res = self._base_bundle["fitted_result"]
        self._state_version: int = 0
        self._applied_events: list[dict[str, Any]] = []
        self._applied_keys: set[str] = set()

        if self.checkpoint_path is not None and self.checkpoint_path.is_file():
            self._restore_from_checkpoint()

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def applied_events_count(self) -> int:
        with self._lock:
            return len(self._applied_events)

    def _scale_row(self, exog_values: dict[str, float | None]) -> np.ndarray:
        row = []
        for col in self.exog_cols:
            raw = exog_values.get(col)
            val = float(raw) if (raw is not None and np.isfinite(float(raw))) else float(self.medians.get(col, 0.0))
            row.append(val)
        return self.scaler.transform(np.array([row], dtype=float))

    def _save_checkpoint(self) -> None:
        if self.checkpoint_path is None:
            return
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "product_id": self.product_id,
            "base_artifact_sha256": self._base_sha256,
            "state_version": self._state_version,
            "updated_at_utc": datetime.now(UTC).isoformat(),
            "applied_events": self._applied_events,
        }
        tmp = self.checkpoint_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.checkpoint_path)

    def _replay_events(self, events: list[dict[str, Any]]) -> None:
        """Deterministically rebuild Kalman state from frozen base bundle + ordered actuals."""
        fresh_bundle = joblib.load(self.bundle_path)
        cur_res = fresh_bundle["fitted_result"]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for ev in events:
                x_scaled = self._scale_row(ev["exog_values"])
                cur_res = cur_res.append(
                    endog=np.array([float(ev["actual_price"])], dtype=float),
                    exog=x_scaled,
                    refit=False,
                )
        self._res = cur_res
        self._applied_events = list(events)
        self._applied_keys = {ev["event_key"] for ev in events}
        self._state_version = len(events)

    def _restore_from_checkpoint(self) -> None:
        assert self.checkpoint_path is not None
        data = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        if data.get("product_id") != self.product_id:
            raise ValueError(f"Checkpoint product mismatch: {data.get('product_id')} != {self.product_id}")
        if data.get("base_artifact_sha256") != self._base_sha256:
            raise ValueError("Checkpoint base_artifact_sha256 mismatch; refusing incompatible state restore.")
        self._replay_events(data.get("applied_events", []))

    def apply_actual_observation(
        self,
        *,
        effective_at_local: str,
        actual_price: float | None,
        exog_values: dict[str, float | None],
        observation_type: str = "actual",
    ) -> StateUpdateOutcome:
        """Apply one verified official actual observation via W4 `.append(..., refit=False)`."""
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

        event_key = f"{self.product_id}::{effective_at_local}"
        with self._lock:
            if event_key in self._applied_keys:
                return StateUpdateOutcome(
                    product_id=self.product_id,
                    effective_at_local=effective_at_local,
                    updated=False,
                    reason="duplicate_event_ignored",
                    state_version=self._state_version,
                    applied_events_count=len(self._applied_events),
                )

            x_scaled = self._scale_row(exog_values)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self._res = self._res.append(
                    endog=np.array([float(actual_price)], dtype=float),
                    exog=x_scaled,
                    refit=False,
                )

            self._applied_events.append({
                "event_key": event_key,
                "effective_at_local": effective_at_local,
                "actual_price": float(actual_price),
                "exog_values": {k: (None if exog_values.get(k) is None else float(exog_values[k])) for k in self.exog_cols},
                "applied_at_utc": datetime.now(UTC).isoformat(),
            })
            self._applied_keys.add(event_key)
            self._state_version += 1
            self._save_checkpoint()

            return StateUpdateOutcome(
                product_id=self.product_id,
                effective_at_local=effective_at_local,
                updated=True,
                reason="state_updated_refit_false",
                state_version=self._state_version,
                applied_events_count=len(self._applied_events),
            )

    def rollback_to_version(self, target_version: int) -> int:
        """Roll back state deterministically to any previous checkpoint version (0 = base bundle)."""
        with self._lock:
            if target_version < 0 or target_version > self._state_version:
                raise ValueError(f"Invalid rollback target_version={target_version} (current={self._state_version}).")
            self._replay_events(self._applied_events[:target_version])
            self._save_checkpoint()
            return self._state_version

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
                "interval_note": "Conditional SARIMAX 95% prediction interval (excludes unquantified policy uncertainty).",
            }

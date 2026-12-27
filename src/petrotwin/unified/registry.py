"""Collector Registry and Unified Ingestion Orchestrator for PetroTwin V2."""

from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

logger = logging.getLogger("petrotwin.unified.registry")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class SourceSpec:
    """Declarative specification of one registered PetroTwin V2 data source."""

    source_id: str
    domain: str  # market | domestic_fuel | fx | tax
    required: bool
    raw_path: str
    supports_backfill: bool
    timeout_seconds: float = 30.0
    max_retries: int = 2
    base_backoff_seconds: float = 1.0
    rate_limit_seconds: float = 0.0
    runner: Callable[..., dict[str, Any]] | None = None


@dataclass
class SourceRunOutcome:
    """Structured outcome of executing one registered collector."""

    source_id: str
    status: str  # ok | failed | skipped | dry_run
    required: bool
    attempts: int
    duration_seconds: float
    new_records: int = 0
    error: str | None = None
    checkpoint_ts: str | None = None


class CollectorRegistry:
    """Central registry for all 8 PetroTwin V2 data sources."""

    def __init__(self) -> None:
        self._specs: dict[str, SourceSpec] = {}

    def register(self, spec: SourceSpec) -> None:
        self._specs[spec.source_id] = spec

    def get(self, source_id: str) -> SourceSpec:
        if source_id not in self._specs:
            raise KeyError(f"Unknown registered source: {source_id!r}")
        return self._specs[source_id]

    def list_sources(self) -> list[SourceSpec]:
        return list(self._specs.values())

    def source_ids(self) -> list[str]:
        return list(self._specs.keys())


def _default_brent_runner(*, mode: str, start_date: date | None, end_date: date | None, dry_run: bool) -> dict[str, Any]:
    from petrotwin.collectors import brent
    if mode == "backfill":
        rows = brent.backfill(start_date=start_date, end_date=end_date, dry_run=dry_run)
        return {"new_records": len(rows)}
    if dry_run:
        rows = brent.backfill(start_date=start_date, end_date=end_date, dry_run=True)
        return {"new_records": len(rows)}
    return {"new_records": brent.run()}


def _default_wti_runner(*, mode: str, start_date: date | None, end_date: date | None, dry_run: bool) -> dict[str, Any]:
    from petrotwin.collectors import wti
    rows = wti.backfill(start_date=start_date or date(2018, 8, 21), end_date=end_date, dry_run=dry_run)
    return {"new_records": len(rows)}


def _default_fx_runner(*, mode: str, start_date: date | None, end_date: date | None, dry_run: bool) -> dict[str, Any]:
    from petrotwin.collectors import fx
    if mode == "backfill" or dry_run:
        res = fx.backfill(start_date=start_date, end_date=end_date, dry_run=dry_run)
        return {"new_records": len(res.get("recovered_rows", []))}
    return {"new_records": fx.run()}


def _default_fuel_runner(*, mode: str, start_date: date | None, end_date: date | None, dry_run: bool) -> dict[str, Any]:
    from petrotwin.collectors import comeco
    if dry_run:
        code = comeco.check_only()
        if code != 0:
            raise RuntimeError("COMECO check_only returned non-zero status")
        return {"new_records": 0}
    return {"new_records": comeco.run()}


def _default_tax_runner(*, mode: str, start_date: date | None, end_date: date | None, dry_run: bool) -> dict[str, Any]:
    from petrotwin.taxes.normalizer import load_raw_tax_policies, load_sources_catalog, normalize_policies
    root = Path(__file__).resolve().parents[3]
    r_tax = root / "data" / "raw" / "taxes"
    sources = load_sources_catalog(r_tax)
    known = {s["document_number"] for s in sources if s.get("document_number")}
    policies = normalize_policies(load_raw_tax_policies(r_tax), known_source_docs=known)
    return {"new_records": 0, "verified_policies": sum(1 for p in policies if p["verification_status"] == "verified")}


def build_default_registry() -> CollectorRegistry:
    """Create the default PetroTwin V2 registry covering all 8 data sources."""
    reg = CollectorRegistry()
    reg.register(SourceSpec("vietnam_fuel", "domestic_fuel", True, "data/raw/comeco_fuel_prices.csv", False, runner=_default_fuel_runner))
    reg.register(SourceSpec("usd_vnd", "fx", True, "data/raw/usd_vnd_rates.csv", True, runner=_default_fx_runner))
    reg.register(SourceSpec("brent", "market", True, "data/raw/brent_crude_prices.csv", True, runner=_default_brent_runner))
    reg.register(SourceSpec("wti", "market", True, "data/raw/wti_crude_prices.csv", True, runner=_default_wti_runner))
    reg.register(SourceSpec("tax_vat", "tax", True, "data/raw/taxes/vat_rates.csv", False, runner=_default_tax_runner))
    reg.register(SourceSpec("tax_ept", "tax", True, "data/raw/taxes/environmental_tax_rates.csv", False, runner=_default_tax_runner))
    reg.register(SourceSpec("tax_sct", "tax", True, "data/raw/taxes/special_consumption_tax_rates.csv", False, runner=_default_tax_runner))
    reg.register(SourceSpec("tax_import_duty", "tax", True, "data/raw/taxes/import_duty_rates.csv", False, runner=_default_tax_runner))
    return reg


def load_checkpoint(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"completed_sources": {}, "updated_at_utc": None}
    return json.loads(path.read_text(encoding="utf-8"))


def save_checkpoint(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def run_ingestion(
    registry: CollectorRegistry,
    *,
    mode: str = "update",
    selected_sources: Sequence[str] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    dry_run: bool = False,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    max_workers: int = 4,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Execute registered collectors with exponential backoff, isolation, and optional checkpoint resume."""
    targets = [registry.get(s) for s in selected_sources] if selected_sources else registry.list_sources()
    ckpt = load_checkpoint(checkpoint_path) if (checkpoint_path and resume) else {"completed_sources": {}}
    completed_prev = ckpt.get("completed_sources") or {}

    def _run_one(spec: SourceSpec) -> SourceRunOutcome:
        if resume and spec.source_id in completed_prev:
            return SourceRunOutcome(
                source_id=spec.source_id,
                status="skipped",
                required=spec.required,
                attempts=0,
                duration_seconds=0.0,
                checkpoint_ts=completed_prev[spec.source_id],
            )
        if spec.runner is None:
            return SourceRunOutcome(spec.source_id, "skipped", spec.required, 0, 0.0)

        t0 = time.monotonic()
        last_err: str | None = None
        for attempt in range(1, spec.max_retries + 2):
            try:
                if spec.rate_limit_seconds > 0 and attempt > 1:
                    sleep_fn(spec.rate_limit_seconds)
                res = spec.runner(mode=mode, start_date=start_date, end_date=end_date, dry_run=dry_run)
                dur = round(time.monotonic() - t0, 4)
                return SourceRunOutcome(
                    source_id=spec.source_id,
                    status="dry_run" if dry_run else "ok",
                    required=spec.required,
                    attempts=attempt,
                    duration_seconds=dur,
                    new_records=int((res or {}).get("new_records", 0)),
                    checkpoint_ts=_utcnow_iso(),
                )
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt <= spec.max_retries:
                    delay = spec.base_backoff_seconds * (2 ** (attempt - 1))
                    if delay > 0:
                        sleep_fn(delay)
        dur = round(time.monotonic() - t0, 4)
        return SourceRunOutcome(
            source_id=spec.source_id,
            status="failed",
            required=spec.required,
            attempts=spec.max_retries + 1,
            duration_seconds=dur,
            error=last_err,
        )

    outcomes: list[SourceRunOutcome] = []
    workers = max(1, min(max_workers, len(targets) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, sp): sp for sp in targets}
        for fut in as_completed(futs):
            outcomes.append(fut.result())

    outcomes.sort(key=lambda o: o.source_id)

    if checkpoint_path and not dry_run:
        for o in outcomes:
            if o.status == "ok" and o.checkpoint_ts:
                completed_prev[o.source_id] = o.checkpoint_ts
        save_checkpoint(checkpoint_path, {"completed_sources": completed_prev, "updated_at_utc": _utcnow_iso()})

    failed_required = [o.source_id for o in outcomes if o.status == "failed" and o.required]
    return {
        "mode": mode,
        "dry_run": dry_run,
        "overall_status": "failed" if failed_required else "ok",
        "failed_required_sources": failed_required,
        "outcomes": [asdict(o) for o in outcomes],
    }

import type { LoggedForecastRow, OfficialPricePoint } from "./types";

export interface MarketMetricSnapshot {
  latestValue: number | null;
  previousValue: number | null;
  delta: number | null;
  deltaPct: number | null;
  observationDate: string | null;
}

export interface MarketForecastTableRow {
  forecastId: string;
  targetEffectiveAtLocal: string;
  forecastedAtUtc: string;
  actualPrice: number | null;
  predictedPrice: number;
  errorValue: number | null;
  modelVersion: string;
  status: string;
}

function normalizeDateKey(ts: string | null | undefined): string | null {
  if (!ts) return null;
  const trimmed = ts.trim();
  if (trimmed.length >= 10) return trimmed.slice(0, 10);
  return trimmed || null;
}

/**
 * Compute latest market indicator value and real delta vs previous distinct observation
 * using only real backend/historical observations (never fabricated values).
 */
export function computeMarketMetricSnapshot(params: {
  official: OfficialPricePoint[];
  forecasts: LoggedForecastRow[];
  latestValue: number | null | undefined;
  latestDate: string | null | undefined;
  field: "brent_usd_per_barrel" | "usd_vnd_rate";
}): MarketMetricSnapshot {
  const { official, forecasts, latestValue, latestDate, field } = params;
  const byDate = new Map<string, { tsMs: number; value: number; dateStr: string }>();

  for (const row of official) {
    const val = row[field];
    if (val === null || val === undefined || !Number.isFinite(val)) continue;
    const key = normalizeDateKey(row.effective_at_local);
    const ms = Date.parse(row.effective_at_local);
    if (!key || !Number.isFinite(ms)) continue;
    byDate.set(key, { tsMs: ms, value: val, dateStr: key });
  }

  for (const row of forecasts) {
    const val = row[field];
    if (val === null || val === undefined || !Number.isFinite(val)) continue;
    const rawTs = row.forecasted_at_utc || row.target_effective_at_local;
    const key = normalizeDateKey(rawTs);
    const ms = Date.parse(rawTs);
    if (!key || !Number.isFinite(ms)) continue;
    const existing = byDate.get(key);
    if (!existing || ms >= existing.tsMs) {
      byDate.set(key, { tsMs: ms, value: val, dateStr: key });
    }
  }

  const hasLatest = latestValue !== null && latestValue !== undefined && Number.isFinite(latestValue);
  if (hasLatest) {
    const key = normalizeDateKey(latestDate) ?? "latest";
    const parsedMs = latestDate ? Date.parse(latestDate) : Number.MAX_SAFE_INTEGER;
    byDate.set(key, {
      tsMs: Number.isFinite(parsedMs) ? parsedMs : Number.MAX_SAFE_INTEGER,
      value: latestValue,
      dateStr: normalizeDateKey(latestDate) ?? "",
    });
  }

  const sorted = [...byDate.values()].sort((a, b) => a.tsMs - b.tsMs);
  if (sorted.length === 0) {
    return {
      latestValue: hasLatest ? latestValue : null,
      previousValue: null,
      delta: null,
      deltaPct: null,
      observationDate: normalizeDateKey(latestDate),
    };
  }

  const latest = sorted[sorted.length - 1];
  const prev = sorted.length >= 2 ? sorted[sorted.length - 2] : null;
  const resolvedLatest = hasLatest ? latestValue : latest.value;
  const resolvedDate = normalizeDateKey(latestDate) ?? (latest.dateStr || null);

  if (!prev || prev.value === 0) {
    return {
      latestValue: resolvedLatest,
      previousValue: prev ? prev.value : null,
      delta: null,
      deltaPct: null,
      observationDate: resolvedDate,
    };
  }

  const delta = resolvedLatest - prev.value;
  const deltaPct = (delta / prev.value) * 100;

  return {
    latestValue: resolvedLatest,
    previousValue: prev.value,
    delta,
    deltaPct,
    observationDate: resolvedDate,
  };
}

/**
 * Resolve each persisted forecast row against official actuals so that 1-step
 * forecasts issued before an extraordinary off-cycle adjustment (e.g. Jan 1 00:00
 * statutory tax change) display the intervening actual period, actual price, and
 * reconciled status instead of staying stuck as PENDING_ACTUAL on the later Thursday.
 */
export function resolveLoggedForecastRows(
  forecasts: LoggedForecastRow[],
  official: OfficialPricePoint[]
): LoggedForecastRow[] {
  const actualsByProduct = new Map<
    string,
    Array<{ tsMs: number; effectiveAtLocal: string; price: number }>
  >();

  for (const pt of official) {
    if (!Number.isFinite(pt.price_value)) continue;
    const tsMs = Date.parse(pt.effective_at_local);
    if (!Number.isFinite(tsMs)) continue;
    const bucket = actualsByProduct.get(pt.product_id) ?? [];
    bucket.push({ tsMs, effectiveAtLocal: pt.effective_at_local, price: pt.price_value });
    actualsByProduct.set(pt.product_id, bucket);
  }
  for (const bucket of actualsByProduct.values()) {
    bucket.sort((a, b) => a.tsMs - b.tsMs);
  }

  return forecasts.map((row) => {
    let effectiveTarget = row.actual_effective_at_local || row.target_effective_at_local;
    let matchedActual: number | null =
      row.actual_price !== null && Number.isFinite(row.actual_price) ? row.actual_price : null;
    let resolvedStatus = row.status;

    if (!row.actual_effective_at_local && (row.horizon ?? 1) === 1 && row.latest_domestic_effective_at_local) {
      const baseMs = Date.parse(row.latest_domestic_effective_at_local);
      const targetMs = Date.parse(row.target_effective_at_local);
      if (Number.isFinite(baseMs) && Number.isFinite(targetMs) && baseMs < targetMs) {
        const productActuals = actualsByProduct.get(row.product_id) ?? [];
        const intervening = productActuals.find((a) => a.tsMs > baseMs && a.tsMs < targetMs);
        if (intervening) {
          effectiveTarget = intervening.effectiveAtLocal;
          if (matchedActual === null) {
            matchedActual = intervening.price;
          }
          if (resolvedStatus === "pending_actual") {
            resolvedStatus = "reconciled";
          }
        }
      }
    }

    if (
      effectiveTarget === row.target_effective_at_local &&
      matchedActual === row.actual_price &&
      resolvedStatus === row.status
    ) {
      return row;
    }

    const absError =
      matchedActual !== null && Number.isFinite(row.scenario_no_bog)
        ? Math.abs(row.scenario_no_bog - matchedActual)
        : row.abs_error;

    return {
      ...row,
      target_effective_at_local: effectiveTarget,
      actual_effective_at_local:
        row.actual_effective_at_local ?? (matchedActual !== null ? effectiveTarget : null),
      actual_price: matchedActual,
      abs_error: absError,
      status: resolvedStatus,
    };
  });
}

/**
 * Build newest-first forecast history rows for a specific product_id,
 * matching actual official prices when available and computing signed error.
 */
export function buildMarketForecastTableRows(params: {
  forecasts: LoggedForecastRow[];
  official: OfficialPricePoint[];
  productId: string;
}): MarketForecastTableRow[] {
  const { forecasts, official, productId } = params;

  const actualByDay = new Map<string, number>();
  for (const pt of official) {
    if (pt.product_id !== productId || !Number.isFinite(pt.price_value)) continue;
    const key = normalizeDateKey(pt.effective_at_local);
    if (key) {
      actualByDay.set(key, pt.price_value);
    }
  }

  const productForecasts = forecasts.filter(
    (row) => row.product_id === productId && Number.isFinite(row.scenario_no_bog)
  );
  const resolved = resolveLoggedForecastRows(productForecasts, official);

  return resolved
    .map((row) => {
      let matchedActual: number | null =
        row.actual_price !== null && Number.isFinite(row.actual_price) ? row.actual_price : null;
      if (matchedActual === null) {
        const targetKey = normalizeDateKey(row.target_effective_at_local);
        matchedActual = targetKey ? (actualByDay.get(targetKey) ?? null) : null;
      }

      const errorValue = matchedActual !== null ? row.scenario_no_bog - matchedActual : null;
      return {
        forecastId: row.forecast_id,
        targetEffectiveAtLocal: row.target_effective_at_local,
        forecastedAtUtc: row.forecasted_at_utc,
        actualPrice: matchedActual,
        predictedPrice: row.scenario_no_bog,
        errorValue,
        modelVersion: row.model_version,
        status: row.status,
      };
    })
    .sort((a, b) => {
      const fa = Date.parse(a.forecastedAtUtc);
      const fb = Date.parse(b.forecastedAtUtc);
      if (Number.isFinite(fa) && Number.isFinite(fb) && fa !== fb) {
        return fb - fa;
      }
      return b.targetEffectiveAtLocal.localeCompare(a.targetEffectiveAtLocal);
    });
}

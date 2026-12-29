"use client";

import Image from "next/image";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw, Sparkles } from "lucide-react";
import {
  GlassActionButton,
  GlassButton,
  GlassCard,
  GlassTabs,
  setGlassTempo,
} from "@/components/liquid-glass";
import { Checkbox } from "@/components/liquid-glass/controls/Checkbox";
import { RangeSlider } from "@/components/liquid-glass/controls/RangeSlider";
import { Switch } from "@/components/liquid-glass/controls/Switch";
import { GlassInput } from "@/components/liquid-glass/glass-input";
import { GlassSelect } from "@/components/liquid-glass/glass-select";
import { petroTwinApi, PetroTwinApiError } from "@/lib/api";
import {
  formatDelta,
  formatPct,
  formatShortTime,
  formatVnd,
  TARGET_PRODUCTS,
} from "@/lib/format";
import { getProductLabel, UI_TEXT, type Locale, type ThemeMode } from "@/lib/i18n";
import type {
  ForecastHistoryResponse,
  ForecastRequest,
  ForecastResponse,
  HealthResponse,
  LoggedForecastRow,
  MonitoringMetricsResponse,
  ProductForecastItem,
  ProductsOverviewResponse,
  ReadyResponse,
  ReconciliationHistoryResponse,
  StatusResponse,
} from "@/lib/types";
import { MarketTerminalView } from "./MarketTerminalView";
import {
  formatTaxPrimaryValue,
  resolveEffectiveImportDuty,
  TaxIntelligenceSection,
} from "./TaxIntelligenceSection";
import { MetricCard } from "./MetricCard";
import {
  MLOpsMonitoringView,
  ModelPerformanceView,
  SystemHealthView,
} from "./MonitoringTables";
import { PriceChart } from "./PriceChart";
import {
  EmptyPanel,
  ErrorPanel,
  FallbackBanner,
  LoadingPanel,
} from "./StatePanels";
import { NAV_ITEMS, type SectionId, TradingSidebar } from "./TradingSidebar";

function loggedRowToForecastItem(row: LoggedForecastRow): ProductForecastItem {
  const withBogAvailable = row.scenario_with_bog !== null && Number.isFinite(row.scenario_with_bog);
  return {
    forecast_id: row.forecast_id,
    product_id: row.product_id,
    horizon: row.horizon ?? 1,
    unit_code: row.unit_code || "VND/liter",
    target_effective_at_local: row.target_effective_at_local,
    latest_domestic_price: row.latest_domestic_price ?? null,
    used_fallback: false,
    fallback_reason: null,
    component_status: {
      price: "available",
      bog_probability: row.bog_probability !== null ? "available" : "unavailable",
      bog_scenario: withBogAvailable ? "available" : "unavailable",
      explanation: row.explanation?.status === "available" ? "available" : "unavailable",
    },
    scenario_no_bog: {
      predicted_price: row.scenario_no_bog,
      unit_code: row.unit_code || "VND/liter",
      model_version: row.model_version,
      model_role: row.model_role,
    },
    scenario_with_bog: {
      available: withBogAvailable,
      predicted_price: row.scenario_with_bog,
      assumed_bog_amount: row.assumed_bog_amount,
      scenario_delta: row.scenario_delta ?? null,
      unit_code: row.unit_code || "VND/liter",
      assumption_note: withBogAvailable
        ? "Logged illustrative conditional BOG scenario (non-causal, not officially verified)."
        : "With-BOG scenario was not activated or unavailable for this logged forecast.",
    },
    bog_probability: {
      p_spend: row.bog_probability,
      p_no_spend: row.bog_probability !== null ? 1 - row.bog_probability : null,
      threshold: 0.5,
      predicted_label: row.bog_predicted_label ?? null,
      confidence_band: "logged",
      calibration_verified: false,
      provisional_note: "Logged provisional binary P(SPEND) record (calibration_verified=false).",
    },
    explanation: row.explanation ?? null,
  };
}

export function PetroTwinWorkspace() {
  const [locale, setLocale] = useState<Locale>("vi");
  const [theme, setTheme] = useState<ThemeMode>("dark");
  const [section, setSection] = useState<SectionId>("overview");
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(false);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState<boolean>(false);
  const [selectedProduct, setSelectedProduct] = useState<string>(TARGET_PRODUCTS[1]);
  const modelRole = "primary" as const;
  const [brentOverride, setBrentOverride] = useState<string>("");
  const [wtiOverride, setWtiOverride] = useState<string>("");
  const [fxOverride, setFxOverride] = useState<string>("");
  const [isSimulatedResult, setIsSimulatedResult] = useState<boolean>(false);
  const [persistToLog, setPersistToLog] = useState<boolean>(false);
  const autoForecastedRef = useRef(false);
  const isSimulatedResultRef = useRef(false);

  const t = UI_TEXT[locale];
  const numberLocale = locale === "en" ? "en-US" : "vi-VN";

  useEffect(() => {
    setGlassTempo("quick");
    try {
      const savedLocale = window.localStorage.getItem("petrotwin_locale");
      if (savedLocale === "vi" || savedLocale === "en") setLocale(savedLocale);
      const savedTheme = window.localStorage.getItem("petrotwin_theme");
      if (savedTheme === "dark" || savedTheme === "light") setTheme(savedTheme);
    } catch {
      // Ignore storage access errors in restricted environments
    }
  }, []);

  useEffect(() => {
    const isDark = theme === "dark";
    document.documentElement.classList.toggle("dark", isDark);
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("petrotwin_theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = locale;
    try {
      window.localStorage.setItem("petrotwin_locale", locale);
    } catch {
      // ignore
    }
  }, [locale]);

  const [loading, setLoading] = useState(true);
  const [wakingUp, setWakingUp] = useState(false);
  const [forecasting, setForecasting] = useState(false);
  const [reconciling, setReconciling] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [readyInfo, setReadyInfo] = useState<{
    ok: boolean;
    status: number;
    body: ReadyResponse;
  } | null>(null);
  const [statusData, setStatusData] = useState<StatusResponse | null>(null);
  const [productsData, setProductsData] = useState<ProductsOverviewResponse | null>(null);
  const [forecastBatch, setForecastBatch] = useState<ForecastResponse | null>(null);
  const [spotlightCrude, setSpotlightCrude] = useState<{
    wti_spot: number | null;
    wti_date: string | null;
    brent_wti_spread: number | null;
  } | null>(null);
  const [spotlightTax, setSpotlightTax] = useState<{
    vat: string;
    ept: string;
    sct: string;
    imp: string;
  } | null>(null);

  useEffect(() => {
    let active = true;
    petroTwinApi
      .getCrudeOilMarket(14)
      .then((res) => {
        if (active) {
          setSpotlightCrude({
            wti_spot: res.latest.wti_spot,
            wti_date: res.latest.wti_date,
            brent_wti_spread: res.latest.brent_wti_spread,
          });
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    let todayIso: string;
    try {
      todayIso = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Ho_Chi_Minh",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(new Date());
    } catch {
      todayIso = new Date(Date.now() + 7 * 60 * 60 * 1000).toISOString().slice(0, 10);
    }
    petroTwinApi
      .getTaxPolicy(selectedProduct, todayIso)
      .then((res) => {
        if (!active) return;
        const s = res.snapshot;
        setSpotlightTax({
          vat: formatTaxPrimaryValue(s.vat, locale),
          ept: formatTaxPrimaryValue(s.ept, locale),
          sct: formatTaxPrimaryValue(s.sct, locale),
          imp: formatTaxPrimaryValue(resolveEffectiveImportDuty(s), locale),
        });
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [selectedProduct, locale]);
  const [selectedLoggedRow, setSelectedLoggedRow] = useState<LoggedForecastRow | null>(null);
  const [historyFilter, setHistoryFilter] = useState<"all" | "reconciled" | "pending" | "backtest">("all");
  const [historyPage, setHistoryPage] = useState<number>(1);
  const [includeBacktest, setIncludeBacktest] = useState<boolean>(true);
  const [backtestRows, setBacktestRows] = useState<LoggedForecastRow[]>([]);
  const [backtestSummary, setBacktestSummary] = useState<{
    count: number;
    eval_count?: number;
    fallback_excluded?: number;
    mae: number | null;
    rmse: number | null;
    mape: number | null;
    bias?: number | null;
    error_std?: number | null;
    p90_abs_error?: number | null;
    max_abs_error?: number | null;
    rmse_mae_ratio?: number | null;
    naive_mae?: number | null;
    mae_skill_pct?: number | null;
    directional_accuracy?: number | null;
    dir_hits?: number;
    dir_total?: number;
    turning_point_accuracy?: number | null;
    lag0_corr?: number | null;
    lag1_corr?: number | null;
  } | null>(null);
  const [v3Benchmark, setV3Benchmark] = useState<import("@/lib/types").V3BenchmarkResponse | null>(null);
  const [historyData, setHistoryData] = useState<ForecastHistoryResponse | null>(null);
  const [metricsData, setMetricsData] = useState<MonitoringMetricsResponse | null>(null);
  const [reconcileHistory, setReconcileHistory] = useState<ReconciliationHistoryResponse | null>(
    null
  );

    const loadCoreData = useCallback(async () => {
    setLoading(true);
    setWakingUp(false);
    setErrorMsg(null);
    const wakeTimer = window.setTimeout(() => {
      setWakingUp(true);
    }, 5000);
    try {
      // Wake up Render Free backend first with a single /health call before fanning out
      const h = await petroTwinApi.wakeUpHealth();
      setHealth(h);
      const [r, s, p, m, rh] = await Promise.all([
        petroTwinApi.getReady(),
        petroTwinApi.getStatus(),
        petroTwinApi.getProducts(),
        petroTwinApi.getMonitoringMetrics(),
        petroTwinApi.getReconciliationHistory(50),
      ]);
      setReadyInfo(r);
      setStatusData(s);
      setProductsData(p);
      setMetricsData(m);
      setReconcileHistory(rh);
      setLastUpdated(new Date().toISOString());
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `${err.code} (${err.statusCode}): ${err.message}`
          : "Unable to connect to PetroTwin FastAPI backend."
      );
    } finally {
      window.clearTimeout(wakeTimer);
      setWakingUp(false);
      setLoading(false);
    }
  }, []);

  const loadProductHistory = useCallback(async (pid: string) => {
    const [histRes, btRes, v3Res] = await Promise.allSettled([
      petroTwinApi.getForecastHistory(pid, 1000, 2000),
      petroTwinApi.getBacktestForecasts(pid),
      petroTwinApi.getV3Benchmark(pid),
    ]);
    if (histRes.status === "fulfilled") {
      setHistoryData(histRes.value);
    } else {
      setHistoryData(null);
    }
    if (btRes.status === "fulfilled") {
      setBacktestRows(btRes.value.rows ?? []);
      setBacktestSummary(btRes.value.summary ?? null);
    } else {
      setBacktestRows([]);
      setBacktestSummary(null);
    }
    if (v3Res.status === "fulfilled") {
      setV3Benchmark(v3Res.value);
    } else {
      setV3Benchmark(null);
    }
  }, []);

  const combinedForecasts = useMemo(() => {
    const liveRows = historyData?.continuous_forecasts ?? [];
    if (!includeBacktest) return liveRows;
    return [...backtestRows, ...liveRows];
  }, [historyData, backtestRows, includeBacktest]);

  const combinedOfficial = useMemo(() => {
    const base = historyData?.official_actuals ?? [];
    if (!backtestRows.length) return base;
    const seenDates = new Set(base.map((p) => p.effective_at_local.slice(0, 10)));
    const maxBaseDate = base.reduce(
      (max, p) => (p.effective_at_local.slice(0, 10) > max ? p.effective_at_local.slice(0, 10) : max),
      ""
    );
    const extras: typeof base = [];
    for (const r of backtestRows) {
      if (r.actual_price === null || r.actual_price === undefined) continue;
      const d = r.target_effective_at_local.slice(0, 10);
      if (d > maxBaseDate && !seenDates.has(d)) {
        seenDates.add(d);
        extras.push({
          effective_at_local: r.target_effective_at_local,
          product_id: r.product_id,
          price_value: r.actual_price,
          brent_usd_per_barrel: null,
          usd_vnd_rate: null,
        });
      }
    }
    return extras.length > 0 ? [...base, ...extras] : base;
  }, [historyData, backtestRows]);

  const baseBrent = productsData?.latest_market.brent_usd_per_barrel ?? null;
  const baseFx = productsData?.latest_market.usd_vnd_rate ?? null;

  const parsedBrentOverride = useMemo(() => {
    const trimmed = brentOverride.trim();
    if (!trimmed) return null;
    const num = Number(trimmed);
    return Number.isFinite(num) && num > 0 ? num : null;
  }, [brentOverride]);

  const parsedFxOverride = useMemo(() => {
    const trimmed = fxOverride.trim();
    if (!trimmed) return null;
    const num = Number(trimmed);
    return Number.isFinite(num) && num > 0 ? num : null;
  }, [fxOverride]);

  const effectiveBrent = parsedBrentOverride ?? baseBrent;
  const effectiveFx = parsedFxOverride ?? baseFx;

  const brentShock = useMemo(() => {
    if (parsedBrentOverride === null || baseBrent === null) return 0;
    return Math.max(-15, Math.min(15, Math.round(parsedBrentOverride - baseBrent)));
  }, [parsedBrentOverride, baseBrent]);

  const fxShock = useMemo(() => {
    if (parsedFxOverride === null || baseFx === null) return 0;
    return Math.max(-1000, Math.min(1000, Math.round((parsedFxOverride - baseFx) / 100) * 100));
  }, [parsedFxOverride, baseFx]);

  const runLiveForecast = useCallback(async () => {
    setForecasting(true);
    setErrorMsg(null);
    try {
      const payload: ForecastRequest = {
        product_ids: [...TARGET_PRODUCTS],
        model_role: modelRole,
        persist_to_log: persistToLog,
        trigger_source: "nextjs_terminal_manual",
      };
      const brentNum = parsedBrentOverride;
      const wtiNum = wtiOverride.trim() ? Number(wtiOverride.trim()) : null;
      const validWti = wtiNum !== null && Number.isFinite(wtiNum) && wtiNum > 0 ? wtiNum : null;
      const fxNum = parsedFxOverride;
      const usedOverride = brentNum !== null || validWti !== null || fxNum !== null;
      if (brentNum !== null) {
        payload.brent_usd_per_barrel = brentNum;
        payload.brent_observation_date =
          productsData?.latest_market.brent_observation_date ?? undefined;
      }
      if (validWti !== null) {
        payload.wti_usd_per_barrel = validWti;
        payload.wti_observation_date = spotlightCrude?.wti_date ?? undefined;
      }
      if (fxNum !== null) {
        payload.usd_vnd_rate = fxNum;
        payload.fx_observation_date =
          productsData?.latest_market.fx_observation_date ?? undefined;
      }
      const res = await petroTwinApi.createForecast(payload);
      setForecastBatch(res);
      setSelectedLoggedRow(null);
      setIsSimulatedResult(usedOverride);
      isSimulatedResultRef.current = usedOverride;
      setLastUpdated(res.forecasted_at_utc);
      if (persistToLog) {
        await loadProductHistory(selectedProduct);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `Forecast error (${err.statusCode}): ${err.message}`
          : "Forecast request failed."
      );
    } finally {
      setForecasting(false);
    }
  }, [
    modelRole,
    persistToLog,
    parsedBrentOverride,
    wtiOverride,
    parsedFxOverride,
    spotlightCrude,
    productsData,
    selectedProduct,
    loadProductHistory,
  ]);

  const resetSimulation = useCallback(async () => {
    setBrentOverride("");
    setWtiOverride("");
    setFxOverride("");
    if (!isSimulatedResultRef.current) return;
    setIsSimulatedResult(false);
    isSimulatedResultRef.current = false;
    try {
      const latest = await petroTwinApi.getLatestForecasts(modelRole);
      if (latest.available && latest.forecasts.length > 0) {
        setForecastBatch({
          batch_id: latest.batch_id ?? "",
          forecasted_at_utc: latest.latest_forecasted_at_utc ?? latest.forecasted_at_utc ?? "",
          timezone: latest.timezone ?? "Asia/Ho_Chi_Minh",
          currency: latest.currency ?? "VND",
          package_id: latest.package_id ?? health?.package_id ?? "petrotwin-m4-v1",
          package_version: latest.package_version ?? health?.package_version ?? "1.0.0",
          model_role: latest.model_role ?? modelRole,
          model_version: latest.model_version ?? "",
          dataset_run_id: latest.dataset_run_id ?? health?.dataset_run_id ?? "",
          disclaimer: latest.disclaimer,
          forecasts: latest.forecasts,
        });
        setSelectedLoggedRow(null);
        if (latest.latest_forecasted_at_utc) {
          setLastUpdated(latest.latest_forecasted_at_utc);
        }
      }
    } catch {
      // Keep current batch if restoring latest persisted forecast fails
    }
  }, [modelRole, health]);

  const triggerReconciliation = useCallback(async () => {
    setReconciling(true);
    setErrorMsg(null);
    try {
      await petroTwinApi.runReconciliation(48.0);
      const [m, rh] = await Promise.all([
        petroTwinApi.getMonitoringMetrics(),
        petroTwinApi.getReconciliationHistory(50),
      ]);
      setMetricsData(m);
      setReconcileHistory(rh);
      setLastUpdated(new Date().toISOString());
    } catch (err) {
      setErrorMsg(
        err instanceof PetroTwinApiError
          ? `Reconciliation error (${err.statusCode}): ${err.message}`
          : "Failed to run actual-vs-forecast reconciliation."
      );
    } finally {
      setReconciling(false);
    }
  }, []);

  useEffect(() => {
    void loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    if (!loading && !errorMsg) {
      setSelectedLoggedRow(null);
      void loadProductHistory(selectedProduct);
    }
  }, [selectedProduct, loading, errorMsg, loadProductHistory]);

  // Hydrate latest persisted forecast from TiDB/DB automatically on load (and when modelRole changes).
  // In Production, NEVER fabricate or fall back to a non-persisted preview when
  // `/api/v1/forecasts/latest` is empty or fails; surface unavailable/empty state clearly.
  // Only allow optional local preview fallback on localhost in non-production development.
  useEffect(() => {
    if (loading || errorMsg || !productsData) return;
    let cancelled = false;
    const isLocalDev =
      process.env.NODE_ENV !== "production" &&
      typeof window !== "undefined" &&
      (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1");

    const hydrateLatest = async () => {
      if (isSimulatedResultRef.current) return;
      try {
        const latest = await petroTwinApi.getLatestForecasts(modelRole);
        if (cancelled || isSimulatedResultRef.current) return;
        if (latest.available && latest.forecasts.length > 0) {
          autoForecastedRef.current = true;
          setForecastBatch({
            batch_id: latest.batch_id ?? "",
            forecasted_at_utc: latest.latest_forecasted_at_utc ?? latest.forecasted_at_utc ?? "",
            timezone: latest.timezone ?? "Asia/Ho_Chi_Minh",
            currency: latest.currency ?? "VND",
            package_id: latest.package_id ?? health?.package_id ?? "petrotwin-m4-v1",
            package_version: latest.package_version ?? health?.package_version ?? "1.0.0",
            model_role: latest.model_role ?? modelRole,
            model_version: latest.model_version ?? "",
            dataset_run_id: latest.dataset_run_id ?? health?.dataset_run_id ?? "",
            disclaimer: latest.disclaimer,
            forecasts: latest.forecasts,
          });
          if (latest.latest_forecasted_at_utc) {
            setLastUpdated(latest.latest_forecasted_at_utc);
          }
          return;
        }
        // Empty persisted store: clear batch in Production instead of fabricating a preview
        if (!isLocalDev) {
          setForecastBatch(null);
          return;
        }
      } catch (err) {
        if (!cancelled && !isLocalDev) {
          setForecastBatch(null);
          setErrorMsg(
            err instanceof PetroTwinApiError
              ? `Latest persisted forecast unavailable (${err.statusCode}): ${err.message}`
              : "Latest persisted forecast is currently unavailable from PetroTwin API."
          );
          return;
        }
      }

      if (!cancelled && isLocalDev && !autoForecastedRef.current) {
        autoForecastedRef.current = true;
        try {
          const res = await petroTwinApi.createForecast({
            product_ids: [...TARGET_PRODUCTS],
            model_role: modelRole,
            persist_to_log: false,
            trigger_source: "nextjs_local_dev_preview",
          });
          if (!cancelled) {
            setForecastBatch(res);
            setLastUpdated(res.forecasted_at_utc);
          }
        } catch {
          // Non-fatal in local dev: user can still trigger forecast manually
        }
      }
    };

    void hydrateLatest();
    const intervalId = window.setInterval(() => {
      void loadCoreData();
      void hydrateLatest();
      void loadProductHistory(selectedProduct);
    }, 5 * 60 * 1000);

    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, [loading, errorMsg, productsData, modelRole, health, loadCoreData, loadProductHistory, selectedProduct]);

  const activeForecast: ProductForecastItem | null = useMemo(() => {
    if (selectedLoggedRow && selectedLoggedRow.product_id === selectedProduct) {
      return loggedRowToForecastItem(selectedLoggedRow);
    }
    if (!forecastBatch) return null;
    return (
      forecastBatch.forecasts.find((f) => f.product_id === selectedProduct) ??
      forecastBatch.forecasts[0] ??
      null
    );
  }, [forecastBatch, selectedLoggedRow, selectedProduct]);

  const targetProductsMeta = useMemo(() => {
    if (!productsData) return [];
    const byId = new Map(productsData.products.map((p) => [p.product_id, p]));
    return TARGET_PRODUCTS.map((pid) => byId.get(pid)).filter(Boolean);
  }, [productsData]);

  const selectedUnit =
    productsData?.products.find((p) => p.product_id === selectedProduct)?.unit_code ?? "VND/liter";
  const selectedProductMeta =
    productsData?.products.find((p) => p.product_id === selectedProduct) ?? null;
  const freshnessSources = metricsData?.freshness?.sources ?? statusData?.freshness?.sources ?? {};

  const forecastDeltaNoBog =
    activeForecast &&
    selectedProductMeta?.latest_price !== null &&
    selectedProductMeta?.latest_price !== undefined
      ? activeForecast.scenario_no_bog.predicted_price - selectedProductMeta.latest_price
      : null;

  const currentNavLabel =
    NAV_ITEMS.find((n) => n.id === section)?.key
      ? t.nav[NAV_ITEMS.find((n) => n.id === section)!.key]
      : t.nav.overview;

  return (
    <div className="liquid-backdrop min-h-screen w-full overflow-x-clip text-slate-900 transition-colors dark:text-[#EAECEF] lg:flex">
      <TradingSidebar
        section={section}
        onSelect={setSection}
        readyOk={readyInfo ? readyInfo.ok : null}
        readyStatus={readyInfo?.status}
        packageId={health?.package_id ?? null}
        locale={locale}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileDrawerOpen}
        onCloseMobile={() => setMobileDrawerOpen(false)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Frosted Sticky Header Bar with WebGL2 Liquid Glass Controls */}
        <header className="glass-panel sticky top-0 z-30 rounded-none border-x-0 border-t-0">
          <div className="flex w-full flex-wrap items-center justify-between gap-3 px-4 py-2.5 lg:px-6">
            <div className="flex items-center gap-2.5">
              {/* Mobile Left Drawer Trigger */}
              <button
                type="button"
                onClick={() => setMobileDrawerOpen(true)}
                aria-label={locale === "en" ? "Open navigation menu" : "Mở menu điều hướng"}
                className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white p-2 text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 dark:border-[#1E232D] dark:bg-[#101319] dark:text-[#EAECEF] dark:hover:bg-[#161A22] lg:hidden"
              >
                <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" className="h-4 w-4">
                  <path
                    d="M3 5H17M3 10H17M3 15H17"
                    stroke="currentColor"
                    strokeWidth="1.75"
                    strokeLinecap="round"
                  />
                </svg>
              </button>
              <div className="overflow-hidden rounded-md bg-white px-1 py-0.5 dark:bg-black lg:hidden">
                <Image
                  src="/brand/petrotwin-symbol.svg"
                  alt="PetroTwin"
                  width={32}
                  height={32}
                  priority
                  className="h-7 w-auto object-contain dark:invert"
                />
              </div>
              <div>
                <h1 className="text-base font-semibold tracking-tight text-slate-900 dark:text-white sm:text-lg">
                  {currentNavLabel}
                </h1>
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-slate-500 dark:text-[#848E9C]">
                  <span className="inline-flex items-center gap-1.5">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        readyInfo?.ok ? "bg-emerald-500" : "bg-red-500"
                      }`}
                    />
                    {readyInfo
                      ? readyInfo.ok
                        ? t.apiReady
                        : `${t.errorPrefix} ${readyInfo.status}`
                      : t.apiConnecting}
                  </span>
                  <span className="text-slate-300 dark:text-[#2B3139]">·</span>
                  <span className="font-medium text-slate-700 dark:text-[#EAECEF]">
                    {getProductLabel(selectedProduct, locale)}
                  </span>
                  {activeForecast && (
                    <>
                      <span className="hidden text-slate-300 dark:text-[#2B3139] md:inline">·</span>
                      <span className="hidden font-mono font-semibold tabular-nums text-sky-700 dark:text-[#60A5FA] md:inline">
                        {formatVnd(
                          activeForecast.scenario_no_bog.predicted_price,
                          activeForecast.unit_code
                        )}
                      </span>
                    </>
                  )}
                  <span className="hidden text-slate-300 dark:text-[#2B3139] lg:inline">·</span>
                  <span className="hidden font-mono text-[11px] text-slate-500 dark:text-[#848E9C] lg:inline">
                    {activeForecast?.scenario_no_bog.model_version ??
                      (health?.primary_model_version ?? "SARIMAX")}
                  </span>
                  {lastUpdated && (
                    <>
                      <span className="hidden text-slate-300 dark:text-[#2B3139] xl:inline">·</span>
                      <span className="hidden font-mono tabular-nums xl:inline">
                        {t.updatedAt} {formatShortTime(lastUpdated)} UTC
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              {/* Liquid Glass Fuel Product Dropdown (morphing WebGL2 glass popup) */}
              <GlassSelect
                label={<span className="sr-only">{t.selectProductAria}</span>}
                value={selectedProduct}
                onValueChange={(v) => {
                  if (v) setSelectedProduct(v);
                }}
                options={TARGET_PRODUCTS.map((pid) => ({
                  value: pid,
                  label: getProductLabel(pid, locale),
                }))}
                className="!w-56 !gap-0 [&>button]:!h-9 [&>button]:!pl-3.5 [&>button]:!pr-3 [&>button]:!text-xs"
              />

              {/* SARIMAX-only active forecasting engine indicator (PetroTwin V2) */}
              <span className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-slate-200/80 bg-white/60 px-3 font-mono text-xs font-medium text-slate-700 backdrop-blur-md dark:border-white/[0.1] dark:bg-white/[0.06] dark:text-[#EAECEF]">
                <span className="h-1.5 w-1.5 rounded-full bg-sky-500" />
                {t.modelPrimary}
              </span>

              {/* Liquid Glass Language Switcher (VI | EN) — overflow-visible per skill rule */}
              <div className="overflow-visible">
                <GlassTabs
                  aria-label={t.switchLangAria}
                  size="sm"
                  value={locale}
                  onValueChange={(val) => setLocale(val)}
                  options={[
                    { value: "vi" as Locale, label: "VI" },
                    { value: "en" as Locale, label: "EN" },
                  ]}
                />
              </div>

              {/* Liquid Glass Dark / Light Lens Switch (concrete hex color) */}
              <div className="flex items-center gap-1.5 rounded-full bg-white/45 px-2.5 py-1 dark:bg-white/[0.06]">
                <Switch
                  checked={theme === "dark"}
                  onChange={(checked) => setTheme(checked ? "dark" : "light")}
                  label={theme === "dark" ? t.themeDark : t.themeLight}
                  labelSide="left"
                  color="#0284c7"
                  size="sm"
                  theme={theme}
                />
              </div>

              {/* Liquid Glass Primary Forecast Action Button */}
              <GlassActionButton
                material="tinted"
                size="sm"
                className="bg-sky-600 text-white"
                pendingLabel={t.running}
                successLabel={locale === "en" ? "Updated" : "Đã cập nhật"}
                errorLabel={locale === "en" ? "Retry" : "Thử lại"}
                resetAfter={1800}
                disabled={loading}
                onAction={async () => {
                  await runLiveForecast();
                }}
              >
                {t.runForecast}
              </GlassActionButton>
            </div>
          </div>
        </header>

        <main className="w-full flex-1 space-y-5 px-4 py-4 lg:px-6 lg:py-5">
          {errorMsg && (
            <ErrorPanel
              title={t.connectionErrorTitle}
              message={errorMsg}
              onRetry={() => void loadCoreData()}
              retryLabel={t.retry}
              locale={locale}
            />
          )}

          {loading ? (
            <LoadingPanel label={wakingUp ? t.wakingApi : t.loadingApi} />
          ) : (
            <>
              {/* OVERVIEW — Operational Trading Terminal Layout */}
              {section === "overview" && (
                <section className="space-y-4">
                  {/* Product Selector Ticker Strip (lightweight CSS frosted panels) */}
                  <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                    {targetProductsMeta.map((p) => {
                      if (!p) return null;
                      const isActive = p.product_id === selectedProduct;
                      return (
                        <button
                          key={p.product_id}
                          type="button"
                          onClick={() => setSelectedProduct(p.product_id)}
                          aria-pressed={isActive}
                          className={`glass-panel rounded-2xl px-4 py-3 text-left transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-500 ${
                            isActive
                              ? "ring-2 ring-sky-500/80 dark:ring-sky-400/70"
                              : "hover:scale-[1.01]"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-xs font-medium text-slate-600 dark:text-[#848E9C]">
                              {getProductLabel(p.product_id, locale)}
                            </span>
                            {isActive && (
                              <span className="h-2 w-2 shrink-0 rounded-full bg-sky-500 dark:bg-sky-400" />
                            )}
                          </div>
                          <div className="mt-1 font-mono text-base font-semibold tabular-nums text-slate-900 dark:text-white">
                            {formatVnd(p.latest_price, "")}
                            <span className="ml-1 text-[11px] font-normal text-slate-500 dark:text-[#848E9C]">
                              {p.unit_code}
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  {/* Top Metric Strip: Actual, Latest Forecast, Delta, Target Effective Date */}
                  <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                    <div className="glass-panel rounded-2xl px-4 py-3">
                      <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
                        {t.latestActual}
                      </div>
                      <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-emerald-700 dark:text-[#00C087]">
                        {formatVnd(selectedProductMeta?.latest_price, selectedUnit)}
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] tabular-nums text-slate-500 dark:text-[#848E9C]">
                        {t.effectiveLabel}:{" "}
                        {formatShortTime(selectedProductMeta?.latest_effective_at_local).slice(0, 10)}
                      </div>
                    </div>

                    <div className="glass-panel rounded-2xl px-4 py-3">
                      <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
                        {t.latestForecast}
                      </div>
                      <div className="mt-1 font-mono text-lg font-semibold tabular-nums text-sky-700 dark:text-[#38BDF8]">
                        {activeForecast
                          ? formatVnd(
                              activeForecast.scenario_no_bog.predicted_price,
                              activeForecast.unit_code
                            )
                          : t.noData}
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {activeForecast?.scenario_no_bog.model_version ?? "—"}
                      </div>
                    </div>

                    <div className="glass-panel rounded-2xl px-4 py-3">
                      <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
                        {t.chart.comparisonBadge}
                      </div>
                      <div
                        className={`mt-1 font-mono text-lg font-semibold tabular-nums ${
                          forecastDeltaNoBog === null
                            ? "text-slate-500 dark:text-[#848E9C]"
                            : forecastDeltaNoBog > 0
                              ? "text-emerald-700 dark:text-[#00C087]"
                              : forecastDeltaNoBog < 0
                                ? "text-red-600 dark:text-[#F6465D]"
                                : "text-slate-700 dark:text-[#EAECEF]"
                        }`}
                      >
                        {forecastDeltaNoBog !== null
                          ? formatDelta(forecastDeltaNoBog, selectedUnit)
                          : "—"}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {forecastDeltaNoBog === null
                          ? t.noData
                          : forecastDeltaNoBog > 0
                            ? t.chart.upLabel
                            : forecastDeltaNoBog < 0
                              ? t.chart.downLabel
                              : t.chart.flatLabel}
                      </div>
                    </div>

                    <div className="glass-panel rounded-2xl px-4 py-3">
                      <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
                        {t.targetPeriod}
                      </div>
                      <div className="mt-1 font-mono text-base font-semibold tabular-nums text-slate-900 dark:text-white">
                        {activeForecast
                          ? formatShortTime(activeForecast.target_effective_at_local).slice(0, 16)
                          : "—"}
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
                        {t.packageLabel}: {health?.package_id ?? "—"}
                      </div>
                    </div>
                  </div>

                  {/* Primary Terminal Workspace: Main Dual-Line Chart (8 cols) + Focal WebGL2 GlassCard Side Panel (4 cols) */}
                  <div className="grid gap-4 xl:grid-cols-12">
                    <div className="xl:col-span-8">
                      <PriceChart
                        official={combinedOfficial}
                        forecasts={combinedForecasts}
                        liveForecast={activeForecast}
                        liveForecastedAtUtc={forecastBatch?.forecasted_at_utc ?? null}
                        productId={selectedProduct}
                        unitCode={selectedUnit}
                        productLabel={getProductLabel(selectedProduct, locale)}
                        locale={locale}
                        theme={theme}
                      />
                    </div>

                    <aside
                      aria-label={locale === "en" ? "Market & forecast context" : "Thông số thị trường & dự báo"}
                      className="flex flex-col gap-3.5 xl:col-span-4"
                    >
                      {/* Focal WebGL2 Refracting GlassCard (1 per viewport per performance budget) */}
                      <GlassCard
                        material="clear"
                        tint={theme === "dark" ? 0.62 : 0.8}
                        blur={4}
                        className="rounded-3xl p-5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-sky-700 dark:text-sky-300">
                            <Sparkles className="size-3.5" />
                            <span>
                              {locale === "en"
                                ? "Live Spotlight"
                                : "Tiêu điểm Dự báo"}
                            </span>
                          </h3>
                          {(isSimulatedResult || parsedBrentOverride !== null || parsedFxOverride !== null) && (
                            <span className="rounded-full border border-amber-400/50 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                              {locale === "en" ? "Simulated" : "Giả lập"}
                            </span>
                          )}
                        </div>

                        {(() => {
                          const baseWti =
                            spotlightCrude?.wti_spot !== null &&
                            spotlightCrude?.wti_spot !== undefined
                              ? spotlightCrude.wti_spot
                              : null;
                          const parsedWti = wtiOverride.trim()
                            ? Number(wtiOverride.trim())
                            : null;
                          const validWtiOverride =
                            parsedWti !== null && Number.isFinite(parsedWti) && parsedWti > 0
                              ? parsedWti
                              : null;
                          const effectiveWti = validWtiOverride ?? baseWti;
                          const wtiShock =
                            baseWti !== null && validWtiOverride !== null
                              ? Math.round(validWtiOverride - baseWti)
                              : 0;
                          const liveSpread =
                            effectiveBrent !== null && effectiveWti !== null
                              ? effectiveBrent - effectiveWti
                              : spotlightCrude?.brent_wti_spread ?? null;
                          const spreadSimulated =
                            parsedBrentOverride !== null || validWtiOverride !== null;
                          const hasBogProb =
                            activeForecast?.bog_probability?.p_spend !== null &&
                            activeForecast?.bog_probability?.p_spend !== undefined;

                          return (
                            <>
                              <dl className="mt-4 space-y-3 text-xs">
                                <div className="flex items-baseline justify-between border-b border-slate-200/70 pb-2.5 dark:border-white/10">
                                  <dt className="text-slate-600 dark:text-slate-300">Brent Crude</dt>
                                  <dd className="text-right">
                                    <div className="font-mono text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                                      {effectiveBrent !== null
                                        ? `${effectiveBrent.toFixed(2)} USD/bbl`
                                        : t.noData}
                                    </div>
                                    <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                      {parsedBrentOverride !== null && baseBrent !== null
                                        ? locale === "en"
                                          ? `Simulated (base ${baseBrent.toFixed(2)})`
                                          : `Giả lập (gốc ${baseBrent.toFixed(2)})`
                                        : (productsData?.latest_market.brent_observation_date ?? "—")}
                                    </div>
                                  </dd>
                                </div>

                                <div className="flex items-baseline justify-between border-b border-slate-200/70 pb-2.5 dark:border-white/10">
                                  <dt className="text-slate-600 dark:text-slate-300">WTI Crude (Spot)</dt>
                                  <dd className="text-right">
                                    <div className="font-mono text-sm font-semibold tabular-nums text-emerald-700 dark:text-emerald-400">
                                      {effectiveWti !== null
                                        ? `${effectiveWti.toFixed(2)} USD/bbl`
                                        : t.noData}
                                    </div>
                                    <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                      {validWtiOverride !== null && baseWti !== null
                                        ? locale === "en"
                                          ? `Simulated (base ${baseWti.toFixed(2)})`
                                          : `Giả lập (gốc ${baseWti.toFixed(2)})`
                                        : (spotlightCrude?.wti_date ?? "—")}
                                      {liveSpread !== null
                                        ? ` · Spread ${liveSpread >= 0 ? "+" : ""}${liveSpread.toFixed(2)}${
                                            spreadSimulated
                                              ? locale === "en"
                                                ? " (sim)"
                                                : " (giả lập)"
                                              : ""
                                          }`
                                        : ""}
                                    </div>
                                  </dd>
                                </div>

                                <div className="space-y-1.5 border-b border-slate-200/70 pb-2.5 dark:border-white/10">
                                  <dt className="text-slate-600 dark:text-slate-300">
                                    {locale === "en" ? "Active Taxes (4 types)" : "Thuế hiện hành (4 loại)"}
                                  </dt>
                                  <dd className="grid grid-cols-2 gap-1.5 font-mono text-[10px]">
                                    <div className="rounded-lg border border-slate-200/70 bg-white/50 px-2 py-1 dark:border-white/10 dark:bg-white/[0.04]">
                                      <span className="text-slate-500 dark:text-slate-400">VAT: </span>
                                      <span className="font-semibold text-slate-900 dark:text-white">
                                        {spotlightTax?.vat ?? "—"}
                                      </span>
                                    </div>
                                    <div className="rounded-lg border border-slate-200/70 bg-white/50 px-2 py-1 dark:border-white/10 dark:bg-white/[0.04]">
                                      <span className="text-slate-500 dark:text-slate-400">EPT: </span>
                                      <span className="font-semibold text-slate-900 dark:text-white">
                                        {spotlightTax?.ept ?? "—"}
                                      </span>
                                    </div>
                                    <div className="rounded-lg border border-slate-200/70 bg-white/50 px-2 py-1 dark:border-white/10 dark:bg-white/[0.04]">
                                      <span className="text-slate-500 dark:text-slate-400">SCT: </span>
                                      <span className="font-semibold text-slate-900 dark:text-white">
                                        {spotlightTax?.sct ?? "—"}
                                      </span>
                                    </div>
                                    <div className="rounded-lg border border-slate-200/70 bg-white/50 px-2 py-1 dark:border-white/10 dark:bg-white/[0.04]">
                                      <span className="text-slate-500 dark:text-slate-400">NK: </span>
                                      <span className="font-semibold text-slate-900 dark:text-white">
                                        {spotlightTax?.imp ?? "—"}
                                      </span>
                                    </div>
                                  </dd>
                                </div>

                                <div className="flex items-baseline justify-between border-b border-slate-200/70 pb-2.5 dark:border-white/10">
                                  <dt className="text-slate-600 dark:text-slate-300">USD / VND</dt>
                                  <dd className="text-right">
                                    <div className="font-mono text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                                      {effectiveFx !== null
                                        ? `${Math.round(effectiveFx).toLocaleString(numberLocale)} VND`
                                        : t.noData}
                                    </div>
                                    <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                      {parsedFxOverride !== null && baseFx !== null
                                        ? locale === "en"
                                          ? `Simulated (base ${Math.round(baseFx).toLocaleString(numberLocale)})`
                                          : `Giả lập (gốc ${Math.round(baseFx).toLocaleString(numberLocale)})`
                                        : (productsData?.latest_market.fx_observation_date ?? "—")}
                                    </div>
                                  </dd>
                                </div>

                                <div className="flex items-baseline justify-between border-b border-slate-200/70 pb-2.5 dark:border-white/10">
                                  <dt className="text-slate-600 dark:text-slate-300">
                                    {hasBogProb
                                      ? t.bogProbability
                                      : locale === "en"
                                        ? "Forecast Engine (V2)"
                                        : "Mô hình dự báo (V2)"}
                                  </dt>
                                  <dd className="text-right">
                                    {hasBogProb && activeForecast ? (
                                      <>
                                        <div className="font-mono text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                                          {formatPct(activeForecast.bog_probability.p_spend)}
                                        </div>
                                        <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                          {activeForecast.bog_probability.predicted_label ?? "—"}
                                        </div>
                                      </>
                                    ) : (
                                      <>
                                        <div className="font-mono text-sm font-semibold text-sky-600 dark:text-sky-400">
                                          {health?.primary_model_version ?? "SARIMAX V2"}
                                        </div>
                                        <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                                          {isSimulatedResult
                                            ? locale === "en"
                                              ? "What-If mode"
                                              : "Đang giả lập"
                                            : locale === "en"
                                              ? "Tax Engine V2 · Rule-based"
                                              : "Tax Engine V2 · Sẵn sàng"}
                                        </div>
                                      </>
                                    )}
                                  </dd>
                                </div>
                              </dl>

                              {/* Interactive Liquid Glass What-If Sliders */}
                              <div className="mt-4 space-y-3.5 pt-1">
                                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                                  {locale === "en" ? "What-If Shock Simulator" : "Giả lập cú sốc What-If"}
                                </div>
                                <RangeSlider
                                  label={locale === "en" ? "Brent shock (USD/bbl)" : "Biến động Brent (USD/bbl)"}
                                  value={brentShock}
                                  onChange={(val) => {
                                    if (baseBrent !== null) {
                                      setBrentOverride(val === 0 ? "" : (baseBrent + val).toFixed(2));
                                    }
                                  }}
                                  min={-15}
                                  max={15}
                                  step={1}
                                  color="#0284c7"
                                  size="sm"
                                  theme={theme}
                                  showValue
                                />
                                {baseWti !== null && (
                                  <RangeSlider
                                    label={locale === "en" ? "WTI shock (USD/bbl)" : "Biến động WTI (USD/bbl)"}
                                    value={wtiShock}
                                    onChange={(val) => {
                                      setWtiOverride(val === 0 ? "" : (baseWti + val).toFixed(2));
                                    }}
                                    min={-15}
                                    max={15}
                                    step={1}
                                    color="#059669"
                                    size="sm"
                                    theme={theme}
                                    showValue
                                  />
                                )}
                                <RangeSlider
                                  label={locale === "en" ? "USD/VND shock (VND)" : "Biến động USD/VND"}
                                  value={fxShock}
                                  onChange={(val) => {
                                    if (baseFx !== null) {
                                      setFxOverride(val === 0 ? "" : String(Math.round(baseFx + val)));
                                    }
                                  }}
                                  min={-1000}
                                  max={1000}
                                  step={100}
                                  color="#10b981"
                                  size="sm"
                                  theme={theme}
                                  showValue
                                />

                                <div className="flex items-center gap-2 pt-1">
                                  <GlassButton
                                    material="clear"
                                    size="sm"
                                    icon={<RotateCcw className="size-3.5" />}
                                    iconPosition="start"
                                    onClick={() => void resetSimulation()}
                                  >
                                    {t.resetInputs}
                                  </GlassButton>
                                  <GlassButton
                                    material="tinted"
                                    size="sm"
                                    className="flex-1 bg-sky-600 text-white"
                                    onClick={() => void runLiveForecast()}
                                  >
                                    {forecasting ? t.running : t.runForecast}
                                  </GlassButton>
                                </div>
                              </div>
                            </>
                          );
                        })()}
                      </GlassCard>

                      <div className="glass-panel rounded-2xl p-4">
                        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-[#848E9C]">
                          {locale === "en" ? "Forecast Status" : "Trạng thái dự báo"}
                        </h3>
                        <dl className="mt-3 space-y-2 text-xs">
                          <div className="flex items-center justify-between">
                            <dt className="text-slate-500 dark:text-[#848E9C]">{t.modelLabel}</dt>
                            <dd className="font-mono font-medium text-slate-900 dark:text-[#EAECEF]">
                              {health?.primary_model_version ?? "SARIMAX"}
                            </dd>
                          </div>
                          <div className="flex items-center justify-between">
                            <dt className="text-slate-500 dark:text-[#848E9C]">
                              {locale === "en" ? "Logged points" : "Điểm dự báo"}
                            </dt>
                            <dd className="font-mono font-medium tabular-nums text-slate-900 dark:text-[#EAECEF]">
                              {combinedForecasts.length}
                            </dd>
                          </div>
                          <div className="flex items-center justify-between">
                            <dt className="text-slate-500 dark:text-[#848E9C]">
                              {locale === "en" ? "Actual history" : "Lịch sử giá thật"}
                            </dt>
                            <dd className="font-mono font-medium tabular-nums text-slate-900 dark:text-[#EAECEF]">
                              {combinedOfficial.length}
                            </dd>
                          </div>
                        </dl>
                      </div>
                    </aside>
                  </div>

                  {/* Model Verification Metrics: Accuracy, Stability, Tail Risk & Timing */}
                  {backtestSummary && (
                    <div className="glass-panel space-y-4 rounded-2xl p-5 font-sans">
                      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200/70 pb-3 dark:border-white/[0.08]">
                        <div>
                          <h3 className="text-sm font-semibold tracking-tight text-slate-900 dark:text-white">
                            {locale === "en"
                              ? `Model Accuracy & Stability · ${getProductLabel(selectedProduct, locale)}`
                              : `Đánh giá độ chính xác & ổn định · ${getProductLabel(selectedProduct, locale)}`}
                          </h3>
                          <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-400">
                            {locale === "en"
                              ? `Scored on n=${backtestSummary.eval_count ?? backtestSummary.count} real cycles (Unified Adaptive + valid OOF)`
                              : `Tính trên n=${backtestSummary.eval_count ?? backtestSummary.count} kỳ thực tế (Unified Adaptive + OOF hợp lệ)`}
                            {(backtestSummary.fallback_excluded ?? 0) > 0
                              ? locale === "en"
                                ? ` · ${backtestSummary.fallback_excluded} cold-start fallback rows excluded from KPI`
                                : ` · đã loại ${backtestSummary.fallback_excluded} kỳ cold-start fallback khỏi KPI`
                              : ""}
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          {backtestSummary.mae_skill_pct !== null &&
                            backtestSummary.mae_skill_pct !== undefined && (
                              <span
                                className={`rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums ${
                                  backtestSummary.mae_skill_pct > 0
                                    ? "border-emerald-400/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                    : "border-amber-400/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                                }`}
                              >
                                {locale === "en"
                                  ? `Skill vs Naive: ${backtestSummary.mae_skill_pct > 0 ? "+" : ""}${backtestSummary.mae_skill_pct.toFixed(1)}%`
                                  : `So với Naive: ${backtestSummary.mae_skill_pct > 0 ? "+" : ""}${backtestSummary.mae_skill_pct.toFixed(1)}%`}
                              </span>
                            )}
                          <span className="rounded-full border border-sky-400/40 bg-sky-500/10 px-2.5 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                            {locale === "en" ? "Real Data · No Leakage" : "Dữ liệu thật · Không leakage"}
                          </span>
                        </div>
                      </div>

                      {/* Tier 1: Accuracy & Trend */}
                      <div>
                        <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                          {locale === "en" ? "Accuracy & Trend" : "1. Độ chính xác & xu hướng"}
                        </p>
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                          <MetricCard
                            label={locale === "en" ? "MAE" : "MAE · Sai số tuyệt đối TB"}
                            value={
                              backtestSummary.mae !== null
                                ? `${Math.round(backtestSummary.mae).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={
                              backtestSummary.naive_mae !== null &&
                              backtestSummary.naive_mae !== undefined
                                ? `Naive: ${Math.round(backtestSummary.naive_mae).toLocaleString(numberLocale)} đ`
                                : selectedUnit
                            }
                          />
                          <MetricCard
                            label={locale === "en" ? "RMSE" : "RMSE · Nhạy cú sốc"}
                            value={
                              backtestSummary.rmse !== null
                                ? `${Math.round(backtestSummary.rmse).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={
                              backtestSummary.rmse_mae_ratio !== null &&
                              backtestSummary.rmse_mae_ratio !== undefined
                                ? `RMSE/MAE: ${backtestSummary.rmse_mae_ratio.toFixed(2)}`
                                : selectedUnit
                            }
                          />
                          <MetricCard
                            label={locale === "en" ? "MAPE" : "MAPE · Sai số % TB"}
                            value={
                              backtestSummary.mape !== null
                                ? `${backtestSummary.mape.toFixed(2)}%`
                                : "—"
                            }
                            sublabel={
                              locale === "en"
                                ? `n=${backtestSummary.eval_count ?? backtestSummary.count} valid cycles`
                                : `n=${backtestSummary.eval_count ?? backtestSummary.count} kỳ hợp lệ`
                            }
                          />
                          <MetricCard
                            label={locale === "en" ? "Directional Accuracy" : "Độ chính xác xu hướng"}
                            value={
                              backtestSummary.directional_accuracy !== null &&
                              backtestSummary.directional_accuracy !== undefined
                                ? `${backtestSummary.directional_accuracy.toFixed(1)}%`
                                : "—"
                            }
                            sublabel={
                              backtestSummary.dir_total
                                ? `${backtestSummary.dir_hits ?? 0}/${backtestSummary.dir_total} · Lag-0: ${(backtestSummary.lag0_corr ?? 0).toFixed(2)} · Lag-1: ${(backtestSummary.lag1_corr ?? 0).toFixed(2)}`
                                : locale === "en"
                                  ? "Direction hit rate"
                                  : "Tỷ lệ đoán đúng chiều"
                            }
                          />
                        </div>
                      </div>

                      {/* Tier 2: Stability & Tail Risk */}
                      <div>
                        <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                          {locale === "en" ? "Stability & Tail Risk" : "2. Độ ổn định & rủi ro đuôi"}
                        </p>
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                          <MetricCard
                            label={locale === "en" ? "Bias (Mean Error)" : "Bias · Lệch TB (Dự − Thực)"}
                            value={
                              backtestSummary.bias !== null && backtestSummary.bias !== undefined
                                ? `${backtestSummary.bias > 0 ? "+" : ""}${Math.round(backtestSummary.bias).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={locale === "en" ? "Closer to 0 = unbiased" : "Càng gần 0 càng cân bằng"}
                          />
                          <MetricCard
                            label={locale === "en" ? "Error Std (σ)" : "Độ lệch chuẩn sai số (σ)"}
                            value={
                              backtestSummary.error_std !== null &&
                              backtestSummary.error_std !== undefined
                                ? `${Math.round(backtestSummary.error_std).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={locale === "en" ? "Dispersion across cycles" : "Độ phân tán giữa các kỳ"}
                          />
                          <MetricCard
                            label={locale === "en" ? "P90 |Error|" : "P90 |Sai số|"}
                            value={
                              backtestSummary.p90_abs_error !== null &&
                              backtestSummary.p90_abs_error !== undefined
                                ? `${Math.round(backtestSummary.p90_abs_error).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={locale === "en" ? "90% of cycles ≤ this" : "90% kỳ sai số dưới mức này"}
                          />
                          <MetricCard
                            label={locale === "en" ? "Max |Error|" : "Max |Sai số| (Cú sốc)"}
                            value={
                              backtestSummary.max_abs_error !== null &&
                              backtestSummary.max_abs_error !== undefined
                                ? `${Math.round(backtestSummary.max_abs_error).toLocaleString(numberLocale)} đ`
                                : "—"
                            }
                            sublabel={locale === "en" ? "Worst single cycle" : "Kỳ lệch lớn nhất"}
                          />
                        </div>
                      </div>

                      {v3Benchmark && (
                        <div className="border-t border-slate-200/70 pt-4 dark:border-white/[0.08]">
                          <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
                            <div>
                              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-[#EAECEF]">
                                {locale === "en"
                                  ? `2026 Model Benchmark (${v3Benchmark.product_metrics ? getProductLabel(selectedProduct, locale) : "Overall"})`
                                  : `So sánh mô hình năm 2026 (${v3Benchmark.product_metrics ? getProductLabel(selectedProduct, locale) : "Tổng hợp"})`}
                              </h4>
                              <p className="mt-0.5 text-[11px] text-slate-500 dark:text-[#848E9C]">
                                {locale === "en"
                                  ? "Shock-aware V2+V3.1 blend (w_v3=0.50/0.65/0.80 by |ΔBrent|) + E10/E5 spread-pooling + conformal PI"
                                  : "Tổng hợp thích ứng theo cú sốc Brent (w_v3=0.50/0.65/0.80) + E10/E5 spread-pooling + khoảng tin cậy conformal"}
                              </p>
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                              {(() => {
                                const cov = (v3Benchmark.product_metrics ?? v3Benchmark.overall).conformal_coverage;
                                if (!cov || cov.pi80_coverage_pct === null) return null;
                                return (
                                  <span className="rounded-full border border-violet-400/40 bg-violet-500/10 px-2.5 py-0.5 font-mono text-[11px] font-medium tabular-nums text-violet-700 dark:text-violet-300">
                                    {`PI80: ${cov.pi80_coverage_pct.toFixed(1)}% · PI90: ${(cov.pi90_coverage_pct ?? 0).toFixed(1)}% (n=${cov.pi80_n})`}
                                  </span>
                                );
                              })()}
                              <span
                                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                                  v3Benchmark.crack_spread_active
                                    ? "border-emerald-400/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                    : "border-amber-400/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                                }`}
                              >
                                {v3Benchmark.crack_spread_active
                                  ? "Crack Spread: ON"
                                  : locale === "en"
                                    ? "Crack Spread: pending RB=F/HO=F"
                                    : "Crack Spread: chờ tải RB=F/HO=F"}
                              </span>
                            </div>
                          </div>
                          {(() => {
                            const set = v3Benchmark.product_metrics ?? v3Benchmark.overall;
                            const rows = [
                              { name: "Naive (y_prev)", m: set.naive, highlight: false },
                              { name: "SARIMAX V2 (W4 + Tax)", m: set.sarimax_v2, highlight: false },
                              { name: "V3.1 Direct Δy_t Adaptive", m: set.v3_direct_adaptive, highlight: false },
                              ...(set.fixed_5050
                                ? [{ name: "Unified Fixed (50% V2 + 50% V3.1)", m: set.fixed_5050, highlight: false }]
                                : []),
                              ...(set.unified_v2_v31
                                ? [{ name: "PetroTwin Unified Adaptive (Shock-Aware)", m: set.unified_v2_v31, highlight: true }]
                                : []),
                            ];
                            return (
                              <div className="mt-1 overflow-x-auto">
                                <table className="w-full text-left font-mono text-xs tabular-nums">
                                  <thead>
                                    <tr className="border-b border-slate-200/80 font-sans text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                                      <th className="py-2 pr-3">{locale === "en" ? "Model" : "Mô hình"}</th>
                                      <th className="py-2 pr-3 text-right">MAE</th>
                                      <th className="py-2 pr-3 text-right">RMSE</th>
                                      <th className="py-2 pr-3 text-right">MAPE</th>
                                      <th className="py-2 pr-3 text-right">Dir. Acc</th>
                                      <th className="py-2 pr-3 text-right">Turning Pt</th>
                                      <th className="py-2 pr-3 text-right">Lag-0 corr</th>
                                      <th className="py-2 text-right">Lag-1 corr</th>
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-slate-100 dark:divide-[#1E232D]">
                                    {rows.map((row) => (
                                      <tr
                                        key={row.name}
                                        className={
                                          row.highlight
                                            ? "bg-emerald-500/10 font-semibold text-emerald-800 dark:text-emerald-200"
                                            : "text-slate-700 dark:text-[#EAECEF]"
                                        }
                                      >
                                        <td className="py-2.5 pr-3 font-sans">{row.name}</td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.mae !== null ? `${Math.round(row.m.mae).toLocaleString(numberLocale)} đ` : "—"}
                                        </td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.rmse !== null ? `${Math.round(row.m.rmse).toLocaleString(numberLocale)} đ` : "—"}
                                        </td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.mape !== null ? `${row.m.mape.toFixed(2)}%` : "—"}
                                        </td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.directional_accuracy !== null ? `${row.m.directional_accuracy.toFixed(1)}%` : "—"}
                                        </td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.turning_point_accuracy !== null ? `${row.m.turning_point_accuracy.toFixed(1)}%` : "—"}
                                        </td>
                                        <td className="py-2.5 pr-3 text-right">
                                          {row.m.lag0_corr !== null ? row.m.lag0_corr.toFixed(3) : "—"}
                                        </td>
                                        <td className="py-2.5 text-right">
                                          {row.m.lag1_corr !== null ? row.m.lag1_corr.toFixed(3) : "—"}
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            );
                          })()}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Compact Forecast History Table directly below Chart */}
                  <div className="glass-panel rounded-2xl p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/80 pb-2.5 dark:border-[#1E232D]">
                      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-[#EAECEF]">
                        {locale === "en"
                          ? `Forecast History · ${getProductLabel(selectedProduct, locale)}`
                          : `Lịch sử dự báo · ${getProductLabel(selectedProduct, locale)}`}
                      </h3>
                      <button
                        type="button"
                        onClick={() => setSection("history")}
                        className="text-xs font-medium text-sky-700 hover:underline dark:text-[#3B82F6]"
                      >
                        {t.quickTabs.viewHistory}
                      </button>
                    </div>
                    {combinedForecasts.length === 0 ? (
                      <p className="py-5 text-center text-xs text-slate-500 dark:text-[#848E9C]">
                        {locale === "en"
                          ? "No persisted forecast history for this product yet."
                          : "Chưa có lịch sử dự báo đã lưu cho mặt hàng này."}
                      </p>
                    ) : (
                      <div className="mt-2 overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead>
                            <tr className="border-b border-slate-200/80 font-mono text-[11px] uppercase text-slate-500 dark:border-[#1E232D] dark:text-[#848E9C]">
                              <th className="py-2 pr-3 font-medium">{t.targetPeriod}</th>
                              <th className="py-2 pr-3 font-medium">
                                {locale === "en" ? "Forecasted (UTC)" : "Tạo lúc (UTC)"}
                              </th>
                              <th className="py-2 pr-3 text-right font-medium">
                                {locale === "en" ? "Forecast Price" : "Giá dự đoán"}
                              </th>
                              <th className="py-2 pr-3 text-right font-medium">
                                {locale === "en" ? "Actual Price" : "Giá thực tế"}
                              </th>
                              <th className="py-2 text-right font-medium">
                                {locale === "en" ? "Status" : "Trạng thái"}
                              </th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 font-mono tabular-nums dark:divide-[#1E232D]">
                            {[...combinedForecasts]
                              .reverse()
                              .slice(0, 8)
                              .map((row) => (
                                <tr
                                  key={row.forecast_id}
                                  className="hover:bg-slate-50 dark:hover:bg-[#161A22]"
                                >
                                  <td className="py-2 pr-3 text-slate-700 dark:text-[#EAECEF]">
                                    {formatShortTime(row.target_effective_at_local).slice(0, 16)}
                                  </td>
                                  <td className="py-2 pr-3 text-slate-500 dark:text-[#848E9C]">
                                    {formatShortTime(row.forecasted_at_utc)}
                                  </td>
                                  <td className="py-2 pr-3 text-right font-semibold text-sky-700 dark:text-[#60A5FA]">
                                    {formatVnd(row.scenario_no_bog, "")}
                                  </td>
                                  <td className="py-2 pr-3 text-right text-emerald-700 dark:text-[#00C087]">
                                    {row.actual_price !== null ? formatVnd(row.actual_price, "") : "—"}
                                  </td>
                                  <td className="py-2 text-right text-[11px] uppercase text-slate-500 dark:text-[#848E9C]">
                                    {row.status}
                                  </td>
                                </tr>
                              ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>

                  {/* Forecast & BOG Snapshot + Optional Manual What-If Simulator */}
                  <div className="glass-panel rounded-2xl p-5">
                    {activeForecast ? (
                      <>
                        <div className="grid gap-4 sm:grid-cols-3">
                          <div className="rounded-xl border border-slate-200/70 bg-white/55 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.forecastNoBog}
                            </div>
                            <div className="mt-1 flex items-baseline gap-2">
                              <span className="text-xl font-bold tabular-nums text-sky-700 dark:text-sky-300">
                                {formatVnd(
                                  activeForecast.scenario_no_bog.predicted_price,
                                  activeForecast.unit_code
                                )}
                              </span>
                              {forecastDeltaNoBog !== null && (
                                <span
                                  className={`text-xs font-semibold tabular-nums ${
                                    forecastDeltaNoBog > 0
                                      ? "text-emerald-600 dark:text-emerald-400"
                                      : forecastDeltaNoBog < 0
                                        ? "text-red-600 dark:text-red-400"
                                        : "text-slate-500 dark:text-zinc-400"
                                  }`}
                                >
                                  {forecastDeltaNoBog > 0 ? "+" : ""}
                                  {Math.round(forecastDeltaNoBog).toLocaleString(numberLocale)}
                                </span>
                              )}
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {t.targetPeriod}: {formatShortTime(activeForecast.target_effective_at_local)}
                            </div>
                          </div>

                          <div className="rounded-xl border border-slate-200/70 bg-white/55 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.forecastWithBog}
                            </div>
                            <div className="mt-1 text-xl font-bold tabular-nums text-amber-700 dark:text-amber-300">
                              {activeForecast.scenario_with_bog.available &&
                              activeForecast.scenario_with_bog.predicted_price !== null
                                ? formatVnd(
                                    activeForecast.scenario_with_bog.predicted_price,
                                    activeForecast.unit_code
                                  )
                                : t.noData}
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {activeForecast.scenario_with_bog.available
                                ? `${t.scenarioDiff}: ${formatDelta(activeForecast.scenario_with_bog.scenario_delta, activeForecast.unit_code)}`
                                : t.bogNotActivated}
                            </div>
                          </div>

                          <div className="rounded-xl border border-slate-200/70 bg-white/55 p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
                            <div className="text-xs font-medium text-slate-500 dark:text-zinc-400">
                              {t.bogProbability}
                            </div>
                            <div className="mt-1 flex items-baseline gap-2">
                              <span className="text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                                {formatPct(activeForecast.bog_probability.p_spend)}
                              </span>
                              <span className="rounded-full bg-slate-200/80 px-2.5 py-0.5 text-xs font-medium text-slate-700 dark:bg-white/[0.08] dark:text-zinc-200">
                                {activeForecast.bog_probability.predicted_label ?? "N/A"}
                              </span>
                            </div>
                            {/* Visual BOG probability bar */}
                            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                              <div
                                className="h-full rounded-full bg-amber-500 transition-all"
                                style={{
                                  width: `${Math.min(
                                    100,
                                    Math.max(
                                      0,
                                      Math.round((activeForecast.bog_probability.p_spend ?? 0) * 100)
                                    )
                                  )}%`,
                                }}
                              />
                            </div>
                            <div className="mt-1 text-xs text-slate-500 dark:text-zinc-500">
                              {t.decisionThreshold}: {activeForecast.bog_probability.threshold.toFixed(2)}
                            </div>
                          </div>
                        </div>

                        {/* Quick Jump Actions to History */}
                        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/70 pt-3 dark:border-white/[0.08]">
                          <p className="text-xs text-slate-500 dark:text-zinc-400">{t.quickGuide}</p>
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => setSection("history")}
                              className="rounded-full border border-slate-300/80 bg-white/65 px-3.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-white dark:border-white/15 dark:bg-white/[0.06] dark:text-zinc-200 dark:hover:bg-white/[0.12]"
                            >
                              {t.quickTabs.viewHistory}
                            </button>
                          </div>
                        </div>
                      </>
                    ) : (
                      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-slate-600 dark:text-zinc-400">
                        <span>
                          {locale === "en"
                            ? "Waiting for the next automated forecast batch from PetroTwin API. Historical actual prices remain available above."
                            : "Chưa có bản dự báo mới nhất từ PetroTwin API. Dự báo sẽ tự động hiển thị khi dữ liệu Brent hoặc USD/VND cập nhật."}
                        </span>
                      </div>
                    )}

                    <details className="mt-4 border-t border-slate-200/70 pt-3 dark:border-white/[0.08]">
                      <summary className="cursor-pointer select-none text-xs font-semibold text-sky-700 hover:text-sky-900 dark:text-sky-300 dark:hover:text-sky-200">
                        {t.whatIfSummary}
                      </summary>
                      <div className="mt-3 grid gap-3 sm:grid-cols-4">
                        <div>
                          <label
                            htmlFor="overview-brent-override"
                            className="block text-xs text-slate-600 dark:text-zinc-400"
                          >
                            {t.customBrent}
                          </label>
                          <input
                            id="overview-brent-override"
                            type="number"
                            step="0.1"
                            placeholder={String(
                              productsData?.latest_market.brent_usd_per_barrel ?? ""
                            )}
                            value={brentOverride}
                            onChange={(e) => setBrentOverride(e.target.value)}
                            className="mt-1 w-full rounded-full border border-slate-300/80 bg-white/75 px-3.5 py-1.5 text-sm text-slate-900 focus:border-sky-600 focus:outline-none dark:border-white/15 dark:bg-white/[0.05] dark:text-white dark:focus:border-sky-400"
                          />
                        </div>
                        <div>
                          <label
                            htmlFor="overview-fx-override"
                            className="block text-xs text-slate-600 dark:text-zinc-400"
                          >
                            {t.customFx}
                          </label>
                          <input
                            id="overview-fx-override"
                            type="number"
                            step="1"
                            placeholder={String(productsData?.latest_market.usd_vnd_rate ?? "")}
                            value={fxOverride}
                            onChange={(e) => setFxOverride(e.target.value)}
                            className="mt-1 w-full rounded-full border border-slate-300/80 bg-white/75 px-3.5 py-1.5 text-sm text-slate-900 focus:border-sky-600 focus:outline-none dark:border-white/15 dark:bg-white/[0.05] dark:text-white dark:focus:border-sky-400"
                          />
                        </div>
                        <div className="flex items-end pb-1">
                          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-700 dark:text-zinc-300">
                            <input
                              type="checkbox"
                              checked={persistToLog}
                              onChange={(e) => setPersistToLog(e.target.checked)}
                              className="h-4 w-4 accent-sky-600 dark:accent-sky-400"
                            />
                            {t.persistLog}
                          </label>
                        </div>
                        <div className="flex items-end gap-2">
                          <button
                            type="button"
                            onClick={() => void resetSimulation()}
                            className="rounded-full border border-slate-300/80 bg-white/60 px-3.5 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-white dark:border-white/15 dark:bg-white/[0.05] dark:text-zinc-300 dark:hover:bg-white/[0.1]"
                          >
                            {t.resetInputs}
                          </button>
                          <button
                            type="button"
                            disabled={forecasting}
                            onClick={() => void runLiveForecast()}
                            className="flex-1 rounded-full bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-sky-700 disabled:opacity-50"
                          >
                            {forecasting ? t.running : t.runForecast}
                          </button>
                        </div>
                      </div>
                    </details>
                  </div>
                  <TaxIntelligenceSection
                    mode="overview"
                    productId={selectedProduct}
                    locale={locale}
                  />
                </section>
              )}

              {/* 02 · MARKET TRADING TERMINAL */}
              {section === "market" && (
                <div className="space-y-4">
                  <MarketTerminalView
                    selectedProduct={selectedProduct}
                    onSelectProduct={setSelectedProduct}
                    productsData={productsData}
                    official={combinedOfficial}
                    forecasts={combinedForecasts}
                    activeForecast={activeForecast}
                    forecastBatch={forecastBatch}
                    unitCode={selectedUnit}
                    locale={locale}
                    theme={theme}
                  />
                  <TaxIntelligenceSection
                    mode="market"
                    productId={selectedProduct}
                    locale={locale}
                  />
                </div>
              )}

              {/* 03 · PRICE FORECAST (Unified Liquid Glass Panel & WebGL2 Controls) */}
              {section === "forecast" && (
                <section className="space-y-4">
                  <TaxIntelligenceSection
                    mode="forecast"
                    productId={selectedProduct}
                    locale={locale}
                    baselineForecastPrice={activeForecast?.scenario_no_bog.predicted_price ?? null}
                  />
                  {/* Execution Parameters (Optional Brent/FX Overrides + persist_to_log) */}
                  <div className="glass-panel rounded-2xl p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                          {locale === "en"
                            ? "Forecast Execution Parameters"
                            : "Thông số chạy dự báo & giả lập"}
                        </h2>
                        <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-400">
                          {locale === "en"
                            ? "Optionally override Brent Crude, WTI Crude, or USD/VND before triggering a live forecast."
                            : "Tùy chọn nhập giá dầu Brent, WTI hoặc tỷ giá USD/VND giả lập trước khi chạy dự báo trực tiếp."}
                        </p>
                      </div>
                      <span className="rounded-full border border-slate-200/80 bg-white/60 px-2.5 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-slate-600 dark:border-white/10 dark:bg-white/[0.06] dark:text-zinc-300">
                        POST /api/v1/forecast
                      </span>
                    </div>

                    <div className="mt-4 grid items-end gap-4 sm:grid-cols-2 lg:grid-cols-5">
                      <div>
                        <label
                          htmlFor="brent-override"
                          className="mb-1.5 block text-[11px] font-medium text-slate-600 dark:text-zinc-300"
                        >
                          {locale === "en"
                            ? "Brent Override (USD/bbl, optional)"
                            : "Giá dầu Brent giả lập (USD/bbl)"}
                        </label>
                        <GlassInput
                          id="brent-override"
                          size="sm"
                          type="number"
                          step="0.1"
                          placeholder={
                            productsData?.latest_market.brent_usd_per_barrel !== undefined &&
                            productsData?.latest_market.brent_usd_per_barrel !== null
                              ? String(productsData.latest_market.brent_usd_per_barrel)
                              : locale === "en"
                                ? "Auto (latest Brent)"
                                : "Mặc định (Brent mới nhất)"
                          }
                          value={brentOverride}
                          onValueChange={(val) => setBrentOverride(val)}
                          clearLabel={locale === "en" ? "Clear Brent" : "Xóa giá Brent"}
                          className="w-full"
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="wti-override"
                          className="mb-1.5 block text-[11px] font-medium text-slate-600 dark:text-zinc-300"
                        >
                          {locale === "en"
                            ? "WTI Override (USD/bbl, optional)"
                            : "Giá dầu WTI giả lập (USD/thùng)"}
                        </label>
                        <GlassInput
                          id="wti-override"
                          size="sm"
                          type="number"
                          step="0.1"
                          placeholder={
                            spotlightCrude?.wti_spot !== undefined && spotlightCrude?.wti_spot !== null
                              ? String(spotlightCrude.wti_spot)
                              : locale === "en"
                                ? "Auto (latest WTI)"
                                : "Mặc định (WTI mới nhất)"
                          }
                          value={wtiOverride}
                          onValueChange={(val) => setWtiOverride(val)}
                          clearLabel={locale === "en" ? "Clear WTI" : "Xóa giá WTI"}
                          className="w-full"
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="fx-override"
                          className="mb-1.5 block text-[11px] font-medium text-slate-600 dark:text-zinc-300"
                        >
                          {locale === "en"
                            ? "USD/VND Override (optional)"
                            : "Tỷ giá USD/VND giả lập"}
                        </label>
                        <GlassInput
                          id="fx-override"
                          size="sm"
                          type="number"
                          step="1"
                          placeholder={
                            productsData?.latest_market.usd_vnd_rate !== undefined &&
                            productsData?.latest_market.usd_vnd_rate !== null
                              ? String(productsData.latest_market.usd_vnd_rate)
                              : locale === "en"
                                ? "Auto (latest USD/VND)"
                                : "Mặc định (USD/VND mới nhất)"
                          }
                          value={fxOverride}
                          onValueChange={(val) => setFxOverride(val)}
                          clearLabel={locale === "en" ? "Clear USD/VND" : "Xóa tỷ giá"}
                          className="w-full"
                        />
                      </div>

                      <div className="flex items-center pb-1">
                        <Checkbox
                          checked={persistToLog}
                          onChange={(checked) => setPersistToLog(checked)}
                          label={t.persistLog}
                          color="#0284c7"
                          size="sm"
                          theme={theme}
                        />
                      </div>

                      <div className="flex items-center gap-2">
                        {(brentOverride || wtiOverride || fxOverride || isSimulatedResult) && (
                          <GlassButton
                            size="sm"
                            aria-label={t.resetInputs}
                            onClick={() => void resetSimulation()}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                          </GlassButton>
                        )}
                        <GlassActionButton
                          material="tinted"
                          size="sm"
                          className="flex-1 bg-sky-600 text-white"
                          pendingLabel={t.running}
                          successLabel={locale === "en" ? "Updated" : "Đã cập nhật"}
                          errorLabel={locale === "en" ? "Retry" : "Thử lại"}
                          resetAfter={1800}
                          disabled={forecasting}
                          onAction={async () => {
                            await runLiveForecast();
                          }}
                        >
                          {t.runForecast}
                        </GlassActionButton>
                      </div>
                    </div>
                  </div>

                  {!activeForecast ? (
                    <EmptyPanel
                      message={
                        locale === "en"
                          ? "No persisted forecast available yet. Forecasts update automatically when upstream Brent or USD/VND data changes."
                          : "Chưa có dữ liệu dự báo mới nhất. Hệ thống sẽ tự động cập nhật khi có dữ liệu Brent hoặc USD/VND mới."
                      }
                    />
                  ) : (
                    <div className="space-y-4">
                      {selectedLoggedRow && (
                        <div className="glass-panel flex flex-wrap items-center justify-between gap-2 rounded-2xl px-4 py-3 font-mono text-xs text-slate-600 dark:text-zinc-300">
                          <span>
                            {locale === "en" ? "INSPECTING LOGGED RECORD:" : "ĐANG XEM BẢN GHI LƯU TRỮ:"}{" "}
                            <strong className="text-slate-900 dark:text-white">
                              {selectedLoggedRow.forecast_id}
                            </strong>{" "}
                            ({formatShortTime(selectedLoggedRow.forecasted_at_utc)})
                          </span>
                          <button
                            type="button"
                            onClick={() => setSelectedLoggedRow(null)}
                            className="rounded-full border border-sky-500/40 bg-sky-500/10 px-3 py-1 text-xs font-medium text-sky-700 transition hover:bg-sky-500/20 dark:text-sky-300"
                          >
                            {locale === "en" ? "Return to live batch" : "Quay lại bản dự báo mới nhất"}
                          </button>
                        </div>
                      )}

                      <div className="grid gap-4 md:grid-cols-3">
                        <div className="glass-panel rounded-2xl p-5">
                          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                            {locale === "en"
                              ? "Scenario 1 · Base No-BOG"
                              : "Kịch bản 1 · Không sử dụng Quỹ BOG"}
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-sky-700 dark:text-sky-300">
                            {formatVnd(
                              activeForecast.scenario_no_bog.predicted_price,
                              activeForecast.unit_code
                            )}
                          </div>
                          <div className="mt-1.5 font-mono text-[11px] text-slate-500 dark:text-zinc-400">
                            {activeForecast.scenario_no_bog.model_version} (
                            {activeForecast.scenario_no_bog.model_role}) · h={activeForecast.horizon}
                          </div>
                          {activeForecast.used_fallback && (
                            <FallbackBanner reason={activeForecast.fallback_reason} />
                          )}
                        </div>

                        <div className="glass-panel rounded-2xl p-5">
                          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                            {locale === "en"
                              ? "Scenario 2 · With-BOG (Conditional)"
                              : "Kịch bản 2 · Có sử dụng Quỹ BOG"}
                          </div>
                          <div
                            className={`mt-2 font-bold tabular-nums text-amber-700 dark:text-amber-300 ${
                              activeForecast.scenario_with_bog.available
                                ? "font-mono text-2xl"
                                : "text-lg leading-snug"
                            }`}
                          >
                            {activeForecast.scenario_with_bog.available
                              ? formatVnd(
                                  activeForecast.scenario_with_bog.predicted_price,
                                  activeForecast.unit_code
                                )
                              : t.bogNotActivated}
                          </div>
                          <p className="mt-1.5 text-xs leading-relaxed text-slate-600 dark:text-zinc-400">
                            {activeForecast.scenario_with_bog.assumption_note}
                          </p>
                        </div>

                        <div className="glass-panel rounded-2xl p-5">
                          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                            {locale === "en"
                              ? "BOG Probability · P(SPEND)"
                              : "Xác suất chi Quỹ BOG · P(SPEND)"}
                          </div>
                          <div className="mt-2 font-mono text-2xl font-bold tabular-nums text-slate-900 dark:text-white">
                            {formatPct(activeForecast.bog_probability.p_spend)}
                          </div>
                          <div className="mt-1.5 font-mono text-[11px] text-slate-500 dark:text-zinc-400">
                            {locale === "en" ? "Decision" : "Phân loại"}:{" "}
                            {activeForecast.bog_probability.predicted_label ?? "N/A"} ·{" "}
                            {t.decisionThreshold}: {activeForecast.bog_probability.threshold.toFixed(2)}
                          </div>
                          <p className="mt-1.5 text-xs leading-relaxed text-amber-700 dark:text-amber-300/90">
                            {activeForecast.bog_probability.provisional_note}
                          </p>
                        </div>
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* 04 · HISTORICAL PRICES & FORECAST LOG INSPECTOR */}
              {section === "history" && (
                <section className="space-y-4">
                  <PriceChart
                    official={combinedOfficial}
                    forecasts={combinedForecasts}
                    liveForecast={activeForecast}
                    liveForecastedAtUtc={forecastBatch?.forecasted_at_utc ?? null}
                    productId={selectedProduct}
                    unitCode={selectedUnit}
                    productLabel={getProductLabel(selectedProduct, locale)}
                    locale={locale}
                    theme={theme}
                  />
                  {(() => {
                    const PAGE_SIZE = 12;
                    const parseSortTime = (value: string | null | undefined) => {
                      if (!value) return 0;
                      const parsed = Date.parse(value);
                      return Number.isFinite(parsed) ? parsed : 0;
                    };
                    const allRows = [...combinedForecasts].sort((a, b) => {
                      const targetDiff =
                        parseSortTime(b.target_effective_at_local) -
                        parseSortTime(a.target_effective_at_local);
                      if (targetDiff !== 0) return targetDiff;
                      const createdDiff =
                        parseSortTime(b.forecasted_at_utc) -
                        parseSortTime(a.forecasted_at_utc);
                      if (createdDiff !== 0) return createdDiff;
                      return b.forecast_id.localeCompare(a.forecast_id);
                    });
                    const isBacktest = (r: LoggedForecastRow) => r.status.startsWith("backtest_");
                    const isReconciledRow = (r: LoggedForecastRow) =>
                      r.status.toLowerCase().includes("reconcil") || r.actual_price !== null;
                    const backtestOnlyRows = allRows.filter(isBacktest);
                    const reconciledRows = allRows.filter(isReconciledRow);
                    const pendingRows = allRows.filter((r) => !isReconciledRow(r));
                    const absErrors = reconciledRows
                      .map((r) =>
                        typeof r.abs_error === "number" && Number.isFinite(r.abs_error)
                          ? r.abs_error
                          : r.actual_price !== null
                            ? Math.abs(r.actual_price - r.scenario_no_bog)
                            : null
                      )
                      .filter((v): v is number => v !== null);
                    const avgMae =
                      absErrors.length > 0
                        ? absErrors.reduce((acc, v) => acc + v, 0) / absErrors.length
                        : null;
                    const visibleRows =
                      historyFilter === "reconciled"
                        ? reconciledRows
                        : historyFilter === "pending"
                          ? pendingRows
                          : historyFilter === "backtest"
                            ? backtestOnlyRows
                            : allRows;

                    const totalPages = Math.max(1, Math.ceil(visibleRows.length / PAGE_SIZE));
                    const currentPage = Math.min(Math.max(1, historyPage), totalPages);
                    const startIdx = (currentPage - 1) * PAGE_SIZE;
                    const endIdx = Math.min(startIdx + PAGE_SIZE, visibleRows.length);
                    const pagedRows = visibleRows.slice(startIdx, endIdx);

                    return (
                      <div className="space-y-4">
                        {/* Acceptance KPI Summary Strip */}
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                          <MetricCard
                            label={locale === "en" ? "Total Forecasts" : "Tổng bản ghi dự đoán"}
                            value={String(allRows.length)}
                            sublabel={`${getProductLabel(selectedProduct, locale)} · Backtest: ${backtestRows.length}`}
                          />
                          <MetricCard
                            label={locale === "en" ? "With Actual Price" : "Có giá thực tế đối chiếu"}
                            value={String(reconciledRows.length)}
                            sublabel={
                              allRows.length > 0
                                ? `${((reconciledRows.length / allRows.length) * 100).toFixed(1)}%`
                                : "0%"
                            }
                          />
                          <MetricCard
                            label={locale === "en" ? "Pending Actual" : "Chờ đối soát"}
                            value={String(pendingRows.length)}
                            sublabel={locale === "en" ? "Awaiting official price" : "Chờ giá công bố"}
                          />
                          <MetricCard
                            label={locale === "en" ? "History MAE" : "Sai số tuyệt đối TB (MAE)"}
                            value={avgMae !== null ? formatVnd(avgMae, "") : "—"}
                            sublabel={selectedUnit}
                          />
                        </div>

                        <div className="glass-panel rounded-2xl p-5 font-sans">
                          {/* Row 1: Title + Primary Actions */}
                          <div className="flex flex-wrap items-center justify-between gap-3 pb-3">
                            <div>
                              <h3 className="text-sm font-semibold tracking-tight text-slate-900 dark:text-white">
                                {locale === "en"
                                  ? "Forecast & Reconciliation Log"
                                  : "Lịch sử dự đoán & đối soát"}
                              </h3>
                              <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-400">
                                {locale === "en"
                                  ? `Sorted newest → oldest · ${visibleRows.length} matching records`
                                  : `Sắp xếp mới nhất → trễ nhất · ${visibleRows.length}/${allRows.length} bản ghi`}
                              </p>
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                onClick={() => void loadProductHistory(selectedProduct)}
                                className="rounded-full border border-slate-300/80 bg-white/75 px-3.5 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition-all duration-150 hover:border-sky-400 hover:bg-white hover:text-sky-700 active:scale-[0.98] dark:border-white/15 dark:bg-white/[0.06] dark:text-zinc-200 dark:hover:border-sky-400/60 dark:hover:bg-white/[0.1]"
                              >
                                {locale === "en" ? "Refresh" : "Làm mới"}
                              </button>
                              <button
                                type="button"
                                disabled={forecasting}
                                onClick={() => void runLiveForecast()}
                                className="rounded-full bg-sky-600 px-4 py-1.5 text-xs font-semibold text-white shadow-sm transition-all duration-150 hover:bg-sky-500 hover:shadow active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                {forecasting
                                  ? locale === "en"
                                    ? "Predicting..."
                                    : "Đang dự đoán..."
                                  : locale === "en"
                                    ? "Run Model Forecast"
                                    : "Chạy dự đoán & lưu"}
                              </button>
                            </div>
                          </div>

                          {/* Row 2: Filters + Backtest Toggle */}
                          <div className="flex flex-wrap items-center justify-between gap-3 border-y border-slate-200/70 py-2.5 dark:border-white/[0.08]">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {(
                                [
                                  ["all", locale === "en" ? "All" : "Tất cả", allRows.length],
                                  ["backtest", "Backtest / OOF", backtestOnlyRows.length],
                                  [
                                    "reconciled",
                                    locale === "en" ? "Matched" : "Đã đối chiếu",
                                    reconciledRows.length,
                                  ],
                                  [
                                    "pending",
                                    locale === "en" ? "Pending" : "Chờ đối soát",
                                    pendingRows.length,
                                  ],
                                ] as const
                              ).map(([key, label, count]) => (
                                <button
                                  key={key}
                                  type="button"
                                  onClick={() => {
                                    setHistoryFilter(key);
                                    setHistoryPage(1);
                                  }}
                                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-all duration-150 active:scale-[0.98] ${
                                    historyFilter === key
                                      ? "bg-sky-600 text-white shadow-sm"
                                      : "border border-slate-200/80 bg-white/60 text-slate-600 hover:border-sky-400/70 hover:text-sky-700 dark:border-white/10 dark:bg-white/[0.04] dark:text-zinc-300 dark:hover:border-sky-400/50 dark:hover:text-sky-300"
                                  }`}
                                >
                                  <span>{label}</span>
                                  <span
                                    className={`font-mono text-[10px] tabular-nums ${
                                      historyFilter === key
                                        ? "text-sky-100"
                                        : "text-slate-400 dark:text-zinc-500"
                                    }`}
                                  >
                                    {count}
                                  </span>
                                </button>
                              ))}
                            </div>
                            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600 transition-colors hover:text-slate-900 dark:text-zinc-300 dark:hover:text-white">
                              <input
                                type="checkbox"
                                checked={includeBacktest}
                                onChange={(e) => {
                                  setIncludeBacktest(e.target.checked);
                                  setHistoryPage(1);
                                }}
                                className="h-3.5 w-3.5 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                              />
                              <span>
                                {locale === "en"
                                  ? `Include Train/Val (${backtestRows.length})`
                                  : `Hiện dữ liệu kiểm chứng (${backtestRows.length})`}
                              </span>
                            </label>
                          </div>

                          {!visibleRows.length ? (
                            <div className="mt-4">
                              <EmptyPanel
                                message={
                                  locale === "en"
                                    ? "No forecast records match this filter. Click 'Run Model Forecast' to generate a new prediction."
                                    : "Chưa có bản ghi dự đoán phù hợp. Nhấn 'Chạy dự đoán & lưu' để model dự đoán ngay và lưu vào lịch sử."
                                }
                              />
                            </div>
                          ) : (
                            <>
                              <div className="mt-2 overflow-x-auto">
                                <table className="min-w-full divide-y divide-slate-200/70 text-left dark:divide-white/[0.08]">
                                  <thead className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">
                                    <tr>
                                      <th className="py-3 pr-4">
                                        {locale === "en" ? "Target Date" : "Kỳ điều chỉnh"}
                                      </th>
                                      <th className="py-3 pr-4">
                                        {locale === "en" ? "Model" : "Mô hình"}
                                      </th>
                                      <th className="py-3 pr-4 text-right">
                                        {locale === "en" ? "Predicted" : "Giá dự báo"}
                                      </th>
                                      <th className="py-3 pr-4 text-right">
                                        {locale === "en" ? "Actual" : "Giá thực tế"}
                                      </th>
                                      <th
                                        className="py-3 pr-4 text-right"
                                        title={
                                          locale === "en"
                                            ? "Predicted minus Actual (VND and %)"
                                            : "Giá dự báo trừ Giá thực tế (VND và %)"
                                        }
                                      >
                                        {locale === "en" ? "Error (P − A)" : "Sai số (Dự − Thực)"}
                                      </th>
                                      <th className="py-3 pr-4">
                                        {locale === "en" ? "Status" : "Trạng thái"}
                                      </th>
                                      <th className="py-3 text-right">
                                        {locale === "en" ? "Details" : "Chi tiết"}
                                      </th>
                                    </tr>
                                  </thead>
                                  <tbody className="divide-y divide-slate-100/80 text-xs dark:divide-white/[0.06]">
                                    {pagedRows.map((row) => {
                                      const signedDiff =
                                        row.actual_price !== null
                                          ? row.scenario_no_bog - row.actual_price
                                          : null;
                                      const absErr =
                                        typeof row.abs_error === "number" &&
                                        Number.isFinite(row.abs_error)
                                          ? row.abs_error
                                          : signedDiff !== null
                                            ? Math.abs(signedDiff)
                                            : null;
                                      const pctErr =
                                        signedDiff !== null &&
                                        row.actual_price !== null &&
                                        row.actual_price > 0
                                          ? (signedDiff / row.actual_price) * 100
                                          : null;
                                      const isReconciled = row.status
                                        .toLowerCase()
                                        .includes("reconcil");
                                      const isBacktestOof = row.status === "backtest_oof";
                                      const isBacktest2026 = row.status === "backtest_2026";
                                      const isBacktestV3 =
                                        row.status === "backtest_v3_2026" ||
                                        row.status === "backtest_unified_2026";
                                      const isBacktestUnified =
                                        row.status === "backtest_unified_2026";
                                      return (
                                        <tr
                                          key={row.forecast_id}
                                          className="transition-colors duration-150 hover:bg-white/60 dark:hover:bg-white/[0.04]"
                                        >
                                          <td className="py-3 pr-4 align-middle">
                                            <div className="font-mono text-xs font-semibold tabular-nums text-slate-900 dark:text-white">
                                              {formatShortTime(row.target_effective_at_local)}
                                            </div>
                                            <div className="mt-0.5 font-mono text-[10px] tabular-nums text-slate-400 dark:text-zinc-500">
                                              {locale === "en" ? "Logged " : "Lưu "}
                                              {formatShortTime(row.forecasted_at_utc)}
                                            </div>
                                          </td>
                                          <td
                                            className="py-3 pr-4 align-middle"
                                            title={`ID: ${row.forecast_id}`}
                                          >
                                            <div className="text-xs font-medium text-slate-700 dark:text-zinc-200">
                                              {row.model_version}
                                            </div>
                                            <div className="mt-0.5 max-w-[140px] truncate font-mono text-[10px] text-slate-400 dark:text-zinc-500">
                                              {row.forecast_id}
                                            </div>
                                          </td>
                                          <td className="py-3 pr-4 text-right align-middle">
                                            <div className="font-mono text-xs font-semibold tabular-nums text-sky-700 dark:text-sky-300">
                                              {formatVnd(row.scenario_no_bog, "")}
                                            </div>
                                            {row.scenario_with_bog !== null && (
                                              <div className="mt-0.5 font-mono text-[10px] tabular-nums text-slate-400 dark:text-zinc-500">
                                                BOG: {formatVnd(row.scenario_with_bog, "")}
                                              </div>
                                            )}
                                            {row.pi80_low !== null &&
                                              row.pi80_low !== undefined &&
                                              row.pi80_high !== null &&
                                              row.pi80_high !== undefined && (
                                                <div
                                                  className="mt-0.5 font-mono text-[10px] tabular-nums text-slate-400 dark:text-zinc-500"
                                                  title={
                                                    locale === "en"
                                                      ? "Conformal 80% interval from past residuals"
                                                      : "Khoảng tin cậy 80% tính từ sai số các kỳ trước"
                                                  }
                                                >
                                                  {`PI80: ${Math.round(row.pi80_low).toLocaleString("vi-VN")}–${Math.round(row.pi80_high).toLocaleString("vi-VN")}`}
                                                </div>
                                              )}
                                          </td>
                                          <td className="py-3 pr-4 text-right align-middle font-mono text-xs font-medium tabular-nums text-emerald-700 dark:text-emerald-400">
                                            {row.actual_price !== null
                                              ? formatVnd(row.actual_price, "")
                                              : "—"}
                                          </td>
                                          <td className="py-3 pr-4 text-right align-middle">
                                            <div
                                              className={`font-mono text-xs font-semibold tabular-nums ${
                                                absErr === null
                                                  ? "text-slate-400"
                                                  : absErr <= 300
                                                    ? "text-emerald-600 dark:text-emerald-400"
                                                    : absErr <= 800
                                                      ? "text-amber-600 dark:text-amber-400"
                                                      : "text-rose-600 dark:text-rose-400"
                                              }`}
                                            >
                                              {signedDiff !== null
                                                ? `${signedDiff > 0 ? "+" : ""}${Math.round(signedDiff).toLocaleString("vi-VN")}`
                                                : "—"}
                                            </div>
                                            {pctErr !== null && (
                                              <div className="mt-0.5 font-mono text-[10px] tabular-nums text-slate-400 dark:text-zinc-500">
                                                {`${pctErr > 0 ? "+" : ""}${pctErr.toFixed(2)}%`}
                                              </div>
                                            )}
                                          </td>
                                          <td className="py-3 pr-4 align-middle">
                                            <span
                                              className={`inline-flex whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                                                isReconciled || isBacktestV3
                                                  ? "border-emerald-400/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                                                  : isBacktest2026
                                                    ? "border-sky-400/40 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                                                    : isBacktestOof
                                                      ? "border-violet-400/40 bg-violet-500/10 text-violet-700 dark:text-violet-300"
                                                      : "border-amber-400/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                                              }`}
                                            >
                                              {isBacktestUnified
                                                ? "Unified 2026"
                                                : isBacktestV3
                                                  ? "V3.1 2026"
                                                  : isBacktestOof
                                                    ? "OOF 24–25"
                                                    : isBacktest2026
                                                      ? "V2 2026"
                                                      : isReconciled
                                                        ? locale === "en"
                                                          ? "Reconciled"
                                                          : "Đã đối soát"
                                                        : locale === "en"
                                                          ? "Pending"
                                                          : "Chờ đối soát"}
                                            </span>
                                          </td>
                                          <td className="py-3 text-right align-middle">
                                            <button
                                              type="button"
                                              onClick={() => {
                                                setSelectedLoggedRow(row);
                                                setSection("forecast");
                                              }}
                                              className="rounded-full border border-slate-300/80 bg-white/75 px-3 py-1 text-[11px] font-medium text-slate-800 transition-all duration-150 hover:border-sky-500 hover:bg-sky-50 hover:text-sky-700 active:scale-[0.97] dark:border-white/15 dark:bg-white/[0.06] dark:text-white dark:hover:border-sky-400 dark:hover:bg-sky-500/15 dark:hover:text-sky-300"
                                            >
                                              {locale === "en" ? "View" : "Xem"}
                                            </button>
                                          </td>
                                        </tr>
                                      );
                                    })}
                                  </tbody>
                                </table>
                              </div>

                              {/* Pagination Footer */}
                              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200/70 pt-3 dark:border-white/[0.08]">
                                <span className="text-xs text-slate-500 dark:text-zinc-400">
                                  {locale === "en" ? "Showing " : "Hiển thị "}
                                  <span className="font-mono font-medium tabular-nums text-slate-700 dark:text-zinc-200">
                                    {startIdx + 1}–{endIdx}
                                  </span>
                                  {locale === "en" ? " of " : " / "}
                                  <span className="font-mono font-medium tabular-nums text-slate-700 dark:text-zinc-200">
                                    {visibleRows.length}
                                  </span>
                                  {locale === "en" ? " records" : " bản ghi"}
                                </span>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    disabled={currentPage <= 1}
                                    onClick={() => setHistoryPage((p) => Math.max(1, p - 1))}
                                    className="rounded-full border border-slate-300/80 bg-white/75 px-3.5 py-1 text-xs font-medium text-slate-700 transition-all duration-150 hover:border-sky-400 hover:text-sky-700 active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:bg-white/[0.06] dark:text-zinc-200 dark:hover:border-sky-400/60"
                                  >
                                    {locale === "en" ? "« Prev" : "« Trước"}
                                  </button>
                                  <span className="min-w-[84px] text-center font-mono text-xs font-medium tabular-nums text-slate-700 dark:text-zinc-200">
                                    {locale === "en"
                                      ? `Page ${currentPage}/${totalPages}`
                                      : `Trang ${currentPage}/${totalPages}`}
                                  </span>
                                  <button
                                    type="button"
                                    disabled={currentPage >= totalPages}
                                    onClick={() =>
                                      setHistoryPage((p) => Math.min(totalPages, p + 1))
                                    }
                                    className="rounded-full border border-slate-300/80 bg-white/75 px-3.5 py-1 text-xs font-medium text-slate-700 transition-all duration-150 hover:border-sky-400 hover:text-sky-700 active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:bg-white/[0.06] dark:text-zinc-200 dark:hover:border-sky-400/60"
                                  >
                                    {locale === "en" ? "Next »" : "Sau »"}
                                  </button>
                                </div>
                              </div>
                            </>
                          )}
                        </div>
                      </div>
                    );
                  })()}
                </section>
              )}

              {/* 05 · BOG ANALYSIS */}
              {section === "bog" && (
                <section className="space-y-4">
                  <div className="rounded-2xl border border-amber-300/70 bg-amber-50/75 px-5 py-3.5 text-xs text-amber-900 backdrop-blur-md dark:border-amber-400/25 dark:bg-amber-950/30 dark:text-amber-200">
                    <span className="font-mono font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-400">
                      BOG GOVERNANCE NOTICE:
                    </span>{" "}
                    With-BOG scenarios are activated strictly when the BOG probability model
                    predicts <code>SPEND</code> (<code>P(SPEND) &gt;= threshold</code>) and
                    sufficient historical positive SPEND samples exist. Hypothetical adjustments are
                    not official government prices and are not causally verified.
                  </div>

                  {!activeForecast ? (
                    <EmptyPanel message={locale === "en" ? "No persisted forecast available yet to inspect BOG probability and conditional scenarios." : "Chưa có bản dự báo để hiển thị xác suất và kịch bản Quỹ BOG."} />
                  ) : (
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <MetricCard
                        label="P(SPEND)"
                        value={formatPct(activeForecast.bog_probability.p_spend)}
                        sublabel={`Threshold: ${activeForecast.bog_probability.threshold.toFixed(2)}`}
                      />
                      <MetricCard
                        label="BOG Decision"
                        value={activeForecast.bog_probability.predicted_label ?? "N/A"}
                        sublabel={`Calibration Verified: ${String(activeForecast.bog_probability.calibration_verified)}`}
                      />
                      <MetricCard
                        label="Base No-BOG Forecast"
                        value={formatVnd(
                          activeForecast.scenario_no_bog.predicted_price,
                          activeForecast.unit_code
                        )}
                      />
                      <MetricCard
                        label="With-BOG Hypothetical"
                        value={
                          activeForecast.scenario_with_bog.available
                            ? formatVnd(
                                activeForecast.scenario_with_bog.predicted_price,
                                activeForecast.unit_code
                              )
                            : "Not Activated"
                        }
                        delta={
                          activeForecast.scenario_with_bog.available
                            ? formatDelta(
                                activeForecast.scenario_with_bog.scenario_delta,
                                activeForecast.unit_code
                              )
                            : undefined
                        }
                        deltaTone="positive"
                      />
                    </div>
                  )}
                </section>
              )}

              {/* 07 · RECONCILIATION */}
              {section === "reconciliation" && (
                <section className="space-y-4">
                  <div className="glass-panel flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-4">
                    <div>
                      <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-slate-600 dark:text-zinc-300">
                        ACTUAL-VS-FORECAST RECONCILIATION ({reconcileHistory?.count ?? 0} RUNS)
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={reconciling}
                      onClick={() => void triggerReconciliation()}
                      className="rounded-full bg-sky-600 px-4 py-1.5 font-mono text-[11px] font-semibold uppercase text-white transition hover:bg-sky-700 disabled:opacity-50"
                    >
                      {reconciling ? "RECONCILING..." : "RUN RECONCILIATION"}
                    </button>
                  </div>

                  {!reconcileHistory?.runs?.length ? (
                    <EmptyPanel message="No reconciliation runs recorded yet." />
                  ) : (
                    <div className="glass-panel overflow-x-auto rounded-2xl">
                      <table className="min-w-full divide-y divide-slate-200/70 text-left text-xs dark:divide-white/[0.08]">
                        <thead className="bg-white/40 font-mono text-[10px] uppercase text-slate-500 dark:bg-white/[0.03] dark:text-zinc-400">
                          <tr>
                            <th className="px-4 py-2.5">Run ID</th>
                            <th className="px-4 py-2.5">Reconciled (UTC)</th>
                            <th className="px-4 py-2.5 text-right">Matched</th>
                            <th className="px-4 py-2.5 text-right">MAE</th>
                            <th className="px-4 py-2.5 text-right">RMSE</th>
                            <th className="px-4 py-2.5">Retrain Flag</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100/80 font-mono text-[11px] tabular-nums dark:divide-white/[0.06]">
                          {reconcileHistory.runs.map((run) => (
                            <tr
                              key={run.reconciliation_id}
                              className="transition-colors hover:bg-white/50 dark:hover:bg-white/[0.04]"
                            >
                              <td className="px-4 py-2 text-slate-900 dark:text-white">{run.reconciliation_id}</td>
                              <td className="px-4 py-2 text-slate-500 dark:text-zinc-400">
                                {formatShortTime(run.reconciled_at_utc)}
                              </td>
                              <td className="px-4 py-2 text-right text-slate-900 dark:text-white">
                                {run.matched_count}/{run.total_reconciled_count}
                              </td>
                              <td className="px-4 py-2 text-right text-slate-900 dark:text-white">{run.mae ?? "—"}</td>
                              <td className="px-4 py-2 text-right text-slate-900 dark:text-white">{run.rmse ?? "—"}</td>
                              <td className="px-4 py-2">
                                {run.retrain_recommended ? (
                                  <span className="text-amber-600 dark:text-amber-400">RECOMMENDED</span>
                                ) : (
                                  <span className="text-emerald-600 dark:text-emerald-400">NO</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {/* 08 · MODEL PERFORMANCE */}
              {section === "performance" && <ModelPerformanceView metrics={metricsData} />}

              {/* 09 · MLOPS MONITORING */}
              {section === "monitoring" && (
                <MLOpsMonitoringView statusData={statusData} metrics={metricsData} />
              )}

              {/* 10 · DATA QUALITY */}
              {section === "data-quality" && (
                <section className="grid gap-3 md:grid-cols-3">
                  {Object.entries(freshnessSources).map(([srcName, info]) => (
                    <MetricCard
                      key={srcName}
                      label={srcName.toUpperCase()}
                      value={info.latest_date ?? "—"}
                      sublabel={`Updated cadence: ${info.max_age_days ?? "—"}d`}
                      badge="TRACKED"
                      delta={info.latest_date ? "Observation recorded" : "No observations"}
                      deltaTone="neutral"
                    />
                  ))}
                </section>
              )}

              {/* 11 · SYSTEM HEALTH */}
              {section === "health" && (
                <SystemHealthView
                  health={health}
                  readyInfo={readyInfo}
                  statusData={statusData}
                />
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}

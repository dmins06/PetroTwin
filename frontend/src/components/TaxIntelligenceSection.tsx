"use client";

import React, { useEffect, useMemo, useState } from "react";
import { petroTwinApi } from "@/lib/api";
import type {
  CrudeOilMarketResponse,
  TaxComponentSnapshot,
  TaxHistoryItem,
  TaxPolicyResponse,
  TaxScenarioResponse,
} from "@/lib/types";
import type { Locale } from "@/lib/i18n";

export interface TaxIntelligenceSectionProps {
  mode: "overview" | "market" | "forecast";
  productId: string;
  locale: Locale;
  baselineForecastPrice?: number | null;
}

type TimeRange = "1M" | "3M" | "6M" | "1Y" | "ALL";

export function formatTaxStatusLabel(
  status: string,
  verification: string,
  locale: Locale
): { label: string; tone: "emerald" | "amber" | "slate" | "sky" } {
  if (verification !== "verified" || status === "unverified") {
    return {
      label: locale === "en" ? "Unverified" : "Chưa xác minh",
      tone: "amber",
    };
  }
  switch (status) {
    case "taxable_positive":
      return { label: locale === "en" ? "Verified · Taxable" : "Đã xác minh · Chịu thuế", tone: "emerald" };
    case "zero_rated":
      return { label: locale === "en" ? "Verified · Zero-rated (0%)" : "Đã xác minh · Thuế suất 0%", tone: "sky" };
    case "no_declaration_payment_required":
      return {
        label: locale === "en" ? "No VAT Declaration/Payment" : "Không phải kê khai, nộp thuế",
        tone: "sky",
      };
    case "not_taxable":
      return { label: locale === "en" ? "Not Taxable" : "Không chịu thuế", tone: "slate" };
    case "not_applicable":
      return { label: locale === "en" ? "Not Applicable" : "Không áp dụng", tone: "slate" };
    default:
      return { label: status, tone: "slate" };
  }
}

export function formatTaxPrimaryValue(comp: TaxComponentSnapshot | undefined, locale: Locale): string {
  if (!comp || comp.verification_status !== "verified" || !comp.found) {
    return locale === "en" ? "Unverified" : "Chưa xác minh";
  }
  if (comp.tax_status === "not_taxable") {
    return locale === "en" ? "Not taxable" : "Không chịu thuế";
  }
  if (comp.tax_status === "no_declaration_payment_required") {
    return locale === "en" ? "0% (No decl./pay)" : "0% (Không kê khai)";
  }
  if (comp.tax_type === "EPT") {
    const amt = comp.tax_amount ?? 0;
    const unit = comp.tax_unit === "VND/kg" ? "VND/kg" : locale === "en" ? "VND/L" : "VND/lít";
    return `${amt.toLocaleString("en-US")} ${unit}`;
  }
  if (comp.tax_rate !== null && comp.tax_rate !== undefined) {
    return `${comp.tax_rate}%`;
  }
  return locale === "en" ? "Unverified" : "Chưa xác minh";
}

function StepLineChart({
  title,
  unit,
  items,
  valueAccessor,
  color,
}: {
  title: string;
  unit: string;
  items: TaxHistoryItem[];
  valueAccessor: (item: TaxHistoryItem) => number | null;
  color: string;
}) {
  const valid = items
    .map((it) => ({
      date: it.effective_from ?? "",
      val: valueAccessor(it),
      doc: it.document_number ?? "—",
      status: it.tax_status,
    }))
    .filter((p) => p.date && p.val !== null) as Array<{
    date: string;
    val: number;
    doc: string;
    status: string;
  }>;

  if (valid.length === 0) {
    return (
      <div className="glass-panel rounded-xl p-4 text-xs text-slate-500 dark:text-[#848E9C]">
        <div className="font-semibold text-slate-800 dark:text-[#EAECEF]">{title}</div>
        <p className="mt-2">No verified numeric series for this range ({unit}).</p>
      </div>
    );
  }

  const w = 520;
  const h = 150;
  const padL = 46;
  const padR = 14;
  const padT = 14;
  const padB = 24;
  const vals = valid.map((v) => v.val);
  const minV = Math.min(0, ...vals);
  const maxV = Math.max(...vals, minV + 1);
  const xStep = valid.length > 1 ? (w - padL - padR) / (valid.length - 1) : 0;

  const points: string[] = [];
  valid.forEach((pt, idx) => {
    const x = padL + idx * xStep;
    const y = padT + ((maxV - pt.val) / (maxV - minV)) * (h - padT - padB);
    if (idx > 0) {
      const prevY =
        padT + ((maxV - valid[idx - 1].val) / (maxV - minV)) * (h - padT - padB);
      // Step-line: horizontal hold at previous statutory rate until new effective_from (no linear interpolation!)
      points.push(`${x.toFixed(1)},${prevY.toFixed(1)}`);
    }
    points.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  });

  return (
    <div className="glass-panel rounded-xl p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs font-semibold text-slate-800 dark:text-[#EAECEF]">{title}</div>
        <span className="font-mono text-[11px] text-slate-500 dark:text-[#848E9C]">
          Step-line · {unit}
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="mt-2 h-36 w-full" role="img" aria-label={title}>
        <line x1={padL} y1={padT} x2={padL} y2={h - padB} stroke="currentColor" strokeOpacity={0.2} />
        <line x1={padL} y1={h - padB} x2={w - padR} y2={h - padB} stroke="currentColor" strokeOpacity={0.2} />
        <text x={4} y={padT + 8} fontSize={9} fill="currentColor" opacity={0.65}>
          {maxV.toLocaleString("en-US")}
        </text>
        <text x={4} y={h - padB} fontSize={9} fill="currentColor" opacity={0.65}>
          {minV.toLocaleString("en-US")}
        </text>
        <polyline fill="none" stroke={color} strokeWidth={2.2} points={points.join(" ")} />
        <text x={padL} y={h - 6} fontSize={9} fill="currentColor" opacity={0.65}>
          {valid[0].date}
        </text>
        <text x={w - padR - 58} y={h - 6} fontSize={9} fill="currentColor" opacity={0.65}>
          {valid[valid.length - 1].date}
        </text>
      </svg>
    </div>
  );
}

export function TaxIntelligenceSection({
  mode,
  productId,
  locale,
  baselineForecastPrice,
}: TaxIntelligenceSectionProps) {
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const [taxPolicy, setTaxPolicy] = useState<TaxPolicyResponse | null>(null);
  const [taxHistory, setTaxHistory] = useState<TaxHistoryItem[]>([]);
  const [crudeOil, setCrudeOil] = useState<CrudeOilMarketResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [expandedCard, setExpandedCard] = useState<string | null>(null);
  const [timeRange, setTimeRange] = useState<TimeRange>("ALL");
  const [crudeChartMode, setCrudeChartMode] = useState<"brent_wti" | "wti" | "spread">("brent_wti");

  // Tax What-If Simulator state
  const [hypVat, setHypVat] = useState<string>("10");
  const [hypEpt, setHypEpt] = useState<string>("2000");
  const [hypSct, setHypSct] = useState<string>("");
  const [scenarioResult, setScenarioResult] = useState<TaxScenarioResponse | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLocalError(null);

    const tasks: Promise<unknown>[] = [
      petroTwinApi
        .getTaxPolicy(productId, todayIso)
        .then((res) => {
          if (active) setTaxPolicy(res);
        })
        .catch((err) => {
          if (active) setLocalError(err instanceof Error ? err.message : "Tax policy endpoint unavailable");
        }),
    ];

    if (mode === "market") {
      tasks.push(
        petroTwinApi
          .getTaxHistory(productId)
          .then((res) => {
            if (active) setTaxHistory(res.policies ?? []);
          })
          .catch(() => {
            /* Graceful degradation when older backend is serving */
          }),
        petroTwinApi
          .getCrudeOilMarket(365)
          .then((res) => {
            if (active) setCrudeOil(res);
          })
          .catch(() => {
            /* Graceful degradation */
          })
      );
    }

    void Promise.all(tasks).finally(() => {
      if (active) setLoading(false);
    });
    return () => {
      active = false;
    };
  }, [productId, mode, todayIso]);

  const filteredHistory = useMemo(() => {
    if (timeRange === "ALL") return taxHistory;
    const daysMap: Record<Exclude<TimeRange, "ALL">, number> = {
      "1M": 31,
      "3M": 92,
      "6M": 183,
      "1Y": 366,
    };
    const cutoff = new Date();
    cutoff.setDate(cutoff.getDate() - daysMap[timeRange]);
    const cutoffIso = cutoff.toISOString().slice(0, 10);
    return taxHistory.filter((p) => (p.effective_to || "9999-12-31") >= cutoffIso);
  }, [taxHistory, timeRange]);

  const runWhatIf = async () => {
    const basePrice = baselineForecastPrice && baselineForecastPrice > 0 ? baselineForecastPrice : 22000;
    setSimLoading(true);
    setSimError(null);
    try {
      const res = await petroTwinApi.simulateTaxScenario({
        scenario_name: `what_if_${productId}`,
        product_id: productId,
        target_date: todayIso,
        baseline_forecast_vnd: basePrice,
        hypothetical_vat_rate: hypVat.trim() !== "" ? Number(hypVat) : null,
        hypothetical_ept_amount: hypEpt.trim() !== "" ? Number(hypEpt) : null,
        hypothetical_sct_rate: hypSct.trim() !== "" ? Number(hypSct) : null,
      });
      setScenarioResult(res);
    } catch (err) {
      setSimError(err instanceof Error ? err.message : "Tax scenario simulation unavailable.");
    } finally {
      setSimLoading(false);
    }
  };

  if (localError && !taxPolicy) {
    return (
      <div className="glass-panel rounded-2xl border border-amber-500/30 p-4 text-xs text-amber-700 dark:text-amber-300">
        {locale === "en"
          ? `Tax Intelligence V2 endpoint not yet active on connected backend (${localError}). Core dashboard remains operational.`
          : `Endpoint Tax Intelligence V2 chưa kích hoạt trên backend đang kết nối (${localError}). Các chức năng chính vẫn hoạt động bình thường.`}
      </div>
    );
  }

  const snap = taxPolicy?.snapshot;

  if (mode === "overview") {
    const cards: Array<{ key: string; title: string; subtitle: string; comp?: TaxComponentSnapshot; extraNote?: string }> = [
      {
        key: "VAT",
        title: locale === "en" ? "VAT" : "Thuế GTGT (VAT)",
        subtitle: locale === "en" ? "Value Added Tax (%)" : "Thuế giá trị gia tăng (%)",
        comp: snap?.vat,
      },
      {
        key: "EPT",
        title: locale === "en" ? "Environmental Tax (EPT)" : "Thuế BVMT (EPT)",
        subtitle: locale === "en" ? "Fixed statutory VND/L" : "Mức tuyệt đối VND/lít",
        comp: snap?.ept,
      },
      {
        key: "SCT",
        title: locale === "en" ? "Special Consumption (SCT)" : "Thuế TTĐB (SCT)",
        subtitle: locale === "en" ? "Excise tax (%)" : "Thuế tiêu thụ đặc biệt (%)",
        comp: snap?.sct,
      },
      {
        key: "IMPORT_DUTY",
        title: locale === "en" ? "Import Duty" : "Thuế Nhập khẩu",
        subtitle: locale === "en" ? "Weighted Avg Actual vs MFN" : "Bình quân gia quyền vs MFN",
        comp: snap?.import_duty_weighted,
        extraNote:
          snap?.import_duty_mfn?.tax_rate !== null && snap?.import_duty_mfn?.tax_rate !== undefined
            ? `MFN ceiling: ${snap.import_duty_mfn.tax_rate}% (NOT actual weighted avg)`
            : undefined,
      },
    ];

    return (
      <section className="space-y-3" aria-label="Current Tax Policies">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-[#EAECEF]">
              {locale === "en" ? "Current Tax Policies" : "Chính sách thuế hiện hành"}
            </h2>
            <p className="text-xs text-slate-500 dark:text-[#848E9C]">
              {locale === "en"
                ? `Statutory fuel taxes for ${productId} (${todayIso}) · Rule-Based Tax Policy Engine`
                : `Thuế xăng dầu pháp định cho ${productId} (${todayIso}) · Rule-Based Tax Policy Engine`}
            </p>
          </div>
          {taxPolicy?.is_e10_provisional && (
            <span className="rounded-full border border-amber-400/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-700 dark:text-amber-300">
              {locale === "en"
                ? "E10 Provisional · Short actual history (since 2025-07-31)"
                : "E10 Thử nghiệm (Provisional) · Lịch sử thực tế ngắn (từ 31/07/2025)"}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {cards.map(({ key, title, subtitle, comp, extraNote }) => {
            const st = formatTaxStatusLabel(
              comp?.tax_status ?? "unverified",
              comp?.verification_status ?? "unverified",
              locale
            );
            const badgeClass =
              st.tone === "emerald"
                ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/30"
                : st.tone === "sky"
                  ? "bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/30"
                  : st.tone === "amber"
                    ? "bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/30"
                    : "bg-slate-500/10 text-slate-600 dark:text-slate-300 border-slate-500/30";
            const isExpanded = expandedCard === key;
            return (
              <div key={key} className="glass-panel rounded-2xl p-4 transition-all">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold text-slate-900 dark:text-[#EAECEF]">{title}</div>
                    <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">{subtitle}</div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setExpandedCard(isExpanded ? null : key)}
                    className="rounded-md border border-slate-200/80 px-1.5 py-0.5 text-[10px] text-slate-500 hover:text-slate-900 dark:border-white/10 dark:text-[#848E9C] dark:hover:text-white"
                  >
                    {isExpanded ? "−" : "+"}
                  </button>
                </div>

                <div className="mt-3 font-mono text-lg font-bold tabular-nums text-slate-900 dark:text-[#EAECEF]">
                  {loading ? "..." : formatTaxPrimaryValue(comp, locale)}
                </div>

                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <span className={`rounded-md border px-2 py-0.5 text-[10px] font-medium ${badgeClass}`}>
                    {st.label}
                  </span>
                </div>

                {extraNote && (
                  <p className="mt-1.5 text-[10px] text-slate-500 dark:text-[#848E9C]">{extraNote}</p>
                )}

                {isExpanded && comp && (
                  <dl className="mt-3 space-y-1 border-t border-slate-200/60 pt-2 text-[11px] text-slate-600 dark:border-white/10 dark:text-[#848E9C]">
                    <div className="flex justify-between">
                      <dt>{locale === "en" ? "Document:" : "Văn bản:"}</dt>
                      <dd className="font-mono text-slate-900 dark:text-[#EAECEF]">{comp.document_number ?? "—"}</dd>
                    </div>
                    <div className="flex justify-between">
                      <dt>{locale === "en" ? "Effective:" : "Hiệu lực:"}</dt>
                      <dd className="font-mono">
                        {comp.effective_from ?? "—"} → {comp.effective_to ?? "∞"}
                      </dd>
                    </div>
                    {comp.source_url && (
                      <a
                        href={comp.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-block text-sky-600 underline hover:text-sky-500 dark:text-sky-400"
                      >
                        {locale === "en" ? "Official source ↗" : "Văn bản gốc ↗"}
                      </a>
                    )}
                  </dl>
                )}
              </div>
            );
          })}
        </div>
      </section>
    );
  }

  if (mode === "market") {
    const pctHistory = filteredHistory.filter((p) => p.tax_type === "VAT" || p.tax_type === "SCT");
    const eptHistory = filteredHistory.filter((p) => p.tax_type === "EPT");
    return (
      <section className="space-y-4">
        {/* Brent & WTI Spot Market Panel */}
        {crudeOil && (
          <div className="glass-panel rounded-2xl p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-slate-900 dark:text-[#EAECEF]">
                  {locale === "en"
                    ? "Global Crude Oil Spot (EIA/FRED)"
                    : "Dầu thô thế giới giao ngay — Spot (EIA/FRED)"}
                </h3>
                <p className="text-xs text-slate-500 dark:text-[#848E9C]">
                  Brent (`DCOILBRENTEU`) · WTI (`DCOILWTICO`) · {crudeOil.unit} (Spot — not Futures/CFD)
                </p>
              </div>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
              <div className="rounded-xl border border-slate-200/70 bg-white/50 p-3 dark:border-white/10 dark:bg-white/[0.03]">
                <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">Brent Spot</div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900 dark:text-[#EAECEF]">
                  {crudeOil.latest.brent_spot !== null ? `$${crudeOil.latest.brent_spot.toFixed(2)}` : "—"}
                </div>
                <div className="font-mono text-[10px] text-slate-400">{crudeOil.latest.brent_date ?? "—"}</div>
              </div>
              <div className="rounded-xl border border-slate-200/70 bg-white/50 p-3 dark:border-white/10 dark:bg-white/[0.03]">
                <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">WTI Spot</div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900 dark:text-[#EAECEF]">
                  {crudeOil.latest.wti_spot !== null ? `$${crudeOil.latest.wti_spot.toFixed(2)}` : "—"}
                </div>
                <div className="font-mono text-[10px] text-slate-400">{crudeOil.latest.wti_date ?? "—"}</div>
              </div>
              <div className="rounded-xl border border-slate-200/70 bg-white/50 p-3 dark:border-white/10 dark:bg-white/[0.03]">
                <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">Brent − WTI Spread</div>
                <div className="mt-1 font-mono text-base font-bold text-sky-600 dark:text-sky-400">
                  {crudeOil.latest.brent_wti_spread !== null
                    ? `${crudeOil.latest.brent_wti_spread >= 0 ? "+" : ""}$${crudeOil.latest.brent_wti_spread.toFixed(2)}`
                    : "—"}
                </div>
                <div className="font-mono text-[10px] text-slate-400">USD/bbl</div>
              </div>
              <div className="rounded-xl border border-slate-200/70 bg-white/50 p-3 dark:border-white/10 dark:bg-white/[0.03]">
                <div className="text-[11px] text-slate-500 dark:text-[#848E9C]">USD/VND (SBV)</div>
                <div className="mt-1 font-mono text-base font-bold text-slate-900 dark:text-[#EAECEF]">
                  {crudeOil.latest.usd_vnd !== null ? crudeOil.latest.usd_vnd.toLocaleString("en-US") : "—"}
                </div>
                <div className="font-mono text-[10px] text-slate-400">{crudeOil.latest.fx_date ?? "—"}</div>
              </div>
            </div>

            {/* Interactive Brent & WTI Spot Chart */}
            {crudeOil.series.length > 1 && (() => {
              const pts = crudeOil.series.filter((p) =>
                crudeChartMode === "wti"
                  ? p.wti_spot !== null
                  : crudeChartMode === "spread"
                    ? p.brent_wti_spread !== null
                    : p.brent_spot !== null || p.wti_spot !== null
              );
              if (pts.length < 2) return null;
              const w = 680;
              const h = 175;
              const padL = 48;
              const padR = 14;
              const padT = 14;
              const padB = 24;
              const allVals: number[] = [];
              pts.forEach((p) => {
                if (crudeChartMode === "spread" && p.brent_wti_spread !== null) allVals.push(p.brent_wti_spread);
                else {
                  if (crudeChartMode === "brent_wti" && p.brent_spot !== null) allVals.push(p.brent_spot);
                  if (p.wti_spot !== null) allVals.push(p.wti_spot);
                }
              });
              const minV = Math.min(...allVals);
              const maxV = Math.max(...allVals, minV + 1);
              const xAt = (i: number) => padL + (i / (pts.length - 1)) * (w - padL - padR);
              const yAt = (v: number) => padT + ((maxV - v) / (maxV - minV)) * (h - padT - padB);
              const brentLine = pts
                .map((p, i) => (p.brent_spot !== null ? `${xAt(i).toFixed(1)},${yAt(p.brent_spot).toFixed(1)}` : null))
                .filter(Boolean)
                .join(" ");
              const wtiLine = pts
                .map((p, i) => (p.wti_spot !== null ? `${xAt(i).toFixed(1)},${yAt(p.wti_spot).toFixed(1)}` : null))
                .filter(Boolean)
                .join(" ");
              const spreadLine = pts
                .map((p, i) => (p.brent_wti_spread !== null ? `${xAt(i).toFixed(1)},${yAt(p.brent_wti_spread).toFixed(1)}` : null))
                .filter(Boolean)
                .join(" ");
              return (
                <div className="mt-4 rounded-xl border border-slate-200/70 bg-white/40 p-3 dark:border-white/10 dark:bg-white/[0.02]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-3 text-[11px] font-medium">
                      {crudeChartMode !== "spread" && (
                        <>
                          {crudeChartMode === "brent_wti" && (
                            <span className="inline-flex items-center gap-1 text-sky-600 dark:text-sky-400">
                              <span className="h-2 w-2 rounded-full bg-sky-500" /> Brent Spot
                            </span>
                          )}
                          <span className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
                            <span className="h-2 w-2 rounded-full bg-emerald-500" /> WTI Spot
                          </span>
                        </>
                      )}
                      {crudeChartMode === "spread" && (
                        <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400">
                          <span className="h-2 w-2 rounded-full bg-amber-500" /> Brent − WTI Spread (USD/bbl)
                        </span>
                      )}
                    </div>
                    <div className="flex gap-1">
                      {(
                        [
                          ["brent_wti", "Brent vs WTI"],
                          ["wti", "WTI Spot"],
                          ["spread", "Spread"],
                        ] as const
                      ).map(([mKey, mLbl]) => (
                        <button
                          key={mKey}
                          type="button"
                          onClick={() => setCrudeChartMode(mKey)}
                          className={`rounded-md px-2 py-0.5 text-[10px] font-medium ${
                            crudeChartMode === mKey
                              ? "bg-sky-600 text-white"
                              : "border border-slate-200/80 text-slate-600 dark:border-white/10 dark:text-[#848E9C]"
                          }`}
                        >
                          {mLbl}
                        </button>
                      ))}
                    </div>
                  </div>
                  <svg viewBox={`0 0 ${w} ${h}`} className="mt-2 h-44 w-full" role="img" aria-label="Brent and WTI Crude Oil Spot Chart">
                    <line x1={padL} y1={padT} x2={padL} y2={h - padB} stroke="currentColor" strokeOpacity={0.2} />
                    <line x1={padL} y1={h - padB} x2={w - padR} y2={h - padB} stroke="currentColor" strokeOpacity={0.2} />
                    <text x={4} y={padT + 8} fontSize={9} fill="currentColor" opacity={0.65}>
                      ${maxV.toFixed(1)}
                    </text>
                    <text x={4} y={h - padB} fontSize={9} fill="currentColor" opacity={0.65}>
                      ${minV.toFixed(1)}
                    </text>
                    {crudeChartMode === "brent_wti" && (
                      <polyline fill="none" stroke="#0EA5E9" strokeWidth={1.8} points={brentLine} />
                    )}
                    {crudeChartMode !== "spread" && (
                      <polyline fill="none" stroke="#10B981" strokeWidth={2} points={wtiLine} />
                    )}
                    {crudeChartMode === "spread" && (
                      <polyline fill="none" stroke="#F59E0B" strokeWidth={2} points={spreadLine} />
                    )}
                    <text x={padL} y={h - 6} fontSize={9} fill="currentColor" opacity={0.65}>
                      {pts[0].date}
                    </text>
                    <text x={w - padR - 58} y={h - 6} fontSize={9} fill="currentColor" opacity={0.65}>
                      {pts[pts.length - 1].date}
                    </text>
                  </svg>
                </div>
              );
            })()}
          </div>
        )}

        {/* Historical Tax Policy Step-Line Charts (Separate % vs VND/L axes!) */}
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-[#EAECEF]">
              {locale === "en"
                ? `Tax Policy History — ${productId} (2018-08-21 → Present)`
                : `Lịch sử Chính sách Thuế — ${productId} (21/08/2018 → Hiện tại)`}
            </h3>
            <div className="flex gap-1">
              {(["1M", "3M", "6M", "1Y", "ALL"] as TimeRange[]).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setTimeRange(r)}
                  className={`rounded-md px-2 py-0.5 font-mono text-[11px] ${
                    timeRange === r
                      ? "bg-sky-600 text-white"
                      : "border border-slate-200/80 text-slate-600 dark:border-white/10 dark:text-[#848E9C]"
                  }`}
                >
                  {r}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <StepLineChart
              title={locale === "en" ? "VAT Statutory Rate (%)" : "Lịch sử Thuế GTGT — VAT (%)"}
              unit="%"
              items={pctHistory.filter((p) => p.tax_type === "VAT")}
              valueAccessor={(it) =>
                it.tax_status === "no_declaration_payment_required" ? 0 : it.tax_rate
              }
              color="#0EA5E9"
            />
            <StepLineChart
              title={locale === "en" ? "Environmental Protection Tax (VND/L)" : "Lịch sử Thuế BVMT — EPT (VND/lít)"}
              unit="VND/L"
              items={eptHistory}
              valueAccessor={(it) => it.tax_amount}
              color="#10B981"
            />
          </div>
        </div>
      </section>
    );
  }

  // mode === "forecast": Tax Impact Breakdown + Tax What-If Simulator
  return (
    <section className="glass-panel rounded-2xl p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-900 dark:text-[#EAECEF]">
            {locale === "en"
              ? "Tax Impact Breakdown & What-If Simulator (Rule-Based)"
              : "Phân rã Tác động Thuế & Mô phỏng Kịch bản Thuế (Rule-Based)"}
          </h3>
          <p className="text-xs text-slate-500 dark:text-[#848E9C]">
            SARIMAX Baseline + Verified Tax Policy Delta = Tax-Adjusted Forecast (Policy Delta = 0 when unchanged)
          </p>
        </div>
        <span className="rounded-full border border-sky-400/40 bg-sky-500/10 px-2.5 py-0.5 font-mono text-[10px] font-medium text-sky-700 dark:text-sky-300">
          Hypothetical Scenario · Non-Official
        </span>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
        <label className="text-xs">
          <span className="text-slate-500 dark:text-[#848E9C]">Hypothetical VAT (%)</span>
          <input
            type="number"
            step="1"
            min="0"
            max="50"
            value={hypVat}
            onChange={(e) => setHypVat(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-200/80 bg-white/70 px-2.5 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-white/[0.05]"
          />
        </label>
        <label className="text-xs">
          <span className="text-slate-500 dark:text-[#848E9C]">Hypothetical EPT (VND/L)</span>
          <input
            type="number"
            step="500"
            min="0"
            max="10000"
            value={hypEpt}
            onChange={(e) => setHypEpt(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-200/80 bg-white/70 px-2.5 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-white/[0.05]"
          />
        </label>
        <label className="text-xs">
          <span className="text-slate-500 dark:text-[#848E9C]">Hypothetical SCT (%)</span>
          <input
            type="number"
            step="1"
            min="0"
            max="50"
            placeholder="Optional"
            value={hypSct}
            onChange={(e) => setHypSct(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-200/80 bg-white/70 px-2.5 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-white/[0.05]"
          />
        </label>
        <div className="flex items-end">
          <button
            type="button"
            onClick={() => void runWhatIf()}
            disabled={simLoading}
            className="w-full rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {simLoading
              ? locale === "en"
                ? "Simulating..."
                : "Đang mô phỏng..."
              : locale === "en"
                ? "Simulate Tax Scenario"
                : "Mô phỏng kịch bản thuế"}
          </button>
        </div>
      </div>

      {simError && <p className="text-xs text-amber-600 dark:text-amber-300">{simError}</p>}

      {scenarioResult && (
        <div className="rounded-xl border border-sky-500/30 bg-sky-500/5 p-3 text-xs">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div>
              <span className="text-slate-500 dark:text-[#848E9C]">Baseline Forecast:</span>{" "}
              <strong className="font-mono">{scenarioResult.baseline_forecast_vnd.toLocaleString("en-US")} VND</strong>
            </div>
            <div>
              <span className="text-slate-500 dark:text-[#848E9C]">Estimated Policy Delta:</span>{" "}
              <strong className="font-mono text-sky-600 dark:text-sky-400">
                {scenarioResult.estimated_incremental_impact_vnd >= 0 ? "+" : ""}
                {scenarioResult.estimated_incremental_impact_vnd.toLocaleString("en-US")} VND
              </strong>
            </div>
            <div>
              <span className="text-slate-500 dark:text-[#848E9C]">Adjusted Scenario:</span>{" "}
              <strong className="font-mono text-emerald-600 dark:text-emerald-400">
                {scenarioResult.adjusted_forecast_vnd.toLocaleString("en-US")} VND
              </strong>
            </div>
          </div>
          {scenarioResult.missing_inputs.length > 0 && (
            <p className="mt-2 text-[11px] text-amber-700 dark:text-amber-300">
              Partial verification: {scenarioResult.missing_inputs.join(" ")}
            </p>
          )}
        </div>
      )}
    </section>
  );
}

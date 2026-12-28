export interface HealthResponse {
  status: "ok" | "degraded";
  service: string;
  checked_at_utc: string;
  package_loaded: boolean;
  package_id: string | null;
  package_version: string | null;
  primary_model_version: string | null;
  backup_model_version: string | null;
  dataset_run_id: string | null;
  any_data_stale: boolean;
}

export interface ReadyResponse {
  ready: boolean;
  status: "ready" | "not_ready";
  service: string;
  checked_at_utc: string;
  package_loaded: boolean;
  package_id: string | null;
  package_version: string | null;
  reason: string | null;
}

export interface ProductMeta {
  product_id: string;
  unit_code: string;
  latest_price: number | null;
  latest_effective_at_local: string | null;
}

export interface LatestMarketSnapshot {
  brent_usd_per_barrel: number | null;
  brent_observation_date: string | null;
  usd_vnd_rate: number | null;
  fx_observation_date: string | null;
}

export interface ProductsOverviewResponse {
  products: ProductMeta[];
  default_products: string[];
  latest_market: LatestMarketSnapshot;
}

export interface ScenarioNoBog {
  predicted_price: number;
  unit_code: string;
  model_version: string;
  model_role: string;
}

export interface ScenarioWithBog {
  available: boolean;
  predicted_price: number | null;
  assumed_bog_amount: number | null;
  scenario_delta: number | null;
  unit_code: string;
  assumption_note: string;
}

export interface BogProbabilityResult {
  p_spend: number | null;
  p_no_spend: number | null;
  threshold: number;
  predicted_label: string | null;
  confidence_band: string;
  calibration_verified: boolean;
  provisional_note: string;
}

export interface ShapFeatureContribution {
  feature_name: string;
  feature_group: string;
  shap_value: number;
  abs_shap_value: number;
  direction: string;
}

export interface ExplanationPayload {
  status: "available" | "unavailable";
  unavailable_reason: string | null;
  explainer_model: string | null;
  base_value: number | null;
  y_pred_explained: number | null;
  top_driver: string | null;
  contributions_vnd: Record<string, number>;
  top_features: ShapFeatureContribution[];
  specification_status: Record<string, unknown>;
  answers: Record<string, string>;
  causal_interpretation: boolean;
}

export interface ProductForecastItem {
  forecast_id: string;
  product_id: string;
  horizon: number;
  unit_code: string;
  target_effective_at_local: string;
  latest_domestic_price: number | null;
  used_fallback: boolean;
  fallback_reason: string | null;
  component_status: Record<string, string>;
  scenario_no_bog: ScenarioNoBog;
  scenario_with_bog: ScenarioWithBog;
  bog_probability: BogProbabilityResult;
  explanation?: ExplanationPayload | null;
}

export interface ForecastRequest {
  product_ids?: string[] | null;
  target_effective_at_local?: string | null;
  brent_usd_per_barrel?: number | null;
  brent_observation_date?: string | null;
  wti_usd_per_barrel?: number | null;
  wti_observation_date?: string | null;
  usd_vnd_rate?: number | null;
  fx_observation_date?: string | null;
  model_role?: "primary" | "backup";
  persist_to_log?: boolean;
  trigger_source?: string;
}

export interface ForecastResponse {
  batch_id: string;
  forecasted_at_utc: string;
  timezone: string;
  currency: string;
  package_id: string;
  package_version: string;
  model_role: string;
  model_version: string;
  dataset_run_id: string;
  execution_duration_ms?: number;
  disclaimer: string;
  inputs_used?: Record<string, unknown>;
  forecasts: ProductForecastItem[];
}

export interface LatestForecastsResponse {
  available: boolean;
  source: string;
  batch_id?: string;
  latest_forecasted_at_utc: string | null;
  forecasted_at_utc?: string;
  age_hours: number | null;
  timezone?: string;
  currency?: string;
  package_id?: string | null;
  package_version?: string | null;
  model_role: string | null;
  model_version?: string;
  dataset_run_id?: string | null;
  disclaimer: string;
  forecasts: ProductForecastItem[];
}

export interface OfficialPricePoint {
  effective_at_local: string;
  product_id: string;
  price_value: number;
  brent_usd_per_barrel: number | null;
  usd_vnd_rate: number | null;
}

export interface LoggedForecastRow {
  forecast_id: string;
  batch_id: string;
  forecasted_at_utc: string;
  target_effective_at_local: string;
  product_id: string;
  unit_code: string;
  horizon: number;
  package_id?: string;
  package_version?: string;
  model_version: string;
  model_role: string;
  trigger_source?: string;
  brent_usd_per_barrel?: number | null;
  usd_vnd_rate?: number | null;
  latest_domestic_price?: number | null;
  scenario_no_bog: number;
  scenario_with_bog: number | null;
  assumed_bog_amount: number | null;
  scenario_delta?: number | null;
  bog_probability: number | null;
  bog_predicted_label?: string | null;
  actual_price: number | null;
  abs_error: number | null;
  w_v3?: number | null;
  pi80_low?: number | null;
  pi80_high?: number | null;
  pi90_low?: number | null;
  pi90_high?: number | null;
  status: string;
  explanation?: ExplanationPayload | null;
}

export interface ForecastHistoryResponse {
  product_id: string | null;
  official_actuals: OfficialPricePoint[];
  continuous_forecasts: LoggedForecastRow[];
}

export interface ReconciliationRunItem {
  reconciliation_id: string;
  reconciled_at_utc: string;
  matched_count: number;
  total_reconciled_count: number;
  mae: number | null;
  rmse: number | null;
  mape: number | null;
  directional_accuracy: number | null;
  retrain_recommended: boolean;
  notes: string | null;
}

export interface ReconciliationHistoryResponse {
  count: number;
  runs: ReconciliationRunItem[];
}

export interface DataFreshnessSource {
  latest_date?: string | null;
  age_days?: number | null;
  max_age_days?: number;
  stale: boolean;
}

export interface DataFreshnessReport {
  checked_at_utc?: string;
  any_stale: boolean;
  sources: Record<string, DataFreshnessSource>;
}

export interface MonitoringMetricsResponse {
  live_monitoring?: {
    overall?: Record<string, number | null>;
    by_product?: Record<string, Record<string, number | null>>;
    by_horizon?: Record<string, Record<string, number | null>>;
    by_model_version?: Record<string, Record<string, number | null>>;
    counts?: Record<string, number>;
  };
  freshness?: DataFreshnessReport;
  independent_audit_t42?: {
    summary?: Record<string, unknown> | null;
    price_metrics?: Array<Record<string, unknown>>;
  } | null;
  disclaimer?: string;
}

export interface StatusResponse {
  health?: HealthResponse;
  freshness?: DataFreshnessReport;
  forecast_log_summary?: Record<string, number>;
  registry?: Record<string, unknown>;
  retrain_policy?: Record<string, unknown>;
  alerts?: Array<Record<string, unknown>>;
  load_error?: string | null;
}

export interface TaxComponentSnapshot {
  tax_type: string;
  fuel_type: string;
  target_date: string;
  as_of_date: string;
  import_tax_regime: string;
  found: boolean;
  policy_id: string | null;
  tax_rate: number | null;
  tax_amount: number | null;
  tax_unit: string | null;
  tax_status: string;
  document_number: string | null;
  source_url: string | null;
  verification_status: string;
  effective_from: string | null;
  effective_to: string | null;
}

export interface TaxPolicyResponse {
  tax_engine_version: string;
  product_id: string;
  is_e10_provisional: boolean;
  e10_release_policy?: {
    status: string;
    approved_for_production_promotion: boolean;
    note: string;
  } | null;
  snapshot: {
    fuel_type: string;
    target_date: string;
    as_of_date: string;
    vat: TaxComponentSnapshot;
    ept: TaxComponentSnapshot;
    sct: TaxComponentSnapshot;
    import_duty_mfn: TaxComponentSnapshot;
    import_duty_weighted: TaxComponentSnapshot;
  };
}

export interface TaxHistoryItem {
  policy_id: string | null;
  fuel_type: string;
  tax_type: string;
  import_tax_regime: string;
  tax_rate: number | null;
  tax_amount: number | null;
  tax_unit: string | null;
  tax_status: string;
  verification_status: string;
  effective_from: string | null;
  effective_to: string | null;
  published_date: string | null;
  document_number: string | null;
  source_url: string | null;
}

export interface TaxHistoryResponse {
  tax_engine_version: string;
  product_id: string;
  count: number;
  policies: TaxHistoryItem[];
}

export interface CrudeOilMarketResponse {
  provider: string;
  instrument_type: string;
  brent_series_id: string;
  wti_series_id: string;
  unit: string;
  latest: {
    brent_spot: number | null;
    brent_date: string | null;
    wti_spot: number | null;
    wti_date: string | null;
    brent_wti_spread: number | null;
    usd_vnd: number | null;
    fx_date: string | null;
  };
  count: number;
  series: Array<{
    date: string;
    brent_spot: number | null;
    wti_spot: number | null;
    brent_wti_spread: number | null;
    usd_vnd: number | null;
  }>;
}

export interface TaxScenarioRequest {
  scenario_name?: string;
  product_id: string;
  target_date: string;
  as_of_date?: string | null;
  baseline_forecast_vnd: number;
  hypothetical_vat_rate?: number | null;
  hypothetical_ept_amount?: number | null;
  hypothetical_sct_rate?: number | null;
  hypothetical_import_duty_rate?: number | null;
  cif_vnd?: number | null;
  cif_plus_import_duty_vnd?: number | null;
}

export interface TaxScenarioResponse {
  scenario_name: string;
  is_hypothetical_scenario: boolean;
  fuel_type: string;
  target_date: string;
  baseline_forecast_vnd: number;
  estimated_incremental_impact_vnd: number;
  adjusted_forecast_vnd: number;
  hypothetical_policy: Record<string, number | null>;
  applied_assumptions: string[];
  missing_inputs: string[];
  verification_status: string;
  trace?: {
    engine_version: string;
    method: string;
    reference_documents: string[];
    target_documents: string[];
    formula_steps: string[];
    applied_assumptions: string[];
    missing_inputs: string[];
    unverified_components: string[];
  };
}

export interface ProductModelState {
  state_freshness_status: string;
  state_lag_cycles?: number;
  last_observed_at?: string | null;
  latest_official_at?: string | null;
  persistence_error?: string | null;
}

export interface ModelStateDiagnosticsResponse {
  package_loaded: boolean;
  model_package_id: string | null;
  model_package_version: string | null;
  model_state_synced: boolean;
  state_freshness_status: string;
  total_lag_cycles: number;
  last_sync_error: string | null;
  persistence_errors: Record<string, string>;
  products: Record<string, ProductModelState>;
  diagnostics_cached_at_utc?: string | null;
}

export interface BacktestForecastsResponse {
  product_id: string | null;
  count: number;
  summary: {
    count: number;
    mae: number | null;
    rmse: number | null;
    mape: number | null;
    directional_accuracy?: number | null;
    turning_point_accuracy?: number | null;
    lag0_corr?: number | null;
    lag1_corr?: number | null;
  };
  rows: LoggedForecastRow[];
}

export interface V3MetricSet {
  n: number;
  mae: number | null;
  rmse: number | null;
  mape: number | null;
  directional_accuracy: number | null;
  turning_point_accuracy: number | null;
  lag0_corr: number | null;
  lag1_corr: number | null;
}

export interface V3ConformalCoverage {
  pi80_coverage_pct: number | null;
  pi80_n: number;
  pi90_coverage_pct: number | null;
  pi90_n: number;
}

export interface V3BenchmarkResponse {
  schema_version: string;
  generated_at_utc: string;
  model_name: string;
  leakage_safe: boolean;
  crack_spread_active?: boolean;
  overall: {
    naive: V3MetricSet;
    sarimax_v2: V3MetricSet;
    v3_direct_adaptive: V3MetricSet;
    fixed_5050?: V3MetricSet;
    unified_v2_v31?: V3MetricSet;
    conformal_coverage?: V3ConformalCoverage;
  };
  product_id: string | null;
  product_metrics: {
    naive: V3MetricSet;
    sarimax_v2: V3MetricSet;
    v3_direct_adaptive: V3MetricSet;
    fixed_5050?: V3MetricSet;
    unified_v2_v31?: V3MetricSet;
    conformal_coverage?: V3ConformalCoverage;
  } | null;
  notes: string[];
}

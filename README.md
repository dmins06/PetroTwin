<div align="center">

<a href="https://petro-twin-three.vercel.app/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/brand/petrotwin-horizontal-white.svg" />
    <img src="frontend/public/brand/petrotwin-horizontal.svg" width="240" alt="PetroTwin Forecast P" />
  </picture>
</a>

# PetroTwin

### ENERGY DATA INTELLIGENCE · FUEL PRICE FORECASTING

**PetroTwin V2 is a SARIMAX-based fuel price forecasting platform with rule-based tax policy adjustments and auxiliary BOG forecasting.**

<br/>

<a href="https://petro-twin-three.vercel.app/">
  <img src="https://img.shields.io/badge/LIVE%20DASHBOARD-OPEN%20APP-111111?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Dashboard" />
</a>
<a href="https://petrotwin-api.onrender.com/docs">
  <img src="https://img.shields.io/badge/API-SWAGGER%20DOCS-111111?style=for-the-badge&logo=fastapi&logoColor=white" alt="API Documentation" />
</a>
<a href="https://github.com/dmins06/PetroTwin-">
  <img src="https://img.shields.io/badge/SOURCE-GITHUB-111111?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Repository" />
</a>

<br/><br/>

<img src="https://img.shields.io/badge/Python-111111?style=flat-square&logo=python&logoColor=white" alt="Python" />
<img src="https://img.shields.io/badge/FastAPI-111111?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
<img src="https://img.shields.io/badge/Next.js-111111?style=flat-square&logo=nextdotjs&logoColor=white" alt="Next.js" />
<img src="https://img.shields.io/badge/TypeScript-111111?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" />
<img src="https://img.shields.io/badge/TiDB%20Cloud-111111?style=flat-square&logo=tidb&logoColor=white" alt="TiDB Cloud" />
<img src="https://img.shields.io/badge/GitHub%20Actions-111111?style=flat-square&logo=githubactions&logoColor=white" alt="GitHub Actions" />

</div>

---

## Overview

PetroTwin V2 is **a SARIMAX-based fuel price forecasting system enhanced with market exogenous variables (Brent Spot, WTI Spot, USD/VND) and a rule-based tax policy engine** for Vietnamese domestic fuel markets.

The platform combines a Unified Bronze–Silver–Gold data pipeline, a SARIMAX-only versioned model package, a FastAPI service, TiDB Cloud, and a Next.js Liquid Glass dashboard. Each forecast is associated with its SARIMAX model version, input snapshot, and target period for traceability. See [FINAL_ACCEPTANCE_REPORT.md](docs/FINAL_ACCEPTANCE_REPORT.md), [XGBOOST_REMOVAL_REPORT.md](docs/XGBOOST_REMOVAL_REPORT.md), and [CHANGELOG.md](CHANGELOG.md) for V2 architecture and acceptance details.

> PetroTwin is a research and decision-support project. Forecasts and scenarios are estimates—not official price announcements, causal conclusions, or guaranteed outcomes.

## Featured Capabilities

<table>
<tr>
<td width="50%" valign="top">

### 📊 Market Intelligence

- View supported domestic fuel products and latest recorded prices.
- Track Brent crude and USD/VND market observations.
- Inspect historical actual-price series and data freshness.
- Distinguish observations from forecasts and hypothetical scenarios.

</td>
<td width="50%" valign="top">

### 🤖 Forecasting & Scenarios

- Generate next-adjustment-event fuel-price forecasts.
- Compare scenarios with and without assumed BOG spending.
- Surface BOG probability and model explanations when available.
- Preserve model and input provenance for forecasts.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### ⚙️ Automated Data Engineering

- Detect source changes using deterministic content fingerprints.
- Dispatch collection only when configured sources change.
- Validate and normalize observations before publication.
- Publish data to TiDB Cloud with run metadata.

</td>
<td width="50%" valign="top">

### 📈 Forecast Monitoring

- Reconcile forecasts with subsequently published actual prices.
- Track error metrics when matched actuals are available.
- Monitor data freshness, pending actuals, and model status.
- Keep retraining separate from routine data collection.

</td>
</tr>
</table>

## Technology Stack

<div align="center">

**LANGUAGES & APPLICATION FRAMEWORKS**

<p>
  <img src="https://img.shields.io/badge/Python-111111?style=flat-square&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/TypeScript-111111?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/Next.js-111111?style=flat-square&logo=nextdotjs&logoColor=white" alt="Next.js" />
  <img src="https://img.shields.io/badge/React-111111?style=flat-square&logo=react&logoColor=white" alt="React" />
  <img src="https://img.shields.io/badge/FastAPI-111111?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
</p>

**DATA SCIENCE & MACHINE LEARNING**

<p>
  <img src="https://img.shields.io/badge/NumPy-111111?style=flat-square&logo=numpy&logoColor=white" alt="NumPy" />
  <img src="https://img.shields.io/badge/Pandas-111111?style=flat-square&logo=pandas&logoColor=white" alt="Pandas" />
  <img src="https://img.shields.io/badge/Scikit--learn-111111?style=flat-square&logo=scikitlearn&logoColor=white" alt="Scikit-learn" />
  <img src="https://img.shields.io/badge/SARIMAX-111111?style=flat-square" alt="SARIMAX" />
  <img src="https://img.shields.io/badge/Rule--Based%20Tax%20Engine-111111?style=flat-square" alt="Tax Policy Engine" />
</p>

**DATABASE, AUTOMATION & CLOUD**

<p>
  <img src="https://img.shields.io/badge/TiDB%20Cloud-111111?style=flat-square&logo=tidb&logoColor=white" alt="TiDB Cloud" />
  <img src="https://img.shields.io/badge/MySQL-111111?style=flat-square&logo=mysql&logoColor=white" alt="MySQL" />
  <img src="https://img.shields.io/badge/GitHub%20Actions-111111?style=flat-square&logo=githubactions&logoColor=white" alt="GitHub Actions" />
  <img src="https://img.shields.io/badge/Vercel-111111?style=flat-square&logo=vercel&logoColor=white" alt="Vercel" />
  <img src="https://img.shields.io/badge/Render-111111?style=flat-square&logo=render&logoColor=white" alt="Render" />
</p>

</div>

## Technical Workflow

### 1. Source-change detection

The lightweight `petrotwin-detect.yml` workflow runs on a schedule and can also be started manually.

It checks configured data sources across the 8 PetroTwin V2 data groups:

- Domestic fuel announcements collected from COMECO.
- Brent Spot (`DCOILBRENTEU`) & WTI Spot (`DCOILWTICO`) from EIA/FRED.
- USD/VND central reference-rate observations from SBV/Algolab.
- Historical statutory fuel tax policies (VAT, Environmental Protection Tax, Special Consumption Tax, Import Duty) from official Government Portal sources (`vanban.chinhphu.vn`).

### V2 Unified Architecture & Measured Performance

- **Bronze → Silver → Gold Pipeline (`src/petrotwin/unified/`):** Deterministic, byte-for-byte reproducible Gold datasets (`dataset_id = d15f0bcb467f88f56f75`) enforcing `available_at <= forecast_cutoff`.
- **SARIMAX-Only Price Forecasting + Preserved BOG + Rule-Based Tax Policy Engine:**
  - Locked 2026 test (`n = 218`): `SARIMAX V2 + Tax Policy Engine (Method B)` achieves **MAE 1,241.74 VND/L** (-5.5% vs Champion V1 `1,313.56`, -14.5% vs Naive Persistence `1,451.70`) and **70.64% directional accuracy**; on Decision `482/QĐ-TTg` tax transitions (`n = 8`), MAE drops **-19.4%** (`2,541.19 → 2,048.43 VND/L`) with `0.00 VND` distortion on unchanged cycles (`n = 210`).
  - Existing BOG Logistic Regression (`bog_probability.joblib`) and BOG Median Scenario (`bog_scenario.joblib`) remain preserved byte-for-byte.
  - FastAPI health probes separated into `/live` (process liveness), `/health` (dependency status, HTTP 200 `degraded` on freshness errors), and `/ready` (strict HTTP 503 when dependencies/package are not ready).
  - Full empirical benchmark & Tax Engine design: [V2_HYBRID_FORECASTING_AND_SARIMAX_REPORT.md](docs/V2_HYBRID_FORECASTING_AND_SARIMAX_REPORT.md).
  - E10 RON95 Cold-Start Transfer (`E10-T4`: MAE **883.34 VND/L**, `-19.1%` vs Naive, `provisional`) & 11 executed Jupyter Research Notebooks: [E10_COLD_START_AND_NOTEBOOK_REPORT.md](docs/E10_COLD_START_AND_NOTEBOOK_REPORT.md), [SARIMAX_WINDOW_OPTIMIZATION_REPORT.md](docs/SARIMAX_WINDOW_OPTIMIZATION_REPORT.md), [V2_FINAL_CHAMPION_SELECTION.md](docs/V2_FINAL_CHAMPION_SELECTION.md), [V2_PRODUCTION_ROLLOUT_PLAN.md](docs/V2_PRODUCTION_ROLLOUT_PLAN.md), and [notebooks/README.md](notebooks/README.md) (`pip install -e ".[research]"`).

The detector computes content fingerprints and compares them with published source state. It does not dispatch a full update when the source data is unchanged.

### 2. Event-driven collection and publication

When a meaningful source change is detected:

1. The detector sends a `repository_dispatch` event with the changed-source metadata.
2. `petrotwin-update.yml` validates the event and checks out the target branch.
3. The collector fetches and normalizes source data.
4. Validation and snapshot/manifest steps record the run and its provenance.
5. The pipeline publishes current observations to TiDB Cloud and updates repository snapshots where configured.
6. The detector state is advanced only after successful publication, helping avoid duplicate or lost updates.

The detector is designed to run without TiDB credentials. Database credentials are used only by the update workflow and are stored as GitHub secrets or variables.

### 3. Forecast generation

When a forecast is requested or the configured market-change trigger runs:

1. The service loads the active, verified model package.
2. It assembles a point-in-time input snapshot from available fuel-price and market observations.
3. The selected model produces a next-period price estimate.
4. BOG probability and scenario components are computed when supported by the package and available inputs.
5. XAI output is included when available; explanations describe model behavior and are not causal claims.
6. Forecast output and model/input metadata can be stored for monitoring and later reconciliation.

The exact model role and version are controlled by the active package/configuration, not hardcoded in this README.

### 4. API and dashboard serving

The Next.js frontend calls the FastAPI backend. The API serves product summaries, current market observations, forecast history, and monitoring status. The dashboard presents the latest available API data and indicates freshness or errors rather than substituting fabricated market values.

### 5. Actual-price reconciliation

After an official domestic price observation becomes available, the reconciliation workflow matches it with pending forecasts by product and effective period. Matched forecasts can contribute to error metrics; forecasts without actual observations remain pending and are excluded from those metrics.

### Architecture

```mermaid
flowchart LR
    subgraph Sources["External data sources"]
        C["COMECO<br/>Domestic fuel"]
        B["FRED / EIA<br/>Brent crude"]
        X["SBV / Algolab<br/>USD/VND"]
    end

    subgraph Automation["GitHub Actions"]
        D["Scheduled change detector"]
        H{"Fingerprint changed?"}
        U["Event-driven update workflow"]
        V["Collect · validate<br/>snapshot · publish"]
        S[("Detector state<br/>state/detector")]
    end

    T[("TiDB Cloud<br/>Current observations & forecast logs")]
    M["Verified model package<br/>Forecast · BOG · XAI"]
    API["FastAPI<br/>Render"]
    UI["Next.js dashboard<br/>Vercel"]
    R["Actual-price reconciliation<br/>Error & freshness metrics"]

    C --> D
    B --> D
    X --> D
    D --> H
    S <--> D
    H -->|No change| S
    H -->|Changed| U
    U --> V
    V --> T
    T --> M
    M --> API
    T --> API
    API --> UI
    T --> R
    R --> T
    R --> API
```

## Forecasting & Governance

The model package supports forecasting and related scenario components. Model versions, inputs, and package verification are part of the service’s operational controls.

- Unknown or unverified BOG labels are not treated as confirmed zero spending.
- With-/without-BOG outputs are conditional scenarios, not verified policy outcomes.
- SHAP feature contributions are not evidence of causality.
- Model retraining is governed separately from routine data collection.
- Forecast accuracy is evaluated only when corresponding actual prices are available.

See the [Model Card](docs/MODEL_CARD.md), [Modeling Notes](docs/MODELING.md), and [MLOps Workflow](docs/T40_MLOps_Workflow.md).

## Live Services

| Service | URL |
|---|---|
| Dashboard | [petro-twin-three.vercel.app](https://petro-twin-three.vercel.app/) |
| FastAPI OpenAPI | [petrotwin-api.onrender.com/docs](https://petrotwin-api.onrender.com/docs) |
| API readiness | [petrotwin-api.onrender.com/ready](https://petrotwin-api.onrender.com/ready) |

The API currently uses a Render free instance. Free instances may sleep while idle and can take longer to answer the first request after inactivity. Dashboard freshness follows source publication and collection cadence; it is not a tick-by-tick feed.

## API Overview

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness and basic service health |
| `GET` | `/ready` | Model-package readiness |
| `GET` | `/status` | Detailed service and MLOps status |
| `GET` | `/api/v1/products` | Supported products and latest market observations |
| `POST` | `/api/v1/forecast` | Forecast, scenario, and available explanation output |
| `GET` | `/api/v1/forecasts/history` | Historical actual and forecast series |
| `GET` | `/api/v1/monitoring/metrics` | Forecast reconciliation and monitoring metrics |
| `POST` | `/api/v1/monitoring/reconcile` | Reconcile pending forecasts with available actuals |

See the [API Specification](docs/T43_API_Specification.md) for request and response contracts.

## PetroTwin V2 — Historical Fuel Tax Data

Independent, legally traceable historical tax data module (`2018-08-21` to present) covering **VAT**, **Environmental Protection Tax (EPT)**, **Special Consumption Tax (SCT)**, and **Import Duty (MFN vs. weighted-average actual)** across all 10 PetroTwin fuel products without altering existing raw price data or production models.

```mermaid
flowchart TD
    A[Official Government Sources] --> B[Tax Data Collector]
    B --> C[Raw Tax CSVs: data/raw/taxes/]
    C --> D[Validation and Verification]
    D --> E[Policy Normalization]
    E --> F[Effective-Date Temporal Join]
    F --> G[Daily Tax Dataset]
    F --> H[Fuel Cycle Tax Dataset]
    G --> I[TiDB Tax Tables: Migration 008]
    H --> I
    I --> J[Future Hybrid Tax Policy Engine]
```

- **ETL Pipeline:** `python -m petrotwin.taxes.pipeline`
- **Leakage-Safe Lookup:** `petrotwin.taxes.get_tax_policy(fuel_type, tax_type, target_date, as_of_date)`
- **Documentation:** [Tax Data Dictionary](docs/TAX_DATA_DICTIONARY.md), [Quality & Coverage Report](docs/TAX_QUALITY_AND_COVERAGE_REPORT.md), [Tax Update Guide](docs/TAX_UPDATE_GUIDE.md).

## PetroTwin V2 — Brent & WTI Crude Oil Integration

Official EIA/FRED Spot crude oil data (`DCOILBRENTEU` Brent + `DCOILWTICO` WTI, `2018-08-21` to present) with legacy Brent archival (`data/archive/legacy_brent/`), past-only market features (`brent_wti_spread`, returns, 7-day rolling volatility), and TiDB migration `009_wti_and_crude_oil_tables.sql`. See [Crude Oil Source Migration Report](docs/CRUDE_OIL_SOURCE_MIGRATION_REPORT.md).

## PetroTwin V2 — Unified Data Pipeline

Modular-monolith Bronze → Silver → Gold orchestrator unifying all 8 sources (Vietnam Fuel, USD/VND, Brent, WTI, VAT, EPT, SCT, Import Duty) with strict `available_at <= forecast_cutoff` point-in-time alignment, PASS/WARNING/FAIL Data Quality Gate, versioned Gold manifests, checkpoint resume, and TiDB staging/atomic promotion (`010_unified_dataset_registry.sql`). See [Unified Pipeline Report & Operations Guide](docs/UNIFIED_PIPELINE_REPORT_AND_OPS.md).

## Repository Structure

```text
.
├── .github/workflows/       # Change detector and event-driven update workflows
├── backend/app/             # FastAPI routes, schemas, and service layer
├── configs/                 # Non-secret collector, model, and MLOps settings
├── database/mysql/           # MySQL/TiDB schemas and migrations
├── docs/                    # Data, API, model, and operations documentation
├── frontend/                # Next.js dashboard
│   ├── public/               # Logo and static frontend assets
│   └── src/                  # App routes, components, and API client
├── notebooks/                # Exploratory and modeling notebooks
├── src/petrotwin/            # Collectors, data, DB, models, and pipeline code
├── tests/                   # Unit and integration tests
├── pyproject.toml            # Python package and optional dependencies
└── render.yaml               # Render API service configuration
```

## Local Development

### Requirements

- Python 3.11+
- Node.js 22
- Git

### Backend

From the repository root:

```bash
git clone https://github.com/dmins06/PetroTwin-.git
cd PetroTwin-

python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -e ".[api,models,mysql,dev,collectors]"
uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000
```

API documentation: <http://127.0.0.1:8000/docs>

### Frontend

In a second terminal:

```bash
cd frontend
npm ci
```

Copy `frontend/.env.example` to `frontend/.env.local`. For local development, set:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

Start the frontend:

```bash
npm run dev
```

Dashboard: <http://localhost:3000>

### Quality Checks

From the repository root:

```bash
pytest
ruff check .
```

From `frontend/`:

```bash
npm run typecheck
npm test
npm run build
```

## Deployment

- **Frontend:** Vercel, configured from the `frontend/` directory.
- **Backend:** Render Web Service configured in `render.yaml`.
- **Database:** Existing TiDB Cloud instance; database credentials are supplied as environment variables.
- **Automation:** GitHub Actions workflows under `.github/workflows/`.

Never put real secrets in source code, README examples, or committed environment files. Use `.env.example` files as configuration references only.

## Documentation

- [Project Structure](docs/PROJECT_STRUCTURE.md)
- [Data Dictionary](docs/DATA_DICTIONARY.md)
- [Database Guide](docs/M2_DATABASE_GUIDE.md)
- [Modeling](docs/MODELING.md)
- [Model Card](docs/MODEL_CARD.md)
- [Event-driven Ingestion](docs/EVENT_DRIVEN_INGESTION.md)
- [MLOps Workflow](docs/T40_MLOps_Workflow.md)
- [Forecast Monitoring](docs/T41_Forecast_Monitoring.md)
- [API Specification](docs/T43_API_Specification.md)

## Contributors

- [@dmins06](https://github.com/dmins06)
- [@sonnny06](https://github.com/sonnny06)
- [@browndiee](https://github.com/browndiee)
- [@KietNguyen12363](https://github.com/KietNguyen12363)
- [@lamvanhau202101-a11y](https://github.com/lamvanhau202101-a11y)

## Disclaimer

PetroTwin is an educational and research project. Source data can be delayed or stale, and forecasts depend on data quality, model assumptions, and market behavior. Scenario outputs must not be represented as official prices, verified policy effects, or guaranteed predictions.

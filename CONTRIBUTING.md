# Contributing & Team Roles

## Project Team

PetroTwin is developed and maintained by the following team members:

| ID | Name | GitHub | Role | Responsibilities |
|---|---|---|---|---|
| M1 | Lê Hoàng Duy Minh | [@dmins06](https://github.com/dmins06) | Team Lead, Data Collection, Cleaning, Engineering & Integration | Leads project progress and system integration; handles data sourcing, collection, cleaning, normalization, and shared data pipelines. |
| M2 | Trần Khánh Duyên | [@browndiee](https://github.com/browndiee) | EDA, Database & Automated Updates | Conducts exploratory data analysis (EDA), designs and populates the database, automates data updates, and coordinates data quality verification. |
| M3 | Lâm Văn Hậu | [@lamvanhau202101-a11y](https://github.com/lamvanhau202101-a11y) | Time Series, Features, Baseline & Validation Design | Formulates the time-series problem, engineers features, develops baseline models, and designs leakage-free temporal evaluation. |
| M4 | Nguyễn Tuấn Kiệt | [@KietNguyen12363](https://github.com/KietNguyen12363) | SARIMAX/XGBoost, SHAP & What-if Analysis | Builds and benchmarks SARIMAX and XGBoost models; implements SHAP explainability and What-if scenario analysis. |
| M5 | Nguyễn Văn Sơn | [@sonnny06](https://github.com/sonnny06) | MLOps, Monitoring, Independent Verification & API / Dashboard | Designs deployment and forecast monitoring workflows; conducts independent metric verification; builds the API and dashboard. |

## Contribution Workflow

1. Create a feature branch from `main` for each change.
2. Run local checks before opening a pull request:
   - Backend / Python: `pytest` and `ruff check .`
   - Frontend (`frontend/`): `npm run typecheck`, `npm test`, and `npm run build`
3. Never commit secrets, API keys, or local `.env` files.
4. When pairing or collaborating on a commit, include `Co-authored-by:` trailers in the commit message so all contributors are credited.

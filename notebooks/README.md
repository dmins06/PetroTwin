# PetroTwin V2 — Jupyter Research Notebook Suite

Bộ 10 Jupyter Notebooks phục vụ nghiên cứu, khám phá dữ liệu, chẩn đoán chuỗi thời gian, huấn luyện/tối ưu **SARIMAX-only**, phân tích tác động **Tax Policy Engine**, giải quyết bài toán **E10 Cold-Start**, backtesting và lựa chọn Champion Model cho PetroTwin V2.

## Kiến trúc tách lớp Research vs Production

- **Jupyter Notebooks (`notebooks/01..10_*.ipynb`):** Giao diện nghiên cứu tương tác, bảng kết quả và trực quan hóa (Matplotlib/Seaborn).
- **Reusable Python Modules (`src/petrotwin/`):** Logic cốt lõi dùng chung cho automation, CI/CD và production inference (`models/sarimax/`, `tax_engine/`, `unified/`).
- **Model Artifacts (`artifacts/models/`):** Điểm kết nối giữa research và production (Render KHÔNG cài đặt và KHÔNG chạy Jupyter).

## Danh sách Notebooks

| # | Notebook | Nội dung chính | Biểu đồ xuất ra (`reports/v2_sarimax/figures/`) |
|---|---|---|---|
| 01 | `01_data_exploration.ipynb` | Khám phá 8 nguồn dữ liệu, missing/quarantine, phân chia train/val/test/inf | `01_data_exploration_overview.png` |
| 02 | `02_market_correlation_analysis.ipynb` | Ma trận tương quan Pearson/Spearman, đa cộng tuyến Brent–WTI (`r=0.977`) | `02_market_correlation_matrix.png` |
| 03 | `03_time_series_diagnostics.ipynb` | Khoảng cách kỳ điều hành không đều, ADF/KPSS (train-only), ACF/PACF | `03_time_series_diagnostics.png` |
| 04 | `04_sarimax_training.ipynb` | Huấn luyện SARIMAX(p,d,q), phân tích hệ số, chẩn đoán phần dư & Q-Q | `04_sarimax_training_residuals.png` |
| 05 | `05_sarimax_hyperparameter_tuning.ipynb` | Bounded search (p,d,q) trên train/val, heatmap MAE/RMSE, AIC/BIC | `05_hyperparameter_tuning_heatmap.png` |
| 06 | `06_exogenous_ablation_study.ipynb` | Ablation Study S0–S8 (Brent, WTI, USD/VND, S8 thắng `-18.5%` MAE) | `06_exogenous_ablation_s0_s8.png` |
| 07 | `07_tax_policy_impact_analysis.ipynb` | 4 loại thuế, Method A vs B, Decision 482/QĐ-TTg, waterfall & what-if | `07_tax_policy_impact.png` |
| 08 | `08_e10_cold_start_forecasting.ipynb` | RON95 vs E10 overlap (`r=0.996`), chiến lược E10-T0→T4, hậu ngừng RON95 | `08_e10_cold_start_transfer.png` |
| 09 | `09_model_evaluation_backtesting.ipynb` | Backtest 2026 (n=218 + n=60 E10), confusion matrix hướng biến động, PI95 | `09_backtesting_and_confusion.png` |
| 10 | `10_champion_model_selection.ipynb` | Scorecard lựa chọn Champion V2, trước/sau, latency vs accuracy, readiness | `10_champion_selection_scorecard.png` |
| 11 | `11_training_window_optimization.ipynb` | Tối ưu cửa sổ huấn luyện SARIMAX (`W0`–`W5`) & E10 (`EW0`–`EW4`), DM test | `window_optimization/figures/11_*.png` |

## Cách chạy tái lập (Reproducible Execution)

```bash
pip install -e ".[models,research]"
jupyter nbconvert --to notebook --execute --inplace notebooks/01_data_exploration.ipynb
```

Mỗi notebook hỗ trợ cờ `RERUN_RESEARCH = False` (mặc định đọc artifacts đã đo để chạy nhanh và tránh đánh giá lặp tập test khóa) hoặc `RERUN_RESEARCH = True` để chạy lại toàn bộ tính toán từ dữ liệu Gold.

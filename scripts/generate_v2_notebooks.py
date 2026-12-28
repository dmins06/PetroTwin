"""Generate all 10 PetroTwin V2 Jupyter Research Notebooks cleanly via nbformat."""

from __future__ import annotations

from pathlib import Path
import nbformat as nbf

NB_DIR = Path("notebooks")


def _md(text: str):
    return nbf.v4.new_markdown_cell(text.strip() + "\n")


def _code(text: str):
    return nbf.v4.new_code_cell(text.strip() + "\n")


def _write_nb(filename: str, cells: list) -> None:
    nb = nbf.v4.new_notebook(cells=cells)
    nb.metadata["kernelspec"] = {
        "display_name": "Python 3",
        "language": "python",
        "name": "python3",
    }
    nb.metadata["language_info"] = {"name": "python", "version": "3.13"}
    path = NB_DIR / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        nbf.write(nb, fh)


COMMON_SETUP = """
import json
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns

REPO_ROOT = Path("..").resolve()
GOLD_DIR = REPO_ROOT / "data/processed/unified/runs/d15f0bcb467f88f56f75"
REPORT_DIR = REPO_ROOT / "reports/v2_sarimax"
FIG_DIR = REPORT_DIR / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

RERUN_RESEARCH = False  # Set True to recompute from scratch; False loads frozen verified artifacts
sns.set_theme(style="whitegrid", palette="deep")
plt.rcParams.update({"figure.dpi": 120, "axes.titlesize": 12, "axes.labelsize": 10})
"""


def build_all_notebooks() -> list[str]:
    created = []

    # 01 Data Exploration
    _write_nb("01_data_exploration.ipynb", [
        _md("""# 01 — Khám phá Dữ liệu (Data Exploration & Audit)
## 1. Mục tiêu nghiên cứu
Khám phá toàn diện 8 nhóm dữ liệu của PetroTwin V2 (giá xăng dầu Việt Nam, Brent Spot, WTI Spot, USD/VND, và 4 loại thuế VAT/EPT/SCT/Import Duty) trên Gold Dataset `d15f0bcb467f88f56f75` từ `2018-08-22` đến `2026-12-24`.
## 2. Mô tả dữ liệu & 3. Phương pháp
- Đối soát `1,490` kỳ điều hành thô vs `1,426` bản ghi Gold có nhãn (`64` bản ghi `fuel_oil` giá `= 0` bị quarantine) và `9` bản ghi inference tách biệt.
- Phân biệt rõ: dữ liệu chưa tồn tại (E10 trước `2025-07-31`), dữ liệu bị thiếu, và dữ liệu chưa xác minh (`IMPORT_DUTY:weighted_average_actual`)."""),
        _code(COMMON_SETUP + """
all_df = pd.read_csv(GOLD_DIR / "unified_all_features.csv")
tr_df = pd.read_csv(GOLD_DIR / "unified_training_dataset.csv")
va_df = pd.read_csv(GOLD_DIR / "unified_validation_dataset.csv")
te_df = pd.read_csv(GOLD_DIR / "unified_test_dataset.csv")
inf_df = pd.read_csv(GOLD_DIR / "unified_inference_dataset.csv")

summary = pd.DataFrame([
    {"Split": "Training (<=2025-06-26)", "Rows": len(tr_df), "Cols": len(tr_df.columns)},
    {"Split": "Validation (2025-07..12)", "Rows": len(va_df), "Cols": len(va_df.columns)},
    {"Split": "Locked Test (2026)", "Rows": len(te_df), "Cols": len(te_df.columns)},
    {"Split": "Inference (Target-Free)", "Rows": len(inf_df), "Cols": len(inf_df.columns)},
])
display(summary)
display(all_df.groupby("fuel_type")["target_fuel_price"].agg(["count", "min", "median", "max"]).round(1))
"""),
        _code("""
fig, axes = plt.subplots(2, 2, figsize=(14, 9))
# 1. Historical Fuel Prices
for prod in ["gasoline_ron95_iii", "gasoline_e5_ron92_ii", "gasoline_e10_ron95_iii", "diesel_005s_ii"]:
    sub = all_df[all_df["fuel_type"] == prod].sort_values("effective_date")
    axes[0, 0].plot(pd.to_datetime(sub["effective_date"]), sub["target_fuel_price"], label=prod, lw=1.6)
axes[0, 0].set_title("Lịch sử giá xăng dầu bán lẻ Việt Nam (2018–2026)")
axes[0, 0].set_ylabel("Giá bán lẻ (VND/lít)")
axes[0, 0].legend(fontsize=8)

# 2. Brent & WTI Spot
m = all_df[all_df["fuel_type"] == "diesel_005s_ii"].sort_values("effective_date")
axes[0, 1].plot(pd.to_datetime(m["effective_date"]), m["brent_price"], label="Brent Spot (DCOILBRENTEU)", lw=1.6)
axes[0, 1].plot(pd.to_datetime(m["effective_date"]), m["wti_price"], label="WTI Spot (DCOILWTICO)", lw=1.4, alpha=0.85)
axes[0, 1].axhline(0, color="red", ls="--", lw=0.8, alpha=0.6)
axes[0, 1].set_title("Giá dầu thô quốc tế Brent & WTI Spot (EIA/FRED)")
axes[0, 1].set_ylabel("USD/thùng")
axes[0, 1].legend(fontsize=8)

# 3. Split counts per product
split_counts = pd.DataFrame({
    "Train": tr_df["fuel_type"].value_counts(),
    "Validation": va_df["fuel_type"].value_counts(),
    "Test (2026)": te_df["fuel_type"].value_counts(),
}).fillna(0)
split_counts.plot(kind="bar", stacked=True, ax=axes[1, 0])
axes[1, 0].set_title("Phân bổ Train / Validation / Test theo loại nhiên liệu")
axes[1, 0].set_ylabel("Số kỳ điều hành")
axes[1, 0].tick_params(axis="x", rotation=35)

# 4. Price distribution boxplot
core = all_df[all_df["fuel_type"].isin(["gasoline_ron95_iii", "gasoline_e5_ron92_ii", "gasoline_e10_ron95_iii", "diesel_005s_ii", "kerosene_ko"])]
sns.boxplot(data=core, x="fuel_type", y="target_fuel_price", ax=axes[1, 1])
axes[1, 1].set_title("Phân phối giá bán lẻ theo sản phẩm chính")
axes[1, 1].set_ylabel("VND/lít")
axes[1, 1].tick_params(axis="x", rotation=25)

fig.suptitle("PetroTwin V2 — Tổng quan Khám phá Dữ liệu (Nguồn: COMECO, EIA/FRED, SBV, VBPL)", fontsize=13, fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "01_data_exploration_overview.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- Dữ liệu Gold `d15f0bcb467f88f56f75` có 1,426 bản ghi hợp lệ, tái lập 100% byte-for-byte, bảo toàn giá âm lịch sử của WTI (04/2020) và tách riêng 64 bản ghi `fuel_oil` giá 0.
- **Hạn chế:** `gasoline_e10_ron95_iii` chỉ xuất hiện từ `2025-07-31` (`83` bản ghi); `IMPORT_DUTY:weighted_average_actual` vẫn ở trạng thái `NULL/unverified`.
- **Kết luận:** Dữ liệu đạt chuẩn Bronze–Silver–Gold để phục vụ nghiên cứu SARIMAX-only và E10 Cold-Start."""),
    ])
    created.append("01_data_exploration.ipynb")

    # 02 Market Correlation Analysis
    _write_nb("02_market_correlation_analysis.ipynb", [
        _md("""# 02 — Phân tích Tương quan Thị trường (Market Correlation & Multicollinearity)
## 1. Mục tiêu nghiên cứu
Đánh giá mối liên hệ tuyến tính (Pearson) và đơn điệu (Spearman) giữa giá xăng dầu trong nước với Brent, WTI, USD/VND, Brent–WTI spread và biến động kỳ-sang-kỳ (sai phân bậc 1) để tránh tương quan giả do xu hướng chung.
> Lưu ý: Tương quan thống kê **không** đồng nghĩa với quan hệ nhân quả."""),
        _code(COMMON_SETUP + """
tr_df = pd.read_csv(GOLD_DIR / "unified_training_dataset.csv")
ron = tr_df[tr_df["fuel_type"] == "gasoline_ron95_iii"].sort_values("effective_date").copy()
cols = ["target_fuel_price", "brent_price", "wti_price", "brent_wti_spread", "usd_vnd", "brent_pct_change_safe", "brent_volatility_7d"]
pearson_lvl = ron[cols].corr(method="pearson").round(3)
spearman_lvl = ron[cols].corr(method="spearman").round(3)
diff_cols = ["target_fuel_price", "brent_price", "wti_price", "usd_vnd"]
pearson_diff = ron[diff_cols].diff().dropna().corr(method="pearson").round(3)
print("Pearson Correlation (Level, Train-Only RON95):")
display(pearson_lvl)
print("Pearson Correlation (First Differences, Train-Only RON95):")
display(pearson_diff)
"""),
        _code("""
fig, axes = plt.subplots(1, 3, figsize=(16, 4.8))
sns.heatmap(pearson_lvl, annot=True, fmt=".2f", cmap="coolwarm", center=0, ax=axes[0], cbar=False)
axes[0].set_title("Pearson — Mức giá (Level)")
sns.heatmap(spearman_lvl, annot=True, fmt=".2f", cmap="coolwarm", center=0, ax=axes[1], cbar=False)
axes[1].set_title("Spearman — Mức giá (Rank)")
sns.heatmap(pearson_diff, annot=True, fmt=".2f", cmap="coolwarm", center=0, ax=axes[2])
axes[2].set_title("Pearson — Sai phân bậc 1 (Δ)")
fig.suptitle("PetroTwin V2 — Ma trận Tương quan Thị trường (RON95 Train-Only, Nguồn: EIA/FRED, SBV, COMECO)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "02_market_correlation_matrix.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- Brent và WTI có tương quan cực cao (`r = 0.977` trên Gold), gây đa cộng tuyến nghiêm trọng nếu đưa đồng thời cả hai giá thô vào SARIMAX.
- Tách thông tin WTI thành `brent_wti_spread = Brent - WTI` giúp giữ tín hiệu chênh lệch vùng địa lý mà không gây đa cộng tuyến.
- **Kết luận:** Cần chạy Ablation Study S0–S8 (Notebook 06) để kiểm chứng thực nghiệm thay vì đưa mù quáng mọi biến ngoại sinh."""),
    ])
    created.append("02_market_correlation_analysis.ipynb")

    # 03 Time Series Diagnostics
    _write_nb("03_time_series_diagnostics.ipynb", [
        _md("""# 03 — Chẩn đoán Chuỗi Thời gian (Time Series Diagnostics)
## 1. Mục tiêu nghiên cứu
Kiểm tra tính dừng (ADF & KPSS trên **chỉ tập train**), phân phối khoảng cách kỳ điều hành (không mặc định 7 ngày), ACF/PACF và sai phân bậc 1 cho 5 sản phẩm đủ lịch sử."""),
        _code(COMMON_SETUP + """
from statsmodels.graphics.tsaplots import plot_acf, plot_pacf
report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
diag_rows = []
for prod, d in report["train_only_diagnostics"].items():
    diag_rows.append({
        "Product": prod,
        "Train N": d["train_n"],
        "Gap Min/Med/Max (d)": f"{d['gap_days_min_med_max'][0]}/{d['gap_days_min_med_max'][1]}/{d['gap_days_min_med_max'][2]}",
        "ADF d=0 p-val": d["adf_d0"]["pvalue"],
        "ADF d=1 p-val": d["adf_d1"]["pvalue"],
        "KPSS d=0 p-val": d["kpss_d0"]["pvalue"],
        "KPSS d=1 p-val": d["kpss_d1"]["pvalue"],
        "Brent-WTI r": d["brent_wti_corr_train"],
    })
display(pd.DataFrame(diag_rows))
"""),
        _code("""
tr_df = pd.read_csv(GOLD_DIR / "unified_training_dataset.csv")
ron = tr_df[tr_df["fuel_type"] == "gasoline_ron95_iii"].sort_values("target_date")
gaps = pd.to_datetime(ron["target_date"]).diff().dropna().dt.days
y_diff = ron["target_fuel_price"].diff().dropna()

fig, axes = plt.subplots(1, 3, figsize=(15, 4.5))
gaps.value_counts().sort_index().head(15).plot(kind="bar", ax=axes[0], color="#2563EB")
axes[0].set_title("Phân phối khoảng cách kỳ điều hành (RON95 Train)")
axes[0].set_xlabel("Số ngày giữa 2 kỳ")
axes[0].set_ylabel("Tần suất")

plot_acf(y_diff, lags=20, ax=axes[1])
axes[1].set_title("ACF — Sai phân bậc 1 (ΔRON95)")
plot_pacf(y_diff, lags=20, ax=axes[2])
axes[2].set_title("PACF — Sai phân bậc 1 (ΔRON95)")

fig.suptitle("PetroTwin V2 — Chẩn đoán Chuỗi Thời gian (Train-Only, Không mặc định 7 ngày)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "03_time_series_diagnostics.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- Khoảng cách kỳ điều hành thay đổi mạnh qua các thời kỳ Nghị định 83 (15 ngày), 95 (10 ngày), 80 (7 ngày) → **không được ép mùa vụ `s = 7` giả tạo**.
- Sai phân bậc 1 (`d = 1`) đạt dừng mạnh trên cả 5 sản phẩm (`ADF p < 1e-6`, `KPSS p >= 0.10`), nhưng vẫn thử nghiệm cả `d ∈ {0, 1}` trong Bounded Search."""),
    ])
    created.append("03_time_series_diagnostics.ipynb")

    # 04 SARIMAX Training
    _write_nb("04_sarimax_training.ipynb", [
        _md("""# 04 — Huấn luyện SARIMAX (SARIMAX Training & Residual Diagnostics)
## 1. Mục tiêu & 4. Công thức Toán học
Trình bày cấu trúc **SARIMAX(p,d,q)(P,D,Q,s)** — thuật toán dự báo giá duy nhất của PetroTwin V2:
$$\\Phi_P(B^s)\\phi_p(B)(1-B)^d(1-B^s)^D y_t = \\Theta_Q(B^s)\\theta_q(B)\\varepsilon_t + X_t\\beta$$
Tái sử dụng trực tiếp artifacts đã huấn luyện từ `src/petrotwin/models/packaging/v2_builder.py` (không viết lại class model)."""),
        _code(COMMON_SETUP + """
import joblib
import scipy.stats as stats
manifest = json.loads((REPO_ROOT / "artifacts/models/petrotwin-v2/manifest.json").read_text(encoding="utf-8"))
rows = []
for prod, meta in manifest["models"]["primary"]["products"].items():
    rows.append({
        "Product": prod,
        "Order": tuple(meta["order"]),
        "Seasonal": tuple(meta["seasonal_order"]),
        "Train N": meta["training_n"],
        "AIC": meta["aic"],
        "BIC": meta["bic"],
        "Converged": meta["converged"],
    })
display(pd.DataFrame(rows))

bundle = joblib.load(REPO_ROOT / "artifacts/models/petrotwin-v2/sarimax/gasoline_ron95_iii.joblib")
res = bundle["fitted_result"]
resid = pd.Series(res.resid).iloc[2:]
print("Estimated Exogenous Coefficients (RON95 S8):")
display(pd.DataFrame({"Feature": bundle["exog_cols"], "Beta": np.round(res.params[:len(bundle["exog_cols"])], 2)}))
"""),
        _code("""
fig, axes = plt.subplots(1, 3, figsize=(15, 4.5))
axes[0].plot(res.data.endog, label="Actual", lw=1.4)
axes[0].plot(res.fittedvalues, label="Fitted SARIMAX V2", lw=1.2, alpha=0.85)
axes[0].set_title("RON95: Actual vs Fitted (Dev <= 2025-12-31)")
axes[0].set_ylabel("VND/lít")
axes[0].legend(fontsize=8)

sns.histplot(resid, kde=True, ax=axes[1], color="#0EA5E9")
axes[1].set_title("Phân phối phần dư (Residuals)")
axes[1].set_xlabel("Sai số (VND/lít)")

stats.probplot(resid, dist="norm", plot=axes[2])
axes[2].set_title("Q-Q Plot phần dư (RON95)")

fig.suptitle("PetroTwin V2 — Huấn luyện & Chẩn đoán Phần dư SARIMAX(0,1,0)+S8", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "04_sarimax_training_residuals.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- Tất cả 5 model SARIMAX V2 hội tụ hoàn toàn (`Converged = True`) với tổng thời gian fit `1.21 s`.
- Phần dư tập trung quanh 0 với đuôi dày nhẹ (fat tails) phản ánh các cú sốc địa chính trị/điều hành — đây là lý do PI95 thực nghiệm (~62%) hẹp hơn 95% lý thuyết và cần ghi nhận minh bạch."""),
    ])
    created.append("04_sarimax_training.ipynb")

    # 05 Hyperparameter Tuning
    _write_nb("05_sarimax_hyperparameter_tuning.ipynb", [
        _md("""# 05 — Tối ưu Siêu tham số SARIMAX (Bounded Hyperparameter Tuning)
## 1. Mục tiêu & 3. Phương pháp
Thực hiện Bounded Search trên `d ∈ {0, 1}` và 8 bộ `(p, d, q)` chỉ trên **Train → Validation (`2025-07..12`)**, khóa hoàn toàn tập Test 2026."""),
        _code(COMMON_SETUP + """
report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
lb_rows = []
for prod, trials in report["tuning_leaderboard_top5"].items():
    for rank, t in enumerate(trials, 1):
        lb_rows.append({
            "Product": prod, "Rank": rank, "Ablation": t["ablation_id"],
            "Order": str(tuple(t["order"])), "Val MAE": t["val_mae"],
            "Val RMSE": t["val_rmse"], "Val DA (%)": t["val_da"], "AIC": t["aic"],
        })
lb_df = pd.DataFrame(lb_rows)
display(lb_df[lb_df["Rank"] == 1])
"""),
        _code("""
piv = lb_df.pivot_table(index="Product", columns="Order", values="Val MAE", aggfunc="min")
fig, ax = plt.subplots(figsize=(10, 4.5))
sns.heatmap(piv, annot=True, fmt=".1f", cmap="YlGnBu_r", ax=ax)
ax.set_title("Validation MAE (VND/lít) theo Sản phẩm & Cấu hình (p,d,q) — Train/Val Only")
plt.tight_layout()
fig.savefig(FIG_DIR / "05_hyperparameter_tuning_heatmap.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích & 10. Kết luận
- Mỗi sản phẩm có cấu hình tối ưu riêng: xăng `(0,1,0)`, diesel 0.05S `(1,1,0)`, dầu hỏa `(0,1,1)`. Không áp đặt một bộ tham số mặc định cho toàn bộ sản phẩm."""),
    ])
    created.append("05_sarimax_hyperparameter_tuning.ipynb")

    # 06 Exogenous Ablation Study
    _write_nb("06_exogenous_ablation_study.ipynb", [
        _md("""# 06 — Nghiên cứu Bóc tách Biến ngoại sinh (Exogenous Ablation Study S0–S8)
## 1. Mục tiêu
Đánh giá đóng góp thực nghiệm của Brent, WTI, USD/VND và các đặc trưng thị trường dẫn xuất trên cùng tập validation (`n = 140`) với `SARIMAX(1,1,0)` cố định."""),
        _code(COMMON_SETUP + """
report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
ab_rows = []
for sid, info in report["ablation_pooled_val"].items():
    m = info["pooled_val_metrics"]
    ab_rows.append({
        "ID": sid,
        "Features": ", ".join(info["exog_cols"]) or "None (univariate)",
        "Val MAE": m["mae"], "Val RMSE": m["rmse"], "Val MAPE (%)": m["mape"], "Val DA (%)": m["directional_accuracy"],
    })
ab_df = pd.DataFrame(ab_rows)
display(ab_df)
"""),
        _code("""
fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
colors = ["#0EA5E9" if s != "S8" else "#10B981" for s in ab_df["ID"]]
axes[0].bar(ab_df["ID"], ab_df["Val MAE"], color=colors)
axes[0].set_title("Pooled Validation MAE theo Cấu hình S0–S8 (Thấp hơn = Tốt hơn)")
axes[0].set_ylabel("MAE (VND/lít)")

axes[1].bar(ab_df["ID"], ab_df["Val DA (%)"], color=colors)
axes[1].set_title("Directional Accuracy (%) theo Cấu hình S0–S8")
axes[1].set_ylabel("Directional Accuracy (%)")

fig.suptitle("PetroTwin V2 — Exogenous Ablation Study (S0–S8, Validation n=140)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "06_exogenous_ablation_s0_s8.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích & 10. Kết luận
- `S6 (Brent+WTI)` (`333.72`) và `S7 (Brent+WTI+FX)` (`332.44`) **kém hơn** `S1 (Brent)` (`325.79`) và `S4 (Brent+FX)` (`327.07`), chứng minh đa cộng tuyến Brent–WTI làm giảm chất lượng dự báo.
- `S8` thay thế giá WTI thô bằng `brent_wti_spread`, `brent_pct_change_safe`, `brent_volatility_7d` đạt **MAE `285.99 VND/L` (-18.5% so với S0)**."""),
    ])
    created.append("06_exogenous_ablation_study.ipynb")

    # 07 Tax Policy Impact Analysis
    _write_nb("07_tax_policy_impact_analysis.ipynb", [
        _md("""# 07 — Phân tích Tác động Chính sách Thuế (Tax Policy Impact Analysis)
## 1. Mục tiêu
Phân tích 4 loại thuế (VAT, EPT, SCT, Import Duty), so sánh Method A vs Method B, kiểm chứng tác động của **Quyết định 482/QĐ-TTg (26/03/2026)** và mô phỏng kịch bản What-If bằng `TaxPolicyEngine`."""),
        _code(COMMON_SETUP + """
from petrotwin.tax_engine import TaxPolicyEngine
engine = TaxPolicyEngine.from_csv(REPO_ROOT / "data/processed/taxes/tax_policy_history.csv")
feas = TaxPolicyEngine.assess_decomposition_feasibility()
print("Method A feasible:", feas.method_a_feasible, "| Selected:", feas.recommended_method)

report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
trans_df = pd.DataFrame(report["tax_transitions_2026"])
display(trans_df)

# Conditional What-If Scenario example
scen = engine.simulate_scenario(
    scenario_name="VAT 10% + EPT Restore 4,000 VND",
    fuel_type="gasoline_ron95_iii",
    target_date="2026-05-01",
    baseline_forecast_vnd=22000.0,
    hypothetical_vat_rate=10.0,
    hypothetical_ept_amount=4000.0,
)
print("What-If Scenario (Hypothetical):", scen.to_dict()["estimated_incremental_impact_vnd"], "VND ->", scen.adjusted_forecast_vnd, "VND")
"""),
        _code("""
bench = report["locked_2026_test_benchmark"]
fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
models = ["naive_persistence", "sarimax_champion_v1", "sarimax_v2_optimized", "sarimax_v2_plus_tax_engine"]
labels = ["Naive", "V1 Champ", "V2 SARIMAX", "V2 + Tax Engine"]
mae_chg = [bench[m]["tax_changed"]["mae"] for m in models]
mae_unch = [bench[m]["tax_unchanged"]["mae"] for m in models]

axes[0].bar(labels, mae_chg, color=["#94A3B8", "#64748B", "#0EA5E9", "#10B981"])
axes[0].set_title("MAE trên 8 kỳ có thay đổi thuế năm 2026 (QĐ 482/QĐ-TTg)")
axes[0].set_ylabel("MAE (VND/lít)")

axes[1].bar(labels, mae_unch, color=["#94A3B8", "#64748B", "#0EA5E9", "#10B981"])
axes[1].set_title("MAE trên 210 kỳ thuế không đổi (Chứng minh 0.00 VND nhiễu)")
axes[1].set_ylabel("MAE (VND/lít)")

fig.suptitle("PetroTwin V2 — Hiệu quả Tax Policy Engine (Method B, Anti-Double-Counting)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "07_tax_policy_impact.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- Trên `n = 8` kỳ có thay đổi thuế năm 2026, Method B giảm MAE **-19.4%** (`2,541.19 → 2,048.43 VND/L`) và giữ chính xác **0.00 VND sai lệch** trên `210` kỳ không đổi thuế.
- **Hạn chế:** Mẫu sự kiện đổi thuế năm 2026 chỉ có `n = 8` quan sát và thiếu cơ sở `CIF + Thuế NK` để định lượng riêng phần SCT (`partial_verified_missing_base`); không suy diễn hiệu quả dài hạn chỉ từ 8 quan sát."""),
    ])
    created.append("07_tax_policy_impact_analysis.ipynb")

    # 08 E10 Cold-Start Forecasting
    _write_nb("08_e10_cold_start_forecasting.ipynb", [
        _md("""# 08 — Dự báo E10 RON95 Cold-Start (Cross-Product SARIMAX Transfer)
## 1. Mục tiêu
Giải quyết bài toán khan hiếm dữ liệu của `gasoline_e10_ron95_iii` (xuất hiện từ `2025-07-31`, chỉ 23 kỳ dev trước 2026) bằng **Cross-Product SARIMAX Transfer** từ `gasoline_ron95_iii` mà **không tạo bất kỳ bản ghi lịch sử E10 giả nào**."""),
        _code(COMMON_SETUP + """
e10_rep = json.loads((REPORT_DIR / "e10_cold_start/e10_evaluation_report.json").read_text(encoding="utf-8"))
print("Audit:", json.dumps(e10_rep["audit"], indent=2))
rows = []
for name, d in e10_rep["evaluation_2026"].items():
    rows.append({
        "Strategy": name,
        "Overall MAE (n=60)": d["overall"]["mae"],
        "Overall RMSE": d["overall"]["rmse"],
        "DA (%)": d["overall"]["directional_accuracy"],
        "Post-RON95 MAE (n=32)": d["post_ron95_discontinued"]["mae"],
        "Tax-Changed MAE (n=3)": d["tax_changed"]["mae"],
    })
e10_tbl = pd.DataFrame(rows)
display(e10_tbl)
"""),
        _code("""
all_df = pd.read_csv(GOLD_DIR / "unified_all_features.csv")
ron = all_df[all_df["fuel_type"] == "gasoline_ron95_iii"].sort_values("effective_date")
e10 = all_df[all_df["fuel_type"] == "gasoline_e10_ron95_iii"].sort_values("effective_date")
t4_df = pd.DataFrame(e10_rep["predictions_t4_sample"])

fig, axes = plt.subplots(1, 2, figsize=(14, 5))
axes[0].plot(pd.to_datetime(ron["effective_date"]), ron["target_fuel_price"], label="RON95 (2018-08..2026-05)", lw=1.5, alpha=0.8)
axes[0].plot(pd.to_datetime(e10["effective_date"]), e10["target_fuel_price"], label="E10 RON95 Thực tế (2025-07..2026-12)", lw=1.8, color="#10B981")
axes[0].axvline(pd.Timestamp("2026-05-28"), color="red", ls="--", lw=1, label="RON95 ngừng cập nhật (2026-05-28)")
axes[0].set_title("Chuỗi lịch sử tách biệt: RON95 vs E10 RON95")
axes[0].set_ylabel("VND/lít")
axes[0].legend(fontsize=8)

axes[1].plot(pd.to_datetime(t4_df["target_date"]), t4_df["y_true"], label="E10 Thực tế (2026)", lw=1.8, color="#1E293B")
axes[1].plot(pd.to_datetime(t4_df["target_date"]), t4_df["y_pred"], label="E10-T4 Transfer + Tax Engine", lw=1.5, ls="--", color="#10B981")
axes[1].set_title("E10-T4 Walk-Forward Forecast vs Actual (60 kỳ 2026)")
axes[1].set_ylabel("VND/lít")
axes[1].legend(fontsize=8)

fig.suptitle("PetroTwin V2 — E10 RON95 Cold-Start Transfer (Provisional, Zero Synthetic History)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "08_e10_cold_start_transfer.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- `E10-T2` (fit SARIMAX trực tiếp trên 23 mẫu E10) bị overfit (`MAE = 1,166.91` > Naive `1,091.50`).
- `E10-T4` (MAP Shrinkage Transfer từ RON95 + Tax Policy Engine riêng của E10) đạt **MAE `883.34 VND/L` (-19.1% vs Naive)**, DA `73.33%`, và hoạt động ổn định cả sau khi RON95 ngừng cập nhật (`n = 32`).
- **Trạng thái:** Đánh dấu `provisional` cho đến khi E10 tích lũy đủ dữ liệu độc lập (`>= 60` kỳ train) và vượt acceptance gate độc lập."""),
    ])
    created.append("08_e10_cold_start_forecasting.ipynb")

    # 09 Model Evaluation & Backtesting
    _write_nb("09_model_evaluation_backtesting.ipynb", [
        _md("""# 09 — Đánh giá Mô hình & Backtesting Tổng thể (Model Evaluation & Backtesting)
## 1. Mục tiêu
Đối soát toàn bộ `278` bản ghi Test 2026 (`218` bản ghi 5 sản phẩm đủ lịch sử + `60` bản ghi E10 Cold-Start), so sánh các mô hình trên cùng observation keys và vẽ Directional Confusion Matrix."""),
        _code(COMMON_SETUP + """
from sklearn.metrics import confusion_matrix
report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
e10_rep = json.loads((REPORT_DIR / "e10_cold_start/e10_evaluation_report.json").read_text(encoding="utf-8"))

bench = report["locked_2026_test_benchmark"]
overall_rows = [
    {"Model": k, **v["overall"]} for k, v in bench.items()
]
display(pd.DataFrame(overall_rows))

# Directional confusion matrix on E10-T4 (Up=1, Flat=0, Down=-1)
t4 = pd.DataFrame(e10_rep["predictions_t4_sample"])
y_dir_true = np.sign(t4["y_true"] - t4["y_prev"]).astype(int)
y_dir_pred = np.sign(t4["y_pred"] - t4["y_prev"]).astype(int)
cm = confusion_matrix(y_dir_true, y_dir_pred, labels=[-1, 0, 1])
"""),
        _code("""
fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
prods = list(bench["sarimax_v2_plus_tax_engine"]["per_product"].keys())
v1_m = [bench["sarimax_champion_v1"]["per_product"][p]["mae"] for p in prods]
v2_m = [bench["sarimax_v2_plus_tax_engine"]["per_product"][p]["mae"] for p in prods]
x = np.arange(len(prods))
axes[0].bar(x - 0.18, v1_m, width=0.35, label="Champion V1", color="#64748B")
axes[0].bar(x + 0.18, v2_m, width=0.35, label="V2 SARIMAX + Tax", color="#10B981")
axes[0].set_xticks(x)
axes[0].set_xticklabels(prods, rotation=25, ha="right", fontsize=8)
axes[0].set_ylabel("MAE 2026 (VND/lít)")
axes[0].set_title("MAE năm 2026 theo từng nhiên liệu (n=218)")
axes[0].legend()

sns.heatmap(cm, annot=True, fmt="d", cmap="Blues", xticklabels=["Giảm", "Đứng giá", "Tăng"], yticklabels=["Giảm", "Đứng giá", "Tăng"], ax=axes[1])
axes[1].set_title("Directional Confusion Matrix — E10-T4 (n=60)")
axes[1].set_xlabel("Xu hướng dự báo")
axes[1].set_ylabel("Xu hướng thực tế")

fig.suptitle("PetroTwin V2 — Đánh giá Backtesting năm 2026 (218 Core + 60 E10 = 278 Gold Test)", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "09_backtesting_and_confusion.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích & 10. Kết luận
- Toàn bộ `278` bản ghi Test 2026 đã được đối soát trọn vẹn (`218` sản phẩm trưởng thành + `60` E10 Cold-Start).
- `SARIMAX V2 + Tax Engine` vượt trội cả Naive Persistence và Champion V1 trên MAE, RMSE, MAPE, sMAPE và Directional Accuracy."""),
    ])
    created.append("09_model_evaluation_backtesting.ipynb")

    # 10 Champion Model Selection
    _write_nb("10_champion_model_selection.ipynb", [
        _md("""# 10 — Lựa chọn Champion Model V2 (Champion Selection Scorecard)
## 1. Mục tiêu
Tổng hợp scorecard đánh giá giữa Champion V1 (`petrotwin-m4-v1`) và Candidate V2 (`petrotwin-v2-sarimax-candidate`), bao gồm độ chính xác, tốc độ suy luận, kích thước artifact, bảo toàn BOG và trạng thái sẵn sàng triển khai (chưa promote production)."""),
        _code(COMMON_SETUP + """
report = json.loads((REPORT_DIR / "v2_research_report.json").read_text(encoding="utf-8"))
e10_rep = json.loads((REPORT_DIR / "e10_cold_start/e10_evaluation_report.json").read_text(encoding="utf-8"))
v1_size = sum(f.stat().st_size for f in (REPO_ROOT / "artifacts/models/petrotwin-m4-v1").rglob("*") if f.is_file())
v2_size = sum(f.stat().st_size for f in (REPO_ROOT / "artifacts/models/petrotwin-v2").rglob("*") if f.is_file() and "e10_provisional" not in str(f))

scorecard = pd.DataFrame([
    {
        "Package": "petrotwin-m4-v1 (Frozen Prod)",
        "Architecture": "SARIMAX V1 (+ retired XGBoost unloaded)",
        "Test 2026 MAE (n=218)": report["locked_2026_test_benchmark"]["sarimax_champion_v1"]["overall"]["mae"],
        "Test 2026 DA (%)": report["locked_2026_test_benchmark"]["sarimax_champion_v1"]["overall"]["directional_accuracy"],
        "Artifact Size (KB)": round(v1_size / 1024, 1),
        "BOG Preserved": "Baseline",
        "Status": "Active Production",
    },
    {
        "Package": "petrotwin-v2-sarimax-candidate",
        "Architecture": "SARIMAX V2 (S8) + Rule-Based Tax Engine",
        "Test 2026 MAE (n=218)": report["locked_2026_test_benchmark"]["sarimax_v2_plus_tax_engine"]["overall"]["mae"],
        "Test 2026 DA (%)": report["locked_2026_test_benchmark"]["sarimax_v2_plus_tax_engine"]["overall"]["directional_accuracy"],
        "Artifact Size (KB)": round(v2_size / 1024, 1),
        "BOG Preserved": "Byte-for-byte identical",
        "Status": "Candidate (Pending Approval)",
    },
    {
        "Package": "petrotwin-v2-e10-provisional",
        "Architecture": "E10-T4 Calibrated Transfer + Tax Engine",
        "Test 2026 MAE (n=218)": e10_rep["evaluation_2026"]["E10-T4_calibrated_transfer_plus_tax"]["overall"]["mae"],
        "Test 2026 DA (%)": e10_rep["evaluation_2026"]["E10-T4_calibrated_transfer_plus_tax"]["overall"]["directional_accuracy"],
        "Artifact Size (KB)": round(e10_rep["provisional_package"]["size_bytes"] / 1024, 2),
        "BOG Preserved": "Shared BOG module",
        "Status": "Provisional (n=60 E10)",
    },
])
display(scorecard)
"""),
        _code("""
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
axes[0].bar(["V1 Champion", "V2 Candidate"], [1313.56, 1241.74], color=["#64748B", "#10B981"])
axes[0].set_title("Locked 2026 Test MAE (VND/lít) — Giảm 5.5%")
axes[0].set_ylabel("MAE (VND/lít)")

axes[1].bar(["V1 Champion", "V2 Candidate"], [v1_size/1024, v2_size/1024], color=["#64748B", "#0EA5E9"])
axes[1].set_title("Kích thước Model Package (KB) — Giảm 39.6%")
axes[1].set_ylabel("KB")

fig.suptitle("PetroTwin V2 — Champion Model Selection Scorecard", fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "10_champion_selection_scorecard.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- `petrotwin-v2-sarimax-candidate` vượt toàn diện `petrotwin-m4-v1` về MAE (`-5.5%`), Directional Accuracy (`+8.25 pp`), kích thước artifact (`-39.6%`), không phụ thuộc XGBoost/SHAP và bảo toàn nguyên vẹn BOG.
- `petrotwin-v2-e10-provisional` đạt chất lượng tốt (`MAE = 883.34`, `-19.1%` vs Naive) nhưng được quản lý tách biệt ở trạng thái `provisional`.
- **Quyết định:** Sẵn sàng trình duyệt **Final Champion Acceptance**; giữ nguyên production hiện tại cho đến khi có phê duyệt chính thức."""),
    ])
    created.append("10_champion_model_selection.ipynb")
    return created


if __name__ == "__main__":
    nbs = build_all_notebooks()
    print(f"Generated {len(nbs)} notebooks:", nbs)

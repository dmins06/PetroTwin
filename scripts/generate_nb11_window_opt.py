"""Generate Notebook 11 — SARIMAX Training Window Optimization & Final Champion Selection."""

from __future__ import annotations

from pathlib import Path
import nbformat as nbf


def _md(text: str):
    return nbf.v4.new_markdown_cell(text.strip() + "\n")


def _code(text: str):
    return nbf.v4.new_code_cell(text.strip() + "\n")


def build_nb11() -> Path:
    cells = [
        _md("""# 11 — Tối ưu Cửa sổ Huấn luyện SARIMAX (Training Window Optimization: W0–W5 & EW0–EW4)

## 1. Mục tiêu nghiên cứu
Kiểm chứng và so sánh công bằng các chiến lược cửa sổ huấn luyện cho **SARIMAX-only** trên cùng `order`, cùng bộ biến ngoại sinh `S8`, cùng `TaxPolicyEngine` và cùng các mốc `forecast_cutoff`:
- **W0:** Expanding Window Refit (refit mọi kỳ trên `[1..t]`).
- **W1 / W2 / W3:** Sliding Window Refit với kích thước cố định `52`, `104`, `156` kỳ điều hành thực tế (không mặc định 1/2/3 năm do chu kỳ điều hành không đều).
- **W4:** Fixed Parameters + State Update (fit 1 lần, cập nhật trạng thái Kalman `.append(..., refit=False)` mỗi kỳ).
- **W5a / W5b:** Periodic Expanding Refit (mỗi `4` hoặc `8` kỳ điều hành mới).
- **EW0–EW4:** Cửa sổ hiệu chỉnh Cold-Start cho `gasoline_e10_ron95_iii` (`n = 83` quan sát thực tế, không tạo lịch sử giả).

> **Giao thức chống leakage:** Toàn bộ lựa chọn chiến lược cửa sổ chỉ thực hiện trên **Development/Validation (`<= 2025-12-31`)**. Tập 2026 được gắn nhãn rõ là **Exploratory Retrospective Benchmark**, không tuyên bố là independent holdout mới."""),
        _code("""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns

REPO_ROOT = Path("..").resolve()
WIN_DIR = REPO_ROOT / "reports/v2_sarimax/window_optimization"
FIG_DIR = WIN_DIR / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

sns.set_theme(style="whitegrid", palette="deep")
plt.rcParams.update({"figure.dpi": 120, "axes.titlesize": 11, "axes.labelsize": 9})

eval_df = pd.read_csv(WIN_DIR / "evaluation_metrics.csv")
per_fuel_df = pd.read_csv(WIN_DIR / "per_fuel_results.csv")
preds_df = pd.read_csv(WIN_DIR / "forecast_predictions.csv")
rt_df = pd.read_csv(WIN_DIR / "runtime_benchmark.csv")
e10_df = pd.read_csv(WIN_DIR / "e10_window_results.csv")
champ = json.loads((WIN_DIR / "champion_selection.json").read_text(encoding="utf-8"))

print("=== 1. Pooled Validation Comparison (4 Full-History Products, n=112 Common Origins) ===")
display(eval_df[["strategy_id", "mae", "rmse", "directional_accuracy", "pi95_coverage", "total_refits", "total_runtime_s"]])

print("=== 2. E10 Cold-Start Calibration Window Comparison (EW0-EW4) ===")
display(e10_df[["strategy_id", "n_evaluated", "baseline_mae", "tax_adjusted_mae", "tax_adjusted_da", "refit_count", "runtime_s"]])

print("=== 3. Diebold-Mariano Test (WindowOpt+Tax vs W4+Tax, Retrospective 2026 n=218) ===")
print(json.dumps(champ["dm_test_window_opt_vs_w4_retro_2026"], indent=2))
"""),
        _code("""
# Figure 1: Core Window Optimization Panels (Timeline, MAE, RMSE, Per-Fuel Heatmap, DA, Accuracy vs Cost)
fig, axes = plt.subplots(2, 3, figsize=(17, 10))

# Panel 1: Training Window Timeline Schematic
strategies_tl = [("W0 Expanding", 0, 231), ("W1 Sliding 52", 179, 52), ("W2 Sliding 104", 127, 104), ("W3 Sliding 156", 75, 156), ("W4 State Update", 0, 231), ("W5 Periodic 8", 0, 231)]
for idx, (lbl, start, width) in enumerate(strategies_tl):
    axes[0, 0].barh(idx, width, left=start, height=0.55, color="#0EA5E9" if "Sliding" not in lbl else "#F59E0B")
axes[0, 0].set_yticks(range(len(strategies_tl)))
axes[0, 0].set_yticklabels([x[0] for x in strategies_tl], fontsize=8)
axes[0, 0].set_xlabel("Chỉ số kỳ điều hành (Regulation Cycle Index)")
axes[0, 0].set_title("1. Minh họa Cửa sổ Huấn luyện (Training Window Timeline)")

# Panel 2: Window Strategy vs Validation MAE
short_lbl = [s.split("_")[0] for s in eval_df["strategy_id"]]
bar_c = ["#10B981" if s.startswith("W4") else ("#F59E0B" if "sliding" in s else "#0EA5E9") for s in eval_df["strategy_id"]]
axes[0, 1].bar(short_lbl, eval_df["mae"], color=bar_c)
axes[0, 1].set_title("2. Chiến lược Cửa sổ vs Validation MAE (n=112)")
axes[0, 1].set_ylabel("MAE (VND/lít)")

# Panel 3: Window Strategy vs Validation RMSE
axes[0, 2].bar(short_lbl, eval_df["rmse"], color=bar_c)
axes[0, 2].set_title("3. Chiến lược Cửa sổ vs Validation RMSE (n=112)")
axes[0, 2].set_ylabel("RMSE (VND/lít)")

# Panel 4: Per-Fuel Performance Heatmap
piv = per_fuel_df[per_fuel_df["status"] == "available"].pivot(index="product_id", columns="strategy_id", values="mae")
piv.columns = [c.split("_")[0] for c in piv.columns]
sns.heatmap(piv, annot=True, fmt=".1f", cmap="YlGnBu_r", ax=axes[1, 0])
axes[1, 0].set_title("4. Per-Fuel Validation MAE Heatmap (VND/lít)")

# Panel 5: Directional Accuracy Comparison
axes[1, 1].bar(short_lbl, eval_df["directional_accuracy"], color=bar_c)
axes[1, 1].set_title("5. Directional Accuracy (%) theo Chiến lược")
axes[1, 1].set_ylabel("Directional Accuracy (%)")

# Panel 6: Accuracy vs Computational Cost (Runtime & Refits)
axes[1, 2].scatter(eval_df["total_runtime_s"], eval_df["mae"], s=eval_df["total_refits"] * 3 + 40, c=bar_c, alpha=0.85, edgecolors="black")
for i, row in eval_df.iterrows():
    axes[1, 2].annotate(f"{row['strategy_id'].split('_')[0]} ({row['total_refits']}x)", (row["total_runtime_s"], row["mae"]), xytext=(4, 4), textcoords="offset points", fontsize=8)
axes[1, 2].set_title("6. Đánh đổi Độ chính xác (MAE) vs Chi phí tính toán (s)")
axes[1, 2].set_xlabel("Tổng thời gian Walk-Forward (giây)")
axes[1, 2].set_ylabel("Validation MAE (VND/lít)")

fig.suptitle("PetroTwin V2 — Tối ưu Cửa sổ Huấn luyện SARIMAX (W0–W5, Validation n=112)", fontsize=13, fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "11_window_optimization_overview.png", bbox_inches="tight")
plt.show()
"""),
        _code("""
# Figure 2: Retrospective 2026 Forecast, Rolling Error, Parameter Stability, E10 EW0-EW4 & Tax Split
fig, axes = plt.subplots(2, 3, figsize=(17, 9.5))

# Panel 7: Actual vs Predicted (Diesel 0.05S 2026)
d_sub = preds_df[preds_df["product_id"] == "diesel_005s_ii"].copy()
axes[0, 0].plot(pd.to_datetime(d_sub["target_date"]), d_sub["y_true"], label="Thực tế", lw=1.8, color="#1E293B")
axes[0, 0].plot(pd.to_datetime(d_sub["target_date"]), d_sub["opt_tax_pred"], label="W4/Opt + Tax Engine", lw=1.4, ls="--", color="#10B981")
axes[0, 0].set_title("7. Thực tế vs Dự báo 2026 (Diesel 0.05S, Retrospective)")
axes[0, 0].set_ylabel("VND/lít")
axes[0, 0].legend(fontsize=8)

# Panel 8: Rolling Forecast Absolute Error (window=8)
d_sub["abs_err_w4"] = (d_sub["w4_tax_pred"] - d_sub["y_true"]).abs()
axes[0, 1].plot(pd.to_datetime(d_sub["target_date"]), d_sub["abs_err_w4"].rolling(8, min_periods=1).mean(), color="#0EA5E9", lw=1.8)
axes[0, 1].set_title("8. Sai số tuyệt đối trượt 8 kỳ (Rolling MAE, Diesel 0.05S)")
axes[0, 1].set_ylabel("Rolling MAE (VND/lít)")

# Panel 9: Number of Refits & Runtime Comparison
axes[0, 2].bar(short_lbl, eval_df["total_refits"], color=bar_c)
axes[0, 2].set_title("9. Tổng số lần Refit trên 4 sản phẩm (Validation)")
axes[0, 2].set_ylabel("Số lần refit")

# Panel 10: Parameter Stability (std of beta_brent across refits)
stab = per_fuel_df[(per_fuel_df["product_id"] == "gasoline_ron95_iii") & (per_fuel_df["status"] == "available")]
axes[1, 0].bar([s.split("_")[0] for s in stab["strategy_id"]], stab["beta_brent_std"], color="#6366F1")
axes[1, 0].set_title("10. Độ biến động hệ số β_Brent (RON95, Thấp hơn = Ổn định hơn)")
axes[1, 0].set_ylabel("Std(β_Brent)")

# Panel 11: E10 Calibration Window Comparison (EW0-EW4)
e10_lbl = [s.split("_")[0] for s in e10_df["strategy_id"]]
axes[1, 1].bar(e10_lbl, e10_df["tax_adjusted_mae"], color=["#0EA5E9", "#10B981", "#F59E0B", "#EF4444", "#8B5CF6"])
axes[1, 1].set_title("11. E10 Cold-Start Window (EW0–EW4) Tax-Adjusted MAE")
axes[1, 1].set_ylabel("MAE (VND/lít)")

# Panel 12: Tax-Changed vs Tax-Unchanged MAE (Retrospective 2026)
chg = preds_df[preds_df["policy_changed"]]
unch = preds_df[~preds_df["policy_changed"]]
tax_comp = pd.DataFrame({
    "Tax-Changed (n=8)": [(chg["opt_pred"] - chg["y_true"]).abs().mean(), (chg["opt_tax_pred"] - chg["y_true"]).abs().mean()],
    "Tax-Unchanged (n=210)": [(unch["opt_pred"] - unch["y_true"]).abs().mean(), (unch["opt_tax_pred"] - unch["y_true"]).abs().mean()],
}, index=["SARIMAX Baseline", "SARIMAX + Tax Engine"])
tax_comp.plot(kind="bar", ax=axes[1, 2], color=["#F59E0B", "#10B981"])
axes[1, 2].set_title("12. MAE trên kỳ đổi thuế vs không đổi thuế (2026)")
axes[1, 2].set_ylabel("MAE (VND/lít)")
axes[1, 2].tick_params(axis="x", rotation=0)

fig.suptitle("PetroTwin V2 — Phân tích Độ ổn định, E10 Calibration & Tác động Thuế", fontsize=13, fontweight="bold")
plt.tight_layout()
fig.savefig(FIG_DIR / "11_window_stability_and_e10.png", bbox_inches="tight")
plt.show()
"""),
        _md("""## 8. Phân tích, 9. Hạn chế & 10. Kết luận
- **W4 (Fixed Parameters + State Update)** đạt kết quả tốt nhất trên validation chung (`MAE = 273.09 VND/L`, `4` refits, `5.18 s`), vượt xa các Sliding Windows `W1=52` (`306.60`), `W2=104` (`312.69`), `W3=156` (`311.31`) tới **12–14.5%** vì cắt bỏ lịch sử làm mất các cú sốc Brent/FX quan trọng.
- **W5b (Periodic Refit mỗi 8 kỳ)** cải thiện nhẹ trên `kerosene_ko` (`268.41` vs `268.64`), nhưng kiểm định Diebold–Mariano trên 2026 (`DM = -1.36, p = 0.1757`) cho thấy chênh lệch không có ý nghĩa thống kê ở mức 5%.
- **E10 Cold-Start:** `EW1` (Fixed MAP Transfer + State Update) đạt `MAE = 883.34 VND/L`, DA `73.33%` với 1 lần hiệu chỉnh, ổn định nhất và giữ trạng thái `provisional`.
- **Chiến lược MLOps đề xuất:** Thu thập dữ liệu hàng ngày → Cập nhật trạng thái Kalman (`W4`) sau mỗi kỳ điều hành có giá thật → Refit tham số định kỳ mỗi 8 kỳ điều hành (`W5b`, ~2 tháng/lần) trên cửa sổ mở rộng toàn lịch sử."""),
    ]

    nb = nbf.v4.new_notebook(cells=cells)
    nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
    nb.metadata["language_info"] = {"name": "python", "version": "3.13"}
    out = Path("notebooks/11_training_window_optimization.ipynb")
    with out.open("w", encoding="utf-8") as fh:
        nbf.write(nb, fh)
    return out


if __name__ == "__main__":
    p = build_nb11()
    print("Generated:", p)

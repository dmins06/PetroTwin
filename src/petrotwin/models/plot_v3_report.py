"""Generate publication-grade 2x3 overview & 2x2 forecast charts for PetroTwin Unified V3.2.

Reads strictly REAL saved outputs from:
  - reports/v3_direct/v3_benchmark_report.json
  - reports/v3_direct/v3_predictions_2026.csv

Saves SVG charts (zero external dependencies) to `reports/v3_direct/figures/`:
  - 01_unified_v32_overview.svg
  - 02_unified_v32_predictions_pi80.svg

And if Google Chrome / Chromium is available (or `--png` is passed), also renders
crisp PNGs:
  - 01_unified_v32_overview.png
  - 02_unified_v32_predictions_pi80.png

Usage:
    python3 src/petrotwin/models/plot_v3_report.py
"""

from __future__ import annotations

import csv
import html
import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

MODELS = [
    ("naive", "Naive", "#94a3b8"),
    ("sarimax_v2", "V2", "#0ea5e9"),
    ("v3_direct_adaptive", "V3.1", "#f59e0b"),
    ("fixed_5050", "Fixed\n50/50", "#38bdf8"),
    ("unified_v2_v31", "Unified\nV3.2", "#10b981"),
]

PRODUCT_LABELS = {
    "gasoline_e10_ron95_iii": "Xăng E10 RON95-III",
    "gasoline_e5_ron92_ii": "Xăng E5 RON92-II",
    "diesel_005s_ii": "Diesel 0.05S-II",
    "diesel_0001s_v": "Diesel 0.001S-V",
    "gasoline_ron95_iii": "Xăng RON95-III",
    "kerosene_ko": "Dầu hỏa KO",
}

HEATMAP_PRODUCTS = [
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_005s_ii",
    "diesel_0001s_v",
    "gasoline_ron95_iii",
    "kerosene_ko",
]

TS_PRODUCTS = [
    "gasoline_e10_ron95_iii",
    "gasoline_e5_ron92_ii",
    "diesel_005s_ii",
    "diesel_0001s_v",
]

FONT = "Inter, DejaVu Sans, Liberation Sans, Arial, sans-serif"


def _esc(text: str) -> str:
    return html.escape(str(text))


def _lerp_color(t: float) -> str:
    """Interpolate cleanly from deep teal (#0f4c81) -> sky (#41b6c4) -> pale yellow (#ffffcc)."""
    t = max(0.0, min(1.0, t))
    stops = [
        (0.0, (12, 44, 132)),
        (0.35, (29, 145, 192)),
        (0.7, (127, 205, 187)),
        (1.0, (254, 240, 199)),
    ]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= t <= t1:
            u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            r = int(round(c0[0] + u * (c1[0] - c0[0])))
            g = int(round(c0[1] + u * (c1[1] - c0[1])))
            b = int(round(c0[2] + u * (c1[2] - c0[2])))
            return f"rgb({r},{g},{b})"
    return "rgb(254,240,199)"


def _bar_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    y_label: str,
    items: list[tuple[str, float | None, str]],
    *,
    unit_suffix: str = "",
    fmt: str = "{:.0f}",
    y_max_override: float | None = None,
) -> str:
    ml, mr, mt, mb = 64, 18, 42, 48
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    vals = [v for _, v, _ in items if v is not None]
    vmax = y_max_override if y_max_override is not None else (max(vals) * 1.18 if vals else 1.0)
    if vmax <= 0:
        vmax = 1.0

    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="{x0 + 16:.1f}" y="{py + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 {x0 + 16:.1f} {py + ph / 2:.1f})" font-family="{FONT}" font-size="11" fill="#475569">{_esc(y_label)}</text>',
    ]

    # Gridlines & Y ticks
    ticks = 5
    for i in range(ticks + 1):
        val = vmax * i / ticks
        yy = py + ph - (val / vmax) * ph
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10.5" fill="#64748b">{val:.0f}</text>')

    # Bars
    n = len(items)
    slot = pw / max(1, n)
    bw = slot * 0.62
    for i, (label, val, color) in enumerate(items):
        cx = px + slot * i + slot / 2
        if val is not None:
            bh = (val / vmax) * ph
            by = py + ph - bh
            parts.append(f'<rect x="{cx - bw / 2:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="4" fill="{color}"/>')
            lbl_txt = f"{fmt.format(val)}{unit_suffix}"
            parts.append(f'<text x="{cx:.1f}" y="{by - 6:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10.5" font-weight="600" fill="#0f172a">{_esc(lbl_txt)}</text>')
        for li, line in enumerate(label.split("\n")):
            parts.append(f'<text x="{cx:.1f}" y="{py + ph + 17 + li * 13:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10.5" fill="#334155">{_esc(line)}</text>')

    # Axes
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def _heatmap_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    report: dict[str, Any],
) -> str:
    ml, mr, mt, mb = 148, 22, 42, 48
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    prods = [p for p in HEATMAP_PRODUCTS if p in report.get("by_product", {})]
    cols = [(k, lbl.replace("\n", " ")) for k, lbl, _ in MODELS]

    vals: list[float] = []
    for p in prods:
        for k, _ in cols:
            v = report["by_product"][p].get(k, {}).get("mae")
            if isinstance(v, (int, float)):
                vals.append(float(v))
    vmin = min(vals) if vals else 0.0
    vmax = max(vals) if vals else 1.0
    span = max(1e-6, vmax - vmin)

    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
    ]

    cw = pw / max(1, len(cols))
    ch = ph / max(1, len(prods))
    for r, p in enumerate(prods):
        ry = py + r * ch
        parts.append(
            f'<text x="{px - 10:.1f}" y="{ry + ch / 2 + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10.5" fill="#1e293b">{_esc(PRODUCT_LABELS.get(p, p))}</text>'
        )
        for c, (k, _) in enumerate(cols):
            cx = px + c * cw
            v = report["by_product"][p].get(k, {}).get("mae")
            if isinstance(v, (int, float)):
                t = (float(v) - vmin) / span
                fill = _lerp_color(t)
                txt_color = "#ffffff" if t < 0.42 else "#0f172a"
                parts.append(
                    f'<rect x="{cx + 1:.1f}" y="{ry + 1:.1f}" width="{cw - 2:.1f}" height="{ch - 2:.1f}" rx="3" fill="{fill}"/>'
                )
                parts.append(
                    f'<text x="{cx + cw / 2:.1f}" y="{ry + ch / 2 + 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10.5" font-weight="600" fill="{txt_color}">{v:,.0f}</text>'
                )
            else:
                parts.append(
                    f'<rect x="{cx + 1:.1f}" y="{ry + 1:.1f}" width="{cw - 2:.1f}" height="{ch - 2:.1f}" rx="3" fill="#f1f5f9"/>'
                )
    for c, (_, lbl) in enumerate(cols):
        cx = px + c * cw + cw / 2
        parts.append(
            f'<text x="{cx:.1f}" y="{py + ph + 18:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{_esc(lbl)}</text>'
        )
    parts.append(
        f'<text x="{px + pw / 2:.1f}" y="{py + ph + 35:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.5" fill="#64748b">Màu đậm = sai số thấp hơn · Màu nhạt = sai số cao hơn (VND/lít)</text>'
    )
    return "\n".join(parts)


def _coverage_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    report: dict[str, Any],
) -> str:
    ml, mr, mt, mb = 56, 18, 42, 54
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    prods = [p for p in TS_PRODUCTS if p in report.get("by_product", {})]
    short_names = {
        "gasoline_e10_ron95_iii": "E10\nRON95",
        "gasoline_e5_ron92_ii": "E5\nRON92",
        "diesel_005s_ii": "DO\n0.05S",
        "diesel_0001s_v": "DO\n0.001S",
    }

    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="{x0 + 16:.1f}" y="{py + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 {x0 + 16:.1f} {py + ph / 2:.1f})" font-family="{FONT}" font-size="11" fill="#475569">Độ phủ thực tế (%)</text>',
    ]
    for val in (0, 20, 40, 60, 80, 100):
        yy = py + ph - (val / 100.0) * ph
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val}%</text>')

    # Nominal target lines
    y80 = py + ph - 0.80 * ph
    y90 = py + ph - 0.90 * ph
    parts.append(f'<line x1="{px:.1f}" y1="{y80:.1f}" x2="{px + pw:.1f}" y2="{y80:.1f}" stroke="#7c3aed" stroke-width="1.2" stroke-dasharray="5,4"/>')
    parts.append(f'<line x1="{px:.1f}" y1="{y90:.1f}" x2="{px + pw:.1f}" y2="{y90:.1f}" stroke="#059669" stroke-width="1.2" stroke-dasharray="5,4"/>')

    slot = pw / max(1, len(prods))
    bw = slot * 0.28
    for i, p in enumerate(prods):
        cov = report["by_product"][p].get("conformal_coverage", {})
        c80 = cov.get("pi80_coverage_pct") or 0.0
        c90 = cov.get("pi90_coverage_pct") or 0.0
        cx = px + slot * i + slot / 2
        b80h = (c80 / 100.0) * ph
        b90h = (c90 / 100.0) * ph
        parts.append(f'<rect x="{cx - bw - 2:.1f}" y="{py + ph - b80h:.1f}" width="{bw:.1f}" height="{b80h:.1f}" rx="3" fill="#7c3aed"/>')
        parts.append(f'<text x="{cx - bw / 2 - 2:.1f}" y="{py + ph - b80h - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.2" font-weight="600" fill="#5b21b6">{c80:.0f}%</text>')
        parts.append(f'<rect x="{cx + 2:.1f}" y="{py + ph - b90h:.1f}" width="{bw:.1f}" height="{b90h:.1f}" rx="3" fill="#10b981"/>')
        parts.append(f'<text x="{cx + bw / 2 + 2:.1f}" y="{py + ph - b90h - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.2" font-weight="600" fill="#047857">{c90:.0f}%</text>')
        for li, line in enumerate(short_names.get(p, p).split("\n")):
            parts.append(f'<text x="{cx:.1f}" y="{py + ph + 16 + li * 12:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{_esc(line)}</text>')

    # Legend
    lx = px + 6
    ly = py + ph + 44
    parts.append(f'<rect x="{lx}" y="{ly - 8}" width="10" height="8" rx="2" fill="#7c3aed"/><text x="{lx + 14}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">PI80 (mục tiêu 80%)</text>')
    parts.append(f'<rect x="{lx + 135}" y="{ly - 8}" width="10" height="8" rx="2" fill="#10b981"/><text x="{lx + 149}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">PI90 (mục tiêu 90%)</text>')
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def _lag_corr_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    overall: dict[str, Any],
) -> str:
    ml, mr, mt, mb = 56, 18, 42, 54
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    keys = [
        ("sarimax_v2", "V2"),
        ("v3_direct_adaptive", "V3.1"),
        ("fixed_5050", "Fixed 50/50"),
        ("unified_v2_v31", "Unified V3.2"),
    ]
    vmax = 0.80
    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="{x0 + 16:.1f}" y="{py + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 {x0 + 16:.1f} {py + ph / 2:.1f})" font-family="{FONT}" font-size="11" fill="#475569">Hệ số tương quan Pearson</text>',
    ]
    for i in range(5):
        val = vmax * i / 4
        yy = py + ph - (val / vmax) * ph
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val:.2f}</text>')

    slot = pw / len(keys)
    bw = slot * 0.30
    for i, (k, lbl) in enumerate(keys):
        l0 = overall.get(k, {}).get("lag0_corr") or 0.0
        l1 = overall.get(k, {}).get("lag1_corr") or 0.0
        cx = px + slot * i + slot / 2
        h0 = (l0 / vmax) * ph
        h1 = (l1 / vmax) * ph
        parts.append(f'<rect x="{cx - bw - 2:.1f}" y="{py + ph - h0:.1f}" width="{bw:.1f}" height="{h0:.1f}" rx="3" fill="#0284c7"/>')
        parts.append(f'<text x="{cx - bw / 2 - 2:.1f}" y="{py + ph - h0 - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.2" font-weight="600" fill="#0369a1">{l0:.2f}</text>')
        parts.append(f'<rect x="{cx + 2:.1f}" y="{py + ph - h1:.1f}" width="{bw:.1f}" height="{h1:.1f}" rx="3" fill="#f97316"/>')
        parts.append(f'<text x="{cx + bw / 2 + 2:.1f}" y="{py + ph - h1 - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.2" font-weight="600" fill="#c2410c">{l1:.2f}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{py + ph + 18:.1f}" text-anchor="middle" font-family="{FONT}" font-size="10" fill="#334155">{_esc(lbl)}</text>')

    lx, ly = px + 6, py + ph + 42
    parts.append(f'<rect x="{lx}" y="{ly - 8}" width="10" height="8" rx="2" fill="#0284c7"/><text x="{lx + 14}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">Lag-0 (cùng kỳ — cao càng tốt)</text>')
    parts.append(f'<rect x="{lx + 195}" y="{ly - 8}" width="10" height="8" rx="2" fill="#f97316"/><text x="{lx + 209}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">Lag-1 (trễ 1 kỳ)</text>')
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def build_overview_svg(report: dict[str, Any]) -> str:
    W, H = 1520, 880
    ov = report["overall"]
    n = ov["unified_v2_v31"]["n"]
    crack = "Crack Spread ON (RB=F / HO=F)" if report.get("crack_spread_active") else "Crack Spread OFF"
    pad, gap = 22, 18
    top_h = 68
    cw = (W - pad * 2 - gap * 2) / 3
    ch = (H - top_h - pad - gap) / 2

    y_row1 = top_h
    y_row2 = top_h + ch + gap
    x_c1 = pad
    x_c2 = pad + cw + gap
    x_c3 = pad + (cw + gap) * 2

    p1 = _bar_panel(
        x_c1, y_row1, cw, ch,
        f"1. MAE năm 2026 theo Mô hình (n={n})",
        "MAE (VND/lít)",
        [(lbl, ov.get(k, {}).get("mae"), col) for k, lbl, col in MODELS],
    )
    p2 = _bar_panel(
        x_c2, y_row1, cw, ch,
        f"2. RMSE năm 2026 — Nhạy cú sốc (n={n})",
        "RMSE (VND/lít)",
        [(lbl, ov.get(k, {}).get("rmse"), col) for k, lbl, col in MODELS],
    )
    p3 = _bar_panel(
        x_c3, y_row1, cw, ch,
        "3. Directional Accuracy (%) theo Mô hình",
        "Đúng xu hướng (%)",
        [(lbl, ov.get(k, {}).get("directional_accuracy"), col) for k, lbl, col in MODELS],
        unit_suffix="%", fmt="{:.1f}", y_max_override=95.0,
    )
    p4 = _heatmap_panel(
        x_c1, y_row2, cw, ch,
        "4. Heatmap MAE Mặt hàng × Mô hình (VND/lít)",
        report,
    )
    p5 = _coverage_panel(
        x_c2, y_row2, cw, ch,
        "5. Độ phủ Conformal PI80 / PI90 thực tế",
        report,
    )
    p6 = _lag_corr_panel(
        x_c3, y_row2, cw, ch,
        "6. Lag-0 vs Lag-1 Correlation (Độ trễ)",
        ov,
    )

    subtitle = f"Dữ liệu thật năm 2026 · {crack} · Không data leakage · Sinh tự động từ reports/v3_direct/v3_benchmark_report.json"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="{W}" height="{H}" fill="#f8fafc"/>
  <text x="{W / 2:.1f}" y="32" text-anchor="middle" font-family="{FONT}" font-size="20" font-weight="800" fill="#0f172a">PetroTwin Unified Adaptive V3.2 — Tổng quan Đánh giá &amp; Ổn định (2026)</text>
  <text x="{W / 2:.1f}" y="53" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="#475569">{_esc(subtitle)}</text>
  {p1}
  {p2}
  {p3}
  {p4}
  {p5}
  {p6}
</svg>
"""


def _ts_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    rows: list[dict[str, str]],
) -> str:
    ml, mr, mt, mb = 64, 18, 42, 46
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    if not rows:
        return ""

    ys_all: list[float] = []
    for r in rows:
        for k in ("y_true", "unified_pred", "pi80_low", "pi80_high"):
            s = (r.get(k) or "").strip()
            if s:
                ys_all.append(float(s))
    ymin = min(ys_all) * 0.97
    ymax = max(ys_all) * 1.03
    if ymax <= ymin:
        ymax = ymin + 1000.0

    n = len(rows)

    def sx(i: int) -> float:
        return px + (i / max(1, n - 1)) * pw

    def sy(v: float) -> float:
        return py + ph - ((v - ymin) / (ymax - ymin)) * ph

    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
    ]
    for i in range(5):
        val = ymin + (ymax - ymin) * i / 4
        yy = sy(val)
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val:,.0f}</text>')

    # PI80 shaded band polygon (contiguous segments)
    seg: list[tuple[int, float, float]] = []
    segs: list[list[tuple[int, float, float]]] = []
    for i, r in enumerate(rows):
        lo_s, hi_s = (r.get("pi80_low") or "").strip(), (r.get("pi80_high") or "").strip()
        if lo_s and hi_s:
            seg.append((i, float(lo_s), float(hi_s)))
        elif seg:
            segs.append(seg)
            seg = []
    if seg:
        segs.append(seg)
    for s in segs:
        top = [f"{sx(i):.1f},{sy(hi):.1f}" for i, _, hi in s]
        bot = [f"{sx(i):.1f},{sy(lo):.1f}" for i, lo, _ in reversed(s)]
        parts.append(f'<polygon points="{" ".join(top + bot)}" fill="#0284c7" fill-opacity="0.14"/>')

    # Actual & Unified lines
    true_pts = " ".join(f"{sx(i):.1f},{sy(float(r['y_true'])):.1f}" for i, r in enumerate(rows))
    pred_pts = " ".join(f"{sx(i):.1f},{sy(float(r['unified_pred'])):.1f}" for i, r in enumerate(rows))
    parts.append(f'<polyline points="{true_pts}" fill="none" stroke="#10b981" stroke-width="2.2" stroke-linejoin="round"/>')
    parts.append(f'<polyline points="{pred_pts}" fill="none" stroke="#0284c7" stroke-width="2.0" stroke-dasharray="5,3" stroke-linejoin="round"/>')

    # X ticks (~6 labels, skip penultimate overlap with final date)
    step = max(1, (n - 1) // 5)
    drawn: list[int] = []
    for i in range(0, n, step):
        if (n - 1) - i < max(3, step // 2) and i != n - 1:
            continue
        drawn.append(i)
        d = rows[i]["target_date"][5:]
        parts.append(f'<text x="{sx(i):.1f}" y="{py + ph + 16:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.8" fill="#64748b">{_esc(d)}</text>')
    if not drawn or drawn[-1] != n - 1:
        parts.append(f'<text x="{sx(n - 1):.1f}" y="{py + ph + 16:.1f}" text-anchor="end" font-family="{FONT}" font-size="9.8" fill="#64748b">{_esc(rows[-1]["target_date"][5:])}</text>')

    # Mini legend
    lx, ly = px + 6, py + ph + 34
    parts.append(f'<line x1="{lx}" y1="{ly - 3}" x2="{lx + 18}" y2="{ly - 3}" stroke="#10b981" stroke-width="2.4"/><text x="{lx + 23}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">Giá thực tế</text>')
    parts.append(f'<line x1="{lx + 100}" y1="{ly - 3}" x2="{lx + 118}" y2="{ly - 3}" stroke="#0284c7" stroke-width="2.0" stroke-dasharray="4,2"/><text x="{lx + 123}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">Unified V3.2</text>')
    parts.append(f'<rect x="{lx + 205}" y="{ly - 8}" width="14" height="9" fill="#0284c7" fill-opacity="0.18" stroke="#0284c7" stroke-opacity="0.4"/><text x="{lx + 224}" y="{ly}" font-family="{FONT}" font-size="9.8" fill="#334155">Dải PI80</text>')
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def build_predictions_svg(csv_path: Path, report: dict[str, Any]) -> str:
    by_p: dict[str, list[dict[str, str]]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            by_p.setdefault(r["product_id"], []).append(r)
    for rs in by_p.values():
        rs.sort(key=lambda r: r["target_date"])

    W, H = 1480, 820
    pad, gap, top_h = 22, 18, 66
    cw = (W - pad * 2 - gap) / 2
    ch = (H - top_h - pad - gap) / 2

    panels: list[str] = []
    for idx, pid in enumerate(TS_PRODUCTS):
        r, c = divmod(idx, 2)
        x0 = pad + c * (cw + gap)
        y0 = top_h + r * (ch + gap)
        m = report["by_product"].get(pid, {}).get("unified_v2_v31", {})
        cov = report["by_product"].get(pid, {}).get("conformal_coverage", {})
        title = (
            f"{PRODUCT_LABELS.get(pid, pid)} · "
            f"MAE {m.get('mae', 0):,.0f} đ · Dir {m.get('directional_accuracy', 0):.1f}% · "
            f"PI80 {cov.get('pi80_coverage_pct', 0):.1f}%"
        )
        panels.append(_ts_panel(x0, y0, cw, ch, title, by_p.get(pid, [])))

    crack = "Crack Spread ON (RB=F / HO=F)" if report.get("crack_spread_active") else "Crack Spread OFF"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="{W}" height="{H}" fill="#f8fafc"/>
  <text x="{W / 2:.1f}" y="31" text-anchor="middle" font-family="{FONT}" font-size="20" font-weight="800" fill="#0f172a">PetroTwin Unified Adaptive V3.2 — Giá thực tế vs Dự báo &amp; Dải tin cậy PI80 (2026)</text>
  <text x="{W / 2:.1f}" y="52" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="#475569">{_esc(f"{crack} · Nguồn: reports/v3_direct/v3_predictions_2026.csv")}</text>
  {"".join(panels)}
</svg>
"""


def _render_svg_to_png(svg_path: Path, png_path: Path, width: int, height: int) -> bool:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        return False
    wrapper_html = svg_path.with_suffix(".render.html")
    wrapper_html.write_text(
        f'<!doctype html><html><body style="margin:0;padding:0;background:#f8fafc;overflow:hidden;">'
        f'<img src="{svg_path.name}" width="{width}" height="{height}" style="display:block;"/></body></html>',
        encoding="utf-8",
    )
    try:
        cmd = [
            chrome,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--window-size={width},{height}",
            f"--screenshot={png_path}",
            wrapper_html.resolve().as_uri(),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return res.returncode == 0 and png_path.is_file()
    finally:
        wrapper_html.unlink(missing_ok=True)


def _load_preds_by_product(csv_path: Path) -> tuple[list[dict[str, str]], dict[str, list[dict[str, str]]]]:
    all_rows: list[dict[str, str]] = []
    by_p: dict[str, list[dict[str, str]]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            all_rows.append(r)
            by_p.setdefault(r["product_id"], []).append(r)
    for rs in by_p.values():
        rs.sort(key=lambda r: r["target_date"])
    return all_rows, by_p


def _diesel_compare_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    rows: list[dict[str, str]],
) -> str:
    ml, mr, mt, mb = 60, 18, 42, 46
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    if not rows:
        return ""
    ys = [float(r[k]) for r in rows for k in ("y_true", "v2_pred", "unified_pred")]
    ymin, ymax = min(ys) * 0.96, max(ys) * 1.04
    n = len(rows)
    sx = lambda i: px + (i / max(1, n - 1)) * pw
    sy = lambda v: py + ph - ((v - ymin) / max(1.0, ymax - ymin)) * ph
    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
    ]
    for i in range(5):
        val = ymin + (ymax - ymin) * i / 4
        yy = sy(val)
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val:,.0f}</text>')
    true_pts = " ".join(f"{sx(i):.1f},{sy(float(r['y_true'])):.1f}" for i, r in enumerate(rows))
    v2_pts = " ".join(f"{sx(i):.1f},{sy(float(r['v2_pred'])):.1f}" for i, r in enumerate(rows))
    uni_pts = " ".join(f"{sx(i):.1f},{sy(float(r['unified_pred'])):.1f}" for i, r in enumerate(rows))
    parts.append(f'<polyline points="{true_pts}" fill="none" stroke="#0f172a" stroke-width="2.1" stroke-linejoin="round"/>')
    parts.append(f'<polyline points="{v2_pts}" fill="none" stroke="#f59e0b" stroke-width="1.6" stroke-dasharray="4,3" stroke-linejoin="round" opacity="0.85"/>')
    parts.append(f'<polyline points="{uni_pts}" fill="none" stroke="#10b981" stroke-width="2.0" stroke-linejoin="round"/>')
    step = max(1, (n - 1) // 5)
    drawn: list[int] = []
    for i in range(0, n, step):
        if (n - 1) - i < max(3, step // 2) and i != n - 1:
            continue
        drawn.append(i)
        parts.append(f'<text x="{sx(i):.1f}" y="{py + ph + 16:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.5" fill="#64748b">{_esc(rows[i]["target_date"][5:])}</text>')
    if not drawn or drawn[-1] != n - 1:
        parts.append(f'<text x="{sx(n - 1):.1f}" y="{py + ph + 16:.1f}" text-anchor="end" font-family="{FONT}" font-size="9.5" fill="#64748b">{_esc(rows[-1]["target_date"][5:])}</text>')
    lx, ly = px + 6, py + ph + 35
    parts.append(f'<line x1="{lx}" y1="{ly - 3}" x2="{lx + 16}" y2="{ly - 3}" stroke="#0f172a" stroke-width="2.2"/><text x="{lx + 21}" y="{ly}" font-family="{FONT}" font-size="9.5" fill="#334155">Thực tế</text>')
    parts.append(f'<line x1="{lx + 82}" y1="{ly - 3}" x2="{lx + 98}" y2="{ly - 3}" stroke="#f59e0b" stroke-width="1.8" stroke-dasharray="4,2"/><text x="{lx + 103}" y="{ly}" font-family="{FONT}" font-size="9.5" fill="#334155">V2 (main)</text>')
    parts.append(f'<line x1="{lx + 172}" y1="{ly - 3}" x2="{lx + 188}" y2="{ly - 3}" stroke="#10b981" stroke-width="2.2"/><text x="{lx + 193}" y="{ly}" font-family="{FONT}" font-size="9.5" fill="#334155">Unified V3.2</text>')
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def _rolling_mae_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    rows: list[dict[str, str]],
    window: int = 8,
) -> str:
    ml, mr, mt, mb = 58, 18, 42, 46
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    if len(rows) < window:
        return ""
    dates_r: list[str] = []
    v2_roll: list[float] = []
    uni_roll: list[float] = []
    for i in range(window - 1, len(rows)):
        sl = rows[i - window + 1 : i + 1]
        dates_r.append(rows[i]["target_date"][5:])
        v2_roll.append(sum(abs(float(r["v2_pred"]) - float(r["y_true"])) for r in sl) / window)
        uni_roll.append(sum(abs(float(r["unified_pred"]) - float(r["y_true"])) for r in sl) / window)
    vmax = max(max(v2_roll), max(uni_roll)) * 1.15
    n = len(dates_r)
    sx = lambda i: px + (i / max(1, n - 1)) * pw
    sy = lambda v: py + ph - (v / max(1.0, vmax)) * ph
    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
    ]
    for i in range(5):
        val = vmax * i / 4
        yy = sy(val)
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val:,.0f}</text>')
    v2_pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(v2_roll))
    uni_pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(uni_roll))
    parts.append(f'<polyline points="{v2_pts}" fill="none" stroke="#f59e0b" stroke-width="1.9" stroke-dasharray="4,3" stroke-linejoin="round"/>')
    parts.append(f'<polyline points="{uni_pts}" fill="none" stroke="#0284c7" stroke-width="2.2" stroke-linejoin="round"/>')
    step = max(1, (n - 1) // 5)
    drawn: list[int] = []
    for i in range(0, n, step):
        if (n - 1) - i < max(3, step // 2) and i != n - 1:
            continue
        drawn.append(i)
        parts.append(f'<text x="{sx(i):.1f}" y="{py + ph + 16:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.5" fill="#64748b">{_esc(dates_r[i])}</text>')
    if not drawn or drawn[-1] != n - 1:
        parts.append(f'<text x="{sx(n - 1):.1f}" y="{py + ph + 16:.1f}" text-anchor="end" font-family="{FONT}" font-size="9.5" fill="#64748b">{_esc(dates_r[-1])}</text>')
    lx, ly = px + 6, py + ph + 35
    parts.append(f'<line x1="{lx}" y1="{ly - 3}" x2="{lx + 16}" y2="{ly - 3}" stroke="#f59e0b" stroke-width="1.9" stroke-dasharray="4,2"/><text x="{lx + 21}" y="{ly}" font-family="{FONT}" font-size="9.5" fill="#334155">V2 (main)</text>')
    parts.append(f'<line x1="{lx + 105}" y1="{ly - 3}" x2="{lx + 121}" y2="{ly - 3}" stroke="#0284c7" stroke-width="2.2"/><text x="{lx + 126}" y="{ly}" font-family="{FONT}" font-size="9.5" fill="#334155">Unified V3.2</text>')
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def _grouped_compare_panel(
    x0: float,
    y0: float,
    w: float,
    h: float,
    title: str,
    y_label: str,
    categories: list[str],
    series: list[tuple[str, list[float], str]],
) -> str:
    ml, mr, mt, mb = 60, 18, 42, 54
    pw, ph = w - ml - mr, h - mt - mb
    px, py = x0 + ml, y0 + mt
    vmax = max(v for _, vals, _ in series for v in vals) * 1.18 if series else 1.0
    parts = [
        f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="{x0 + w / 2:.1f}" y="{y0 + 24:.1f}" text-anchor="middle" font-family="{FONT}" font-size="13.5" font-weight="700" fill="#0f172a">{_esc(title)}</text>',
        f'<text x="{x0 + 16:.1f}" y="{py + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 {x0 + 16:.1f} {py + ph / 2:.1f})" font-family="{FONT}" font-size="11" fill="#475569">{_esc(y_label)}</text>',
    ]
    for i in range(5):
        val = vmax * i / 4
        yy = py + ph - (val / vmax) * ph
        parts.append(f'<line x1="{px:.1f}" y1="{yy:.1f}" x2="{px + pw:.1f}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(f'<text x="{px - 8:.1f}" y="{yy + 4:.1f}" text-anchor="end" font-family="{FONT}" font-size="10" fill="#64748b">{val:,.0f}</text>')
    nc = max(1, len(categories))
    ns = max(1, len(series))
    slot = pw / nc
    bw = min(38.0, (slot * 0.72) / ns)
    total_bw = bw * ns + (ns - 1) * 4
    for ci, cat in enumerate(categories):
        cx = px + slot * ci + slot / 2
        start_x = cx - total_bw / 2
        for si, (_, vals, color) in enumerate(series):
            v = vals[ci]
            bh = (v / vmax) * ph
            bx = start_x + si * (bw + 4)
            by = py + ph - bh
            parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="3" fill="{color}"/>')
            parts.append(f'<text x="{bx + bw / 2:.1f}" y="{by - 4:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.0" font-weight="600" fill="#0f172a">{v:,.0f}</text>')
        for li, line in enumerate(cat.split("\n")):
            parts.append(f'<text x="{cx:.1f}" y="{py + ph + 15 + li * 12:.1f}" text-anchor="middle" font-family="{FONT}" font-size="9.8" fill="#334155">{_esc(line)}</text>')
    lx = px + 6
    ly = py + ph + 44
    for sname, _, scol in series:
        parts.append(f'<rect x="{lx}" y="{ly - 8}" width="10" height="8" rx="2" fill="{scol}"/><text x="{lx + 14}" y="{ly}" font-family="{FONT}" font-size="9.6" fill="#334155">{_esc(sname)}</text>')
        lx += 28 + len(sname) * 6.0
    parts.append(f'<line x1="{px:.1f}" y1="{py + ph:.1f}" x2="{px + pw:.1f}" y2="{py + ph:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')
    return "\n".join(parts)


def build_stability_and_tax_svg(csv_path: Path, report: dict[str, Any]) -> str:
    all_rows, by_p = _load_preds_by_product(csv_path)
    # Exclude E10 for apples-to-apples V2 vs V3.2 aggregate comparisons (n=204)
    core_rows = [r for r in all_rows if r["product_id"] != "gasoline_e10_ron95_iii"]
    diesel = by_p.get("diesel_005s_ii", [])

    # Panel 9: Regime weight distribution across core 2026 cycles
    c_calm = sum(1 for r in core_rows if float(r.get("w_v3") or 0.5) <= 0.51)
    c_mod = sum(1 for r in core_rows if 0.51 < float(r.get("w_v3") or 0.5) <= 0.70)
    c_shock = sum(1 for r in core_rows if float(r.get("w_v3") or 0.5) > 0.70)

    # Panel 10: Error Std (σ) V2 vs Unified V3.2 per fuel
    err_prods = ["gasoline_e5_ron92_ii", "diesel_005s_ii", "diesel_0001s_v", "gasoline_ron95_iii"]
    err_labels = ["E5\nRON92", "DO\n0.05S", "DO\n0.001S", "RON95\nIII"]
    v2_stds, uni_stds = [], []
    for p in err_prods:
        rs = by_p.get(p, [])
        for col, out in (("v2_pred", v2_stds), ("unified_pred", uni_stds)):
            es = [float(r[col]) - float(r["y_true"]) for r in rs]
            mu = sum(es) / len(es) if es else 0.0
            sd = math.sqrt(sum((e - mu) ** 2 for e in es) / len(es)) if es else 0.0
            out.append(sd)

    # Panel 11: E10 RON95-III 2026 Naive vs Unified V3.2 (MAE, RMSE)
    e10_m = report["by_product"].get("gasoline_e10_ron95_iii", {})
    e10_naive = e10_m.get("naive", {})
    e10_uni = e10_m.get("unified_v2_v31", {})

    # Panel 12: Normal vs Brent-Shock MAE (n=204 core, since tax-changed dates are outside the matched CSV slice)
    reg_norm = [r for r in core_rows if r.get("regime_shock") != "True"]
    reg_shock = [r for r in core_rows if r.get("regime_shock") == "True"]
    _mae = lambda rs, col: (sum(abs(float(r[col]) - float(r["y_true"])) for r in rs) / len(rs)) if rs else 0.0

    W, H = 1520, 880
    pad, gap, top_h = 22, 18, 68
    cw = (W - pad * 2 - gap * 2) / 3
    ch = (H - top_h - pad - gap) / 2
    x1, x2, x3 = pad, pad + cw + gap, pad + (cw + gap) * 2
    y1, y2 = top_h, top_h + ch + gap

    p7 = _diesel_compare_panel(x1, y1, cw, ch, "7. Thực tế vs Dự báo 2026 (Diesel 0.05S)", diesel)
    p8 = _rolling_mae_panel(x2, y1, cw, ch, "8. Sai số tuyệt đối trượt 8 kỳ (Rolling MAE, DO 0.05S)", diesel, window=8)
    p9 = _bar_panel(
        x3, y1, cw, ch,
        f"9. Phân bố chế độ trọng số động w_v3 (n={len(core_rows)})",
        "Số kỳ điều chỉnh",
        [
            ("Bình lặng\n(w=0.50)", float(c_calm), "#0ea5e9"),
            ("Biến động\n(w=0.65)", float(c_mod), "#f59e0b"),
            ("Cú sốc\n(w=0.80)", float(c_shock), "#ef4444"),
        ],
        unit_suffix=" kỳ",
    )
    p10 = _grouped_compare_panel(
        x1, y2, cw, ch,
        "10. Độ phân tán sai số σ (Thấp hơn = Ổn định hơn)",
        "Error Std (VND/lít)",
        err_labels,
        [("V2 (main)", v2_stds, "#f59e0b"), ("Unified V3.2", uni_stds, "#10b981")],
    )
    p11 = _grouped_compare_panel(
        x2, y2, cw, ch,
        f"11. Xăng E10 RON95-III 2026 (Dir: {e10_uni.get('directional_accuracy', 0):.1f}%)",
        "Sai số (VND/lít)",
        ["MAE", "RMSE"],
        [
            ("Naive", [e10_naive.get("mae") or 0.0, e10_naive.get("rmse") or 0.0], "#94a3b8"),
            ("Unified V3.2", [e10_uni.get("mae") or 0.0, e10_uni.get("rmse") or 0.0], "#10b981"),
        ],
    )
    p12 = _grouped_compare_panel(
        x3, y2, cw, ch,
        "12. MAE kỳ bình thường vs cú sốc Brent (≥8%)",
        "MAE (VND/lít)",
        [f"Bình thường\n(n={len(reg_norm)})", f"Cú sốc Brent\n(n={len(reg_shock)})"],
        [
            ("Naive", [_mae(reg_norm, "naive_pred"), _mae(reg_shock, "naive_pred")], "#94a3b8"),
            ("V2 (main)", [_mae(reg_norm, "v2_pred"), _mae(reg_shock, "v2_pred")], "#f59e0b"),
            ("Unified V3.2", [_mae(reg_norm, "unified_pred"), _mae(reg_shock, "unified_pred")], "#10b981"),
        ],
    )

    crack = "Crack Spread ON (RB=F / HO=F)" if report.get("crack_spread_active") else "Crack Spread OFF"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
  <rect width="{W}" height="{H}" fill="#f8fafc"/>
  <text x="{W / 2:.1f}" y="32" text-anchor="middle" font-family="{FONT}" font-size="20" font-weight="800" fill="#0f172a">PetroTwin Unified Adaptive V3.2 — Phân tích Độ ổn định, E10 &amp; Cú sốc (2026)</text>
  <text x="{W / 2:.1f}" y="53" text-anchor="middle" font-family="{FONT}" font-size="12.5" fill="#475569">{_esc(f"Dữ liệu thật năm 2026 · {crack} · So sánh trực tiếp với V2 (main)")}</text>
  {p7}
  {p8}
  {p9}
  {p10}
  {p11}
  {p12}
</svg>
"""


def generate_figures(repo_root: Path) -> list[Path]:
    report_path = repo_root / "reports/v3_direct/v3_benchmark_report.json"
    csv_path = repo_root / "reports/v3_direct/v3_predictions_2026.csv"
    out_dir = repo_root / "reports/v3_direct/figures"
    out_dir.mkdir(parents=True, exist_ok=True)

    report = json.loads(report_path.read_text(encoding="utf-8"))
    created: list[Path] = []

    svg1 = out_dir / "01_unified_v32_overview.svg"
    svg1.write_text(build_overview_svg(report), encoding="utf-8")
    created.append(svg1)
    png1 = out_dir / "01_unified_v32_overview.png"
    if _render_svg_to_png(svg1, png1, 1520, 880):
        created.append(png1)

    svg2 = out_dir / "02_unified_v32_predictions_pi80.svg"
    svg2.write_text(build_predictions_svg(csv_path, report), encoding="utf-8")
    created.append(svg2)
    png2 = out_dir / "02_unified_v32_predictions_pi80.png"
    if _render_svg_to_png(svg2, png2, 1480, 820):
        created.append(png2)

    svg3 = out_dir / "03_unified_v32_stability_and_tax.svg"
    svg3.write_text(build_stability_and_tax_svg(csv_path, report), encoding="utf-8")
    created.append(svg3)
    png3 = out_dir / "03_unified_v32_stability_and_tax.png"
    if _render_svg_to_png(svg3, png3, 1520, 880):
        created.append(png3)

    return created


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[3]
    for path in generate_figures(root):
        print(f"Generated: {path} ({path.stat().st_size:,} bytes)")

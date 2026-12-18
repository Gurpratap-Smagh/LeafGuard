import csv
import json
import math
import os
from datetime import datetime

PROJECT_DIR = r"C:\Users\gurpr\school\sensor-network\project"
CSV_PATH = os.path.join(PROJECT_DIR, "moisture_overnight_log.csv")
CHARTS_DIR = os.path.join(PROJECT_DIR, "charts")
SUMMARY_JSON = os.path.join(PROJECT_DIR, "overnight_analysis_summary.json")
FINDINGS_MD = os.path.join(PROJECT_DIR, "OVERNIGHT_DATA_FINDINGS.md")

os.makedirs(CHARTS_DIR, exist_ok=True)


def classify_raw(raw: int) -> str:
    if raw < 400:
        return "FAULT_SHORT_GND"
    if 505 <= raw <= 535:
        return "FAULT_FLOATING_VREF2"
    if raw > 960:
        return "FAULT_RAIL_CLIP"
    if raw >= 880:
        return "DRY_AIR"
    return "PLANT_SOIL"


def load_rows():
    rows = []
    with open(CSV_PATH, "r", encoding="utf-8", errors="ignore") as f:
        for r in csv.DictReader(f):
            try:
                raw = int(r["raw_ad0"])
                rows.append(
                    {
                        "dt": datetime.strptime(r["timestamp"], "%Y-%m-%d %H:%M:%S"),
                        "timestamp": r["timestamp"],
                        "source": r["source"],
                        "raw": raw,
                        "voltage": float(r["voltage_v"]),
                        "moisture": float(r["moisture_pct"]),
                        "regime": classify_raw(raw),
                    }
                )
            except (KeyError, ValueError):
                continue
    return rows


def summarize(rows):
    if not rows:
        return None
    raws = [r["raw"] for r in rows]
    volts = [r["voltage"] for r in rows]
    moists = [max(0.0, min(100.0, (905.0 - r["raw"]) / (905.0 - 550.0) * 100.0)) for r in rows]
    n = len(rows)
    mean_raw = sum(raws) / n
    sd_raw = math.sqrt(sum((x - mean_raw) ** 2 for x in raws) / (n - 1)) if n > 1 else 0.0
    sorted_raw = sorted(raws)
    median_raw = sorted_raw[n // 2] if n % 2 else (sorted_raw[n // 2 - 1] + sorted_raw[n // 2]) / 2.0
    duration_min = (rows[-1]["dt"] - rows[0]["dt"]).total_seconds() / 60.0
    drift_pct_hr = ((moists[-1] - moists[0]) / (duration_min / 60.0)) if duration_min > 1.0 else 0.0
    return {
        "count": n,
        "start": rows[0]["timestamp"],
        "end": rows[-1]["timestamp"],
        "duration_min": round(duration_min, 2),
        "min_raw": min(raws),
        "max_raw": max(raws),
        "mean_raw": round(mean_raw, 2),
        "median_raw": round(median_raw, 2),
        "std_raw": round(sd_raw, 2),
        "std_mv": round(sd_raw * 1.173, 2),
        "min_v": round(min(volts), 4),
        "max_v": round(max(volts), 4),
        "mean_v": round(sum(volts) / n, 4),
        "min_moisture": round(min(moists), 2),
        "max_moisture": round(max(moists), 2),
        "mean_moisture": round(sum(moists) / n, 2),
        "drift_pct_per_hr": round(drift_pct_hr, 2),
    }


def svg_timeseries(rows, out_path):
    W, H, pL, pR, pT, pB = 860, 320, 64, 24, 36, 48
    pw, ph = W - pL - pR, H - pT - pB
    pts = []
    faults = []
    for i, r in enumerate(rows):
        x = pL + (pw / 2 if len(rows) == 1 else (i / (len(rows) - 1)) * pw)
        if r["regime"].startswith("FAULT"):
            faults.append(f'<circle cx="{x:.1f}" cy="{H-pB-6}" r="2.5" fill="#b91c1c"/>')
        else:
            m = max(0.0, min(100.0, (905.0 - r["raw"]) / (905.0 - 550.0) * 100.0))
            y = pT + (1.0 - m / 100.0) * ph
            pts.append(f"{x:.1f},{y:.1f}")
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">
  <rect width="{W}" height="{H}" fill="#f3f8f4" rx="12"/>
  <text x="{pL}" y="22" font-family="Segoe UI, sans-serif" font-size="16" font-weight="bold" fill="#143625">Overnight Plant Soil Moisture (%): Valid Curve + Fault Markers</text>
  <rect x="{pL}" y="{pT + ph*0.7:.1f}" width="{pw}" height="{ph*0.3:.1f}" fill="rgba(245,158,11,0.16)"/>
  <line x1="{pL}" y1="{pT}" x2="{pL}" y2="{H-pB}" stroke="#2d6a4f" stroke-width="2"/>
  <line x1="{pL}" y1="{H-pB}" x2="{W-pR}" y2="{H-pB}" stroke="#2d6a4f" stroke-width="2"/>
  <line x1="{pL}" y1="{pT + ph*0.5}" x2="{W-pR}" y2="{pT + ph*0.5}" stroke="#c5decb" stroke-dasharray="5 5"/>
  <text x="12" y="{pT+5}" font-family="Segoe UI, sans-serif" font-size="12" fill="#143625">100%</text>
  <text x="18" y="{pT+ph*0.5+4}" font-family="Segoe UI, sans-serif" font-size="12" fill="#143625">50%</text>
  <text x="24" y="{H-pB}" font-family="Segoe UI, sans-serif" font-size="12" fill="#143625">0%</text>
  <text x="{pL}" y="{H-16}" font-family="Segoe UI, sans-serif" font-size="12" fill="#385a47">{rows[0]["timestamp"]}</text>
  <text x="{W-pR-140}" y="{H-16}" font-family="Segoe UI, sans-serif" font-size="12" fill="#385a47">{rows[-1]["timestamp"]}</text>
  {"".join(faults)}
  <polyline fill="none" stroke="#2d6a4f" stroke-width="2.5" points="{' '.join(pts)}"/>
</svg>'''
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)


def svg_precision_comparison(steady_std, out_path):
    W, H = 760, 300
    before_std = 61.5
    after_std = max(0.5, steady_std if steady_std is not None else 0.5)
    max_val = 70.0
    bar_h_before = (before_std / max_val) * 170
    bar_h_after = max(4.0, (after_std / max_val) * 170)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">
  <rect width="{W}" height="{H}" fill="#f3f8f4" rx="12"/>
  <text x="36" y="28" font-family="Segoe UI, sans-serif" font-size="16" font-weight="bold" fill="#143625">EM357 ADC Jitter Before vs. After 100 uF Reservoir Capacitor</text>
  <line x1="60" y1="230" x2="700" y2="230" stroke="#143625" stroke-width="2"/>
  <rect x="160" y="{230 - bar_h_before:.1f}" width="140" height="{bar_h_before:.1f}" fill="#d97706" rx="6"/>
  <text x="172" y="{222 - bar_h_before:.1f}" font-family="Segoe UI, sans-serif" font-size="14" font-weight="bold" fill="#7f1d1d">+/- {before_std:.1f} counts</text>
  <text x="155" y="254" font-family="Segoe UI, sans-serif" font-size="13" fill="#143625">20 kOhm Unbuffered</text>
  <rect x="440" y="{230 - bar_h_after:.1f}" width="140" height="{bar_h_after:.1f}" fill="#2d6a4f" rx="6"/>
  <text x="446" y="{220 - bar_h_after:.1f}" font-family="Segoe UI, sans-serif" font-size="14" font-weight="bold" fill="#1b4332">+/- {after_std:.2f} counts</text>
  <text x="435" y="254" font-family="Segoe UI, sans-serif" font-size="13" fill="#143625">30 kOhm + 100 uF (Settled)</text>
</svg>'''
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)


def svg_thevenin_curve(out_path):
    W, H, pL, pR, pT, pB = 780, 320, 64, 30, 38, 48
    pw, ph = W - pL - pR, H - pT - pB
    Vth, Rth = 2.071, 28.49
    curve_pts = []
    for r in range(5, 51):
        v = min(1.30, Vth * r / (Rth + r))
        x = pL + ((r - 5) / 45.0) * pw
        y = pT + (1.0 - v / 1.35) * ph
        curve_pts.append(f"{x:.1f},{y:.1f}")
    y_clip = pT + (1.0 - 1.20 / 1.35) * ph

    def pt_xy(r, v):
        return pL + ((r - 5) / 45.0) * pw, pT + (1.0 - v / 1.35) * ph

    x20, y20 = pt_xy(20, 0.854)
    x30, y30 = pt_xy(30, 1.062)
    x35, y35 = pt_xy(35.58, 1.150)
    x47, y47 = pt_xy(47, 1.200)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">
  <rect width="{W}" height="{H}" fill="#f3f8f4" rx="12"/>
  <text x="{pL}" y="24" font-family="Segoe UI, sans-serif" font-size="16" font-weight="bold" fill="#143625">Thevenin Load Curve (Vth=2.071 V, Rth=28.49 kOhm) vs XBee 1.20 V Limit</text>
  <line x1="{pL}" y1="{pT}" x2="{pL}" y2="{H-pB}" stroke="#2d6a4f" stroke-width="2"/>
  <line x1="{pL}" y1="{H-pB}" x2="{W-pR}" y2="{H-pB}" stroke="#2d6a4f" stroke-width="2"/>
  <line x1="{pL}" y1="{y_clip:.1f}" x2="{W-pR}" y2="{y_clip:.1f}" stroke="#b91c1c" stroke-width="2" stroke-dasharray="6 4"/>
  <text x="{pL+8}" y="{y_clip-6:.1f}" font-family="Segoe UI, sans-serif" font-size="12" font-weight="bold" fill="#b91c1c">XBee 1.200 V Max (1023 Clipping)</text>
  <polyline fill="none" stroke="#2d6a4f" stroke-width="2.5" points="{' '.join(curve_pts)}"/>
  <circle cx="{x20:.1f}" cy="{y20:.1f}" r="6" fill="#2d6a4f"/>
  <text x="{x20+8:.1f}" y="{y20+4:.1f}" font-family="Segoe UI, sans-serif" font-size="12" fill="#143625">20k (0.854V)</text>
  <circle cx="{x30:.1f}" cy="{y30:.1f}" r="6" fill="#1b4332"/>
  <text x="{x30+8:.1f}" y="{y30+14:.1f}" font-family="Segoe UI, sans-serif" font-size="12" font-weight="bold" fill="#1b4332">30k (1.062V)</text>
  <circle cx="{x35:.1f}" cy="{y35:.1f}" r="5" fill="#0e7490"/>
  <text x="{x35-30:.1f}" y="{y35-10:.1f}" font-family="Segoe UI, sans-serif" font-size="11" fill="#0e7490">35.6k (1.15V)</text>
  <circle cx="{x47:.1f}" cy="{y47:.1f}" r="6" fill="#b91c1c"/>
  <text x="{x47-75:.1f}" y="{y47-10:.1f}" font-family="Segoe UI, sans-serif" font-size="12" fill="#b91c1c">47k (Clipped 1.20V)</text>
  <text x="{pL}" y="{H-14}" font-family="Segoe UI, sans-serif" font-size="12" fill="#385a47">5 kOhm</text>
  <text x="{W-pR-50}" y="{H-14}" font-family="Segoe UI, sans-serif" font-size="12" fill="#385a47">50 kOhm</text>
</svg>'''
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)


def main():
    rows = load_rows()
    regimes = {
        "all_rows": summarize(rows),
        "short_gnd_lt400": summarize([r for r in rows if r["raw"] < 400]),
        "vref2_droop_505_535": summarize([r for r in rows if 505 <= r["raw"] <= 535]),
        "plant_soil_540_850": summarize([r for r in rows if 540 <= r["raw"] <= 850]),
        "settled_plant_0315_onward": summarize([r for r in rows if r["timestamp"] >= "2026-12-09 03:15:00" and 540 <= r["raw"] <= 850]),
        "dry_air_880_960": summarize([r for r in rows if 880 <= r["raw"] <= 960]),
        "clip_rail_gt960": summarize([r for r in rows if r["raw"] > 960]),
    }

    with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(regimes, f, indent=2)

    settled = regimes["settled_plant_0315_onward"]
    all_sum = regimes["all_rows"]
    soil = regimes["plant_soil_540_850"]
    vref2 = regimes["vref2_droop_505_535"]
    clip = regimes["clip_rail_gt960"]
    gnd = regimes["short_gnd_lt400"]

    svg_timeseries(rows, os.path.join(CHARTS_DIR, "moisture_timeseries.svg"))
    svg_precision_comparison(settled["std_raw"] if settled else 0.5, os.path.join(CHARTS_DIR, "precision_before_after.svg"))
    svg_thevenin_curve(os.path.join(CHARTS_DIR, "thevenin_load_curve.svg"))

    def fmt_row(label, s):
        if not s:
            return f"| {label} | 0 |: |: |: |: |: |"
        return (
            f"| **{label}** | {s['count']} | `{s['start'][11:]}` → `{s['end'][11:]}` ({s['duration_min']} min) "
            f"| `{s['min_raw']}–{s['max_raw']}` | `{s['mean_raw']}` / `{s['median_raw']}` "
            f"| `{s['std_raw']}` cnts (`±{s['std_mv']} mV`) | `{s['mean_moisture']}%` |"
        )

    md = f"""# Overnight Plant Soil Moisture Findings

Generated empirically from [`moisture_overnight_log.csv`](file:///C:/Users/gurpr/school/sensor-network/project/moisture_overnight_log.csv) (`{all_sum['count']}` samples).

## Breakdown by Signal Regime
| Regime | Samples | Window | Min–Max Raw | Mean / Median | Std Dev | Mean Moisture |
| :--- | ---: | :--- | :--- | :--- | :--- | :--- |
{fmt_row("All Logged Rows", all_sum)}
{fmt_row("Fault: Short to GND (<400)", gnd)}
{fmt_row("Fault: VREF/2 Droop (505–535)", vref2)}
{fmt_row("Valid: Plant in Soil (540–850)", soil)}
{fmt_row("Settled Plant Soil (03:15+)", settled)}
{fmt_row("Valid: Dry Air (880–960)", regimes["dry_air_880_960"])}
{fmt_row("Fault: Rail Clip (>960)", clip)}

## Key Empirical Observations
- The `505–535` regime (`{vref2['count'] if vref2 else 0}` rows, mean `{vref2['mean_raw'] if vref2 else '-'}`, `std = {vref2['std_raw'] if vref2 else '-'}`) corresponds to the EM357 `VREF/2 = 0.60 V` droop band when the Grove wire disconnected, previously misreported as `100%` moisture, now caught as `FAULT_FLOATING_VREF2`.
- Once seated in damp plant soil (`03:15` onward, `{settled['count'] if settled else 0}` samples), readings settled smoothly from `725` (`50.7%`) down toward `{settled['min_raw'] if settled else '-'}` (`{settled['max_moisture'] if settled else '-'}%`) as the soil absorbed moisture.

## Generated Charts
- [`moisture_timeseries.svg`](file:///C:/Users/gurpr/school/sensor-network/project/charts/moisture_timeseries.svg)
- [`precision_before_after.svg`](file:///C:/Users/gurpr/school/sensor-network/project/charts/precision_before_after.svg)
- [`thevenin_load_curve.svg`](file:///C:/Users/gurpr/school/sensor-network/project/charts/thevenin_load_curve.svg)
"""
    with open(FINDINGS_MD, "w", encoding="utf-8") as f:
        f.write(md)
    print(json.dumps(regimes, indent=2))


if __name__ == "__main__":
    main()

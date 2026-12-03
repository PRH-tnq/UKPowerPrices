"""Small synthetic workbooks in the same layouts as the real PESTEL, Aurora, Cornwall Insight and Bloomberg files,
so the outlook importers can be tested without the licensed originals."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import openpyxl

CATS = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"]
YEARS = list(range(2026, 2031))
# two factors per category: (name, weight %, likely by year); lower = likely - 2, upper = likely + 3
FACTORS = {
    "Political": [("Climate change legislation and carbon pricing", 60, [6, 5, 4, 3, 2]),
                  ("Geopolitical tensions affecting energy imports", 40, [8, 7, 6, 5, 4])],
    "Economic": [("Global energy price fluctuations", 55, [7, 7, 7, 7, 7]), ("Inflation", 45, [3, 2, 1, 0, -1])],
    "Social": [("Electric vehicle adoption", 50, [2, 3, 4, 5, 6]), ("Energy equity and affordability", 50, [-3, -3, -2, -2, -1])],
    "Technological": [("Battery storage innovations", 50, [-1, -2, -3, -4, -5]), ("Smart grid development", 50, [-1, -1, -2, -2, -3])],
    "Environmental": [("Growth of renewables", 50, [-2, -3, -4, -5, -6]), ("Carbon taxes", 50, [5, 5, 4, 4, 3])],
    "Legal": [("Energy pricing laws", 50, [5, 6, 6, 7, 7]), ("Energy legislation", 50, [3, 3, 4, 4, 5])],
}
SHARES = {"Political": .28, "Economic": .27, "Social": .08, "Technological": .14, "Environmental": .13, "Legal": .10}
LNG = {2026: 8, 2027: 10, 2028: 10, 2029: 10, 2030: 10}
MODEL1 = {y: (66 - i, 70 - i, 80 - i, 71 - i) for i, y in enumerate(YEARS)}     # low, base, high, expected


def expected_model2(baseline=80.0):
    """Model 2 as the workbook computes it (including the LNG offset inside Economic)."""
    out = {}
    for i, y in enumerate(YEARS):
        tot = 0.0
        for c in CATS:
            e = sum(w / 100 * abs(v[i]) * v[i] for _, w, v in FACTORS[c])
            if c == "Economic":
                e -= LNG[y]
            tot += e * SHARES[c]
        out[y] = baseline + tot - LNG[y]
    return out


def make_pestel(path: Path) -> Path:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for c in CATS:
        ws = wb.create_sheet(c)
        ws.append([None] * 10 + ["Relative IMportance Lower"])
        ws.append(["Factor #", "Factor", "Year", "Importance Trend", "Lower (£/MWh)", "Most Likely (£/MWh)",
                   "Upper (£/MWh)", "Relative Importance (%)"])
        for n, (name, w, v) in enumerate(FACTORS[c], 1):
            for i, y in enumerate(YEARS):
                ws.append([n, name, y, "Up", v[i] - 2, v[i], v[i] + 3, w])
        wb.create_sheet(c + " Graphs").append(["Year", "Upper"])
    ws = wb.create_sheet("Cost Attribution")
    ws.append([None, "Year"] + CATS + ["CheckSumTotal", "Notes"])
    for y in [2025] + YEARS:
        ws.append([None, y] + [SHARES[c] for c in CATS] + [1.0, "note"])
    ws = wb.create_sheet("Model 1")
    ws.append(["Year", "Low (adj.)", "Base (adj.)", "High (adj.)", "Expected (real £2025)"])
    for y, (lo, b, hi, ex) in MODEL1.items():
        ws.append([y, lo, b, hi, ex])
    ws = wb.create_sheet("Model 2")
    ws.append(["Baseline Individual Effects"])
    ws.append([None] * 16 + ["LNG Impact", "Overall", None, "Model 2 Likely Real 2025£"])
    m2 = expected_model2()
    for y in YEARS:
        ws.append([y] + [None] * 15 + [LNG[y], None, None, m2[y]])
    ws.append([])
    ws.append([None] * 16 + ["2025 Baseline", 80])
    wb.save(path)
    return path


def make_aurora(path: Path, title="Aurora GBR Power Renewables Market Forecast - January 2026 update") -> Path:
    wb = openpyxl.Workbook()
    wb.active.title = "Disclaimer"
    wb.create_sheet("Intro")
    wb.create_sheet("Common Assumptions")
    for sc, base in (("Central", 70), ("Low", 50), ("High", 100)):
        ws = wb.create_sheet(sc)
        ws.append([None, None, "Title", title])
        ws.append([None, None, "Geography", "Great Britain"])
        ws.append([None, None, "Currency", "£, real 2025 - calendar year average"])
        ws.append([None, None, "Scenario", sc])
        for _ in range(26):
            ws.append([])
        ws.append(["Results - wholesale market"])
        ws.append([None, None, "Variable", "Region", "Units"] + list(range(2026, 2031)))
        ws.append([None, "Wholesale price", "Baseload", "Great Britain", "£/MWh"] + [base + i for i in range(5)])
    wb.create_sheet("Scenario Comparison")
    ws = wb.create_sheet("Monthly Prices")
    ws.append([None, "Title", title])
    for _ in range(8):
        ws.append([])
    months = [datetime(2026, m, 1) for m in range(1, 13)]
    ws.append([None, "Variable", "Scenario", "Region", "Units"] + months)
    ws.append([None, "Baseload", "Central", "Great Britain", "£/MWh"] + [70.0] * 12)
    ws.append([None, None, "Low", "Great Britain", "£/MWh"] + [50.0] * 12)
    ws.append([None, None, "High", "Great Britain", "£/MWh"] + [100.0] * 12)
    wb.save(path)
    return path


def make_ci(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Control"
    ws.append([None, "Disclaimer"])
    ws.append([None, "This Workbook ... Cornwall Insight will not assume any liability"])
    ws.append([None, "- All prices are provided in real terms as of 2025-26"])
    ws = wb.create_sheet("Market data")
    years = list(range(2026, 2031))
    ws.append([])
    ws.append([None] * 5 + ["Date Starting"] + [datetime(y, 1, 1) for y in years])
    ws.append([None] * 5 + ["Label"] + [str(y) for y in years])
    ws.append([None, "Baseload electricity price forecasts - £/MWh"])
    ws.append([None] * 6 + [str(y) for y in years])
    ws.append([None] * 5 + ["High"] + [90.0 - i for i in range(5)])
    ws.append([None] * 5 + ["Central"] + [75.0 - i for i in range(5)])
    ws.append([None] * 5 + ["Low"] + [60.0 - i for i in range(5)])
    ws.append([None] * 5 + ["Forwards Curve 30/05/2025", 76.97, 0, 0, 0, 0])
    ws.append([])
    ws.append([None, "Baseload electricity price forecasts - £/MWh"])
    wb.save(path)
    return path


def make_bloomberg(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Live"
    ws = wb.create_sheet("VALUES")
    ws.append(["Produced on 9 January 2026"])
    ws.append([])
    ws.append([])
    ws.append([None, "PEAKLOAD", None, None, "BASELOAD"])
    ws.append([None, "As at market close on:", None, None, "As at market close on:"])
    ws.append([None, datetime(2026, 1, 8), None, None, datetime(2026, 1, 8)])
    ws.append([None, None, None, None, "Month", "Cost"])
    for i in range(24):
        d = datetime(2026 + (1 + i) // 12, (1 + i) % 12 + 1, 8)
        ws.append([None, d, 90.0, None, d, 80.0])
    wb.save(path)
    return path


def make_template(path: Path) -> Path:
    path.write_text("provider,vintage,basis,scenario,period,value\n"
                    + "".join(f"Example Consulting,2026-02-01,nominal,central,{y},{65 + y - 2026}\n" for y in range(2027, 2031)),
                    encoding="utf-8")
    return path

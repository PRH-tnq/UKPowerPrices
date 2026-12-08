"""Checks for the outlook module (PESTEL model, third-party importers, price basis, synthesis).

    python tests/test_outlook.py [folder with the real files]

Uses small synthetic workbooks in the real layouts (outlook_fixtures.py). If a folder is given that holds the real
'Combined PESTEL.xlsx' and a 'Third Party' subfolder, those are parsed too and must match their known values.
"""
from __future__ import annotations

import sys
import tempfile
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
warnings.simplefilter("ignore")

import outlook_fixtures as FX  # noqa: E402
from ukpp.outlook import pestel as PE  # noqa: E402
from ukpp.outlook import synthesis as SY  # noqa: E402
from ukpp.outlook import third_party as TP  # noqa: E402
from ukpp.outlook.basis import Deflator  # noqa: E402


def test_basis():
    idx = pd.date_range("2023-01-01", "2025-12-01", freq="MS")
    d = Deflator(pd.Series(100 * 1.03 ** (np.arange(len(idx)) / 12), index=idx), 0.02)
    # real 2024 -> real 2026: CPI 2026 average / CPI 2024 average
    r = d.to_real([100.0], ["2030-01-01"], "real:2024", 2026).iloc[0]
    assert abs(r - 100 * d.year_level(2026) / d.year_level(2024)) < 1e-9
    # a financial year sits a quarter later than its calendar year
    assert d.year_level(2024) < d.level("real:FY2024") < d.year_level(2025)
    # nominal: a 2026 value is deflated by its own month, so mid-2026 nominal ~ 2026 real
    n = d.to_real([100.0], ["2026-06-01"], "nominal", 2026).iloc[0]
    assert abs(n - 100) < 0.3, n
    # no CPI at all: falls back to the assumed rate
    assert abs(Deflator(None, 0.02).year_level(2026) / Deflator(None, 0.02).year_level(2025) - 1.02) < 1e-9
    print("[ok] price basis")


def test_pestel(tmp: Path):
    wbk = PE.read_workbook(FX.make_pestel(tmp / "Combined PESTEL.xlsx"))
    f = wbk["factors"]
    assert len(f) == 6 * 2 * len(FX.YEARS)
    assert wbk["baseline"] == 80 and wbk["lng"].to_dict() == {y: float(v) for y, v in FX.LNG.items()}
    pm = PE.model_as_built(wbk, years=FX.YEARS)
    exp = FX.expected_model2()
    assert all(abs(pm.loc[y, "model2"] - exp[y]) < 1e-9 for y in FX.YEARS), "Model 2 must match the workbook formula"
    assert PE.check(wbk).abs().max() < 1e-9
    assert abs(pm.loc[2026, "central"] - (exp[2026] + FX.MODEL1[2026][3]) / 2) < 1e-9, "central = mean of Model 1 and 2"
    # overlay: captured factors (gas prices, renewables, EVs, geopolitics) are left out; the rest are weighted
    cap = set(f.loc[f["captured_by"].notna(), "factor"])
    assert {"Global energy price fluctuations", "Growth of renewables", "Electric vehicle adoption",
            "Geopolitical tensions affecting energy imports"} <= cap
    ov = PE.overlay(wbk, [2025, 2026, 2030, 2035])
    by = {c: v for c, v in FX.FACTORS.items()}
    hand = 0.0
    for c in FX.CATS:
        tot = sum(w for _, w, _ in by[c])
        hand += FX.SHARES[c] * sum(w / tot * v[0] for n, w, v in by[c] if n not in cap)
    assert abs(ov.loc[2026, "likely"] - hand) < 1e-9, (ov.loc[2026, "likely"], hand)
    assert ov.loc[2025, "likely"] == ov.loc[2026, "likely"] and ov.loc[2035, "likely"] == ov.loc[2030, "likely"]
    assert (ov["lower"] <= ov["likely"]).all() and (ov["likely"] <= ov["upper"]).all()
    print("[ok] PESTEL model: Model 2 reproduced exactly, overlay leaves out what UKPP models")


def test_third_party(tmp: Path):
    a = TP.parse_file(FX.make_aurora(tmp / "aurora.xlsx"))
    assert a["provider"].iloc[0] == "Aurora" and str(a["vintage"].iloc[0]) == "2026-01-01" and a["basis"].iloc[0] == "real:2025"
    ann = a[a["granularity"] == "A"].pivot_table(index="period_start", columns="scenario", values="value")
    assert ann.loc[pd.Timestamp("2026-01-01").date(), "central"] == 70 and ann.iloc[-1]["high"] == 104
    assert (a["granularity"] == "M").sum() == 36
    c = TP.parse_file(FX.make_ci(tmp / "CI GB Power Curve Databook March 2026.xlsm"))
    assert c["provider"].iloc[0] == "Cornwall Insight" and c["basis"].iloc[0] == "real:FY2025"
    assert str(c["vintage"].iloc[0]) == "2026-03-01"
    cc = c.pivot_table(index="period_start", columns="scenario", values="value")
    assert list(cc.columns) == ["central", "high", "low"] and cc["central"].iloc[0] == 75 and len(cc) == 5
    assert set(c["granularity"]) == {"A"}, "forward-curve row and the chart heading must be ignored"
    b = TP.parse_file(FX.make_bloomberg(tmp / "Bloomberg EnergyForwards_202601.xlsx"))
    assert b["provider"].iloc[0] == "Bloomberg forwards" and str(b["vintage"].iloc[0]) == "2026-01-08"
    assert len(b) == 24 and b["basis"].iloc[0] == "nominal" and (b["value"] == 80).all()
    t = TP.parse_file(FX.make_template(tmp / "example.csv"))
    assert len(t) == 4 and t["provider"].iloc[0] == "Example Consulting"
    # folder import: new files once, unchanged files skipped, a re-import of the same edition replaces it
    store = TP.Store(tmp / "lake")
    new, seen, msgs = TP.import_dir(tmp, store, {})
    assert len(store.read()) == len(new) > 0 and any("Aurora" in m for m in msgs)
    new2, _, _ = TP.import_dir(tmp, store, seen)
    assert new2.empty, "unchanged files must not be re-read"
    TP.import_dir(tmp, store, {}, force=True)
    assert len(store.read()) == len(new), "re-importing the same edition must replace, not duplicate"
    # quarterly editions (Aurora "Q4 2026 update", file "Aurora_Q4_26_...") date to the quarter's first month
    assert TP._month_year("Aurora Q4 2026 update") == pd.Timestamp("2026-10-01").date()
    assert TP._month_year("Aurora_Q4_26_GBR_Power") == pd.Timestamp("2026-10-01").date()
    assert TP._month_year("Aurora_Jul25_GBR") == pd.Timestamp("2025-07-01").date()
    # Cornwall Insight's Business Energy Cost workbook: the real-terms financial-year block, as calendar years
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Wholesale Price (Control Sheet)"
    fys = ["2025-26", "2026-27", "2027-28"]
    ws.append([None, "Cornwall Insight Q3 2026 Renewables & Power Market Forecast (£/MWh)"])
    ws.append([None, "Baseload electricity price forecasts - £/MWh (2025-26 Real)"] + fys)
    for lab, vals in (("Central", [80, 100, 60]), ("High", [90, 110, 70]), ("Low", [70, 90, 50])):
        ws.append([None, lab] + vals)
    ws.append([])
    ws.append([None, "Baseload electricity price forecasts - £/MWh (Nominal)"] + fys)
    ws.append([None, "Central", 999, 999, 999])
    wb.save(tmp / "CI Business Energy Cost Forecast.xlsx")
    e = TP.parse_file(tmp / "CI Business Energy Cost Forecast.xlsx")
    ec = e.pivot_table(index="period_start", columns="scenario", values="value")
    assert e["provider"].iloc[0] == "Cornwall Insight" and e["basis"].iloc[0] == "real:FY2025"
    assert str(e["vintage"].iloc[0]) == "2026-07-01" and list(ec.index.map(lambda d: d.year)) == [2026, 2027]
    assert ec.loc[pd.Timestamp("2026-01-01").date(), "central"] == 0.25 * 80 + 0.75 * 100     # 95, not the nominal 999
    assert ec.loc[pd.Timestamp("2027-01-01").date(), "low"] == 0.25 * 90 + 0.75 * 50
    print("[ok] third-party importers: Aurora, Cornwall Insight (databook and Business Energy Cost), Bloomberg, CSV "
          "template; quarterly editions; editions kept once")


def test_synthesis():
    central = pd.DataFrame({"UKPP": [120, 80, 70], "A": [75, 78, 72], "B": [72, 82, 69], "C": [70, 79, 71]},
                           index=[2027, 2028, 2029])
    s = SY.synthesise(central, ["UKPP", "A", "B", "C"], 0.2)
    assert s.loc[2027, "diverges"] and not s.loc[2028, "diverges"] and not s.loc[2029, "diverges"]
    assert abs(s.loc[2027, "synthesis"] - (120 + 75 + 72 + 70) / 4) < 1e-9 and s.loc[2027, "low"] == 70
    assert abs(s.loc[2027, "deviation"] - (120 / 72 - 1)) < 1e-9
    assert "2027" in SY.status(s, 0.2)
    one = SY.synthesise(central[["UKPP", "A"]], ["UKPP", "A"], 0.2)
    assert not one["diverges"].any(), "one other model is not enough to call divergence"
    print("[ok] synthesis: divergence flagged only where UKPP is >20% from the others' median")


def test_real(folder: Path):
    """The real files: known values from the workbooks as read on 3 Dec 2026."""
    wbk = PE.read_workbook(folder / "Combined PESTEL.xlsx")
    chk = PE.check(wbk)
    assert (chk.drop(2031, errors="ignore").abs() < 0.01).all(), chk
    pm = PE.model_as_built(wbk)
    assert abs(pm.loc[2026, "central"] - 75.03) < 0.01, pm.loc[2026]
    tp = folder / "Third Party"
    for p in sorted(tp.iterdir()):
        df = TP.parse_file(p)
        assert df is not None and len(df), p.name
        print(f"     {p.name[:50]:50} {df['provider'].iloc[0]:20} {df['vintage'].iloc[0]} {df['basis'].iloc[0]:12} {len(df)} values")
    print("[ok] real files parse; PESTEL Model 2 matches the workbook except its 2031 slip")


def main():
    test_basis()
    test_synthesis()
    with tempfile.TemporaryDirectory() as t:
        test_pestel(Path(t))
    with tempfile.TemporaryDirectory() as t:
        test_third_party(Path(t))
    if len(sys.argv) > 1:
        test_real(Path(sys.argv[1]))


if __name__ == "__main__":
    main()

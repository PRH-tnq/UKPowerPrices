"""Checks for the DESNZ solar and NESO FES readers, and their use in the forecast (no network).

    python tests/test_feeds.py
"""
from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.fetchers import desnz, fes  # noqa: E402
from ukpp.forecast import pipeline_build as PB  # noqa: E402
from ukpp.lake import Lake  # noqa: E402


def desnz_workbook() -> bytes:
    months = pd.date_range("2010-01-01", "2026-10-01", freq="MS")
    cap = np.linspace(100, 21000, len(months))
    notes = pd.DataFrame({"a": ["Solar PV deployment", "Source: DESNZ"]})
    t = pd.DataFrame({"Month": [m.strftime("%B %Y") for m in months], "0 to 4kW (MW)": cap * 0.3,
                      "Number of installations": np.arange(len(months)) * 1000,
                      "Total cumulative capacity (MW)": cap})
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as xw:
        notes.to_excel(xw, sheet_name="Cover", index=False, header=False)
        pd.DataFrame([["Table 1: monthly"], [None]]).to_excel(xw, sheet_name="Monthly", index=False, header=False)
        t.to_excel(xw, sheet_name="Monthly", index=False, startrow=2)
    return buf.getvalue()


def fes_csv() -> bytes:
    years = list(range(2023, 2051))
    rows = []
    for p, g in (("Holistic Transition", 0.03), ("Electric Engagement", 0.035), ("Counterfactual", 0.008)):
        rows.append({"Data item": "GBFES System Demand: Total", "Unit": "TWh", "Pathway": p, "Fuel": "Electricity",
                     "Peak/Annual/Minimum": "Annual", **{str(y): 290 * (1 + g) ** (y - 2023) for y in years}})
        rows.append({"Data item": "GBFES System Demand: Total", "Unit": "GW", "Pathway": p, "Fuel": "Electricity",
                     "Peak/Annual/Minimum": "Peak", **{str(y): 60.0 for y in years}})
        rows.append({"Data item": "Residential demand", "Unit": "TWh", "Pathway": p, "Fuel": "Electricity",
                     "Peak/Annual/Minimum": "Annual", **{str(y): 100.0 for y in years}})
    return pd.DataFrame(rows).to_csv(index=False).encode()


def main():
    # the published layout: months across, a capacity block (GB / NI / UK, each with a TOTAL) above a count block
    months = pd.date_range("2010-01-01", "2026-10-01", freq="MS")
    hdr = ["CUMULATIVE CAPACITY (MW) [note 1]"] + [m.strftime("%b \n%Y") for m in months]
    gb = np.linspace(5000, 23145, len(months))
    rows = [["Solar photovoltaics deployment by capacity"] + [None] * len(months), hdr,
            ["GB"] + [None] * len(months), ["0 to < 4 kW"] + list(gb * 0.15), ["TOTAL"] + list(gb),
            ["NI"] + [None] * len(months), ["TOTAL"] + list(gb * 0.02), ["UK"] + [None] * len(months),
            ["TOTAL"] + list(gb * 1.02), [None] * (len(months) + 1), ["CUMULATIVE COUNT"] + hdr[1:],
            ["GB"] + [None] * len(months), ["TOTAL"] + list(np.linspace(1e5, 2.15e6, len(months))),
            ["NI"] + [None] * len(months), ["TOTAL"] + list(np.linspace(1e3, 38549, len(months)))]
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, sheet_name="Table_1_by_Capacity", index=False, header=False)
    et = desnz.parse(buf.getvalue())
    assert abs(et.iloc[-1] - 23145) < 1e-6 and len(et) == len(months), et.tail()   # GB capacity, never a count
    s = desnz.parse(desnz_workbook())
    assert len(s) == 202 and abs(s.iloc[-1] - 21000) < 1e-6 and s.index[-1] == pd.Timestamp("2026-10-01"), s.tail()
    t = fes.parse(fes_csv())
    assert set(t["pathway"]) == {"Holistic Transition", "Electric Engagement", "Counterfactual"}
    assert abs(t[(t.pathway == "Counterfactual") & (t.year == 2023)]["twh"].iloc[0] - 290) < 1e-9
    with tempfile.TemporaryDirectory() as td:
        lake = Lake(Path(td) / "lake")
        (lake.root / "fes").mkdir(parents=True)
        t.assign(table="ed1.csv").to_parquet(lake.root / "fes" / "ed1.parquet", index=False)
        months = pd.date_range("2026-12-01", "2036-12-01", freq="MS")
        idx, note = fes.demand_index(lake, months, "median")
        g = 1.03
        assert abs(idx.iloc[-1] - g ** 10) < 0.02, (idx.iloc[-1], note)     # median pathway grows 3% a year
        idx2, _ = fes.demand_index(lake, months, "counterfactual")
        assert idx2.iloc[-1] < idx.iloc[-1]
        # small solar: DESNZ total minus REPD operating, carried forward at its trend
        d = pd.DataFrame({"series_code": "UK.DESNZ.SOLAR.CAP", "obs_date": s.index, "value": s.values})
        from ukpp import registry
        registry.define_series("CAP.OPER.SOLAR.GBR", "Solar operating GB", "capacity", "MW", "DERIVED")
        r = pd.DataFrame({"series_code": "CAP.OPER.SOLAR.GBR", "obs_date": s.index, "value": s.values * 0.6})
        lake.write_daily(pd.concat([d, r]))
        path, note = PB.small_solar_path(lake, months)
        assert note["included"] and abs(note["small_mw_now"] - 8400) < 1 and path.is_monotonic_increasing, note
    # Guardian: pages followed, key sent as a header (never in the URL), backfill start returned for labelling
    from ukpp.news import sources
    from ukpp.news.store import NewsStore

    class FakeHttp:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, headers=None, timeout=60, **k):
            self.calls.append((url, dict(params or {}), dict(headers or {})))
            pg = params["page"]
            res = [{"webPublicationDate": f"2026-0{5 + pg}-1{i}T08:00:00Z", "webTitle": f"Energy story {pg}-{i} about prices",
                    "webUrl": f"https://www.theguardian.com/x/{pg}/{i}", "fields": {"trailText": "<p>Gas <b>up</b></p>"}}
                   for i in range(3)]
            return {"response": {"pages": 2, "results": res}}

    class Cfg:
        def get(self, *a, default=None):
            return "SECRET" if a == ("api_keys", "guardian") else default

    with tempfile.TemporaryDirectory() as td:
        st = NewsStore(Path(td))
        http = FakeHttp()
        n, since = sources.fetch_guardian(http, Cfg(), st)
        assert n == 6 and str(since) == sources.GUARDIAN_FROM, (n, since)
        assert all("api-key" not in p and h.get("api-key") == "SECRET" for _, p, h in http.calls)
        a = st.articles()
        assert (a["origin"] == "guardian").all() and a["description"].iloc[0] == "Gas up"
        n2, _ = sources.fetch_guardian(FakeHttp(), Cfg(), st)
        assert n2 == 0                                      # same stories again: nothing new
    print("[ok] feeds: DESNZ solar workbook, FES demand table and index, small-solar path, Guardian news")


def cmo():
    """World Bank CMO: the Natural gas, Europe forecast from a PDF table, an Excel sheet; reminders by date."""
    from datetime import date

    from ukpp import reminders
    from ukpp.fetchers import worldbank_cmo as W
    from ukpp.outlook.third_party import Store
    with tempfile.TemporaryDirectory() as td:
        inbox = Path(td) / "inbox" / "manual"
        inbox.mkdir(parents=True)
        lake = Lake(Path(td) / "lake")
        # a PDF laid out like Table 1
        try:
            from reportlab.lib.pagesizes import landscape, A4
            from reportlab.pdfgen import canvas
            import pypdf  # noqa: F401
        except ImportError:
            print("[skip] World Bank CMO PDF test (needs reportlab and pypdf)")
            return
        c = canvas.Canvas(str(inbox / "CMO-October-2026-Forecasts.pdf"), pagesize=landscape(A4))
        lines = ["Commodity Markets Outlook | October 2026", "Table 1 Nominal commodity price forecasts",
                 "Price levels    Percent change    Differences in levels",
                 "Commodity Unit 2024 2025 2026f 2027f 2026f 2027f 2026f 2027f",
                 "Natural gas, US $/mmbtu 2.2 3.5 4.0 4.2 14.3 5.0 0.3 0.1",
                 "Natural gas, Europe $/mmbtu 11.0 12.0 18.5 14.0 54.2 -24.3 3.5 2.0",
                 "Liquefied natural gas, Japan $/mmbtu 14.0 13.0 16.0 14.0 23.1 -12.5 2.0 1.0"]
        for i, t in enumerate(lines):
            c.drawString(40, 550 - 18 * i, t)
        c.save()

        class Cfg:
            inbox_dir = Path(td) / "inbox"

            def get(self, *a, default=None):
                return default
        assert W.reminder(lake, date(2026, 12, 4))["due"] == "2026-10-01"
        n = W.import_inbox(lake, Cfg())
        tp = Store(lake.root).read()
        assert n == 2 and dict(zip(pd.to_datetime(tp["period_start"]).dt.year, tp["value"])) == {2026: 18.5, 2027: 14.0}, tp
        assert str(tp["vintage"].iloc[0]) == "2026-10-01"
        assert W.import_inbox(lake, Cfg()) == 0                       # the same file is read once
        assert W.reminder(lake, date(2026, 12, 4)) is None             # October edition loaded
        assert W.reminder(lake, date(2027, 4, 28))["due"] == "2027-04-01"
        rs = reminders.collect(Cfg(), lake, date(2027, 5, 2))
        assert any(r["key"] == "worldbank_cmo" and r["level"] == "action" for r in rs)
        assert any(r["key"] == "api_keys:entsoe" for r in rs)
        rs = reminders.collect(Cfg(), lake, date(2027, 5, 2), synthesis_included=["UKPP"])
        assert any(r["key"] == "synthesis_outside" for r in rs)         # nothing besides UKPP in the synthesis
        rs = reminders.collect(Cfg(), lake, date(2027, 5, 2), synthesis_included=["UKPP", "CI_202610"])
        assert not any(r["key"] == "synthesis_outside" for r in rs)
        # an Excel sheet with the same table
        xl = pd.DataFrame([["Commodity", "Unit", 2025, 2026, "2027f", "2028f", "2027f", "2028f"],
                           ["Natural gas, Europe", "$/mmbtu", 12, 15, 12.5, 11.0, -16.7, -12.0]])
        assert W.parse_sheets({"t": xl}) == {2027: 12.5, 2028: 11.0}
    print("[ok] World Bank CMO: PDF and Excel tables read, edition dated, read once, reminders due each April / October")


def iea():
    """IEA WEO Annex A: curated world items by scenario, history carried into each scenario, read once, reminder."""
    from datetime import date

    from ukpp import reminders
    from ukpp.fetchers import iea_weo as W
    rows = []
    for sc, ys, k in (("Historical", (2010, 2024, 2025), 1.0), ("Stated Policies Scenario", (2035, 2050), 1.1),
                      ("Current Policies Scenario", (2035, 2050), 1.2), ("Net Zero Emissions by 2050 Scenario", (2035, 2050), 0.5)):
        for y in ys:
            rows += [("World Energy Outlook 2026", sc, "Energy", "Natural gas", "Total energy supply", "EJ", "World", y, 150 * k),
                     ("World Energy Outlook 2026", sc, "CO2 combustion", "Natural gas", "Total energy supply", "Mt CO2", "World", y, 7900 * k),
                     ("World Energy Outlook 2026", sc, "Energy", "Total", "Electricity generation", "TWh", "World", y, 32000 * k)]
    df = pd.DataFrame(rows, columns=["PUBLICATION", "SCENARIO", "CATEGORY", "PRODUCT", "FLOW", "UNIT", "REGION", "YEAR", "VALUE"])
    with tempfile.TemporaryDirectory() as td:
        inbox = Path(td) / "inbox" / "manual"
        inbox.mkdir(parents=True)
        df.to_csv(inbox / "WEO2026_AnnexA_Free_Dataset_World.csv", index=False)
        lake = Lake(Path(td) / "lake")

        class Cfg:
            inbox_dir = Path(td) / "inbox"

            def get(self, *a, default=None):
                return default
        assert W.reminder(lake, date(2026, 12, 5)) is None             # nothing loaded yet: no nagging
        n = W.import_inbox(lake, Cfg())
        t = W.read(lake)
        assert n == len(t) == 2 * 3 * 5 and set(t["scenario"]) == {"CPS", "STEPS", "NZE"}, t
        g = t[t["item"] == "TES.GAS"].pivot_table(index="year", columns="scenario", values="value")
        assert g.loc[2025, "NZE"] == 150 and g.loc[2035, "STEPS"] == 165 and g.loc[2050, "CPS"] == 180, g
        assert set(t["unit"]) == {"EJ", "TWh"}, "the CO2 row of the same product must not be mixed in"
        assert W.import_inbox(lake, Cfg()) == 0 and lake.state()["iea_weo_pending"]
        assert W.reminder(lake, date(2026, 12, 5)) is None
        r = W.reminder(lake, date(2027, 11, 20))
        assert r and r["key"] == "iea_weo" and r["due"] == "2027-11-15"
        assert any(x["key"] == "iea_weo" for x in reminders.collect(Cfg(), lake, date(2027, 11, 20)))
    print("[ok] IEA WEO: world items by scenario with history, read once, reminder each November once loaded")


def correlate_due():
    """Correlation scan reminder: never run, up to date, 90+ days old, new series not tested, deliberate exclusions."""
    import json
    from datetime import date

    from ukpp import reminders
    from ukpp.analysis import staleness as S
    from ukpp import registry
    from ukpp.fetchers import elexon  # noqa: F401  (defines UK.POWER.MID.PEAK)
    registry.define_series("TEST.NEW.FEED", "Test new feed", "power_price", "EUR/MWh", "DERIVED")
    with tempfile.TemporaryDirectory() as td:
        lake = Lake(Path(td) / "lake")
        days = pd.date_range("2025-01-01", periods=400, freq="D")
        lake.write_daily(pd.DataFrame({"series_code": "OIL.BRENT", "obs_date": days.date, "value": range(400)}))

        class Cfg:
            reports_dir = Path(td) / "reports"

            def get(self, *a, default=None):
                return default
        assert S.check(Cfg(), lake)["reasons"][0].startswith("no correlation scan"), "never run: due"
        run = Path(td) / "reports" / "analysis" / "r1"
        run.mkdir(parents=True)
        meta = {"kind": "correlation_scan", "status": "ok", "started_at": "2026-12-01 10:00:00",
                "features": ["OIL.BRENT"], "excluded": []}
        (run / "run.json").write_text(json.dumps(meta))
        assert S.check(Cfg(), lake, date(2026, 12, 9)) is None
        assert "91 days old" in S.check(Cfg(), lake, date(2027, 3, 2))["reasons"][0]
        lake.write_daily(pd.DataFrame({"series_code": "TEST.NEW.FEED", "obs_date": days.date, "value": 1.0}))
        lake.write_daily(pd.DataFrame({"series_code": "UK.POWER.MID.PEAK", "obs_date": days.date, "value": 1.0}))
        assert S.check(Cfg(), lake, date(2026, 12, 9))["new"] == ["TEST.NEW.FEED"], "only the new, testable series"
        r = [x for x in reminders.collect(Cfg(), lake, date(2026, 12, 9)) if x["key"] == "correlate"][0]
        assert r["command"] == "python -m ukpp refresh --with-correlate" and r["level"] == "action"
        (run / "run.json").write_text(json.dumps({**meta, "excluded": ["TEST.NEW.FEED"]}))
        assert S.check(Cfg(), lake, date(2026, 12, 9)) is None, "a series the scan left out on purpose is not new"
    print("[ok] Correlation reminder: due when never run, 90+ days old or new series untested, with the command")


if __name__ == "__main__":
    main()
    cmo()
    iea()
    correlate_due()

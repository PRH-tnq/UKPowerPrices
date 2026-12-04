"""Checks for the DUKES reader (ukpp/projects/dukes.py) and rule F of the project merge (no network).

    python tests/test_dukes.py

1. 5.11: fossil stations read with owner, place (British National Grid to WGS84) and year; a station closed since
   2015 is placed from the earlier edition that listed it; renewables are not taken.
2. 5.12 / 5.15 / 5.16: official totals become series (GB gas by connection, CHP, battery capacity).
3. Rule F: GEM units merge into the DUKES station on their site (two stations on one site shared by capacity),
   a refinery next door stays apart, planned units stay apart, a station GEM places 24 km off is found by name.
4. Batteries: the forecast path is lifted to DESNZ's count, the gap fading as REPD catches up.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.lake import Lake  # noqa: E402
from ukpp.projects import dedup as D, dukes  # noqa: E402

HEAD = ["Company Name [note 30]", "Site Name", "Technology", "Type", "CHP", "Primary Fuel", "Secondary Fuel",
        "InstalledCapacity (MW)", "Grid Connection Type", "Country", "Region", "Postcode", "OS Reference",
        "X-Coordinate", "Y-Coordinate", "Year Commissioned", "DESNZ site code"]


def sheet(title, header, rows):
    return pd.DataFrame([[title] + [None] * (len(header) - 1), [None] * len(header), header] + rows)


def workbook(path: Path):
    full = [["SSE", "Keadby", "Fossil Fuel", "CCGT", "No", "Natural Gas", None, 732, "Transmission", "England", "Yorkshire",
             None, None, 483280, 411500, 1996, "GAS-1"],
            ["SSE", "Keadby 2", "Fossil Fuel", "CCGT", "No", "Natural Gas", None, 840, "Transmission", "England", "Yorkshire",
             None, None, 482671, 411480, 2023, "GAS-2"],
            ["SSE", "Kirkwall", "Fossil Fuel", "Single cycle", "No", "Diesel/Gas Oil", None, 16, "Distribution", "Scotland",
             "Scotland", None, None, 344667, 1011000, 1952, "OIL-1"],
            ["Anesco", "Puriton", "Solar", "PV", "No", "Solar", None, 4.6, "LV", "England", "South West", None, None,
             332462, 142273, 2015, "SOL-1"]]
    old = [["Convex", "Corby", "Fossil Fuel", "Single cycle", "No", "Natural Gas", None, 407, "Transmission", "England",
            "East Midlands", None, None, 489300, 289000, 1993]]
    chg = [[2023, "Keadby 2", "CCGT", "Opened", 0, 840, None], [2025, "Corby", "CCGT", "Mothballed", 407, 0, "Sept 2025"]]
    summ = pd.DataFrame([["Table 5.11.A  Grouped summary of installed capacity by fuel, MW [note 9]", None, None],
                         ["Generator Type", "Fuel", "Installed Capacity\n(MW)"],
                         ["Major power producer", "Natural Gas", 33676], ["Other Generators [note 10]", "Natural Gas", 2891.6]])
    cover = pd.DataFrame([["Power stations in the United Kingdom"], ["x"], ["Publication dates "],
                          ["These data were published on Thursday 30th July 2026\nThe next publication date is Thursday 29th July 2027"],
                          ["Data period"], ["This spreadsheet contains annual data including new data as at May 2026."]])
    with pd.ExcelWriter(path) as xw:
        cover.to_excel(xw, sheet_name="Cover Sheet", index=False, header=False)
        summ.to_excel(xw, sheet_name="5.11 Summary", index=False, header=False)
        sheet("Table 5.11 List of major power producers", HEAD, full).to_excel(xw, sheet_name="5.11 Full list", index=False, header=False)
        sheet("Table 5.11 changes", ["Year of opening/closure, capacity change or conversion", "Site", "Fuel", "Status",
                                     "Previous Capacity (MW)", "New Capacity (MW)", "Notes"], chg).to_excel(
            xw, sheet_name="Changed and converted stations", index=False, header=False)
        sheet("Table 5.11 (2025)", HEAD[:-1], old).to_excel(xw, sheet_name="DUKES 2025", index=False, header=False)


def tables(path: Path):
    t512 = pd.DataFrame([["Table 5.12.A  Electricity network of Great Britain, MW", None, None, None],
                         ["Network type", "Generator type", 2024, 2025],
                         ["Transmission", "CCGT gas", 28803, 28817], ["Transmission", "Wind (offshore)", 15529.4, 16039.4],
                         ["Distribution", "CCGT gas", 2411.1, 2411.1],
                         ["Table 5.12.B  Electricity network of Northern Ireland, MW", None, None, None],
                         ["Network type", "Generator type", 2024, 2025], ["Transmission", "CCGT gas", 1005, 1005]])
    t515 = pd.DataFrame([["Table 5.15.B CHP capacity, MW", None, None, None], ["Generator type", "Measure", 2024, 2025],
                         ["Other generators", "'Good Quality' CHP capacity included in Chapter 7", 4091.3, 4035.2],
                         ["Other generators", "Total autogenerator thermal capacity", 8004.0, 8004.0]])
    t516 = pd.DataFrame([["Table 5.16.C Power capacity of energy storage facilities [note 1], MW", None, None],
                         ["Storage type", 2024, 2025], ["Pumped storage", 2744, 2744],
                         ["Battery storage - grid scale [note 2]", 5209.9, 7511.6], ["Total", 7953.9, 10255.6]])
    with pd.ExcelWriter(path) as xw:
        pd.DataFrame([["x"]]).to_excel(xw, sheet_name="Cover Sheet", index=False, header=False)
        t512.to_excel(xw, sheet_name="5.12", index=False, header=False)
        t515.to_excel(xw, sheet_name="5.15", index=False, header=False)
        t516.to_excel(xw, sheet_name="5.16", index=False, header=False)


def main():
    with tempfile.TemporaryDirectory() as td:
        inbox = Path(td) / "inbox" / "manual"
        inbox.mkdir(parents=True)
        workbook(inbox / "DUKES_5.11.xlsx")
        tables(inbox / "DUKES_5.12.xlsx")
        lake = Lake(Path(td) / "lake")

        class Cfg:
            inbox_dir = Path(td) / "inbox"
        assert dukes.import_inbox(lake, Cfg()) > 0
        assert dukes.import_inbox(lake, Cfg()) == 0                      # each file read once
        p, m, a = lake.read_projects()
        p = p.set_index("name")
        assert set(p.index) == {"Keadby", "Keadby 2", "Kirkwall", "Corby"}, p.index   # no solar
        assert p.at["Kirkwall", "technology"] == "oil_power" and p.at["Keadby", "sub_technology"] == "combined cycle"
        assert p.at["Corby", "status"] == "mothballed" and float(p.at["Corby", "capacity_mw"]) == 407
        lat, lon = float(p.at["Keadby", "latitude"]), float(p.at["Keadby", "longitude"])
        assert abs(lat - 53.598) < 0.01 and abs(lon + 0.743) < 0.01, (lat, lon)
        dec = m[(m["milestone"] == "decommissioned")]
        assert len(dec) == 1 and str(dec["event_date"].iloc[0])[:4] == "2025"
        s = lake.read_daily()
        v = dict(zip(s["series_code"] + "@" + pd.to_datetime(s["obs_date"]).dt.strftime("%Y"), s["value"]))
        assert v["UK.DUKES.CAP.MPP.GAS@2026"] == 33676 and v["UK.DUKES.CAP512.GB.TRANS.GAS_CCGT@2025"] == 28817
        assert v["UK.DUKES.CAP512.NI.TRANS.GAS_CCGT@2025"] == 1005 and v["UK.DUKES.CHP.OTHER.CHP_GQ@2025"] == 4035.2
        assert v["UK.DUKES.STORAGE.BATTERY.CAP@2025"] == 7511.6 and v["UK.DUKES.STORAGE.PUMPED.CAP@2024"] == 2744
        assert lake.state()["dukes_edition"] == "2026-07-30"
        assert dukes.reminder(lake, pd.Timestamp("2026-12-04").date()) is None
        assert dukes.reminder(lake, pd.Timestamp("2027-08-02").date())["due"] == "2027-07-31"
        # the forecast's battery path: lifted by the gap at the end of 2025, fading over 18 months
        from ukpp.forecast import pipeline_build as PB
        months = pd.date_range("2026-01-01", periods=24, freq="MS")
        bp = pd.DataFrame({"id": [1, 2], "technology": "battery", "status": "operating", "mw": [3000.0, 2000.0]})
        bm = pd.DataFrame({"project_id": [1, 2], "milestone": "commissioned", "is_estimate": 0,
                           "d": pd.to_datetime(["2024-05-01", "2025-06-01"])})
        path, note = PB.battery_calibration(lake, months, pd.Series(5000.0, index=months), bp, bm)
        assert note["gap_mw"] == 2512 and abs(path.iloc[0] - (5000 + 2511.6 * (1 - 1 / 18))) < 1 and path.iloc[-1] == 5000, note
    print("[ok] DUKES: 5.11 stations and closures placed, 5.12/5.15/5.16 totals as series, read once, July reminder, "
          "battery path calibrated")


def rule_f():
    cols = ["id", "name", "phase_name", "technology", "sub_technology", "status", "country_iso3", "capacity_mw",
            "latitude", "longitude", "_src", "source_record_id"]
    rows = [(1, "Keadby", "", "gas_power", "combined cycle", "operating", "GBR", 732, 53.5950, -0.7432, "DUKES", "K1"),
            (2, "Keadby 2", "", "gas_power", "combined cycle", "operating", "GBR", 840, 53.5949, -0.7524, "DUKES", "K2"),
            (3, "Keadby power station", "Unit 1", "gas_power", "combined cycle", "operating", "GBR", 735, 53.598, -0.75, "GEM_GOGPT", "g3"),
            (4, "Keadby power station", "Unit 2", "gas_power", "combined cycle", "operating", "GBR", 893, 53.598, -0.75, "GEM_GOGPT", "g4"),
            (5, "Keadby power station", "Unit 3", "gas_power", "combined cycle", "permitted", "GBR", 910, 53.598, -0.75, "GEM_GOGPT", "g5"),
            (6, "Hythe", "", "gas_power", "single cycle", "operating", "GBR", 53, 50.84, -1.40, "DUKES", "H"),
            (7, "Hythe power station", "1", "gas_power", "gas turbine", "operating", "GBR", 53, 50.845, -1.40, "GEM_GOGPT", "g7"),
            (8, "Fawley Refinery power station", "1", "gas_power", "gas turbine", "operating", "GBR", 125, 50.83, -1.39, "GEM_GOGPT", "g8"),
            (9, "Corby", "", "gas_power", "single cycle", "mothballed", "GBR", 407, 52.29, -0.70, "DUKES", "C"),
            (10, "Corby power station", "1-1", "gas_power", "gas turbine", "operating", "GBR", 350, 52.49, -0.45, "GEM_GOGPT", "g10"),
            (11, "EP SHB LTD", "", "gas_power", "combined cycle", "operating", "GBR", 1400, 53.60, -0.14, "DUKES", "S"),
            (12, "South Humber Bank power station", "1", "gas_power", "combined cycle", "operating", "GBR", 810, 53.605, -0.14, "GEM_GOGPT", "g12"),
            (13, "South Humber Bank power station", "2", "gas_power", "combined cycle", "operating", "GBR", 580, 53.605, -0.14, "GEM_GOGPT", "g13")]
    mp = D.find_duplicates(pd.DataFrame(rows, columns=cols))
    to = dict(zip(mp["dup_id"], mp["keep_id"]))
    assert to.get(3) == 1 and to.get(4) == 2, "Keadby's units shared between Keadby and Keadby 2 by capacity"
    assert 5 not in to and 8 not in to, "planned unit and the refinery next door stay apart"
    assert to.get(7) == 6 and to.get(10) == 9, "Hythe; Corby found by name though GEM places it 24 km away"
    assert to.get(12) == 11 and to.get(13) == 11, "EP SHB = South Humber Bank, by site"
    assert not {1, 2, 6, 9, 11} & set(to), "DUKES stations are kept"
    print("[ok] rule F: GEM units merged into DUKES stations by site, name and capacity")


if __name__ == "__main__":
    main()
    rule_f()

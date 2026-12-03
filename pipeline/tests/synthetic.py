"""Synthetic world for end-to-end testing without network access.

Planted relationships (so the correlation engine can be validated):
  * GB power price  = 2.0 x gas cost (previous day) x (1 - 0.45 x wind index)
                      + 1.2 x heating degree days + intraday shape + noise
  * DECOY.RW        = an independent random walk. In levels it will often look
                      "correlated" with power (both trend); in diff/anom it must not.
The mock HTTP layer answers the same URLs/params the real fetchers use and
returns payloads in the real APIs' shapes.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

RNG = np.random.default_rng(42)
START, END = pd.Timestamp("1995-01-01"), pd.Timestamp(date.today() - timedelta(days=1))
DAYS = pd.date_range(START, END, freq="D")
N = len(DAYS)


def _ar1(n, phi, sd, rng):
    x = np.zeros(n)
    e = rng.normal(0, sd, n)
    for i in range(1, n):
        x[i] = phi * x[i - 1] + e[i]
    return x


doy = DAYS.dayofyear.values
temp = 10.5 - 6.5 * np.cos(2 * np.pi * (doy - 20) / 365.25) + _ar1(N, 0.75, 1.6, RNG)
hdd = np.clip(15.5 - temp, 0, None)
wind = np.clip(0.38 + 0.12 * np.cos(2 * np.pi * (doy - 15) / 365.25) + _ar1(N, 0.6, 0.12, RNG), 0.02, 0.98)
log_gas = np.log(30) + np.cumsum(RNG.normal(0, 0.018, N))                      # p/therm random walk
crisis = (DAYS >= "2021-07-01") & (DAYS <= "2022-12-31")
gas_ptherm = np.exp(log_gas) * np.where(crisis, 3.5, 1.0)
gas_ptherm = np.clip(gas_ptherm, 10, 600)
gas_gbpmwh = gas_ptherm / 100 / 0.0293071
brent = np.clip(np.exp(np.log(20) + np.cumsum(RNG.normal(0.0002, 0.02, N))), 9, 160)
gbpusd = np.clip(1.6 + np.cumsum(RNG.normal(0, 0.004, N)), 1.05, 2.1)
usdeur = np.clip(1.15 + np.cumsum(RNG.normal(0, 0.004, N)), 0.85, 1.6)
decoy = 50 + np.cumsum(RNG.normal(0, 1.0, N))
gas_lag = np.roll(gas_gbpmwh, 1); gas_lag[0] = gas_gbpmwh[0]
power_daily = 2.0 * gas_lag * (1 - 0.45 * wind) + 1.2 * hdd + RNG.normal(0, 3.0, N)
WORLD = pd.DataFrame({"temp": temp, "hdd": hdd, "wind": wind, "gas_ptherm": gas_ptherm, "brent": brent,
                      "gbpusd": gbpusd, "usdeur": usdeur, "decoy": decoy, "power": power_daily}, index=DAYS)
SHAPE = np.array([0.85] * 12 + [0.95] * 2 + [1.1] * 10 + [1.15] * 10 + [1.25] * 6 + [1.0] * 8)  # 48 SPs


def hh_prices(d: pd.Timestamp) -> np.ndarray:
    base = WORLD.at[d, "power"]
    rng = np.random.default_rng(int(d.strftime("%Y%m%d")))
    p = base * SHAPE + rng.normal(0, 4, 48)
    if WORLD.at[d, "wind"] > 0.8 and d.year >= 2016:
        p[:10] -= 60               # occasional negative overnight prices
    return p


class SynthHttp:
    """Drop-in replacement for ukpp.http.Http."""

    def __init__(self):
        self.calls = 0

    def get(self, url, params=None, cache=False, timeout=60, as_json=True, headers=None):
        self.calls += 1
        params = params or {}
        if "fredgraph.csv" in url:
            return self._fred(params)
        if "api.eia.gov" in url:
            return self._eia(url, params)
        if "data-api.ecb.europa.eu" in url:
            return self._ecb(url, params)
        if url.startswith("https://www.worldbank.org/"):
            return (b'<html><a href="https://thedocs.worldbank.org/en/doc/abc-0050012026/related/'
                    b'CMO-Historical-Data-Monthly.xlsx">Monthly prices</a></html>')
        if url.endswith("CMO-Historical-Data-Monthly.xlsx"):
            return self._pink()
        if "market-index" in url:
            return self._mid(params)
        if "system-prices" in url:
            return self._sysprices(url)
        if "FUELHH" in url:
            return self._fuelhh(params)
        if "demand/outturn" in url:
            return self._demand(params)
        if url.endswith("/temperature"):
            return self._temp(params)
        if "archive-api.open-meteo" in url:
            return self._meteo(params)
        if "ons.gov.uk" in url and "d7bt" in url:
            # ONS CPI: 2.5% a year from 100 in Jan 2015, to last month
            months, v, d = [], 100.0, pd.Timestamp("2015-01-01")
            while d < pd.Timestamp.today().normalize() - pd.DateOffset(months=1):
                months.append({"date": f"{d.year} {d.strftime('%b').upper()}", "value": f"{v:.1f}"})
                v *= 1.025 ** (1 / 12)
                d += pd.DateOffset(months=1)
            return {"years": [], "quarters": [], "months": months}
        raise RuntimeError(f"SynthHttp: unmocked {url}")

    def post_json(self, url, body, timeout=120, headers=None):
        # National Gas is not part of the synthetic world (tests/test_sources.py covers it offline)
        raise RuntimeError(f"SynthHttp: unmocked POST {url}")

    def get_once(self, url, params=None, timeout=20, as_json=True):
        if getattr(self, "fred_hangs", False) and "fredgraph" in url:
            raise TimeoutError("read timed out")
        return self.get(url, params=params, as_json=as_json)

    # -- EIA v2 (JSON, paged, values as strings, "NA" for gaps)
    def _eia(self, url, p):
        if p.get("api_key") in (None, "", "TEST-BAD"):
            raise RuntimeError("403 Forbidden")
        col = {"RBRTE": "brent", "RWTC": "brent", "RNGWHHD": "gas_ptherm"}.get(p["facets[series][]"], "brent")
        s = WORLD.loc[p.get("start", "1995-01-01"):, col]
        s = s[s.index.dayofweek < 5]
        rows = [{"period": d.strftime("%Y-%m-%d"), "series": p["facets[series][]"], "value": f"{v:.2f}",
                 "units": "$/BBL"} for d, v in s.items()]
        for r in rows[::97]:
            r["value"] = "NA"
        off, ln = int(p.get("offset", 0)), int(p.get("length", 5000))
        return {"response": {"total": str(len(rows)), "data": rows[off:off + ln]}}

    # -- ECB (csvdata)
    def _ecb(self, url, p):
        cur = url.split("/D.")[1].split(".")[0]
        s = WORLD.loc[max(p.get("startPeriod", "1999-01-04"), "1999-01-04"):]
        s = s[s.index.dayofweek < 5]
        val = s["usdeur"] if cur == "USD" else s["usdeur"] / s["gbpusd"]
        out = pd.DataFrame({"KEY": f"EXR.D.{cur}.EUR.SP00.A", "FREQ": "D", "CURRENCY": cur, "CURRENCY_DENOM": "EUR",
                            "EXR_TYPE": "SP00", "EXR_SUFFIX": "A", "TIME_PERIOD": s.index.strftime("%Y-%m-%d"),
                            "OBS_VALUE": val.round(5).values, "OBS_STATUS": "A"})
        return out.to_csv(index=False).encode()

    # -- World Bank Pink Sheet workbook (header rows, then 1960M01-style periods)
    def _pink(self):
        m = WORLD.resample("MS").mean()
        head = [["World Bank Commodity Price Data (The Pink Sheet)", None, None, None, None, None, None],
                ["Monthly prices in nominal US dollars", None, None, None, None, None, None],
                [None] * 7,
                [None, "Crude oil, Brent", "Coal, Australian", "Coal, South African **", "Natural gas, US",
                 "Natural gas, Europe", "Liquefied natural gas, Japan"],
                [None, "($/bbl)", "($/mt)", "($/mt)", "($/mmbtu)", "($/mmbtu)", "($/mmbtu)"]]
        body = [[d.strftime("%YM%m"), round(r.brent, 2), round(r.brent * 1.3, 2), "…" if i % 50 == 0 else round(r.brent, 2),
                 round(r.gas_ptherm / 10, 2), round(r.gas_ptherm / 8, 2), round(r.gas_ptherm / 7, 2)]
                for i, (d, r) in enumerate(m.iterrows())]
        buf = io.BytesIO()
        with pd.ExcelWriter(buf) as xw:
            pd.DataFrame([["Description sheet"]]).to_excel(xw, sheet_name="AFOSHEET", index=False, header=False)
            pd.DataFrame(head + body).to_excel(xw, sheet_name="Monthly Prices", index=False, header=False)
        return buf.getvalue()

    # -- FRED
    def _fred(self, p):
        col = {"DCOILBRENTEU": "brent", "DCOILWTICO": "brent", "DHHNGSP": "gas_ptherm", "DEXUSUK": "gbpusd",
               "DEXUSEU": "usdeur", "PNGASEUUSDM": "gas_ptherm", "PNGASJPUSDM": "gas_ptherm",
               "PCOALAUUSDM": "brent"}[p["id"]]
        s = WORLD.loc[p.get("cosd", "1995-01-01"):, col]
        if p["id"].endswith("M"):
            s = s.resample("MS").mean()
        s = s[s.index.dayofweek < 5] if not p["id"].endswith("M") else s
        out = pd.DataFrame({"observation_date": s.index.strftime("%Y-%m-%d"), p["id"]: s.round(4).values})
        out[p["id"]] = out[p["id"]].astype(object)
        out.iloc[::50, 1] = "."                                  # FRED missing marker
        return out.to_csv(index=False).encode()

    # -- Elexon MID
    def _mid(self, p):
        a = pd.Timestamp(p["from"][:10]); b = pd.Timestamp(p["to"][:10]) - pd.Timedelta(days=1)
        rows = []
        for d in pd.date_range(a, b, freq="D"):
            if d not in WORLD.index or d < pd.Timestamp("2001-03-27"):
                continue
            prices = hh_prices(d)
            for sp in range(1, 49):
                st = (d + pd.Timedelta(minutes=30 * (sp - 1))).strftime("%Y-%m-%dT%H:%M:%SZ")
                rows.append({"startTime": st, "dataProvider": "APXMIDP", "settlementDate": d.strftime("%Y-%m-%d"),
                             "settlementPeriod": sp, "price": round(float(prices[sp - 1]), 2), "volume": 800.0})
                rows.append({"startTime": st, "dataProvider": "N2EXMIDP", "settlementDate": d.strftime("%Y-%m-%d"),
                             "settlementPeriod": sp, "price": 0.0, "volume": 0.0})
        return {"metadata": {}, "data": rows}

    def _sysprices(self, url):
        d = pd.Timestamp(url.rstrip("/").split("/")[-1])
        if d not in WORLD.index:
            return {"data": []}
        pr = hh_prices(d)
        return {"data": [{"settlementPeriod": i + 1, "systemSellPrice": float(pr[i] * 1.05),
                          "systemBuyPrice": float(pr[i] * 1.05)} for i in range(48)]}

    def _fuelhh(self, p):
        a, b = pd.Timestamp(p["settlementDateFrom"]), pd.Timestamp(p["settlementDateTo"])
        rows = []
        for d in pd.date_range(a, b, freq="D"):
            if d not in WORLD.index:
                continue
            w = WORLD.at[d, "wind"]
            for sp in range(1, 49):
                for fuel, mw in (("WIND", 4000 + 14000 * w * min(1, (d.year - 2005) / 18)), ("NUCLEAR", 6000),
                                 ("CCGT", max(2000, 18000 - 12000 * w)), ("INTFR", 1500), ("COAL", max(0, 8000 - 400 * (d.year - 2008)))):
                    rows.append({"settlementDate": d.strftime("%Y-%m-%d"), "settlementPeriod": sp, "fuelType": fuel,
                                 "generation": round(mw, 1)})
        return rows

    def _demand(self, p):
        a, b = pd.Timestamp(p["settlementDateFrom"]), pd.Timestamp(p["settlementDateTo"])
        rows = []
        for d in pd.date_range(a, b, freq="D"):
            if d in WORLD.index:
                for sp in range(1, 49, 6):
                    rows.append({"settlementDate": d.strftime("%Y-%m-%d"), "settlementPeriod": sp,
                                 "initialDemandOutturn": 30000 + 900 * WORLD.at[d, "hdd"]})
        return {"data": rows}

    def _temp(self, p):
        s = WORLD.loc[p["from"]:p["to"], "temp"]
        return {"data": [{"measurementDate": d.strftime("%Y-%m-%d"), "temperature": round(v, 2)} for d, v in s.items()]}

    def _meteo(self, p):
        var = p["hourly"]
        hours = pd.date_range(p["start_date"], pd.Timestamp(p["end_date"]) + pd.Timedelta(hours=23), freq="h")
        daily = WORLD.reindex(hours.normalize())
        hour = hours.hour.values
        if var == "temperature_2m":
            v = daily["temp"].values + 3 * np.sin(2 * np.pi * (hour - 9) / 24)
        elif var == "wind_speed_100m":
            v = (daily["wind"].values ** (1 / 3)) * 13 + np.random.default_rng(len(hours)).normal(0, 0.5, len(hours))
        else:
            v = np.clip(400 * np.sin(np.pi * (hour - 6) / 12), 0, None) * (0.6 + 0.4 * np.cos(2 * np.pi * (hours.dayofyear.values - 172) / 365))
        return {"hourly": {"time": hours.strftime("%Y-%m-%dT%H:%M").tolist(), var: np.round(v, 2).tolist()}}


# ---------------------------------------------------------------- inbox files
def write_inbox(inbox):
    from pathlib import Path
    inbox = Path(inbox)
    rng = np.random.default_rng(7)
    # manual daily series: SAP (p/therm) and a decoy random walk
    (inbox / "manual").mkdir(parents=True, exist_ok=True)
    sap = WORLD.loc["2001-01-01":, "gas_ptherm"]
    pd.DataFrame({"Date": sap.index.strftime("%d/%m/%Y"), "SAP": sap.round(3).values}).to_csv(
        inbox / "manual" / "sap_history.csv", index=False)
    pd.DataFrame({"Date": WORLD.index.strftime("%Y-%m-%d"), "Price": WORLD["decoy"].round(3).values}).to_csv(
        inbox / "manual" / "decoy_rw.csv", index=False)
    eua = WORLD.loc["2008-01-01":].index
    pd.DataFrame({"Date": eua.strftime("%Y-%m-%d"),
                  "Price": np.clip(np.linspace(15, 80, len(eua)) + rng.normal(0, 2, len(eua)), 1, None).round(2)}).to_csv(
        inbox / "manual" / "eua_history.csv", index=False)
    pd.DataFrame({"effective_from": ["2019-01-01", "2022-04-01", "2022-10-01", "2023-07-01", "2024-04-01", "2025-01-01"],
                  "elec_unit_p_kwh": [17.2, 28.3, 34.0, 30.1, 24.5, 24.9]}).to_csv(
        inbox / "manual" / "ofgem_cap_history.csv", index=False)

    # REPD with real column headers
    (inbox / "repd").mkdir(parents=True, exist_ok=True)
    techs = ["Solar Photovoltaics", "Wind Onshore", "Wind Offshore", "Battery", "Biomass (dedicated)",
             "Small Hydro", "Pumped Storage Hydroelectricity"]
    statuses = ["Operational", "Under Construction", "Awaiting Construction", "Application Submitted",
                "Planning Permission Refused", "Abandoned"]
    rows = []
    for i in range(1500):
        tech = techs[i % len(techs)]
        stt = statuses[rng.integers(0, len(statuses))]
        sub = pd.Timestamp("2000-01-01") + pd.Timedelta(days=int(rng.integers(0, 9000)))
        grant = sub + pd.Timedelta(days=int(rng.integers(90, 700)))
        cons = grant + pd.Timedelta(days=int(rng.integers(60, 900)))
        op = cons + pd.Timedelta(days=int(rng.integers(120, 1100)))
        f = lambda t: t.strftime("%d/%m/%Y") if t <= pd.Timestamp(date.today()) else ""
        cap = float(rng.choice([5, 20, 49.9, 100, 350, 1200])) * (3 if tech == "Wind Offshore" else 1)
        rows.append({
            "Ref ID": 1000 + i, "Record Last Updated (dd/mm/yyyy)": "01/07/2026", "Operator (or Applicant)": f"Dev {i % 40}",
            "Site Name": f"{tech.split()[0]} Site {i}", "Technology Type": tech, "Storage Type": "", "Installed Capacity (MWelec)": cap,
            "CfD Allocation Round": "AR4" if i % 9 == 0 else "", "RO Banding (ROC/MWh)": "1.8" if i % 7 == 0 else "",
            "FiT Tariff (p/kWh)": "", "No. of Turbines": 20 if "Wind" in tech else "", "Turbine Capacity": 6 if "Wind" in tech else "",
            "Development Status": stt, "Development Status (short)": stt, "Address": "Somewhere", "County": "Shire",
            "Region": "Scotland" if i % 3 == 0 else "South West", "Country": "Scotland" if i % 3 == 0 else "England",
            "X-coordinate": 300000 + i * 20, "Y-coordinate": 400000 + i * 30, "Planning Authority": "Council",
            "Planning Application Submitted": f(sub),
            "Planning Permission Granted": f(grant) if stt not in ("Application Submitted", "Planning Permission Refused") else "",
            "Planning Permission Refused": f(grant) if stt == "Planning Permission Refused" else "",
            "Under Construction": f(cons) if stt in ("Operational", "Under Construction") else "",
            "Operational": f(op) if stt == "Operational" else ""})
    pd.DataFrame(rows).to_csv(inbox / "repd" / "repd-q2-jul-2026.csv", index=False, encoding="cp1252")

    # GEM solar + wind + extraction (column names as in recent releases)
    (inbox / "gem").mkdir(parents=True, exist_ok=True)
    countries = [("China", "Asia", "Eastern Asia"), ("India", "Asia", "Southern Asia"), ("Germany", "Europe", "Western Europe"),
                 ("United Kingdom", "Europe", "Northern Europe"), ("United States", "Americas", "Northern America"),
                 ("Brazil", "Americas", "Latin America and the Caribbean"), ("Australia", "Oceania", "Australia and New Zealand"),
                 ("Norway", "Europe", "Northern Europe"), ("Saudi Arabia", "Asia", "Western Asia")]
    for kind in ("Solar", "Wind"):
        recs = []
        for i in range(3000):
            c = countries[i % len(countries)]
            stt = ["operating", "operating", "construction", "pre-construction", "announced", "shelved", "cancelled", "retired"][rng.integers(0, 8)]
            sy = int(rng.integers(1996, 2031))
            recs.append({"Date Last Researched": "2026-06", "Country/Area": c[0], "Project Name": f"{kind} Farm {i}",
                         "Phase Name": f"Phase {i % 3 + 1}", "Capacity (MW)": float(rng.choice([10, 50, 120, 300, 800])),
                         "Installation Type": ("Offshore hard mount" if (kind == "Wind" and i % 5 == 0) else "Onshore") if kind == "Wind" else None,
                         "Technology Type": "PV" if kind == "Solar" else None,
                         "Status": stt, "Start year": sy if stt not in ("announced",) else None,
                         "Retired year": sy + 20 if stt == "retired" else None, "Operator": f"Op {i % 50}",
                         "Owner": f"Owner {i % 70}", "Latitude": 30 + rng.random() * 20, "Longitude": rng.random() * 100,
                         "Region": c[1], "Subregion": c[2], "State/Province": "X", "GEM phase ID": f"G{kind[0]}P{i:06d}",
                         "Wiki URL": f"https://www.gem.wiki/{kind}_{i}", "Hub height (m)": 120 if kind == "Wind" else None})
        df = pd.DataFrame(recs)
        with pd.ExcelWriter(inbox / "gem" / f"Global-{kind}-Power-Tracker-June-2026.xlsx") as xw:
            pd.DataFrame({"About": ["Global Energy Monitor test file"]}).to_excel(xw, sheet_name="About", index=False)
            df.to_excel(xw, sheet_name="Data", index=False)
    # extraction tracker: main + production & reserves
    main, pr = [], []
    for i in range(600):
        c = countries[i % len(countries)]
        disc = int(rng.integers(1960, 2020)); fid = disc + int(rng.integers(2, 10)); ps = fid + int(rng.integers(2, 6))
        uid = f"OG{i:07d}"
        main.append({"Unit ID": uid, "Unit Name": f"Field {i}", "Fuel type": ["oil", "gas", "oil and gas"][i % 3],
                     "Unit type": "field", "Country/Area": c[0], "Subnational unit (province, state)": "Y",
                     "Status": "operating" if ps < 2026 else "in development", "Discovery year": disc,
                     "FID Year": fid if fid < 2026 else None, "Production start year": ps if ps < 2027 else None,
                     "Operator": f"Major {i % 8}", "Owner(s)": f"Major {i % 8} (100%)", "Latitude": 40, "Longitude": 3,
                     "Location (onshore/offshore)": "offshore" if i % 2 else "onshore"})
        pr.append({"Unit ID": uid, "Production/reserves": "reserves", "Fuel description": "crude oil",
                   "Quantity (converted)": float(rng.integers(50, 2000)), "Units (converted)": "million bbl", "Data year": 2023})
        pr.append({"Unit ID": uid, "Production/reserves": "reserves", "Fuel description": "natural gas",
                   "Quantity (converted)": float(rng.integers(1000, 90000)), "Units (converted)": "million m³", "Data year": 2023})
    # real GOGET layout: field-level main + field-level reserves (classification, fuel description)
    for r in main:
        r["Onshore/Offshore"] = r.pop("Location (onshore/offshore)")
    resv = []
    for r in pr:
        cls = "remaining reserves"
        resv.append({"Unit ID": r["Unit ID"], "Unit Name": "x", "Country/Area": "x",
                     "Fuel description": "oil" if r["Fuel description"] == "crude oil" else "gas",
                     "Reserves classification": cls, "Quantity": r["Quantity (converted)"],
                     "Units": r["Units (converted)"], "Quantity (converted)": r["Quantity (converted)"],
                     "Units (converted)": r["Units (converted)"], "Data Year": r["Data year"]})
        # an in-place volume that must be ignored
        resv.append(dict(resv[-1], **{"Reserves classification": "original oil in place",
                                      "Quantity (converted)": r["Quantity (converted)"] * 10}))
    with pd.ExcelWriter(inbox / "gem" / "Global-Oil-and-Gas-Extraction-Tracker-March-2026.xlsx") as xw:
        pd.DataFrame({"About": ["test"]}).to_excel(xw, sheet_name="About", index=False)
        pd.DataFrame(main).to_excel(xw, sheet_name="Field-level main data", index=False)
        pd.DataFrame(resv).to_excel(xw, sheet_name="Field-level reserves data", index=False)
        pd.DataFrame(main).to_excel(xw, sheet_name="Project-level main data", index=False)   # must be ignored
    # a non-project GEM file that must be skipped without being opened
    (inbox / "gem" / "GEM LNG Carrier Tracker - June 2026 release.xlsx").write_bytes(b"not really excel")

    # reserves CSV
    (inbox / "reserves").mkdir(parents=True, exist_ok=True)
    rr = []
    for y in range(1995, 2021):
        for c, o, g in (("Norway", 9, 2), ("United Kingdom", 4, 0.8), ("Saudi Arabia", 260, 7), ("United States", 30, 9)):
            rr.append({"country": c, "year": y, "oil_bn_bbl": round(o * (1 + 0.01 * (y - 1995)) * (0.7 if c == "United Kingdom" and y > 2010 else 1), 2),
                       "gas_tcm": round(g, 2), "source": "SYNTH"})
    pd.DataFrame(rr).to_csv(inbox / "reserves" / "proved_reserves.csv", index=False)

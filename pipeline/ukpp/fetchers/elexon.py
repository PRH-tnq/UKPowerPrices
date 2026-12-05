"""GB electricity market data from the Elexon Insights Solution API (free, no key).

* Market Index Data (MID): half-hourly wholesale price + volume -> UK power targets
* System prices: imbalance SSP/SBP per settlement period
* FUELHH: half-hourly transmission generation by fuel type
* Demand outturn (INDO) and temperature (TEMP)

Endpoints marked "candidates" below are tried in order and the first that
returns data is remembered in the lake state. Run `ukpp probe` once on your PC
to validate them; the probe prints exactly which form worked.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log

BASE = "https://data.elexon.co.uk/bmrs/api/v1"
CHUNK_DAYS = 7

registry.define_series("UK.POWER.MID.HH", "GB power — half-hourly market index price", "power_price_hh",
                       "GBP/MWh", "ELEXON", native_freq="HH", region_code="GBR")

# ------------------------------------------------------------------ helpers

# Elexon FUELHH fuel types; interconnectors are imports into GB (exports are not in this dataset)
FUEL_LABEL = {
    "CCGT": "gas (CCGT)", "OCGT": "gas (OCGT)", "NUCLEAR": "nuclear", "COAL": "coal", "OIL": "oil",
    "WIND": "wind (transmission-connected)", "PS": "pumped storage", "NPSHYD": "hydro (non-pumped)", "BIOMASS": "biomass",
    "OTHER": "other",
    "INTFR": "imports, IFA (France)", "INTIFA2": "imports, IFA2 (France)", "INTELEC": "imports, ElecLink (France)",
    "INTNED": "imports, BritNed (Netherlands)", "INTNEM": "imports, Nemo Link (Belgium)",
    "INTNSL": "imports, North Sea Link (Norway)", "INTVKL": "imports, Viking Link (Denmark)",
    "INTIRL": "imports, Moyle (Northern Ireland)", "INTEW": "imports, East–West (Ireland)",
    "INTGRNL": "imports, Greenlink (Ireland)",
}

def _daterange_chunks(start: date, end: date, days: int):
    d = start
    while d <= end:
        e = min(end, d + timedelta(days=days - 1))
        yield d, e
        d = e + timedelta(days=1)


def _data(payload):
    if isinstance(payload, dict):
        return payload.get("data", [])
    return payload or []


def _try(http, lake, key: str, candidates, start: date, end: date):
    """Call the first working endpoint form. Each candidate is (path, params_fn)."""
    st = lake.state()
    order = list(range(len(candidates)))
    known = st.get("watermarks", {}).get(f"endpoint:{key}")
    if known is not None and int(known) < len(candidates):
        order.remove(int(known))
        order.insert(0, int(known))
    last_err = None
    for i in order:
        path, params_fn = candidates[i]
        try:
            rows = _data(http.get(BASE + path.format(start=start, end=end), params=params_fn(start, end)))
            if known is None or int(known) != i:
                st = lake.state()
                st.setdefault("watermarks", {})[f"endpoint:{key}"] = str(i)
                lake.save_state(st)
            return rows
        except Exception as e:  # try next form
            last_err = e
    raise RuntimeError(f"no working endpoint for {key}: {last_err}")


# ------------------------------------------------------------------ MID (price)
def mid_to_hh(rows: list[dict]) -> pd.DataFrame:
    """Collapse provider rows to one price per settlement period.

    If any provider traded volume, take the volume-weighted price of providers
    with volume > 0; otherwise the mean of non-zero prices. N2EX frequently
    reports zero price/volume, which must not drag the average to 0.
    """
    if not rows:
        return pd.DataFrame(columns=["settlement_date", "settlement_period", "start_time_utc", "price", "volume"])
    df = pd.DataFrame(rows)
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["volume"] = pd.to_numeric(df.get("volume", 0), errors="coerce").fillna(0.0)

    traded = df["volume"] > 0
    df["pv"] = np.where(traded, df["price"] * df["volume"], 0.0)
    df["v_traded"] = np.where(traded, df["volume"], 0.0)
    df["p_nonzero"] = df["price"].where(df["price"] != 0)
    g = df.groupby(["settlementDate", "settlementPeriod"])
    out = pd.DataFrame({
        "pv": g["pv"].sum(), "v_traded": g["v_traded"].sum(), "p_nz": g["p_nonzero"].mean(),
        "volume": g["volume"].sum(), "start_time_utc": g["startTime"].first(),
    })
    out["price"] = np.where(out["v_traded"] > 0, out["pv"] / out["v_traded"].replace(0, np.nan), out["p_nz"])
    out = (out.reset_index()
              .rename(columns={"settlementDate": "settlement_date", "settlementPeriod": "settlement_period"})
              [["settlement_date", "settlement_period", "start_time_utc", "price", "volume"]])
    out["start_time_utc"] = pd.to_datetime(out["start_time_utc"], utc=True).dt.tz_localize(None)
    out["settlement_date"] = pd.to_datetime(out["settlement_date"]).dt.date
    out["settlement_period"] = out["settlement_period"].astype(int)
    return out.dropna(subset=["price"])


def hh_to_daily(hh: pd.DataFrame) -> pd.DataFrame:
    """Daily aggregates. Peak = SP15-38 (07:00-19:00 local) on weekdays."""
    if hh.empty:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    d = hh.copy()
    d["settlement_date"] = pd.to_datetime(d["settlement_date"])
    d["is_peak"] = d["settlement_period"].between(15, 38) & (d["settlement_date"].dt.weekday < 5)
    g = d.groupby("settlement_date")
    daily = pd.DataFrame({
        "UK.POWER.MID.BASE": g["price"].mean(),
        "UK.POWER.MID.MAX": g["price"].max(),
        "UK.POWER.MID.MIN": g["price"].min(),
        "UK.POWER.MID.STD": g["price"].std(),
        "UK.POWER.MID.NEGHH": g["price"].apply(lambda s: float((s < 0).sum())),
        "UK.POWER.MID.VOLUME": g["volume"].sum(),
    })
    # require a near-complete day for the baseload, peak and off-peak figures (>= 40 of 46-50 periods)
    complete = g["price"].count() >= 40
    daily.loc[~complete, "UK.POWER.MID.BASE"] = np.nan
    peak = d[d["is_peak"]].groupby("settlement_date")["price"].mean()
    off = d[~d["is_peak"]].groupby("settlement_date")["price"].mean()
    daily["UK.POWER.MID.PEAK"] = peak.where(complete.reindex(peak.index, fill_value=False))
    daily["UK.POWER.MID.OFFPEAK"] = off.where(complete.reindex(off.index, fill_value=False))
    long = daily.reset_index().melt(id_vars="settlement_date", var_name="series_code", value_name="value")
    return long.rename(columns={"settlement_date": "obs_date"}).dropna(subset=["value"])


def fetch_mid(http, lake, start: date, end: date) -> int:
    last = lake.last_date("UK.POWER.MID.BASE")
    since = max(start, last - timedelta(days=3)) if last else start
    total = 0
    for a, b in _daterange_chunks(since, end, CHUNK_DAYS):
        rows = _data(http.get(f"{BASE}/balancing/pricing/market-index",
                              params={"from": f"{a}T00:00Z", "to": f"{b + timedelta(days=1)}T00:00Z",
                                      "format": "json"}))
        hh = mid_to_hh(rows)
        hh = hh[(pd.to_datetime(hh["settlement_date"]).dt.date >= a) &
                (pd.to_datetime(hh["settlement_date"]).dt.date <= b)]
        if hh.empty:
            continue
        lake.write_hh("UK.POWER.MID.HH", hh.rename(columns={"price": "value"})
                      [["settlement_date", "settlement_period", "start_time_utc", "value"]])
        total += lake.write_daily(hh_to_daily(hh))
        if a.day <= CHUNK_DAYS and a.month == 1:
            log.info("MID progress: %s", a)
    return total


# ------------------------------------------------------------------ system prices
def fetch_system_prices(http, lake, start: date, end: date) -> int:
    last = lake.last_date("UK.POWER.SSP.MEAN")
    since = max(start, last - timedelta(days=3)) if last else start
    rows_out = []
    total = 0
    d = since
    while d <= end:
        data = _data(http.get(f"{BASE}/balancing/settlement/system-prices/{d.isoformat()}",
                              params={"format": "json"}))
        if data:
            df = pd.DataFrame(data)
            rows_out.append({"series_code": "UK.POWER.SSP.MEAN", "obs_date": d,
                             "value": pd.to_numeric(df["systemSellPrice"], errors="coerce").mean()})
            rows_out.append({"series_code": "UK.POWER.SBP.MEAN", "obs_date": d,
                             "value": pd.to_numeric(df["systemBuyPrice"], errors="coerce").mean()})
        if len(rows_out) >= 400 or d == end:
            total += lake.write_daily(pd.DataFrame(rows_out))
            rows_out = []
        d += timedelta(days=1)
    if rows_out:
        total += lake.write_daily(pd.DataFrame(rows_out))
    return total


# ------------------------------------------------------------------ generation by fuel
FUELHH_CANDIDATES = [
    ("/datasets/FUELHH/stream", lambda a, b: {"settlementDateFrom": a.isoformat(), "settlementDateTo": b.isoformat()}),
    ("/datasets/FUELHH", lambda a, b: {"settlementDateFrom": a.isoformat(), "settlementDateTo": b.isoformat(), "format": "json"}),
    ("/generation/actual/per-type", lambda a, b: {"from": f"{a}T00:00Z", "to": f"{b + timedelta(days=1)}T00:00Z"}),
]
GAS_FUELS = {"CCGT", "OCGT"}


def fuelhh_to_daily(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows)
    if "fuelType" not in df:  # /generation/actual/per-type nests by period
        flat = []
        for r in rows:
            for item in r.get("data", []):
                flat.append({"settlementDate": r.get("settlementDate"), "settlementPeriod": r.get("settlementPeriod"),
                             "fuelType": item.get("psrType") or item.get("fuelType"),
                             "generation": item.get("quantity") or item.get("generation")})
        df = pd.DataFrame(flat)
    df["generation"] = pd.to_numeric(df["generation"], errors="coerce").fillna(0)
    df = df.drop_duplicates(["settlementDate", "settlementPeriod", "fuelType"], keep="last")
    df = _drop_outages(df)
    df["mwh"] = df["generation"] * 0.5
    daily = df.groupby(["settlementDate", "fuelType"])["mwh"].sum().unstack(fill_value=0) / 1000.0  # GWh
    # days with periods missing (outages dropped above, or not published) are scaled up to the full day from the
    # periods there are, if at least 40 are; days with fewer are left out
    per = df.groupby("settlementDate")["settlementPeriod"].nunique()
    expected = pd.Series([periods_in_day(d) for d in per.index], index=per.index)
    scale = (expected / per).where(per >= 40)
    daily = daily.mul(scale.reindex(daily.index), axis=0).dropna(how="all")
    out = []
    ic_cols = [c for c in daily.columns if str(c).startswith("INT")]
    gen_cols = [c for c in daily.columns if c not in ic_cols]
    for fuel in daily.columns:
        code = f"UK.GEN.{str(fuel).upper()}"
        name = f"GB generation — {FUEL_LABEL.get(str(fuel).upper(), fuel)}"
        if registry.get(code) is None or registry.get(code).name != name:
            registry.define_series(code, name, "generation", "GWh", "ELEXON",
                                   agg_method="sum", region_code="GBR",
                                   tags="interconnector" if fuel in ic_cols else f"fuel:{str(fuel).lower()}")
        out.append(pd.DataFrame({"series_code": code, "obs_date": daily.index, "value": daily[fuel].values}))
    total = daily[gen_cols].sum(axis=1)
    out.append(pd.DataFrame({"series_code": "UK.GEN.TOTAL", "obs_date": daily.index, "value": total.values}))
    if "WIND" in daily:
        out.append(pd.DataFrame({"series_code": "UK.GEN.SHARE.WIND", "obs_date": daily.index,
                                 "value": (100 * daily["WIND"] / total.replace(0, np.nan)).values}))
    gas = daily[[c for c in daily.columns if c in GAS_FUELS]].sum(axis=1)
    out.append(pd.DataFrame({"series_code": "UK.GEN.SHARE.GAS", "obs_date": daily.index,
                             "value": (100 * gas / total.replace(0, np.nan)).values}))
    if ic_cols:
        out.append(pd.DataFrame({"series_code": "UK.GEN.INTERCONNECT.NET", "obs_date": daily.index,
                                 "value": daily[ic_cols].sum(axis=1).values}))
    res = pd.concat(out, ignore_index=True)
    res["obs_date"] = pd.to_datetime(res["obs_date"])
    return res.dropna(subset=["value"])


def periods_in_day(d) -> int:
    """Settlement periods in a GB day: 46 on the last Sunday of March, 50 on the last Sunday of October, else 48."""
    d = pd.Timestamp(d)
    last_sunday = lambda m: (pd.Timestamp(d.year, m, 31) - pd.Timedelta(days=(pd.Timestamp(d.year, m, 31).weekday() + 1) % 7))
    if d.normalize() == last_sunday(3):
        return 46
    if d.normalize() == last_sunday(10):
        return 50
    return 48


def _drop_outages(df: pd.DataFrame) -> pd.DataFrame:
    """Drop settlement periods where every fuel reads 0 (a publication outage; GB generation is never zero)."""
    tot = df["generation"].fillna(0).abs().groupby([df["settlementDate"], df["settlementPeriod"]]).transform("sum")
    return df[tot > 0]


HH_FUELS = {"WIND": "UK.GEN.WIND.HH", "NUCLEAR": "UK.GEN.NUCLEAR.HH"}
HH_FROM = date(2018, 1, 1)


def fuelhh_to_hh(rows: list[dict]) -> dict[str, pd.DataFrame]:
    """Half-hourly transmission wind and nuclear output (MW) for the long-term hourly model."""
    if not rows:
        return {}
    df = pd.DataFrame(rows)
    if "fuelType" not in df:
        flat = []
        for r in rows:
            for item in r.get("data", []):
                flat.append({"settlementDate": r.get("settlementDate"), "settlementPeriod": r.get("settlementPeriod"),
                             "fuelType": item.get("psrType") or item.get("fuelType"),
                             "generation": item.get("quantity") or item.get("generation")})
        df = pd.DataFrame(flat)
    if df.empty or "settlementPeriod" not in df:
        return {}
    df["generation"] = pd.to_numeric(df["generation"], errors="coerce")
    df = df.drop_duplicates(["settlementDate", "settlementPeriod", "fuelType"], keep="last")
    df = _drop_outages(df)
    out = {}
    for fuel, code in HH_FUELS.items():
        f = df[df["fuelType"].astype(str).str.upper() == fuel]
        if len(f):
            out[code] = pd.DataFrame({"settlement_date": pd.to_datetime(f["settlementDate"]).dt.normalize(),
                                      "settlement_period": pd.to_numeric(f["settlementPeriod"]).astype(int),
                                      "value": f["generation"].values}).dropna()
    return out


def fetch_fuelhh(http, lake, start: date, end: date, force_since: date | None = None) -> int:
    """Daily generation by fuel (and half-hourly wind / nuclear from HH_FROM). `force_since` re-fetches from that
    date (`ukpp backfill-hh`), e.g. to build the half-hourly history once."""
    last = lake.last_date("UK.GEN.TOTAL")
    since = force_since or (max(start, last - timedelta(days=3)) if last else start)
    total = 0
    for a, b in _daterange_chunks(since, end, CHUNK_DAYS):
        rows = _try(http, lake, "FUELHH", FUELHH_CANDIDATES, a, b)
        total += lake.write_daily(fuelhh_to_daily(rows))
        if b >= HH_FROM:
            for code, hh in fuelhh_to_hh(rows).items():
                lake.write_hh(code, hh)
    return total


# ------------------------------------------------------------------ demand + temperature
DEMAND_CANDIDATES = [
    ("/demand/outturn/stream", lambda a, b: {"settlementDateFrom": a.isoformat(), "settlementDateTo": b.isoformat()}),
    ("/datasets/INDO/stream", lambda a, b: {"publishDateTimeFrom": f"{a}T00:00Z", "publishDateTimeTo": f"{b + timedelta(days=1)}T00:00Z"}),
    ("/demand/outturn", lambda a, b: {"settlementDateFrom": a.isoformat(), "settlementDateTo": b.isoformat(), "format": "json"}),
]
TEMP_CANDIDATES = [
    ("/temperature", lambda a, b: {"from": a.isoformat(), "to": b.isoformat(), "format": "json"}),
    ("/datasets/TEMP/stream", lambda a, b: {"publishDateTimeFrom": f"{a}T00:00Z", "publishDateTimeTo": f"{b + timedelta(days=1)}T00:00Z"}),
]


def demand_to_daily(rows) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows)
    val = next((c for c in ("initialDemandOutturn", "demand", "quantity") if c in df), None)
    dcol = next((c for c in ("settlementDate", "startTime") if c in df), None)
    if val is None or dcol is None:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df["d"] = pd.to_datetime(df[dcol]).dt.tz_localize(None).dt.normalize()
    g = df.groupby("d")[val].apply(lambda s: pd.to_numeric(s, errors="coerce").mean())
    return pd.DataFrame({"series_code": "UK.DEMAND.INDO", "obs_date": g.index, "value": g.values})


def temp_to_daily(rows) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows)
    dcol = next((c for c in ("measurementDate", "settlementDate", "publishTime") if c in df), None)
    val = next((c for c in ("temperature", "temperatureMeasured") if c in df), None)
    if dcol is None or val is None:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df["d"] = pd.to_datetime(df[dcol]).dt.tz_localize(None).dt.normalize()
    g = df.groupby("d")[val].apply(lambda s: pd.to_numeric(s, errors="coerce").mean())
    return pd.DataFrame({"series_code": "UK.TEMP.ELEXON", "obs_date": g.index, "value": g.values})


def fetch_demand_temp(http, lake, start: date, end: date) -> int:
    total = 0
    last = lake.last_date("UK.DEMAND.INDO")
    since = max(start, last - timedelta(days=3)) if last else start
    for a, b in _daterange_chunks(since, end, CHUNK_DAYS):
        total += lake.write_daily(demand_to_daily(_try(http, lake, "DEMAND", DEMAND_CANDIDATES, a, b)))
    last = lake.last_date("UK.TEMP.ELEXON")
    since = max(start, last - timedelta(days=3)) if last else start
    for a, b in _daterange_chunks(since, end, 90):
        total += lake.write_daily(temp_to_daily(_try(http, lake, "TEMP", TEMP_CANDIDATES, a, b)))
    return total


# ------------------------------------------------------------------ probe
def probe(http, lake) -> list[tuple[str, str, str]]:
    """Hit each endpoint for a recent week and report status. Used by `ukpp probe`."""
    a = date.today() - timedelta(days=10)
    b = a + timedelta(days=1)
    results = []
    try:
        rows = _data(http.get(f"{BASE}/balancing/pricing/market-index",
                              params={"from": f"{a}T00:00Z", "to": f"{b}T00:00Z", "format": "json"}))
        results.append(("MID", "ok" if rows else "empty", f"{len(rows)} rows; sample={rows[:1]}"))
    except Exception as e:
        results.append(("MID", "error", str(e)))
    try:
        rows = _data(http.get(f"{BASE}/balancing/settlement/system-prices/{a}", params={"format": "json"}))
        results.append(("SYSTEM_PRICES", "ok" if rows else "empty", f"{len(rows)} rows; keys={list(rows[0])[:8] if rows else []}"))
    except Exception as e:
        results.append(("SYSTEM_PRICES", "error", str(e)))
    for key, cands in (("FUELHH", FUELHH_CANDIDATES), ("DEMAND", DEMAND_CANDIDATES), ("TEMP", TEMP_CANDIDATES)):
        for i, (path, fn) in enumerate(cands):
            try:
                rows = _data(http.get(BASE + path, params=fn(a, b)))
                results.append((f"{key}[{i}] {path}", "ok" if rows else "empty",
                                f"{len(rows)} rows; keys={list(rows[0])[:8] if rows else []}"))
            except Exception as e:
                results.append((f"{key}[{i}] {path}", "error", str(e)[:200]))
    return results

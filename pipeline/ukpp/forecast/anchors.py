"""Market anchors for the long-term model: the gas forward curve and the carbon price path.

Gas. Over the first two or three years the market's forward prices are the best available estimate of gas, far
better than a statistical reversion to a historical average. The central gas path therefore follows:
  1. NBP gas forwards, if a current edition is in the third-party store (a provider whose name contains "NBP" or
     "gas", e.g. a CSV in the template format with provider "NBP gas forwards"; values GBP/MWh thermal, or p/therm
     when the provider name says "p/therm"). Read daily from the Smart Energy market desk (fetchers/smart_energy.py,
     SEFE settlements, about three years ahead); else
  2. the gas price implied by current GB baseload power forwards (Bloomberg file): the gas price at which the
     fitted model reproduces each forward month (fundamentals.implied_gas); else
  3. otherwise the forecasters' gas paths: Aurora's, Cornwall Insight's and DESNZ's (EEP Annex M) gas assumptions (imported with their
     power forecasts) and any template CSV whose provider names gas (e.g. "World Bank gas (USD/mmbtu)"), annual,
     the latest edition of each, weighted by age (half each `outlook.age_half_life_months`, none past
     `outlook.max_age_months`) and averaged; their Low / High cases set the low- and high-gas scenarios; else
  4. no anchor: the statistical path, as before.
"Current" forwards = an edition no older than `forecast.forward_max_age_days` (45). The path starts from today's gas
price and the gap to the anchor closes at the fitted speed; after the anchor's last month gas returns to the
long-run level at the same speed (fundamentals.gas_centre).

Carbon. The carbon cost of gas plants (UK ETS allowance + Carbon Price Support): `forecast.carbon_price_path` if
set (UK ETS allowance, real GBP/tCO2 by year, e.g. {2030 = 70, 2035 = 90}; Carbon Price Support GBP 18/t added);
else the forecasters' carbon paths (Aurora, Cornwall Insight; ETS + CPS), age-weighted like gas, starting from
today's carbon price and reaching their path over 12 months; else held at the latest real value.

UK-EU link. The UK and EU agreed to link their emissions trading schemes from 1 January 2028, after which UK and EU
allowances can be used in either scheme and their prices should become one. Unless `forecast.carbon_link = false`,
the UK allowance part of whichever path is chosen above is moved, step by step, to today's EU allowance price in GBP
(held in real terms) by `forecast.carbon_link_date` (default 2028-01-01) and kept there. Carbon Price Support (GBP
18/t, a UK tax) is assumed to stay. This is a policy judgement: if the link slips or Carbon Price Support is
scrapped, set the options accordingly.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..outlook.basis import Deflator
from ..outlook.third_party import Store
from . import fundamentals as F

P_THERM_TO_GBP_MWH = 1 / 100 / 0.0293071
MWH_PER_MMBTU = 0.293071
SCENARIOS = ("central", "low", "high")


def _fresh(tp: pd.DataFrame, as_of: pd.Timestamp, max_age_days: int, gas: bool) -> pd.DataFrame:
    """The newest market forward curve (monthly) no older than max_age_days: gas forwards, or power forwards."""
    if tp.empty:
        return tp
    prov = tp["provider"].astype(str)
    fwd = prov.str.contains("forward", case=False)
    is_gas = prov.str.contains("nbp|gas", case=False, regex=True)
    tp = tp[fwd & is_gas] if gas else tp[fwd & ~is_gas & ~prov.str.contains("carbon", case=False)]
    if tp.empty:
        return tp
    v = pd.to_datetime(tp["vintage"])
    tp = tp[(as_of - v).dt.days.between(0, max_age_days) & (tp["granularity"] == "M")]   # monthly curves only:
    if tp.empty:                                       # LCCC's quarterly forwards never displace a monthly curve
        return tp
    latest = pd.to_datetime(tp["vintage"]).max()
    return tp[pd.to_datetime(tp["vintage"]) == latest]


def _to_gbp_mwh(values: pd.Series, provider: str, lake) -> pd.Series:
    """Gas values to GBP/MWh thermal: p/therm and USD/mmbtu (latest GBP/USD) are recognised from the provider name."""
    p = provider.lower()
    if "therm" in p:
        return values * P_THERM_TO_GBP_MWH
    if "usd" in p or "mmbtu" in p:
        fx = lake.read_daily(codes=["FX.GBPUSD"])
        usd_per_gbp = float(fx.sort_values("obs_date")["value"].iloc[-1]) if len(fx) else 1.27
        return values / usd_per_gbp / MWH_PER_MMBTU
    return values


def forecaster_paths(lake, cfg, kind: str, months: pd.DatetimeIndex, as_of: pd.Timestamp, real_year: int,
                     defl: Deflator | None = None) -> tuple[dict | None, dict]:
    """Age-weighted average of the forecasters' annual `kind` ("gas" or "carbon") paths by scenario, monthly, in real
    GBP of real_year (gas GBP/MWh thermal; carbon GBP/tCO2). None when no edition is young enough."""
    tp = Store(lake.root).read()
    if tp.empty:
        return None, {"note": "no forecaster files imported"}
    prov = tp["provider"].astype(str)
    tp = tp[prov.str.contains(kind, case=False) & ~prov.str.contains("forward", case=False) & (tp["granularity"] == "A")]
    if tp.empty:
        return None, {"note": f"no forecaster {kind} paths"}
    half = float(cfg.get("outlook", "age_half_life_months", default=6))
    max_age = float(cfg.get("outlook", "max_age_months", default=12))
    defl = defl or Deflator.from_lake(lake)
    used, frames = [], {sc: [] for sc in SCENARIOS}
    for p_, part in tp.groupby("provider"):
        part = part[pd.to_datetime(part["vintage"]) == pd.to_datetime(part["vintage"]).max()]
        age = (as_of - pd.to_datetime(part["vintage"].iloc[0])).days / 30.44
        if age > max_age:
            used.append({"provider": p_, "vintage": str(part["vintage"].iloc[0]), "age_months": round(age, 1), "weight": 0.0})
            continue
        w = 0.5 ** (age / half)
        used.append({"provider": p_, "vintage": str(part["vintage"].iloc[0]), "age_months": round(age, 1), "weight": round(w, 3)})
        for sc in SCENARIOS:
            q = part[part["scenario"] == sc]
            if q.empty:
                continue
            v = q["value"].astype(float)
            if kind == "gas":
                v = _to_gbp_mwh(v, p_, lake)
            real = defl.to_real(v.values, q["period_start"], q["basis"].iloc[0], real_year)
            yrs = pd.to_datetime(q["period_start"]).dt.year.values
            frames[sc].append((w, pd.Series(real.values, index=yrs)))
    if not frames["central"]:
        return None, {"note": f"forecaster {kind} paths older than {max_age:.0f} months", "editions": used}
    out = {}
    for sc in SCENARIOS:
        if not frames[sc]:
            continue
        ann = (pd.concat([w * s for w, s in frames[sc]], axis=1).sum(axis=1, min_count=1)
               / pd.concat([w * s.notna() for w, s in frames[sc]], axis=1).sum(axis=1)).dropna()
        mid = pd.to_datetime([f"{y}-07-01" for y in ann.index])
        ser = pd.Series(ann.values, index=mid)
        full = ser.reindex(ser.index.union(months)).interpolate(method="time").reindex(months)
        # inside the forecasters' years only: after their last year the model reverts at its own speed
        last = pd.Timestamp(int(ann.index.max()), 12, 1)
        full = full[(full.index <= last)].ffill().bfill()
        out[sc] = full[full.index >= months[0]]
    return out, {"editions": used}


def gas_forward(lake, cfg, model: dict, months: pd.DatetimeIndex, lc: pd.Series, carbon: pd.Series | None,
                as_of: pd.Timestamp, real_year: int) -> tuple[dict | None, dict]:
    """{"central": series[, "low": series, "high": series]} of GBP/MWh(th) by month, real; or None."""
    max_age = int(cfg.get("forecast", "forward_max_age_days", default=45))
    if not cfg.get("forecast", "gas_anchor", default=True):
        return None, {"source": "off (forecast.gas_anchor = false)"}
    tp = Store(lake.root).read()
    defl = Deflator.from_lake(lake)

    def monthly_real(part):
        part = part.assign(period_start=pd.to_datetime(part["period_start"]).dt.to_period("M").dt.to_timestamp())
        part = part[part["period_start"] >= months[0]]
        if part.empty:
            return None
        real = defl.to_real(part["value"].values, part["period_start"], part["basis"].iloc[0], real_year)
        return pd.Series(real.values, index=part["period_start"].values).groupby(level=0).mean()

    g = _fresh(tp, as_of, max_age, gas=True)
    if len(g):
        prov = g["provider"].iloc[0]
        s = monthly_real(g[g["scenario"].isin(["forward", "central"])] if g["scenario"].isin(["forward", "central"]).any() else g)
        if s is not None and len(s):
            s = _to_gbp_mwh(s, prov, lake)
            return {"central": s}, {"source": f"{prov} ({pd.to_datetime(g['vintage'].iloc[0]):%d-%m-%Y})", "kind": "market",
                                    "months": len(s), "first": round(float(s.iloc[0]), 1), "last": round(float(s.iloc[-1]), 1)}
    p = _fresh(tp, as_of, max_age, gas=False)
    if len(p):
        s = monthly_real(p[p["scenario"].isin(["forward", "central", "baseload"])] if len(p) else p)
        if s is not None and len(s):
            gas = F.implied_gas(model, s, lc, carbon).dropna()
            if len(gas):
                return {"central": gas}, {"source": f"implied by {p['provider'].iloc[0]} power forwards "
                                                     f"({pd.to_datetime(p['vintage'].iloc[0]):%d-%m-%Y})", "kind": "market",
                                          "months": len(gas), "first": round(float(gas.iloc[0]), 1),
                                          "last": round(float(gas.iloc[-1]), 1)}
    fp, note = forecaster_paths(lake, cfg, "gas", months, as_of, real_year, defl)
    if fp:
        c = fp["central"]
        names = ", ".join(f"{e['provider']} {e['vintage'][:7]} (weight {e['weight']})" for e in note["editions"] if e["weight"] > 0)
        return fp, {"source": f"forecasters' gas paths: {names}", "kind": "forecasters", "months": len(c),
                    "first": round(float(c.iloc[0]), 1), "last": round(float(c.iloc[-1]), 1),
                    "scenarios": sorted(k for k in fp if k != "central"), "editions": note["editions"]}
    newest = pd.to_datetime(tp["vintage"]).max() if len(tp) else None
    return None, {"source": "none current", "note": f"no gas or power forwards newer than {max_age} days, and "
                  f"{note.get('note', 'no forecaster gas paths')}" + (f" (newest edition {newest.date()})" if newest is not None else ""),
                  "editions": note.get("editions", [])}


LINK_DATE = "2028-01-01"


def carbon_link(cfg, model: dict, s: pd.Series, note: dict, as_of: pd.Timestamp | None) -> tuple[pd.Series, dict]:
    """Move the UK allowance part of carbon path `s` (GBP/MWh thermal, incl. Carbon Price Support) to today's EU
    allowance in GBP by the link date: a straight line from the first month to the link date, then the EU price."""
    eua = model.get("last_eua_gbp")
    if not cfg.get("forecast", "carbon_link", default=True) or not eua or s is None or not len(s):
        return s, note
    link = pd.Timestamp(cfg.get("forecast", "carbon_link_date", default=LINK_DATE))
    start = pd.Timestamp(as_of) if as_of is not None else s.index[0]
    span = max((link - start).days, 1)
    w = np.clip(np.array([(t - start).days for t in s.index], dtype=float) / span, 0, 1)
    target = (float(eua) + F.CPS[-1][1]) * F.EF_GAS_T_PER_MWH_TH
    out = pd.Series(s.values * (1 - w) + target * w, index=s.index)
    note = dict(note, uk_eu_link={"from": str(link.date()), "eua_gbp_per_t": round(float(eua), 1),
                                  "uka_gbp_per_t_now": round(float(s.iloc[0]) / F.EF_GAS_T_PER_MWH_TH - F.CPS[-1][1], 1)})
    if (out.index.year == 2030).any():
        note["gbp_per_t_2030"] = round(float(out[out.index.year == 2030].mean()) / F.EF_GAS_T_PER_MWH_TH, 1)
    return out, note


def carbon_path(cfg, model: dict, months: pd.DatetimeIndex, lake=None, as_of: pd.Timestamp | None = None,
                real_year: int | None = None) -> tuple[pd.Series | None, dict]:
    s, note = _carbon_path(cfg, model, months, lake, as_of, real_year)
    return carbon_link(cfg, model, s, note, as_of)


def _carbon_path(cfg, model: dict, months: pd.DatetimeIndex, lake=None, as_of: pd.Timestamp | None = None,
                 real_year: int | None = None) -> tuple[pd.Series | None, dict]:
    if not model.get("carbon"):
        return None, {"included": False, "note": "no carbon prices in the lake (UK.CARBON.UKA / EU.CARBON.EUA)"}
    last = float(model.get("last_carbon_th", 0.0))
    path = cfg.get("forecast", "carbon_price_path", default=None)
    if path:
        cps = F.CPS[-1][1]
        pts = pd.Series({pd.Timestamp(int(y), 7, 1): (float(v) + cps) * F.EF_GAS_T_PER_MWH_TH for y, v in dict(path).items()})
        pts[months[0]] = last
        s = pts.sort_index()
        s = s.reindex(s.index.union(months)).interpolate(method="time").ffill().bfill().reindex(months)
        return s, {"included": True, "path": {str(k): v for k, v in dict(path).items()},
                   "gbp_per_t_now": round(last / F.EF_GAS_T_PER_MWH_TH, 1)}
    if lake is not None and as_of is not None:
        fp, note = forecaster_paths(lake, cfg, "carbon", months, as_of, real_year or as_of.year)
        if fp:
            target = fp["central"] * F.EF_GAS_T_PER_MWH_TH
            target = target.reindex(months).ffill()            # after their last year: held at their last value
            k = np.clip(np.arange(len(months)) / 12.0, 0, 1)   # from today's price to their path over 12 months
            s = pd.Series(last * (1 - k) + target.values * k, index=months)
            names = ", ".join(f"{e['provider']} {e['vintage'][:7]}" for e in note["editions"] if e["weight"] > 0)
            return s, {"included": True, "path": f"forecasters' carbon paths ({names})",
                       "gbp_per_t_now": round(last / F.EF_GAS_T_PER_MWH_TH, 1),
                       "gbp_per_t_2030": round(float(s[s.index.year == 2030].mean()) / F.EF_GAS_T_PER_MWH_TH, 1)
                       if (s.index.year == 2030).any() else None}
    return pd.Series(last, index=months), {"included": True, "path": "held at the latest real value",
                                           "gbp_per_t": round(last / F.EF_GAS_T_PER_MWH_TH, 1)}

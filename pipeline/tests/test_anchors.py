"""Gas forward anchor, implied gas, carbon cost and long gas history (forecast/fundamentals.py, anchors.py).

    python tests/test_anchors.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.forecast import fundamentals as F  # noqa: E402


def model():
    params = pd.Series({"const": 10.0, "gas": 2.5, "lowcarbon": 0.0, "gas_x_lc": -1.0, "sin": 0.0, "cos": 0.0})
    return {"params": params, "cov": pd.DataFrame(np.zeros((6, 6)), index=params.index, columns=params.index),
            "phi_e": 0.0, "sd_e": 0.0, "phi_g": 0.9, "mu_g": np.log(30.0), "sd_g": 0.0, "last_gas": 75.0,
            "resid_last": 0.0, "carbon": True, "last_carbon_th": 10.0}


def main():
    m = model()
    months = pd.date_range("2027-01-01", periods=60, freq="MS")
    lc = pd.Series(0.5, index=months)
    # implied gas inverts the price equation exactly (fuel = gas + carbon)
    gas = pd.Series(np.linspace(70, 40, 24), index=months[:24])
    carbon = pd.Series(10.0, index=months)
    power = 10 + (2.5 - 0.5) * (gas + 10)
    back = F.implied_gas(m, power, lc, carbon)
    assert np.allclose(back.values, gas.values), back.head()
    # the central path follows the forwards, then returns to the long-run level at the fitted speed
    c = np.exp(F.gas_centre(m, months, 1.0, gas))
    assert np.allclose(c[:24], gas.values) and abs(c[24] - 30 * (40 / 30) ** 0.9) < 1e-6 and abs(c[-1] - 30) < 1.0
    # a scenario multiplier phases in over the forward months
    hi = np.exp(F.gas_centre(m, months, 1.5, gas))
    assert abs(hi[0] / c[0] - 1.5 ** (1 / 24)) < 1e-9 and abs(hi[23] / c[23] - 1.5) < 1e-9
    # a curve that starts after the forecast's first month (forecast from December, contracts from January): the
    # early months take the first contract's price, never an unset value (bug before 6 Dec 2026)
    months2 = pd.date_range("2026-12-01", periods=60, freq="MS")
    late = np.exp(F.gas_centre(m, months2, 1.0, gas))
    assert np.isfinite(late).all() and abs(late[0] - 70.0) < 1e-9 and np.allclose(late[1:25], gas.values)
    p2, g2 = F.simulate(m, months2, pd.Series(0.5, index=months2), forward=gas, carbon_path=None, n=50, start_gas=70.0)
    assert np.isfinite(g2).all() and 20 < np.median(g2[:, 1:24]) < 90
        # with no noise, simulated prices sit on the forward-implied path (start gas = first forward)
    p, g = F.simulate(m, months, lc, forward=gas, carbon_path=carbon, n=5, start_gas=70.0)
    assert np.allclose(p[0, :24], power.values, atol=1e-6), (p[0, :5], power.values[:5])
    # carbon cost: EU allowance in GBP before May 2021, UK allowance after, plus Carbon Price Support
    idx = pd.date_range("2020-01-01", "2022-12-01", freq="MS")
    mm = pd.DataFrame({"EU.CARBON.EUA": 50.0, "FX.GBPEUR": 0.9, "UK.CARBON.UKA": np.where(idx >= "2021-05-01", 60.0, np.nan)},
                      index=idx)
    cc = F.carbon_cost(mm)
    assert abs(cc["2020-06-01"] - 0.184 * (45 + 18)) < 1e-9 and abs(cc["2022-06-01"] - 0.184 * (60 + 18)) < 1e-9
    # gas history: SAP where it exists, the World Bank series scaled to SAP before
    i2 = pd.date_range("2010-01-01", "2020-12-01", freq="MS")
    wb = pd.Series(8.0, index=i2)
    mm2 = pd.DataFrame({"GAS.EUROPE.IMF": wb, "FX.GBPUSD": 1.25}, index=i2)
    sap = pd.Series(np.where(i2 >= "2018-01-01", 30.0, np.nan), index=i2)
    gh = F.gas_history(mm2, sap)
    assert gh.notna().all() and np.allclose(gh, 30.0)
    forecasters()
    print("[ok] anchors: implied gas, forward-then-revert path, scenario phase-in, carbon cost, gas history splice, "
          "forecasters' gas and carbon paths, UK-EU carbon link, market weight")


def forecasters():
    """Forecasters' gas paths: age-weighted, units converted, Low/High kept, stale editions left out; forwards win."""
    import tempfile
    from datetime import date
    from ukpp import registry
    from ukpp.forecast import anchors as A
    from ukpp.lake import Lake
    from ukpp.outlook.third_party import COLUMNS, Store

    class Cfg:
        def __init__(self, d=None):
            self.d = d or {}

        def get(self, *a, default=None):
            return self.d.get(a, default)

    def rows(provider, vintage, basis, scen_vals, gran="A"):
        out = []
        for sc, vals in scen_vals.items():
            for y, v in vals.items():
                out.append({"provider": provider, "vintage": vintage, "scenario": sc,
                            "period_start": date(y, 1, 1) if gran == "A" else y, "granularity": gran, "value": v,
                            "basis": basis, "source_file": "x", "file_hash": "h"})
        return out

    with tempfile.TemporaryDirectory() as td:
        lake = Lake(Path(td) / "lake")
        registry.define_series("FX.GBPUSD", "USD per GBP", "fx", "USD/GBP", "ECB")
        lake.write_daily(pd.DataFrame({"series_code": "FX.GBPUSD", "obs_date": [pd.Timestamp("2026-11-30")], "value": [1.25]}))
        as_of = pd.Timestamp("2026-12-03")
        st = Store(lake.root)
        r = rows("Aurora gas", date(2026, 9, 1), "real:2026", {"central": {y: 30.0 for y in range(2027, 2036)},
                                                              "low": {y: 20.0 for y in range(2027, 2036)},
                                                              "high": {y: 45.0 for y in range(2027, 2036)}})
        r += rows("Cornwall Insight gas", date(2026, 6, 1), "real:2026", {"central": {y: 40.0 for y in range(2027, 2036)}})
        r += rows("Old gas", date(2024, 1, 1), "real:2026", {"central": {y: 99.0 for y in range(2027, 2036)}})
        r += rows("World Bank gas (USD/mmbtu)", date(2026, 10, 1), "real:2026", {"central": {2027: 11.0}})
        r += rows("Aurora carbon", date(2026, 9, 1), "real:2026", {"central": {y: 100.0 for y in range(2027, 2036)}})
        st.write(pd.DataFrame(r, columns=COLUMNS))
        months = pd.date_range("2026-12-01", "2036-12-01", freq="MS")
        p, note = A.forecaster_paths(lake, Cfg(), "gas", months, as_of, 2026)
        w = {e["provider"]: e["weight"] for e in note["editions"]}
        assert w["Old gas"] == 0.0 and w["Aurora gas"] > w["Cornwall Insight gas"] > 0, w
        wb = 11.0 / 1.25 / 0.293071                                    # USD/mmbtu -> GBP/MWh
        v27 = float(p["central"][p["central"].index == "2027-07-01"].iloc[0])
        ex = (w["Aurora gas"] * 30 + w["Cornwall Insight gas"] * 40 + w["World Bank gas (USD/mmbtu)"] * wb) / (
            w["Aurora gas"] + w["Cornwall Insight gas"] + w["World Bank gas (USD/mmbtu)"])
        assert abs(v27 - ex) < 0.01, (v27, ex)          # (the note rounds the weights)
        assert "low" in p and float(p["low"].iloc[12]) < float(p["central"].iloc[12]) < float(p["high"].iloc[12])
        assert p["central"].index.max() == pd.Timestamp("2035-12-01")   # nothing invented past their last year
        model = {"carbon": True, "last_carbon_th": 0.184 * 80}
        cs, cn = A.carbon_path(Cfg(), model, months, lake, as_of, 2026)
        assert abs(cs.iloc[0] - 0.184 * 80) < 1e-9 and abs(cs.iloc[24] - 0.184 * 100) < 1e-6, (cs.iloc[[0, 24]], cn)
        gf, gn = A.gas_forward(lake, Cfg(), {"params": None}, months, pd.Series(0.5, index=months), None, as_of, 2026)
        assert gn["kind"] == "forecasters" and set(gf) == {"central", "low", "high"}, gn
        # a current market gas forward curve takes precedence
        st.write(pd.DataFrame(rows("NBP gas forwards p/therm", date(2026, 12, 1), "nominal",
                                   {"forward": {pd.Timestamp(2027, m, 1).date(): 100.0 for m in range(1, 13)}}, gran="M"),
                              columns=COLUMNS))
        gf, gn = A.gas_forward(lake, Cfg(), {"params": None}, months, pd.Series(0.5, index=months), None, as_of, 2026)
        assert gn["kind"] == "market" and abs(float(gf["central"].iloc[0]) - 100 / 100 / 0.0293071) < 1.0, gn
    link()


def link():
    """UK-EU carbon link: the UK allowance moves in a straight line to the EU price (GBP) by the link date, then
    stays there; off when carbon_link = false or no EU price is held."""
    from ukpp.forecast import anchors as A

    class Cfg:
        def __init__(self, d=None):
            self.d = d or {}

        def get(self, *a, default=None):
            return self.d.get(a, default)

    months = pd.date_range("2027-01-01", periods=36, freq="MS")
    s = pd.Series((58.0 + 18) * 0.184, index=months)                 # UK allowance 58 + CPS 18
    m = {"last_eua_gbp": 72.0}
    out, note = A.carbon_link(Cfg(), m, s, {}, pd.Timestamp("2027-01-01"))
    assert abs(out.iloc[0] - s.iloc[0]) < 1e-9 and abs(out[pd.Timestamp("2028-01-01")] - 90 * 0.184) < 1e-9
    assert abs(out.iloc[-1] - 90 * 0.184) < 1e-9 and 76 * 0.184 < out.iloc[6] < 90 * 0.184, out
    assert note["uk_eu_link"]["uka_gbp_per_t_now"] == 58.0
    off, _ = A.carbon_link(Cfg({("forecast", "carbon_link"): False}), m, s, {}, pd.Timestamp("2027-01-01"))
    assert off.equals(s)
    same, _ = A.carbon_link(Cfg(), {}, s, {}, pd.Timestamp("2027-01-01"))
    assert same.equals(s)
    market_weight()


def market_weight():
    """Market vs model weight: best fit shrunk towards 0.5, full market weight on a short record, blend in logs."""
    from ukpp.forecast import market_blend as MB
    d = pd.DataFrame({"actual": [100.0] * 24, "market": [140.0] * 24, "model": [100.0] * 24})
    w, note = MB.weight(d)
    assert note["best_fit"] == 0.0 and abs(w - (0.5 - 0.5 * 24 / 36)) < 0.01, note
    assert MB.weight(d.iloc[:5])[0] == 1.0
    f = {"central": pd.Series([80.0, 80.0]), "low": None}
    b = MB.blend(f, 0.5, np.log(20.0))
    assert np.allclose(b["central"], 40.0) and b["low"] is None
    assert MB.blend(f, 1.0, np.log(20.0)) is f
    idx = pd.date_range("2027-01-01", periods=36, freq="MS")
    wt = MB.month_weights(idx, 0.2, pd.Timestamp("2027-01-01"))
    assert wt[0] == 0.2 and wt[12] == 0.2 and abs(wt[18] - 0.6) < 1e-9 and wt[24] == 1.0 and wt[-1] == 1.0
    g = MB.blend({"central": pd.Series(80.0, index=idx)}, 0.0, np.log(20.0), pd.Timestamp("2027-01-01"))["central"]
    assert abs(g.iloc[0] - 20.0) < 1e-9 and abs(g.iloc[30] - 80.0) < 1e-9
    # with the gap from today's price closing at speed phi, the simulated path is the intended month-by-month mix of
    # the market's and the model's paths, and equals the market's where its weight is 1
    months = pd.date_range("2026-12-01", periods=48, freq="MS")
    mu, phi, f = np.log(32.0), 0.95, pd.Series(np.linspace(68, 24, 48), index=months)
    c = MB.blend({"central": f}, 0.17, mu, months[0], phi=phi)["central"]
    cent = F.gas_centre({"mu_g": mu, "phi_g": phi}, months, 1.0, c)
    gap = phi ** (np.arange(48) + 1)
    path = cent + gap * (np.log(66.0) - cent[0])
    mkt = np.log(f.values) + gap * (np.log(66.0) - np.log(f.values[0]))
    mod = mu + gap * (np.log(66.0) - mu)
    w = MB.month_weights(months, 0.17, months[0])
    assert np.allclose(path, w * mkt + (1 - w) * mod) and np.allclose(path[24:], mkt[24:])


if __name__ == "__main__":
    main()

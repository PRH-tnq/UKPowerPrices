"""End-to-end test: synthetic world -> lake -> projects -> rollup -> correlate -> sync.

    python tests/run_e2e.py <workdir> [--sync direct|https|none] [--db-url URL] [--endpoint URL --token T]

Asserts that the correlation engine recovers the planted drivers (gas, wind,
heating degree days) and does NOT flag the random-walk decoy in diff/anom space.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import pandas as pd  # noqa: E402

import synthetic  # noqa: E402
from ukpp import cli  # noqa: E402

CONFIG = """
[paths]
data_dir = "{w}/lake"
inbox_dir = "{w}/inbox"
cache_dir = "{w}/cache"
reports_dir = "{w}/reports"
[history]
start_date = "1995-01-01"
uk_power_start = "2001-03-27"
[api_keys]
eia = "{eia}"
[sync]
mode = "{mode}"
sync_half_hourly = {hh}
[sync.direct]
url = "{db_url}"
[sync.https]
endpoint = "{endpoint}"
token = "{token}"
batch_rows = 3000
verify_tls = false
[outlook]
pestel_workbook = "{w}/outlook_in/Combined PESTEL.xlsx"
third_party_dir = "{w}/outlook_in/third_party"
exclude_from_synthesis = []
[projects]
focus_countries = ["GBR","USA","CHN","DEU","NOR"]
baseline_date = "1995-01-01"
[weather]
temperature_points = [[51.51,-0.13,0.6],[53.48,-2.24,0.4]]
wind_points = [[54.0,1.5,0.6],[57.0,-1.0,0.4]]
solar_points = [[51.0,-1.5,1.0]]
[[manual_series]]
code = "UK.GAS.SAP"
file_glob = "manual/sap*.csv"
date_col = "Date"
value_col = "SAP"
date_format = "%d/%m/%Y"
unit = "p/therm"
name = "GB gas System Average Price (OCM)"
category = "gas_price"
[[manual_series]]
code = "DECOY.RW"
file_glob = "manual/decoy*.csv"
date_col = "Date"
value_col = "Price"
unit = "index"
name = "Decoy random walk (test only)"
category = "test"
[[manual_series]]
code = "EU.CARBON.EUA"
file_glob = "manual/eua*.csv"
date_col = "Date"
value_col = "Price"
unit = "EUR/tCO2"
name = "EU ETS allowance price"
category = "carbon"
[[manual_series]]
code = "UK.RETAIL.CAP.ELEC_UNIT"
file_glob = "manual/ofgem_cap*.csv"
date_col = "effective_from"
value_col = "elec_unit_p_kwh"
unit = "p/kWh"
name = "Ofgem price cap - electricity unit rate"
category = "retail_price"
fill_method = "ffill"
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir")
    ap.add_argument("--sync", default="none")
    ap.add_argument("--db-url", default="")
    ap.add_argument("--endpoint", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--hh", action="store_true")
    ap.add_argument("--skip-build", action="store_true", help="reuse an existing lake; only sync")
    ap.add_argument("--no-eia-key", action="store_true", help="test the FRED fallback path")
    ap.add_argument("--fred-hangs", action="store_true", help="simulate FRED never answering")
    a = ap.parse_args()
    w = Path(a.workdir).resolve()
    w.mkdir(parents=True, exist_ok=True)
    cfgp = w / "config.toml"
    cfgp.write_text(CONFIG.format(w=w.as_posix(), mode=a.sync if a.sync != "none" else "https", db_url=a.db_url,
                                  endpoint=a.endpoint, token=a.token, hh="true" if a.hh else "false",
                                  eia="" if a.no_eia_key else "TEST-KEY"), encoding="utf-8")

    def make_http(*_a, **_k):
        h = synthetic.SynthHttp()
        h.fred_hangs = a.fred_hangs
        return h
    cli.Http = make_http
    base = ["--config", str(cfgp)]
    t0 = time.time()
    if not a.skip_build:
        synthetic.write_inbox(w / "inbox")
        for cmd in (["init"], ["fetch"], ["import-files"], ["load-projects"], ["reserves"], ["rollup"], ["derive"],
                    ["export-reference"]):
            t = time.time()
            cli.main(base + cmd)
            print(f"== {' '.join(cmd)} done in {time.time() - t:.1f}s")
        t = time.time()
        cli.main(base + ["correlate"])
        print(f"== correlate done in {time.time() - t:.1f}s")
        import outlook_fixtures as FX
        (w / "outlook_in" / "third_party").mkdir(parents=True, exist_ok=True)
        FX.make_pestel(w / "outlook_in" / "Combined PESTEL.xlsx")
        FX.make_aurora(w / "outlook_in" / "third_party" / "Aurora Jan26.xlsx")
        FX.make_ci(w / "outlook_in" / "third_party" / "CI GB Power Curve Databook March 2026.xlsm")
        FX.make_bloomberg(w / "outlook_in" / "third_party" / "Bloomberg EnergyForwards_202601.xlsx")
        FX.make_template(w / "outlook_in" / "third_party" / "example.csv")
        for cmd in (["news", "--dry-run"], ["pestel"], ["forecast", "--to", "2030-12-31"], ["outlook"]):
            t = time.time()
            cli.main(base + cmd)
            print(f"== {' '.join(cmd)} done in {time.time() - t:.1f}s")
        check(w)
        check_forecast(w)
        check_outlook(w)
        check_pestel(w)
    if a.sync != "none":
        t = time.time()
        cli.main(base + ["sync"] + (["--full"] if a.skip_build else []))
        print(f"== sync ({a.sync}) done in {time.time() - t:.1f}s")
        if a.sync == "direct" and not a.skip_build:
            check_dedup(w, base, a.db_url)
    print(f"TOTAL {time.time() - t0:.1f}s")


def check_forecast(w: Path):
    """The forecast run exists, covers every scenario exactly 10 years past the last price, is in real money,
    has ordered bands and out-of-sample skill rows."""
    runs = sorted((w / "reports" / "forecast").glob("*/forecast_point.parquet"))
    assert runs, "forecast produced no output"
    fp = pd.read_parquet(runs[-1])
    assert set(fp["scenario"]) == {"central", "low_gas", "high_gas", "slow_build", "fast_build", "model_only"}
    import json
    meta = json.loads((runs[-1].parent / "run.json").read_text(encoding="utf-8"))
    prm = json.loads(meta["params_json"])
    as_of = pd.Timestamp(prm["as_of"])
    assert pd.to_datetime(fp["target_date"]).max() == as_of + pd.DateOffset(years=10), "10-year forward look"
    assert prm["money"] == f"real:{as_of.year}" and "data_health" in prm
    assert (fp["p10"] <= fp["p50"]).all() and (fp["p50"] <= fp["p90"]).all(), "bands must be ordered"
    first = fp[fp["scenario"] == "central"].sort_values("target_date").iloc[0]
    assert first["horizon_days"] == 1 and first["w_short"] > 0.99, "day 1 must be the short-term model's"
    sk = pd.read_parquet(runs[-1].parent / "forecast_skill.parquet")
    short = sk[sk["model"] == "short"].set_index("horizon_days")
    print(short[["mae", "mae_naive", "skill", "coverage80"]].round(3).to_string())
    # in the synthetic world price follows the previous day's gas and wind, so 1-day forecasts must have skill. The
    # synthetic relationships are straight lines, which suits ridge: gradient boosting alone (used up to 7 days since
    # 6 Dec 2026, as it is better on real prices) scores about 0.09 here against ridge's 0.11, hence 0.05
    assert short.loc[1, "skill"] > 0.05, "1-day forecast should beat no-change in the synthetic world"
    c = fp[fp["scenario"] == "central"]
    hi = fp[fp["scenario"] == "high_gas"]
    assert hi["p50"].iloc[-400:].mean() > c["p50"].iloc[-400:].mean(), "high-gas scenario must price higher"
    print("FORECAST CHECKS PASSED")


def check_pestel(w: Path):
    """PESTEL run written, items per category within bounds, adjustment in the forecast, model-only kept."""
    import json
    latest = json.loads((w / "lake" / "pestel" / "latest.json").read_text(encoding="utf-8"))
    d = Path(latest["run_dir"])
    items = pd.read_parquet(d / "items.parquet")
    sel = items[items["selected"] == 1]
    n = sel.groupby("category").size()
    assert len(n) == 6 and n.between(1, 12).all(), n
    assert (sel["kind"] != "bill").all(), "bill-only factors must never be selected"
    assert abs(sel.groupby("category")["weight"].sum() - 100).max() < 0.1
    run = sorted((w / "reports" / "forecast").glob("*/run.json"))[-1]
    p = json.loads(json.loads(run.read_text(encoding="utf-8"))["params_json"])
    assert p["pestel"]["included"] and p["pestel"]["run_uid"] == latest["run_uid"]
    fp = pd.read_parquet(run.parent / "forecast_point.parquet")
    c = fp[fp.scenario == "central"].set_index("target_date")["p50"]
    m = fp[fp.scenario == "model_only"].set_index("target_date")["p50"]
    assert len(m) == len(c) and (c.head(40) - m.head(40)).abs().max() < 1e-6, "no PESTEL effect in the first 45 days"
    dr = pd.read_parquet(run.parent / "forecast_driver.parquet")
    late = (c - m).tail(400)
    exp = dr[dr.scenario == "central"]["pestel_adj"].tail(12).mean()
    assert abs(late.mean() - exp) < max(1.0, abs(exp) * 0.25), (late.mean(), exp)
    print("PESTEL CHECKS PASSED", n.to_dict())


def check_outlook(w: Path):
    """Every model imported, values converted, the synthesis written; UKPP's own forecast untouched."""
    import json
    d = w / "lake" / "outlook"
    m = pd.read_parquet(d / "models.parquet")
    codes = set(m["code"])
    assert {"UKPP", "UKPP_MODEL", "ACTUAL"} <= codes, codes
    assert "PESTEL" not in codes, "the workbook's standalone PESTEL view was retired on 6 Dec 2026"
    assert not (d / "pestel_factor.parquet").exists() and not (d / "pestel_effect.parquet").exists()
    assert {"A_202601", "CI_202603", "BF_202601", "EC_202602"} <= codes, codes
    v = pd.read_parquet(d / "values.parquet")
    assert v["value_real"].notna().all()
    syn = pd.read_parquet(d / "synthesis.parquet")
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert len(syn) and syn["synthesis"].notna().all() and meta["cpi_to"], meta
    assert "UKPP_MODEL" not in meta["included"] and "UKPP" in meta["included"]
    runs = sorted((w / "reports" / "forecast").glob("*/forecast_point.parquet"))
    assert len(runs) == 1, "the outlook must not write or change forecast runs"
    print(syn.round(1).to_string(index=False))
    print(meta["status"])
    print("OUTLOOK CHECKS PASSED")


def check_dedup(w: Path, base: list, db_url: str):
    """A second source lists a REPD site under a slightly different name: the next sync stores it once."""
    from ukpp import db
    from ukpp.lake import Lake
    lake = Lake(w / "lake")
    path = w / "lake" / "projects" / "project.parquet"
    pj = pd.read_parquet(path)
    src = pj[(pj["_src"] == "REPD") & (pj["technology"] == "solar_pv") & pj["capacity_mw"].notna()].iloc[0]
    dup = src.copy()
    dup["id"] = int(src["id"]) ^ 0x5A5A5A5A
    dup["name"] = f"{src['name']} solar farm"
    dup["_src"] = "GEM_SOLAR"
    dup["source_record_id"] = "E2E-DUP"
    pj = pd.concat([pj, dup.to_frame().T.astype(pj.dtypes.to_dict())], ignore_index=True)
    pj.to_parquet(path, index=False)
    st = lake.state()
    st["touched_projects"] = ["GEM_SOLAR"]
    lake.save_state(st)
    conn = db.connect(db_url)

    def one(sql, args=()):
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()
    before = one("SELECT COUNT(*) FROM project")[0]
    cli.main(base + ["sync"])
    conn.commit()
    assert one("SELECT COUNT(*) FROM project WHERE id=%s", (int(dup["id"]),))[0] == 0, "duplicate stored"
    assert one("SELECT COUNT(*) FROM project")[0] == before, "project count changed"
    row = one("SELECT value_text FROM project_attribute WHERE project_id=%s AND attr_key='also_listed_as'", (int(src["id"]),))
    assert row and "E2E-DUP" in row[0], row
    conn.close()
    print("[ok] dedup: a near-duplicate from another source is merged into the REPD record at sync")


def check(w: Path):
    runs = sorted((w / "reports" / "analysis").glob("*/correlation_result.parquet"), key=lambda p: p.stat().st_mtime)
    res = pd.read_parquet(runs[-1])
    from ukpp.ids import series_id
    sid = {series_id(c): c for c in ["UK.GAS.SAP", "UK.WX.WINDPOWER", "UK.WX.HDD", "DECOY.RW", "UK.GEN.SHARE.WIND",
                                      "UK.WX.TEMP", "OIL.BRENT"]}
    full = res[res["window_code"] == "full"].copy()
    full["code"] = full["feature_series_id"].map(sid)

    def best(code, tf):
        d = full[(full["code"] == code) & (full["transform"] == tf)]
        return d.loc[d["pearson_r"].abs().idxmax()] if len(d) else None

    print("\n--- validation (full window) ---")
    for code in ("UK.GAS.SAP", "UK.WX.WINDPOWER", "UK.WX.HDD", "OIL.BRENT", "DECOY.RW"):
        for tf in ("level", "diff", "anom"):
            b = best(code, tf)
            if b is not None:
                print(f"{code:18} {tf:5} best lag {int(b.lag_days):4d}  r={b.pearson_r:+.3f}  q={b.q_value:.2e}")
    gas = best("UK.GAS.SAP", "diff")
    wind = best("UK.WX.WINDPOWER", "anom")
    decoy_diff = full[(full["code"] == "DECOY.RW") & (full["transform"].isin(["diff", "anom"]))]
    assert gas is not None and gas.q_value < 0.01 and gas.pearson_r > 0, "gas should be a significant positive driver"
    assert int(gas.lag_days) in (0, 1), f"gas effect is planted at lag 1 (diff peaks at 1, got {gas.lag_days})"
    assert wind is not None and wind.pearson_r < -0.2 and wind.q_value < 0.01, "wind should be strongly negative"
    sig_decoy = decoy_diff[decoy_diff["q_value"] < 0.05]
    print(f"decoy significant tests in diff/anom: {len(sig_decoy)} of {len(decoy_diff)} "
          f"(max |r| {decoy_diff['pearson_r'].abs().max():.3f})")
    assert len(sig_decoy) <= max(1, int(0.05 * len(decoy_diff))), "decoy should not be significant after FDR"
    # Granger with out-of-sample check: planted next-day gas effect found, decoy not
    gr = pd.read_parquet(Path(runs[-1]).parent / "granger_result.parquet")
    gr["code"] = gr["feature_series_id"].map(sid)
    print(gr.dropna(subset=["code"])[["code", "freq", "best_lag", "q_value", "oos_r2", "oos_p", "verdict"]].to_string(index=False))
    gv = gr.set_index("code")["verdict"]
    assert gv.get("UK.GAS.SAP") == "predictive", "planted next-day gas effect should be predictive out of sample"
    assert gv.get("DECOY.RW") != "predictive", "decoy must not be predictive"
    # project loaders: GOGET reserves must use remaining reserves, not in-place volumes
    pj = pd.read_parquet(w / "lake" / "projects" / "project.parquet")
    g = pj[pj["_src"] == "GEM_GOGET"]
    oil = pd.to_numeric(g["reserves_oil_mmbbl"], errors="coerce")
    print(f"GOGET fields {len(g)}, with oil reserves {int(oil.notna().sum())}, max {oil.max():.0f} mmbbl")
    assert len(g) == 600, "only the field-level main sheet should load (600 fields)"
    assert oil.notna().sum() > 0 and oil.max() <= 2000, "in-place volumes must be excluded"
    assert not pj["source_record_id"].astype(str).str.contains("IMO").any()
    print("VALIDATION PASSED")


if __name__ == "__main__":
    main()

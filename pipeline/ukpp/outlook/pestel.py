"""Phil's PESTEL price model (Combined PESTEL.xlsx, built Aug-Oct 2025), brought into UKPP.

The workbook holds, for each of the six PESTEL categories, ten factors with yearly (2026-2035) lower / most likely
/ upper price impacts in GBP/MWh, an importance trend and a relative importance weight (%), plus a 'Cost
Attribution' table (each category's share of what drives the wholesale price, by year), Model 1 (a low / base /
high band) and Model 2 (factor-weighted effects on a 2025 baseline, less an LNG-supply offset).

Use now: the starting factor set (names, categories, relative importance, 2025 views) of the live, news-weighted
PESTEL (pestel/engine.py, catalogue.py) - see `workbook_path`. The workbook lives in data/inbox/pestel.

Retired on 6 Dec 2026 (kept below for reference): the workbook's standalone price path on the Synthesis page, so
that there is one PESTEL, kept current by the news. Formerly:

1. **PESTEL model, as built** (`model_as_built`). Model 2 is recomputed from the factor rows exactly as the
   workbook does it:
       category effect(y) = sum over factors of weight% x |most likely| x most likely
       price(y)           = baseline + sum over categories of effect x attribution share(y) - LNG offset(y)
   and averaged with Model 1's expected value, as the 'Combined Models' sheet does. The check against the
   workbook's own cached results is reported on import.
   *Updated:* the GBP 80 baseline for 2025 was an assumption made in mid-2025; when the actual 2025 average is in
   the lake the whole path is shifted by (actual - 80) (config `outlook.pestel_rebase`, default on).

2. **PESTEL overlay on UKPP** (`overlay`). UKPP's own model already forecasts the effect of gas prices, the
   wind/solar/nuclear build-out and demand growth, so those factors are left out to avoid counting them twice
   (`CAPTURED`, editable in config). The rest - carbon pricing, legislation, market design, financing, climate
   impacts and so on - are added to the UKPP forecast as
       adjustment(y) = sum over categories of attribution share(y) x sum over uncaptured factors of
                       (weight / category weight total) x impact(y)
   for the lower, most likely and upper impacts. This is linear in the impacts: the workbook's
   weight x |impact| x impact squares the impact, so a GBP 6 factor counts 36x a GBP 1 one, which overstates the
   largest factors. Years before 2026 use 2026, after 2035 hold 2035 (as the workbook's 2050 extension does).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

CATEGORIES = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"]
BASIS = "real:2025"          # the workbook's "real 2025 GBP"
BASELINE_AS_BUILT = 80.0     # Model 2's 2025 baseline (sheet 'Model 2', R14)

# Factors whose price effect UKPP's quantitative model already forecasts (matched by name, case-insensitive).
CAPTURED = {
    "energy independence": "gas import dependence -> gas price model",
    "geopolitical tensions": "gas price shocks in the simulated gas path",
    "global energy price": "gas price model",
    "economic growth and energy demand": "demand growth assumption",
    "exchange rates": "gas is modelled in GBP (SAP)",
    "electric vehicle adoption": "demand growth assumption",
    "urbanization": "demand growth assumption",
    "energy consumption behavior": "demand growth assumption",
    "advancements in renewable energy": "wind/solar build-out from the project pipeline",
    "growth of renewables": "wind/solar build-out from the project pipeline",
    "nuclear power advancements": "nuclear units from the project database",
    "electric vehicle regulations": "demand growth assumption",
}


def _header_map(row) -> dict:
    out = {}
    for i, v in enumerate(row):
        if not isinstance(v, str):
            continue
        k = v.lower()
        if k.startswith("factor #"):
            out["no"] = i
        elif k == "factor":
            out["factor"] = i
        elif k == "year":
            out["year"] = i
        elif "trend" in k:
            out["trend"] = i
        elif k.startswith("lower"):
            out["lower"] = i
        elif "likely" in k:
            out["likely"] = i
        elif k.startswith("upper"):
            out["upper"] = i
        elif "importance" in k and "%" in k:
            out["weight"] = i
    return out


def workbook_path(cfg) -> Path | None:
    """`outlook.pestel_workbook` if set (absolute, or relative to the pipeline folder); else the newest .xlsx in
    data/inbox/pestel. Every source for the model lives under data/."""
    from ..config import PIPELINE_DIR
    raw = str(cfg.get("outlook", "pestel_workbook", default="") or "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (PIPELINE_DIR / p).resolve()
    folder = Path(cfg.inbox_dir) / "pestel"
    files = sorted((f for f in folder.glob("*.xlsx") if not f.name.startswith("~$")), key=lambda f: f.stat().st_mtime) \
        if folder.exists() else []
    return files[-1] if files else None


def read_workbook(path: str | Path) -> dict:
    """Factor rows, attribution shares, LNG offset, Model 1 and the workbook's own Model 2 results."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    rows = []
    for cat in CATEGORIES:
        sheet = next((s for s in wb.sheetnames if s.lower() in (cat.lower(), cat.lower()[:-3] + "y")), None)
        if sheet is None:                               # "Technological" vs "Technology"
            sheet = next((s for s in wb.sheetnames if s.lower().startswith(cat.lower()[:6]) and "graph" not in s.lower()), None)
        if sheet is None:
            raise ValueError(f"{Path(path).name}: no sheet for {cat}")
        hm = None
        for r in wb[sheet].iter_rows(max_col=8, values_only=True):
            if hm is None:
                m = _header_map(r)
                if {"factor", "year", "likely", "weight"} <= m.keys():
                    hm = m
                continue
            if r[hm["factor"]] is None or not isinstance(r[hm["year"]], (int, float)):
                continue
            num = lambda k: float(r[hm[k]]) if k in hm and isinstance(r[hm[k]], (int, float)) else np.nan
            rows.append({"category": cat, "factor": str(r[hm["factor"]]).strip(), "year": int(r[hm["year"]]),
                         "trend": str(r[hm["trend"]]).strip() if "trend" in hm and r[hm["trend"]] else None,
                         "lower": num("lower"), "likely": num("likely"), "upper": num("upper"), "weight": num("weight")})
    f = pd.DataFrame(rows)
    if f.empty:
        raise ValueError(f"{Path(path).name}: no PESTEL factor rows found")
    # factor numbers follow first appearance within each category (the sheets' own numbers have the odd slip)
    f["factor_no"] = f.groupby("category")["factor"].transform(
        lambda s: s.map({n: i + 1 for i, n in enumerate(dict.fromkeys(s))})).astype(int)
    f["captured_by"] = f["factor"].map(lambda n: next((v for k, v in CAPTURED.items() if k in n.lower()), None))

    def table(sheet, want_cols):
        if sheet not in wb.sheetnames:
            return pd.DataFrame()
        it = wb[sheet].iter_rows(values_only=True)
        for r in it:
            labels = [str(v).strip() if v is not None else "" for v in r]
            if any(w.lower() in [l.lower() for l in labels] for w in want_cols):
                idx = {l: i for i, l in enumerate(labels) if l}
                data = []
                for r2 in it:
                    yc = next((v for v in r2 if isinstance(v, (int, float)) and 2000 < v < 2100), None)
                    if yc is None:
                        if data:
                            break
                        continue
                    data.append({"year": int(yc), **{l: r2[i] for l, i in idx.items() if i < len(r2)}})
                return pd.DataFrame(data)
        return pd.DataFrame()

    attr = table("Cost Attribution", ["Political"])
    attr = attr[["year"] + [c for c in CATEGORIES if c in attr]].melt("year", var_name="category", value_name="share") \
        if len(attr) else pd.DataFrame(columns=["year", "category", "share"])
    attr["share"] = pd.to_numeric(attr["share"], errors="coerce")
    m1 = table("Model 1", ["Low (adj.)"])
    m1 = m1.rename(columns={"Low (adj.)": "low", "Base (adj.)": "base", "High (adj.)": "high", "Expected (real £2025)": "expected"})
    m1 = m1[[c for c in ("year", "low", "base", "high", "expected") if c in m1]]
    # Model 2: LNG offset (column 'LNG Impact'), baseline and the workbook's own results for the check
    lng, m2_book, baseline = {}, {}, BASELINE_AS_BUILT
    if "Model 2" in wb.sheetnames:
        ws = wb["Model 2"]
        hdr, rows2 = None, list(ws.iter_rows(values_only=True))
        for r in rows2:
            if r and any(isinstance(v, str) and v.strip() == "LNG Impact" for v in r):
                hdr = [str(v).strip() if v is not None else "" for v in r]
                continue
            if hdr and isinstance(r[0], (int, float)) and 2000 < r[0] < 2100:
                y = int(r[0])
                if "LNG Impact" in hdr and isinstance(r[hdr.index("LNG Impact")], (int, float)):
                    lng[y] = float(r[hdr.index("LNG Impact")])
                col = next((i for i, h in enumerate(hdr) if h.startswith("Model 2 Likely Real")), None)
                if col is not None and isinstance(r[col], (int, float)):
                    m2_book[y] = float(r[col])
            if r and any(isinstance(v, str) and v.strip() == "2025 Baseline" for v in r):
                i = next(i for i, v in enumerate(r) if isinstance(v, str) and v.strip() == "2025 Baseline")
                if i + 1 < len(r) and isinstance(r[i + 1], (int, float)):
                    baseline = float(r[i + 1])
    return {"factors": f, "attr": attr, "model1": m1, "lng": pd.Series(lng, dtype=float),
            "model2_book": pd.Series(m2_book, dtype=float), "baseline": baseline, "file": str(path)}


def _shares(attr: pd.DataFrame, years) -> pd.DataFrame:
    """Attribution share by year x category, years outside the table held at the nearest year."""
    p = attr.pivot_table(index="year", columns="category", values="share")
    return p.reindex(sorted(set(p.index) | set(years))).ffill().bfill().reindex(years)


def model_as_built(wbk: dict, years=range(2026, 2036)) -> pd.DataFrame:
    """Model 2 (recomputed), Model 1 and their average, real 2025 GBP. Columns: model2, model1, central, low, high."""
    f, years = wbk["factors"], list(years)
    eff = f.assign(e=f["weight"] / 100 * f["likely"].abs() * f["likely"]).groupby(["year", "category"])["e"].sum().unstack()
    eff = eff.reindex(years).reindex(columns=CATEGORIES).fillna(0.0)
    # the workbook also takes the LNG offset off the Economic total before attribution ('Economic'!U106 =
    # U104 - V106), as well as off the total; kept as built. (Its 2031 cell, =-V111, drops the Economic factors
    # altogether - a slip that is not reproduced, so 2031 differs from the workbook's cached figure.)
    eff["Economic"] = eff["Economic"] - wbk["lng"].reindex(years).fillna(0.0)
    sh = _shares(wbk["attr"], years)[CATEGORIES]
    m2 = wbk["baseline"] + (eff * sh).sum(axis=1) - wbk["lng"].reindex(years).fillna(0.0)
    out = pd.DataFrame({"model2": m2})
    m1 = wbk["model1"].set_index("year") if len(wbk["model1"]) else pd.DataFrame()
    if len(m1) and "expected" in m1:
        out["model1"] = m1["expected"].reindex(years).astype(float)
        out["central"] = out[["model1", "model2"]].mean(axis=1)
        ratio_lo = (m1["low"] / m1["base"]).reindex(years).astype(float)
        ratio_hi = (m1["high"] / m1["base"]).reindex(years).astype(float)
        out["low"], out["high"] = out["central"] * ratio_lo, out["central"] * ratio_hi
    else:
        out["central"] = out["model2"]
        out["low"] = out["high"] = np.nan
    out.index.name = "year"
    return out


def check(wbk: dict) -> pd.Series:
    """Recomputed Model 2 minus the workbook's own cached Model 2, by year (empty if the cache is missing)."""
    book = wbk["model2_book"]
    if book.empty:
        return pd.Series(dtype=float)
    return (model_as_built(wbk, years=list(book.index))["model2"] - book).round(3)


def overlay(wbk: dict, years) -> pd.DataFrame:
    """Adjustment to add to UKPP (real 2025 GBP) from the factors UKPP does not capture: lower/likely/upper."""
    f = wbk["factors"].copy()
    years = list(years)
    lo, hi = int(f["year"].min()), int(f["year"].max())
    tot_w = f[f["year"] == lo].groupby("category")["weight"].sum()
    f = f[f["captured_by"].isna()]
    out = {}
    for lev in ("lower", "likely", "upper"):
        g = f.assign(e=f["weight"] / f["category"].map(tot_w) * f[lev]).groupby(["year", "category"])["e"].sum().unstack()
        g = g.reindex(columns=CATEGORIES).fillna(0.0)
        sh = _shares(wbk["attr"], list(g.index))[CATEGORIES]
        s = (g * sh).sum(axis=1)
        out[lev] = s.reindex(range(lo, hi + 1)).reindex(sorted(set(years) | set(range(lo, hi + 1)))).ffill().bfill().reindex(years)
    df = pd.DataFrame(out)
    df.index.name = "year"
    return df


def category_effects(wbk: dict, years=None) -> pd.DataFrame:
    """Per year and category: the overlay contribution (likely) and the share, for the portal's chart."""
    f = wbk["factors"]
    years = years or sorted(f["year"].unique())
    tot_w = f[f["year"] == f["year"].min()].groupby("category")["weight"].sum()
    g = f[f["captured_by"].isna()]
    e = g.assign(e=g["weight"] / g["category"].map(tot_w) * g["likely"]).groupby(["year", "category"])["e"].sum().unstack()
    e = e.reindex(years).reindex(columns=CATEGORIES).fillna(0.0) * _shares(wbk["attr"], years)[CATEGORIES]
    return e.stack().rename("effect").reset_index()

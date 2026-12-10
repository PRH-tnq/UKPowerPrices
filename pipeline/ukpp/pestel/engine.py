"""Live PESTEL analysis: news-weighted factors, scored against UKPP's own assumptions, fed into the forecast.

Each run (`ukpp pestel`, part of Update all data, before the forecast):

1. Catalogue: the workbook's 60 factors + reviewed additions + factors the news keeps naming (catalogue.py).
2. Mapping: relevant news articles of the last 400 days are linked to a factor (mapping.py).
3. Loudness: each factor's news weight = sum over its articles of
       0.5 ** (age_days / half_life) x relevance x strength x confidence / 2 / (articles mapped that week)
   (half-life 120 days). Dividing by the week's volume stops a bulk import or a busy feed from outweighing
   quieter but more recent weeks.
   A category's share = its factors' loudness + a small equal floor, over the total.
4. Items per category: n = share x total_items (36), at least 2 and at most 12. The loudest wholesale factors
   (kind level or risk) are selected; bill-only factors are listed but never selected.
5. Weights within a category: 60% news loudness share + 40% the workbook's relative importance (new factors take
   the category median), normalised to 100%.
6. Scores: for each selected factor, yearly lower / most likely / upper effect on the GB baseload price, in real
   GBP/MWh, **as a change from UKPP's own forecast** (which already includes the gas price model, the wind/solar/
   nuclear pipeline and 1% demand growth). Claude rescores a category when it has new news (3+ strong
   articles since its last scoring), a newly selected factor, or scores older than `rescore_days`; otherwise the
   last scores are kept. Risk factors have most likely 0: they widen the range, not the centre.
   Stability (_stabilise): the score used is the average of the last 3 scorings, and without new strong evidence
   a factor's most likely value moves at most GBP 3/MWh per rescoring.
   Without an API key: covered factors 0, other workbook factors at half their 2025 workbook view, new factors 0.
7. Aggregate:
       credibility c = 0.5 + 0.5 x weight / largest weight in the category
       adjustment(year) = sum over selected factors of c x most likely
       band up(year)    = sqrt(sum of (c x (upper - most likely))^2);  band down likewise
   The forecast adds the adjustment to its long-term part (fading in from day 45 to 90), capped at 35% of the
   model's price, and widens its 10-90% band by the PESTEL band (combined in quadrature).

Output: data/lake/pestel/runs/<uid>/{items,scores,cat_year,totals}.parquet + run.json; latest.json points at it.
"""
from __future__ import annotations

import json
import math
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..llm_prices import cost as cost_usd
from ..runlog import log
from . import mapping as MP
from .catalogue import CATEGORIES, Catalogue



def _cfg(cfg, k, d):
    return cfg.get("pestel", k, default=d)


# ------------------------------------------------------------------------------------------------ loudness
def loudness(lake, items: list[dict], half_life: float, window_days: int, as_of: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per item: loudness, article count, net direction; and the scored evidence rows."""
    from ..news.store import NewsStore
    st = NewsStore(lake.root)
    m = MP.MapStore(lake.root).read()
    if m.empty:
        return pd.DataFrame(columns=["key", "loudness", "n_articles", "net_effect"]), pd.DataFrame()
    lab = st.labels()[["uid", "relevance", "confidence", "reasoning"]]
    art = st.articles()[["uid", "pub_date", "title", "source", "url"]]
    d = m.merge(lab, on="uid").merge(art, on="uid")
    d["pub_date"] = pd.to_datetime(d["pub_date"])
    d = d[(d["pub_date"] <= as_of) & (d["pub_date"] >= as_of - pd.Timedelta(days=window_days))]
    # new factors named by the news: attach to the catalogue entry with that name (added by run())
    from .catalogue import slug
    newk = d["item_key"].isna() & d["new_name"].notna() & d["new_category"].notna()
    d.loc[newk, "item_key"] = [slug(c, n) for c, n in zip(d.loc[newk, "new_category"], d.loc[newk, "new_name"])]
    d = d[d["item_key"].notna()]
    age = (as_of - d["pub_date"]).dt.days.clip(lower=0)
    d["w"] = 0.5 ** (age / half_life) * d["relevance"].astype(float) * d["strength"].astype(float) * d["confidence"].astype(float) / 2
    # collection volume varies a hundredfold between weeks (a bulk import, then a few RSS items a day), so each
    # week's articles share one unit of weight: loudness measures what the news was about, not how much was collected
    wk = d["pub_date"].dt.to_period("W")
    d["w"] = d["w"] / wk.map(wk.value_counts()).astype(float)
    g = d.groupby("item_key").agg(loudness=("w", "sum"), n_articles=("uid", "size"),
                                  net_effect=("effect", lambda s: float(np.mean(s))))
    return g.reset_index().rename(columns={"item_key": "key"}), d


def select(items: list[dict], loud: pd.DataFrame, total_items: int, min_items: int, max_items: int) -> pd.DataFrame:
    """Item table with category share, selection, rank and weight."""
    t = pd.DataFrame(items)
    t = t.merge(loud, on="key", how="left").fillna({"loudness": 0.0, "n_articles": 0, "net_effect": 0.0})
    wb = t[(t["kind"] != "bill")]
    cat_l = wb.groupby("category")["loudness"].sum().reindex(CATEGORIES).fillna(0.0)
    floor = 0.05 * max(cat_l.sum(), 1e-9)            # a little room for quiet categories
    share = (cat_l + floor) / (cat_l + floor).sum()
    n = (share * total_items).round().clip(min_items, max_items).astype(int)
    rows = []
    for c in CATEGORIES:
        part = t[t["category"] == c].copy()
        prior_med = part["prior_weight"].dropna().median() if part["prior_weight"].notna().any() else 10.0
        part["prior"] = part["prior_weight"].fillna(prior_med)
        mx = part["loudness"].max() or 1.0
        part["rank_score"] = part["loudness"] / mx + 0.15 * part["prior"] / 100
        cand = part[part["kind"] != "bill"].sort_values(["rank_score", "prior"], ascending=False)
        chosen = set(cand.head(int(n[c]))["key"])
        part["selected"] = part["key"].isin(chosen).astype(int)
        sel = part[part["selected"] == 1]
        ls = sel["loudness"].sum()
        ps = sel["prior"].sum()
        w = 0.6 * (sel["loudness"] / ls if ls > 0 else 1 / max(len(sel), 1)) + 0.4 * (sel["prior"] / ps if ps > 0 else 1 / max(len(sel), 1))
        part["weight"] = 0.0
        part.loc[sel.index, "weight"] = (100 * w / w.sum()).round(2) if len(sel) else 0.0
        part = part.sort_values(["selected", "weight", "loudness"], ascending=False)
        part["rank_no"] = range(1, len(part) + 1)
        part["share"] = float(share[c])
        part["n_items"] = int(n[c])
        rows.append(part)
    out = pd.concat(rows, ignore_index=True)
    wmax = out[out["selected"] == 1].groupby("category")["weight"].transform("max")
    out["credibility"] = 0.0
    out.loc[out["selected"] == 1, "credibility"] = (0.5 + 0.5 * out.loc[out["selected"] == 1, "weight"] / wmax).round(3)
    return out


# ------------------------------------------------------------------------------------------------- scoring
SCORE_SYSTEM = """You are a senior analyst of the Great Britain (GB) wholesale electricity market, maintaining a PESTEL
analysis that adjusts a quantitative price forecast (UKPP). For each factor given, estimate its effect on the annual
average GB day-ahead baseload price, in real GBP/MWh of {ref_year} money, for each year listed, AS A CHANGE FROM
UKPP'S OWN FORECAST - not the factor's total effect.

UKPP's long-term model already includes: the GB gas price (SAP), following the market's forward curve where one is
available and then returning towards its recent real average, with gas setting the price in most hours; the wind,
solar and nuclear build-out from the project pipeline (including Hinkley Point C and AGR closures) plus rooftop solar;
demand following NESO's Future Energy Scenarios; the seasonal pattern; {carbon_line}. It does NOT include: how long a
supply shock lasts beyond normal mean reversion or what forwards price, the global LNG supply cycle, market-design or
interconnector-access changes, specific demand step-changes beyond FES (e.g. data-centre clusters), policy not in the
project database. Its exact assumptions are in the table below. Score only what UKPP misses. If UKPP already covers a
factor fully, score 0.

kind: "level" if the factor shifts the central price; "risk" if it mainly adds uncertainty (shocks, volatility,
weather) - for risk factors set most likely to 0 and use lower/upper for the plausible range. Keep values realistic:
the whole GB baseload price is typically GBP 60-130/MWh; a single factor rarely moves the annual average by more than
GBP 10-20/MWh, except a major supply shock. lower <= likely <= upper. Base your judgement on the evidence; list the
ids of the evidence items that matter most in "evidence" only - never write ids such as e1 in the rationale, which is
read by people who do not see the ids.

How to write the rationale (it is printed in a report for general readers): use plain British English, conversational
but formal, in one to three short full sentences. Avoid jargon and obscure words. Do not use colons or semicolons;
start a new sentence instead. Spell out every acronym in full the first time it is used, with the short form in
brackets after it, for example "liquefied natural gas (LNG)". Do not mention evidence ids, the scoring process or who
wrote the text.

Reply with ONLY a JSON object:
{{"items": [{{"key": "<factor key>", "kind": "level"|"risk", "confidence": 1|2|3,
  "scores": {{"<year>": [lower, likely, upper], ...every year listed...}},
  "rationale": "<at most 40 words>", "evidence": ["e1", "e7", ...]}}]}}"""


def _carbon_line(cfg) -> str:
    """What the latest forecast assumed about carbon, for the scoring prompt."""
    try:
        from ..outlook.run import _latest_forecast
        _, meta = _latest_forecast(cfg)
        c = json.loads(meta.get("params_json") or "{}").get("carbon") or {}
        if c.get("included"):
            return (f"the carbon cost of gas plants (UK ETS + Carbon Price Support, about GBP "
                    f"{c.get('gbp_per_t') or c.get('gbp_per_t_now')}/tCO2, {c.get('path')})")
    except Exception:
        pass
    return "NOT carbon prices or their changes (no carbon data in the model)"


def _context(cfg, years) -> str:
    """UKPP's model-only central path for the prompt."""
    try:
        from ..outlook.run import _latest_forecast
        fdir, meta = _latest_forecast(cfg)
        dr = pd.read_parquet(fdir / "forecast_driver.parquet")
        c = dr[dr["scenario"] == "central"].copy()
        c["y"] = pd.to_datetime(c["month"]).dt.year
        a = c.groupby("y").agg(price=("price_p50", "mean"), gas=("gas_p50", "mean"), lc=("lowcarbon", "mean"),
                               wind=("wind_gw", "mean"), solar=("solar_gw", "mean"), nuc=("nuclear_gw", "mean"))
        a = a[a.index.isin(years)]
        p = json.loads(meta.get("params_json") or "{}")
        lines = [f"UKPP model-only central path (forecast {meta.get('started_at', '')[:10]}, prices to {p.get('as_of')}):",
                 "year | baseload GBP/MWh | gas GBP/MWh(th) | low-carbon share | wind GW | solar GW | nuclear GW"]
        lines += [f"{y} | {r.price:.0f} | {r.gas:.0f} | {r.lc:.0%} | {r.wind:.0f} | {r.solar:.0f} | {r.nuc:.1f}" for y, r in a.iterrows()]
        lr = (p.get("fundamentals") or {}).get("gas_long_run")
        if lr:
            lines.append(f"Gas long-run level in the model: {lr:.0f} GBP/MWh(th), real.")
        ga = p.get("gas_anchor") or {}
        lines.append(f"Gas path anchored to: {ga.get('source', 'none')}.")
        dm = p.get("demand") or {}
        if dm.get("source"):
            lines.append(f"Demand: {dm['source']}.")
        return "\n".join(lines)
    except Exception as e:                          # no forecast yet
        return f"(UKPP forecast not available: {type(e).__name__})"


def _s(v):
    """A text field from a DataFrame row: None for missing/NaN."""
    return v if isinstance(v, str) and v else None


def _d(v):
    return v if isinstance(v, dict) else {}


def _item_block(r, ev: pd.DataFrame, years, prev: pd.DataFrame, eid: dict) -> str:
    lines = [f"- key {r.key} | {r.name} | prior kind {r.kind} | news weight {r.weight:.0f}% of category | "
             f"{int(r.n_articles)} articles, net effect {r.net_effect:+.2f}" + (f" | UKPP covers: {_s(r.covers)}" if _s(r.covers) else "")]
    wbs = {int(k): v for k, v in _d(r.workbook_scores).items()}
    if wbs:
        ys = sorted(wbs)
        lines.append("  2025 workbook view (standalone, not relative to UKPP): "
                     + ", ".join(f"{y} {wbs[y][1]:+.0f}" for y in (ys[0], ys[len(ys) // 2], ys[-1])))
    p = prev[prev["key"] == r.key]
    if len(p):
        pp = p.set_index("year")
        lines.append("  last scores (likely): " + ", ".join(f"{y} {pp.loc[y, 'likely']:+.1f}" for y in years[::3] if y in pp.index))
    e = ev[ev["item_key"] == r.key].sort_values("w", ascending=False).head(10)
    for x in e.itertuples():
        k = f"e{len(eid) + 1}"
        eid[k] = x.uid
        lines.append(f"  {k} | {x.pub_date:%Y-%m-%d} | {x.source} | {x.title[:150]} | effect {['down', 'none', 'up'][int(x.effect) + 1]}, "
                     f"strength {int(x.strength)}, lasts ~{int(x.persistence_months)} months")
    return "\n".join(lines)


_ID = r"(?:e\d+|recent news)"     # "recent news" too: older runs saved "(recent news-recent news)" in place of ids
_IDS = _ID + r"(?:\s*(?:,|;|&|/|and|or|to|-|\u2013|\u2014)\s*" + _ID + r")*"     # e1, e4 and e5 / e7-e9 / e3 to e6
_EIDS_PAREN = re.compile(r"\s*\((?:see\s+)?" + _IDS + r"\)", re.I)     # "(e1,e4,e5)", "(see e3)": dropped
_EIDS_BARE = re.compile(r"\b" + _IDS + r"\b", re.I)          # "e2 and e7 point to...": "recent news"


def clean_rationale(text) -> str:
    """Drop evidence ids from a rationale: they mean nothing to a reader who does not see the list."""
    if not isinstance(text, str):
        return text
    t = _EIDS_BARE.sub(lambda m: "Recent news" if m.group(0)[0].isupper() else "recent news", _EIDS_PAREN.sub("", text))
    t = re.sub(r"\s+([,.;:)])", r"\1", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def fit_rationale(text, limit: int = 600) -> str:
    """Keep a rationale within the database column (600 characters) without cutting a sentence in half: if it is
    too long, end it at the last full stop that fits. Until 10 Dec 2026 rationales were cut at 400 characters,
    mid-word, and printed that way in the report."""
    t = clean_rationale(text) if isinstance(text, str) else ""
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "."


def _parse_scores(text: str, keys: set, years, eid: dict) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0)) if m else {}
    out = {}
    for it in data.get("items", []):
        k = it.get("key")
        if k not in keys:
            continue
        sc, last = {}, None
        for y in years:
            v = (it.get("scores") or {}).get(str(y))
            if isinstance(v, (list, tuple)) and len(v) == 3 and all(isinstance(x, (int, float)) for x in v):
                lo, li, up = sorted(float(np.clip(x, -60, 80)) for x in v)
                li = float(np.clip(float(v[1]), lo, up))
                last = (lo, li, up)
            if last is not None:
                sc[y] = last
        if not sc:
            continue
        first = sc[min(sc)]
        sc = {y: sc.get(y, first) for y in years}
        kind = "risk" if it.get("kind") == "risk" else "level"
        if kind == "risk":
            sc = {y: (min(lo, 0.0), 0.0, max(up, 0.0)) for y, (lo, li, up) in sc.items()}
        out[k] = {"kind": kind, "confidence": int(it.get("confidence") or 2) if str(it.get("confidence")).isdigit() else 2,
                  "rationale": fit_rationale(str(it.get("rationale", ""))), "scores": sc,
                  "evidence": [eid[e] for e in it.get("evidence", []) if e in eid][:8]}
    return out


def _fallback_scores(r, years) -> dict:
    wbs = {int(k): v for k, v in _d(r.workbook_scores).items()}
    if _s(r.covers) or not wbs or r.kind == "risk":
        band = 2.0 + abs(r.net_effect) * 3
        sc = {y: (-band, 0.0, band) for y in years}
    else:
        ys = sorted(wbs)
        sc = {y: tuple(0.5 * v for v in wbs[min(ys, key=lambda z: abs(z - y))]) for y in years}
    return {"kind": r.kind if r.kind in ("level", "risk") else "level", "confidence": 1,
            "rationale": "No API key: half the 2025 workbook view, or zero where UKPP covers the factor.",
            "scores": sc, "evidence": []}


# ---------------------------------------------------------------------------------------------------- run
def _baseline(cfg) -> str | None:
    """Which UKPP model the latest forecast used (its long-term model), to notice when the baseline changes."""
    try:
        from ..outlook.run import _latest_forecast
        _, meta = _latest_forecast(cfg)
        return json.loads(meta.get("params_json") or "{}").get("long_model", "monthly")
    except Exception:
        return None


def _stabilise(nr: pd.DataFrame, prev: pd.DataFrame, pdir: Path, ev: pd.DataFrame, max_step: float,
               n_smooth: int, rebase: bool = False) -> pd.DataFrame:
    """Damp scoring noise. Claude's raw scores are kept in scores_history.parquet; the score used is the average of
    the last `n_smooth` scorings of that factor and year. If the factor has no new strong evidence (strength 2+)
    since it was last scored, its most-likely value may move at most `max_step` GBP/MWh from the previous one (the
    range moves with it). Rule-based scores (no API key) are used as they are. `rebase` (UKPP's model changed):
    scorings made against the old model are not averaged in and moves are not capped."""
    hpath = pdir / "scores_history.parquet"
    hist = pd.read_parquet(hpath) if hpath.exists() else pd.DataFrame(
        columns=["key", "year", "lower", "likely", "upper", "scored_at", "model"])
    claude = nr[nr["model"] != "rules"]
    if claude.empty:
        return nr
    if rebase and len(hist):
        hist = hist.assign(old_baseline=True)                 # kept for the record, never averaged again
    hist = pd.concat([hist, claude[["key", "year", "lower", "likely", "upper", "scored_at", "model"]].assign(old_baseline=False)],
                     ignore_index=True)
    hist["scored_at"] = pd.to_datetime(hist["scored_at"])
    hist["old_baseline"] = hist["old_baseline"].fillna(False).astype(bool)
    hist.to_parquet(hpath, index=False)
    h = hist[~hist["old_baseline"]].sort_values("scored_at").groupby(["key", "year"]).tail(n_smooth)
    avg = h.groupby(["key", "year"])[["lower", "likely", "upper"]].mean()
    pv = prev.set_index(["key", "year"]) if len(prev) else None
    fresh = {}
    if len(ev) and len(prev):
        last = pd.to_datetime(prev.groupby("key")["scored_at"].max())
        e = ev[ev["strength"] >= 2].copy()
        e["mapped_at"] = pd.to_datetime(e["mapped_at"])
        e = e[e["item_key"].isin(last.index)]
        fresh = (e["mapped_at"] > e["item_key"].map(last)).groupby(e["item_key"]).sum().to_dict()
    out = nr.copy()
    for i, r in out.iterrows():
        if r["model"] == "rules" or (r["key"], r["year"]) not in avg.index:
            continue
        lo, li, up = (float(avg.at[(r["key"], r["year"]), c]) for c in ("lower", "likely", "upper"))
        if not rebase and pv is not None and (r["key"], r["year"]) in pv.index and not fresh.get(r["key"], 0):
            old = float(pv.at[(r["key"], r["year"]), "likely"])
            d = float(np.clip(li - old, -max_step, max_step)) - (li - old)
            lo, li, up = lo + d, li + d, up + d
        out.loc[i, ["lower", "likely", "upper"]] = [round(lo, 2), round(li, 2), round(up, 2)]
    return out


def run(cfg, lake, force: bool = False) -> dict:
    from ..news.label import api_key
    from ..outlook import pestel as WB
    started = datetime.utcnow()
    as_of = pd.Timestamp.today().normalize()
    pdir = Path(lake.root) / "pestel"
    pdir.mkdir(parents=True, exist_ok=True)
    half_life = float(_cfg(cfg, "half_life_days", 120))
    window = int(_cfg(cfg, "window_days", 400))
    msgs = []

    # 1. catalogue
    wf = None
    wb_path = WB.workbook_path(cfg)
    if wb_path and Path(wb_path).exists():
        try:
            wf = WB.read_workbook(wb_path)["factors"]
        except Exception as e:
            msgs.append(f"workbook not read ({type(e).__name__}); using the saved catalogue")
    cat = Catalogue(lake.root)
    items = cat.load(wf)

    # 2. mapping (adds new factors the news names)
    mres = MP.run(cfg, lake, items, window_days=window)
    if mres.get("error"):
        msgs.append(f"UKPP model news mapping failed ({mres['error']}); news mapped by category rules instead")
    m = MP.MapStore(lake.root).read()
    newm = m[m["item_key"].isna() & m["new_name"].notna() & m["new_category"].notna()]
    if len(newm):
        cnt = newm.groupby(["new_category", "new_name"]).agg(n=("uid", "size"), kind=("new_kind", "first"))
        for (c, nme), r in cnt.iterrows():
            if r["n"] >= int(_cfg(cfg, "new_factor_min_articles", 3)):
                before = len(items)
                cat.add(items, c, nme, r["kind"] or "level")
                if len(items) > before:
                    msgs.append(f"new factor from the news: {c} - {nme} ({int(r['n'])} articles)")
    cat.save(items)

    # 3-5. loudness, selection, weights
    loud, ev = loudness(lake, items, half_life, window, as_of)
    tab = select(items, loud, int(_cfg(cfg, "total_items", 36)), int(_cfg(cfg, "min_items", 2)), int(_cfg(cfg, "max_items", 12)))

    # 6. scores. If UKPP's model itself has changed since the last scoring (e.g. the monthly model replaced by the
    # hourly one), every score was judged against a baseline that no longer exists: rescore everything, without
    # the smoothing over old scorings or the cap on moves.
    base_now, base_path = _baseline(cfg), pdir / "baseline.json"
    base_was = (json.loads(base_path.read_text(encoding="utf-8")).get("method") if base_path.exists()
                else "monthly" if (pdir / "scores_latest.parquet").exists() else None)   # scores before tracking began
    rebase = bool(base_now and base_was and base_now != base_was)
    if rebase:
        force = True
        msgs.append(f"UKPP's model changed ({base_was} -> {base_now}): every category rescored against the new baseline")
    elif base_now and not base_was:
        base_path.write_text(json.dumps({"method": base_now}), encoding="utf-8")
    y0 = as_of.year + (1 if as_of.month >= 10 else 0)
    years = list(range(y0, y0 + 10))
    spath = pdir / "scores_latest.parquet"
    prev = pd.read_parquet(spath) if spath.exists() else pd.DataFrame(columns=["key", "category", "year", "lower", "likely", "upper",
                                                                                "kind", "confidence", "rationale", "evidence", "scored_at", "model"])
    if len(prev):
        prev["scored_at"] = pd.to_datetime(prev["scored_at"])
    key = api_key(cfg)
    model = _cfg(cfg, "score_model", "claude-sonnet-5-5")
    rescore_days = float(_cfg(cfg, "rescore_days", 3))
    min_new = int(_cfg(cfg, "rescore_min_articles", 3))
    usage = {"in": 0, "out": 0}
    new_rows, scored_cats = [], []
    sel = tab[tab["selected"] == 1]
    for c in CATEGORIES:
        part = sel[sel["category"] == c]
        if part.empty:
            continue
        pc = prev[prev["key"].isin(part["key"])]
        last = pc["scored_at"].max() if len(pc) else None
        missing = [k for k in part["key"] if not ((prev["key"] == k) & prev["year"].isin(years)).any()]
        fresh = 0
        if last is not None and len(ev):
            fresh = int(((ev["item_key"].isin(part["key"])) & (pd.to_datetime(ev["mapped_at"]) > last) & (ev["strength"] >= 2)).sum())
        stale = last is None or (pd.Timestamp.utcnow().tz_localize(None) - last).days >= rescore_days
        if not (force or missing or stale or fresh >= min_new):
            continue
        if not key and not missing:
            continue                    # without a key, never replace scores Claude made earlier
        res = {}
        if key:
            eid = {}
            blocks = "\n".join(_item_block(r, ev if len(ev) else pd.DataFrame(columns=["item_key"]), years, prev, eid)
                               for r in part.itertuples())
            user = (f"{_context(cfg, years)}\n\nCategory: {c}. Years to score: {', '.join(map(str, years))}.\n"
                    f"Factors and their recent evidence:\n{blocks}")
            import anthropic
            client = anthropic.Anthropic(api_key=key, max_retries=4)
            for attempt in range(3):
                try:
                    use = model if attempt < 2 else cfg.get("news", "label_model", default="claude-haiku-5-5")
                    msg = client.messages.create(model=use, max_tokens=12000,
                                                 system=SCORE_SYSTEM.format(ref_year=as_of.year, carbon_line=_carbon_line(cfg)),
                                                 messages=[{"role": "user", "content": user}])
                    usage["in"] += msg.usage.input_tokens
                    usage["out"] += msg.usage.output_tokens
                    res = _parse_scores("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"),
                                        set(part["key"]), years, eid)
                    if res:
                        break
                except anthropic.AuthenticationError as e:
                    msgs.append(f"The UKPP model's API key was refused ({str(e)[:80]}); {c} kept its previous scores")
                    break
                except Exception as e:
                    log.warning("pestel score %s: %s", c, str(e)[:160])
                    time.sleep(4 * (attempt + 1))
            if not res:
                msgs.append(f"{c}: UKPP model scoring failed, previous scores kept (rules for factors never scored)")
        for r in part.itertuples():
            s = res.get(r.key)
            if s is None and r.key not in missing:
                continue                                         # keep the previous scores
            s = s or _fallback_scores(r, years)
            for y, (lo, li, up) in s["scores"].items():
                new_rows.append({"key": r.key, "category": c, "year": y, "lower": lo, "likely": li, "upper": up,
                                 "kind": s["kind"], "confidence": s["confidence"], "rationale": s["rationale"],
                                 "evidence": json.dumps(s["evidence"]), "scored_at": datetime.utcnow(),
                                 "model": model if res.get(r.key) else "rules"})
        scored_cats.append(c)
    if new_rows:
        nr = _stabilise(pd.DataFrame(new_rows), prev, pdir, ev, float(_cfg(cfg, "max_step_without_news", 3.0)),
                        int(_cfg(cfg, "smooth_scorings", 3)), rebase=rebase)
        if rebase and (nr["model"] != "rules").any():
            base_path.write_text(json.dumps({"method": base_now}), encoding="utf-8")   # done: Claude rescored
        prev = prev[~prev["key"].isin(set(nr["key"]))]
        prev = pd.concat([prev, nr], ignore_index=True)
        prev.to_parquet(spath, index=False)

    if len(prev):
        prev[["lower", "likely", "upper"]] = prev[["lower", "likely", "upper"]].astype(float)
        prev["year"] = prev["year"].astype(int)
    # 7. aggregate (selected items only, scored years)
    sc = prev[prev["key"].isin(sel["key"]) & prev["year"].isin(years)].merge(
        sel[["key", "credibility", "weight", "name"]], on="key")
    sc["eff_lo"], sc["eff_li"], sc["eff_up"] = (sc["credibility"] * sc[x] for x in ("lower", "likely", "upper"))
    cy = sc.groupby(["category", "year"]).agg(lower=("eff_lo", "sum"), likely=("eff_li", "sum"), upper=("eff_up", "sum"),
                                              n_items=("key", "nunique")).reset_index()
    cy = cy.merge(tab.groupby("category")["share"].first().reset_index(), on="category")
    tot = sc.assign(du=(sc["eff_up"] - sc["eff_li"]) ** 2, dd=(sc["eff_li"] - sc["eff_lo"]) ** 2).groupby("year").agg(
        adj=("eff_li", "sum"), du=("du", "sum"), dd=("dd", "sum")).reset_index()
    tot["band_up"], tot["band_down"] = np.sqrt(tot.pop("du")), np.sqrt(tot.pop("dd"))
    meta_kind = prev.drop_duplicates("key", keep="last").set_index("key")
    tab["kind_scored"] = tab["key"].map(meta_kind["kind"]) if len(meta_kind) else None
    tab["rationale"] = tab["key"].map(meta_kind["rationale"]).map(clean_rationale) if len(meta_kind) else None
    tab["evidence"] = tab["key"].map(meta_kind["evidence"]) if len(meta_kind) else None
    tab["confidence"] = tab["key"].map(meta_kind["confidence"]) if len(meta_kind) else None
    tab["scored_by"] = tab["key"].map(meta_kind["model"]) if len(meta_kind) else None

    # evidence titles for the page (top 5 per selected item)
    evid = {}
    if len(ev):
        for k, g in ev[ev["item_key"].isin(sel["key"])].sort_values("w", ascending=False).groupby("item_key"):
            evid[k] = [{"d": f"{x.pub_date:%Y-%m-%d}", "t": x.title[:160], "s": x.source, "u": x.url,
                        "e": int(x.effect)} for x in g.head(5).itertuples()]
    tab["top_news"] = tab["key"].map(lambda k: json.dumps(evid.get(k, [])))

    uid = str(uuid.uuid4())
    out = pdir / "runs" / uid
    out.mkdir(parents=True, exist_ok=True)
    keep = ["key", "category", "name", "kind", "kind_scored", "origin", "covers", "selected", "rank_no", "weight", "credibility",
            "loudness", "n_articles", "net_effect", "share", "n_items", "rationale", "evidence", "top_news", "confidence", "scored_by"]
    tab[keep].to_parquet(out / "items.parquet", index=False)
    sc[["key", "category", "year", "lower", "likely", "upper"]].to_parquet(out / "scores.parquet", index=False)
    cy.to_parquet(out / "cat_year.parquet", index=False)
    tot.to_parquet(out / "totals.parquet", index=False)
    cost = cost_usd(model, usage)
    shares = tab.groupby("category")[["share", "n_items"]].first()
    t5 = tot.set_index("year")["adj"]
    summary = (f"PESTEL {as_of:%d-%m-%Y}: {int(sel.shape[0])} factors selected from {len(items)} "
               + "(" + ", ".join(c[:4] + " " + str(int(shares.loc[c, "n_items"])) for c in CATEGORIES if c in shares.index) + "); "
               + "rescored " + (", ".join(scored_cats) or "none") + "; adjustment to UKPP "
               + ", ".join(f"{y} {v:+.1f}" for y, v in t5.items() if y in (years[0], years[3], years[-1])) + " GBP/MWh.")
    meta = {"run_uid": uid, "created_at": started.strftime("%Y-%m-%d %H:%M:%S"), "as_of": str(as_of.date()), "years": years,
            "method": model if key else "rules", "rescored": scored_cats, "n_catalogue": len(items),
            "n_selected": int(sel.shape[0]), "n_articles": int(len(ev)), "mapping": mres, "cost_usd": round(cost + mres.get("cost", 0), 3),
            "half_life_days": half_life, "window_days": window, "summary": summary, "messages": msgs,
            "shares": {c: {"share": float(shares.loc[c, "share"]), "n_items": int(shares.loc[c, "n_items"])} for c in shares.index}}
    (out / "run.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
    (pdir / "latest.json").write_text(json.dumps({"run_dir": str(out), "run_uid": uid}), encoding="utf-8")
    st = lake.state()
    st.setdefault("pestel_pending", []).append(str(out))
    lake.save_state(st)
    log.info("pestel: %s (spend about $%.2f)", summary, meta["cost_usd"])
    return {"meta": meta, "items": tab, "totals": tot, "cat_year": cy}


def latest_totals(lake) -> tuple[pd.DataFrame | None, dict]:
    """(totals by year: adj, band_up, band_down; run meta) of the latest run, or (None, {})."""
    p = Path(lake.root) / "pestel" / "latest.json"
    if not p.exists():
        return None, {}
    j = json.loads(p.read_text(encoding="utf-8"))
    d = Path(lake.root) / "pestel" / "runs" / str(j.get("run_uid", ""))       # independent of where the lake lives
    if not (j.get("run_uid") and (d / "totals.parquet").exists()):
        d = Path(j["run_dir"])
    if not (d / "totals.parquet").exists():
        return None, {}
    return pd.read_parquet(d / "totals.parquet"), json.loads((d / "run.json").read_text(encoding="utf-8"))

"""Link labelled news articles to PESTEL factors.

Every article the news labeller judged relevant to GB power (relevance >= 1) within the window is assigned to one
catalogue factor - or to a new factor when none fits - with its likely effect on the GB wholesale price, how
strong it is and how long it lasts. Claude does this 25 articles to a request (about $0.02 per 1,000 with Haiku 5.5); only
articles not yet mapped are sent. Without an API key a fixed table maps each news category to a factor.

Stored in data/lake/news/pestel_map.parquet:
    uid, item_key, new_category, new_name, new_kind, effect (-1/0/1), strength (1-3), persistence_months, mapped_at, model
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..llm_prices import cost as cost_usd
from ..runlog import log
from .catalogue import CATEGORIES, CODE, LETTER

COLS = ["uid", "item_key", "new_category", "new_name", "new_kind", "effect", "strength", "persistence_months",
        "mapped_at", "model"]
BATCH = 25

# fallback (no API key): news-label category -> catalogue factor name fragment
FALLBACK = {
    "geopolitical_conflict": ("Political", "middle east conflict"), "sanctions_trade": ("Political", "geopolitical tensions"),
    "gas_supply": ("Economic", "global lng supply"), "gas_storage_demand": ("Economic", "uk gas storage"),
    "oil_market": ("Economic", "global energy price"), "demand_economy": ("Economic", "economic growth"),
    "weather": ("Environmental", "climate change impacts"), "renewables_buildout": ("Environmental", "growth of renewables"),
    "carbon_market": ("Environmental", "carbon taxes"), "nuclear": ("Technological", "nuclear power"),
    "policy_regulation": ("Political", "regulatory adjustments"), "europe_power": ("Political", "uk-eu electricity"),
    "plant_outage": ("Political", "energy security"),
}


class MapStore:
    def __init__(self, lake_root: Path):
        self.path = Path(lake_root) / "news" / "pestel_map.parquet"

    def read(self) -> pd.DataFrame:
        if not self.path.exists():
            return pd.DataFrame(columns=COLS)
        return pd.read_parquet(self.path)

    def add(self, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0
        old = self.read()
        old = old[~old["uid"].isin(set(df["uid"]))]
        pd.concat([old, df[COLS]], ignore_index=True).to_parquet(self.path, index=False)
        return len(df)


def _system(items: list[dict]) -> str:
    cat_lines = []
    for c in CATEGORIES:
        cat_lines.append(f"{c} ({LETTER[c]}):")
        cat_lines += [f"  {i['key']} | {i['name']}" for i in items if i["category"] == c]
    return (
        "You are an analyst of the Great Britain (GB) wholesale electricity market, organising news into a PESTEL "
        "analysis (Political, Economic, Social, Technological, Environmental, Legal). For each news item choose the ONE "
        "factor below that it is mainly about, and judge its effect on the GB day-ahead baseload power price. Gas-fired "
        "plants usually set the GB price, so anything that raises GB/European gas prices raises GB power prices.\n"
        "If no factor fits and the item is about a genuinely distinct driver, give a new factor instead: a short name "
        "(at most 8 words, general enough to recur, e.g. 'Red Sea shipping disruption' not a single ship) and its "
        "category letter (P, E, S, T, N for Environmental, L). Use a new factor sparingly.\n"
        "kind for a new factor: level (shifts the price level), risk (adds uncertainty, shocks, volatility), bill "
        "(affects consumer bills, levies or retail rules but not the wholesale price).\n\nFactors:\n"
        + "\n".join(cat_lines)
        + "\n\nReply with ONLY a JSON array, one object per item, in the same order:\n"
        '{"id": <item id>, "factor": "<factor key>" or null, "new": null or {"cat": "P|E|S|T|N|L", "name": "...", '
        '"kind": "level|risk|bill"}, "effect": "up"|"down"|"none", "strength": 1|2|3, "persistence_months": 1|3|12|36}\n'
        "strength: 1 small, 2 moderate, 3 large effect on GB power prices. persistence: how long the effect lasts."
    )


def _prompt(rows: pd.DataFrame) -> str:
    out = []
    for i, r in enumerate(rows.itertuples()):
        desc = (getattr(r, "description", "") or "")[:240]
        out.append(f"[{i}] {pd.Timestamp(r.pub_date):%Y-%m-%d} | {r.source} | {r.title}" + (f" — {desc}" if desc else ""))
    return "Items:\n" + "\n".join(out)


def _parse(text: str, rows: pd.DataFrame, keys: set, model: str) -> pd.DataFrame:
    m = re.search(r"\[.*\]", text, re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except json.JSONDecodeError:
        return pd.DataFrame(columns=COLS)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    out = []
    for it in items:
        try:
            r = rows.iloc[int(it.get("id"))]
        except Exception:
            continue
        key = it.get("factor") if it.get("factor") in keys else None
        new = it.get("new") if isinstance(it.get("new"), dict) else None
        nc = CODE.get(str(new.get("cat", "")).upper()[:1]) if new else None
        if key is None and not (new and nc and str(new.get("name", "")).strip()):
            continue
        clamp = lambda v, lo, hi, d: max(lo, min(hi, int(v))) if str(v).strip().lstrip("-").isdigit() else d
        out.append({"uid": r.uid, "item_key": key, "new_category": nc if key is None else None,
                    "new_name": str(new.get("name", "")).strip()[:120] if key is None else None,
                    "new_kind": str(new.get("kind", "level")) if key is None else None,
                    "effect": {"up": 1, "down": -1}.get(str(it.get("effect", "")).lower(), 0),
                    "strength": clamp(it.get("strength"), 1, 3, 1),
                    "persistence_months": clamp(it.get("persistence_months"), 1, 36, 3), "mapped_at": now, "model": model})
    return pd.DataFrame(out, columns=COLS)


def fallback_map(todo: pd.DataFrame, items: list[dict]) -> pd.DataFrame:
    """No API key: map by the news label's category."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = []
    for r in todo.itertuples():
        cat, frag = FALLBACK.get(r.category, (None, None))
        it = next((i for i in items if cat and i["category"] == cat and frag in i["name"].lower()), None)
        if it is None:
            continue
        rows.append({"uid": r.uid, "item_key": it["key"], "new_category": None, "new_name": None, "new_kind": None,
                     "effect": int(r.direction), "strength": int(r.magnitude),
                     "persistence_months": {"days": 1, "weeks": 1, "months": 3, "years": 36}.get(str(r.horizon), 3),
                     "mapped_at": now, "model": "rules"})
    return pd.DataFrame(rows, columns=COLS)


def run(cfg, lake, items: list[dict], window_days: int = 400, limit: int | None = None) -> dict:
    """Map every relevant article in the window that is not mapped yet. Returns counts and cost."""
    from ..news.label import api_key
    from ..news.store import NewsStore
    store = NewsStore(lake.root)
    ms = MapStore(lake.root)
    lab = store.labels()
    if lab.empty:
        return {"mapped": 0, "todo": 0, "cost": 0.0, "method": "none"}
    art = store.articles()[["uid", "pub_date", "title", "description", "source"]]
    d = lab.merge(art, on="uid")
    d["pub_date"] = pd.to_datetime(d["pub_date"])
    d = d[(d["relevance"].astype(int) >= 1) & (d["pub_date"] >= pd.Timestamp.today().normalize() - pd.Timedelta(days=window_days))]
    done = ms.read()
    # re-map articles mapped by the rules once a key is available
    key = api_key(cfg)
    redo = set(done.loc[done["model"] == "rules", "uid"]) if key else set()
    todo = d[~d["uid"].isin(set(done["uid"]) - redo)].sort_values("pub_date")
    if limit:
        todo = todo.tail(limit)
    if todo.empty:
        return {"mapped": 0, "todo": 0, "cost": 0.0, "method": "none"}
    if not key:
        n = ms.add(fallback_map(todo, items))
        log.info("pestel: no Anthropic key, %d articles mapped by news category", n)
        return {"mapped": n, "todo": len(todo), "cost": 0.0, "method": "rules"}
    import anthropic
    client = anthropic.Anthropic(api_key=key, max_retries=4)
    model = cfg.get("pestel", "map_model", default=cfg.get("news", "label_model", default="claude-haiku-5-5"))
    system, keys = _system(items), {i["key"] for i in items}
    usage = {"in": 0, "out": 0}

    def one(batch):
        for attempt in range(3):
            try:
                msg = client.messages.create(model=model, max_tokens=8000, system=system,
                                             messages=[{"role": "user", "content": _prompt(batch)}])
                usage["in"] += msg.usage.input_tokens
                usage["out"] += msg.usage.output_tokens
                return _parse("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"), batch, keys, model)
            except anthropic.AuthenticationError:
                raise
            except Exception as e:
                log.warning("pestel map: request failed (%s), retrying", str(e)[:120])
                time.sleep(5 * (attempt + 1))
        return pd.DataFrame(columns=COLS)

    batches = [todo.iloc[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    # about 0.14 million input and 0.012 million output tokens per 1,000 articles (USD 0.70 at Haiku 4.5 prices)
    est = cost_usd(model, {"in": 140_000, "out": 12_000}) * len(todo) / 1000
    log.info("pestel: mapping %d articles to factors in %d requests (about $%.2f)", len(todo), len(batches), est)
    n, pending, err = 0, [], None
    with ThreadPoolExecutor(max_workers=4) as ex:
        for k, f in enumerate(as_completed([ex.submit(one, b) for b in batches]), 1):
            try:
                r = f.result()
            except Exception as e:                 # e.g. the key is refused: fall back to the rules below
                err = f"{type(e).__name__}: {str(e)[:120]}"
                r = pd.DataFrame(columns=COLS)
            if len(r):
                pending.append(r)
            if len(pending) >= 8 or k == len(batches):
                if pending:
                    n += ms.add(pd.concat(pending, ignore_index=True))
                    pending = []
    cost = cost_usd(model, usage)
    if err:
        left = todo[~todo["uid"].isin(set(ms.read()["uid"]))]
        nr = ms.add(fallback_map(left, items))
        log.warning("pestel: Claude mapping failed (%s); %d articles mapped by news category instead", err, nr)
        return {"mapped": n + nr, "todo": len(todo), "cost": round(cost, 3), "method": "rules (UKPP model mapping failed)", "error": err}
    log.info("pestel: %d articles mapped, about $%.2f", n, cost)
    return {"mapped": n, "todo": len(todo), "cost": round(cost, 3), "method": model}

"""Label articles for their likely effect on the GB wholesale power price, with Claude.

Articles go 25 to a request. Each gets a category, a direction for the GB day-ahead baseload price
(up / down / neutral), magnitude, confidence, relevance to GB power (0 = none … 3 = direct) and the horizon
over which the effect would show. Results are saved every few batches, so an interrupted run resumes
where it stopped.

API key: config.toml [api_keys] anthropic, else the ANTHROPIC_API_KEY environment variable, else
OilForecast's .env. Model: config.toml [news] label_model (default claude-haiku-5-5).
Cost: about $0.02 per 1,000 articles with Haiku 5.5 (25 per request); the run prints the actual
spend from the token counts the API reports.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import pandas as pd

from ..llm_prices import cost as cost_usd
from ..runlog import log
from .sources import env_value
from .store import NewsStore

CATEGORIES = {
    "gas_supply": "GB/European gas supply: Norwegian outages, LNG cargoes and terminals, pipelines, North Sea production, Russian flows",
    "gas_storage_demand": "European gas storage levels, gas demand, Asian LNG competition",
    "geopolitical_conflict": "wars, attacks, shipping disruption, instability that threatens energy supply",
    "sanctions_trade": "sanctions, price caps, embargoes, trade restrictions on energy",
    "weather": "cold snaps, heatwaves, wind droughts, storms, hydro/drought conditions in GB or Europe",
    "renewables_buildout": "new wind/solar/battery capacity, CfD auction results, grid connections for renewables",
    "nuclear": "UK or French nuclear availability, outages, closures, new nuclear (Hinkley, Sizewell)",
    "plant_outage": "outages or closures of gas/coal/biomass plants, interconnector outages",
    "europe_power": "continental or Irish power prices and market events, interconnector flows",
    "policy_regulation": "Ofgem, price cap, windfall taxes, market reform, CfD/RO policy, network charges",
    "carbon_market": "UK or EU carbon (ETS) prices and policy",
    "demand_economy": "economic activity, industrial demand, electrification, data centres, heat pumps, EVs",
    "oil_market": "oil prices and OPEC, relevant only indirectly to GB power",
    "other": "no plausible effect on GB power prices",
}
SYSTEM = (
    "You are an analyst of the Great Britain (GB) wholesale electricity market. For each news item, judge its "
    "likely effect on the GB day-ahead baseload power price (GBP/MWh). Gas-fired plants usually set the GB price, so "
    "anything that raises GB/European gas prices raises GB power prices; more wind, solar, nuclear or imports lower "
    "them; cold, still weather raises them; mild, windy weather lowers them. Judge from the text given; do not "
    "speculate beyond it. Judge each item as a reader on its publication date would have: never use knowledge of "
    "what happened after that date (the labels are used to test forecasts made at the time). Many items are about oil or unrelated topics: mark them relevance 0 and category other "
    "unless there is a real channel to GB power.\n\nCategories:\n"
    + "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items())
    + "\n\nReply with ONLY a JSON array, one object per item, in the same order, each exactly:\n"
    '{"id": <item id>, "category": "<category>", "direction": "up"|"down"|"neutral", '
    '"magnitude": 1|2|3, "confidence": 1|2|3, "relevance": 0|1|2|3, '
    '"horizon": "days"|"weeks"|"months"|"years", "reason": "<at most 20 words>"}\n'
    "relevance: 0 none, 1 indirect, 2 clear but secondary, 3 direct driver of GB power prices. "
    "magnitude: 1 small, 2 moderate, 3 large effect if true. "
    "\nreason: one short plain-English sentence for general readers, conversational but formal. Avoid jargon, colons and semicolons. Spell out any acronym in full the first time, with the short form in brackets."
)
BATCH = 25


def api_key(cfg) -> str:
    return cfg.get("api_keys", "anthropic", default="") or env_value(cfg, "ANTHROPIC_API_KEY")


def _prompt(rows: pd.DataFrame) -> str:
    lines = []
    for i, r in enumerate(rows.itertuples()):
        desc = (r.description or "")[:300]
        lines.append(f"[{i}] {r.pub_date:%Y-%m-%d} | {r.source} | {r.title}" + (f" — {desc}" if desc else ""))
    return "Items:\n" + "\n".join(lines)


def _parse(text: str, rows: pd.DataFrame, model: str) -> pd.DataFrame:
    m = re.search(r"\[.*\]", text, re.S)
    items = json.loads(m.group(0)) if m else []
    out = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for it in items:
        try:
            i = int(it.get("id"))
            r = rows.iloc[i]
        except Exception:
            continue
        cat = it.get("category") if it.get("category") in CATEGORIES else "other"
        d = {"up": 1, "down": -1}.get(str(it.get("direction", "")).lower(), 0)
        clamp = lambda v, lo, hi: max(lo, min(hi, int(v))) if str(v).strip().lstrip("-").isdigit() else lo
        out.append({"uid": r.uid, "model": model, "category": cat, "direction": d,
                    "magnitude": clamp(it.get("magnitude"), 1, 3), "confidence": clamp(it.get("confidence"), 1, 3),
                    "relevance": clamp(it.get("relevance"), 0, 3), "horizon": str(it.get("horizon", ""))[:10],
                    "reasoning": str(it.get("reason", ""))[:300], "labelled_at": now})
    return pd.DataFrame(out)


def label(cfg, store: NewsStore, limit: int | None = None, since=None, workers: int = 4, dry_run: bool = False,
          rows: pd.DataFrame | None = None) -> int:
    todo = store.unlabelled(since=since) if rows is None else rows   # `rows`: relabel these (relabel())
    if limit:
        todo = todo.head(limit)
    n_batches = (len(todo) + BATCH - 1) // BATCH
    model = cfg.get("news", "label_model", default="claude-haiku-5-5")
    # about 0.12 million input and 0.012 million output tokens per 1,000 articles (USD 0.60 at Haiku 4.5 prices)
    est = cost_usd(model, {"in": 120_000, "out": 12_000}) * len(todo) / 1000
    log.info("news labels: %d articles to label in %d requests (about $%.2f)", len(todo), n_batches, est)
    if dry_run or todo.empty:
        return 0
    key = api_key(cfg)
    if not key:
        raise SystemExit("No Anthropic API key: set config.toml [api_keys] anthropic (or OilForecast's .env)")
    import anthropic
    client = anthropic.Anthropic(api_key=key, max_retries=4)
    usage = {"in": 0, "out": 0}

    def one(batch: pd.DataFrame):
        for attempt in range(3):
            try:
                # 8,000: Haiku 5.5 writes longer reasons than 4.5, and a reply cut off at the limit cannot be read
                msg = client.messages.create(model=model, max_tokens=8000, system=SYSTEM,
                                             messages=[{"role": "user", "content": _prompt(batch)}])
                text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
                usage["in"] += msg.usage.input_tokens
                usage["out"] += msg.usage.output_tokens
                out = _parse(text, batch, model)
                if len(out) < len(batch):
                    log.warning("news labels: %d of %d articles came back (stop reason %s); the rest are retried next run",
                                len(out), len(batch), getattr(msg, "stop_reason", "?"))
                return out
            except anthropic.AuthenticationError:
                raise
            except Exception as e:
                log.warning("news labels: request failed (%s), retrying", str(e)[:120])
                time.sleep(5 * (attempt + 1))
        return pd.DataFrame()

    done, pending = 0, []
    batches = [todo.iloc[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, b) for b in batches]
        for k, f in enumerate(as_completed(futs), 1):
            res = f.result()
            if len(res):
                pending.append(res)
            if len(pending) >= 8 or k == len(futs):
                if pending:
                    done += store.add_labels(pd.concat(pending, ignore_index=True))
                    pending = []
                cost = cost_usd(model, usage)
                log.info("news labels: %d/%d requests, %d labelled, spend so far $%.2f", k, len(futs), done, cost)
    cost = cost_usd(model, usage)
    log.info("news labels: done, %d labelled, %d input + %d output tokens, about $%.2f", done, usage["in"], usage["out"], cost)
    return done


def relabel(cfg, store: NewsStore, dry_run: bool = False, limit: int | None = None) -> int:
    """Relabel every article whose label came from another model than [news] label_model, so all labels (and the
    news features built from them) come from one model. Used when the labelling model changes."""
    model = cfg.get("news", "label_model", default="claude-haiku-5-5")
    lab = store.labelled()
    rows = lab[lab["model"] != model].drop(columns=[c for c in lab.columns if c in
                                                   ("model", "category", "direction", "magnitude", "confidence",
                                                    "relevance", "horizon", "reasoning", "labelled_at")])
    rows = rows.sort_values("pub_date", ascending=False)
    if limit:
        rows = rows.head(limit)
    log.info("news labels: relabelling %d articles labelled by other models with %s", len(rows), model)
    return label(cfg, store, rows=rows.reset_index(drop=True), dry_run=dry_run)

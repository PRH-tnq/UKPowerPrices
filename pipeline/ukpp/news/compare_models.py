"""Compare two Claude models as news labellers on the same articles, without changing any stored label.

    python -m ukpp.news.compare_models                       # 300 articles, Haiku 5.5 against their Haiku 4.5 labels
    python -m ukpp.news.compare_models --n 500 --model claude-haiku-5-5 --against claude-haiku-4-5

Takes articles of the last 12 months already labelled by the `--against` model (half of them ones it rated
relevant, 2 or 3 of 3, so the comparison covers the articles that drive the news features), relabels them with
`--model` using the same prompt and batches of 25, and reports how the two agree: relevance, category and price
direction. The new labels go to data/cache/label_compare.csv only. Cost: about USD 0.01 per 300 with Haiku 5.5.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pandas as pd

from ..config import load_config
from ..lake import Lake
from ..llm_prices import cost as cost_usd
from . import label as L
from .store import NewsStore


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--against", default="claude-haiku-4-5")
    a = ap.parse_args(argv)
    cfg = load_config()
    store = NewsStore(Lake(cfg.data_dir).root)
    lab = store.labelled()
    lab = lab[(lab["model"] == a.against) & (pd.to_datetime(lab["pub_date"]) >= datetime.now() - timedelta(days=365))]
    if lab.empty:
        raise SystemExit(f"No articles labelled by {a.against} in the last 12 months.")
    rel, rest = lab[lab["relevance"] >= 2], lab[lab["relevance"] < 2]
    k = min(len(rel), a.n // 2)
    sample = pd.concat([rel.sample(k, random_state=1), rest.sample(min(len(rest), a.n - k), random_state=1)])
    sample = sample.sample(frac=1, random_state=2).reset_index(drop=True)
    print(f"{len(sample)} articles ({k} rated relevant by {a.against}); relabelling with {a.model} ...")

    import anthropic
    client = anthropic.Anthropic(api_key=L.api_key(cfg), max_retries=4)
    usage = {"in": 0, "out": 0}

    def one(batch):
        msg = client.messages.create(model=a.model, max_tokens=8000, system=L.SYSTEM,
                                     messages=[{"role": "user", "content": L._prompt(batch)}])
        usage["in"] += msg.usage.input_tokens
        usage["out"] += msg.usage.output_tokens
        return L._parse("".join(b.text for b in msg.content if getattr(b, "type", "") == "text"), batch, a.model)

    batches = [sample.iloc[i:i + L.BATCH] for i in range(0, len(sample), L.BATCH)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        new = pd.concat(list(ex.map(one, batches)), ignore_index=True)
    old = sample[["uid", "title", "relevance", "category", "direction"]]
    m = old.merge(new[["uid", "relevance", "category", "direction", "reasoning"]], on="uid", suffixes=("_old", "_new"))

    def pct(x):
        return f"{100 * float(x):.0f}%"
    both = m[(m.relevance_old >= 2) & (m.relevance_new >= 2)]
    print(f"\n{len(m)} articles compared ({a.against} = old, {a.model} = new); cost about "
          f"${cost_usd(a.model, usage):.2f}\n")
    print("Relevance (rows old, columns new):")
    print(pd.crosstab(m.relevance_old, m.relevance_new, margins=True).to_string(), "\n")
    print("Rated relevant (2-3):      old", pct((m.relevance_old >= 2).mean()), "  new", pct((m.relevance_new >= 2).mean()))
    print("Mean relevance:            old", f"{m.relevance_old.mean():.2f}", "  new", f"{m.relevance_new.mean():.2f}")
    print("Same relevance (exact):   ", pct((m.relevance_old == m.relevance_new).mean()),
          "  within 1:", pct(((m.relevance_old - m.relevance_new).abs() <= 1).mean()))
    print("Agree relevant or not:    ", pct(((m.relevance_old >= 2) == (m.relevance_new >= 2)).mean()))
    if len(both):
        print(f"Where both rate it relevant ({len(both)} articles):")
        print("  same category:          ", pct((both.category_old == both.category_new).mean()))
        print("  same price direction:   ", pct((both.direction_old == both.direction_new).mean()))
    out = cfg.data_dir / "cache" / "label_compare.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    m.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\nArticle by article: {out}")


if __name__ == "__main__":
    main()

"""Offline checks for the news pipeline: store, Claude labelling (with a fake API client) and daily features.

    python tests/test_news.py
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import anthropic  # noqa: E402

from ukpp.lake import Lake  # noqa: E402
from ukpp.news import features, label  # noqa: E402
from ukpp.news.store import NewsStore  # noqa: E402


class FakeMessages:
    calls = 0

    def create(self, model, max_tokens, system, messages):
        FakeMessages.calls += 1
        assert "GB" in system and model
        items = re.findall(r"^\[(\d+)\] \S+ \| [^|]+ \| (.*)$", messages[0]["content"], re.M)
        out = []
        for i, title in items:
            t = title.lower()
            if "outage" in t or "cold" in t:
                out.append({"id": int(i), "category": "gas_supply" if "outage" in t else "weather", "direction": "up",
                            "magnitude": 3, "confidence": 3, "relevance": 3, "horizon": "days", "reason": "supply"})
            elif "wind" in t:
                out.append({"id": int(i), "category": "weather", "direction": "down", "magnitude": 2,
                            "confidence": 2, "relevance": 2, "horizon": "days", "reason": "windy"})
            else:
                out.append({"id": int(i), "category": "other", "direction": "neutral", "magnitude": 1,
                            "confidence": 1, "relevance": 0, "horizon": "weeks", "reason": "unrelated"})
        text = "Sure:\n" + json.dumps(out)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=3000, output_tokens=1500))


class FakeClient:
    def __init__(self, api_key=None, max_retries=None):
        assert api_key == "test-key"
        self.messages = FakeMessages()


def main():
    root = Path(tempfile.mkdtemp())
    lake = Lake(root / "lake")
    store = NewsStore(lake.root)
    days = pd.date_range("2024-01-01", periods=60, freq="D")
    titles = []
    for i, d in enumerate(days):
        titles.append((d, f"Norway gas field outage number {i}" if i % 5 == 0 else
                       (f"Strong wind lifts output day {i}" if i % 3 == 0 else f"Celebrity news item {i}")))
    df = pd.DataFrame({"pub_date": [d for d, _ in titles], "title": [t for _, t in titles],
                       "url": [f"https://example.com/{i}?utm=x" for i in range(len(titles))], "source": "Test",
                       "description": "", "origin": "test", "query": ""})
    assert store.add_articles(df) == 60
    assert store.add_articles(df) == 0, "re-adding must not duplicate"
    anthropic.Anthropic = FakeClient
    cfg = SimpleNamespace(get=lambda *k, default=None: {("api_keys", "anthropic"): "test-key"}.get(k, default))
    n = label.label(cfg, store, workers=2)
    assert n == 60, n
    assert FakeMessages.calls == 3, FakeMessages.calls          # 25 per request
    lab = store.labelled()
    assert (lab[lab["title"].str.contains("outage")]["direction"] == 1).all()
    assert label.label(cfg, store) == 0, "nothing left to label"
    rows = features.build(lake)
    assert rows > 0
    f = lake.read_daily(codes=["NEWS.NET.7D", "NEWS.GAS_SUPPLY.30D", "NEWS.SHARE.WEATHER.30D"])
    w = f.pivot_table(index="obs_date", columns="series_code", values="value")
    assert w["NEWS.NET.7D"].dropna().between(-3, 3).all()
    assert w["NEWS.GAS_SUPPLY.30D"].max() > 0 and w["NEWS.SHARE.WEATHER.30D"].max() <= 1
    print(f"[ok] news: 60 articles stored once, labelled in 3 requests, {rows} feature rows, outages score up")
    check_outlet_balance()
    print("all news checks passed")


def check_outlet_balance():
    """One prolific outlet cannot outweigh the others: 20 'up' articles from one outlet against 4 'down' from
    two others on the same day give at most a third of the weight to the prolific one."""
    d = pd.Timestamp("2026-06-01")
    rows = [("The Guardian", 1)] * 12 + [("Guardian Energy", 1)] * 8 + [("Reuters", -1)] * 2 + [("The Telegraph", -1)] * 2
    df = pd.DataFrame({"pub_date": d, "source": [r[0] for r in rows], "w": 1.0})
    f = features.outlet_factor(df)
    g = df.assign(f=f, o=df["source"].map(features.outlet)).groupby("o").apply(lambda x: (x["w"] * x["f"]).sum())
    assert set(g.index) == {"guardian", "reuters", "telegraph"}, g
    assert abs(g["guardian"] - 2.0) < 1e-9 and g["reuters"] == 2.0, g           # max(0.5 x 4, floor 2) = 2
    net = (pd.Series([r[1] for r in rows]) * f).sum() / f.sum()
    assert net < 0, net                         # uncapped it would be (20 - 4) / 24 > 0
    # a lone outlet keeps a floor weight; others on a quiet day are not scaled
    lone = pd.DataFrame({"pub_date": d, "source": ["Reuters"] * 5, "w": 1.0})
    assert abs((features.outlet_factor(lone) * lone["w"]).sum() - features.OUTLET_FLOOR) < 1e-9
    print("[ok] news: one outlet is capped at a third of a day's weight; feed names map to one outlet")


if __name__ == "__main__":
    main()

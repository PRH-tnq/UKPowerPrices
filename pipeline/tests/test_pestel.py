"""Checks for the live PESTEL engine with a fake Claude client (no API spend).

    python tests/test_pestel.py

1. Mapping: articles are linked to factors; a driver the news keeps naming becomes a new factor.
2. Loudness: the category with the most (recent, strong) news gets the most factors; bounds 2..12 hold;
   bill-only factors are never selected; weights sum to 100% in each category.
3. Scoring: Claude's JSON is parsed, sorted, clamped; risk factors keep most likely 0; the adjustment is the
   credibility-weighted sum and the band the quadrature sum.
4. Rescoring: a second run with no new news does not call Claude again; without a key Claude's scores are kept.
"""
from __future__ import annotations

import json
import math
import re
import sys
import tempfile
import types
import warnings
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
warnings.simplefilter("ignore")

import outlook_fixtures as FX  # noqa: E402
from ukpp.lake import Lake  # noqa: E402
from ukpp.news.store import NewsStore  # noqa: E402
from ukpp.pestel import engine as E  # noqa: E402

CALLS = {"map": 0, "score": 0}


class FakeMessages:
    def create(self, model, max_tokens, system, messages):
        user = messages[0]["content"]
        usage = types.SimpleNamespace(input_tokens=1000, output_tokens=500)
        if "Items:" in user:                              # mapping request
            CALLS["map"] += 1
            out = []
            for i, line in enumerate(re.findall(r"^\[(\d+)\] .*$", user, re.M)):
                t = user.splitlines()[[n for n, l in enumerate(user.splitlines()) if l.startswith(f"[{line}]")][0]]
                if "Hormuz" in t:
                    out.append({"id": int(line), "factor": "P:middle-east-conflict-and-strait-of-hormuz-shipping",
                                "effect": "up", "strength": 3, "persistence_months": 12})
                elif "kelp" in t.lower():
                    out.append({"id": int(line), "factor": None, "new": {"cat": "N", "name": "Kelp farm power", "kind": "level"},
                                "effect": "down", "strength": 1, "persistence_months": 36})
                else:
                    out.append({"id": int(line), "factor": "T:battery-storage-innovations", "effect": "down",
                                "strength": 1, "persistence_months": 3})
            text = json.dumps(out)
        else:                                             # scoring request
            CALLS["score"] += 1
            keys = re.findall(r"^- key (\S+) \|", user, re.M)
            years = [int(y) for y in re.search(r"Years to score: ([\d, ]+)", user).group(1).split(", ")]
            items = []
            for k in keys:
                if k.startswith("P:middle-east"):
                    sc = {str(y): [12, 5, 30] for y in years}          # unsorted on purpose: must be sorted
                    items.append({"key": k, "kind": "level", "confidence": 3, "scores": sc, "rationale": "Hormuz", "evidence": ["e1"]})
                elif k.startswith("P:geopolitical"):
                    items.append({"key": k, "kind": "risk", "confidence": 2, "scores": {str(y): [-4, 3, 9] for y in years},
                                  "rationale": "risk", "evidence": []})
                else:
                    items.append({"key": k, "kind": "level", "confidence": 2, "scores": {str(y): [-1, 0, 1] for y in years},
                                  "rationale": "small", "evidence": []})
            text = json.dumps({"items": items})
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=text)], usage=usage)


class FakeClient:
    def __init__(self, **kw):
        self.messages = FakeMessages()


class Cfg:
    def __init__(self, root: Path, key="test-key"):
        self.raw = {"api_keys": {"anthropic": key}, "outlook": {"pestel_workbook": str(root / "Combined PESTEL.xlsx")},
                    "pestel": {"total_items": 24}}
        self.reports_dir = root / "reports"

    def get(self, *k, default=None):
        n = self.raw
        for x in k:
            if not isinstance(n, dict) or x not in n:
                return default
            n = n[x]
        return n


def news(lake: Lake):
    st = NewsStore(lake.root)
    today = pd.Timestamp.today().normalize()
    rows = ([(f"Strait of Hormuz shipping halted, day {i}", today - pd.Timedelta(days=i)) for i in range(40)]
            + [(f"Kelp farm power project {i} announced", today - pd.Timedelta(days=5 + i)) for i in range(4)]
            + [(f"Battery storage cost falls {i}", today - pd.Timedelta(days=300 + i)) for i in range(6)])
    st.add_articles(pd.DataFrame({"title": [t for t, _ in rows], "pub_date": [d for _, d in rows],
                                  "url": [f"https://x.test/{i}" for i in range(len(rows))], "source": "Test",
                                  "description": "", "origin": "rss", "query": None}))
    a = st.articles()
    st.add_labels(pd.DataFrame({"uid": a["uid"], "model": "fake", "category": "geopolitical_conflict", "direction": 1,
                                "magnitude": 3, "confidence": 3, "relevance": 3, "horizon": "months", "reasoning": "",
                                "labelled_at": pd.Timestamp.utcnow().tz_localize(None)}))


def main():
    import anthropic
    anthropic.Anthropic = FakeClient
    import ukpp.news.sources as src
    src.env_value = lambda cfg, k: ""
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        FX.make_pestel(root / "Combined PESTEL.xlsx")
        lake = Lake(root / "lake")
        news(lake)
        cfg = Cfg(root)
        out = E.run(cfg, lake)
        m, items = out["meta"], out["items"]
        assert CALLS["map"] >= 1 and m["mapping"]["mapped"] == 50, m["mapping"]
        assert any("Kelp farm power" in x for x in m["messages"]), m["messages"]
        assert (items["key"] == "N:kelp-farm-power").any(), "a factor named by 4 articles must join the catalogue"
        sel = items[items["selected"] == 1]
        n = sel.groupby("category").size()
        assert m["shares"]["Political"]["n_items"] == max(v["n_items"] for v in m["shares"].values()), m["shares"]
        assert all(2 <= v["n_items"] <= 12 for v in m["shares"].values())
        assert (sel["kind"] != "bill").all() and abs(sel.groupby("category")["weight"].sum() - 100).max() < 0.1
        top = sel[sel["category"] == "Political"].iloc[0]
        assert top["key"].startswith("P:middle-east") and top["credibility"] == 1.0, top
        # scores: [12, 5, 30] becomes lower 5, upper 30 (likely kept inside the range)
        tot = out["totals"].set_index("year")
        sc = pd.read_parquet(Path(lake.root) / "pestel" / "scores_latest.parquet")
        hz = sc[sc["key"].str.startswith("P:middle-east")].iloc[0]
        assert hz["lower"] <= hz["likely"] <= hz["upper"] and (hz["lower"], hz["upper"]) == (5.0, 30.0), hz
        g = sc[sc["key"].str.startswith("P:geopolitical")]
        assert len(g) == 0 or (g["likely"] == 0).all(), "risk factors keep most likely 0"
        s = sc[sc["key"].isin(sel["key"])].merge(sel[["key", "credibility"]], on="key")
        y0 = int(tot.index[0])
        sy = s[s["year"] == y0]
        assert abs(tot.loc[y0, "adj"] - (sy["credibility"] * sy["likely"]).sum()) < 1e-9
        up = math.sqrt(((sy["credibility"] * (sy["upper"] - sy["likely"])) ** 2).sum())
        assert abs(tot.loc[y0, "band_up"] - up) < 1e-9
        calls = CALLS["score"]
        assert calls == len(n), (calls, n)
        # second run, no new news: no new scoring calls; adjustment unchanged
        out2 = E.run(cfg, lake)
        assert CALLS["score"] == calls and out2["meta"]["rescored"] == [], out2["meta"]["rescored"]
        assert abs(out2["totals"]["adj"].sum() - out["totals"]["adj"].sum()) < 1e-9
        # forced: every category rescored
        E.run(cfg, lake, force=True)
        assert CALLS["score"] == calls + len(n)
        # no key: Claude's scores kept, not replaced by the rules
        cfg2 = Cfg(root, key="")
        out3 = E.run(cfg2, lake, force=True)
        assert abs(out3["totals"]["adj"].sum() - out["totals"]["adj"].sum()) < 1e-9
        # Claude refuses the key: the run still completes, on rules, and says why
        class Refused:
            def __init__(self, **kw):
                self.messages = self
            def create(self, **kw):
                e = anthropic.AuthenticationError.__new__(anthropic.AuthenticationError)
                Exception.__init__(e, "Unauthorized")
                raise e
        anthropic.Anthropic = Refused
        st = NewsStore(lake.root)
        st.add_articles(pd.DataFrame({"title": ["Strait of Hormuz reopens to tankers"], "pub_date": [pd.Timestamp.today().normalize()],
                                      "url": ["https://x.test/new"], "source": "Test", "description": "", "origin": "rss", "query": None}))
        a = st.articles()
        st.add_labels(pd.DataFrame({"uid": a["uid"].tail(1), "model": "fake", "category": "geopolitical_conflict", "direction": -1,
                                    "magnitude": 3, "confidence": 3, "relevance": 3, "horizon": "months", "reasoning": "",
                                    "labelled_at": pd.Timestamp.utcnow().tz_localize(None)}))
        out4 = E.run(cfg, lake, force=True)
        assert any("UKPP model" in x for x in out4["meta"]["messages"]), out4["meta"]["messages"]
        assert abs(out4["totals"]["adj"].sum() - out["totals"]["adj"].sum()) < 1e-9, "refused key: previous scores kept"
        print(out["meta"]["summary"])
    print("[ok] PESTEL engine: mapping, new factors, loud categories get more factors, scoring, aggregation, rescoring")


def test_stabilise():
    """Scores are averaged over the last 3 scorings; without new evidence the centre moves at most 3/MWh."""
    from datetime import datetime, timedelta
    with tempfile.TemporaryDirectory() as td:
        pdir = Path(td)
        t0 = datetime(2026, 11, 1)
        prev = pd.DataFrame({"key": ["E:x"], "category": "Economic", "year": [2028], "lower": [0.0], "likely": [2.0],
                             "upper": [4.0], "scored_at": [t0]})
        ev = pd.DataFrame(columns=["item_key", "mapped_at", "strength"])
        def score(li, when):
            return pd.DataFrame({"key": ["E:x"], "category": "Economic", "year": [2028], "lower": [li - 2.0],
                                 "likely": [li], "upper": [li + 2.0], "kind": "level", "confidence": 2, "rationale": "",
                                 "evidence": "[]", "scored_at": [when], "model": "claude-sonnet"})
        out = E._stabilise(score(12.0, t0 + timedelta(days=3)), prev, pdir, ev, 3.0, 3)
        assert abs(out["likely"].iloc[0] - 5.0) < 1e-9, out        # jump to 12 with no news: capped at 2 + 3
        assert abs(out["upper"].iloc[0] - out["likely"].iloc[0] - 2.0) < 1e-9
        ev = pd.DataFrame({"item_key": ["E:x"], "mapped_at": [t0 + timedelta(days=2)], "strength": [3]})
        out = E._stabilise(score(12.0, t0 + timedelta(days=6)), prev, pdir, ev, 3.0, 3)
        assert abs(out["likely"].iloc[0] - 12.0) < 1e-9, out       # new strong news: the average of 12 and 12
        out = E._stabilise(score(20.0, t0 + timedelta(days=9)), prev, pdir, pd.DataFrame(columns=ev.columns), 3.0, 3,
                           rebase=True)
        assert abs(out["likely"].iloc[0] - 20.0) < 1e-9, out       # model changed: no cap, old scorings not averaged
        rules = score(9.0, t0).assign(model="rules")
        assert E._stabilise(rules, prev, pdir, ev, 3.0, 3)["likely"].iloc[0] == 9.0
    print("[ok] PESTEL stability: scores averaged, moves without news capped")


def test_clean_rationale():
    c = E.clean_rationale
    assert c("Iran war evident in 2026 news (e1,e4,e5). UKPP covers the gas curve.") == \
        "Iran war evident in 2026 news. UKPP covers the gas curve."
    assert c("Build-out (see e3) keeps prices down; e2 and e7 point to delays.") == \
        "Build-out keeps prices down; recent news point to delays."
    assert c("Covers e.g. energy, not e5x") == "Covers e.g. energy, not e5x"
    assert c("Hormuz tensions (e7-e9) could extend shocks.") == "Hormuz tensions could extend shocks."
    assert c("Tensions (e7–e9, e12) rise; see e3 to e6.") == "Tensions rise; see recent news."
    assert c("Hormuz tensions (recent news-recent news) could rise.") == "Hormuz tensions could rise."  # saved by older runs
    assert c("E2 and e7 point up.") == "Recent news point up."
    out = E._parse_scores('{"items": [{"key": "k", "scores": {"2027": [1, 2, 3]}, "rationale": "Up (e1, e2).", '
                          '"evidence": ["e1"]}]}', {"k"}, [2027], {"e1": "u1"})
    assert out["k"]["rationale"] == "Up." and out["k"]["evidence"] == ["u1"], out
    print("[ok] PESTEL rationale: evidence ids removed, kept in the evidence list")


if __name__ == "__main__":
    main()
    test_stabilise()
    test_clean_rationale()

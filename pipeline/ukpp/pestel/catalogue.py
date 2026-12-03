"""The PESTEL factor catalogue: every factor the live PESTEL analysis can select from.

Seeded from Phil's workbook (Combined PESTEL.xlsx, 60 factors) plus factors that 2026 showed were missing.
New factors are added when the news keeps naming a driver that is not in the catalogue (mapping.py). Stored in
data/lake/pestel/catalogue.json so additions persist between runs.

Each factor has a kind:
    level  shifts the central GB wholesale price
    risk   widens the range of outcomes but does not move the centre (shocks, volatility, weather)
    bill   changes what consumers pay (caps, levies, retail rules) but not the day-ahead wholesale price;
           shown on the page, never selected into the forecast
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

CATEGORIES = ["Political", "Economic", "Social", "Technological", "Environmental", "Legal"]
CODE = {"P": "Political", "E": "Economic", "S": "Social", "T": "Technological", "N": "Environmental", "L": "Legal"}
LETTER = {v: k for k, v in CODE.items()}

# Kind for each workbook factor (matched by name fragment, case-insensitive). Anything unmatched is 'level'.
KIND_BY_NAME = {
    "geopolitical tensions": "risk", "global energy price fluctuations": "risk", "climate change impacts": "risk",
    "economic cycles": "risk",
    "energy pricing laws": "bill", "energy equity": "bill", "green certification": "bill", "health and safety": "bill",
    "intellectual property": "bill", "dispute resolution": "bill", "energy contract law": "bill",
    "blockchain": "bill", "work-from-home": "bill", "work from home": "bill", "education and public awareness": "bill",
    "ecological restoration": "bill", "energy waste management": "bill", "taxation and financial policies": "bill",
    "renewable energy incentives": "bill", "public demand for environmental": "bill", "social pressure": "bill",
    "health awareness": "bill", "sustainability initiatives": "bill", "compliance with international": "bill",
    "liberalization": "bill", "competition law": "bill", "consumer-driven": "bill", "international climate agreements": "bill",
    "public demand for sustainability": "bill",
}

# What UKPP's own model already covers (the scorer is told this, and scores only the part beyond it)
UKPP_COVERS = {
    "energy independence": "gas price model", "geopolitical": "gas price level today (not how long it lasts)",
    "global energy price": "gas price model", "economic growth": "1% a year demand growth",
    "exchange rates": "gas modelled in GBP", "electric vehicle": "1% a year demand growth",
    "urbanization": "1% a year demand growth", "energy consumption behavior": "1% a year demand growth",
    "advancements in renewable": "wind/solar pipeline", "growth of renewables": "wind/solar pipeline",
    "nuclear power": "nuclear units in the project database",
}

# Factors added on 3 Dec 2026 after reviewing the workbook against 2026 (Hormuz, LNG, ETS link, data centres)
EXTRA = [
    ("Political", "Middle East conflict and Strait of Hormuz shipping", "level"),
    ("Political", "UK-EU electricity market integration", "level"),
    ("Economic", "Global LNG supply cycle (tight to 2027, surplus from about 2028)", "level"),
    ("Economic", "UK gas storage capacity and winter security", "risk"),
    ("Environmental", "UK-EU carbon market link from 2028 (UK carbon price converging to EU)", "level"),
    ("Technological", "Data-centre and AI electricity demand", "level"),
    ("Legal", "Grid connection reform and the connection queue", "level"),
]


def slug(category: str, name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
    return f"{LETTER[category]}:{s}"


def _kind(name: str) -> str:
    n = name.lower()
    return next((k for frag, k in KIND_BY_NAME.items() if frag in n), "level")


def _covers(name: str) -> str | None:
    n = name.lower()
    return next((v for frag, v in UKPP_COVERS.items() if frag in n), None)


def seed(workbook_factors=None) -> list[dict]:
    """Catalogue entries from the workbook's factor rows (outlook.pestel.read_workbook()['factors']) + EXTRA."""
    items, seen = [], set()
    if workbook_factors is not None and len(workbook_factors):
        f = workbook_factors
        first = f[f["year"] == f["year"].min()]
        for r in first.itertuples():
            key = slug(r.category, r.factor)
            if key in seen:
                continue
            seen.add(key)
            prior = {int(y): (float(lo), float(li), float(up)) for y, lo, li, up in
                     f[(f["category"] == r.category) & (f["factor"] == r.factor)][["year", "lower", "likely", "upper"]].itertuples(index=False)}
            items.append({"key": key, "category": r.category, "name": r.factor, "kind": _kind(r.factor),
                          "origin": "workbook", "prior_weight": float(r.weight), "covers": _covers(r.factor),
                          "workbook_scores": prior, "added": None})
    for cat, name, kind in EXTRA:
        key = slug(cat, name)
        if key not in seen:
            seen.add(key)
            items.append({"key": key, "category": cat, "name": name, "kind": kind, "origin": "review 2026-12",
                          "prior_weight": None, "covers": None, "workbook_scores": {}, "added": "2026-12-03"})
    return items


class Catalogue:
    """data/lake/pestel/catalogue.json"""

    def __init__(self, lake_root: Path):
        self.dir = Path(lake_root) / "pestel"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "catalogue.json"

    def load(self, workbook_factors=None) -> list[dict]:
        if self.path.exists():
            items = json.loads(self.path.read_text(encoding="utf-8"))
            # keep the workbook entries current if the workbook changed; never drop news-added items
            if workbook_factors is not None and len(workbook_factors):
                fresh = {i["key"]: i for i in seed(workbook_factors)}
                old = {i["key"]: i for i in items}
                for k, v in fresh.items():
                    if k in old:
                        v["kind"] = old[k].get("kind_override") or v["kind"]
                        v["kind_override"] = old[k].get("kind_override")
                    old[k] = {**old.get(k, {}), **v}
                items = list(old.values())
            return items
        items = seed(workbook_factors)
        self.save(items)
        return items

    def save(self, items: list[dict]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=1, default=str), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def add(items: list[dict], category: str, name: str, kind: str = "level") -> dict:
        key = slug(category, name)
        for i in items:
            if i["key"] == key:
                return i
        it = {"key": key, "category": category, "name": name.strip()[:120], "kind": kind if kind in ("level", "risk", "bill") else "level",
              "origin": "news", "prior_weight": None, "covers": _covers(name), "workbook_scores": {}, "added": str(date.today())}
        items.append(it)
        return it

"""World Bank Commodity Markets Outlook (CMO): the European gas price forecast, from the file you download.

Twice a year (late April and late October) the World Bank publishes price forecasts for the next two years. Download
the forecasts table from https://www.worldbank.org/en/research/commodity-markets/price-forecasts - the Excel
("CMO-October-2026-Forecasts.xlsx", preferred) or the PDF - into data/inbox/manual/ and press Update all data. Files are recognised by "CMO" or "Commodity" in the name.

The row "Natural gas, Europe" ($/mmbtu, nominal) is read for every forecast year (columns marked "f", e.g. 2026f,
2027f) and stored as the third-party provider "World Bank gas (USD/mmbtu)", one edition per publication. The
forecast's gas path uses it like the consultants' gas paths (forecast/anchors.py), age-weighted.

The edition date comes from the file name or its text ("October 2026"), else the file's date.
reminder() says when a newer edition should be out (from 28 April and 28 October) and has not been loaded.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import date
from pathlib import Path

import pandas as pd

from ..outlook.third_party import COLUMNS, Store, _month_year
from ..runlog import log

PROVIDER = "World Bank gas (USD/mmbtu)"
ROW = re.compile(r"natural\s+gas,?\s*europe", re.I)
YEAR = re.compile(r"^(19|20)\d\d\s*[fe]?$", re.I)
PUBLISHED = ((4, 28), (10, 28))           # roughly when each edition appears


def _forecast_years(tokens: list[str]) -> list[tuple[int, bool]]:
    """Year header tokens -> [(year, is_forecast)] in column order."""
    out = []
    for t in tokens:
        t = str(t).strip()
        if YEAR.match(t):
            out.append((int(t[:4]), t.lower().endswith(("f", "e"))))
    return out


def parse_text(text: str) -> dict[int, float]:
    """Table 1 as text (from the PDF): the header line with the price-level years, then the Natural gas, Europe row.
    Its first numbers are the price levels in the header's year order."""
    lines = [re.sub(r"\s+", " ", l).strip() for l in text.splitlines()]
    header = None
    for l in lines:
        yrs = _forecast_years(l.replace("f", "f ").split())
        if len(yrs) >= 3 and any(f for _, f in yrs):
            header = yrs
            break
    for l in lines:
        if ROW.search(l):
            rest = ROW.split(l, maxsplit=1)[1]
            nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", rest.replace(",", ""))]
            if header is None or len(nums) < len(header):
                continue
            # the price levels are the first len(header) numbers (percent changes and differences follow)
            levels = nums[:len(header)]
            out = {}
            for (y, f), v in zip(header, levels):
                if f and y not in out:          # later columns repeat the years (% change, revisions)
                    out[y] = v
            if out and all(0.5 < v < 200 for v in out.values()):
                return out
    return {}


def parse_sheets(sheets: dict) -> dict[int, float]:
    """Any worksheet with a 'Natural gas, Europe' row under a header row of years (2026f ...)."""
    for _, df in sheets.items():
        df = df.dropna(how="all")
        for i in range(len(df)):
            row = df.iloc[i]
            if not any(isinstance(v, str) and ROW.search(v) for v in row.values):
                continue
            for j in range(i - 1, max(-1, i - 40), -1):           # nearest header above
                hdr = df.iloc[j]
                yrs = {k: (int(str(v).strip()[:4]), str(v).strip().lower().endswith(("f", "e")))
                       for k, v in hdr.items() if YEAR.match(str(v).strip())}
                if len(yrs) >= 2 and any(f for _, f in yrs.values()):
                    out = {}
                    for k, (y, f) in yrs.items():
                        v = pd.to_numeric(row.get(k), errors="coerce")
                        if f and pd.notna(v) and 0.5 < v < 200 and y not in out:
                            out[y] = float(v)                    # first block = price levels
                    if out:
                        return out
                    break
    return {}


def read_file(path: Path) -> tuple[dict[int, float], date | None]:
    suf = path.suffix.lower()
    text = ""
    if suf == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise RuntimeError("reading the CMO PDF needs pypdf: run `pip install pypdf` in the ukpp environment") from e
        text = "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages[:6])
        vals = parse_text(text)
    elif suf in (".xlsx", ".xls", ".xlsm"):
        sheets = pd.read_excel(path, sheet_name=None, header=None)
        vals = parse_sheets(sheets)
        text = " ".join(str(v) for df in list(sheets.values())[:3] for v in df.head(5).values.ravel() if isinstance(v, str))
    elif suf == ".csv":
        vals = parse_sheets({"csv": pd.read_csv(path, header=None)})
    else:
        return {}, None
    m = re.search(r"commodity markets outlook[^\n]{0,20}?(april|october)\s+(20\d\d)", text, re.I)
    vintage = _month_year(path.name) or (_month_year(f"{m.group(1)} {m.group(2)}") if m else None)
    return vals, vintage


def import_inbox(lake, cfg) -> int:
    """Read new CMO files in inbox/manual into the third-party store (once per file version)."""
    folder = Path(cfg.inbox_dir) / "manual"
    if not folder.exists():
        return 0
    st = lake.state()
    seen = st.get("cmo_files", {})
    store, n = Store(lake.root), 0
    for p in sorted(folder.iterdir()):
        if not p.is_file() or not re.search(r"cmo|commodity", p.name, re.I) or p.name.startswith("~$"):
            continue
        h = hashlib.sha1(p.read_bytes()).hexdigest()
        if seen.get(p.name) == h:
            continue
        vals, vintage = read_file(p)
        if not vals:
            raise ValueError(f"{p.name}: no 'Natural gas, Europe' forecast found (expected Table 1 of the CMO)")
        vintage = vintage or date.fromtimestamp(p.stat().st_mtime).replace(day=1)
        rows = pd.DataFrame({"provider": PROVIDER, "vintage": vintage, "scenario": "central",
                             "period_start": [date(y, 1, 1) for y in vals], "granularity": "A",
                             "value": list(vals.values()), "basis": "nominal", "source_file": str(p), "file_hash": h})
        store.write(rows[COLUMNS])
        seen[p.name] = h
        n += len(rows)
        log.info("World Bank CMO %s: Natural gas, Europe %s ($/mmbtu) from %s", vintage.strftime("%b %Y"),
                 ", ".join(f"{y} {v:g}" for y, v in vals.items()), p.name)
    st = lake.state()
    st["cmo_files"] = seen
    lake.save_state(st)
    return n


def latest_vintage(lake) -> date | None:
    tp = Store(lake.root).read()
    tp = tp[tp["provider"] == PROVIDER] if len(tp) else tp
    return pd.to_datetime(tp["vintage"]).max().date() if len(tp) else None


def due_edition(today: date) -> date:
    """The most recent edition that should be out by `today` (1st of its month)."""
    cands = [date(today.year - k, m, 1) for k in (0, 1) for m, d in PUBLISHED if date(today.year - k, m, d) <= today]
    return max(cands)


def reminder(lake, today: date | None = None) -> dict | None:
    today = today or date.today()
    due = due_edition(today)
    have = latest_vintage(lake)
    if have is not None and have >= due:
        return None
    name = f"{due:%B %Y}"
    return {"key": "worldbank_cmo", "due": str(due), "have": str(have) if have else None,
            "title": f"World Bank Commodity Markets Outlook, {name}",
            "message": (f"The World Bank's {name} Commodity Markets Outlook should now be out"
                        + (f" (the latest loaded is {have:%B %Y})" if have else "") + ". Download the price forecasts "
                        "table (the Excel or PDF on the World Bank's Price Forecasts page), save it in "
                        "data\\inbox\\manual and click Update all data. It sets the gas price path when no current "
                        "forward prices are available."),
            "link": "https://www.worldbank.org/en/research/commodity-markets/price-forecasts"}

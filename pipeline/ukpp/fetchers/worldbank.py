"""Monthly commodity benchmarks from the World Bank Pink Sheet (CC BY 4.0, free).

The workbook link changes with each release, so it is discovered from the commodity-markets page
(or set [sources] world_bank_monthly_url in config.toml). Sheet "Monthly Prices": a few header
rows, then one row per month with periods written like 1960M01.
"""
from __future__ import annotations

import io
import re

import pandas as pd

from ..runlog import log

PAGE = "https://www.worldbank.org/en/research/commodity-markets"
LINK_RE = re.compile(r'https?://[^"\'\s>]+CMO-Historical-Data-Monthly\.xlsx', re.I)

# series code -> header text in the workbook (matched case-insensitively, ignoring footnote stars)
COLUMNS = {
    "GAS.EUROPE.IMF": "natural gas, europe",
    "GAS.JAPAN_LNG.IMF": "liquefied natural gas, japan",
    "GAS.US.WB": "natural gas, us",
    "COAL.AUSTRALIA.IMF": "coal, australian",
    "COAL.SOUTHAFRICA.WB": "coal, south african",
}


def find_url(http, cfg) -> str:
    url = cfg.get("sources", "world_bank_monthly_url", default="") if cfg else ""
    if url:
        return url
    html = http.get(PAGE, as_json=False, timeout=60).decode("utf-8", "replace")
    m = LINK_RE.search(html)
    if not m:
        raise RuntimeError("monthly workbook link not found on the World Bank commodity-markets page; "
                           "set [sources] world_bank_monthly_url in config.toml")
    return m.group(0)


def _norm(x) -> str:
    return re.sub(r"[\s*]+", " ", str(x)).strip().lower()


def parse_workbook(raw: bytes) -> pd.DataFrame:
    sheet = pd.read_excel(io.BytesIO(raw), sheet_name="Monthly Prices", header=None)
    hdr = None
    for i in range(min(15, len(sheet))):
        row = [_norm(v) for v in sheet.iloc[i].tolist()]
        if any(r.startswith("natural gas, europe") for r in row):
            hdr = i
            break
    if hdr is None:
        raise ValueError("header row with 'Natural gas, Europe' not found in 'Monthly Prices'")
    names = [_norm(v) for v in sheet.iloc[hdr].tolist()]
    body = sheet.iloc[hdr + 1:]
    periods = body.iloc[:, 0].astype(str).str.strip()
    ok = periods.str.fullmatch(r"\d{4}M\d{2}")
    body, periods = body[ok], periods[ok]
    dates = pd.to_datetime(periods.str.replace("M", "-", regex=False) + "-01")
    out = []
    for code, label in COLUMNS.items():
        idx = next((j for j, n in enumerate(names) if n == label), None)
        if idx is None:
            idx = next((j for j, n in enumerate(names) if n.startswith(label)), None)
        if idx is None:
            log.warning("World Bank: column '%s' not found", label)
            continue
        vals = pd.to_numeric(body.iloc[:, idx], errors="coerce")
        out.append(pd.DataFrame({"series_code": code, "obs_date": dates.values, "value": vals.values}))
    return pd.concat(out, ignore_index=True).dropna(subset=["value"]) if out else pd.DataFrame()


def fetch(http, lake, cfg, start) -> int:
    url = find_url(http, cfg)
    df = parse_workbook(http.get(url, as_json=False, timeout=180))
    if df.empty:
        return 0
    df = df[df["obs_date"] >= pd.Timestamp(start)]
    n = lake.write_daily(df)
    log.info("World Bank Pink Sheet: %d monthly points from %s", n, url.rsplit("/", 1)[-1])
    return n


def probe(http, cfg):
    url = find_url(http, cfg)
    return "ok", f"monthly workbook found: ...{url[-60:]}"

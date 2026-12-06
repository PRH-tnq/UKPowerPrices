"""DESNZ Energy and Emissions Projections (EEP), Annex M "Growth assumptions and prices": the government's long-term
GB wholesale electricity, gas and carbon price paths. Open Government Licence v3.0.

Found through the GOV.UK content API, so each new annual edition is picked up without changing anything:
    collection  /api/content/government/collections/energy-and-emissions-projections
    -> newest publication "energy-and-emissions-projections-<year>-to-<year>"
    -> its attachment titled "Annex M ..." (an .ods workbook), downloaded only when its address changes
The workbook is kept in data/inbox/desnz_eep/. Sheets used: Reference (central), FFP_Low and FFP_High (the low and
high fossil-fuel price cases); rows "Price - Wholesale" for Electricity (baseload) in p/kWh and Natural gas in p/therm,
and "Carbon price" for the Electricity supply sector in GBP/tCO2 (UK ETS plus Carbon Price Support), all in real
prices of the year named in the units ("2024 prices"; DESNZ deflates with the GDP deflator, UKPP re-bases with CPI).
Years from the publication year onwards are kept.

Into the third-party store, edition dated by the publication date:
  * "DESNZ EEP"          GBP/MWh baseload power  -> a forecaster view on the Synthesis page
  * "DESNZ EEP gas"      GBP/MWh (thermal)       -> one of the forecasters' gas paths (forecast/anchors.py)
  * "DESNZ EEP carbon"   GBP/tCO2 incl. CPS      -> one of the forecasters' carbon paths
"""
from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

import pandas as pd

from ..runlog import log

API = "https://www.gov.uk/api/content"
COLLECTION = "/government/collections/energy-and-emissions-projections"
SHEETS = {"Reference": "central", "FFP_Low": "low", "FFP_High": "high"}
P_THERM_TO_GBP_MWH = 1 / 100 / 0.0293071
ATTRIBUTION = "Contains public sector information licensed under the Open Government Licence v3.0 (DESNZ)."


def latest_publication(http) -> tuple[str, date, str]:
    """(base_path, first published, Annex M url) of the newest EEP edition."""
    col = http.get(API + COLLECTION, timeout=60)
    docs = [d for d in (col.get("links", {}) or {}).get("documents", []) or []
            if re.search(r"/energy-and-emissions-projections-\d{4}-to-\d{4}$", str(d.get("base_path", "")))
            and not d.get("withdrawn")]
    if not docs:
        raise RuntimeError("no Energy and Emissions Projections edition found in the GOV.UK collection")
    docs.sort(key=lambda d: (re.search(r"projections-(\d{4})", d["base_path"]).group(1), d.get("public_updated_at", "")))
    base = docs[-1]["base_path"]
    pub = http.get(API + base, timeout=60)
    first = pd.Timestamp(pub.get("first_published_at") or docs[-1].get("public_updated_at")).date()
    att = [a for a in (pub.get("details", {}) or {}).get("attachments", []) or []
           if str(a.get("title", "")).lower().startswith("annex m")]
    if not att:
        raise RuntimeError(f"{base}: no 'Annex M' attachment")
    return base, first, att[0]["url"]


def _year_cols(header: pd.Series) -> dict:
    out = {}
    for i, v in header.items():
        try:
            y = int(float(v))
        except (TypeError, ValueError):
            continue
        if 1990 < y < 2101:
            out[i] = y
    return out


def parse(content: bytes | str | Path, vintage: date, source: str = "") -> pd.DataFrame:
    """Annex M workbook -> third-party store rows for power, gas and carbon (central, low, high)."""
    from ..outlook.third_party import COLUMNS
    src = io.BytesIO(content) if isinstance(content, bytes) else content
    book = pd.read_excel(src, sheet_name=None, header=None, engine="odf")
    rows = []
    for sheet, scen in SHEETS.items():
        d = book.get(sheet)
        if d is None:
            log.warning("DESNZ EEP: sheet %s missing", sheet)
            continue
        hdr = d.index[d.iloc[:, 0].astype(str).str.strip().str.lower() == "metric"]
        if not len(hdr):
            continue
        cols = _year_cols(d.loc[hdr[0]])
        body = d.loc[hdr[0] + 1:]
        metric = body.iloc[:, 0].astype(str).str.strip().str.lower()
        cover = body.iloc[:, 1].astype(str).str.strip().str.lower()
        fuel = body.iloc[:, 2].astype(str).str.strip().str.lower()
        units = body.iloc[:, 3].astype(str)
        picks = [
            ("DESNZ EEP", (metric == "price - wholesale") & (fuel == "electricity (baseload)"), 10.0),
            ("DESNZ EEP gas", (metric == "price - wholesale") & (fuel == "natural gas"), P_THERM_TO_GBP_MWH),
            ("DESNZ EEP carbon", (metric == "carbon price") & (cover == "electricity supply sector"), 1.0),
        ]
        for prov, mask, factor in picks:
            if not mask.any():
                log.warning("DESNZ EEP %s: row for %s not found", sheet, prov)
                continue
            r = body[mask.values].iloc[0]
            u = units[mask.values].iloc[0]
            m = re.search(r"(\d{4}) prices", u)
            basis = f"real:{m.group(1)}" if m else "nominal"
            if prov == "DESNZ EEP" and "p/kwh" not in u.lower():
                raise ValueError(f"DESNZ EEP: electricity price units changed: {u}")
            if prov == "DESNZ EEP gas" and "therm" not in u.lower():
                raise ValueError(f"DESNZ EEP: gas price units changed: {u}")
            for c, y in cols.items():
                v = pd.to_numeric(r[c], errors="coerce")
                if pd.notna(v) and y >= vintage.year:
                    rows.append((prov, vintage, scen, date(y, 1, 1), "A", float(v) * factor, basis))
    df = pd.DataFrame(rows, columns=["provider", "vintage", "scenario", "period_start", "granularity", "value", "basis"])
    return df.assign(value=df["value"].round(4), source_file=source, file_hash="")[COLUMNS]


def fetch(http, lake, cfg, force: bool = False) -> int:
    from ..outlook.third_party import Store
    base, first, url = latest_publication(http)
    st = lake.state()
    if not force and st.get("desnz_eep_url") == url:
        log.info("DESNZ EEP: %s already loaded (%s)", base.rsplit("/", 1)[-1], first)
        return 0
    get = getattr(http, "get_once", None) or http.get
    content = get(url, timeout=180, as_json=False)
    folder = Path(cfg.inbox_dir) / "desnz_eep"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / url.rsplit("/", 1)[-1]).write_bytes(content)
    df = parse(content, first, url)
    if df.empty:
        raise RuntimeError("DESNZ EEP: Annex M read but no prices found")
    Store(lake.root).write(df)
    st = lake.state()
    st["desnz_eep_url"] = url
    lake.save_state(st)
    c = df[(df["provider"] == "DESNZ EEP") & (df["scenario"] == "central")].set_index("period_start")["value"]
    log.info("DESNZ EEP %s (published %s): %d values; central baseload %s",
             base.rsplit("/", 1)[-1], first, len(df),
             ", ".join(f"{y.year} {v:.0f}" for y, v in c.items() if y.year in (2030, 2035, 2040, 2050)))
    return len(df)


def probe(http):
    base, first, url = latest_publication(http)
    return "ok", f"{base.rsplit('/', 1)[-1]} published {first}; Annex M {url.rsplit('/', 1)[-1]}"

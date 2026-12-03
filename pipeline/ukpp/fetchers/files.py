"""Importers for manually downloaded price files.

Some daily series have no free API (GB gas SAP full history, UK/EU carbon,
TTF, Ofgem cap). Drop the file into data/inbox/manual/ and describe it in a
[[manual_series]] block in config.toml; `ukpp import-files` loads it.

Also handles the ONS "System Average Price (SAP) of gas" workbook directly.
"""
from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log


def _read_any(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(path)
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"cannot decode {path}")


def parse_dates(col: pd.Series, fmt: str | None = None, dayfirst: bool = True) -> pd.Series:
    """Parse a date column safely.

    An explicit `date_format` wins. Otherwise ISO dates (2026-11-12, year first) are parsed as ISO:
    pandas' dayfirst=True would otherwise read 2026-11-12 as 11 December. Anything else
    (12/11/2026, Excel dates) uses dayfirst, the UK convention.
    """
    if fmt:
        return pd.to_datetime(col, format=fmt, errors="coerce")
    if pd.api.types.is_datetime64_any_dtype(col):
        return pd.to_datetime(col, errors="coerce")
    txt = col.astype(str).str.strip()
    iso = txt.str.match(r"^\d{4}-\d{1,2}-\d{1,2}")
    out = pd.Series(pd.NaT, index=col.index, dtype="datetime64[ns]")
    if iso.any():
        out[iso] = pd.to_datetime(txt[iso].str.slice(0, 10), format="%Y-%m-%d", errors="coerce")
    if (~iso).any():
        out[~iso] = pd.to_datetime(txt[~iso], dayfirst=dayfirst, errors="coerce")
    return out


def import_manual(lake, cfg) -> int:
    total = 0
    for spec in cfg.get("manual_series", default=[]) or []:
        code = spec["code"].upper()
        src = spec.get("source", "OFGEM" if code.startswith("UK.RETAIL") else "MANUAL")
        registry.define_series(code, spec.get("name", code), spec.get("category", "manual"), spec.get("unit", ""),
                               src, fill_method=spec.get("fill_method", "ffill_limited"),
                               native_freq=spec.get("native_freq", "D"), region_code=spec.get("region_code"))
        files = sorted(glob.glob(str(cfg.inbox_dir / spec["file_glob"])))
        if not files:
            log.info("manual %-26s no file matching %s", code, spec["file_glob"])
            continue
        for f in files:
            df = _read_any(Path(f))
            dcol, vcol = spec["date_col"], spec["value_col"]
            if dcol not in df or vcol not in df:
                log.warning("manual %s: %s lacks columns %s/%s (has %s)", code, f, dcol, vcol, list(df.columns)[:10])
                continue
            dates = parse_dates(df[dcol], spec.get("date_format"), spec.get("dayfirst", True))
            vals = pd.to_numeric(df[vcol].astype(str).str.replace(",", "").str.replace("£", ""), errors="coerce")
            out = pd.DataFrame({"series_code": code, "obs_date": dates, "value": vals}).dropna()
            n = lake.write_daily(out)
            log.info("manual %-26s %6d rows from %s", code, n, Path(f).name)
            total += n
    return total


KWH_PER_THERM = 29.3071


def import_ons_sap(lake, cfg) -> int:
    """ONS SAP workbook(s) in inbox/ons/*.xlsx -> UK.GAS.SAP (p/therm)."""
    files = sorted(glob.glob(str(cfg.inbox_dir / "ons" / "*.xlsx")))
    if not files:
        return 0
    registry.define_series("UK.GAS.SAP", "GB gas price (System Average Price, SAP)", "gas_price", "p/therm", "NGT_SAP",
                           region_code="GBR", fill_method="ffill_limited")
    total = 0
    for f in files:
        book = pd.read_excel(f, sheet_name=None, header=None)
        for name, sheet in book.items():
            # locate a header row containing 'date'
            hdr = None
            for i in range(min(30, len(sheet))):
                vals = [str(v).strip().lower() for v in sheet.iloc[i].tolist()]
                if any(v == "date" or v.startswith("date") for v in vals):
                    hdr = i
                    break
            if hdr is None:
                continue
            df = sheet.iloc[hdr + 1:].copy()
            df.columns = [str(c).strip() for c in sheet.iloc[hdr].tolist()]
            dcol = next(c for c in df.columns if c.lower().startswith("date"))
            vcol = next((c for c in df.columns if "sap" in c.lower() and "7" not in c and "seven" not in c.lower()),
                        None)
            if vcol is None:
                continue
            out = pd.DataFrame({"series_code": "UK.GAS.SAP",
                                "obs_date": pd.to_datetime(df[dcol], errors="coerce", dayfirst=True),
                                "value": pd.to_numeric(df[vcol], errors="coerce")}).dropna()
            if not len(out):
                continue
            # ONS has published SAP in p/kWh (title: "pence per kilowatt hour"); the series is kept in p/therm
            title = " ".join(str(v) for v in sheet.iloc[:hdr].values.ravel() if pd.notna(v)).lower()
            per_kwh = "kilowatt hour" in title or "p/kwh" in title or "per kwh" in title
            if not per_kwh and "therm" not in title and out["value"].median() < 20:
                per_kwh = True       # no unit stated: p/therm has never been below ~20 since 2000, p/kWh rarely above
                log.warning("ONS SAP: no unit in %s [%s]; values look like p/kWh, converting", Path(f).name, name)
            if per_kwh:
                out["value"] = out["value"] * KWH_PER_THERM
            total += lake.write_daily(out)
            log.info("ONS SAP: %d rows from %s [%s], %s to %s%s", len(out), Path(f).name, name,
                     out["obs_date"].min().date(), out["obs_date"].max().date(),
                     " (converted from p/kWh to p/therm)" if per_kwh else "")
    return total

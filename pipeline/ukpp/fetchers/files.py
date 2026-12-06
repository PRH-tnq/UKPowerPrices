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


def _header_row(raw: pd.DataFrame) -> int | None:
    """Index of the first row (of the first 15) that names a date column and has at least two filled cells: files
    such as the UK ETS auction report put title lines above the column names."""
    for i in range(min(15, len(raw))):
        cells = [str(v).strip().lower() for v in raw.iloc[i].tolist() if pd.notna(v) and str(v).strip()]
        if len(cells) >= 2 and any(w in c for c in cells for w in DATE_WORDS):
            return i
    return None


def _read_any(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path)
        raw = pd.read_excel(path, header=None)
    else:
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(path, encoding=enc)
                raw = pd.read_csv(path, encoding=enc, header=None, skip_blank_lines=False, dtype=str,
                                  on_bad_lines="skip", engine="python")
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError(f"cannot decode {path}")
    if any(any(w in str(c).lower() for w in DATE_WORDS) for c in df.columns):
        return df
    i = _header_row(raw)
    if not i:                                            # no title lines found above the column names
        return df
    body = raw.iloc[i + 1:].reset_index(drop=True)
    body.columns = [str(c).strip() if pd.notna(c) else f"col{k}" for k, c in enumerate(raw.iloc[i].tolist())]
    log.info("%s: column names found on line %d (title lines above them skipped)", path.name, i + 1)
    return body.dropna(how="all")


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
        rest = txt[~iso]
        # numeric d/m/y or m/d/y: settle the order from the data (a first field over 12 must be a day, a second
        # field over 12 must be a day too) - US-style exports (MM/DD/YYYY) would otherwise be read as UK dates
        parts = rest.str.extract(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})")
        if parts.notna().all(axis=1).mean() > 0.9:
            a, b = pd.to_numeric(parts[0], errors="coerce"), pd.to_numeric(parts[1], errors="coerce")
            if (b > 12).any() and not (a > 12).any():
                dayfirst = False
            elif (a > 12).any():
                dayfirst = True
        out[~iso] = pd.to_datetime(rest, dayfirst=dayfirst, errors="coerce")
    return out


DATE_WORDS = ("date", "day", "time")
VALUE_WORDS = ("clearing", "settle", "close", "price", "last", "value")


def guess_columns(df: pd.DataFrame) -> tuple[str | None, str | None]:
    """(date column, value column) for files whose headers differ from the config: the first column whose name
    says date and whose values parse as dates; the first numeric column whose name says price, in VALUE_WORDS order."""
    dcol = None
    for c in df.columns:
        if any(w in str(c).lower() for w in DATE_WORDS) and parse_dates(df[c]).notna().mean() > 0.8:
            dcol = c
            break
    vcol = None
    for w in VALUE_WORDS:
        for c in df.columns:
            if c == dcol or w not in str(c).lower() or "change" in str(c).lower() or "%" in str(c):
                continue
            v = pd.to_numeric(df[c].astype(str).str.replace(",", "").str.replace("£", "").str.replace("€", ""),
                              errors="coerce")
            if v.notna().mean() > 0.8:
                vcol = c
                break
        if vcol is not None:
            break
    return dcol, vcol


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
                g_d, g_v = guess_columns(df)
                if g_d is None or g_v is None:
                    log.warning("manual %s: %s lacks columns %s/%s (has %s)", code, f, dcol, vcol, list(df.columns)[:10])
                    continue
                log.info("manual %s: %s has no %s/%s columns; using %r and %r", code, Path(f).name, dcol, vcol, g_d, g_v)
                dcol, vcol = g_d, g_v
            dates = parse_dates(df[dcol], spec.get("date_format"), spec.get("dayfirst", True))
            vals = pd.to_numeric(df[vcol].astype(str).str.replace(r"[^0-9.\-]", "", regex=True), errors="coerce")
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

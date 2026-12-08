"""Importers for other organisations' GB baseload price forecasts.

Drop new editions into the third-party folder (config `outlook.third_party_dir`) and run `ukpp outlook` (or press
Update all data). Each file is recognised by its contents, not its name:

    Aurora      'GBR Power Renewables Market Forecast' workbook: Central / Low / High, annual (sheets Central,
                Low, High) and monthly (sheet Monthly Prices); real GBP of the year named in 'Currency'
    Cornwall    'GB Power Curve Databook' (.xlsm): sheet Market data, 'Baseload electricity price forecasts',
    Insight     High / Central / Low at whatever granularity the workbook was saved with (annual, seasonal,
                quarterly or monthly); real GBP of the financial year named on the Control sheet
    Bloomberg   'EnergyForwards' workbook: sheet VALUES, the BASELOAD column of monthly forward prices as at the
                market close shown; money of the day (nominal)
    Any other   a CSV in the template layout (see TEMPLATE_COLUMNS / docs/OUTLOOK.md)

Aurora's and Cornwall Insight's gas and carbon price assumptions are imported too, as providers "<name> gas"
(GBP/MWh thermal) and "<name> carbon" (GBP/tCO2 incl. Carbon Price Support), in the edition's money. They feed the
forecast's gas and carbon paths (forecast/anchors.py), not the Synthesis page.

Every edition is kept (keyed by provider + vintage), so a new Aurora update sits beside the old one; the
synthesis uses the latest edition of each provider. Re-importing the same edition replaces it.

These files are licensed to you (Cornwall Insight: "no use or distribution outside of the client"). They are
read from your own folder, stored under data/ (not in git) and shown only in your portal.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log

PARSER_VERSION = 3          # 2: consultants' gas and carbon assumptions; 3: quarterly editions, CI Business Energy Cost file
COLUMNS = ["provider", "vintage", "scenario", "period_start", "granularity", "value", "basis", "source_file",
           "file_hash"]
TEMPLATE_COLUMNS = ["provider", "vintage", "basis", "scenario", "period", "value"]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], 1)}


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _month_year(text: str) -> date | None:
    """'July 2025 update', 'October 2025', 'Jul25', '202510' -> first of that month; 'Q4 2026', 'Q4_26' -> first
    month of that quarter (Aurora and Cornwall Insight name quarterly editions this way)."""
    t = text.lower()
    m = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s_\-]*'?(\d{4}|\d{2})(?!\d)", t)
    if m:
        y = int(m.group(2))
        return date(y + 2000 if y < 100 else y, MONTHS[m.group(1)], 1)
    m = re.search(r"(?<![a-z0-9])q([1-4])[\s_\-]*'?(20\d{2}|\d{2})(?!\d)", t)
    if m:
        y = int(m.group(2))
        return date(y + 2000 if y < 100 else y, 3 * int(m.group(1)) - 2, 1)
    m = re.search(r"(20\d{2})[\-_]?(0[1-9]|1[0-2])(?!\d)", t)
    if m:
        return date(int(m.group(1)), int(m.group(2)), 1)
    return None


def _granularity(starts: list) -> str:
    starts = sorted(d for d in starts if 1990 < d.year < 2101)
    if len(starts) < 2:
        return "A"
    d = float(np.median([(b - a).days for a, b in zip(starts, starts[1:])]))
    return "M" if d < 45 else "Q" if d < 120 else "S" if d < 250 else "A"


def _frame(provider, vintage, basis, rows, path, digest) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["scenario", "period_start", "granularity", "value"])
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.dropna(subset=["value"])
    df = df[df["value"] != 0]                                  # empty forward-curve cells are written as 0
    df["period_start"] = pd.to_datetime(df["period_start"]).dt.to_period("M").dt.to_timestamp().dt.date
    return df.assign(provider=provider, vintage=vintage, basis=basis, source_file=str(path), file_hash=digest)[COLUMNS]


# ----------------------------------------------------------------------------------------------- Aurora
def _is_aurora(wb) -> bool:
    names = set(wb.sheetnames)
    if not ({"Central", "Scenario Comparison"} <= names or "Monthly Prices" in names):
        return False
    for sheet in ("Central", "Monthly Prices"):
        if sheet in names:
            for r in wb[sheet].iter_rows(max_row=4, max_col=6, values_only=True):
                if any(isinstance(v, str) and "aurora" in v.lower() for v in r):
                    return True
    return False


def parse_aurora(wb, path, digest) -> pd.DataFrame:
    meta = {}
    for r in wb["Central"].iter_rows(max_row=5, max_col=6, values_only=True):
        vals = [v for v in r if v is not None]
        if len(vals) >= 2 and isinstance(vals[0], str):
            meta[vals[0].strip().lower()] = str(vals[1])
    vintage = _month_year(meta.get("title", "")) or _month_year(Path(path).name)
    m = re.search(r"real\s*(\d{4})", meta.get("currency", ""), re.I)
    basis = f"real:{m.group(1)}" if m else "nominal"
    rows, gas_rows, carbon_rows = [], [], []
    # annual, one sheet per scenario: the 'Wholesale price / Baseload / GBP/MWh' row under a Variable/Region/Units/years header
    for sc in ("Central", "Low", "High"):
        if sc not in wb.sheetnames:
            continue
        years, group = None, None
        for r in wb[sc].iter_rows(max_row=80, values_only=True):
            r = list(r)
            if "Variable" in r and "Units" in r:
                years = {i: int(v) for i, v in enumerate(r) if isinstance(v, (int, float)) and 2000 < v < 2100}
                continue
            if r[1] is not None:
                group = str(r[1]).strip().lower()
            if years and isinstance(r[2], str) and r[2].strip().lower() == "gas price":
                gas_rows += [(sc.lower(), date(y, 1, 1), "A", r[i]) for i, y in years.items()]     # GBP/MWh
            if years and isinstance(r[2], str) and r[2].strip().lower() == "carbon price":
                carbon_rows += [(sc.lower(), date(y, 1, 1), "A", r[i]) for i, y in years.items()]  # incl. CPS
            if years and group == "wholesale price" and isinstance(r[2], str) and r[2].strip().lower() == "baseload":
                rows += [(sc.lower(), date(y, 1, 1), "A", r[i]) for i, y in years.items()]
                break
    # monthly, all scenarios on one sheet
    if "Monthly Prices" in wb.sheetnames:
        hdr, var, scol = None, None, None
        for r in wb["Monthly Prices"].iter_rows(max_row=200, values_only=True):
            r = list(r)
            if "Variable" in r and "Scenario" in r:
                hdr = {i: v for i, v in enumerate(r) if isinstance(v, datetime) and 1990 < v.year < 2101}
                scol = r.index("Scenario")
                continue
            if hdr is None:
                continue
            lead = next((v for v in r[:scol] if v is not None), None)
            if lead is not None:
                var = str(lead).strip().lower()
            if var == "baseload" and isinstance(r[scol], str):
                rows += [(r[scol].strip().lower(), d.date(), "M", r[i]) for i, d in hdr.items()]
    out = [_frame("Aurora", vintage, basis, rows, path, digest)]
    if gas_rows:          # the commodity assumptions behind it, for the forecast's gas and carbon paths (anchors.py)
        out.append(_frame("Aurora gas", vintage, basis, gas_rows, path, digest))
    if carbon_rows:
        out.append(_frame("Aurora carbon", vintage, basis, carbon_rows, path, digest))
    return pd.concat(out, ignore_index=True)


# ------------------------------------------------------------------------------------- Cornwall Insight
def _is_ci(wb) -> bool:
    if "Market data" not in wb.sheetnames or "Control" not in wb.sheetnames:
        return False
    for r in wb["Control"].iter_rows(max_row=15, values_only=True):
        if any(isinstance(v, str) and "cornwall insight" in v.lower() for v in r):
            return True
    return False


def parse_ci(wb, path, digest) -> pd.DataFrame:
    basis, vintage = "nominal", None
    for r in wb["Control"].iter_rows(max_row=30, values_only=True):
        for v in r:
            if isinstance(v, str):
                m = re.search(r"real terms as of (\d{4})\s*[-/]\s*(\d{2,4})", v, re.I)
                if m:
                    basis = f"real:FY{m.group(1)}"
                elif re.search(r"real terms as of (\d{4})\b", v, re.I):
                    basis = "real:" + re.search(r"real terms as of (\d{4})", v, re.I).group(1)
    vintage = _month_year(Path(path).name)
    starts, rows, in_block = {}, [], False
    for r in wb["Market data"].iter_rows(max_row=80, values_only=True):
        r = list(r)
        labels = [v.strip() if isinstance(v, str) else v for v in r]
        if "Date Starting" in labels:
            starts = {i: v for i, v in enumerate(r) if isinstance(v, datetime) and 1990 < v.year < 2101}
            continue
        if any(isinstance(v, str) and v.lower().startswith("baseload electricity price forecast") for v in r):
            if rows:                                        # the second heading is the chart's; stop
                break
            in_block = True
            continue
        if in_block:
            lab = next((v for v in labels if isinstance(v, str) and v), None)
            if lab in ("High", "Central", "Low"):
                rows += [(lab.lower(), d, None, r[i]) for i, d in starts.items() if i < len(r)]
            elif rows and lab is not None:
                break
    g = _granularity(list(starts.values()))
    rows = [(s, d, g, v) for s, d, _, v in rows]
    if vintage is None:
        vintage = date.fromtimestamp(Path(path).stat().st_mtime).replace(day=1)
    out = [_frame("Cornwall Insight", vintage, basis, rows, path, digest)]
    gas = _ci_block(wb, "gas price forecasts")
    if gas:
        out.append(_frame("Cornwall Insight gas", vintage, basis,
                          [(sc, d, "A", v * P_THERM_TO_GBP_MWH) for sc, d, v in gas], path, digest))
    ets, cps = _ci_block(wb, "carbon ets price forecast"), _ci_block(wb, "carbon price support forecast")
    if ets:
        c = {(sc, d): v for sc, d, v in cps}
        out.append(_frame("Cornwall Insight carbon", vintage, basis,
                          [(sc, d, "A", v + c.get((sc, d), 0.0)) for sc, d, v in ets], path, digest))
    return pd.concat(out, ignore_index=True)


P_THERM_TO_GBP_MWH = 1 / 100 / 0.0293071


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ci_block(wb, title: str) -> list[tuple[str, date, float]]:
    """Annual High / Central / Low rows of a 'Market data' block whose heading starts with `title`: the year labels
    are on the row above the scenario rows."""
    out, in_block, years = [], False, None
    for r in wb["Market data"].iter_rows(max_row=200, values_only=True):
        r = list(r)
        if not in_block:
            if any(isinstance(v, str) and v.strip().lower().startswith(title) for v in r):
                in_block = True
            continue
        ys = {i: int(v) for i, v in enumerate(r) if (isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()))
              and 1990 < int(float(v)) < 2101}
        if len(ys) >= 3 and years is None:
            years = ys
            continue
        lab = next((v.strip() for v in r if isinstance(v, str) and v.strip() in ("High", "Central", "Low")), None)
        if years and lab:
            out += [(lab.lower(), date(y, 1, 1), _num(r[i])) for i, y in years.items() if i < len(r) and _num(r[i]) is not None]
        elif years and out:
            break
    return out


# ----------------------------------------------------------------- Cornwall Insight Business Energy Cost forecast
def _is_ci_bec(wb) -> bool:
    """Cornwall Insight's Business Energy Cost (BEC) workbook: a bill calculator that carries their quarterly
    Renewables & Power Market Forecast baseload prices on its 'Wholesale Price (Control Sheet)'."""
    if "Wholesale Price (Control Sheet)" not in wb.sheetnames:
        return False
    for r in wb["Wholesale Price (Control Sheet)"].iter_rows(max_row=40, values_only=True):
        if any(isinstance(v, str) and "cornwall insight" in v.lower() and "forecast" in v.lower() for v in r):
            return True
    return False


def _fy_start(v) -> int | None:
    m = re.fullmatch(r"\s*(20\d{2})\s*[-/]\s*(\d{2})\s*", str(v))
    return int(m.group(1)) if m and (int(m.group(1)) + 1) % 100 == int(m.group(2)) else None


def parse_ci_bec(wb, path, digest) -> pd.DataFrame:
    """The real-terms 'Baseload electricity price forecasts' block (Central / High / Low by financial year, April to
    March). Financial years become calendar years: year Y = 1/4 of FY (Y-1)-Y plus 3/4 of FY Y-(Y+1). The edition
    is the forecast's quarter ('Cornwall Insight Q3 2026 Renewables & Power Market Forecast' -> July 2026)."""
    vintage, basis, years, fy = None, None, None, {}
    in_block = False
    for r in wb["Wholesale Price (Control Sheet)"].iter_rows(max_row=60, values_only=True):
        r = list(r)
        texts = [v for v in r if isinstance(v, str)]
        if vintage is None:
            for v in texts:
                if "cornwall insight" in v.lower() and "forecast" in v.lower():
                    vintage = _month_year(v)
        head = next((v for v in texts if v.lower().startswith("baseload electricity price forecast")), None)
        if head is not None:
            if fy:                                            # the nominal block follows the real one: stop
                break
            m = re.search(r"(\d{4})\s*-\s*(\d{2})\s*real", head, re.I)
            if m:
                basis, in_block = f"real:FY{m.group(1)}", True
                years = {i: _fy_start(v) for i, v in enumerate(r) if _fy_start(v)}
            continue
        if in_block:
            lab = next((v.strip() for v in texts if v.strip() in ("Central", "High", "Low")), None)
            if lab is None:
                if fy:
                    break
                continue
            for i, y in (years or {}).items():
                if i < len(r) and _num(r[i]) is not None:
                    fy[(lab.lower(), y)] = _num(r[i])
    rows = []
    for sc in ("central", "high", "low"):
        ys = sorted(y for s, y in fy if s == sc)
        for y in ys[1:]:
            if (sc, y - 1) in fy:
                rows.append((sc, date(y, 1, 1), "A", 0.25 * fy[(sc, y - 1)] + 0.75 * fy[(sc, y)]))
    if vintage is None:
        vintage = _month_year(Path(path).name) or date.fromtimestamp(Path(path).stat().st_mtime).replace(day=1)
    return _frame("Cornwall Insight", vintage, basis or "nominal", rows, path, digest)


# --------------------------------------------------------------------------------------------- Bloomberg
def _is_bloomberg(wb) -> bool:
    if "VALUES" not in wb.sheetnames:
        return False
    return any(any(isinstance(v, str) and v.strip().upper() == "BASELOAD" for v in r)
               for r in wb["VALUES"].iter_rows(max_row=8, values_only=True))


def parse_bloomberg(wb, path, digest) -> pd.DataFrame:
    ws = wb["VALUES"]
    col, asat, rows = None, None, []
    for r in ws.iter_rows(max_row=400, values_only=True):
        r = list(r)
        if col is None:
            if any(isinstance(v, str) and v.strip().upper() == "BASELOAD" for v in r):
                col = next(i for i, v in enumerate(r) if isinstance(v, str) and v.strip().upper() == "BASELOAD")
            continue
        d, v = (r[col] if col < len(r) else None), (r[col + 1] if col + 1 < len(r) else None)
        if isinstance(d, datetime) and asat is None and not isinstance(v, (int, float)):
            asat = d.date()                                  # 'As at market close on:' date
            continue
        if isinstance(d, datetime) and isinstance(v, (int, float)) and 1990 < d.year < 2101:
            rows.append(("forward", d.date(), "M", v))      # contract month (dated to the delivery month)
    vintage = asat or _month_year(Path(path).name)
    return _frame("Bloomberg forwards", vintage, "nominal", rows, path, digest)


# --------------------------------------------------------------------------------------------- template
def parse_template(path, digest) -> pd.DataFrame:
    """CSV: provider, vintage (YYYY-MM-DD), basis (nominal | real:YYYY | real:FYYYYY), scenario, period (YYYY,
    YYYY-MM or YYYY-Qn), value (GBP/MWh baseload)."""
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    missing = set(TEMPLATE_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"{Path(path).name}: missing columns {sorted(missing)}")
    out = []
    for prov, part in df.groupby(["provider", "vintage", "basis"]):
        rows = []
        for _, r in part.iterrows():
            p = str(r["period"]).strip()
            if re.fullmatch(r"\d{4}", p):
                rows.append((str(r["scenario"]).lower(), date(int(p), 1, 1), "A", r["value"]))
            elif re.fullmatch(r"\d{4}-Q[1-4]", p, re.I):
                rows.append((str(r["scenario"]).lower(), date(int(p[:4]), 3 * int(p[-1]) - 2, 1), "Q", r["value"]))
            else:
                rows.append((str(r["scenario"]).lower(), pd.Timestamp(p).date(), "M", r["value"]))
        out.append(_frame(str(prov[0]), pd.Timestamp(prov[1]).date(), str(prov[2]), rows, path, digest))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=COLUMNS)


PARSERS = [(_is_aurora, parse_aurora), (_is_ci, parse_ci), (_is_ci_bec, parse_ci_bec), (_is_bloomberg, parse_bloomberg)]


def parse_file(path: str | Path) -> pd.DataFrame | None:
    """One file -> rows in COLUMNS, or None if it is not a recognised forecast."""
    import openpyxl
    path = Path(path)
    digest = _sha1(path)
    if path.suffix.lower() == ".csv":
        return parse_template(path, digest)
    if path.suffix.lower() not in (".xlsx", ".xlsm") or path.name.startswith("~$"):
        return None
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        for test, parse in PARSERS:
            if test(wb):
                df = parse(wb, path, digest)
                if df.empty:
                    raise ValueError(f"{path.name}: recognised as {parse.__name__[6:]} but no baseload prices found")
                return df
    finally:
        wb.close()
    return None


class Store:
    """data/lake/outlook/third_party.parquet: every edition imported so far."""

    def __init__(self, lake_root: Path):
        self.dir = Path(lake_root) / "outlook"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "third_party.parquet"

    def read(self) -> pd.DataFrame:
        if not self.path.exists():
            return pd.DataFrame(columns=COLUMNS)
        df = pd.read_parquet(self.path)
        for c in ("vintage", "period_start"):
            df[c] = pd.to_datetime(df[c]).dt.date
        return df

    def replace_providers(self, new: pd.DataFrame) -> None:
        """Write `new` and drop every earlier edition of its providers: for daily feeds (Smart Energy, LCCC) only the
        current curve belongs on the Synthesis page; their history is kept in the lake instead."""
        old = self.read()
        if len(new):
            old = old[~old["provider"].isin(set(new["provider"]))]
        pd.concat([old, new], ignore_index=True).to_parquet(self.path, index=False)

    def write(self, new: pd.DataFrame) -> None:
        old = self.read()
        if len(new):
            keys = set(zip(new["provider"], new["vintage"]))
            old = old[[k not in keys for k in zip(old["provider"], old["vintage"])]]
        pd.concat([old, new], ignore_index=True).to_parquet(self.path, index=False)


def import_dir(folder: str | Path, store: Store, seen: dict, force: bool = False) -> tuple[pd.DataFrame, dict, list]:
    """Parse every new or changed workbook / CSV under `folder` (recursively). `seen` maps path -> hash of files
    already imported. Returns (rows added, updated seen, messages)."""
    folder = Path(folder)
    if not folder.exists():
        return pd.DataFrame(columns=COLUMNS), seen, [f"third-party folder not found: {folder}"]
    added, msgs, seen = [], [], dict(seen)
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".xlsx", ".xlsm", ".csv") or p.name.startswith("~$"):
            continue
        try:
            h = f"{_sha1(p)}:{PARSER_VERSION}"          # a new parser version re-reads every file once
            if not force and seen.get(str(p)) == h:
                continue
            df = parse_file(p)
            seen[str(p)] = h
            if df is None:
                msgs.append(f"skipped (not a recognised forecast): {p.name}")
                continue
            added.append(df)
            v = df.groupby(["provider", "vintage"]).size()
            for (prov, vin), n in v.items():
                msgs.append(f"imported {prov} {vin:%b %Y} ({n} values, {df['basis'].iloc[0]}): {p.name}")
        except Exception as e:                                # one bad file must not stop the rest
            msgs.append(f"failed {p.name}: {type(e).__name__}: {e}")
            log.exception("outlook import: %s", p)
    new = pd.concat(added, ignore_index=True) if added else pd.DataFrame(columns=COLUMNS)
    if len(new):
        store.write(new)
    return new, seen, msgs

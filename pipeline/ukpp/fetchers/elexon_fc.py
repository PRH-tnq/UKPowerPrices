"""Elexon (BMRS Insights) system forecasts as they were issued: wind, demand and generation availability.

The short-term forecast can use what the system operator expected for the coming days, but only as it was known at
each forecast origin. So each issue is kept with its issue date (never overwritten by later revisions):

    WINDFOR   NESO transmission wind forecast, hourly MW, about 2 days ahead; the last issue before midnight UK
              time (issue times move with the clocks)                   archive from 2020
    NDFD      national demand forecast, daily MW, 2 to 14 days ahead; the 14:45 UK time issue  archive from 2023
    FOU2T14D  usable output by fuel type, daily MW, 2 to 14 days ahead; the 23:00 UTC issue archive from 2022
              -> nuclear, gas (CCGT + OCGT), interconnectors (all INT*), total
    OCNMFD    NESO generating plant surplus (margin over demand), daily MW, 2 to 14 days ahead; issued hourly, the
              last issue before midnight UK time                         archive from 2021

Stored in data/lake/elexon_fc/issues.parquet: issue_date (UTC day of the issue), target_date, metric, value (MW,
daily mean for wind). One request per dataset per issue day; the history loads newest first within a time budget per
run (default 10 minutes) and carries on next run, so the first full load spreads over a few updates (about 4,500
requests, plus about 2,100 for the margin). Days Elexon has nothing for are remembered and not asked again.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from ..runlog import log
from .elexon import BASE, _data

START = {"windfor": date(2020, 1, 1), "ndfd": date(2023, 1, 1), "fou": date(2022, 1, 1), "margin": date(2021, 1, 1)}
MINUTES = 10.0
COLUMNS = ["issue_date", "target_date", "metric", "value"]


def path(lake) -> Path:
    return Path(lake.root) / "elexon_fc" / "issues.parquet"


def read(lake) -> pd.DataFrame:
    p = path(lake)
    if not p.exists():
        return pd.DataFrame(columns=COLUMNS)
    d = pd.read_parquet(p)
    d["issue_date"] = pd.to_datetime(d["issue_date"])
    d["target_date"] = pd.to_datetime(d["target_date"])
    return d


# ------------------------------------------------------------------ parsing (one issue day each)
def parse_windfor(rows: list[dict], day: date) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    d = pd.DataFrame(rows)
    d["publishTime"] = pd.to_datetime(d["publishTime"], utc=True)
    d = d[d["publishTime"] == d["publishTime"].max()]               # the latest issue asked for
    t = pd.to_datetime(d["startTime"], utc=True).dt.tz_convert("Europe/London").dt.tz_localize(None).dt.normalize()
    g = pd.DataFrame({"target_date": t, "v": pd.to_numeric(d["generation"], errors="coerce")}).groupby("target_date")["v"]
    s = g.mean()[g.count() >= 20]                                  # whole days only (hourly values)
    s = s[s.index > pd.Timestamp(day)]
    return pd.DataFrame({"issue_date": pd.Timestamp(day), "target_date": s.index, "metric": "wind_fc", "value": s.values})


def parse_ndfd(rows: list[dict], day: date) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    d = pd.DataFrame(rows)
    d["publishTime"] = pd.to_datetime(d["publishTime"], utc=True)
    d = d[d["publishTime"] == d["publishTime"].max()]
    return pd.DataFrame({"issue_date": pd.Timestamp(day), "target_date": pd.to_datetime(d["forecastDate"]).values,
                         "metric": "demand_fc", "value": pd.to_numeric(d["demand"], errors="coerce").values})


def parse_fou(rows: list[dict], day: date) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    d = pd.DataFrame(rows)
    d["publishTime"] = pd.to_datetime(d["publishTime"], utc=True)
    d = d[d["publishTime"] == d["publishTime"].max()]
    d["v"] = pd.to_numeric(d["outputUsable"], errors="coerce")
    d["target_date"] = pd.to_datetime(d["forecastDate"])
    ft = d["fuelType"].astype(str).str.upper()
    groups = {"avail_nuclear": ft == "NUCLEAR", "avail_gas": ft.isin(["CCGT", "OCGT"]),
              "avail_interconnect": ft.str.startswith("INT"), "avail_total": ft.notna()}
    out = []
    for metric, m in groups.items():
        s = d[m].groupby("target_date")["v"].sum(min_count=1).dropna()
        out.append(pd.DataFrame({"issue_date": pd.Timestamp(day), "target_date": s.index, "metric": metric,
                                 "value": s.values}))
    return pd.concat(out, ignore_index=True)


def parse_margin(rows: list[dict], day: date) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    d = pd.DataFrame(rows)
    d["publishTime"] = pd.to_datetime(d["publishTime"], utc=True)
    d = d[d["publishTime"] == d["publishTime"].max()]
    return pd.DataFrame({"issue_date": pd.Timestamp(day), "target_date": pd.to_datetime(d["forecastDate"]).values,
                         "metric": "margin_fc", "value": pd.to_numeric(d["surplus"], errors="coerce").values})


def _utc(day: date, hhmm: str) -> str:
    """UK local clock time on `day` as a UTC timestamp for the API (issue times follow the UK clock)."""
    t = pd.Timestamp(f"{day} {hhmm}").tz_localize("Europe/London").tz_convert("UTC")
    return t.strftime("%Y-%m-%dT%H:%MZ")


def _request(http, name: str, day: date) -> list[dict]:
    if name == "windfor":
        # issued several times a day; the latest before midnight UK time (17:00-23:59 local covers both the
        # winter 18:30 / 22:30 UTC and the summer 16:30 / 19:30 UTC issues; 23:30 UTC in summer is already the next
        # UK day and is left out)
        return _data(http.get(f"{BASE}/datasets/WINDFOR",
                              params={"publishDateTimeFrom": _utc(day, "17:00"), "publishDateTimeTo": _utc(day, "23:59")}))
    if name == "ndfd":                                          # 14:45 UK time
        return _data(http.get(f"{BASE}/datasets/NDFD",
                              params={"publishDateTimeFrom": _utc(day, "14:30"), "publishDateTimeTo": _utc(day, "15:00")}))
    if name == "margin":                                        # hourly issues; the last before midnight UK time
        return _data(http.get(f"{BASE}/datasets/OCNMFD",
                              params={"publishDateTimeFrom": _utc(day, "22:00"), "publishDateTimeTo": _utc(day, "23:59")}))
    return _data(http.get(f"{BASE}/datasets/FOU2T14D",
                          params={"publishDateTimeFrom": f"{day}T22:45Z", "publishDateTimeTo": f"{day}T23:15Z"}))


PARSE = {"windfor": parse_windfor, "ndfd": parse_ndfd, "fou": parse_fou, "margin": parse_margin}


def fetch(http, lake, end: date | None = None, minutes: float = MINUTES, clock=time.monotonic) -> int:
    """Issues not yet held, newest first, within `minutes`; resumes next run."""
    end = end or date.today() - timedelta(days=1)
    have = read(lake)
    st = lake.state()
    empty = {k: set(v) for k, v in (st.get("elexon_fc_empty_v2") or {}).items()}
    metric_of = {"windfor": ["wind_fc"], "ndfd": ["demand_fc"], "fou": ["avail_total"], "margin": ["margin_fc"]}
    todo = []
    for name, start in START.items():
        held = pd.to_datetime(have.loc[have["metric"].isin(metric_of[name]), "issue_date"])
        done = {d.date().isoformat() for d in held} | empty.get(name, set())
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        todo += [(d, name) for d in days if d.isoformat() not in done]
    todo.sort(reverse=True)                                     # newest first: the recent past matters most
    t0, parts, n_req = clock(), [], 0
    for d, name in todo:
        if n_req and clock() - t0 > minutes * 60:
            break
        n_req += 1
        try:
            df = PARSE[name](_request(http, name, d), d)
        except Exception as e:
            log.warning("Elexon forecasts %s %s: %s", name, d, str(e)[:160])
            continue
        if df.empty:
            if d < date.today() - timedelta(days=7):              # old and empty: Elexon has none, do not ask again
                empty.setdefault(name, set()).add(d.isoformat())
            continue
        parts.append(df)
    new = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)
    if len(new):
        allr = pd.concat([have, new], ignore_index=True).drop_duplicates(["issue_date", "target_date", "metric"], keep="last")
        p = path(lake)
        p.parent.mkdir(parents=True, exist_ok=True)
        allr.sort_values(["metric", "issue_date", "target_date"]).to_parquet(p, index=False)
    st = lake.state()
    st["elexon_fc_empty_v2"] = {k: sorted(v) for k, v in empty.items()}
    lake.save_state(st)
    left = len(todo) - n_req
    log.info("Elexon forecasts: %d issue requests, %d rows added; %s", n_req, len(new),
             f"{left} issue days still to load (next run)" if left > 0 else "history complete")
    return len(new)


def probe(http):
    d = date.today() - timedelta(days=1)
    out = []
    for name in ("windfor", "ndfd", "fou", "margin"):
        df = PARSE[name](_request(http, name, d), d)
        out.append(f"{name} {len(df)} rows")
    return ("ok" if all(not x.endswith(" 0 rows") for x in out) else "partial"), "; ".join(out) + f" (issued {d})"


# ------------------------------------------------------------------ features for the short-term model
def features(lake, index: pd.DatetimeIndex, h: int) -> pd.DataFrame:
    """For each origin t: the latest issue known by the end of day t (issued on t, else t-1) for day t+h.
    Wind for h <= 3, demand and availability for 1 <= h <= 14 (an issue covers 2-14 days after its issue day, so
    h = 1 comes from the previous day's issue). Also each metric against its own recent level, which is what moves
    the price. Empty frame when nothing is held."""
    iss = read(lake)
    out = pd.DataFrame(index=index)
    if iss.empty:
        return out
    iss["lead"] = (iss["target_date"] - iss["issue_date"]).dt.days
    for metric, max_h in (("wind_fc", 3), ("demand_fc", 14), ("avail_nuclear", 14), ("avail_gas", 14),
                          ("avail_interconnect", 14), ("margin_fc", 14)):
        if h > max_h:
            continue
        m = iss[iss["metric"] == metric]
        if m.empty:
            continue
        same = m[m["lead"] == h].set_index("issue_date")["value"]
        prev = m[m["lead"] == h + 1].set_index("issue_date")["value"]
        prev.index = prev.index + pd.Timedelta(days=1)            # issued the day before the origin
        s = same.reindex(index).fillna(prev.reindex(index))
        if s.notna().sum() == 0:
            continue
        k = metric.replace("_fc", "")
        out[f"fc_{k}"] = s
        out[f"fc_{k}_vs30"] = s - s.rolling(30, min_periods=10).mean().shift(1)
    return out

"""Point-in-time alignment: date every value by when it was publicly known, not by the period it describes.

Without this, slow series leak the future into a correlation or forecast test. A World Bank monthly
average is stored on the 1st of its month and filled forward, so on 2 March the panel already "knows"
the average for the whole of March, which is not published until early April. Correlating that
against the daily power price makes the monthly series look like a strong next-day predictor when
much of the relationship is the two series averaging over the same days.

Rules (the shift is applied per observation before the daily panel is filled forward):

| Series | Stored on | Treated as known from |
|---|---|---|
| Monthly (native_freq M) | 1st of the month | last day of the month + publication delay (World Bank: 5 days) |
| Quarterly (Q) | 1st of the quarter | quarter end + 30 days |
| Annual (A) | 31 December | + 180 days (the Statistical Review appears around June) |
| Project-derived capacity / reserves | commissioning date | + 183 days: year-only dates are placed at 1 July, so a unit dated "2015" may have come online in December |
| Daily gas data (SAP +1 day; National Gas flows +2; GIE storage +1) and NESO demand/interconnectors (+21: published three weeks in arrears) | the day | after their publication delay |
| Daily market and weather data | the day | that day: lag 1 means "known by the end of yesterday" |

Daily EIA spot prices reach the EIA API up to a week late, but the prices themselves were published by price reporters
on the day, so they keep their own date. If a live forecast is fed from the EIA API, use
leads of 7 days or more for those series.
"""
from __future__ import annotations

import pandas as pd

PUBLICATION_DELAY_DAYS = {"WB_PINK": 5}     # after the end of the period, by source code
DEFAULT_MONTHLY_DELAY = 5
QUARTERLY_DELAY = 30
ANNUAL_DELAY = 180
PROJECT_DERIVED_DELAY = 183                  # covers year-only dates placed mid-year
# daily series published after the day they describe, by source code
DAILY_DELAY_DAYS = {
    "NGT_SAP": 1,     # SAP for a gas day (06:00-06:00) is final the next morning
    "NGT": 2,         # National Gas allocations are D+2 publications
    "NESO": 21,       # NESO historic demand data is "populated 21 days in arrears" (data portal, Dec 2026)
    "GIE_AGSI": 1,    # AGSI+ publishes the previous gas day
}


def availability_rule(sd) -> tuple[str, int]:
    """(kind, delay_days) for a SeriesDef; kind is 'day', 'month', 'quarter' or 'year'."""
    if sd is None:
        return "day", 0
    freq = (sd.native_freq or "D").upper()
    if freq == "M":
        return "month", PUBLICATION_DELAY_DAYS.get(sd.source, DEFAULT_MONTHLY_DELAY)
    if freq == "Q":
        return "quarter", QUARTERLY_DELAY
    if freq == "A":
        return "year", ANNUAL_DELAY
    if sd.source == "DERIVED" and sd.category in ("capacity", "reserves"):
        return "day", PROJECT_DERIVED_DELAY
    return "day", DAILY_DELAY_DAYS.get(sd.source, 0)


def available_dates(dates: pd.Series, kind: str, delay: int) -> pd.Series:
    d = pd.to_datetime(dates)
    if kind == "month":
        d = d + pd.offsets.MonthEnd(0)
    elif kind == "quarter":
        d = d + pd.offsets.QuarterEnd(0)
    # 'year': annual points are already stored on 31 December
    return d + pd.Timedelta(days=delay)


def point_in_time(long: pd.DataFrame, get_def, keep: set[str] | None = None) -> pd.DataFrame:
    """Re-date each observation to its availability date. `keep` series (the target) are left as they are."""
    parts = []
    for code, part in long.groupby("series_code", sort=False):
        if keep and code in keep:
            parts.append(part)
            continue
        kind, delay = availability_rule(get_def(code))
        if kind == "day" and delay == 0:
            parts.append(part)
            continue
        part = part.sort_values("obs_date").assign(obs_date=available_dates(part["obs_date"], kind, delay).values)
        parts.append(part)
    return pd.concat(parts, ignore_index=True) if parts else long

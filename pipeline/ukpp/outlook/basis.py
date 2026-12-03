"""One price basis for forecasts quoted in different money.

A basis is written as a short string:
    "nominal"        money of the day (Bloomberg forwards)
    "real:2024"      real, calendar-year-2024 average prices (Aurora)
    "real:FY2024"    real, financial year April 2024 - March 2025 (Cornwall Insight's "2024-25")
    "real:2025"      ...

Everything is converted to real GBP of `ref_year` (default: the year of the latest UKPP forecast) with the ONS
CPI index (UK.CPI.D7BT). Years after the last CPI month use `future_inflation` (default 2% a year, the Bank of
England target); a partly published year uses its average to date.
"""
from __future__ import annotations

import re

import pandas as pd

CPI_CODE = "UK.CPI.D7BT"


class Deflator:
    def __init__(self, monthly_cpi: pd.Series | None, future_inflation: float = 0.02):
        self.g = float(future_inflation)
        s = monthly_cpi.dropna().sort_index() if monthly_cpi is not None else pd.Series(dtype=float)
        s.index = pd.to_datetime(s.index).to_period("M")
        self.monthly = s

    @classmethod
    def from_lake(cls, lake, future_inflation: float = 0.02) -> "Deflator":
        try:
            df = lake.read_daily([CPI_CODE])
            s = pd.Series(df["value"].values, index=pd.to_datetime(df["obs_date"]))
        except Exception:
            s = None
        return cls(s, future_inflation)

    @property
    def has_data(self) -> bool:
        return len(self.monthly) > 0

    def month_level(self, period: pd.Period) -> float:
        """CPI of one month: published where available, else extended at `future_inflation` (backwards too)."""
        if not self.has_data:                                     # no CPI yet: pure assumption from Jan 2025
            return (1 + self.g) ** ((period - pd.Period("2025-01", "M")).n / 12)
        if period in self.monthly.index:
            return float(self.monthly.loc[period])
        first, last = self.monthly.index.min(), self.monthly.index.max()
        ref = last if period > last else first
        return float(self.monthly.loc[ref]) * (1 + self.g) ** ((period - ref).n / 12)

    def year_level(self, year: int, start_month: int = 1) -> float:
        """Average price level of 12 months from `start_month` of `year` (1 = calendar year, 4 = financial year)."""
        p0 = pd.Period(year=year, month=start_month, freq="M")
        return sum(self.month_level(p0 + i) for i in range(12)) / 12

    def level(self, basis: str) -> float:
        m = re.fullmatch(r"real:(FY)?(\d{4})", basis.strip())
        if not m:
            raise ValueError(f"unknown price basis {basis!r}; use nominal, real:YYYY or real:FYYYYY")
        return self.year_level(int(m.group(2)), 4 if m.group(1) else 1)

    def to_real(self, values, periods, basis: str, ref_year: int) -> pd.Series:
        """Values with period start dates -> real GBP of ref_year (calendar-year average prices)."""
        target = self.year_level(ref_year)
        per = pd.to_datetime(pd.Series(list(periods))).dt.to_period("M")
        if basis.strip() == "nominal":
            f = [target / self.month_level(p) for p in per]
        else:
            f = [target / self.level(basis)] * len(per)
        return pd.Series(pd.Series(list(values), dtype=float).values * pd.Series(f).values)

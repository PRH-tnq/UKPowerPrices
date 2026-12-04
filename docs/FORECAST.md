# Price forecast and news

The **Forecast** page shows the GB day-ahead baseload price forecast to any date you choose up to 10 years after
the last price (the horizon moves forward with every run; `[forecast] horizon_years` in config.toml), with a 10–90%
band, five scenarios, the assumptions behind them and how accurate the method has been.

## How it works

| Horizon | Model | Inputs |
|---|---|---|
| 1–45 days | Short-term: one ridge regression per horizon (1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 90 days) predicting the price change | Recent prices; gas (SAP); wind; demand; interconnector flows; nuclear output; European day-ahead prices; gas storage and flows; Brent; GBP/EUR; news features; the target day's weekday, season and holidays |
| 45–90 days | Linear blend from the short-term to the long-term model | |
| 90 days + | Long-term: monthly price = f(gas price, low-carbon share of generation, season), simulated 2,000 times | Gas follows its fitted mean-reverting process; wind, solar and nuclear capacity follow the project pipeline in your database; demand grows 1% a year |

Every input is dated by when it was published (`analysis/timing.py`), so nothing a forecast uses was unknown
on the day it was made.

**Bands.** Short-term: the 10% and 90% points of the model's own out-of-sample errors over the last three years,
scaled to the last 30 days' price volatility. Long-term: the spread of the 2,000 simulations, which combine gas
price shocks, uncertainty in the fitted coefficients and the model's leftover error.

**Scenarios.** One assumption changes at a time:

| Scenario | Change |
|---|---|
| Central | Gas returns towards its fitted long-run level; pipeline built at historical rates |
| Low gas / High gas | Gas long-run level x0.7 / x1.5 |
| Slow build / Fast build | Half / 1.25x the pipeline additions, with build rate limited to 1x / 2x the record year (central 1.5x) |

**Capacity pipeline** (`forecast/pipeline_build.py`). Probabilities and lags come from your REPD history:
the share of consented capacity that was built (falling with how long a consent has sat unbuilt), the time
from consent to operation, and the approval rate. Projects with estimated dates in the database (Hinkley
Point C, AGR closures) use those dates. Additions are capped at 1.5x the largest year on record.

**Accuracy** (on your data, 3 Dec 2026). Out of sample, the short-term model beats "no change" by 10–19%
from 1 to 45 days, 8% at 60 days, and loses at 90 days (where the blend has handed over). The long-term model
loses to "the last three months' average" at 3 months and wins by 19% at 12 months and 40% at 24 months. About
75–80% of outcomes fell inside the 10–90% bands. These figures are recomputed on every run and shown on the
page.

**PESTEL.** From day 45 (fully from day 90) the forecast includes the live PESTEL adjustment: the news-weighted
factors UKPP's model does not cover, scored by Claude as changes from the model (docs/PESTEL.md). The scenario
*Model only (before PESTEL)* is the forecast without it; the accuracy figures are for the model alone.

**Real or nominal.** The model works in today's money (real £ of the forecast year): the long-term model is fitted
to monthly prices and gas converted to that money with ONS CPI, so its long-run gas level is a real average. The *Prices* switch on the
Forecast, PESTEL, Synthesis and Snapshots pages shows everything either in that money or in money of the day
(nominal), converting with ONS CPI by month and 2% a year after the last published month. Actual prices are
nominal by nature and are deflated in real mode. The choice is remembered in the browser.

**Snapshots.** *Save snapshot* (Forecast, PESTEL, Synthesis and Snapshots pages) stores the whole model output -
every scenario daily, drivers, skill, the PESTEL analysis, the synthesis and the CPI - in the database under a
label. The Snapshots page lists them, reopens one (with today's forecast for comparison), downloads it as JSON or
deletes it. Snapshots are kept until deleted; the database otherwise keeps only the latest 10 forecast runs.

**Report.** *Produce report* (Overview and Forecast pages, or the Report page) builds a professional report from the
live model, about 13 A4 pages:
1. cover with key figures and contents;
2. executive summary;
3. the market today (price statistics by year, price and gas history);
4. how the models work, with the fitted parameters;
5. statistical tests and out-of-sample accuracy;
6. key drivers (correlations and Granger tests);
7. projects and the capacity path;
8. PESTEL;
9. scenarios;
10. comparison with other forecasts;
11. the forecast over 1, 2, 3, 5 and 10 years, with risks;
12. appendix of sources and glossary.

*Print / Save as PDF* uses the browser's print dialog, with A4 page breaks set. *Download HTML* saves a
self-contained copy with the charts as images. The narrative is written from the figures, and the report follows
the Real/Nominal switch. The forecast runs exactly 10 years ahead of the last price; the year-10 window is the
twelve months that end there.

**Other forecasts.** The Synthesis page (docs/OUTLOOK.md) compares this forecast with the PESTEL model, Aurora,
Cornwall Insight and market forwards, and averages them. Tick *Other forecasts* on this page to draw them as annual
steps. Neither changes this forecast.

**Data health.** Each run lists short-term inputs that are missing or more than 7 days old at the forecast date
(run summary and `params.data_health`). The model fills such an input with its average, so the forecast still
runs, but without that input's information.

**Accuracy bands.** The out-of-sample coverage shown is measured with exactly the band the live forecast uses (the
last three years of errors, only errors already known at each origin).

**Not included.** Carbon prices (no free daily source), forward gas and power curves (licensed), policy
changes not in the project database. The long-term model holds the low-carbon share at most 15 points above
the highest month seen, because beyond that it would be extrapolating.

## News

Articles come from three places:

1. **The OilForecast archive** (`C:/Projects/OilForecast/data/news_raw.csv` and `news_categorized.csv`):
   about 22,000 headlines from 2010, re-imported each run. Without duplicates, company stock news and the
   sources OilForecast already treats as noise, about 13,700 remain.
2. **UK energy RSS feeds**: Guardian, Carbon Brief, Current±, Energy Live News, DESNZ, Ofgem, BBC, Sky,
   Offshore Energy, LNG World News, Oxford Energy, Euractiv, reNEWS.
3. **NYT backfill** (`ukpp news --backfill`): 12 GB power and European gas queries, quarter by quarter from
   2016, about 500 requests. NYT allows 500 a day, so it takes one or two runs.

Claude labels each article for its effect on the **GB power price**: category (gas supply, storage, conflict,
sanctions, weather, renewables build-out, nuclear, plant outages, European power, policy, carbon, demand, oil,
other), direction, magnitude, confidence, relevance (0–3) and horizon. The OilForecast labels were for oil
prices, so everything is labelled afresh.

Daily features (`news/features.py`) are averages and shares, not counts, because the number of articles
collected changes a lot over the years. They feed the correlation scan, the forecasting tests and the
short-term model like any other series.

**Cost.** About $0.60 per 1,000 articles with Claude Haiku 4.5, 25 articles per request. The full archive is
about $8; new articles add a few cents a day. Each run prints the actual spend.

**Keys.** Taken from `config.toml` `[api_keys]` `anthropic` / `nyt`. If those are empty, they are read from
OilForecast's `.env`, without being copied or logged.

## Commands

```powershell
python -m ukpp news --dry-run          # collect articles and show what labelling would cost; no API calls
python -m ukpp news --label-all        # first run: label everything (about $8)
python -m ukpp news --backfill         # add the NYT GB-power backfill (resumable)
python -m ukpp news                    # daily: collect, label the last 45 days' new articles, rebuild features
python -m ukpp forecast --to 2030-12-31
python -m ukpp sync
```

`run_daily.bat` runs `news` and `forecast` every day. The database keeps the latest 10 forecast runs; older ones
stay in `data/reports/forecast`.

## Tests

- `tests/test_forecast.py`: a planted 2-day lead is found (skill 25–65%); on a random walk no skill is claimed and bands hold ~80%.
- `tests/test_news.py`: storage without duplicates, labelling through a fake Claude client (25 per request), features.
- `tests/run_e2e.py`: the full pipeline including `news --dry-run` and `forecast` on the synthetic world.

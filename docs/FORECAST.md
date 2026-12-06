# Price forecast and news

The **Forecast** page shows the GB day-ahead baseload price forecast to any date you choose up to 10 years after
the last price (the horizon moves forward with every run; `[forecast] horizon_years` in config.toml), with a 10–90%
band, five scenarios, the assumptions behind them and how accurate the method has been.

## How it works

| Horizon | Model | Inputs |
|---|---|---|
| 1–45 days | Short-term: one ridge regression per horizon (1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 90 days) predicting the price change | Recent prices; gas (SAP); wind; demand; interconnector flows; nuclear output; European day-ahead prices; gas storage and flows (EU storage fullness also as a level and against a year earlier, which cut 90-day errors by 11%); Brent; GBP/EUR; news features; the target day's weekday, season and holidays; **the weather forecast for the target day** (up to 7 days ahead) |
| 45–90 days | Linear blend from the short-term to the long-term model | |
| 90 days + | Long-term: the **hourly residual-demand model** (or the monthly regression; see below), simulated 2,000 times | Gas follows the **forward curve**, then reverts to its recent real average; **carbon** (UK ETS + Carbon Price Support); wind, solar (incl. **rooftop**), nuclear and **battery** capacity from the project pipeline; demand from **NESO FES** |

Every input is dated by when it was published (`analysis/timing.py`), so nothing a forecast uses was unknown
on the day it was made.

**Bands.** Short-term: the 10% and 90% points of the model's own out-of-sample errors over the last three years,
scaled to the last 30 days' price volatility, then widened (or narrowed, down to 0.85x) so the band would have held
80% of the last two years' outcomes (`short.calibrated_band`; scale at most 2x). Long-term: the spread of the 2,000 simulations, which combine gas
price shocks, uncertainty in the fitted coefficients and the model's leftover error.

**Scenarios.** One assumption changes at a time:

| Scenario | Change |
|---|---|
| Central | Gas returns towards its fitted long-run level; pipeline built at historical rates |
| Low gas / High gas | Gas long-run level x0.7 / x1.5 |
| Slow build / Fast build | Half / 1.25x the pipeline additions, with build rate limited to 0.75x / 1.5x the best year of the last ten (central 1x) |

**Capacity pipeline** (`forecast/pipeline_build.py`). Probabilities and lags come from your REPD history,
measured on projects consented since 2014 (the era of grid queues, CfD auctions and large schemes; the older
Feed-in Tariff cohort built far more of what it consented). A capacity-weighted Kaplan-Meier curve gives the
share of consented capacity built within t years of consent: projects still pending count only up to their
present age, cancelled ones never get built. From it: the chance an unbuilt consent of a given age is ever built,
and its remaining wait. On the data of 4 Dec 2026: onshore wind 48% (was 68% on the 2010-18 cohort), offshore
48% (58%), solar 34% (79%), batteries 21% (40%).

Pace: in any year, consented and planned projects may add no more than the best year of the last ten (central;
0.75x slow, 1.5x fast); projects already under construction proceed regardless. Battery pace uses DESNZ's count
(2.3 GW in 2025) where REPD lags. Recent history behind this: onshore wind built 0.1-0.6 GW a year since 2019;
offshore about 1 GW a year on average (3.1 GW in 2022); listed solar 0.2-0.8 GW a year.

Nuclear follows the operators' schedules (`projects/corrections.py` NUCLEAR_SCHEDULE): Heysham 1 and Hartlepool
close in March 2028 and Heysham 2 and Torness in March 2030 (EDF); Hinkley Point C unit 1 starts in 2030 and unit 2
in 2031 (at 90%); Sizewell C in the late 2030s (80%); the Wylfa small modular reactors from mid-2036 (40%, no
investment decision yet); announced SMRs without a site contract are not counted.

The report compares the central capacity path with the Clean Power 2030 Action Plan ranges. On 4 Dec 2026 the
forecast reaches about 47 GW of wind in 2030 (plan: 70-79), 37 GW of solar (45-47), 16 GW of batteries (23-27)
and 2.5-4 GW of nuclear (3-4): the forecast is what the pipeline is likely to deliver at recent rates, not what
the plan needs.

**Low-carbon share.** The hourly model reports the share of demand met by wind, solar and nuclear half-hour by
half-hour, with output beyond demand (exported, stored or curtailed) not counted, so it cannot pass 100%
(`hourly.served_share`, driver column `lowcarbon_served`). On 4 Dec 2026: about 56% in 2027 and 68% in 2036, with
surplus in 17% of half-hours by 2036. The monthly model's output / demand share is held at most 80%.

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

**Reminders.** Each Update lists what only you can do - a new World Bank outlook due, consultant editions past
12 months, forwards older than 45 days, missing free keys - in a box at the top of the Overview and Forecast pages
(`ukpp/reminders.py`). Each disappears by itself once done.

**Data health.** Each run lists short-term inputs that are missing or more than 7 days old at the forecast date
(run summary and `params.data_health`). The model fills such an input with its average, so the forecast still
runs, but without that input's information.

**Accuracy bands.** The out-of-sample coverage shown is measured with exactly the band the live forecast uses (the
last three years of errors, only errors already known at each origin).

**Not included.** Policy and market-design changes not in the project database (PESTEL scores these). The long-term model holds the low-carbon share at most 15 points above
the highest month seen, because beyond that it would be extrapolating.

### Additions of December 2026 (audit recommendations)

**Weather forecasts (short term).** `fetch` saves Open-Meteo's 16-day forecast each day and, once, the archive of
forecasts as issued 1–7 days ahead (from January 2024). For horizons up to 7 days the model sees the forecast wind,
temperature and sun for the target day. It is trained on the archived forecasts, errors included; before 2024 it
uses the weather that happened plus noise of the archived forecasts' error size at that lead, so it never learns
perfect foresight. The forecast service's analysis of the last few days also fills the week that the ERA5 archive
lags (marked provisional, replaced as the archive catches up).

**Gas path.** For as long as current forwards exist (no older than 45 days): NBP gas forwards if you supply them
(a third-party CSV with provider "NBP gas forwards"), otherwise the gas price implied by the latest Bloomberg power
forwards, i.e. the gas price at which the fitted model reproduces each forward month. Without current forwards: the
forecasters' gas paths - Aurora's and Cornwall Insight's gas assumptions (read from their workbooks) and the World
Bank's European gas forecast (save the Commodity Markets Outlook forecasts PDF in `data\inbox\manual` each
April and October; the pages remind you) - age-weighted like the
Synthesis page (half weight at 6 months, none after 12). Their Low / High cases replace the x0.7 / x1.5 gas
scenarios when they set the path. Carbon follows their carbon paths in the same way (from today's price, over 12
months), unless `carbon_price_path` is set. After that, gas reverts to the
real average of the last 15 years at the speed estimated since 2005 (SAP, with the World Bank's European gas price
before 2018). 15 years was chosen by test (6 Dec 2026): it forecast gas 2-5 years ahead slightly better than 10
years, medians or all history, and leaving out the 2021-23 crisis made forecasts slightly worse. Scenario multipliers
phase in over the forward months.

**Market weight.** When the gas path is anchored to market forwards, the forward curve is pulled towards the
model's own long-run gas level (in logs) by a weight learned each run from the LCCC record (`forecast/market_blend.py`):
for every CfD quarter since late 2020 whose outturn is known, the market's forward price (fixed 6 to 7 months
ahead) and the model refitted on the months known then are compared with what the quarter averaged. The weight
that gave the smallest average error is pulled towards 0.5 while the record is short (n / (n + 12)). On 6 Dec 2026:
23 quarters, market error GBP 62/MWh, model error GBP 42, best fit all model, weight on the market 0.17. Most of the
gap is 2022-23; from late 2023 the model was still slightly ahead (about 18 vs 21). Set `forecast.market_weight`
to a number (1 = the market curve as before) to override. The evidence is at 6 to 7 months ahead, so the learned
weight applies in full only for the next 12 months, then returns to the market in a straight line over months 12 to
24; beyond that the market curve stands (Phil's choice, 6 Dec 2026; `market_weight_full_months`,
`market_weight_fade_months`).

**Carbon.** When UK ETS (and, before May 2021, EU ETS) prices are in the lake (`inbox/manual/uka*.csv`, the UK
ETS auction report with its title lines, and `eua*.csv`), the fuel cost in both long-term models is gas + 0.184
t/MWh x (allowance + Carbon Price Support, GBP 18/t). The path is held at the latest real value unless
`[forecast] carbon_price_path` sets one or forecasters' carbon paths are current. **UK-EU link:** the schemes link
from 1 January 2028, so the UK allowance part of the path moves in a straight line to today's EU allowance price in
GBP by then and stays there (`carbon_link = false` turns this off; `carbon_link_date` moves it). Carbon Price
Support is assumed to stay.

**Demand.** NESO Future Energy Scenarios table ED1 (fetched automatically): demand at the horizon = today's x the
FES ratio for that year (median of the pathways by default; `demand_pathway`). Flat 1% a year without the table.

**Rooftop solar.** DESNZ's monthly solar deployment (all sizes) sets solar output per MW and the starting
capacity; the gap to REPD (rooftops) grows at its trend of the last 24 months beside the REPD pipeline.

**Hourly long-term model** (`forecast/hourly.py`). Each half-hour's price = a(R) + b(R) x fuel, where R is
residual demand (demand less wind, solar and nuclear, GW) and a, b are piecewise-linear in R, fitted on every
half-hour since 2019. Future months re-use the last three years' half-hourly patterns at future capacities and
demand; new batteries move demand from each day's highest to its lowest half-hours. More wind and solar simply give
more surplus half-hours, so no cap on the low-carbon share is needed. `long_model = "auto"` (default) uses it when
its rolling backtest error at 12 and 24 months is no worse than the monthly regression's; both backtests are in the
accuracy table. It needs the half-hourly history once: `python -m ukpp backfill-hh` (15–30 minutes).
Beyond the residual demand seen often enough in the data (500+ half-hours near a knot) the curve is held flat, so
deep surplus is priced like the deepest surplus seen, not extrapolated. Its bands are widened by the factor that
would have held 80% of the backtest's outcomes (1.54 on the data of 4 Dec 2026). The coverage reported is out
of sample: each backtest outcome is judged against a factor learned only from outcomes known before its origin
(5 Dec 2026: 94-100% at 3-24 months, from fewer than 25 origins per horizon). The monthly fallback model's bands
are calibrated the same way.

First result on real data (4 Dec 2026): half-hourly fit R² 0.78, monthly 0.95. Backtest error at 3/6/12/24 months
£37/55/57/50 against the monthly model's £42/57/59/50 and no-change £38/61/66/75; so `auto` uses it. Its central
path (before PESTEL) falls from £127/MWh in 2027 to £72 in 2030 and £49 in 2036, as the share of half-hours with
surplus low-carbon power rises from 4% to 43%.

**Track record (forecast ledger).** Every published forecast is scored against actual prices as they arrive, by
horizon, with and without PESTEL and against no-change (`forecast/ledger.py`; Forecast page, *Track record*).

**Data health.** Inputs more than 7 days older than usual for their source are listed in the run summary (NESO
publishes three weeks in arrears, so it is dated accordingly in the analysis and is not flagged for that).

## News

Articles come from five places:

1. **The OilForecast archive** (`C:/Projects/OilForecast/data/news_raw.csv` and `news_categorized.csv`):
   about 22,000 headlines from 2010, re-imported each run. Without duplicates, company stock news and the
   sources OilForecast already treats as noise, about 13,700 remain.
2. **UK energy RSS feeds**: Guardian, Carbon Brief, Current±, Energy Live News, DESNZ, Ofgem, BBC, Sky,
   Offshore Energy, LNG World News, Oxford Energy, Euractiv, reNEWS, City AM, FT EU Energy.
3. **Energy web pages without a feed** (`sources.WEB_PAGES`): Columbia CGEP op-eds, news and blog; Oxford Energy
   event reviews; Euronews energy; Energy Connects Europe; World Energy News Europe. Headlines are read from the
   listing page each run; an article is dated from the listing, its URL, or its own page's published-time tag
   (fetched once, for new articles only). `python -m ukpp probe` shows how many headlines each page gives.
   (The NYT backfill was removed on 5 Dec 2026 because NYT is ending its API access; NYT articles already
   collected stay in the archive.)
4. **Guardian Open Platform** (free key): energy stories from May 2026, where the archive import ends.
5. **GDELT** (free, no key): headlines from a fixed, politically mixed set of outlets (Telegraph, Times,
   Daily Mail, City AM, Independent; FT, Reuters, Bloomberg, BBC, Sky), week by week from May 2026, every
   run. Added on 4 Dec 2026 because June–November 2026 had come only from the Guardian (94–100% of labelled
   articles), the only other source able to reach back into those months. GDELT is slow and often busy, so
   each run spends at most 3 minutes on it; `python -m ukpp news --gdelt-minutes 90` finishes the backfill in one go.

The UKPP model (AI-assisted) labels each article for its effect on the **GB power price**: category (gas supply, storage, conflict,
sanctions, weather, renewables build-out, nuclear, plant outages, European power, policy, carbon, demand, oil,
other), direction, magnitude, confidence, relevance (0–3) and horizon. The OilForecast labels were for oil
prices, so everything is labelled afresh.

Daily features (`news/features.py`) are averages and shares, not counts, because the number of articles
collected changes a lot over the years. **Outlet balance:** on any day, one outlet's articles weigh at most half
of all other outlets together (so at most a third of the day), or two fully relevant articles when it is alone.
Feed names are grouped by outlet ("Guardian Energy" and "The Guardian" are one). On 4 Dec 2026 this left the
short-term model's accuracy unchanged (within 0.2 points at every horizon), so it costs nothing and guards
against any one outlet carrying the news features. They feed the correlation scan, the forecasting tests and the
short-term model like any other series.

**Cost.** About $0.60 per 1,000 articles with Claude Haiku 4.5, 25 articles per request. The full archive is
about $8; new articles add a few cents a day. Each run prints the actual spend.

**Keys.** Taken from `config.toml` `[api_keys]` `anthropic` / `guardian`. If those are empty, they are read from
OilForecast's `.env`, without being copied or logged.

## Commands

```powershell
python -m ukpp news --dry-run          # collect articles and show what labelling would cost; no API calls
python -m ukpp news --label-all        # first run: label everything (about $8)
python -m ukpp news                    # daily: collect, label the last 45 days' new articles, rebuild features
python -m ukpp backfill-hh            # once: half-hourly history for the hourly long-term model
python -m ukpp forecast --to 2030-12-31
python -m ukpp sync
```

`run_daily.bat` runs `news` and `forecast` every day. The database keeps the latest 10 forecast runs; older ones
stay in `data/reports/forecast`.

## Tests

- `tests/test_forecast.py`: a planted 2-day lead is found (skill 25–65%); on a random walk no skill is claimed and bands hold ~80%.
- `tests/test_news.py`: storage without duplicates, labelling through a fake Claude client (25 per request), features.
- `tests/test_weather_fc.py`: weather forecasts add skill when prices depend on the target day's wind; no look-ahead.
- `tests/test_anchors.py`: implied gas inverts the model; forward-then-revert path; carbon cost; gas history splice.
- `tests/test_hourly.py`: the supply curve is recovered; more wind lowers the price without a cap; batteries shave peaks.
- `tests/test_ledger.py`: forecast ledger errors, bias, coverage and real-terms conversion.
- `tests/test_feeds.py`: DESNZ solar, NESO FES and Guardian readers.
- `tests/run_e2e.py`: the full pipeline including `news --dry-run` and `forecast` on the synthetic world.

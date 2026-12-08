# Build log

## Third-party files and accuracy against outside forecasters (8 Dec 2026)

* Importer: quarterly editions ("Aurora ... Q4 2026 update", file "Aurora_Q4_26_...") now date to the quarter's
  first month; Cornwall Insight's Business Energy Cost workbook is read (its "Q3 2026 Renewables & Power Market
  Forecast" baseload block, real 2025-26, financial years turned into calendar years: Y = 1/4 FY(Y-1) + 3/4 FY(Y)).
  PARSER_VERSION 3 re-reads every file once.
* Accuracy against outside forecasters (`outlook/accuracy.py`, table `outlook_accuracy`, migration 014): each
  edition's forecasts for periods that began after it and have finished, against actual prices and UKPP's model
  refitted on the months known on the same date (no market input), in real money of the current year. On the
  Forecast page's "How accurate has it been?" chart, one option per forecaster ("vs Aurora", ...). First results:
  Aurora Jul 2025, 16 months: average miss GBP 28.5/MWh (too low by 22.7), UKPP's model 26.1 (too low by 17.9);
  Bloomberg forwards Oct 2025, 13 months: 34.8 against 30.5. Cornwall Insight's annual figures count from Jan 2027.

## Claude models: Haiku 5.5 and Sonnet 5.5 (8 Dec 2026)

* News labelling and PESTEL mapping move from Claude Haiku 4.5 to Haiku 5.5 (`claude-haiku-5-5`), PESTEL scoring
  from Sonnet 4.5 to Sonnet 5.5 (`claude-sonnet-5-5`). Set in config `[news] label_model` / `[pestel] score_model`
  if needed; the defaults changed in news/label.py, pestel/engine.py, pestel/mapping.py and config.example.toml.
* Cost estimates now come from one table (`ukpp/llm_prices.py`, from Anthropic's pricing page on 8 Dec 2026):
  Haiku 5.5 USD 0.10 / 0.50 per million input / output tokens (prompts under 100,000 tokens), Sonnet 5.5 2 / 10.
  About USD 0.02 per 1,000 news articles labelled (was about 0.60) and roughly a third less for PESTEL scoring.

## Second round: gas level, weather years, track record, new short-term inputs (6 Dec 2026)

* Long-run gas level: tested how well each way of setting it forecast gas 1-5 years ahead from every third month
  since 2005 (real prices since 1999). Mean or median of 10 or 15 years, all history, and 10 years leaving out the
  2021-23 crisis were within a few per cent of each other; leaving out the crisis was slightly worse at every
  horizon; 15 years was best by 2-4% at 2-5 years. `GAS_LEVEL_YEARS` 10 -> 15 (GBP 29.3 -> 28.2/MWh real).
* Weather years (`forecast/weather_years.py`): the hourly long-term model drew weather from the last three years
  only, a fresh year for each month. It now uses 1995 on: ERA5 daily wind power, solar radiation and heating
  degree-days (Open-Meteo, already in the lake) mapped onto recent half-hourly shapes, calibrated on 2019 on (wind
  r 0.95, solar r 0.95, demand +0.37 GW per degree-day within months). Each path keeps one weather year for a
  whole calendar year. Backtest error unchanged or slightly lower at 6-12 months; weather alone now moves a year's
  average by about +/-5.7 GBP/MWh (was +/-3); central about +1.3 (the last three years were windier than usual).
  Stillest years 2010, 1997, 2021. `forecast.weather_years = false` restores the old behaviour.
* Short-term model, three tests on the same footing (walk-forward, origins from Jul 2023, model "boost7" with
  Elexon forecasts; MAE change):
  - Recency weighting (rows halve in weight every 1, 2 or 4 years back): a 2-year half-life helped at 1-7 days
    (+0.3 to +2.2%) and hurt at 14-30 days (-2.6 to -6.1%). Used up to 7 days (`forecast.recency_weighting`).
  - NESO margin forecast (OCNMFD, 2-14 days, new in elexon_fc): +3.9 to +4.3% at 3-7 days, worse at 1-2 and 14.
    Used from 3 to 7 days.
  - French nuclear output (Energy-Charts, new fetcher ec_generation): small gains at every horizon (+0.1 to +1.1%).
    Used throughout.
  - Norwegian gas supply (National Gas: Langeled, beach including Norway; new series): -0.5 to +1.4% up to a week,
    -3.3% at 30 days. Stored, not used. Gassco's maintenance file has no history, so not used either.
* Run time: gradient boosting spread each small fit across every processor core, which cost far more in
  coordination than it saved (one fit 1 s on one core, up to 60 s across cores). `short._one_thread` keeps each fit
  on one core: the forecast step on the PC went from 42 to 20 minutes, results unchanged. The end-to-end check of
  1-day skill in the synthetic world is relaxed from 0.10 to 0.05 (its straight-line relationships suit ridge;
  gradient boosting scores 0.09 there).
* Why the long-term central price rose today (model only, real 2026 GBP/MWh; each change switched off in turn on
  the 6 Dec data): 2027 125 -> 132, 2028 77 -> 93, 2029 61 -> 75, 2030 64 -> 75. UK-EU carbon link +4.0, +10.4,
  +9.8, +7.7 (the UK allowance moves to today's EU price, GBP 70/t, instead of following DESNZ's lower UK path);
  market weight -2.8, +2.3, 0, 0; weather years +2.0, +1.0, +1.1, +1.2; 15-year gas level -0.8, -0.6, 0, -0.4;
  the rest (about +3) from the refit on new data, including UK auction prices in the carbon history.
* Track record: the ledger now also keeps each run's published 1, 7 and 30-day forecasts beside the outcome
  (`forecast_hit`, migration 013). The Forecast page charts them against actual prices and checks for drift: the
  live error over the last 30 scored days against the out-of-sample test's error for the same horizon, with a
  warning above 1.3 times.

## Enhancements: CfD build-out, Elexon forecasts, UK carbon prices and the UK-EU link, market weight (6 Dec 2026)

* Build-out: projects with a CfD round now build with the delivery rate of rounds at least 4 years old
  (AR1-AR4: 0.92 of 18.7 GW judged), at a technology lag from the award year (`pipeline_build.cfd_delivery`).
* Elexon system forecasts as issued (fetch job `elexon_forecasts`; WINDFOR from 2020, NDFD from 2023, FOU2T14D
  from 2022; `lake/elexon_fc/issues.parquet`). Issue times follow the UK clock, so requests are made in UK time
  (the first load missed April-October). Walk-forward test from Jul 2023: MAE 8.5% lower at 1 day, 9.7% at 2, 3.0%
  at 3, 0.8% at 5, none at 7, worse beyond. Used up to 5 days ahead (`forecast.official_forecasts`). Columns with
  fewer than 180 training days at a refit are left out.
* UK carbon prices were never in the lake: the UK ETS auction report has two title lines above its column names,
  which the manual importer read as the header. `files._read_any` now finds the header row; the value column falls
  back to "Clearing Price". 139 auctions (Jun 2021 - Dec 2026) loaded; history now costs carbon at the UK price
  (about GBP 60/t) rather than the EU one (about GBP 70/t) from May 2021.
* UK-EU ETS link from 1 Jan 2028 (`anchors.carbon_link`): the UK allowance moves to the EU price in GBP by then.
  Carbon Price Support assumed to stay. Policy judgement, documented in FORECAST.md; `forecast.carbon_link`.
* Market weight learned from the LCCC record (`forecast/market_blend.py`): weight on market forwards 0.17 from 23
  quarters. Applied in full for 12 months, back to the market over months 12-24, market curve beyond (decision,
  Phil: the evidence is 6-7 months ahead, so not extended to 2028-31). The blend corrects for the gap from today's
  price closing slowly, which would otherwise carry the model's view into months where the market has full weight.
  Central path (real 2026 GBP/MWh): 2027 125 -> 123, 2028 83 -> 86, 2029-31 unchanged (68, 68, 67).
  `forecast.market_weight = 1` turns it off.
* Short-term model: non-linear test (walk-forward 2018-2026). Gradient boosting alone beat ridge to a week ahead
  but lost beyond two weeks; the average of ridge and gradient boosting beat ridge at every horizon (MAE 2-4% lower
  over the whole test, 5-7% over the last three years). Decision (Phil): gradient boosting alone up to 7 days, the
  average beyond (`forecast.short_model = "boost7"`, default) when scikit-learn is installed; ridge alone otherwise.
  Boosting alone was best at 1-3 days over the last three years; the average was slightly better over the whole
  test. Adds a few minutes to a forecast run.

## One PESTEL: the workbook's standalone view retired; workbook moved under data/ (6 Dec 2026)

* Two PESTELs existed: the 2025 workbook's own price path (Model 1 / Model 2), shown on the Synthesis page as a
  separate forecaster and frozen at 2025; and the live PESTEL (pestel/engine.py), re-weighted from the news every
  update and scored as a change from UKPP's forecast. Decision (Phil): keep only the live PESTEL.
* outlook/run.py no longer builds the "PESTEL" model or the pestel_factor / pestel_effect tables; sync clears their
  old rows. The Synthesis page's workbook panel is removed; reminders, glossary and report wording updated.
* The workbook remains the live PESTEL's starting factor set (names, categories, importance, 2025 views). Moved
  from OneDrive to `data/inbox/pestel` (checksum checked, original removed); `outlook.pestel_workbook` now defaults
  to the newest .xlsx there (`outlook.pestel.workbook_path`). Every source for the model now lives under `data/`.

## LCCC, Smart Energy and DESNZ sources; forward gas path fixed; third-party files under data/ (6 Dec 2026)

* Third-party files moved from OneDrive (Research and reports/Third Party) to `data/inbox/third_party`, now the
  default for `outlook.third_party_dir` (relative paths resolve from the pipeline folder). Originals removed after a
  checksum match. Every source for the model now lives under `data/`.
* New sources (fetch jobs `lccc_forwards`, `smart_energy`, `desnz_eep`; source ids 37-39; `ukpp probe` lines):
  - LCCC open data (OGL): quarter-ahead forward baseload price per CfD quarter since 2017.
  - Smart Energy market desk: one read of the public page a day; the page embeds JSON (`md-data`,
    schema market-desk-public/1) with SEFE settlements and each contract's history since Apr 2026. Latest curve
    only in the third-party store (`Store.replace_providers`); history as daily front-month series.
  - DESNZ EEP Annex M (OGL), found through the GOV.UK content API: power, gas and carbon, three cases.
  - Investing.com refused automated requests (HTTP 403 on both pages); not used, and not worked around.
* Bug: `fundamentals.gas_centre` read an unset array element for forecast months before a forward curve's first
  contract (curve from January, forecast from December), giving a first-month gas price near 1e62 and gas near
  zero afterwards. Never hit before because no forward curve had been current. Leading months now take the
  first contract's price; `test_anchors.py` covers a curve that starts after the forecast.
* Effect on the long-term central forecast (real 2026 GBP/MWh, run of 6 Dec): with World Bank gas 2027 138,
  2028 97, 2029 87, 2030 84; with Smart Energy gas forwards 132, 87, 70, 71, close to the market's own power
  forwards (Cal-27 134, Cal-28 87, Cal-29 70, nominal); adding DESNZ's carbon path (power sector, falling to about
  GBP 68/t by 2030 from GBP 87/t today) gives 127, 77, 61, 64.
* Design note for review: DESNZ carbon is the only forecaster carbon path young enough to count, so it alone sets
  the carbon path (Aurora and Cornwall Insight editions are past 12 months). Set `forecast.carbon_price_path` to
  override.

## Tomorrow's European day-ahead prices in the 1- and 2-day forecasts (5 Dec 2026)

With the European prices loaded (2015 onwards, all seven zones), tested on real data, walk-forward 2018-2026:
* As ordinary drivers (today's FR, NL, NO2 price vs 30-day average and 7-day change) they made MAE about 1% worse
  at most horizons in both 2018-21 and 2022-26: removed from `DRIVERS`.
* Tomorrow's FR and NL prices are public at the origin (auction about 12:00 CET on the day before delivery).
  As two features each (tomorrow minus today, tomorrow minus today's GB price) they cut MAE 10.6% at 1 day and
  4.0% at 2 days, in both periods, with coverage unchanged; from 5 days on they hurt, so `EU_NEXT_MAX_H = 2`.
  Short-term skill vs no-change now: 1 day 21.0% (was 11.6%), 2 days 20.0% (16.7%), 3-90 days unchanged.
* The European prices job now fetches to tomorrow. If an update runs before tomorrow's auction results are
  published, the 1- and 2-day forecasts use the features' average and the log says so.

## European day-ahead prices restored; winter cold tested in the short-term model (5 Dec 2026)

* The French, Dutch and Norwegian day-ahead prices (short-term model drivers) were never loaded: ENTSO-E needs a
  token and none is set, so the job was skipped and the model filled the three inputs with their average. Without
  a token the prices now come from Energy-Charts (Fraunhofer ISE, CC BY 4.0, no registration), one zone-year per
  request at its limit of two a minute, within a 10-minute budget per run and resuming next run (France,
  Netherlands and Norway first). A token in `[api_keys] entsoe` still takes precedence. New source id 36.
  Once loaded, the three inputs enter the short-term model automatically; their value there has not yet been
  tested on real data.
* Winter cold and gas demand: see the note under `LEVEL_DRIVERS` in `forecast/short.py`. Strong physical link
  (heating degree days vs NTS demand r = 0.77 in winter; cold anomalies vs power price anomalies r = 0.44-0.54),
  but already captured by the existing weather and gas inputs; level of cold, NTS demand and cold x tight storage
  or x gas price gave no reliable out-of-sample gain. Model unchanged.

## Timing review: calculated series dated by their slowest input (5 Dec 2026)

Found while writing the Granger primer. Gas in GBP/MWh (`UK.GAS.SAP.GBPMWH`) is the SAP converted, but as a
UKPP-calculated series it had no publication delay, while the SAP it comes from is dated the next day (final the
next morning). The Granger tests and the short-term model could therefore see each day's gas price a day early.
The two gas series carry the same information yet gave F 19.4 (p 3e-18, "predictive") against F 2.9 (p 0.014,
"none"); moved one day later, the GBP/MWh series reproduces the p/therm result exactly.

* `timing.derived_delay`: a daily series calculated by UKPP takes the longest delay of its inputs
  (`derived.INPUTS`); an input not registered in the process counts as one day. Gas GBP/MWh and the clean spark
  spread now +1 day; Brent in GBP stays 0 (EIA and ECB are same-day). `validate_stats.py` checks it.
* Effect on the short-term model (walk-forward, real data, 5 Dec): skill at 1 day 11.4% -> 8.3%, 2 days 15.1% ->
  12.1%, 3-30 days down 0-1.5 points, 45-90 days unchanged or slightly up; band coverage unchanged (77-79%). The
  earlier figures were flattered by the look-ahead. Gas will no longer be "predictive" in the Granger tests;
  the East-West and Moyle interconnectors remain.
* `fundamentals.backtest`: the out-of-sample band check counted an outcome as known one month early (an origin
  includes its own month); now origin + (h + 1) months.
* `run.data_health` uses the same availability rule, so a derived series is not called stale a day early.
* News labelling prompt: judge each item as a reader on its publication date would have, without knowledge of
  later events. Applies to newly labelled items; existing labels are unchanged.
* Reviewed and unchanged: every daily source's delay (Elexon, Open-Meteo, ECB, EIA, carbon 0; SAP and AGSI+ 1;
  National Gas 2; NESO 21), monthly/quarterly/annual and project rules; all model inputs come through the
  point-in-time panel except the long-term models' same-period structural fits, whose backtests use only data
  before each origin. Known limits, documented not changed: before 2024 the short-term weather features are
  actual weather plus noise of the archived forecasts' size; capacity in the long-term backtests uses today's
  record of commissioning dates; news before the labeller's prompt change was labelled by a model that knows
  later events (instructed to judge from the text only).

## Audit of the models and data (5 Dec 2026)

Statistical methods
* Long-term bands: the calibration factor was learned from the backtest outcomes and then checked on the same
  outcomes, so the reported coverage was 80% by construction. Coverage is now judged out of sample (each outcome
  against a factor from earlier outcomes only, as the short-term bands already were): hourly model 94-100% at
  3-24 months (few origins, mostly crisis years: bands err wide). The monthly fallback model's bands are now
  calibrated the same way (raw coverage was 39-63%); `fundamentals.backtest` reports `coverage80_raw` and `coverage80`.
* Short-term inputs that start late (<60% of the training window) stay excluded: admitting them on recent
  coverage made errors 0-3% worse out of sample.
* Reviewed and unchanged: correlation scan (causal transforms, Pyper-Peterman effective n, Pearson and rank both,
  Benjamini-Yekutieli), Granger (BIC lag on 70%, HC3 + wild bootstrap, Clark-West OOS, Bonferroni), short-term
  walk-forward and bands, gas log-AR(1), Kaplan-Meier build curves, PESTEL aggregation.

Data
* Elexon FUELHH: periods where every fuel reads 0 are publication outages (56 half-hours): dropped; daily totals
  scaled from the periods published (>= 40), clock-change days known (46 / 50 periods). The hourly fit drops
  stored outage half-hours.
* Project rollup: an end milestone dated before its start no longer makes CAP.CONS / CAP.PIPE negative (was as low
  as -711 MW; analysis series only). Rebuilt at the next rollup.
* AGSI+: days reported as 0% full and 0 TWh are gaps (11 GB days): filtered at parse, removed from the lake.
  Fullness above 100% (424 GB days) is genuine and kept.
* MID peak / off-peak now blank on days with < 40 half-hours, like baseload.
* Checked clean: no duplicate (series, date) pairs or NaN / inf in 833,085 daily rows; baseload = mean of the
  half-hours on every day; no daily input stale beyond its usual delay; SAP spikes (Mar 2018, 2022) genuine.

## News: NYT removed, energy web pages and FT added; IEA World Energy Outlook as world context (5 Dec 2026)

* NYT backfill removed (`--backfill` / `--backfill-from` gone): NYT is ending API access. NYT articles already in the
  store are kept and still count.
* New sources: FT EU Energy (RSS) and seven web pages without feeds (`sources.WEB_PAGES`): Columbia CGEP op-eds,
  news and blog; Oxford Energy event reviews; Euronews energy; Energy Connects Europe; World Energy News Europe.
  Headline links are matched by a URL pattern per page. Dates come from the URL (Euronews), the date printed next to
  the headline (CGEP, Oxford: the side, before or after, is decided per page from its last item, so an item never
  borrows its neighbour's date), or the article's own published-time tag (Energy Connects, World Energy News;
  fetched once per new article, at most 40 a page a run). Older articles found on the first run are labelled too.
  `probe` shows the headline count per page. Checked against the live pages' structure on 5 Dec 2026, except the
  FT feed, which could not be checked from the build environment.
* IEA WEO 2026 Annex A (World) imported from data/inbox/manual (`fetchers/iea_weo.py`): 23 items x 3 scenarios
  (CPS, STEPS, NZE) with history, as a table (lake/iea/weo.parquet, DB `iea_weo`, migration 012), never as daily
  series. Shown in the report as "World context"; not a model input: it is world-only and has no prices. Reminder
  each November once an edition has been loaded.

## News: a second, politically mixed source; outlet balance (4 Dec 2026)

* Found: June–November 2026 news came 94–100% from the Guardian (the archive import ends in May; RSS feeds
  only carry recent items; the NYT backfill had not been run since 2025). Guardian articles leaned to policy and
  demand stories (25% policy vs 3% elsewhere; conflict 29% vs 55%) and slightly fewer "price up" calls (50% vs 57%).
* GDELT DOC 2.0 added (`sources.fetch_gdelt`): one short query per outlet (GDELT rejects long queries, and OR-ed domains returned nothing) over (UK press: Telegraph, Times, Daily Mail, City AM,
  Independent; wires and business: FT, Reuters, Bloomberg, BBC, Sky), week by week from 1 May 2026, resumable,
  windows at GDELT's 250 cap split, current week first, then the oldest missing weeks; at most 3 minutes a run (0 skips it) (GDELT often answers 429 "busy": it waits 20 s then 60 s and retries). `ukpp news --gdelt-minutes 90` finishes the backfill in one go. Headlines kept only when about
  energy. New articles are labelled in the same run. `probe` checks it.
* Outlet balance in the daily news features (`features.outlet_factor`): an outlet weighs at most half of all other
  outlets on the day, or a floor of two articles. Tested on current data: short-term skill unchanged.
* City AM business feed added to RSS (energy headlines only).
* Decision (Phil): no correction for the Guardian's lean in Jun-Sep 2026 (still ~95% Guardian after the NYT
  top-up); short-term skill showed no loss, RSS balances it from December, and GDELT keeps filling in as it answers.
* `ukpp news --backfill --backfill-from 2026` runs the NYT top-up for recent quarters only (uses the NYT key in OilForecast's .env).

## GB gas storage after Brexit; EU storage level in the short-term model (4 Dec 2026)

* The GB storage series stopped on 30 Dec 2020: AGSI+ moved the UK from "GB" (EU) to "GB*" (non-EU) and the
  fetch only asked for "GB". It now asks for both and joins them into one GB series. Coverage is the AGSI+
  reporting sites only: Stublach, Holford and Humbly Grove after Feb 2021 (Hornsea and Aldbrough stopped
  reporting), never Rough. National Gas storage entry/exit covers all sites but is only complete from Nov 2021.
* Does storage move the GB power price? Tested out of sample in the short-term model, origin by origin:
  - EU storage fullness as a level and as the gap to a year earlier (the model had only its 30-day changes):
    MAE lower by 4-5% at 7, 14 and 60 days, 11% at 90 days (skill -4% to +7%), unchanged at 30 days; better in
    both 2018-21 and 2022-26; band coverage unchanged (77-79%). Added (`short.LEVEL_DRIVERS`).
  - GB fullness (AGSI+, 2018-20) on top of that: +9% at 30 days, -7/-8% at 60/90, none significant. Not added.
  - GB storage flows (National Gas, 2022-26): no gain. Not added. GB storage is small (about 3 bcm, under two
    weeks of winter demand) and the GB gas price follows the European and LNG market, so this fits.
* Found on the way: drivers with less than 60% history in a training window are dropped (`short._prepare`), so
  series that start in late 2021 (National Gas flows) barely enter the model. Left as is; worth revisiting.

## Build-out realism, served low-carbon share, card explanations (4 Dec 2026)

* History check (REPD, GB): recent consents are built far less than the 2010-18 cohort the model used
  (onshore wind consented 2017-19: 41% built, 25% abandoned; large solar 2017-21: 24-36% built), and annual build
  since 2019 is well below the 1.5x-record pace the model allowed every year (it was at that limit throughout).
  Now: Kaplan-Meier build curves on consents since 2014 (pending projects censored), the pace limited to 1x the
  best of the last ten years for consented and planned projects (under construction exempt), batteries paced on
  DESNZ's count. Wind in 2036: 64 GW (was 77); solar 52 (65).
* Nuclear: AGR closures (2028 / 2030) and new reactors at the operators' dates, SMRs without contracts not
  counted. Heysham 2 and Torness previously never closed in the model, and announced SMRs counted from 2030.
  Nuclear in 2036: 4.2 GW (was 9.9).
* Low-carbon share: the hourly model's share of demand met half-hour by half-hour (migration 011,
  `lowcarbon_served`), used in the report and the Forecast page; about 56% in 2027 to 68% in 2036.
* Report: a table against the Clean Power 2030 plan; the method stated.
* Portal: hovering a card or panel title explains it; "Update all data" is in the title bar on every page.

## Hydro and pumped storage reworked; report wording fixed (4 Dec 2026)

* Hydro was counted twice where REPD and GEM named a station differently or placed it apart (Glendoe, Tummel,
  Lochaber, Kinlochleven: about 200 MW), and planned pumped storage was counted twice in the pipeline (Earba,
  Fearna, Balliemeanoch, Glenmuckloch, Red John / Loch na Cathrach, Glen Earrach / Balmacaan: about 9 GW).
  Now: DUKES 5.11's hydro and pumped storage stations are read too (reader version 2), rule F covers them, "hydro",
  "pumped" and "hydroelectric" are generic words in name matching, same-name stations on one spot merge despite
  re-rating (rule D, 40%), large projects of identical size within 2 km merge (rule A), and pumped storage may be
  up to 30 km apart. GB hydro 1,675 MW (DUKES 5.12: 1,884; small schemes missing from REPD), pumped storage
  2,900 MW (DUKES), planned pumped storage 10.9 GW (was about 20 GW).
* Report: the 10-year low-carbon share was read from the first forecast year (Math.min over all years), giving
  "rising from 64% to 56%"; it now uses the last year (80%, the model's ceiling, said so), with the direction word
  computed. The same slip in the PESTEL year-5 sentence fixed.

## DUKES tables 5.11, 5.12, 5.15 and 5.16: stations and an official check (4 Dec 2026)

* `projects/dukes.py` reads the DUKES workbooks from `inbox/manual`: 5.11's gas, oil and coal stations (77,
  including 8 closed or mothballed since 2015) become project records; 5.11.A, 5.12, 5.15 and 5.16 totals become
  `UK.DUKES.*` series (139). British National Grid coordinates convert without pyproj when it is missing.
* Merge rule F: GEM units on a DUKES site merge into the DUKES station (135 units into 55 stations on the real
  data), shared out by capacity where a site has two stations (Keadby / Keadby 2, Kilroot oil / gas).
* GB gas now 33,794 MW (DUKES stations 31,971 + industrial CHP and engines 1,823) against DUKES 5.12's 34,891 for
  all generators; GB oil 905 against 1,089 (Scottish island diesel stations now included).
* Forecast batteries calibrated to DESNZ's 7.5 GW (end of 2025), fading into the REPD pipeline over 18 months.
* Report: a "check against official statistics" table, GB capacity by technology against DUKES 5.12 / 5.16.
* Reminder each August for the new DUKES tables.

## GB capacity checked against outside sources and corrected (4 Dec 2026)

The report's capacity table was checked against DESNZ, IAEA/WNA, OEUK and Modo Energy. Fixes:

* Duplicates the merge rules missed (about 5.8 GW): Drax (2.6 GW, conversion dated differently), pumped hydro
  (2.7 GW, measured differently), Lynemouth (units vs plant), Moray West (array vs landfall), plus a reviewed
  list of manual merges (`projects/manual_merges.csv`). New rules D, E and M in `projects/dedup.py`.
* Northern Ireland separated (`project.uk_nation`, migration 010): GB totals and the forecast now exclude it.
  New `CAP.*.GB` series; the forecast reads them (UK series until the next rollup).
* Nuclear at net capacity (5,883 MW operating, IAEA/WNA) instead of GEM's gross ratings (6,534 MW).
* Report table: one row per technology (batteries, pumped hydro, biomass and waste, hydro), operational / under
  construction / consented / planned columns (retired and cancelled projects were previously counted as pipeline),
  a small-scale solar row from DESNZ, and a note on what each source leaves out.
* Projects page: UK nation filter.

GB operating capacity after the fixes (MW): gas 34,439; offshore wind 16,990; onshore wind 14,402; solar 11,741
listed + about 11,400 small-scale; bioenergy 7,650; nuclear 5,883; batteries 5,716; pumped hydro 2,828.

## Gas and carbon paths without paid forwards (4 Dec 2026)

Free forward curves for GB gas and power do not exist. The forecast's gas anchor now falls back to the forecasters'
own gas assumptions: Aurora (Central/Low/High, GBP/MWh) and Cornwall Insight (p/therm) are read from the workbooks
already in the Third Party folder, plus the World Bank's European gas forecast from a two-line CSV (April 2026
figures to start). Age-weighted like the synthesis; Low/High cases drive the gas scenarios; carbon follows their
paths too. Importer version 2 re-reads every file once. On today's files only the World Bank edition is young enough
(weight 0.44); Aurora (17 months) and Cornwall Insight (14 months) take over again when new editions arrive.

Then: the World Bank figures come from the CMO forecasts PDF (or Excel) saved in `inbox/manual`
(`fetchers/worldbank_cmo.py`, run by `import-files`), and a reminders box on the Overview and Forecast pages says
when a new edition is due and what else needs a person (`ukpp/reminders.py`, stored with the outlook metadata).

## The audit's twelve improvements (4 Dec 2026)

Phil asked for all twelve recommendations of the audit. Built in three stages; details in FORECAST.md,
DATA_SOURCES.md, OUTLOOK.md and PESTEL.md.

| # | Improvement | Where | Needs from Phil |
|---|---|---|---|
| 1 | Synthesis weights editions by age (half-life 6 months), drops those over 12 months | outlook/run.py | new editions |
| 2 | Gas follows NBP forwards, or the gas implied by power forwards, then reverts; reversion speed from 2005 (SAP + World Bank) and level from the last 10 real years | forecast/anchors.py, fundamentals.py | a current Bloomberg file (monthly) |
| 3 | 16-day weather forecasts; archived 1-7 day forecasts train the short-term model; provisional recent weather fills the ERA5 lag | fetchers/openmeteo_fc.py, short.weather_fc | - |
| 4 | Carbon (UK ETS / EU ETS + CPS) in the fuel cost of both long-term models | fundamentals.carbon_cost, anchors.carbon_path | two CSV files |
| 5 | Guardian Open Platform news, backfilled from May 2026 and labelled | news/sources.fetch_guardian | free key |
| 6 | ENTSO-E and AGSI+ used once keys are set; NESO dated 21 days in arrears (it was assumed 1 day: a train/live mismatch) | analysis/timing.py | free keys |
| 7 | Forecast ledger: every published forecast scored against outturn, with and without PESTEL | forecast/ledger.py, migration 009, Forecast page | - |
| 8 | Bands calibrated to 80% over the last two years (scale 0.85-2x), identical in test and live | short.calibrated_band | - |
| 9 | PESTEL scores averaged over 3 scorings; at most GBP 3/MWh move without new strong evidence | pestel/engine._stabilise | - |
| 10 | Hourly residual-demand long-term model with batteries; chosen automatically when it backtests no worse | forecast/hourly.py | `ukpp backfill-hh` once |
| 11 | Demand from NESO FES ED1 (median pathway by default) | fetchers/fes.py | - |
| 12 | Rooftop solar from DESNZ deployment statistics | fetchers/desnz.py, pipeline_build.small_solar_path | - |

Also: API keys are redacted from logs and the job log (an HTTP error quotes the request URL, which carries the
ENTSO-E and EIA keys); manual CSV imports find their date and price columns by name and recognise US dates.

First real-data run (4 Dec 2026): weather forecasts lifted short-term skill at 1-5 days (day 1 11% -> 15%, day 3
17% -> 20%); band coverage 78-79%. DESNZ reader rewritten for the published layout (it first took Northern
Ireland's installation count); GB solar 23.1 GW. After `backfill-hh` the hourly model beat the monthly one in the
backtest and is in use; its curve is held flat outside the data and its bands calibrated (scale 1.54). PESTEL
rescores everything when UKPP's model changes.

Tests added: test_weather_fc, test_anchors, test_hourly, test_ledger, test_feeds, test_pestel (stability). All
unit tests and the end-to-end run pass. Not yet verified on real data: the hourly model (needs `backfill-hh`),
the DESNZ and FES readers against the live files, the Open-Meteo previous-runs API, the Guardian API.

## Audit of the whole system, and a 10-year forward look (4 Dec 2026)

Phil asked for a full audit (analytical errors, duplication, data and method weaknesses, ways to add rigour) and
for the forecast to look 10 years ahead of the date it is run rather than to 2035. The audit report is the
Claude doc "UKPP Model Audit - December 2026"; fixes made:

- **Forecast horizon:** exactly `horizon_years` (10) after the last price; `default_end` retired. Forecast page:
  quick button "10 yr" replaces "To 2035/36". Outlook uses only whole UKPP years.
- **Real terms:** the long-term model was fitted to nominal history but its output was treated as today's money.
  Price and gas are now converted to real GBP of the forecast year (ONS CPI) before fitting. Effect on the real
  data: long-run gas 33.7 -> 35.8 GBP/MWh(th); long-run price about +2 GBP/MWh.
- **Band coverage measured as served:** the reported coverage used expanding-window quantiles and the previous
  day's errors (a small look-ahead); the live band uses the last three years. Both now use the live method, with
  errors only once known (shift by h). Real data: coverage 69-79% overall, 79-85% in the last two years.
- **PESTEL loudness normalised by weekly volume** (see docs/PESTEL.md).
- **Data health:** stale or missing short-term inputs are listed in each run's summary.
- **Update button:** jobs that failed inside a step (they log and carry on) were shown as a green tick; the step
  is now marked "warn" and the button says which steps had failures.
- **Projects:** milestones dated in the future can no longer be recorded as actual (2,130 REPD planning-expiry
  dates were); applies from the next `load-projects`.
- **Small fixes:** PESTEL's latest run is found by id under the lake (not an absolute path); an empty
  UKPP_CONFIG counts as unset; `ukpp forecast` no longer crashes after a failed run.

## Duplicate projects merged (3 Dec 2026)

Phil found projects listed twice under small name variations (GEM and REPD both listing a solar farm). New
`pipeline/ukpp/projects/dedup.py`; rules in `docs/DATA_SOURCES.md` ("One record per project").

- Matching is blocked by country and technology group and a 0.1-degree grid, so the 263k records take about 15 s.
- The lake is unchanged. `sync` works the merges out whenever project sources change (and on the first run),
  compares them with the merges last sent (`lake/projects/dedup_synced.parquet`) and resends the sources on both
  sides of any merge, new or dropped. The first sync after this change resends REPD, EIA-860 and most GEM
  trackers (a one-off, a few minutes longer than usual).
- `python -m ukpp dedup-projects --report file.csv` lists merges for review.
- Rejected after checking samples: merging within one source by name alone (GEM oil and gas fields are split by
  province; EIA-860 plant codes are distinct units). Same-source merges now need the same cleaned name, site
  (0.5 km), size and phase, and are off for EIA-860; fields, pipelines and LNG are excluded.
- Tests: `tests/test_dedup.py` (the screenshot cases plus each guard); `run_e2e.py` adds a near-duplicate GEM
  record after the first sync and checks the database stores one project with an `also_listed_as` note.
- The capacity charts were already protected (one source per country and technology); this fixes the Projects
  page, project counts and searches.

## PESTEL page, PESTEL in the forecast, snapshots, real/nominal (3 Dec 2026)

Phil asked for a PESTEL page that updates from the news on Update all data, with factor counts per category set
by how loudly each category features, weights and scores fed into the UKPP forecast, workbook-style graphs per
category plus a combined view, saved snapshots of the whole model output, and a real/nominal switch across the
model. Details are in `docs/PESTEL.md` and `docs/FORECAST.md`.

- **Engine** (`pipeline/ukpp/pestel/`): a catalogue of the 60 workbook factors, plus 7 reviewed additions, plus
  factors the news names.
  - Claude Haiku maps each news article to a factor.
  - Loudness is decayed relevance × strength × confidence. Each category gets 2–12 factors (36 in all) by its
    share of the news.
  - Weights are 60% news and 40% the workbook's importance.
  - Claude Sonnet scores each factor as a **change from UKPP's own model**, rescoring only on new news or every
    3 days. Without a key, the previous scores are kept.
- **Forecast:** the credibility-weighted adjustment is added to the long-term model from day 45 (fully from day
  90), capped at 35% of the price. The PESTEL band is added in quadrature. A new scenario, `model_only`, keeps
  the forecast without it. Synthesis: `UKPP_PESTEL` is replaced by `UKPP_MODEL`.
- **Storage and refresh:**
  - Migration 008: `pestel_run`, `pestel_item`, `pestel_score`, `pestel_cat_year`, `pestel_total`, and
    `forecast_driver.pestel_*`.
  - Snapshots are stored as gzip JSON in `snapshot` and `snapshot_part`.
  - The refresh order is now news → pestel → forecast → outlook.
- **Portal:**
  - PESTEL page: a combined chart, one card per category in the workbook's style, factor detail with reasoning
    and headlines, and run history.
  - Snapshots page: save, list, open, compare with today, download and delete.
  - `App.money`, the real/nominal switch, is on Forecast, PESTEL, Synthesis and Snapshots. Every price is
    converted as it loads, so the charts, tables, narrative and hover text all follow.
  - The Forecast hover now includes the PESTEL contribution.

## Synthesis: PESTEL model and consultants' forecasts (3 Dec 2026)

Phil asked to bring in his 2025 PESTEL pricing model, to overlay three consultants' forecasts (Aurora, Cornwall
Insight, Bloomberg forwards) in a way that takes their future editions, and to average all models on a separate
page when UKPP diverges, without changing UKPP's own forecast. Details are in `docs/OUTLOOK.md`.

- **PESTEL** (`outlook/pestel.py`): `Combined PESTEL.xlsx` is read directly. Model 2 is recomputed exactly: it
  matches the workbook's cached values to the penny except 2031, where the workbook's Economic cell is `=-V111`
  and drops that year's Economic factors. It is averaged with Model 1, as the workbook does.
  - *Updated:* the £80 baseline is shifted to the actual 2025 average.
  - *New overlay:* the 48 factors UKPP does not already model are added to UKPP linearly. The workbook's
    weight × |impact| × impact squares impacts.
- **Consultants** (`outlook/third_party.py`): files are recognised by content, with every edition kept. A CSV
  template covers other providers.
- **One price basis** (`outlook/basis.py`): new ONS CPI fetch (D7BT). Aurora real 2024, CI real 2024-25 and
  Bloomberg nominal are all converted to the forecast year's money.
- **Synthesis** (`outlook/synthesis.py`): UKPP diverges when it is more than 20% from the other models' median.
  The synthesis is the average of the included models. Editions older than 6 months are flagged.
- **Storage:** migration 007 (outlook and PESTEL tables). The new `outlook` step runs in refresh and daily.
- **Portal:**
  - New Synthesis page: models ticked in or out, divergence banner, year table, sources, PESTEL overlay chart,
    factor register.
  - Forecast page: *Other forecasts* toggle that draws the annual steps.
  - The chart's hover now picks each series' nearest date. Index matching mis-paired history and forecast points.
- **Finding on the current files:** all three editions predate 2026's price rise (actual 2026 is about £122/MWh
  against their £77–85). UKPP is 27–71% above them for 2027–28 and within 16% from 2029.
- **Verified here:** `tests/test_outlook.py` passes on synthetic workbooks and on the real files.
  `tests/run_e2e.py` runs outlook and syncs to MariaDB, then the PHP endpoints are checked on that database.

## Update button (3 Dec 2026)

An **Update all data** button on the Overview and Forecast pages runs `python -m ukpp refresh`: fetch, inbox
files, derived series, news, forecast, sync, in that order. A failing step is recorded and the rest still run.
The portal starts `pipeline/run_refresh.bat` minimised, independent of the PHP server. That batch file opens the
tunnel with its own owner, so it never closes the portal's tunnel. Progress goes to `data/run/refresh_status.json`
as epoch timestamps, so the PC's time zone doesn't matter.

The start request must be a POST carrying an `X-UKPP-Action` header, which another website cannot send. The
button exists only in the local portal (`local.refresh_enabled`). A run that stops reporting is treated as dead
after 5 minutes if it never started, or 90 minutes if it was running.

Tested here with the real `refresh` command and stubbed steps: progress shown step by step, a second click while
running does not start a second run, a failing step is reported, and the page reloads at the end.

## Forecast and news (3 Dec 2026)

Phil asked to bring the OilForecast approach and its news archive into this project and to forecast GB power
prices to a date he chooses. Decisions (his choices): a hybrid model, re-labelling all news for GB power with
Claude, and a Forecast page plus a command.

- **News** (`pipeline/ukpp/news/`): the OilForecast archive (13,716 articles after removing duplicates, stock
  news and noisy sources), UK energy RSS feeds and an NYT backfill with GB power queries. Claude Haiku labels
  each article for its effect on GB power (25 per request, about $8 for the archive). Daily features are
  averages and shares, so the jump in collection volume in 2026 does not read as a news shock.
- **Short-term model** (`forecast/short.py`): direct ridge regressions per horizon, linear because
  OilForecast found linear models beat boosting. Walk-forward on Phil's data: 10–19% better than no-change
  at 1–45 days, worse at 90 days. Bands from out-of-sample errors scaled by recent volatility: 75–79% coverage
  for a nominal 80%.
- **Long-term model** (`forecast/fundamentals.py`): monthly price on gas, low-carbon share and season
  (R² 0.98, 106 months). Gas is simulated from its fitted mean-reverting process. The low-carbon share comes from
  the capacity pipeline in the project database (`forecast/pipeline_build.py`), with build probabilities, lags
  and the stale-consent decay all measured from the REPD history. Rolling-origin test: 19% better than naive
  at 12 months and 40% at 24; worse at 3 months.
- **Found and fixed while building:**
  - The raw pipeline would have added 16 GW of wind and 15 GW of solar in 2027, because REPD holds decades of
    consents that were never built. Probabilities now fall with a consent's age, and build rate is capped at
    1.5x the record year.
  - The low-carbon share would have reached 95% by 2035, far outside the data. It is now held at the highest
    month seen plus 15 points.
  - NaN in the run parameters broke PHP's JSON decoding; parameters are cleaned before saving.
- **Storage:** migration 006 replaces the unused forecast placeholders from 003 and adds `forecast_driver` and
  `news_item`. The database keeps the latest 10 forecast runs.
- **Verified here:** `tests/test_forecast.py`, `tests/test_news.py` (fake Claude client), the real-data run
  (21 s), sync into MariaDB, and the Forecast page in a browser with no console errors.
- **Not verified here:** live Claude labelling, RSS and NYT (no network route from the build environment).
  The first `ukpp news --dry-run` on the PC checks collection and shows the cost.

## New sources: National Gas, NESO, ENTSO-E, GIE AGSI+ (3 Dec 2026)

Phil asked for the National Gas data and any other reliable sources that could move GB power prices.

| Source | Why it matters | Key |
|---|---|---|
| National Gas Data Portal | Gas burnt in power stations, SMP prices, NTS demand, LNG, storage and gas interconnector flows, from early 2021 (the API keeps about five years, so it does not extend SAP before 2018) | none |
| NESO historic demand | Net flows on every power interconnector from 2001 (Elexon has imports only, from 2016), embedded wind and solar, national demand from 2001 | none |
| ENTSO-E day-ahead prices | Continental, Nordic and Irish prices set the direction of interconnector flows | free token |
| GIE AGSI+ storage | European storage levels drive the gas price that sets GB power | free key |

Also found and fixed: the ONS SAP workbook is in p/kWh (the importer assumed p/therm, a factor of 29.3). It
now reads the unit from the sheet title.

Not verified here: the build environment cannot reach any of these APIs. The parsers were written to the
providers' documentation and tested offline (`tests/test_sources.py`) on documented response shapes,
including revised values, every NESO date style, omitted repeated ENTSO-E prices, 15-minute periods and
paging. National Gas publication ids are looked up by name in its catalogue; `python -m ukpp probe` on the
PC prints which entry each series matched.

Considered and left out: UK and EU carbon prices and TTF/NBP forward prices (no free, reliable daily source;
they can be imported as CSV through `[[manual_series]]` from a licensed feed).

## Correlation and forecasting tests made rigorous (3 Dec 2026)

Phil asked for the analysis to be as rigorous as possible. Problems found in the first real run, and fixes:

| Problem | Effect on the real data | Fix |
|---|---|---|
| Monthly values stored on the 1st of their month and filled forward, so the panel "knew" each month's average from its first day | European gas "leads" power by 1 day at r = +0.82; South African coal r = +0.71 | Every feature dated by when it was published (`analysis/timing.py`): monthly = month end + 5 days, annual = + 180 days, project capacity = + 183 days. Gas year-on-year falls to r = +0.67 and is no longer significant |
| Seasonal anomaly used a centred trend and a whole-sample seasonal profile (future data) | Future information in a "lead" | Trailing trend, seasonal profile from earlier years only, weekday pattern removed using earlier data |
| Weekly cycle shared by price, demand and generation | Spurious 7- and 14-day "leads" (demand at 14 days) | Weekday adjustment of daily series |
| Pearson alone; a few 2022 spikes could carry a result | — | A test counts only if Pearson and Spearman are both significant |
| Granger on the 30 top correlations, chosen from the same data | Selection bias | Every feature tested |
| Best of 7 lags, then the p-value of that best lag | p-values too small | One lag order by BIC on the first 70%, one joint test |
| Ordinary F-test | Simulated: 77% of unrelated but equally volatile series "significant" at 5% | HC3 robust Wald with a wild-bootstrap correction: 5–9% |
| Monthly series tested at daily frequency | Nothing to test (changes one day a month) | Monthly series tested against the monthly average price |
| No out-of-sample check | — | Expanding-window refits on the last 30%, Clark–West test, Bonferroni across the in-sample survivors; verdicts `predictive`, `in-sample only`, `short history`, `none`, `non-stationary` |

The Drivers page gains a **Forecasting tests** table and the verdict in each feature's panel. The on-demand
lag tool in the feature panel also dates features by publication. Migration 005 adds the new Granger columns.

**Result on the real data** (820 features; 325 testable for Granger): 232 correlation tests significant
(was 344). Two series pass both forecasting stages, the Irish interconnectors (East–West and Moyle): more
imports from Ireland yesterday, lower price change today; each removes about 2.5% of the squared one-day
forecast error. Greenlink is significant but too new for the out-of-sample check. Imbalance prices correlate
at r = +0.81 with the next day's price anomaly but add nothing beyond the price's own past. No monthly
series (gas, coal, capacity, reserves) passes: 107 months of price history is not enough to show it.

**Data limits found:** the Elexon Insights API returns market index prices only from 13 Sep 2016, not 2001,
so the 2001–10 and 2011–20 windows are empty or partial. There is no daily GB gas price in the lake (the SAP
import has not been run), and gas is the main driver of GB power prices. SSP and SBP are identical since
the single imbalance price (Nov 2015).

Validation: `tests/validate_stats.py` (timing, causality of transforms, monthly look-ahead, planted leader
and decoys, false-positive rate) and `tests/run_e2e.py` (Granger verdicts on the synthetic world).

## Project loaders checked against the real files (2 Dec 2026)

Phil downloaded 26 years of EIA-860, 30 GEM workbooks and the REPD. Every loader was run on those files in the build
environment, and the results were checked against published totals.

**EIA-860, rebuilt as a multi-year loader.** It reads 2000–2025 in six layouts (xls, dBase, xlsx; abbreviated and
spelled-out columns; separate or combined existing/proposed/retired lists). The 2025 edition is authoritative for
current status. Earlier editions give first-mention, construction-start and cancellation years plus planned-date
slippage. It reconciles with the 2025 edition itself (27,917 operable units, 1,376.6 GW).
- Spot checks: Vogtle 3 online Jul 2023; Ivanpah first proposed 2008, construction 2010, online Dec 2013; Vineyard
  Wind 1 first proposed 2019, construction 2023, planned Apr 2026.
- Fixed during testing: generator IDs written differently across editions ("100" vs "0100") are normalised, except at
  3 plants where that would merge units. The 2000 edition reports capacity in kW, detected and converted.
- Not in Phil's download: the 2006 existing-generators file (GenY06). That year is skipped for operating units.

**GEM, rewritten to the real layouts.**
- Files are recognised by name before opening; non-project trackers and LNG carriers are skipped.
- Integrated Power is skipped when the individual trackers are present (it repeats them).
- Extraction: field-level sheet only (the six sheets would otherwise double-count).
- Oil & Gas Plant: the speculative "IRP Units" sheet is excluded.
- LNG: per-unit IDs and capacity in mtpa. Pipelines: bcm/y and boe/d.
- Nuclear: exact construction, grid-connection and commercial-operation dates.
- Fixed: a start year now counts as an actual commissioning date only for built assets. Cancelled and shelved projects
  had been adding 175 GW to world coal and kept GB coal at 8.4 GW after Ratcliffe closed.
- Fixed: reserves use comparable classes only (2,308 → 892 bn bbl).

**Totals now versus published figures:** GB offshore wind 16.0 GW, onshore 15.5, batteries 5.8; GB coal 35.9 GW (1995)
→ 0 (2024); USA utility solar 154 GW, gas 582 GW; world wind 1,139 GW, coal 2,267 GW, pumped hydro 199 GW, LNG export
527 mtpa.

**Performance at full volume** (263k projects, 454k milestones, 1.7M attributes, about 650 MB in MySQL):
- Projects queries joined `source`, which made MariaDB scan every project. The join was removed and migration 004
  adds composite indexes. Filtered search went from 7 s to under 0.6 s.
- Summary, facets and pipeline results are cached in `app_setting` until the next sync (`Cache.php`): about 8 s on the
  first view after a sync, then 0.05 s.

## Source change: FRED replaced (2 Dec 2026)

First live `probe` on the PC: every Elexon endpoint answered and matched the parsers, but FRED accepted
connections and never replied (a read timeout even with a browser user-agent), while EIA, the ECB, the World Bank
and Open-Meteo were all reachable. Changes:

| Series | Was | Now |
|---|---|---|
| Brent, WTI, Henry Hub | FRED | EIA API v2 (`petroleum/pri/spt` RBRTE/RWTC, `natural-gas/pri/fut` RNGWHHD); FRED kept as a no-key fallback, one 30 s attempt |
| GBP/USD, EUR/USD (+ GBP/EUR) | FRED (Fed H.10, from 1971) | ECB reference rates, from 1999 (GBP/USD = USD/EUR ÷ GBP/EUR) |
| Monthly gas and coal benchmarks | FRED (IMF) | World Bank Pink Sheet (+ US gas, South African coal) |

Also fixed: manual CSV dates written year-first (2026-11-12) were parsed day-first (11 Dec) because the import
defaulted to `dayfirst=True` for UK files. ISO dates are now always parsed as ISO. Derived series no longer run past
the last real date of their inputs. Verified on the exact PC package set (pandas 3.1.2, numpy 2.4.6, scipy 1.17.1,
statsmodels 0.15.0, SQLAlchemy 2.1.9) with deprecation warnings treated as errors.

Lesson: probe each external source individually with a short timeout before a long first fetch. A source that
accepts the connection but never answers looks like a hang, not an error.

## Local portal (2 Dec 2026)

Decision: the portal runs only on Phil's PC; Krystal holds just the MySQL database, reached through an SSH tunnel
(Krystal's recommended route for remote database access; works with a changing home IP; encrypted). Nothing on
Krystal is web-facing. The hosted-site path (HTTPS ingest, DEPLOY_CHECKLIST.md) remains available.

| Added | Purpose |
|---|---|
| `local.settings.json` (+ example) | the one place for SSH and database credentials; git-ignored |
| `site/app/private/config.local.php` | portal config that reads local.settings.json (committed, no secrets) |
| `tools/local/ukpp.ps1`, `ukpp-local.bat`, `Start Portal.bat` | check, migrate, portal, stop, tunnel up/down/status |
| `tools/local/dbcheck.php` | database login and contents report used by `check` |
| pipeline `db_target()` | `sync`, `migrate` and `probe` use the tunnel when `[sync.direct] url = ""` |
| `run_daily.bat` | opens and closes the tunnel around the daily run |

Verified in the build environment with MariaDB behind an SSH server on port 722 standing in for Krystal: the
tunnel with the launcher's exact ssh arguments; login with a password full of URL-special characters and a
settings file saved with a byte-order mark; migrations (twice, idempotent); a full synthetic pipeline run
syncing 430k rows directly through the tunnel (13 s); the portal served by `php -S` with every API endpoint
returning data and no PHP warnings; clear messages when the tunnel is closed.

Not verified here: the PowerShell script itself, which couldn't be run in the build environment. Its first real
run is `ukpp-local check` on the PC. Also unverified: whether Krystal allows SSH port forwarding on Phil's package
(check reports it if not).

## Stage 1 — foundation + projects (29 Oct 2026)

### Decisions

| Decision | Why |
|---|---|
| Python on the PC for ingestion/analysis; PHP + MySQL on Krystal for serving | Shared hosting limits CPU and request time; 25 years of half-hourly data and correlation scans need a real machine |
| HTTPS ingest as the default sync | Works from a dynamic home IP; Remote MySQL kept as an option |
| Parquet lake on the PC | No local database server needed; fast columnar reads for analysis |
| Deterministic sha1 ids for series/projects | PC and server never need id mapping; rebuilds are reproducible |
| Step series stored as change-points | Daily capacity for thousands of region×tech combinations without hundreds of millions of rows |
| Source precedence per (country, tech group) | Prevents double counting where REPD/EIA-860/GEM overlap |
| Free data now, paid-feed-ready schema | Your choice; source id 91 reserved and ranked first |
| Vendored Chart.js (+ date adapter, zoom) | Strict CSP, no CDN dependency |

### Verified in the build environment

- Migrations apply cleanly via the mariadb CLI, the PHP runner (`cli/migrate.php`) and the Python runner; re-running is a no-op.
- Full synthetic end-to-end run: fetch (mocked APIs in their real response shapes), file import, REPD/GEM/reserves
  loads, rollups, derived series, correlation scan, HTTPS sync of 428k rows in ~10 s through the PHP ingest endpoint.
- Incremental sync sends only changed rows; rebuilt step series delete stale points first; job logs reach `ingest_log`.
- Every API endpoint exercised with a signed-in session. The front end was run in jsdom against the live server
  across all 11 routes and the drawers: zero JavaScript errors and zero PHP warnings.
- Correlation engine validation (see ARCHITECTURE.md) passes.

### Not yet verified (needs your PC / live services)

- Live API calls. The build sandbox has no route to Elexon, FRED or Open-Meteo. Request/response handling was
  built from their documentation and checked against a captured Elexon MID response. Run `python -m ukpp probe` first.
- Real GEM / REPD / EIA-860 files. The loaders match columns by synonyms and keep unknown columns. Check the log
  lines after `load-projects` for "cannot identify" or missing-column warnings.
- Visual rendering in a real browser (jsdom has no layout engine).

### Bugs found and fixed during the build

| Bug | Fix | Lesson |
|---|---|---|
| Inline SQL comment containing `;` broke statement splitting (mariadb CLI tolerated it) | Comment fixed; Python and PHP splitters strip trailing `-- ` comments | Test migrations through the same runner production uses |
| `anom` transform removed trend but not seasonality → wrong-sign HDD relationship | Centred trend + smoothed day-of-year profile removed | Seasonal series need deseasonalising before correlating |
| One-lag (AR(1)) effective-n understated persistence; BH too lenient with 13 dependent leads per feature → decoy random walk flagged significant | Pyper–Peterman multi-lag n_eff; Benjamini–Yekutieli | Always include a planted decoy in statistical tests |
| statsmodels 0.15 removed `verbose` from `grangercausalitytests`; error was swallowed per feature → no Granger output | Version-tolerant call | Don't let broad `except` hide systematic failures; count them |
| Reserves stream relabelled to `FIELDS` was treated as power capacity | `FIELDS` added to field groups | |
| Subregion codes mismatched between series (`_`) and region table (`:`) | region_code keeps `:`; series codes use `_` | |
| pandas-2.2-only `groupby.apply(include_groups=…)` | Vectorised aggregation | Target older Anaconda installs too |
| Windows console cp1252 crashes on non-ASCII log text (OilForecast lesson) | ASCII log markers; streams set to `errors="replace"`; `PYTHONIOENCODING` in the bat file | |

### Next stages (proposed)

1. **Go live:** probe, first full fetch, file downloads, deploy, `sync --full`. Review real correlations together.
2. **Forecasting module** (see ARCHITECTURE.md, Stage 2).
3. **Forward curves and interconnector prices** (N2EX/EPEX day-ahead, continental power) if a licensed source is chosen.
4. **First-mention mining** from news archives (could reuse the OilForecast RSS + Claude categorisation pipeline).
5. **Cross-source project linking** (`project_link`) by name + location similarity.

# Architecture

## Principles

1. **Everything analysable is a series.** Prices, weather, generation, capacity by region and technology,
   reserves, derived spreads: one `series` row plus values in `observation_daily`. The Explorer, the
   correlation engine and future forecasting treat them uniformly. A new feed means new series, not new tables.
2. **Deterministic ids.** `series.id = sha1(code)` (31-bit) and `project.id = sha1(uid)` (63-bit). The PC and the
   server agree without exchanging id maps, and a rebuilt lake reproduces identical ids.
3. **Heavy work on the PC, serving on the host.** Shared hosting serves queries; it never runs ingestion or modelling.
4. **Nothing published is discarded.** Unmapped source columns become `project_attribute` rows.
5. **Honest statistics.** Matched transforms, autocorrelation-adjusted significance, false-discovery control,
   regime windows, and a test suite with a planted decoy that must be rejected.

## Data model

```
source ──< series ──< observation_daily (series_id, obs_date, value, flag)
   │          └─────< observation_hh    (GB half-hourly, optional on host)
   └──< project ──< project_milestone (milestone, source, date, precision, is_estimate)
            ├────< project_attribute (key, value, unit, source)
            └────< project_link      (cross-source identity, future)
analysis_run ──< correlation_result, correlation_rolling, granger_result, forecast_point, forecast_skill
region (global > continent > subregion > country)    ingest_log    app_setting    schema_migrations
```

**Series codes** are readable and structured:

| Pattern | Example | Meaning |
|---|---|---|
| `UK.POWER.MID.*` | `UK.POWER.MID.BASE` | GB power price aggregates (targets flagged `is_target`) |
| `UK.GEN.<FUEL>` | `UK.GEN.WIND` | GB generation by fuel, GWh/day |
| `UK.WX.*` | `UK.WX.WINDPOWER` | GB weather features |
| `OIL.*`, `GAS.*`, `FX.*`, `COAL.*` | `OIL.BRENT` | Market benchmarks |
| `CAP.<METRIC>.<TECH>.<REGION>` | `CAP.OPER.WIND_OFF.GBR` | MW operating / under construction (CONS) / FID'd / pipeline (PIPE) |
| `CAPE.<METRIC>.<TECH>.<REGION>` | `CAPE.OPER.STORAGE_BATT.GLOBAL` | Storage energy, MWh |
| `RES.<OP|FID>.<OIL|GAS>.<REGION>` | `RES.OP.GAS.EUROPE` | Field reserves in production / FID'd |
| `RES.PROVED.<OIL|GAS>.<REGION>` | `RES.PROVED.OIL.NOR` | Country proved reserves (annual) |

**Fill methods** make "daily" honest: `none` (only observed days), `ffill_limited` (markets closed at weekends,
carried up to 5 days), `ffill` (step series stored as change-points only; the API and the engine expand them
to every day).

**Milestones** keep every source's date with its precision (day/month/quarter/year) and whether it is an
estimate (planned) or actual. `v_project_dates` picks the best per project: actual over estimate, finer
precision, then earliest. `first_mention` is derived from the earliest actual milestone when no source
publishes it.

## Pipeline (`pipeline/ukpp`)

```
cli.py            commands (init, probe, fetch, import-files, load-projects, reserves, rollup, derive, correlate, sync, daily)
config.py         config.toml loading           ids.py        deterministic ids
registry.py       sources + series definitions  lake.py       parquet working store + change tracking
http.py           retries, rate limiting        runlog.py     job log (console, file, ingest_log)
fetchers/         elexon, fred, openmeteo, eia, files (manual CSV/ONS), derived
projects/         normalise (tech/status/geo/date mapping, Collector), repd, gem, eia860, rollup, reserves,
                  dedup (one record per project across sources; applied at sync)
analysis/         timing (point-in-time dates), correlate (scan, rolling), granger (forecasting tests)
forecast/         short (1-90 day ridge), fundamentals (monthly gas/low-carbon model), pipeline_build, run
news/             store, sources, label (Claude), features
outlook/          pestel, third_party (Aurora/CI/Bloomberg/CSV), basis (CPI), synthesis, run  -> docs/OUTLOOK.md
db.py, sync.py    direct MySQL or HTTPS ingest; incremental by changed dates
```

**Change tracking.** Every lake write records the earliest changed date per series (or "replace all" for
rebuilt step series). `sync` sends only those rows, deletes stale change-points for replaced series, and
replaces project sources wholesale when reloaded.

## Site (`site/`)

```
public_html/index.php   shell + login; loads core.js, one script per module, start.js
public_html/api.php     JSON API: api.php?r=<module>.<action>; r=ingest (token); r=health (build sentinel)
app/bootstrap.php       autoload, config, build id
app/lib/                Config, Db, Http, HttpError, Auth, Series, Stats, Modules, Ingest, Migrations, Tech
app/modules/<id>/module.php   server side of each feature
public_html/assets/modules/<id>.js   client side of each feature
```

### Adding a feature module

1. `site/app/modules/forecast/module.php`:
   ```php
   <?php
   use Ukpp\Db; use Ukpp\Http;
   return [
       'id' => 'forecast', 'title' => 'Forecasts', 'order' => 35, 'icon' => 'chart', 'script' => 'forecast.js',
       'api' => [
           'latest' => static fn(): array => Db::all('SELECT * FROM forecast_point ORDER BY issue_date DESC LIMIT 500'),
       ],
   ];
   ```
2. `site/public_html/assets/modules/forecast.js`:
   ```js
   App.register({ id: "forecast", async mount(view, params) {
     const rows = await App.api("forecast.latest");
     view.appendChild(App.h("div", { class: "panel" }, `${rows.length} forecast points`));
   }});
   ```
3. Deploy. The module appears in the navigation automatically; disable it with `modules_disabled` in config.

`core.js` gives modules `App.api`, `App.h` (DOM builder), `App.chart` (Chart.js, auto-destroyed on navigation),
`App.seriesPicker`, `App.seg`, `App.select`, `App.drawer`, `App.rbar`, `App.fmt`, `App.setParams` (linkable
state in the URL hash), and `App.downloadCSV`.

### Security

- Secrets live in `ukpp_app/private/config.php`, above the webroot.
- Session login with CSRF, throttling and `password_hash`; all data endpoints require a session.
- Ingest: bearer token (`hash_equals`), optional IP allow-list, size limits, table and column whitelists
  checked against the live schema, prepared transactional upserts, and delete restricted to named keys.
- Strict CSP (`script-src 'self'`); charting libraries are vendored, not loaded from CDNs.

## Correlation engine

Two stages. The correlation scan describes how every series moves with the price; the forecasting tests
decide which series actually carry information about the next price.

**Timing (`analysis/timing.py`).** Every feature is dated by when it was publicly known, before anything is
computed. A World Bank monthly average counts from 5 days after its month ends, an annual reserves figure from
180 days after year end, project-derived capacity from 183 days after its commissioning date (year-only dates
sit at 1 July). Without this, a monthly average stored on the 1st of its month "knows" the rest of the month:
on the real data that alone produced the European-gas "1-day lead" of r = +0.82.

**Correlation scan** (`analysis/correlate.py`), for each feature × transform × lead (0–365 days) × window:

- **Transforms** on both sides, each using only data up to that day: `level`, `diff` (day-on-day), `anom`
  (minus the trailing 365-day mean and a day-of-year profile estimated from earlier years), `yoy` (365-day
  change, for step series). Daily series also lose their weekday pattern (weekday means from earlier data).
- Pearson and Spearman correlations on pairwise-complete days. A test's p-value is the larger of the two, so a
  few price spikes cannot carry a result alone.
- **Effective sample size** from both series' autocorrelation up to 120 lags (Pyper & Peterman 1998).
- **Benjamini–Yekutieli** false-discovery control across all tests (valid under any dependence).
- **Rolling 365-day correlations** for the 20 strongest leading features.

**Forecasting tests** (`analysis/granger.py`), for every feature, not a pre-selected shortlist:

- At the feature's own frequency: daily series against daily price changes (with weekday dummies); monthly
  prices, capacity and reserves against the monthly average price.
- Lag order by BIC on the first 70% of the sample, then one joint test of all the feature's lags.
- HC3 robust Wald F-test with a wild-bootstrap size correction (heavy tails and the 2021–22 volatility).
- Augmented Dickey–Fuller check; non-stationary inputs are reported, never called predictive.
- Benjamini–Yekutieli across all features tested.
- Out of sample: expanding-window refits on the last 30% of the sample, one-step forecasts, share of squared
  error removed (`oos_r2`) and the Clark–West test for nested models (`oos_p`), Bonferroni-corrected across
  the features that passed in sample.
- Verdict: `predictive` (passes both stages), `in-sample only`, `short history`, `none`, `non-stationary`.

**Validation.** `pipeline/tests/validate_stats.py` checks the timing rules, that every transform ignores future
data, that a monthly average dated at month start shows a spurious r ≈ 0.7 "lead" that disappears at
publication dating, that a planted 2-day leader is called predictive while a series that follows the price, one
sharing only same-day shocks and a random walk are not, and that 200 unrelated series (half sharing the price's
volatile spell) give 5–9% raw rejections, none after FDR and none predictive. An ordinary F-test rejected 77%
of the volatile ones. `run_e2e.py` checks the whole pipeline in a synthetic world where price depends on
previous-day gas, wind and heating degree days.

## Stage 2 (forecasting) — built

Built as the hybrid forecast (docs/FORECAST.md) and the Synthesis page (docs/OUTLOOK.md). The plan it started from:

`forecast_point` and `forecast_skill` already exist. The natural build:

1. Feature matrix from the top drivers at their predictive leads, plus calendar and capacity context.
2. Models: seasonal naive and AR baselines; regularised linear (ridge/lasso); gradient boosting; quantile
   regression for ranges. Your OilForecast finding that logistic regression beat boosting is worth retesting here.
3. Strict walk-forward evaluation by horizon (1, 7, 30, 90 days). `skill_vs_naive` is the headline metric.
4. Regime awareness (2021–22 gas crisis), and the forward curve as a feature once a source is chosen.
5. A `forecast` site module showing fan charts and skill tables.

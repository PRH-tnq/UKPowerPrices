# Build log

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

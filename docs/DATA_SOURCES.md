# Data sources

Automatic sources are fetched by `python -m ukpp fetch`. File sources are downloaded by you into
`data/inbox/<folder>/` (no free API, or the provider requires a form) and loaded by the commands shown.

## Automatic (API)

| Source | Series | History | Licence |
|---|---|---|---|
| Elexon Insights (BMRS) | GB market index price & volume (half-hourly) → baseload, peak, off-peak, max, min, volatility, negative half-hours; imbalance SSP/SBP; generation by fuel; demand; temperature | Market index price **Sep 2016 →** (the Insights API returns nothing earlier); generation, demand and imbalance prices 2016 → | BMRS Data Licence — attribution required |
| EIA API v2 (free key, required) | Brent, WTI (1986/87 →), Henry Hub (1997 →) daily spot; refined-product spots (ULSD, gasoline, jet) | 1986 → | Public domain |
| European Central Bank | GBP/USD (derived), EUR/USD, GBP/EUR daily reference rates | 1999 → | ECB reuse policy, attribution |
| World Bank Pink Sheet | European gas, Japan LNG, US gas, Australian and South African coal (monthly) | 1960 → | CC BY 4.0 |
| Open-Meteo ERA5 | GB population-weighted temperature, heating degree days, offshore wind speed at 100 m and a wind power index, solar irradiance | 1995 → (lags ~5 days) | CC BY 4.0 |
| National Gas Transmission Data Portal (REST API, no key) | GB gas System Average Price (SAP) and System Marginal Buy/Sell prices; NTS demand; gas delivered to power stations; LNG imports; storage in/out; gas interconnector imports/exports. Publication ids are found by name in the catalogue (`probe` shows the matches) | About the last five years (early 2021 →); SAP before that comes from the ONS file (2018 →) | National Gas data portal terms, attribution |
| NESO Data Portal, Historic Demand Data (no key) | National and transmission demand; embedded (distribution-connected) wind and solar output and capacity; pumped-storage pumping; Scotland–England transfer; **net** flow on every power interconnector (import +) | 2001 → | NESO Open Data Licence |
| ENTSO-E Transparency Platform (free token, optional) | Day-ahead power prices: France, Netherlands, Belgium, Germany, Norway (NO2), Denmark (DK1), Ireland (SEM) | 2015 → (Ireland 2018 →) | ENTSO-E terms, attribution |
| Energy-Charts (Fraunhofer ISE), used when there is no ENTSO-E token | The same day-ahead prices, no registration; 2 requests a minute, so the first load runs over several updates (10-minute budget each, `fetch --eu-minutes` to change) | 2015 → | CC BY 4.0, attribution: Energy-Charts.info / Bundesnetzagentur, SMARD.de |
| Energy-Charts public power, France | France's nuclear output, hourly to daily mean MW (`EU.GEN.NUCLEAR.FR`, job `energy_charts_generation`); a short-term model input | 2015 → | CC BY 4.0, attribution: Energy-Charts.info |
| Elexon / NESO system forecasts as issued | Wind (WINDFOR), demand (NDFD), availability by fuel (FOU2T14D) and generating plant surplus (OCNMFD), each issue kept by its date (`lake/elexon_fc/issues.parquet`, job `elexon_forecasts`) | 2020-2023 → | Elexon BSC data licence (free, attribution) |
| National Gas, Norwegian supply | Langeled entry at Easington (`UK.GAS.SUPPLY.LANGELED`) and beach supply including Norway (`UK.GAS.SUPPLY.BEACH`); stored, tested, not used by the model (no consistent gain) | 2020 → | National Gas data portal terms |
| LCCC data portal, forecast market reference prices | Quarter-ahead GB baseload price from the forward market (time-weighted forecast IMRP for each CfD quarter, from forward prices on a stated market date). History kept in `lake/lccc/quarter_forwards.parquet`; the latest on the Synthesis page as "LCCC quarter-ahead forwards" | 2017 → | Open Government Licence v3.0 |
| Smart Energy market desk (one public page read a day) | GB baseload power and NBP gas forwards, SEFE end-of-day settlements: months M+1..M+3, quarters, seasons, calendar years to about 3 years ahead. The gas curve drives the forecast's gas path while fresh; the power curve is a market view on the Synthesis page; daily series `UK.POWER.FWD.FRONT_MONTH`, `UK.GAS.NBP.FRONT_MONTH`, `UK.GAS.NBP.SPOT` | Apr 2026 → | © Smart Energy Company, all rights reserved: private research only, the page copy (`data/inbox/smart_energy`) and prices stay under `data/` and in the signed-in portal |
| DESNZ Energy and Emissions Projections, Annex M (GOV.UK content API; newest edition found automatically, downloaded when it changes) | Baseload wholesale electricity, gas and power-sector carbon price paths, central / low / high fossil-fuel cases, real 2024 money. Power on the Synthesis page ("DESNZ EEP"); gas and carbon join the forecasters' paths | Publication year → 2050 | Open Government Licence v3.0 |
| GIE AGSI+ (free key, optional) | Gas storage fullness, stock and net withdrawal: EU, Germany, Netherlands, GB. GB is AGSI+'s "GB" (to 30 Dec 2020) joined to "GB*" (post-Brexit); it covers the reporting sites only (Stublach, Holford, Humbly Grove; Hornsea and Aldbrough to Feb 2021), not Rough | 2011 → | GIE terms, attribution |
| News (see FORECAST.md) | OilForecast archive (2010 →), UK energy RSS feeds (incl. FT EU Energy, City AM), energy web pages (Columbia CGEP, Oxford Energy, Euronews, Energy Connects, World Energy News), Guardian, GDELT; labelled for GB power impact by the UKPP model. The NYT backfill was removed in Dec 2026 (NYT is ending API access); NYT articles already collected are kept | 2010 → | Headlines and links only; articles remain the publishers' copyright |
| ONS (no key) | UK consumer prices index D7BT (CPI, 2015=100), monthly. Puts forecasts quoted in different years' money on one basis (see OUTLOOK.md) | 1988 → | OGL v3 |
| Open-Meteo forecast and previous-runs APIs (no key) | 16-day GB weather forecast, the last 7 days' analysis, and archived 1–7-day forecasts (from Jan 2024) for the short-term model | 2024 → | CC BY 4.0 |
| DESNZ solar PV deployment (Energy Trends 6.3, via data.gov.uk) | UK solar capacity, all sizes incl. rooftops, monthly | 2010 → | OGL v3 |
| IEA World Energy Outlook, Annex A free dataset (World), file in data/inbox/manual | World energy demand by fuel, gas for power, generation by source, capacity (solar, wind, batteries, nuclear, gas), CO2 intensity of electricity, GDP; history 2010/2024/2025 and CPS, STEPS, NZE to 2050 (a table, never a daily series; report context only, not a model input) | 2010–2050 | IEA free dataset; attribution "Source: IEA, World Energy Outlook" |
| NESO Future Energy Scenarios, table ED1 | Annual GB demand by pathway (projections; a table, never a daily series) | 2023–2050 | NESO Open Data Licence |
| Guardian Open Platform (free developer key, optional) | Energy and power news, from May 2026, then daily | 2026 → | Headlines and links only |
| GDELT DOC 2.0 API (no key) | Energy headlines from Telegraph, Times, Daily Mail, City AM, Independent, FT, Reuters, Bloomberg, BBC, Sky, week by week from May 2026 (balances the Guardian) | 2026 → | GDELT terms (open use with citation); headlines and links only |
| Elexon / NESO half-hourly (same feeds) | Half-hourly wind, nuclear, national demand, embedded wind and solar, kept from 2018 for the hourly model (`backfill-hh` once) | 2018 → | as above |
| FRED (fallback only) | Brent, WTI, Henry Hub when no EIA key is set. From some networks FRED never answers; the pipeline gives up after one 30-second attempt | — | Public domain |

Run `python -m ukpp probe` to confirm each endpoint. For ENTSO-E and AGSI+, put the free key in `config.toml`
`[api_keys]` (`entsoe`, `gie`); without an ENTSO-E token the European day-ahead prices come from Energy-Charts, and
without a GIE key the storage job is skipped.

**When values count as known** (used by the analysis, `analysis/timing.py`): SAP one day after its gas day,
National Gas allocations two days after, NESO 21 days after (its historic demand file is published three weeks in
arrears), AGSI+ one day after, everything else on its own day. A few Elexon datasets are tried in several documented
forms; the first that answers is remembered.

## Files you download

| Folder | What | Where | Load with |
|---|---|---|---|
| `inbox/repd/` | UK Renewable Energy Planning Database (CSV or XLSX, quarterly). Planning submitted / granted / refused / appeal, construction, operational dates; CfD/RO/FiT; turbine data | gov.uk → "Renewable Energy Planning Database quarterly extract" | `load-projects` |
| `inbox/gem/` | Global Energy Monitor trackers (XLSX), recognised by filename. Other GEM downloads in the folder (steel, cement, chemicals, coal mines, LNG carriers, finance, ownership, methane) are skipped without being opened; Integrated Power is skipped when the individual power trackers are present. Recommended: Solar, Wind, Hydropower, Bioenergy, Geothermal, Nuclear, Coal Plant, Oil and Gas Plant, Oil and Gas Extraction, Gas Infrastructure (LNG terminals, pipelines). Optionally Integrated Power Tracker | globalenergymonitor.org → each tracker → *Download Data* (short form) | `load-projects` |
| `inbox/eia860/` | US EIA-860, **as many years as you like** (zips or extracted files, 2000 onward). All six layouts are read: 2000 xls, 2001–03 dBase, 2004–08 GenY/PRGenY, 2009–10 multi-sheet xls, 2011–12 xlsx, 2013+ `3_1_Generator`. The latest edition sets each unit's current status and capacity; earlier editions add **first mention** (first year listed as proposed), **construction start** (first year under construction) and **cancellations**. Other files in the folder (owner, utility, environmental, layout, pre-2000 surveys) are ignored. | eia.gov/electricity/data/eia860 | `load-projects` |
| `inbox/ons/` | ONS "System Average Price (SAP) of gas" workbook: daily GB gas price from Jan 2018, published in p/kWh and converted to p/therm on import (the £/MWh version is made by `derive`). National Gas's Data Item Explorer has the same series further back (not yet wired in) | ons.gov.uk dataset page | `import-files` |
| `inbox/manual/` | Any daily series as CSV, described in `config.toml` `[[manual_series]]` — e.g. full SAP history (National Gas Data Portal → Customisable downloads), TTF, Ofgem price cap history. **Carbon** (used by the forecast): `uka_auctions.csv` from the ICE Report Centre, report 278 (UK allowance auction results), and `eua_history.csv`, any daily EU ETS history from 2018 (e.g. investing.com *Carbon Emissions Futures* historical data). If a file's columns differ from the config, the date and price columns are found by name, and US-style dates (MM/DD/YYYY) are recognised | — | `import-files` |
| `inbox/manual/` (World Bank) | The **Commodity Markets Outlook** price forecasts table, each April and October: the "Forecasts" PDF from worldbank.org/en/research/commodity-markets (or an Excel sheet of the same table). Any file with "CMO" or "Commodity" in its name; the "Natural gas, Europe" row ($/mmbtu) is read for each forecast year and dated to the edition. The Overview and Forecast pages remind you when a new edition is due (from 28 April / 28 October). Needs `pip install pypdf` for the PDF | — | `import-files` (in Update all data) |
| `inbox/reserves/` | Country proved reserves: `country,year,oil_bn_bbl,gas_tcm,source` (see `_template.csv`). Energy Institute Statistical Review (country data to 2020), OPEC ASB, EIA International | — | `reserves` |

### Other organisations' forecasts and the PESTEL model

Forecasters' and market files go in `data/inbox/third_party` (every model source lives under `data/`); the
PESTEL workbook is read in place from `outlook.pestel_workbook`.

| Where (config `[outlook]`) | What | Load with |
|---|---|---|
| `pestel_workbook` (default: newest .xlsx in `data/inbox/pestel`) | Your PESTEL workbook (`Combined PESTEL.xlsx` layout): the live PESTEL's starting factor set (60 factors, categories, relative importance, 2025 views). Not a separate model on the Synthesis page since 6 Dec 2026 | `pestel` |
| `third_party_dir` (default `data/inbox/third_party`) | Consultants' and market forecasts, recognised by content: Aurora *GBR Power Renewables Market Forecast*, Cornwall Insight *GB Power Curve Databook* (.xlsm), Bloomberg *EnergyForwards*, or any other provider as a CSV in the template layout. Every edition is kept. **Licensed to you; stored under `data/` only and shown only in the signed-in portal** | `outlook` |

### Oil and gas field reserves (GOGET)

GEM publishes several reserve definitions per field. The loader takes the latest year and the most
comparable class available: remaining reserves → 2P → proved → 1P → reserves → A+B1+C1. It excludes in-place
volumes, EUR/ultimate recovery and resource estimates, and sums oil, condensate and NGL within the chosen class. GEM
covers about half of world proved oil reserves at field level, so the `RES.OP.*` / `RES.FID.*` series measure
reserves in tracked fields. Use the country file in `inbox/reserves` for national totals.

### Source precedence (avoiding double counting)

Several sources describe the same assets. Capacity rollups use one source per (country, technology group):
paid feed > REPD (GB) / EIA-860 (US) > individual GEM tracker > GEM Integrated Power Tracker.

### One record per project (de-duplication)

The same asset often appears in two sources under a slightly different name ("Larks Green Solar Farm" in REPD,
"Larks Green solar farm" in GEM) or a different one ("Cleve Hill Solar Project" / "Project Fortress solar farm").
`ukpp/projects/dedup.py` finds these: same country and technology group, and either the same site (within
0.5 km) and size (within 3%), or a similar name after removing generic words (similarity 0.85+) and size within
5% within 10 km, or the same name within 2 km where one size is missing. Records commissioned more than two years
apart are never merged, nor are oil and gas fields, pipelines or LNG terminals (their sources split them by
province or segment on purpose), nor two EIA-860 plant codes. A merged project holds at most one record per
source, so separate phases stay separate.

The lake keeps every source's rows. At sync the merges are applied: the preferred source's record is kept (order
above), the others' dates and attributes move onto it under their own source, its empty fields are filled from
them, and an `also_listed_as` attribute names each merged record. `python -m ukpp dedup-projects --report
merges.csv` lists the merges for review. First run on the real data: 18,826 records merged (about 5,400 in GB,
mostly GEM solar and wind entries already in REPD), 262,891 records becoming 244,065 projects.

Added 4 Dec 2026, after checking GB totals against DESNZ, IAEA and industry figures: power stations that sources
measure or date differently (Drax: GEM dates the 1970s coal units, REPD their biomass conversions; Dinorwig
2,016 / 1,728 MW) merge when one name contains the other within 2 km and 15%; a plant listed as units by one
source and as one record by another (Lynemouth 3 x 140 / 420 MW) merges into the units; offshore wind farms may
be up to 60 km apart (array point vs landfall: Moray West). Pairs no rule can safely find are listed, each with a
reason, in `pipeline/ukpp/projects/manual_merges.csv` (Dogger Bank A/B/C, the Aberdeen Bay farm GEM lists twice).

### DUKES: official power station list and capacity totals (manual, yearly)

The Digest of UK Energy Statistics (DESNZ, end of July). From the DUKES chapter 5 page download, as Excel, into
`data/inbox/manual/` (any name containing "DUKES" or "5.1x"); each file is read once (`projects/dukes.py`):

| Table | What it gives | How it is used |
|---|---|---|
| 5.11 Power stations in the UK | every major producer's station: owner, type, fuel, MW, place, year; closures and conversions | gas, oil, coal, hydro and pumped storage stations become project records (source DUKES); closures since 2015 are placed from the earlier editions inside the workbook |
| 5.12 Plant installed capacity | MW by technology, transmission / distribution, for GB, NI and the UK, by year end | series `UK.DUKES.CAP512.<GB/NI/UK>.<TRANS/DIST>.<tech>`; the report's check table |
| 5.15 CHP | CHP and thermal capacity of major producers and autogenerators | series `UK.DUKES.CHP.*` |
| 5.16 Energy storage | battery and pumped storage capacity, input, output | series `UK.DUKES.STORAGE.*`; the forecast's battery path |

Rule F of the merge (`dedup.py`) puts each GEM or REPD gas, oil, coal, hydro or pumped storage record of a
built station into the DUKES station (by place within 2.5 km, by name within 30 km, or by an exact name and size
anywhere - DUKES and GEM each misplace a few stations by tens of kilometres; units shared between two stations on one site so each station's
units add up to its DUKES capacity; planned units and plants next door left apart). The DUKES record is kept:
its capacity and status win (Peterhead 1,180 MW usable, not GEM's 1,840; Corby mothballed in 2025). GEM sites
not in DUKES remain: industrial CHP and small engines, which DUKES counts only as 'other generators'. The step
series keep GEM's unit history for thermal plant (DUKES dates are year-only and closures go back only to 2015).

Batteries in the forecast: REPD lists fewer batteries than DESNZ counts (5.2 against 7.5 GW at the end of 2025).
The gap at DESNZ's latest year end is added to the REPD path and fades over 18 months as REPD's construction
pipeline catches up; the weather years' battery levels use DESNZ's figures too.

A reminder asks for the new tables from 1 August each year.

Hydro and pumped storage: DUKES lists 125 hydro and 4 pumped storage stations (Dinorwig 1,800, Cruachan 440,
Ffestiniog 360, Foyers 300 MW); REPD adds the small schemes. Planned pumped storage schemes listed by both REPD
and GEM under different names are merged by the large-project rule (same size within 2 km: Red John / Loch na
Cathrach, Glen Earrach / Balmacaan Estate) or by name within 30 km (Earba). Where DUKES's grid reference for a
merged station is more than 5 km from REPD's, REPD's is used (Tummel).

### Corrections on top of the sources

`pipeline/ukpp/projects/corrections.py`, applied wherever projects are used (database, capacity series, forecast):

* **UK nation** (`project.uk_nation`: ENG, SCT, WLS, NIR) from REPD's country, GEM's state, else the coordinates.
  Northern Ireland is in the all-island market, so GB totals, the `*.GB` capacity series and the forecast leave it
  out (about 1.2 GW of onshore wind and 2 GW of gas). `*.GBR` series remain the whole UK.
* **Nuclear at net capacity**: GEM gives each reactor's gross design rating (Sizewell B 1,250 MW); the grid sees
  the net (1,198 MW). Every UK reactor in the World Nuclear Association / IAEA PRIS database is set to its net
  figure (operating fleet 5,883 MW); the gross figure is kept as the attribute `capacity_gross_mw`.

Known gaps, stated in the report's capacity table and measured in its check against DUKES 5.12: REPD lists solar
sites over 150 kW only (rooftops come from the DESNZ series) and onshore wind over 150 kW; its battery records
lag commissioning; older small hydro schemes are in neither REPD nor GEM.

### Adding a paid feed later

Source id 91 (`PAID_1`) is reserved and already ranked first in precedence. Write a loader in
`pipeline/ukpp/projects/` that maps the vendor export through `normalise.Collector` (see `repd.py` as the
template), register it in `cli.py`, and set `SOURCE_PRIORITY` if needed. Vendor terms usually forbid
redistribution — keep the site private.

## Attribution

The **Data sources** page lists the attribution text for each source. Include it with any chart or table you
publish. GEM data is CC BY 4.0: "*Tracker name*, Global Energy Monitor, *release*".

# Synthesis: other forecasts and the PESTEL model

The **Synthesis** page puts UKPP's forecast beside the PESTEL model and other organisations' forecasts, flags the
years where UKPP is far from the rest, and averages them all into a synthesis. The **Forecast** page can show the
same forecasts as annual steps (tick *Other forecasts*). **None of this changes UKPP's own forecast.**

## Models compared

| Code | Model | Where it comes from |
|---|---|---|
| `UKPP` | UKPP central (with the live PESTEL adjustment) | The latest `ukpp forecast` run, averaged by calendar year. The current year blends actual prices to date with the forecast |
| `PESTEL` | PESTEL model (Phil, 2025) | `Combined PESTEL.xlsx`, recomputed here (below) |
| `UKPP_MODEL` | UKPP model only (before PESTEL) | UKPP's forecast without the live PESTEL adjustment (docs/PESTEL.md). Shown for reference, never in the average |
| `A_yyyymm` | Aurora | *GBR Power Renewables Market Forecast* workbook: Central, Low and High, annual and monthly |
| `CI_yyyymm` | Cornwall Insight | *GB Power Curve Databook*: High, Central and Low, at whatever granularity the workbook was saved with |
| `BF_yyyymm` | Bloomberg forwards | *EnergyForwards* workbook: monthly baseload forward prices. Market prices, not a forecast. Used only for whole calendar years |
| other | Any provider | A CSV in the template layout (below) |
| `ACTUAL` | Actual outturn | Day-ahead baseload prices, annual |

The code suffix is the edition (`A_202507` = Aurora July 2025). Every edition is kept. The synthesis uses the
latest edition of each provider, and older ones are listed as *superseded*.

## Updating the consultants' figures

Put the new file in your third-party folder, next to the old one or in place of it, and press **Update all
data** (or run `python -m ukpp outlook` and then `python -m ukpp sync`). Files are recognised by their contents, not
their names. A changed or new file is read once. Re-importing the same edition replaces it. If a provider
changes its layout and the file is not recognised, the run says so and skips that file without stopping.

For anyone else, such as Businesswise Solutions or an Ofgem or DESNZ projection, use a CSV:

```
provider,vintage,basis,scenario,period,value
Businesswise Solutions,2026-02-01,nominal,central,2027,74.45
Businesswise Solutions,2026-02-01,nominal,central,2028,74.50
```

| Column | Values |
|---|---|
| `basis` | `nominal`, `real:2025` (calendar-year money) or `real:FY2024` (April 2024 to March 2025) |
| `scenario` | `central`, `low`, `high` or `forward` |
| `period` | `2027`, `2027-Q1` or `2027-03` |
| `value` | GB baseload £/MWh |

## One price basis

Each organisation quotes in different money:

- Aurora: real 2024
- Cornwall Insight: real 2024-25
- Bloomberg: money of the day

Everything is converted to **real £ of the year of the latest UKPP forecast** with the ONS CPI index (D7BT,
fetched daily). After the last published month, 2% a year is assumed (`future_inflation`). UKPP's own forecast is
treated as today's money, because it has no inflation term.

Your workbook's *Combined w External Models* sheet entered Cornwall Insight's real 2024-25 figures as 2025 money.
Here they are rebased properly, so its central path reads about 5% higher in 2026 money.

## The PESTEL model

**As built.** The importer reads the six category sheets, Cost Attribution, Model 1 and Model 2. Model 2 is then
recomputed exactly as the workbook does it:

    category effect = sum over factors of weight% × |most likely| × most likely   (Economic also less the LNG offset)
    Model 2         = 80 + sum over categories of effect × attribution share − LNG offset

It is averaged with Model 1's expected path, as the *Combined Models* sheet does. Model 1's low/base and high/base
ratios give the band.

The recomputation matches the workbook's cached figures in every year **except 2031**. There, the Economic total
cell is `=-V111` instead of `=Z104-V111`, so the workbook drops that year's ten Economic factors. Here they are
kept, which puts 2031 £2.77 higher.

**Updated:**

1. The £80 2025 baseline was an assumption made in mid-2025. With the actual 2025 average in the lake, the path is
   shifted by the difference (`pestel_rebase`). Today that shift is −£0.10.
2. **Overlay on UKPP (superseded 3 Dec 2026 by the live PESTEL page, docs/PESTEL.md; kept in meta for reference).** Twelve of the 60 factors are things UKPP already forecasts:
   - gas and global energy prices, import dependence, geopolitics and exchange rates (the gas price model);
   - growth of renewables and renewable technology (the wind and solar pipeline);
   - nuclear (the nuclear units in the project database);
   - EVs, urbanisation, economic growth and consumption behaviour (the demand assumption).

   Adding them again would count them twice. The other 48 factors are added to UKPP's central forecast:

       adjustment(year) = sum over categories of attribution share × sum over the factors UKPP does not model of
                          (weight / category's total weight) × impact

   This uses the lower, most likely and upper impacts. It is linear in the impacts. The workbook's
   weight × |impact| × impact squares them, so a £6 factor counts 36 times a £1 factor, which overstates the
   largest ones. On your workbook the adjustment is +£1.2/MWh in 2026, falling to −£0.5 by 2035. Factors beyond
   2035 are held at their 2035 values. The list of captured factors can be changed in config (`pestel_captured`).

The Synthesis page shows the overlay by category, and the factor register marks which factors UKPP already covers.

## Divergence and the synthesis

For each year from next year (or this year, before July) to the end of UKPP's forecast:

- **UKPP diverges** when its central differs from the **median of the other models** by more than 20%
  (`divergence_threshold`). At least two other models are needed.
- **The synthesis** is the weighted average of the included models' centrals. An edition's weight halves every
  6 months of age (`age_half_life_months`); editions over 12 months old (`max_age_months`) leave the average but stay
  on the page. Config weights (`[outlook.weights]`) multiply the age weights. The range is the lowest and highest
  central.
- Gas and carbon paths (providers named NBP, gas or carbon: forward curves, Aurora's and Cornwall Insight's
  assumptions, the World Bank CSV) are not compared here: the forecast uses them for its gas and carbon paths.
- The page lets you tick models in and out. The table, the chart and the divergence test update at once, by the
  same rule as the pipeline.
- Editions older than 6 months (`stale_months`) are flagged. Their near-term years were made before recent price
  moves, so part of any near-term gap is their age, not their method.

**On the files as of 3 Dec 2026:**

- The three consultants' editions date from July to October 2025, before 2026's price rise (2026 has averaged about
  £122/MWh against their £77–85).
- UKPP is 27–71% above the others' median for 2027–28. Most of that gap is the age of their editions.
- From 2029, UKPP is within 16% of them.

## Commands

```powershell
python -m ukpp fetch --only ons_cpi   # CPI (also part of the daily fetch)
python -m ukpp outlook                # import new files, compare, write the synthesis
python -m ukpp outlook --force        # re-read every third-party file
python -m ukpp sync
```

`outlook` also runs in **Update all data** (after the forecast) and in the daily run. A failure there never stops
the rest.

## Licensing

Cornwall Insight's databook says "no use or distribution outside of the client", and Aurora's carries a similar
disclaimer. The files are read from your own folder and their values are stored under `data/`, which is outside git.
They are synced to your database and shown only in the signed-in portal. Keep `auth.enabled` on for the hosted site.

## Tests

- `tests/test_outlook.py [folder]`. Synthetic workbooks in the real layouts cover:
  - Model 2 reproduced exactly;
  - the overlay leaving out captured factors;
  - each importer, including editions being kept once;
  - the price basis;
  - the divergence rule.

  Given the folder that holds the real files, they are parsed too and checked against known values.
- `tests/run_e2e.py`: `outlook` in the full synthetic pipeline and sync. It checks that UKPP's forecast runs are
  untouched.

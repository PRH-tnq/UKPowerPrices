# PESTEL page: live, news-weighted factors in the forecast

The **PESTEL** page shows which Political, Economic, Social, Technological, Environmental and Legal factors are
moving GB power prices now, and by how much they change UKPP's forecast. It updates on every **Update all
data** (the `pestel` step runs after the news and before the forecast) and feeds the forecast directly.

## How it works (`pipeline/ukpp/pestel/`)

1. **Catalogue** (`catalogue.py`). The catalogue starts with:
   - the 60 factors from your `Combined PESTEL.xlsx`;
   - seven factors 2026 showed were missing: the Middle East conflict and the Strait of Hormuz, the LNG supply
     cycle, UK gas storage, the UK–EU carbon market link, UK–EU electricity market integration, data-centre
     demand, and grid connection reform;
   - any factor the news keeps naming (3 or more articles).

   Each factor has a kind:
   - **level**: moves the central price;
   - **risk**: widens the range but does not move the centre;
   - **bill**: price caps, levies and retail rules. These change bills, not the wholesale price, so they are
     shown on the page but never used.

   Saved in `data/lake/pestel/catalogue.json`.
2. **News to factors** (`mapping.py`). Every article the news labeller rated relevant in the last 400 days is
   linked to one factor, with its direction, strength (1–3) and how long it lasts. Claude Haiku does this, 25
   articles per request, about $0.70 per 1,000. Only new articles are sent. Without an API key, a fixed table
   maps the news label's category to a factor.
3. **How loudly each factor features.** Each factor gets a news weight: the sum over its articles of
   relevance × strength × confidence, discounted by age (120-day half-life). Each week's articles share one unit
   of weight, so a bulk import or a busy feed does not drown out quieter, more recent weeks (before this, April-May
   2026's 1,900 imported articles carried 86% of all weight; now 22%).
4. **Factors per category.** Each category gets factors in proportion to its share of the news: at least 2,
   at most 12, 36 in all. The loudest level and risk factors are chosen.
5. **Weights within a category.** 60% news share plus 40% the workbook's relative importance (new factors take
   the category median), normalised to 100%.
6. **Scores.** For each chosen factor, Claude (Sonnet by default) gives yearly lower, most likely and upper
   effects on the annual GB baseload price, in real £/MWh. **The effect is measured as a change from UKPP's own
   model**, which already covers the gas price, the wind/solar/nuclear pipeline and 1% demand growth.
   - The prompt includes UKPP's model-only path, the factor's 2025 workbook view and its last scores, and up to
     ten recent headlines.
   - Risk factors keep "most likely" at 0.
   - A category is rescored when it has three or more new strong articles, a newly chosen factor, or scores
     more than 3 days old. Otherwise its scores carry forward. That keeps the cost to cents a day.
   - Without a key, previous scores are kept. Factors never scored get half their workbook view, or 0 where
     UKPP covers them.
7. **Into the forecast** (`forecast/run.py`):

       credibility = 0.5 + 0.5 × weight / the category's largest weight
       adjustment  = sum of credibility × most likely
       band        = square root of the sum of (credibility × (upper − most likely))², above and below

   - The adjustment is added to the long-term model by month, interpolated between mid-years. It fades in from
     day 45 to day 90, the same blend as the long-term model, and is capped at 35% of the model price.
   - The band is combined with the model's own band.
   - The scenario **Model only (before PESTEL)** keeps the forecast without it. The Synthesis page shows it as
     a reference line.
   - The short-term model (days 1–45) already uses the news through its own features, so it is not adjusted.

**Stability.** Each factor's score is the average of its last three scorings (`smooth_scorings`), and without new
strong evidence (strength 2+) since its last scoring, a factor's most-likely value moves at most GBP 3/MWh per
rescoring (`max_step_without_news`). Claude's raw scores are kept in `data/lake/pestel/scores_history.parquet`.
When UKPP's own model changes (e.g. monthly -> hourly long-term model; `pestel/baseline.json`), every category is
rescored against the new baseline at once, with no averaging over old scorings and no cap.

## The page

- **PESTEL impact on the UKPP forecast:** the adjustment by category and year (stacked), the total, and its
  range. Below it, each category's share of the news and how many factors it got.
- **UKPP with and without PESTEL:** annual averages.
- **One card per category:** upper, likely and lower lines by year, like the workbook's category graphs, and
  the chosen factors with their weight, article count and effect. Click a factor for Claude's reasoning, what
  UKPP already covers, and the headlines behind it. Factors not chosen, including bill-only ones, are listed
  underneath.
- **How the adjustment has moved:** the next three years' adjustment at each run. The database keeps the last
  10 runs, and older runs can be opened from the Run list.

## Settings (`config.toml` `[pestel]`)

`total_items` (36), `min_items` (2), `max_items` (12), `half_life_days` (120), `window_days` (400),
`rescore_days` (3), `rescore_min_articles` (3), `new_factor_min_articles` (3), `score_model`
(`claude-sonnet-4-5`; if it fails twice, Haiku is tried). To leave PESTEL out of the forecast, set
`[forecast] pestel = false`.

## Cost

- First run: mapping about 1,500 articles, about $1, plus scoring six categories, about $0.30.
- After that: new articles plus any rescored categories, usually a few cents.

Each run prints and saves its spend (`run.json`).

## Risks to keep in mind

- **Judgement scores.** The scores are Claude's judgement from headlines, not a fitted model. They cannot be
  backtested, because there is no history of them. Treat the adjustment as an informed view on top of the
  model. The *Model only* scenario and the forecast skill table (which is for the model alone) are there to
  keep that visible.
- **Double counting is limited, not removed.** Scoring against UKPP's stated assumptions reduces double
  counting, but cannot remove it entirely. The 35% cap stops a runaway adjustment.

## Commands

```powershell
python -m ukpp pestel            # map new news, re-weight, rescore where needed
python -m ukpp pestel --force    # rescore every category now
python -m ukpp forecast          # uses the latest PESTEL run
```

## Tests

`tests/test_pestel.py` uses a fake Claude client and checks:

- mapping, and new factors joining the catalogue;
- louder categories getting more factors;
- bill-only factors never being chosen;
- score parsing, sorting and risk handling;
- the aggregation formulas;
- rescoring only when needed;
- Claude's scores being kept without a key.

`tests/run_e2e.py` runs `pestel` before the forecast and checks that the forecast carries the adjustment only
after day 45 and keeps a model-only scenario.

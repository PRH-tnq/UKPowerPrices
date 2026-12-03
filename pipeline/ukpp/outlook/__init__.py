"""Outlook: other views of the GB power price beside UKPP's own forecast.

    pestel.py       Phil's PESTEL factor model (Combined PESTEL.xlsx): reproduced as-is, plus an overlay of the
                    factors UKPP's quantitative model does not already capture
    third_party.py  importers for consultants' and market forecasts (Aurora, Cornwall Insight, Bloomberg, CSV)
    basis.py        puts every forecast on one price basis (real GBP of one year) with ONS CPI
    synthesis.py    annual comparison of all models, divergence test and the averaged synthesis
    run.py          `ukpp outlook`: import, compute, write data/lake/outlook/*.parquet, queue for sync

Nothing here changes UKPP's own forecast.
"""

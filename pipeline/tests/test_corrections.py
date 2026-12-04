"""Checks for project corrections (ukpp/projects/corrections.py) and the GB capacity series (rollup).

    python tests/test_corrections.py

1. UK nation: from REPD's country, GEM's state, else the coordinates (Belfast NIR, Mull of Kintyre SCT).
2. UK reactors at net capacity, the gross figure kept as an attribute; other reactors untouched.
3. is_gb leaves Northern Ireland out.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.projects import corrections as C  # noqa: E402

COLS = ["id", "name", "technology", "country_iso3", "admin_area", "location_text", "latitude", "longitude",
        "capacity_mw", "capacity_value", "source_record_id", "primary_source_id", "_src"]


def main():
    p = pd.DataFrame([
        (1, "Wind A", "wind_onshore", "GBR", "Antrim", "Ballymena, Northern Ireland, Northern Ireland", 54.86, -6.28, 30.0, 30.0, "R1", 1, "REPD"),
        (2, "Wind B", "wind_onshore", "GBR", "Highland", "Lairg, Scotland", 58.0, -4.4, 50.0, 50.0, "R2", 1, "REPD"),
        (3, "Kilroot", "gas_power", "GBR", "Northern Ireland", "Carrickfergus", 54.72, -5.77, 340.0, 340.0, "G3", 50, "GEM_GOGPT"),
        (4, "Some farm", "wind_onshore", "GBR", None, None, 54.6, -5.93, 10.0, 10.0, "G4", 53, "GEM_WIND"),
        (5, "Kintyre farm", "wind_onshore", "GBR", None, None, 55.30, -5.75, 10.0, 10.0, "G5", 53, "GEM_WIND"),
        (6, "Sizewell nuclear power plant", "nuclear", "GBR", "England", "Leiston", 52.21, 1.62, 1250.0, 1250.0, "G100000501045", 57, "GEM_NUCLEAR"),
        (7, "Torness nuclear power plant", "nuclear", "GBR", "Scotland", "Dunbar", 55.97, -2.40, 682.0, 682.0, "G100000500434", 57, "GEM_NUCLEAR"),
        (8, "Flamanville", "nuclear", "FRA", None, None, 49.5, -1.88, 1382.0, 1382.0, "G999", 57, "GEM_NUCLEAR"),
    ], columns=COLS)
    a = pd.DataFrame(columns=["project_id", "attr_key", "source_id", "value_text", "value_num", "unit", "_src"])
    q, attrs = C.prepare(p, a)
    nat = {k: (None if pd.isna(v) else v) for k, v in zip(q["id"], q["uk_nation"])}
    assert nat == {1: "NIR", 2: "SCT", 3: "NIR", 4: "NIR", 5: "SCT", 6: "ENG", 7: "SCT", 8: None}, nat
    cap = dict(zip(q["id"], q["capacity_mw"]))
    assert cap[6] == 1198 and cap[7] == 595 and cap[8] == 1382.0, cap
    g = attrs[attrs["attr_key"] == "capacity_gross_mw"].set_index("project_id")["value_num"]
    assert g.to_dict() == {6: 1250.0, 7: 682.0}, g
    gb = set(q.loc[C.is_gb(q), "id"])
    assert gb == {2, 5, 6, 7}, gb
    # the whole UK fleet adds up to the IAEA / WNA net total for the nine operating reactors
    live = ["G100000501025", "G100000501026", "G100000501027", "G100000501028", "G100000501029", "G100000501030",
            "G100000501045", "G100000500434", "G100000500435"]
    assert sum(C.NUCLEAR_NET[k][1] for k in live) == 5883
    print("[ok] corrections: UK nation by source and by coordinates, UK reactors at net capacity, GB = UK less NI")


if __name__ == "__main__":
    main()

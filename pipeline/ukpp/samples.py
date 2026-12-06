"""One-off: save one copy of each new public source page/file to data/cache/samples, so the readers can be built
against the real layout. A single request per item, like opening each page once in a browser.

    python -m ukpp samples
"""
from __future__ import annotations

import json
from pathlib import Path

import requests

from .http import USER_AGENT

PAGES = {
    "smart_energy_market_desk.html": "https://www.smart-energy.uk/market-desk",
}
GOVUK = {
    "desnz_eep": ("https://www.gov.uk/api/content/government/publications/energy-and-emissions-projections-2024-to-2050",
                  "annex m"),
    "desnz_ffpa": ("https://www.gov.uk/api/content/government/publications/fossil-fuel-price-assumptions-2025",
                   "data tables"),
}


def run(out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, url in PAGES.items():
        try:
            r = requests.get(url, timeout=40, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
            (out / name).write_bytes(r.content)
            lines.append(f"{r.status_code}  {len(r.content):>9,d} bytes  {name}")
        except Exception as e:
            lines.append(f"ERR  {name}: {type(e).__name__}: {str(e)[:120]}")
    for key, (api, want) in GOVUK.items():
        try:
            meta = requests.get(api, timeout=40, headers={"User-Agent": USER_AGENT}).json()
            (out / f"{key}_content.json").write_text(json.dumps(meta, indent=1))
            att = [a for a in meta.get("details", {}).get("attachments", []) if want in str(a.get("title", "")).lower()]
            for a in att[:1]:
                r = requests.get(a["url"], timeout=120, headers={"User-Agent": USER_AGENT})
                fn = f"{key}_{a['url'].rsplit('/', 1)[-1]}"
                (out / fn).write_bytes(r.content)
                lines.append(f"{r.status_code}  {len(r.content):>9,d} bytes  {fn}")
            if not att:
                lines.append(f"--   no attachment titled '{want}' in {key}")
        except Exception as e:
            lines.append(f"ERR  {key}: {type(e).__name__}: {str(e)[:120]}")
    return lines

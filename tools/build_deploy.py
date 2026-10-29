"""Assemble the Krystal deployment bundle.

    python tools/build_deploy.py            -> deploy/ukpp_app/, deploy/public_html/, deploy/ukpp-deploy-<build>.zip

Upload layout on the server (cPanel File Manager or SFTP):
    ~/ukpp_app/            <- deploy/ukpp_app      (ABOVE the webroot; holds private/config.php)
    ~/public_html/<dir>/   <- deploy/public_html   (or the document root of a subdomain)

Every build writes a unique build id into ukpp_app/build.php. It is shown in
the page source (<!-- ukpp-build: ... -->) and at api.php?r=health, so after
uploading you can confirm the live site is the build you just made:
    curl -s https://YOUR-SITE/api.php?r=health | grep <build id>
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deploy"


def git_hash() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "nogit"


def main() -> int:
    build = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + git_hash()
    if OUT.exists():
        shutil.rmtree(OUT)
    app_dst, pub_dst = OUT / "ukpp_app", OUT / "public_html"
    shutil.copytree(ROOT / "site" / "app", app_dst,
                    ignore=shutil.ignore_patterns("config.php", "__pycache__"))   # never ship real secrets
    shutil.copytree(ROOT / "db" / "migrations", app_dst / "migrations")
    shutil.copytree(ROOT / "site" / "public_html", pub_dst)
    (app_dst / "build.php").write_text(f"<?php\nreturn '{build}';\n", encoding="utf-8")
    zpath = OUT / f"ukpp-deploy-{build}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for base in (app_dst, pub_dst):
            for f in base.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(OUT).as_posix())
    print(f"build    : {build}")
    print(f"bundle   : {zpath}")
    print("sentinel : curl -s https://YOUR-SITE/api.php?r=health  (must show this build id)")
    if not (ROOT / "site" / "app" / "private" / "config.php").exists():
        print("reminder : create ~/ukpp_app/private/config.php on the server from config.example.php")
    return 0


if __name__ == "__main__":
    sys.exit(main())

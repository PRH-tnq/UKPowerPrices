# Deploy checklist — Krystal (cPanel, PHP 8.1+, MariaDB)

> **Current setup: local portal.** The portal runs on your PC and only the database is on Krystal — follow
> [LOCAL_PORTAL.md](LOCAL_PORTAL.md). This checklist is for the alternative: hosting the site on Krystal.

Order matters: **database and migrations first, then PHP, then the first sync.**

## One-time setup

1. **Create the database** — cPanel → *Manage My Databases* (or *MySQL Database Wizard*):
   - database `CPANELUSER_ukpp`, user `CPANELUSER_ukpp`, strong password, **ALL PRIVILEGES**.
2. **PHP version** — cPanel → *Select PHP Version*: 8.1 or newer, with `pdo_mysql`, `mbstring`, `zlib` enabled.
3. **Choose where the site lives** — a subdomain such as `power.yourdomain.uk` (cPanel → *Domains*) is
   cleanest; its document root is the `public_html` destination below. A sub-folder of your main site works too.
4. **Build the bundle** on your PC (from the project folder):
   `python tools\build_deploy.py` → `deploy\ukpp-deploy-<build>.zip`, and note the **build id** it prints.
5. **Upload** (File Manager → Upload, then Extract; or SFTP):
   - `deploy/ukpp_app/` → `/home/CPANELUSER/ukpp_app/` (**above** the webroot, never inside public_html)
   - `deploy/public_html/` → the site's document root
6. **Server config** — copy `ukpp_app/private/config.example.php` to `ukpp_app/private/config.php` and set:
   - `db` credentials from step 1;
   - `ingest_token`: run `php -r "echo bin2hex(random_bytes(32)), PHP_EOL;"` in cPanel Terminal;
   - `auth.users`: `php -r "echo password_hash('your-password', PASSWORD_DEFAULT), PHP_EOL;"`.
   - Set permissions on `config.php` to 600.
7. **Migrations** — cPanel → *Terminal*:
   ```
   cd ~/ukpp_app && /usr/local/bin/php cli/migrate.php
   ```
   Expect `Done: 001_core, 002_projects, 003_analytics`. Running it again prints `Nothing to do`.
8. **Sentinel check** —
   ```
   curl -s https://YOUR-SITE/api.php?r=health
   ```
   must show `"build":"<the build id from step 4>"`. Also view the page source: `<!-- ukpp-build: ... -->`.
9. **HTTPS** — cPanel → *SSL/TLS Status* → run AutoSSL for the domain/subdomain.
10. **First sync from your PC** — put the endpoint and token in `pipeline\config.toml`, then
    `python -m ukpp probe` (the "Ingest endpoint" line must say ok) and `python -m ukpp sync --full`.
11. **Sign in** at the site and open **Data sources** to confirm jobs and coverage.

## Every later deploy

1. Commit and push to GitHub first.
2. If the change adds a migration: upload `ukpp_app/migrations/` and run `php cli/migrate.php` **before** uploading PHP that reads new columns.
3. `python tools\build_deploy.py`, upload the changed folders.
4. Sentinel: `curl -s https://YOUR-SITE/api.php?r=health | grep <new build id>`.
5. If Cloudflare is in front: purge cache for `/assets/*`. Asset URLs carry `?v=<version>`; bump `UKPP_VERSION` in `ukpp_app/bootstrap.php` when JS/CSS change.

## Optional: direct MySQL sync instead of HTTPS

cPanel → *Remote MySQL* → add your PC's public IP. In `config.toml`: `mode = "direct"` and
`url = "mysql+pymysql://CPANELUSER_ukpp:PASSWORD@YOUR-SERVER-HOSTNAME:3306/CPANELUSER_ukpp?charset=utf8mb4"`.
A home IP that changes breaks this, which is why HTTPS is the default.

## Sizing guide

| Data | Rows | Approx. size |
|---|---|---|
| Daily observations (prices, fundamentals, rollups) | 1–3 million | 150–400 MB |
| Projects + milestones + attributes (GEM full set) | ~200k + 500k + 2m | 300–600 MB |
| Half-hourly GB prices (if `sync_half_hourly = true`) | ~450k per series | ~60 MB per series |

Check your plan's database quota before enabling half-hourly sync.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `application folder not found` | `ukpp_app` not beside `public_html`; set `UKPP_APP_DIR` or edit `public_html/paths.php` |
| Ingest `401 Unauthorised` | Token mismatch, or the host strips `Authorization` — the shipped `.htaccess` restores it; check it uploaded (dotfiles are hidden in File Manager) |
| Ingest `413` | Lower `batch_rows` in `config.toml` or raise `post_max_size` in `.user.ini` |
| Server is missing migrations | Run `php cli/migrate.php` before syncing |
| UI change not visible after deploy | Purge Cloudflare and browser cache; confirm the build id via the health endpoint |

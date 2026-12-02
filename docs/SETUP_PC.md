# Pipeline setup on your PC (Windows 11, Anaconda)

The pipeline runs on your PC because it pulls millions of half-hourly rows and fits statistics that shared
hosting would throttle. It keeps a local parquet "lake" under `data/` and pushes clean tables to Krystal.

## 1. Python environment

Open **Anaconda Prompt**:

```bat
cd C:\Users\philh\Documents\UKPowerPrices\pipeline
conda create -n ukpp python=3.11 -y
conda activate ukpp
pip install -r requirements.txt
```

## 2. Configuration

```bat
copy config.example.toml config.toml
notepad config.toml
```

Set at least:

- `[sync] mode = "direct"` and `[sync.direct] url = ""` — writes to the Krystal database through the SSH tunnel
  configured in `local.settings.json` ([LOCAL_PORTAL.md](LOCAL_PORTAL.md)). Open the tunnel first with
  `..\ukpp-local.bat tunnel up`; `run_daily.bat` does that itself.
- (Hosted-site setup only: `mode = "https"` with `[sync.https] endpoint` and `token`.)
- `[api_keys] eia` — optional (free key at eia.gov/opendata); FRED already supplies Brent, WTI and Henry Hub.
- `[projects] focus_countries` — countries that get their own daily capacity series.

`config.toml` is git-ignored. Never commit it.

## 3. First run

```bat
python -m ukpp init          :: creates data\inbox\... folders with README files
python -m ukpp probe         :: checks every API answers; shows which Elexon endpoint forms work
python -m ukpp fetch         :: full history. Expect 2–4 hours the first time (25 years of half-hourly prices)
```

`fetch` is resumable: interrupt it and run it again and it continues from the last stored date.
Run part of it with `--only fred` or `--only elexon_mid`, or `--since 2015-01-01`.

Then add the file-based sources ([DATA_SOURCES.md](DATA_SOURCES.md) explains where to get each one):

```bat
python -m ukpp import-files    :: data\inbox\manual\*.csv and data\inbox\ons\*.xlsx
python -m ukpp load-projects   :: data\inbox\repd, gem, eia860
python -m ukpp reserves        :: data\inbox\reserves\*.csv
python -m ukpp rollup          :: daily capacity and reserves series
python -m ukpp derive          :: Brent in GBP, SAP in GBP/MWh, clean spark spread
python -m ukpp correlate       :: writes data\reports\analysis\<run>\top_correlations.csv
python -m ukpp sync            :: pushes everything that changed to Krystal (tunnel must be open)
```

Use `python -m ukpp sync --full` after rebuilding the database on the server.

## 4. Schedule the daily run

Task Scheduler → Create Task:

- **Trigger:** daily at 07:30. Elexon publishes the previous day overnight; ERA5 weather lags about 5 days.
- **Action:** `C:\Users\philh\Documents\UKPowerPrices\pipeline\run_daily.bat`, Start in = the `pipeline` folder.
- **Settings:** "Run whether user is logged on or not"; "Wake the computer to run this task".

`daily` refreshes prices, imports files, derives series and syncs. On Mondays it also reloads projects,
rebuilds rollups and reruns the correlation scan. Logs: `data\reports\logs\pipeline.log`. Job results
also appear on the site's **Data sources** page.

## 5. Test without the internet

`python tests\run_e2e.py C:\temp\ukpp-test` builds a synthetic world with planted relationships, runs the
whole pipeline against it, and checks the correlation engine finds the real drivers and rejects a decoy.
Add `--sync https --endpoint ... --token ...` to test the upload against a staging copy of the site.

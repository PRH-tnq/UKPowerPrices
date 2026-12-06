# Local portal + Krystal database

The data lives in a MySQL database on Krystal. The portal runs only on your PC and nothing on Krystal is
reachable from the web: no pages, no login screen, no API.

```
Your PC                                                     Krystal (cPanel)
browser -> http://127.0.0.1:8088 -> PHP portal --+
                                                 +- SSH tunnel (port 722, encrypted) -> MySQL (localhost:3306)
python pipeline (sync, daily) -------------------+
```

Everything secret lives in one file, `local.settings.json` in the project root. Git ignores it.

You only do steps 1–7 once. Then you just double-click **Start Portal.bat**.

---

## 1. Install PHP on your PC

1. Go to **windows.php.net/download** and download the latest **PHP 8.3 or 8.4**, **VS17 x64 Thread Safe**, **Zip**.
2. Extract it to `C:\php`, so that `C:\php\php.exe` exists.
3. If `php.exe` complains about a missing `VCRUNTIME140.dll`, install the **Microsoft Visual C++ Redistributable (x64)**.

You don't need to edit `php.ini`. The launcher loads `pdo_mysql`, `mbstring` and `openssl` itself.

## 2. Switch on SSH for your Krystal package

Krystal **Client Area** → **My Products & Services** → your hosting package → **Enable SSH**.
SSH on Krystal uses **port 722**.

Find your **server hostname** in cPanel's right-hand **General Information / Server Information** panel, or in
your Krystal welcome email. Don't use a domain that goes through Cloudflare (orange cloud): Cloudflare doesn't
carry SSH. The server's **Shared IP Address** in the same panel always works. Your **SSH username** is your
**cPanel username**.

## 3. Create an SSH key and authorise it in cPanel

In PowerShell:

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\krystal_ed25519"
```

Press Enter twice to set no passphrase. The tunnel opens in the background and can't ask you for one.
Anyone who gets this file onto another machine can log in to your hosting account, so keep it only on this PC.
If you prefer a passphrase, set one and load the key into Windows' ssh-agent each session (see the end of this page).

Show the **public** half and copy it:

```powershell
Get-Content "$env:USERPROFILE\.ssh\krystal_ed25519.pub"
```

In cPanel, go to **Security → SSH Access → Manage SSH Keys → Import Key**:
- Name: `krystal_ed25519`
- Paste the public key into the **public key** box. Leave the private key box empty.
- Click **Import**, go back, then **Manage** next to the key → **Authorize**.

Test it (type `yes` the first time when asked to trust the server):

```powershell
ssh -m hmac-sha2-512 -p 722 -i "$env:USERPROFILE\.ssh\krystal_ed25519" CPANELUSER@SERVER-IP-OR-HOSTNAME
```

You should land at a shell prompt. Type `exit`.

## 4. Create the database in cPanel

**Databases → Manage My Databases**:

1. **Create New Database**: `ukpp`. cPanel prefixes it with your account name, e.g. `CPANELUSER_ukpp`.
2. **MySQL Users → Add New User**: username `ukpp` (becomes `CPANELUSER_ukpp`). Use **Password Generator**
   and copy the password somewhere safe.
3. **Add User To Database**: choose that user and database → **ALL PRIVILEGES** → **Make Changes**.

You don't need Remote Database Access: the tunnel connects from inside the server.

## 5. Fill in `local.settings.json`

In the project folder, copy `local.settings.example.json` to `local.settings.json` and edit it:

| Setting | Value |
|---|---|
| `ssh.host` | server hostname from step 2 |
| `ssh.user` | your cPanel username |
| `database.name` / `database.user` | the full prefixed names from step 4 |
| `database.password` | the password from step 4 |
| `portal.php_path` | `C:/php/php.exe` |

Use **forward slashes** in paths. Notepad is fine.

## 6. Check everything

In a terminal in the project folder:

```powershell
.\ukpp-local.bat check
```

Each line should say `[ok]`. Failures come with the fix. The commonest ones:

| Message | Fix |
|---|---|
| `Corrupted MAC on input` | Keep `"options": ["MACs=hmac-sha2-512"]` under `ssh` in local.settings.json (Windows OpenSSH quirk); add `-m hmac-sha2-512` when testing ssh by hand |
| `Shell access is not enabled on your account!` | SSH is off for the package: Krystal Client Area → My Products & Services → Enable SSH (or ask support) |
| `Permission denied (publickey)` | Key not authorised in cPanel (step 3), or wrong `ssh.user` |
| `timed out` / `Connection refused` on SSH | SSH not enabled (step 2), wrong `ssh.host`, or port 722 blocked by your network |
| `Access denied for user '...'@'127.0.0.1'` | If the password is right: cPanel → **Remote Database Access** → add `127.0.0.1` |
| `Unknown database` | `database.name` needs the cPanel prefix |
| `administratively prohibited` | The server refused the tunnel. Ask Krystal support to allow SSH port forwarding to MySQL for your account |

## 7. Create the tables

```powershell
.\ukpp-local.bat migrate
```

Expect `Done: 001_core, 002_projects, 003_analytics`. Running it again prints `Nothing to do`.

---

## Daily use

- **Update everything:** the **Update all data** button (top of Overview, and on the Forecast page) runs every
  feed, the news, the forecast and the sync in a minimised window (`pipeline\run_refresh.bat`). The button shows
  each step as it runs and reloads the page when it finishes. Progress is in `data\run\refresh_status.json` and the
  output in `data\run\refresh.log`. Only one update runs at a time. To switch the button off, set
  `"allow_refresh": false` under `portal` in local.settings.json.
- **Open the portal:** double-click **Start Portal.bat**. Your browser opens `http://127.0.0.1:8088`; press
  Enter in the black window to stop it. If you closed the window instead, run `.\ukpp-local.bat stop`.
- **Load data:** in `pipeline\config.toml` keep `[sync] mode = "direct"` and `[sync.direct] url = ""`. Then:
  ```powershell
  .\ukpp-local.bat tunnel up
  cd pipeline
  python -m ukpp probe      # the "Database:" line should say ok
  python -m ukpp sync --full
  cd ..
  .\ukpp-local.bat tunnel down
  ```
- **Scheduled runs:** `pipeline\run_daily.bat` opens and closes the tunnel itself.

## Notes

- **Database size:** with every GEM tracker, 26 years of EIA-860 and the REPD, the project tables take about 650 MB,
  plus roughly 100 MB of prices and series. Check your Krystal plan's database allowance in cPanel (**MySQL Databases**
  shows each database's size). The first full sync over the tunnel takes 15–30 minutes; later syncs send only changes.
- **After pulling new code,** run `.\ukpp-local.bat migrate` once. It applies any new database migrations, such as
  004 (indexes), 005 (forecasting-test results) and 006 (price forecasts and news).

- **Speed:** every page queries the database across the internet, so expect one to three seconds per view.
- **Security:** the portal listens only on `127.0.0.1`, so other devices can't reach it. If you want a
  password anyway, make a hash with `C:\php\php.exe -r "echo password_hash('your-password', PASSWORD_DEFAULT);"`,
  then in `local.settings.json` set `"require_login": true` and `"users": {"phil": "<the hash>"}` under `portal`.
- **Passphrase-protected key:** run once as administrator:
  `Get-Service ssh-agent | Set-Service -StartupType Automatic; Start-Service ssh-agent`.
  Then once per Windows login: `ssh-add "$env:USERPROFILE\.ssh\krystal_ed25519"`.
- **Hosted alternative:** the site can still be uploaded to Krystal instead (DEPLOY_CHECKLIST.md). Don't run both
  against the same database unless you mean to.

## Daily update (Windows Task Scheduler)

Double-click `install_schedule.bat` once. It registers the task "UK Power Prices daily update", which runs
`tools\local\scheduled_update.ps1` every day at 17:30 (PC clock): the same update as the portal's **Update all data**
button, shown in the portal as it runs. It runs as you while you are signed in; if the PC was off or asleep it runs
as soon as possible afterwards, and it skips a day when an update started from the portal is still going.
Starts and finishes are noted in `data\run\scheduled_update.log`.

    install_schedule 16:00      change the time
    install_schedule remove     remove the task

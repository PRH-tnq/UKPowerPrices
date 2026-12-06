<#
  UK Power Prices - the daily scheduled update (installed by install_schedule.bat).

  Runs pipeline\run_refresh.bat, exactly what the portal's "Update all data" button runs: it opens the SSH tunnel
  to the Krystal database, updates every feed, the forecast and the outlook, syncs, and closes the tunnel.
  Progress shows in the portal as usual (data\run\refresh_status.json); output goes to data\run\refresh.log.
  Skips the run when an update started from the portal is still going.
#>
$ErrorActionPreference = 'Stop'
$Root   = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$Status = Join-Path $Root 'data\run\refresh_status.json'
$Log    = Join-Path $Root 'data\run\scheduled_update.log'
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\run') | Out-Null

function Note([string]$msg) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" | Add-Content -Path $Log }

if (Test-Path $Status) {
    try {
        $s = Get-Content $Status -Raw | ConvertFrom-Json
        $age = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [int64]$s.updated_ts
        if (($s.state -eq 'running' -or $s.state -eq 'starting') -and $age -lt 5400) {
            Note "skipped: an update is already running (last progress $age s ago)"
            exit 0
        }
    } catch { }
}

# mark the run as starting so the portal shows it and its button does not start a second one
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$json = @{ state = 'starting'; started_ts = $now; updated_ts = $now; finished_ts = $null;
           message = 'Starting (scheduled)...'; steps = @() } | ConvertTo-Json
[IO.File]::WriteAllText($Status, $json)             # no byte-order mark: the portal reads this file as JSON

Note 'started'
& cmd.exe /c "`"$(Join-Path $Root 'pipeline\run_refresh.bat')`""
Note "finished with exit code $LASTEXITCODE"
exit $LASTEXITCODE

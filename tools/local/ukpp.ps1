<#
.SYNOPSIS
  UK Power Prices - local portal and SSH tunnel to the Krystal database.

.DESCRIPTION
  The portal (PHP) runs only on this PC at http://127.0.0.1:8088. The data lives in MySQL on
  Krystal, reached through an encrypted SSH tunnel (127.0.0.1:3307 -> Krystal localhost:3306).
  All settings and secrets come from local.settings.json in the project root (git-ignored).

.EXAMPLE
  ukpp-local.bat check          check PHP, SSH key, tunnel and database login
  ukpp-local.bat migrate        create or update the tables in the Krystal database
  ukpp-local.bat portal         open the portal (same as double-clicking "Start Portal.bat")
  ukpp-local.bat stop           stop a portal or tunnel left running in the background
  ukpp-local.bat tunnel up      open the tunnel only (e.g. before python -m ukpp sync)
  ukpp-local.bat tunnel down    close the tunnel
  ukpp-local.bat tunnel status
#>
param(
    [Parameter(Position = 0)][ValidateSet('check', 'migrate', 'portal', 'stop', 'tunnel', 'help')][string]$Command = 'help',
    [Parameter(Position = 1)][string]$Action = 'status',
    [string]$Owner = 'manual'
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 is the target: no ?? / ?: operators, ASCII-only file.

$Root         = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$SettingsFile = Join-Path $Root 'local.settings.json'
$RunDir       = Join-Path $Root 'data\run'
$LogDir       = Join-Path $Root 'data\logs'
$TunnelPid    = Join-Path $RunDir 'tunnel.pid'
$PortalPid    = Join-Path $RunDir 'portal.pid'
$LocalConfig  = Join-Path $Root 'site\app\private\config.local.php'

function Say([string]$m, [string]$c = 'Gray') { Write-Host $m -ForegroundColor $c }
function Pass([string]$m) { Write-Host "  [ok]   $m" -ForegroundColor Green }
function Fail([string]$m, [string]$fix) {
    Write-Host "  [fail] $m" -ForegroundColor Red
    if ($fix) { Write-Host "         $fix" -ForegroundColor Yellow }
}

function Val($obj, [string]$name, $default) {
    if ($null -ne $obj -and ($obj.PSObject.Properties.Name -contains $name)) {
        $v = $obj.$name
        if ($null -ne $v -and "$v" -ne '') { return $v }
    }
    return $default
}
function Expand-PathSetting([string]$p) {
    if (-not $p) { return '' }
    return [Environment]::ExpandEnvironmentVariables($p).Replace('/', '\')
}
function Quote-Arg([string]$a) {
    if ($a -match '[\s"]') { return '"' + $a.Replace('"', '\"') + '"' }
    return $a
}
function Join-Args([string[]]$list) { return (($list | ForEach-Object { Quote-Arg $_ }) -join ' ') }

function Get-Settings {
    if (-not (Test-Path $SettingsFile)) {
        throw "local.settings.json not found in $Root. Copy local.settings.example.json to local.settings.json and fill it in."
    }
    try { $s = Get-Content $SettingsFile -Raw | ConvertFrom-Json }
    catch { throw "local.settings.json is not valid JSON: $($_.Exception.Message). Use forward slashes in paths, e.g. C:/php/php.exe" }
    foreach ($k in @('ssh', 'database')) {
        if (-not ($s.PSObject.Properties.Name -contains $k)) { throw "local.settings.json has no '$k' section." }
    }
    return $s
}

function Test-Port([int]$port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $c.BeginConnect('127.0.0.1', $port, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne(700)) { return $false }
        $c.EndConnect($ar)
        return $true
    } catch { return $false } finally { $c.Close() }
}

function Read-PidFile([string]$file) {
    if (-not (Test-Path $file)) { return $null }
    $parts = ((Get-Content $file -Raw).Trim()) -split '\s+'
    return @{ Id = [int]$parts[0]; Owner = $(if ($parts.Count -gt 1) { $parts[1] } else { 'manual' }) }
}

function Stop-FromPidFile([string]$file, [string]$expectName) {
    $p = Read-PidFile $file
    if ($null -eq $p) { return $false }
    $proc = Get-Process -Id $p.Id -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -eq $expectName) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    Remove-Item $file -Force -ErrorAction SilentlyContinue
    return $true
}

# ------------------------------------------------------------------ tunnel
function Get-TunnelSpec($s) {
    $ssh = $s.ssh
    $t = Val $s 'tunnel' $null
    $spec = @{
        LocalPort  = [int](Val $t 'local_port' 3307)
        RemoteHost = [string](Val $t 'remote_host' 'localhost')
        RemotePort = [int](Val $t 'remote_port' 3306)
        SshPort    = [int](Val $ssh 'port' 722)
        Key        = Expand-PathSetting ([string](Val $ssh 'key_file' '%USERPROFILE%/.ssh/krystal_ed25519'))
        Target     = "$(Val $ssh 'user' '')@$(Val $ssh 'host' '')"
    }
    $spec.Args = @('-N', '-L', "127.0.0.1:$($spec.LocalPort):$($spec.RemoteHost):$($spec.RemotePort)",
        '-p', "$($spec.SshPort)", '-i', $spec.Key,
        '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
        '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'IdentitiesOnly=yes',
        $spec.Target)
    # Extra ssh -o options from local.settings.json, e.g. "MACs=hmac-sha2-512" (fixes "Corrupted MAC on
    # input" between Windows OpenSSH and some servers). Inserted before the target.
    $extra = @(Val $ssh 'options' @())
    if ($extra.Count -gt 0) {
        $opts = @()
        foreach ($o in $extra) { if ("$o" -ne '') { $opts += @('-o', "$o") } }
        $spec.Args = $spec.Args[0..($spec.Args.Count - 2)] + $opts + @($spec.Target)
    }
    return $spec
}

function Start-Tunnel($s, [string]$owner) {
    $t = Get-TunnelSpec $s
    if (Test-Port $t.LocalPort) { return 'already' }
    if ($t.Target -match 'YOUR-') { throw 'Fill in ssh.host and ssh.user in local.settings.json.' }
    $ssh = Get-Command ssh.exe -ErrorAction SilentlyContinue
    if (-not $ssh) { throw 'ssh.exe not found. Install it: Settings > System > Optional features > Add > OpenSSH Client.' }
    if (-not (Test-Path $t.Key)) { throw "SSH key not found: $($t.Key). See docs/LOCAL_PORTAL.md, step 3." }
    New-Item -ItemType Directory -Force -Path $RunDir, $LogDir | Out-Null
    $err = Join-Path $LogDir 'tunnel.err.log'
    $p = Start-Process -FilePath $ssh.Source -ArgumentList (Join-Args $t.Args) -WindowStyle Hidden -PassThru `
        -RedirectStandardError $err -RedirectStandardOutput (Join-Path $LogDir 'tunnel.out.log')
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Port $t.LocalPort) {
            "$($p.Id) $owner" | Set-Content -Path $TunnelPid -Encoding ASCII
            return 'started'
        }
        if ($p.HasExited) { break }
    }
    if (-not $p.HasExited) { try { $p.Kill() } catch { } }
    $msg = ''
    if (Test-Path $err) { $msg = (Get-Content $err -Raw) }
    if ($msg -match 'Permission denied') { $msg += ' -> the public key is not authorised in cPanel (SSH Access > Manage SSH Keys > Manage > Authorize), or ssh.user is wrong.' }
    elseif ($msg -match 'timed out|Connection refused|Could not resolve') { $msg += ' -> check ssh.host, that SSH is enabled for your package in the Krystal Client Area, and port 722.' }
    elseif ($msg -match 'forwarding|administratively prohibited') { $msg += ' -> the server refused port forwarding. Ask Krystal support to allow SSH TCP forwarding for MySQL.' }
    throw "SSH tunnel did not open. $msg"
}

function Stop-Tunnel([string]$owner) {
    $p = Read-PidFile $TunnelPid
    if ($null -eq $p) { return 'none' }
    if ($owner -ne 'manual' -and $p.Owner -ne $owner) { return 'kept' }   # someone else's tunnel
    [void](Stop-FromPidFile $TunnelPid 'ssh')
    return 'stopped'
}

# ------------------------------------------------------------------ PHP
function Get-Php($s) {
    $portal = Val $s 'portal' $null
    $exe = Expand-PathSetting ([string](Val $portal 'php_path' ''))
    if (-not $exe -or -not (Test-Path $exe)) {
        $c = Get-Command php.exe -ErrorAction SilentlyContinue
        if ($c) { $exe = $c.Source } else { throw 'PHP not found. Install it (docs/LOCAL_PORTAL.md, step 1) and set portal.php_path in local.settings.json.' }
    }
    $ver = (Get-NativeOutput $exe @('-r', 'echo PHP_VERSION;')).Trim()
    if ($ver -notmatch '^\d+\.\d+') { throw "PHP at $exe did not run. Install the Microsoft Visual C++ Redistributable (x64) and try again." }
    if ([version]($ver -replace '[^0-9.].*$', '') -lt [version]'8.1') { throw "PHP $ver is too old; version 8.1 or newer is needed." }
    # Load the extensions the portal needs without requiring a php.ini.
    $flags = @('-d', 'memory_limit=512M')
    $mods = Get-NativeOutput $exe @('-m')
    $missing = @('pdo_mysql', 'mbstring', 'openssl') | Where-Object { $mods -notmatch "(?im)^$_\s*$" }
    if ($missing) {
        $flags += @('-d', ('extension_dir=' + (Join-Path (Split-Path $exe -Parent) 'ext')))
        foreach ($m in $missing) { $flags += @('-d', "extension=$m") }
        $mods = Get-NativeOutput $exe ($flags + @('-m'))
        foreach ($m in @('pdo_mysql', 'mbstring')) {
            if ($mods -notmatch "(?im)^$m\s*$") { throw "PHP extension $m could not be loaded from $(Split-Path $exe -Parent)\ext. Use the PHP Windows zip (Thread Safe, x64)." }
        }
    }
    return @{ Exe = $exe; Version = $ver; Flags = $flags }
}

# Native calls run with ErrorActionPreference=Continue: in Windows PowerShell 5.1, stderr output
# from a native program would otherwise be raised as a terminating error.
function Invoke-PhpCapture($php, [string[]]$phpArgs) {
    $ErrorActionPreference = 'Continue'
    $env:UKPP_CONFIG = $LocalConfig
    $out = & $php.Exe @($php.Flags + $phpArgs) 2>&1 | ForEach-Object { "$_" }
    return @{ Out = @($out); Code = $LASTEXITCODE }
}
function Invoke-PhpLive($php, [string[]]$phpArgs) {
    $ErrorActionPreference = 'Continue'
    $env:UKPP_CONFIG = $LocalConfig
    & $php.Exe @($php.Flags + $phpArgs) 2>&1 | ForEach-Object { Write-Host "$_" }
    return $LASTEXITCODE
}
function Get-NativeOutput([string]$exe, [string[]]$a) {
    $ErrorActionPreference = 'Continue'
    return ((& $exe @a 2>&1 | ForEach-Object { "$_" }) -join "`n")
}

# ------------------------------------------------------------------ commands
function Do-Check {
    Say "`nUK Power Prices - local setup check`n" 'Cyan'
    $okAll = $true
    try { $s = Get-Settings; Pass "settings file: $SettingsFile" }
    catch { Fail $_.Exception.Message ''; return 1 }
    $placeholders = (Get-Content $SettingsFile -Raw) -match 'YOUR-|PASTE-'
    if ($placeholders) { Fail 'local.settings.json still contains YOUR-... or PASTE-... placeholders' 'Replace them with your Krystal details.'; $okAll = $false }

    $php = $null
    try { $php = Get-Php $s; Pass "PHP $($php.Version) with pdo_mysql and mbstring ($($php.Exe))" }
    catch { Fail $_.Exception.Message ''; $okAll = $false }

    $ssh = Get-Command ssh.exe -ErrorAction SilentlyContinue
    if ($ssh) { Pass "ssh client: $($ssh.Source)" } else { Fail 'ssh.exe not found' 'Settings > System > Optional features > Add > OpenSSH Client'; $okAll = $false }
    $t = Get-TunnelSpec $s
    if (Test-Path $t.Key) { Pass "SSH key: $($t.Key)" } else { Fail "SSH key not found: $($t.Key)" 'Create it with: ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\krystal_ed25519"'; $okAll = $false }

    $state = $null
    try { $state = Start-Tunnel $s 'check'; Pass "tunnel 127.0.0.1:$($t.LocalPort) -> $($t.Target):$($t.SshPort) ($state)" }
    catch { Fail $_.Exception.Message ''; return 1 }
    try {
        if ($php) {
            $r = Invoke-PhpCapture $php @((Join-Path $PSScriptRoot 'dbcheck.php'))
            $out = $r.Out
            if ($r.Code -eq 0) {
                $info = @{}; foreach ($l in $out) { $kv = "$l" -split '=', 2; if ($kv.Count -eq 2) { $info[$kv[0]] = $kv[1] } }
                Pass "database login ok: $($s.database.name) on MariaDB/MySQL $($info['server'])"
                if ([int]$info['tables'] -eq 0) { Say "         The database is empty. Next: ukpp-local.bat migrate" 'Yellow' }
                else {
                    Pass "tables: $($info['tables']); migrations applied: $($info['migrations'])"
                    if ($info.ContainsKey('observations')) { Say "         observations: $($info['observations']); projects: $($info['projects'])" }
                }
            } else {
                $txt = ($out | Out-String).Trim()
                $fix = ''
                if ($txt -match "Access denied for user '[^']+'@'([^']+)'") {
                    $fix = "Check database.user and database.password. If they are right, add '$($Matches[1])' in cPanel > Remote Database Access (MySQL sees tunnel connections as coming from that host)."
                } elseif ($txt -match 'Unknown database') { $fix = 'database.name must include your cPanel prefix, e.g. youruser_ukpp.' }
                Fail "database login failed: $txt" $fix
                $okAll = $false
            }
        }
    } finally {
        if ($state -eq 'started') { [void](Stop-Tunnel 'check') }
    }
    if ($okAll) { Say "`nAll checks passed." 'Green'; return 0 }
    Say "`nFix the items marked [fail] and run the check again." 'Yellow'
    return 1
}

function Do-Migrate {
    $s = Get-Settings
    $php = Get-Php $s
    $state = Start-Tunnel $s 'migrate'
    try {
        Say "Applying migrations to $($s.database.name) on Krystal..." 'Cyan'
        $rc = Invoke-PhpLive $php @((Join-Path $Root 'site\app\cli\migrate.php'))
        if ($rc -ne 0) { throw "migration failed (exit $rc)" }
        return 0
    } finally {
        if ($state -eq 'started') { [void](Stop-Tunnel 'migrate') }
    }
}

function Do-Portal {
    $s = Get-Settings
    $php = Get-Php $s
    $portal = Val $s 'portal' $null
    $port = [int](Val $portal 'port' 8088)
    $url = "http://127.0.0.1:$port/"
    $tstate = Start-Tunnel $s 'portal'
    if (Test-Port $port) {
        Say "The portal is already running: $url" 'Green'
        Start-Process $url
        return 0
    }
    New-Item -ItemType Directory -Force -Path $LogDir, $RunDir, (Join-Path $Root 'data\sessions') | Out-Null
    $env:UKPP_CONFIG = $LocalConfig
    $docroot = Join-Path $Root 'site\public_html'
    $phpArgs = $php.Flags + @('-d', ('session.save_path=' + (Join-Path $Root 'data\sessions')),
        '-S', "127.0.0.1:$port", '-t', $docroot)
    $log = Join-Path $LogDir 'php-server.log'
    $proc = Start-Process -FilePath $php.Exe -ArgumentList (Join-Args $phpArgs) -WindowStyle Hidden -PassThru `
        -RedirectStandardError $log -RedirectStandardOutput (Join-Path $LogDir 'php-server.out.log')
    try {
        $up = $false
        for ($i = 0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 300; if (Test-Port $port) { $up = $true; break }; if ($proc.HasExited) { break } }
        if (-not $up) {
            $txt = ''; if (Test-Path $log) { $txt = Get-Content $log -Raw }
            throw "PHP server did not start. $txt"
        }
        "$($proc.Id) portal" | Set-Content -Path $PortalPid -Encoding ASCII
        Start-Process $url
        Say "`nUK Power Prices portal is running at $url" 'Green'
        Say "Database: $($s.database.name) on Krystal, through the SSH tunnel."
        Say "Logs: data\logs\php-server.log`n"
        [void](Read-Host 'Press Enter to stop the portal')
    } finally {
        if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
        Remove-Item $PortalPid -Force -ErrorAction SilentlyContinue
        if ($tstate -eq 'started') { [void](Stop-Tunnel 'portal') }
        Say 'Portal stopped.'
    }
    return 0
}

function Do-Stop {
    $a = Stop-FromPidFile $PortalPid 'php'
    $b = Stop-Tunnel 'manual'
    Say ("portal: " + $(if ($a) { 'stopped' } else { 'not running' }) + "; tunnel: $b")
    return 0
}

function Do-Tunnel([string]$action, [string]$owner) {
    $s = Get-Settings
    $t = Get-TunnelSpec $s
    switch ($action) {
        'up'     { $r = Start-Tunnel $s $owner; Say "tunnel $r on 127.0.0.1:$($t.LocalPort)"; return 0 }
        'down'   { $r = Stop-Tunnel $owner; Say "tunnel $r"; return 0 }
        'status' {
            if (Test-Port $t.LocalPort) { $p = Read-PidFile $TunnelPid; $who = 'unknown'; if ($p) { $who = $p.Owner }; Say "tunnel open on 127.0.0.1:$($t.LocalPort) (opened by: $who)" 'Green'; return 0 }
            Say "tunnel closed" 'Yellow'; return 1
        }
        default  { throw "Unknown tunnel action '$action'. Use up, down or status." }
    }
}

try {
    switch ($Command) {
        'check'   { exit (Do-Check) }
        'migrate' { exit (Do-Migrate) }
        'portal'  { exit (Do-Portal) }
        'stop'    { exit (Do-Stop) }
        'tunnel'  { exit (Do-Tunnel $Action $Owner) }
        default   { Get-Help $PSCommandPath -Examples; exit 0 }
    }
} catch {
    Write-Host "`nError: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

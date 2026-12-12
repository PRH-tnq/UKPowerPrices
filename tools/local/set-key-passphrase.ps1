# Put a passphrase on the SSH key used for the Krystal database tunnel, then load the key into the
# Windows SSH agent so the tunnel, the Update button and the daily run keep working without asking.
#
# The passphrase is typed into a dialog box (some terminals do not pass typing through to ssh-keygen's
# prompt). It is handed straight to ssh-keygen and ssh-add and is not saved anywhere.
#
# Run:  powershell -ExecutionPolicy Bypass -File tools\local\set-key-passphrase.ps1
# Use -KeyFile to point at another key, e.g. when setting up a second PC.
param([string]$KeyFile = "$env:USERPROFILE\.ssh\krystal_ed25519")

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$keygen = 'C:\WINDOWS\System32\OpenSSH\ssh-keygen.exe'
$sshadd = 'C:\WINDOWS\System32\OpenSSH\ssh-add.exe'

function Show-Message([string]$text, [string]$icon = 'Information') {
    [void][System.Windows.Forms.MessageBox]::Show($text, 'UKPP SSH key', 'OK', $icon)
}

# Quote one argument the way Windows programs (the C runtime) read it back.
function Format-Argument([string]$s) {
    $out = '"'; $bs = 0
    foreach ($ch in $s.ToCharArray()) {
        if ($ch -eq '\') { $bs++; continue }
        if ($ch -eq '"') { $out += ('\' * (2 * $bs + 1)) + '"' } else { $out += ('\' * $bs) + $ch }
        $bs = 0
    }
    return $out + ('\' * (2 * $bs)) + '"'
}

function Invoke-Tool([string]$exe, [string]$arguments, [hashtable]$envVars = @{}) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo $exe, $arguments
    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardInput = $true
    foreach ($k in $envVars.Keys) { $psi.EnvironmentVariables[$k] = $envVars[$k] }
    $p = [System.Diagnostics.Process]::Start($psi)
    $p.StandardInput.Close()
    $out = $p.StandardOutput.ReadToEnd() + $p.StandardError.ReadToEnd()
    $p.WaitForExit()
    return @{ Code = $p.ExitCode; Text = $out.Trim() }
}

function Read-Passphrase([string]$title, [string[]]$labels) {
    $f = New-Object System.Windows.Forms.Form
    $f.Text = $title; $f.FormBorderStyle = 'FixedDialog'; $f.StartPosition = 'CenterScreen'
    $f.MaximizeBox = $false; $f.MinimizeBox = $false; $f.TopMost = $true
    $f.ClientSize = New-Object System.Drawing.Size(380, (60 + 56 * $labels.Count))
    $boxes = @(); $y = 12
    foreach ($l in $labels) {
        $lab = New-Object System.Windows.Forms.Label
        $lab.Text = $l; $lab.AutoSize = $true; $lab.Location = New-Object System.Drawing.Point(12, $y)
        $f.Controls.Add($lab)
        $tb = New-Object System.Windows.Forms.TextBox
        $tb.UseSystemPasswordChar = $true; $tb.Width = 356; $tb.Location = New-Object System.Drawing.Point(12, ($y + 20))
        $f.Controls.Add($tb); $boxes += $tb; $y += 56
    }
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = 'OK'; $ok.DialogResult = 'OK'; $ok.Location = New-Object System.Drawing.Point(212, ($y + 6))
    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = 'Cancel'; $cancel.DialogResult = 'Cancel'; $cancel.Location = New-Object System.Drawing.Point(293, ($y + 6))
    $f.Controls.AddRange(@($ok, $cancel)); $f.AcceptButton = $ok; $f.CancelButton = $cancel
    $f.Add_Shown({ $f.Activate(); $boxes[0].Focus() })
    if ($f.ShowDialog() -ne 'OK') { return $null }
    return @($boxes | ForEach-Object { $_.Text })
}

if (-not (Test-Path $KeyFile)) { Show-Message "Key file not found:`n$KeyFile" 'Error'; exit 1 }
if ((Get-Service ssh-agent).Status -ne 'Running') {
    Show-Message "The Windows SSH agent service is not running. Start it (as administrator):`n`nSet-Service ssh-agent -StartupType Automatic; Start-Service ssh-agent" 'Error'; exit 1
}

# Is there a passphrase already?
$hasPass = (Invoke-Tool $keygen ("-y -P `"`" -f " + (Format-Argument $KeyFile))).Code -ne 0

if (-not $hasPass) {
    while ($true) {
        $v = Read-Passphrase 'Set a passphrase on the UKPP SSH key' @('New passphrase (at least 8 characters):', 'Type it again:')
        if ($null -eq $v) { Show-Message 'Cancelled. Nothing was changed.'; exit 1 }
        if ($v[0] -ne $v[1]) { Show-Message 'The two entries did not match. Please try again.' 'Warning'; continue }
        if ($v[0].Length -lt 8) { Show-Message 'Please use at least 8 characters.' 'Warning'; continue }
        $pass = $v[0]; break
    }
    $r = Invoke-Tool $keygen ("-p -P `"`" -N " + (Format-Argument $pass) + " -f " + (Format-Argument $KeyFile))
    if ($r.Code -ne 0) { Show-Message "Could not set the passphrase:`n$($r.Text)" 'Error'; exit 1 }
} else {
    $v = Read-Passphrase 'Load the UKPP SSH key' @('This key already has a passphrase. Type it to load the key:')
    if ($null -eq $v) { Show-Message 'Cancelled.'; exit 1 }
    $pass = $v[0]
}

# Load the key into the agent. ssh-add reads the passphrase from a helper that prints an environment
# variable set only for this one process; the helper file holds no secret and is deleted straight after.
$helper = Join-Path $env:TEMP ("ukpp-askpass-" + [guid]::NewGuid().ToString('N') + '.cmd')
Set-Content $helper '@powershell -NoProfile -Command "[Console]::Out.Write($env:UKPP_KEY_PASS)"' -Encoding ascii
try {
    $r = Invoke-Tool $sshadd (Format-Argument $KeyFile) @{ UKPP_KEY_PASS = $pass; SSH_ASKPASS = $helper; SSH_ASKPASS_REQUIRE = 'force'; DISPLAY = 'none' }
} finally {
    Remove-Item $helper -ErrorAction SilentlyContinue
    $pass = $null; $v = $null
}
if ($r.Code -ne 0) {
    Show-Message "The passphrase is set, but the key could not be loaded into the agent:`n$($r.Text)`n`nRun this script again and type the same passphrase." 'Error'; exit 1
}
Show-Message ("Done.`n`n" + $(if ($hasPass) { '' } else { "The key now has a passphrase. Keep it somewhere safe (e.g. a password manager): you need it if you ever reload the key.`n`n" }) + "The key is loaded into the Windows SSH agent, which keeps it after restarts, so the tunnel and Update button work without asking.")

<#
  Install, change or remove the daily UK Power Prices update in Windows Task Scheduler.

    install_schedule.bat              daily at 17:30 (your PC's clock)
    install_schedule.bat 16:00        daily at another time
    install_schedule.bat remove       remove the scheduled task

  17:30 in Dubai is 13:30 in the UK in winter (14:30 in British Summer Time): yesterday's GB price is final and
  tomorrow's European day-ahead prices (published about 11:00 UK time) are out. The task runs as you, only while
  you are signed in; if the PC was off or asleep at that time it runs as soon as it can afterwards.
#>
param([string]$When = '17:30')
$ErrorActionPreference = 'Stop'
$Name = 'UK Power Prices daily update'

if ($When -eq 'remove') {
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the scheduled task '$Name'."
    exit 0
}

$script = Join-Path $PSScriptRoot 'scheduled_update.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At $When
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description 'Updates every UK Power Prices feed, the forecast and the outlook, and syncs to the Krystal database (tools\local\scheduled_update.ps1).' | Out-Null

$t = Get-ScheduledTask -TaskName $Name
$next = (Get-ScheduledTaskInfo -TaskName $Name).NextRunTime
Write-Host "Scheduled '$Name' daily at $When. Next run: $next. State: $($t.State)."
Write-Host "Each run's start and finish are noted in data\run\scheduled_update.log."

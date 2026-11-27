param([switch]$Remove, [switch]$DeferStart)
$ErrorActionPreference = 'Stop'
$taskName = 'Local Clips Live Watcher'
if ($Remove) {
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output 'Live watcher disabled.'
    exit
}
$projectDir = $PSScriptRoot
$pythonExe = (& python -c 'import sys; print(sys.executable)').Trim()
$pythonHidden = Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe'
if (Test-Path -LiteralPath $pythonHidden) { $pythonExe = $pythonHidden }
$watcherScript = Join-Path $projectDir 'live_watcher.py'
$action = New-ScheduledTaskAction -Execute $pythonExe -Argument ('"' + $watcherScript + '" watch') -WorkingDirectory $projectDir
$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$triggers = @((New-ScheduledTaskTrigger -AtLogOn -User $userId))
$triggers += @(0..23 | ForEach-Object { New-ScheduledTaskTrigger -Daily -At ('{0:00}:00' -f $_) })
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 2)
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Watch public live channels and make fresh local clips.' -Force | Select-Object TaskName,State
Disable-ScheduledTask -TaskName 'Local Clips Local Clip Factory' -ErrorAction SilentlyContinue | Out-Null
if (-not $DeferStart) { Start-ScheduledTask -TaskName $taskName }

param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$taskName = 'Local Clips Local Clip Factory'
if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output 'Ночной запуск отключён. Файлы и ролики сохранены.'
    exit
}
$projectDir = $PSScriptRoot
$pythonExe = (& python -c 'import sys; print(sys.executable)').Trim()
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Python не найден' }
$pythonHidden = Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe'
if (Test-Path -LiteralPath $pythonHidden) { $pythonExe = $pythonHidden }
$nightScript = Join-Path $projectDir 'night_runner.py'
if (-not (Test-Path -LiteralPath $nightScript)) { throw 'night_runner.py не найден' }
$action = New-ScheduledTaskAction -Execute $pythonExe -Argument ('"' + $nightScript + '"') -WorkingDirectory $projectDir
$triggers = @(3, 4, 5, 6, 7, 8 | ForEach-Object { New-ScheduledTaskTrigger -Daily -At ('{0:00}:00' -f $_) })
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 6) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Локальные нарезки; обработка ночью, пропуск при запущенной игре. Не требует открытого чата.' -Force | Select-Object TaskName,State

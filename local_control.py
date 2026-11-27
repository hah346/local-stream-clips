"""The local panel controls the existing Windows task and publication flag."""
import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time

from background_runtime import NO_WINDOW

ROOT = Path(__file__).resolve().parent
TASK = 'Local Clips Live Watcher'
SETTINGS = ROOT / 'factory.json'


def powershell(script):
    prefix = "$ErrorActionPreference='Stop'\n[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n"
    command = base64.b64encode((prefix + script).encode('utf-16le')).decode('ascii')
    try:
        result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',command],
                                cwd=ROOT,capture_output=True,encoding='utf-8',errors='replace',
                                timeout=35,creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('Windows не ответила вовремя. Проверь статус и повтори команду.') from error
    if result.returncode:
        raise RuntimeError('Windows не выполнила команду. Проверь, доступна ли фоновая задача.')
    return result.stdout.strip()


def settings_path():
    override = ROOT/'factory.local.json'
    if override.exists() and 'publishing_enabled' in json.loads(override.read_text(encoding='utf-8-sig')):
        return override
    return SETTINGS


def set_publication(enabled):
    path = settings_path()
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    data['publishing_enabled'] = bool(enabled)
    temp = path.with_name(f'{path.name}.{os.getpid()}.panel.tmp')
    try:
        temp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def status():
    result = powershell(f"(Get-ScheduledTask -TaskName '{TASK}' -TaskPath '\\').State")
    state = result.lower()
    publication = bool(json.loads(settings_path().read_text(encoding='utf-8-sig'))['publishing_enabled'])
    blocked = False
    database = ROOT/'.state'/'queue.sqlite'
    if publication and database.exists():
        try:
            with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=.6) as db:
                blocked = bool(db.execute("SELECT 1 FROM jobs WHERE status='uncertain' LIMIT 1").fetchone())
        except sqlite3.Error:
            pass
    return state,publication,blocked


def turn_on():
    powershell(f"""
$task = Get-ScheduledTask -TaskName '{TASK}' -TaskPath '\\'
if ($task.State -eq 'Disabled') {{ Enable-ScheduledTask -InputObject $task | Out-Null }}
if ($task.State -ne 'Running') {{ Start-ScheduledTask -TaskName '{TASK}' -TaskPath '\\' }}
""")
    for _ in range(4):
        time.sleep(.6)
        current = status()
        if current[0]=='running':
            return current
    raise RuntimeError('Задача не перешла в состояние «Работает». Проверь журнал локалки.')


def turn_off():
    # Capture the exact process tree before stopping the task. Chrome is left
    # alone, including when the uploader launched its separate profile.
    powershell(f"""
$task = Get-ScheduledTask -TaskName '{TASK}' -TaskPath '\\'
$watcher = Join-Path (Get-Location).Path 'live_watcher.py'
$procs = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='ffmpeg.exe' OR Name='ffprobe.exe' OR Name='llama-server.exe'")
$roots = @($procs | Where-Object {{
    $_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -and
    $_.CommandLine.IndexOf($watcher,[StringComparison]::OrdinalIgnoreCase) -ge 0 -and
    $_.CommandLine -match '\\s+watch\\s*$'
}})
$workers = @()
$parents = @($roots | ForEach-Object ProcessId)
while ($parents.Count -gt 0) {{
    $children = @($procs | Where-Object {{
        $_.ParentProcessId -in $parents -and
        $_.Name -in @('python.exe','pythonw.exe','ffmpeg.exe','ffprobe.exe','llama-server.exe')
    }})
    if ($children.Count -eq 0) {{ break }}
    $workers += $children
    $parents = @($children | ForEach-Object ProcessId)
}}
if ($task.State -ne 'Disabled') {{ Disable-ScheduledTask -InputObject $task | Out-Null }}
Stop-ScheduledTask -TaskName '{TASK}' -TaskPath '\\'
foreach ($worker in $workers) {{
    $current = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $worker.ProcessId)
    if ($current -and $current.CreationDate -eq $worker.CreationDate) {{
        Stop-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue
    }}
}}
""")
    current = status()
    if current[0]!='disabled':
        raise RuntimeError('Windows не подтвердила остановку фоновой задачи.')
    return current


def pause_or_resume_publication(enabled):
    set_publication(enabled)
    return status()

"""Entry point for Windows Task Scheduler, with a Moscow-time window."""
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from clip_factory import ROOT, STATE, active_games, config, publish_queue


def in_window(now, start, end):
    current = now.hour*60+now.minute
    a = int(start[:2])*60+int(start[3:])
    b = int(end[:2])*60+int(end[3:])
    return a <= current < b if a < b else current >= a or current < b


def main():
    STATE.mkdir(exist_ok=True)
    logging.basicConfig(filename=STATE/"night.log", level=logging.INFO,
                        format="%(asctime)s %(message)s", encoding="utf-8")
    cfg = config()
    now = datetime.now(timezone(timedelta(hours=3)))
    if not in_window(now, cfg["night_start"], cfg["night_end"]):
        logging.info("Skipped because the current time is outside the overnight window")
        return 0
    if active_games(cfg):
        logging.info("A game is running. Processing will retry on the next run")
        return 0
    # One generation run per Moscow day. If it fails, the next trigger retries saved work.
    stamp = STATE/"last_factory_day.txt"
    today = now.date().isoformat()
    python_console = Path(sys.executable).with_name("python.exe")
    command = [str(python_console), str(ROOT/"clip_factory.py"), "run", "--night"]
    if stamp.exists() and stamp.read_text().strip() == today:
        if cfg["publishing_enabled"]:
            with (STATE/"night-console.log").open("ab") as log:
                result = subprocess.run([str(python_console), str(ROOT/"tiktok_bot.py"), "watch", "--auto", "--once",
                                         "--factory-only", "--daily-limit", str(cfg["posts_per_day"])],
                                        cwd=ROOT, stdout=log, stderr=log,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return result.returncode
        return 0
    with (STATE/"night-console.log").open("ab") as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode == 0:
        stamp.write_text(today, encoding="ascii")
    return result.returncode


if __name__ == "__main__": sys.exit(main())

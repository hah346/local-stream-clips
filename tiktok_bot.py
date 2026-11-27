"""Folder queue for TikTok Studio. Run --help for commands."""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
import subprocess
import urllib.request
import urllib.error
import urllib.parse
import time
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timedelta, timezone
from editorial_quality import live_editorial_ready

ROOT = Path(__file__).resolve().parent
VIDEOS = ROOT / "videos"
STATE = ROOT / ".state"
STOP = set("это как для или что где когда мой моя мои видео ролик vid video clip mp4".split())
TOPICS = {
    "кот": ["котики", "животные"], "кош": ["котики", "животные"],
    "собак": ["собаки", "животные"], "космос": ["космос", "фантастика"],
    "робот": ["роботы", "фантастика"], "город": ["городбудущего"],
    "природ": ["природа"], "дракон": ["дракон", "фэнтези"],
    "смеш": ["юмор"], "мем": ["мемы", "юмор"],
}


def metadata(path, config):
    structured = path.with_suffix(".json")
    if structured.exists():
        info = json.loads(structured.read_text(encoding="utf-8-sig"))
        if info.get("factory"):
            tags = list(dict.fromkeys(re.sub(r"\W", "", str(t).lstrip("#")) for t in info.get("hashtags", [])))
            caption = str(info["caption"])[:1800]
            if info.get("ai_generated"):
                caption += "\nСоздано с помощью ИИ."
            return caption + "\n" + " ".join("#"+t for t in tags[:config["max_hashtags"]] if t)
    sidecar = path.with_suffix(".txt")
    text = sidecar.read_text(encoding="utf-8-sig").strip() if sidecar.exists() else re.sub(r"[_-]+", " ", path.stem).strip()
    text = text or "Видео, созданное с помощью ИИ"
    explicit = re.findall(r"#(\w+)", text, flags=re.UNICODE)
    description = re.sub(r"#\w+", "", text).strip()
    tags = list(explicit)
    for keyword, related in TOPICS.items():
        if keyword in text.lower():
            tags.extend(related)
    tags.extend(config["hashtags"])
    for word in re.findall(r"[а-яёa-z]{3,}", text.lower()):
        if word not in STOP:
            tags.append(word)
    cleaned = []
    for tag in tags:
        tag = re.sub(r"\W", "", tag.lstrip("#"), flags=re.UNICODE).lower()
        if tag and tag not in cleaned:
            cleaned.append(tag)
    hashtags = ["#" + tag for tag in cleaned[:config["max_hashtags"]]]
    # Keep an explicit disclosure in addition to the platform's own AI label.
    description = description[:1500] + "\nСоздано с помощью ИИ."
    return description + "\n" + " ".join(hashtags)


def ai_disclosure(path):
    sidecar = path.with_suffix(".json")
    if sidecar.exists():
        info = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        return bool(info.get("ai_generated", True))
    return True


def moscow_midnight(now=None):
    now = time.time() if now is None else now
    return datetime.fromtimestamp(now, timezone(timedelta(hours=3))).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp()


def auto_ready(selectors, needs_ai=True):
    return all(selectors.get(key) for key in (("ai_toggle", "post", "success") if needs_ai else ("post", "success")))


def queue_sort_key(path):
    sidecar=path.with_suffix(".json")
    if sidecar.exists():
        info=json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if info.get("origin") in {'live','archive'}:
            # Age eligibility is checked separately. Among eligible fresh clips,
            # publish the strongest verified moment instead of just the newest.
            return (2 if info['origin']=='live' else 1,int(bool(info.get('editorial_verified'))),
                    float(info.get('score',0)),float(info.get('archive_timestamp') or info.get('captured_at',0)))
    return (0,0,0,path.stat().st_mtime)


def stream_item_ready(item, live_hours, archive_hours, require_vision, min_render_version=0):
    origin = item.get('origin')
    if origin == 'live':
        age_limit, stamp = live_hours, item.get('captured_at')
    elif origin == 'archive':
        age_limit, stamp = archive_hours, item.get('archive_timestamp')
    else:
        return False
    return (bool(age_limit and stamp) and time.time()-stamp <= age_limit*3600
            and live_editorial_ready(item) and (not require_vision or bool(item.get('visual_check')))
            and (item.get('render_version') or 0) >= min_render_version)


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def connect():
    STATE.mkdir(exist_ok=True)
    db = sqlite3.connect(STATE / "queue.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS jobs (hash TEXT PRIMARY KEY, file TEXT, status TEXT, updated REAL)")
    try:
        with db:
            yield db
    finally:
        db.close()


def mark(db, digest, path, status):
    with db:
        db.execute("INSERT OR REPLACE INTO jobs VALUES (?, ?, ?, ?)", (digest, path.name, status, time.time()))


@contextmanager
def single_instance():
    # OS lock is released automatically even if the process crashes.
    import msvcrt
    STATE.mkdir(exist_ok=True)
    with (STATE / "running.lock").open("a+b") as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("Другой экземпляр скрипта уже работает.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def chrome_executable():
    import os
    candidates = [Path(os.environ.get(key, "")) / suffix for key, suffix in (
        ("PROGRAMFILES", "Google/Chrome/Application/chrome.exe"),
        ("PROGRAMFILES(X86)", "Google/Chrome/Application/chrome.exe"),
        ("LOCALAPPDATA", "Google/Chrome/Application/chrome.exe"),
    )]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError("Установленный Google Chrome не найден.")


def config_path():
    local = ROOT / "config.local.json"
    return local if local.exists() else ROOT / "config.json"


def launch_chrome(debug=False):
    cfg = json.loads(config_path().read_text(encoding="utf-8-sig"))
    profile = (ROOT / cfg.get("chrome_profile", ".chrome-session")).resolve()
    command = [str(chrome_executable()), "--user-data-dir=" + str(profile),
               "--no-first-run", "--no-default-browser-check"]
    if debug:
        command.extend(["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9223"])
    command.append("https://www.tiktok.com/tiktokstudio/upload" if debug else "https://www.tiktok.com/login")
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def browser(playwright, config):
    if config.get("browser_mode") == "chrome_cdp":
        endpoint = "http://127.0.0.1:9223"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready():
            try:
                with opener.open(endpoint + "/json/version", timeout=1) as response:
                    return bool(json.load(response).get("webSocketDebuggerUrl"))
            except (OSError, ValueError, urllib.error.URLError):
                return False
        if not ready():
            launch_chrome(debug=True)
            deadline = time.monotonic() + 20
            while not ready():
                if time.monotonic() >= deadline:
                    raise RuntimeError("Закрой ВСЕ окна отдельного Chrome для скрипта, затем повтори запуск. Основной Chrome закрывать не нужно.")
                time.sleep(0.5)
        attached = playwright.chromium.connect_over_cdp(endpoint, timeout=20_000)
        if not attached.contexts:
            raise RuntimeError("В Chrome не найден контекст браузера.")
        return attached.contexts[0], False
    return playwright.chromium.launch_persistent_context(
        str(ROOT / ".session"), headless=False, locale="ru-RU",
        viewport={"width": 1360, "height": 900},
    ), True


def caption_normalized(value):
    return ' '.join(value.replace('\u200b','').replace('\ufeff','').split())


def replace_caption(page, editor, caption):
    editor.wait_for(state='visible',timeout=15_000)
    editor.press('Control+a')
    editor.press('Backspace')
    page.keyboard.insert_text(caption)
    expected = caption_normalized(caption)
    # TikTok's editor can restore a default asynchronously. Make the comparison
    # after it has handled the input and before the irreversible submit click.
    editor.evaluate('e => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    if caption_normalized(editor.inner_text()) != expected:
        raise RuntimeError('Описание в TikTok отличается от подготовленного. Публикация отменена.')


def verify_upload_account(page, account):
    if not re.fullmatch(r'[a-zA-Z0-9_.]+',account):
        raise RuntimeError('Некорректный ник в target_account')
    # Studio's creator-only content list proves ownership independently of the
    # public profile, which can render partially while its controls never load.
    try:
        page.goto('https://www.tiktok.com/tiktokstudio/content',wait_until='commit',timeout=25_000)
        video = page.locator(f'a[href*="/@{account}/video/"]').first
        video.wait_for(state='attached',timeout=25_000)
        if urllib.parse.urlparse(page.url).path.rstrip('/')=='/tiktokstudio/content':
            return
    except Exception:
        pass
    # A first-time creator may have no Studio entries yet.
    try:
        page.goto(f'https://www.tiktok.com/@{account}',wait_until='commit',timeout=25_000)
        owner_edit = re.compile(r'^(Edit profile|Редактировать профиль|Изменить профиль)$',re.I)
        page.get_by_text(owner_edit).first.wait_for(state='visible',timeout=20_000)
        if urllib.parse.urlparse(page.url).path.rstrip('/')==f'/@{account}':
            return
    except Exception:
        pass
    raise RuntimeError(f'Не подтверждён вход как @{account}: не видны свои публикации в Studio или кнопка редактирования профиля')


def upload(page, path, caption, config, auto, db, digest, *, respect_factory_pause=False):
    selectors = config["selectors"]
    if auto and (account := config.get('target_account')):
        verify_upload_account(page,account)
    page.goto(config["upload_url"], wait_until="domcontentloaded")
    page.locator(selectors["file"]).set_input_files(str(path), timeout=120_000)
    editor = page.locator(selectors["caption"])
    # TikTok inserts the local file stem when the upload finishes. Wait until
    # then so it cannot append the stem to the generated caption.
    page.get_by_text(re.compile(r'^(Загружено|Uploaded)\s*[（(]',re.I)).first.wait_for(
        state='visible',timeout=180_000)
    if auto:
        # No guessed selectors for sensitive controls: calibrate on the actual account.
        needs_ai = ai_disclosure(path)
        if not auto_ready(selectors, needs_ai):
            raise RuntimeError("Для --auto настрой selectors.post и success; для синтетических видео нужен ai_toggle.")
        if needs_ai:
            toggle = page.locator(selectors["ai_toggle"])
            toggle.set_checked(True, timeout=15_000)
            if not toggle.is_checked():
                raise RuntimeError("Не удалось подтвердить отметку ИИ.")
        post = page.locator(selectors["post"])
        post.wait_for(state="visible", timeout=180_000)
        # Dismiss only the two prompts observed on this account. Keep content
        # checking preferences unchanged when TikTok offers to enable it.
        if page.get_by_text("Включить автоматическую проверку контента?", exact=True).is_visible():
            page.get_by_text("Отмена", exact=True).click()
        tip = page.get_by_text("Понятно", exact=True)
        if tip.count() == 1 and tip.is_visible():
            tip.click()
        replace_caption(page,editor,caption)
        # Success must be absent before submitting, otherwise it cannot confirm this post.
        success = page.locator(selectors["success"]).filter(has_text=caption.splitlines()[0]).first
        if success.is_visible():
            raise RuntimeError("Индикатор успеха уже виден до публикации. Исправь selector success.")
        if respect_factory_pause:
            from clip_factory import config as factory_config
            if not factory_config()['publishing_enabled']:
                print('Пауза публикаций включена. Ролик остаётся в очереди.',flush=True)
                return
        mark(db, digest, path, "uncertain")
        post.click(timeout=180_000)
        page.wait_for_url("**/tiktokstudio/content*", timeout=180_000)
        success.wait_for(state="visible", timeout=180_000)
        mark(db, digest, path, "published")
        (STATE / "last-publication.json").write_text(json.dumps({
            "file": path.name, "url": urllib.parse.urljoin(page.url, success.get_attribute("href")),
            "verified": "Matching caption in TikTok Studio content list", "published_at": time.time(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Опубликовано:", path.name, flush=True)
    else:
        replace_caption(page,editor,caption)
        print("\n" + caption)
        print("Проверь подпись и видимость, затем опубликуй в браузере.")
        if ai_disclosure(path): print("Включи платформенную отметку ИИ для этого синтетического видео.")
        mark(db, digest, path, "uncertain")
        answer = input("После успешной публикации напиши ГОТОВО (иначе запись останется uncertain): ")
        if answer.strip().upper() == "ГОТОВО":
            mark(db, digest, path, "published")
        else:
            raise RuntimeError("Статус uncertain. Проверь TikTok перед повторной отправкой.")


def run(args, config):
    from playwright.sync_api import sync_playwright
    with single_instance(), connect() as db, sync_playwright() as playwright:
        if args.command != "login":
            if db.execute("SELECT 1 FROM jobs WHERE status='uncertain' LIMIT 1").fetchone():
                raise RuntimeError("Есть неопределённая публикация. Проверь status перед новой отправкой.")
            if args.daily_limit and db.execute("SELECT COUNT(*) FROM jobs WHERE status='published' AND updated>=?",
                                              (moscow_midnight(),)).fetchone()[0] >= args.daily_limit:
                print("Дневной лимит публикаций достигнут.")
                return
            if args.auto and not config.get("target_account"):
                raise RuntimeError("Для автопубликации явно укажи target_account.")
            if args.auto and not auto_ready(config["selectors"], False):
                raise RuntimeError("Кнопка публикации и подтверждение успеха ещё не настроены для аккаунта.")
        context, owned = browser(playwright, config)
        try:
            page = context.new_page() if not owned else (context.pages[0] if context.pages else context.new_page())
            if args.command == "login":
                page.goto("https://www.tiktok.com/login")
                print("Входи непосредственно в TikTok: через QR-код (если доступен) или телефон/email/имя пользователя.")
                print("Google может отклонять вход из управляемого браузера с сообщением о небезопасном приложении.")
                print("Если это произошло, закрой окно Google и выбери другой доступный способ входа в TikTok.")
                print("Enter нажимай только после успешного входа в нужный аккаунт TikTok.")
                input("Войди в свой аккаунт вручную. После входа нажми Enter здесь: ")
                return
            if args.auto and not config.get("target_account"):
                raise RuntimeError("Для автопубликации явно укажи target_account.")
            if args.auto and not auto_ready(config["selectors"], False):
                raise RuntimeError("Сначала настройка кнопки публикации и подтверждения успеха. Подробнее в README.md.")
            while True:
                uncertain = db.execute("SELECT file FROM jobs WHERE status='uncertain'").fetchall()
                if uncertain:
                    raise RuntimeError("Проверь неопределённые публикации: " + ", ".join(row[0] for row in uncertain))
                if args.daily_limit:
                    today = db.execute("SELECT COUNT(*) FROM jobs WHERE status='published' AND updated>=?",
                                       (moscow_midnight(),)).fetchone()[0]
                    if today >= args.daily_limit:
                        print("Дневной лимит публикаций достигнут.", flush=True)
                        if args.once: return
                        time.sleep(30)
                        continue
                last = db.execute("SELECT MAX(updated) FROM jobs WHERE status='published'").fetchone()[0] or 0
                if time.time() - last >= config["interval_minutes"] * 60:
                    paths=[p for p in VIDEOS.iterdir() if p.is_file() and p.suffix.lower() in {".mp4",".mov",".webm"}]
                    for path in sorted(paths,key=queue_sort_key,reverse=True):
                        if path.suffix.lower() not in {".mp4", ".mov", ".webm"} or not path.is_file():
                            continue
                        if args.factory_only:
                            sidecar = path.with_suffix(".json")
                            if not sidecar.exists(): continue
                            item = json.loads(sidecar.read_text(encoding="utf-8-sig"))
                            if not item.get("factory") or item.get("needs_review"):
                                continue
                            if args.live_only and not stream_item_ready(
                                    item,args.max_age_hours,args.archive_max_age_hours,config.get('require_live_vision'),
                                    config.get('min_stream_render_version',0)):
                                continue
                            if not args.live_only and item.get("origin")=="live" and time.time()-item.get("captured_at",0)>args.max_age_hours*3600:
                                continue
                        before = path.stat()
                        if not before.st_size or time.time() - before.st_mtime < config["settle_seconds"]:
                            continue
                        digest = fingerprint(path)
                        after = path.stat()
                        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                            continue
                        if db.execute("SELECT 1 FROM jobs WHERE hash=?", (digest,)).fetchone():
                            continue
                        upload(page, path, metadata(path, config), config, args.auto, db, digest,
                               respect_factory_pause=args.respect_factory_pause)
                        if args.command == "review" or args.once:
                            return
                        break
                if args.command == "review" or args.once:
                    print("Нет готовых роликов или ещё не прошёл интервал публикации.")
                    return
                time.sleep(10)
        except Exception:
            try:
                page.screenshot(path=str(STATE / "last-error.png"))
            except Exception:
                pass
            raise
        finally:
            if owned:
                context.close()
            elif args.command != "login":
                page.close()


def main():
    parser = argparse.ArgumentParser(description="TikTok: папка → подпись и хештеги → очередь загрузки")
    parser.add_argument("command", choices=["chrome-login", "login", "preview", "review", "watch", "status", "resolve"])
    parser.add_argument("--auto", action="store_true", help="Автоматическое нажатие публикации после настройки селекторов")
    parser.add_argument("--once", action="store_true", help="Одна попытка обработки очереди без ожидания")
    parser.add_argument("--respect-factory-pause", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--daily-limit", type=int, default=0, help="Лимит публикаций в день по Москве; 0 — без лимита")
    parser.add_argument("--factory-only", action="store_true", help="Обрабатывать только нарезки фабрики")
    parser.add_argument("--live-only", action="store_true", help="Только свежие нарезки прямых эфиров")
    parser.add_argument("--max-age-hours", type=float, default=24)
    parser.add_argument("--archive-max-age-hours", type=float, default=0,
                        help="Разрешить также проверенные нарезки архивов не старше указанного числа часов")
    parser.add_argument("--hash", help="SHA256 из status для resolve")
    parser.add_argument("--result", choices=["published", "retry"], help="Результат ручной проверки TikTok")
    args = parser.parse_args()
    if args.daily_limit < 0: parser.error("--daily-limit >= 0")
    config = json.loads(config_path().read_text(encoding="utf-8-sig"))
    if config["interval_minutes"] < 1 or config["settle_seconds"] < 1 or not 1 <= config["max_hashtags"] <= 10:
        parser.error("Проверь interval_minutes, settle_seconds и max_hashtags в config.json")
    VIDEOS.mkdir(exist_ok=True)
    if args.command == "chrome-login":
        launch_chrome()
        print("Открыт обычный Chrome с отдельным профилем для скрипта, без управления автоматизацией.")
        print("Войди в TikTok вручную. После входа закрой все окна ЭТОГО отдельного Chrome.")
        print("Затем запусти 3_review.bat. Основной Chrome закрывать не нужно.")
    elif args.command == "preview":
        for path in sorted(VIDEOS.iterdir()):
            if path.suffix.lower() in {".mp4", ".mov", ".webm"}:
                print(path.name + "\n" + metadata(path, config) + "\n")
    elif args.command == "status":
        with connect() as db:
            for row in db.execute("SELECT hash, file, status FROM jobs"):
                print(*row, sep=" | ")
    elif args.command == "resolve":
        if not args.hash or not args.result:
            parser.error("resolve требует --hash и --result published|retry")
        with single_instance(), connect() as db:
            if args.result == "retry":
                db.execute("DELETE FROM jobs WHERE hash=? AND status='uncertain'", (args.hash,))
            else:
                db.execute("UPDATE jobs SET status='published', updated=? WHERE hash=? AND status='uncertain'", (time.time(), args.hash))
    else:
        run(args, config)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    except Exception as error:
        print(f"Стоп: {error}")
        raise SystemExit(1)

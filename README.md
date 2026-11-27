# Local Stream Clips

Локальная фабрика вертикальных нарезок для Windows. Отслеживает эфиры, распознаёт речь, отбирает моменты, монтирует видео с субтитрами и сохраняет готовые файлы. Может учитывать чат Twitch. Для обычной работы облачный ИИ не нужен.

## Установка

Понадобятся Windows, Python 3.12 или новее, FFmpeg и FFprobe в PATH, а также место для моделей и записей.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements_factory.txt
python setup_factory.py
python setup_factory.py --quality
```

Для визуального отбора укажи свои файлы GGUF мультимодальной модели и её проектора в `vision_model` и `vision_projector`. Скрипты подготовки не скачивают эти два файла. Для пробного локального запуска без визуальной модели задай `"vision_model": ""` в `factory.local.json`. При этом защиту автопубликации, требующую визуальную проверку, можно оставить включённой.

## Источники и запуск

Создай рядом с `factory.json` файл `factory.local.json`. В нём можно переопределить только нужные поля. Пример с условным именем канала:

```json
{
  "live_sources": [
    {
      "name": "Twitch",
      "url": "https://www.twitch.tv/examplechannel",
      "twitch_chat_channel": "examplechannel"
    }
  ],
  "publishing_enabled": false
}
```

```powershell
python live_watcher.py status
python live_watcher.py watch
```

Для записи отдельного фрагмента архива укажи URL разрешённой к обработке записи в `python clip_factory.py run --url URL`. Готовые клипы сохраняются в `outputs/`. Для запуска через планировщик Windows вызови `.\install_live_task.ps1 -DeferStart`, затем открой панель через `Локалка.vbs`. Панель управляет зарегистрированной задачей.

## Публикация и данные

Автопубликация выключена по умолчанию. Для предварительной проверки нужен установленный Chromium от Playwright (`python -m playwright install chromium`). Вход делается вручную командой `python tiktok_bot.py login`. Чтобы включить автопубликацию, скопируй `config.json` в `config.local.json`, укажи свой `target_account`, настрой проверенные селекторы своего TikTok Studio и явно включи `publishing_enabled` в `factory.local.json`. Проверь подпись и доступ к нужному аккаунту в режиме `review` перед переходом на автоматический режим.

Для публикации по умолчанию используется отдельный профиль Playwright. Пароль вводится только в форме входа TikTok. Файлы сессий, рабочая очередь, журналы, ролики и локальные настройки остаются на устройстве. При неопределённом результате отправки проверь публикацию в Studio и подтверди результат через `python tiktok_bot.py status` и `resolve`. Обрабатывай записи и публикуй материал, на использование которого у тебя есть разрешение.

## Тесты

```powershell
python -m unittest discover -s tests -q
```

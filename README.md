# Local Stream Clips

Local Windows toolkit for turning live streams and recordings into vertical highlights. It transcribes speech, selects moments, adds subtitles, and saves finished clips. Twitch chat can help identify moments worth clipping. AI inference runs locally. The bundled speech-recognition settings target Russian audio. Clip titles and descriptions are requested in English, and subtitles preserve the original speech.

## Desktop Studio

Studio adds a Windows interface for processing local video, stream URLs and recordings. Choose speech clips, visual highlights, or both. You can review the results, edit captions, choose a layout and encoder, and set a posting schedule. The **Локалка** tab controls the original Windows watcher alongside the new Studio workflow.

Studio builds on [gmaker/tiktok-video-publisher](https://github.com/gmaker/tiktok-video-publisher). This repository includes the integration patch. The preparation script checks out the exact upstream revision it was tested against and applies the patch locally.

From a Git checkout or extracted ZIP of this repository, open PowerShell in the project folder and run:

```powershell
.\Prepare-Studio.ps1
```

Open the generated `studio` folder, run `install.bat` once, and then use `run.bat` to launch Studio. The setup downloads the required AI models. Studio supports CUDA or CPU for inference and NVENC when FFmpeg can use it. Use the **Настройки** tab to choose your device and encoder. The integrated Windows interface uses Russian labels.

To use the original watcher from the **Локалка** tab, keep the generated `studio` folder directly inside this repository. Register the original scheduled task using `install_live_task.ps1` after configuring your sources. Studio keeps its own browser session and clip queue. Automatic TikTok posting is off by default in both workflows.

## Installation

You need Windows, Python 3.12 or newer, FFmpeg and FFprobe on your PATH, and disk space for models and recordings.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements_factory.txt
python setup_factory.py
python setup_factory.py --quality
```

For visual analysis, point `vision_model` and `vision_projector` to the GGUF files for a compatible multimodal model and its projector. Obtain those two files separately. For a local trial without visual analysis, set `"vision_model": ""` in `factory.local.json`. Keep the visual verification requirement enabled if you intend to use automatic posting.

## Stream sources and recording

Create `factory.local.json` alongside `factory.json` and set the fields you want to override. Replace `examplechannel` with the channel you want to monitor.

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

To process a recording, pass its URL to `python clip_factory.py run --url URL`. Finished clips are saved in `outputs/`. For background operation, register the Windows scheduled task with `.\install_live_task.ps1 -DeferStart`, then open the control panel with `Local Stream Clips.vbs`.

## TikTok publishing and local data

Automatic publishing is off by default. To review an upload, install Chromium with `python -m playwright install chromium` and sign in manually with `python tiktok_bot.py login`.

To enable automatic posting, copy `config.json` to `config.local.json`, set `target_account` to your TikTok username, and configure the selectors for your TikTok Studio page. Use `python tiktok_bot.py review` to check the caption and verify that you are signed in to the intended account. Then set `publishing_enabled` to `true` in `factory.local.json`.

The uploader uses a separate Playwright browser profile by default. Enter your password directly on TikTok's sign-in page. Browser sessions, queue state, logs, videos, and local settings are excluded from Git. If TikTok Studio fails to confirm a submission, check whether the clip appeared there before using `python tiktok_bot.py status` and `resolve` to update its queue status. Process and publish footage you have permission to use.

## Tests

```powershell
python -m unittest discover -s tests -q
```

"""Watch configured public live channels, record short blocks, process locally.

Recording continues while games run; GPU/ASR processing waits. No account login,
API keys or cloud inference is needed for the public source channels.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

from clip_factory import (ROOT, WORK, OUTPUT, STATE, LOG, DeferredWork, QuietYDL, config,
    read_json, write_json, ffmpeg, probe, media_format, transcribe, select_clips, deduplicate,
    render_clip, enqueue, active_games, factory_lock, publish_queue, pending_count, diverse_clips, check_clip_frames)
from background_runtime import NO_WINDOW
from editorial_quality import slot_context
from twitch_chat import read_window as read_chat_window, watch as watch_chat

LIVE = WORK/"live"
STOP = threading.Event()
STATE_LOCK = threading.Lock()
STATUSES = {}
WARNED_BLOCKS = set()


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def probe_live(source):
    import yt_dlp
    from yt_dlp.utils import DownloadError, UserNotLive
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "logger": QuietYDL(),
                               "socket_timeout": 20, "retries": 1, "playlistend": 1,
                               "skip_download": True, "live_from_start": False}) as dl:
            info = dl.extract_info(source["url"], download=False)
        if not info or not info.get("is_live"):
            return {"status": "offline", "info": None}
        if not info.get("formats"):
            return {"status": "unavailable", "error": "The channel is live, but the stream is unavailable", "info": None}
        return {"status": "live", "info": info}
    except DownloadError as error:
        inner = error.exc_info[1] if getattr(error, "exc_info", None) else None
        if isinstance(inner, UserNotLive): return {"status": "offline", "info": None}
        return {"status": "unavailable", "info": None, "error": "Could not check the platform. Retrying later"}
    except Exception:
        return {"status": "unavailable", "info": None, "error": "Network error while checking the stream"}


def stream_key(source, info):
    raw = source["url"]+":"+str(info["id"])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def update_status(source, **values):
    with STATE_LOCK:
        old = STATUSES.get(source["url"], {})
        if values.get("status") != old.get("status") or values.get("stream_id") != old.get("stream_id"):
            LOG.info("%s: %s %s", source["name"], values.get("status", ""), values.get("title", ""))
        STATUSES[source["url"]] = {**old, **values, "name": source["name"], "url": source["url"], "checked_at": utc_now()}
        write_json(STATE/"live_status.json", STATUSES)


def capture_block(source, info, cfg, *, seconds=None):
    if shutil.disk_usage(ROOT).free < cfg["min_free_gb"]*1024**3:
        raise RuntimeError("Insufficient disk space to record the stream")
    duration = seconds or cfg["live_segment_seconds"]
    folder = LIVE/stream_key(source, info)
    folder.mkdir(parents=True, exist_ok=True)
    started = time.time()
    chunk_id = str(time.time_ns())
    transport = folder/(chunk_id+".recording.ts")
    video = folder/(chunk_id+".mp4")
    fmt = media_format(info, height=cfg["live_record_height"])
    command = [shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-rw_timeout", "25000000", "-i", fmt["url"], "-t", str(duration),
               "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "mpegts", str(transport)]
    with (folder/(chunk_id+".capture.log")).open("wb") as errlog:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errlog,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic()+duration+100
        try:
            while process.poll() is None:
                if STOP.wait(1) or time.monotonic() > deadline:
                    process.terminate()
                    break
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
        finally:
            if process.poll() is None: process.kill(); process.wait()
    # Keep source URLs out of persisted diagnostics.
    error_file = folder/(chunk_id+".capture.log")
    err = error_file.read_text(encoding="utf-8", errors="replace")
    error_file.write_text(re.sub(r"https?://\S+", "[media-url]", err), encoding="utf-8")
    if not transport.exists() or transport.stat().st_size < 100_000:
        raise RuntimeError("Current stream metadata is unavailable")
    ffmpeg(["-i", transport, "-c", "copy", "-movflags", "+faststart", video], timeout=120)
    details = probe(video)
    actual = float(details["format"]["duration"])
    if actual < 12: raise RuntimeError("The stream segment is too short")
    transport.unlink()  # Our own temporary TS; the verified MP4 remains.
    ready = folder/(chunk_id+".ready.json")
    write_json(ready, {"status": "pending", "video": str(video), "source": source,
                      "stream_id": str(info["id"]), "stream_title": info.get("title"),
                      "captured_at": started, "created_at": utc_now(), "duration": actual,
                      "stream_started_at": info.get("timestamp"), "attempts": 0})
    LOG.info("Recorded %s: %.1f seconds, ready for local analysis", source["name"], actual)
    return ready


def watch_source(source):
    previous_id = None
    while not STOP.is_set():
        cfg = config()
        state = probe_live(source)
        info = state.get("info")
        if state["status"] != "live":
            if previous_id and state["status"] == "offline":
                LOG.info("Stream ended: %s", source["name"])
                previous_id = None
            update_status(source, status=state["status"], error=state.get("error"), stream_id=None, title=None)
            STOP.wait(cfg["live_poll_seconds"])
            continue
        if previous_id != str(info["id"]):
            LOG.info("Live stream detected on %s: %s", source["name"], info.get("title"))
            previous_id = str(info["id"])
        mirror = source.get("mirror_of")
        with STATE_LOCK:
            mirror_active = mirror and any(s.get("name")==mirror and s.get("status")=="live" for s in STATUSES.values())
        if mirror_active:
            update_status(source,status="live_mirror",stream_id=previous_id,title=info.get("title"),error=None)
            STOP.wait(cfg["live_poll_seconds"])
            continue
        update_status(source, status="live", stream_id=previous_id, title=info.get("title"), error=None)
        try:
            capture_block(source, info, cfg)
        except Exception as error:
            LOG.warning("Recording on %s deferred: %s", source["name"], error)
            STOP.wait(min(60, cfg["live_poll_seconds"]))


def text_similarity(a, b):
    def grams(text):
        words = re.findall(r"[а-яёa-z0-9]+", text.lower())
        return {tuple(words[i:i+4]) for i in range(max(0, len(words)-3))}
    x, y = grams(a), grams(b)
    return len(x & y)/min(len(x),len(y)) if x and y else 0


def previous_texts(max_hours=24):
    result = []
    for p in OUTPUT.glob("*.json"):
        try:
            d = read_json(p)
            if d.get('origin') in {'live','archive'} and time.time()-d.get('captured_at',0) < max_hours*3600:
                result.append(d.get("text", ""))
        except (OSError, ValueError, TypeError): pass
    return result


def recent_kinds(max_hours=24):
    clips=[]
    for p in OUTPUT.glob("*.json"):
        try:
            d=read_json(p)
            if d.get("origin")=="live" and time.time()-d.get("captured_at",0)<max_hours*3600:
                clips.append(d)
        except (OSError,ValueError,TypeError):pass
    return [d.get("kind","general") for d in sorted(clips,key=lambda d:d["captured_at"],reverse=True)[:6]]


def process_block(path, cfg):
    data = read_json(path)
    archive = data.get('origin') == 'archive'
    age_limit = cfg['archive_max_age_hours'] if archive else cfg['live_max_age_hours']
    source_time = data.get('archive_timestamp',data['captured_at'])
    if time.time()-source_time > age_limit*3600:
        data["status"]="expired"; write_json(path,data); return []
    if slot_context(data.get('stream_title', '')):
        data.update(status='needs_review', review_issue='The stream title indicates casino or slot content')
        write_json(path,data)
        LOG.info('Segment from %s excluded from automatic posting because the stream title indicates slot content', data['source']['name'])
        return []
    data["status"]="processing"; data["attempts"]+=1; write_json(path,data)
    video = Path(data["video"])
    transcript = video.with_suffix(".transcript.json")
    if transcript.exists() and read_json(transcript).get("model") == cfg["asr_model"]:
        rows = read_json(transcript)["segments"]
    else:
        wav = video.with_suffix(".wav")
        ffmpeg(["-i", video, "-vn", "-ac", 1, "-ar", 16000, wav])
        rows = transcribe(wav, model=cfg["asr_model"], device=cfg["asr_device"], threads=cfg["cpu_threads"])
        write_json(transcript, {"model":cfg["asr_model"],"segments":rows})
    picks_file = video.with_suffix(".selected.v14.json")
    if picks_file.exists(): candidates=read_json(picks_file)
    else:
        channel = data['source'].get('twitch_chat_channel')
        chat = []
        if channel:
            # Twitch HLS video generally arrives later than the chat websocket.
            start = data['captured_at'] - cfg.get('twitch_chat_delay_seconds', 12)
            chat = [{**m, 'offset':m['at']-start} for m in
                    read_chat_window(STATE/'twitch-chat'/channel, start-22, start+data['duration']+24)]
        candidates = select_clips(rows, cfg, chat=chat)
        write_json(picks_file,candidates)
    old_texts = previous_texts(max(cfg["live_max_age_hours"],cfg.get('archive_max_age_hours',0)))
    picks = [p for p in deduplicate(candidates, cfg["live_clips_per_segment"]+4)
             if not any(text_similarity(p["text"], text)>.65 for text in old_texts)]
    picks = diverse_clips(picks,cfg["live_clips_per_segment"],recent_kinds(cfg["live_max_age_hours"]))
    picks = check_clip_frames(video, picks, cfg, path.parent/'vision'/video.stem)
    if cfg.get("live_meme_mode"):
        from clip_factory import meme_library
        allowed={m["id"] for m in meme_library()}
        suitable=[p for p in picks if p.get("meme_id") in allowed and p.get('meme_verified') is True]
        if cfg.get('meme_optional',True):
            for pick in picks:
                if pick not in suitable:pick['meme_id']=None
        elif picks and not suitable:
            data["status"]="needs_review";data["review_issue"]="No suitable meme insert";write_json(path,data)
            return []
        else:picks=suitable
    details = probe(video)
    v = next(s for s in details["streams"] if s["codec_type"]=="video")
    info = {"id":"live_"+path.parent.name+"_"+video.stem, "webpage_url":data["source"]["url"],
            "duration":data["duration"], "formats":[{"url":str(video), "ext":"mp4",
              "height":v["height"], "width":v["width"], "vcodec":"h264", "acodec":"aac"}],
            "live_capture":{"origin":"archive" if archive else "live", "captured_at":data["captured_at"],
              "archive_timestamp":data.get('archive_timestamp'), "archive_offset":data.get('archive_offset'),
              "stream_id":data["stream_id"], "platform":data["source"]["name"],
              "stream_title":data.get('stream_title',''),
              "source_wall_time":datetime.fromtimestamp(data["captured_at"],timezone.utc).isoformat()}}
    render_cfg = {**cfg, **data["source"].get("render",{})}
    outputs = []
    for clip in picks[:cfg["live_clips_per_segment"]]:
        if active_games(cfg): raise DeferredWork("Editing deferred because a game is running")
        if clip["end"] > data["duration"]: clip["end"] = data["duration"]
        outputs.append(render_clip(info, clip, render_cfg, path.parent/"renders"))
    enqueue(outputs)
    data["status"]="done"; data["outputs"]=[str(p) for p in outputs]; data["finished_at"]=utc_now()
    write_json(path,data)
    LOG.info("Processed a live segment from %s and created %d clips", data["source"]["name"],len(outputs))
    return outputs


def read_ready_block(path):
    try:
        data = read_json(path)
        if (not isinstance(data, dict) or not isinstance(data.get('status'), str)
                or not isinstance(data.get('captured_at'), (int, float))
                or not math.isfinite(data['captured_at'])):
            raise ValueError('incomplete segment metadata')
    except (OSError, ValueError) as error:
        if path not in WARNED_BLOCKS:
            LOG.warning('Skipped unreadable segment file %s: %s', path, error)
            WARNED_BLOCKS.add(path)
        return None
    WARNED_BLOCKS.discard(path)
    return data


def ready_blocks(pattern="*/*.ready.json"):
    for path in LIVE.glob(pattern):
        data = read_ready_block(path)
        if data is not None:
            yield path, data


def clean_live_cache(cfg):
    """Only this program's recorded blocks; ready metadata and exported videos stay."""
    limit=time.time()-cfg["live_retention_hours"]*3600
    for ready, data in ready_blocks():
        if data["captured_at"]>=limit or data.get("status")=="processing":continue
        folder=ready.parent.resolve()
        stem=ready.name.removesuffix(".ready.json")
        for suffix in (".mp4",".wav",".recording.ts",".capture.log"):
            target=(folder/(stem+suffix)).resolve()
            if target.parent!=folder or not target.is_relative_to(LIVE.resolve()):
                raise RuntimeError("Unsafe path for cache cleanup")
            if target.exists():target.unlink()
        data["status"]="expired";data["raw_video_removed_at"]=utc_now();write_json(ready,data)
    for target in LIVE.glob("*/renders/*"):
        if target.is_file() and target.stat().st_mtime<limit and target.resolve().is_relative_to(LIVE.resolve()):
            if target.suffix.lower() in (".mp4",".wav",".ass",".jpg"):target.unlink()


@contextmanager
def watcher_lock():
    import msvcrt
    STATE.mkdir(exist_ok=True)
    with (STATE/"live_watcher.lock").open("a+b") as handle:
        if not handle.tell():handle.write(b"1");handle.flush()
        handle.seek(0)
        try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError("The live watcher is already running") from None
        try:yield
        finally:handle.seek(0);msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)


def run_watch():
    cfg = config()
    if not cfg["live_sources"]:
        raise RuntimeError("Add at least one source to live_sources in factory.local.json.")
    with watcher_lock(), ThreadPoolExecutor(max_workers=len(cfg["live_sources"])) as pool:
        for p, d in ready_blocks():
            if d.get("status")=="processing":d["status"]="pending";write_json(p,d)
        futures=[pool.submit(watch_source,s) for s in cfg["live_sources"]]
        for channel in {s.get('twitch_chat_channel') for s in cfg['live_sources']} - {None}:
            threading.Thread(target=watch_chat, args=(channel, STATE/'twitch-chat'/channel, STOP),
                             daemon=True, name=f'chat-{channel}').start()
        last_publish=0;last_cleanup=0
        next_archive = 0
        live_since_archive = 3
        try:
            while not STOP.is_set():
                cfg=config()
                if time.time()-last_cleanup>3600:
                    clean_live_cache(cfg);last_cleanup=time.time()
                if any(f.done() for f in futures):
                    for f in futures:
                        if f.done(): f.result()
                    raise RuntimeError("A stream watcher stopped")
                if active_games(cfg):STOP.wait(20);continue
                ready=[]
                archives=[]
                for p, d in ready_blocks():
                    if d.get("status")=="pending":
                        target = archives if d.get('origin')=='archive' else ready
                        target.append((d['captured_at'],p))
                live_available = bool(ready) and pending_count('live')<cfg['queue_buffer']
                archive_due = (cfg.get('archive_enabled') and pending_count('archive')<cfg.get('archive_queue_buffer',2)
                               and (live_since_archive>=3 or not live_available))
                if archive_due and not archives and time.monotonic()>=next_archive:
                    next_archive=time.monotonic()+cfg.get('archive_retry_seconds',90)
                    try:
                        subprocess.run([sys.executable,str(Path(__file__).resolve()),'archive'],
                            cwd=ROOT,creationflags=NO_WINDOW,timeout=270,check=True)
                    except (subprocess.SubprocessError,OSError) as error:
                        LOG.warning('Archive preparation deferred: %s',error)
                    for p, d in ready_blocks('archive_*/*.ready.json'):
                        if d.get('status')=='pending':
                            archives.append((d['captured_at'],p))
                use_archive=bool(archive_due and archives)
                if use_archive or live_available:
                    path=max(archives if use_archive else ready,key=lambda x:x[0])[1]
                    try:
                        # A stuck ASR/native inference call cannot freeze the watcher.
                        # The child owns its model guard, so killing it also stops Qwen.
                        result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'process','--block',str(path)],
                            cwd=ROOT,creationflags=NO_WINDOW,timeout=cfg.get('live_block_timeout_seconds',1200))
                        if result.returncode:raise RuntimeError('The segment worker failed. See live_watcher.log')
                        live_since_archive=0 if use_archive else live_since_archive+1
                    except Exception as error:
                        d=read_ready_block(path)
                        if d is not None:
                            d["status"]="needs_review" if d.get('attempts',0)>=3 else "pending"
                            d["last_error"]=str(error)[:500];write_json(path,d)
                        LOG.warning("Segment processing deferred: %s",error)
                        STOP.wait(30)
                if cfg["publishing_enabled"] and time.time()-last_publish>120:
                    last_publish=time.time()
                    try:publish_queue(cfg)
                    except Exception as error:LOG.warning("Posting deferred: %s",error)
                STOP.wait(5)
        finally:
            STOP.set()


def main():
    parser=argparse.ArgumentParser(description="Create highlights from live streams")
    parser.add_argument("command",choices=["watch","check","status","process","archive"])
    parser.add_argument("--block",type=Path)
    args=parser.parse_args()
    STATE.mkdir(exist_ok=True);LIVE.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(message)s",handlers=[
        logging.StreamHandler(sys.stdout),logging.FileHandler(STATE/"live_watcher.log",encoding="utf-8")])
    cfg=config()
    if args.command=="watch":run_watch()
    elif args.command=="check":
        with ThreadPoolExecutor(max_workers=max(1, len(cfg["live_sources"]))) as pool:
            results=list(pool.map(probe_live,cfg["live_sources"]))
        for source,result in zip(cfg["live_sources"],results):
            info=result.get("info")or{}
            print(source["name"],result["status"],info.get("title",''))
    elif args.command=="process":
        if not args.block:parser.error("--block is required")
        with factory_lock():process_block(args.block,cfg)
    elif args.command=='archive':
        from archive_source import prepare_archive
        with factory_lock('archive'):
            prepare_archive(LIVE,cfg)
    else:
        try:
            status=read_json(STATE/"live_status.json")
        except (OSError, ValueError):
            status={}
        for value in status.values():print(value["name"],value.get("status"),value.get("title"),value.get("checked_at"))
        counts={}
        for _, data in ready_blocks():
            s=data["status"];counts[s]=counts.get(s,0)+1
        print("Segments:",counts)


if __name__=="__main__":
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    try:main()
    except KeyboardInterrupt:STOP.set()
    except Exception as error:LOG.error("Stopped: %s",error);sys.exit(1)

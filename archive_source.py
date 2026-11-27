"""Prepare one bounded block from the configured channel's completed recordings."""
from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import time

from clip_factory import ROOT, STATE, extract, ffmpeg, probe, read_json, source_key, write_json
from editorial_quality import slot_context

LOG = logging.getLogger('factory')


def archive_inputs(info, start, height):
    formats = [f for f in info.get('formats',[]) if f.get('url')]
    videos = [f for f in formats if f.get('vcodec') not in (None,'none')
              and 0 < (f.get('height') or 0) <= height]
    audio = [f for f in formats if f.get('vcodec') == 'none' and f.get('acodec') not in (None,'none')]
    videos = [f for f in videos if f.get('acodec') not in (None,'none') or audio]
    if not videos:
        raise RuntimeError('No video or audio is available for this recording')
    video = max(videos,key=lambda f:(f['height'],f.get('acodec') not in (None,'none'),f.get('tbr') or 0))
    inputs = ['-ss',start,'-i',video['url']]
    if video.get('acodec') not in (None,'none'):
        return [*inputs,'-map','0:v:0','-map','0:a:0']
    sound = max(audio,key=lambda f:f.get('abr') or f.get('tbr') or 0)
    return [*inputs,'-ss',start,'-i',sound['url'],'-map','0:v:0','-map','1:a:0']


def prepare_archive(root, cfg):
    if shutil.disk_usage(ROOT).free < cfg['min_free_gb'] * 1024**3:
        return None
    state = STATE/'archive-progress.json'
    cursors = read_json(state) if state.exists() else {}
    urls = list(cfg.get('archive_seed_urls', []))
    for source in cfg.get('archive_sources', []):
        try:
            listing = extract(source,flat=True,count=5).get('entries', [])
        except RuntimeError as error:
            LOG.info('Recording unavailable: %s',error)
            continue
        for entry in listing:
            if not entry or not entry.get('url') or not entry.get('duration'):
                continue
            if not slot_context(entry.get('title','')):
                urls.append(entry['url'])
    # Share passes across recordings instead of spending the entire day on one marathon.
    urls = sorted(dict.fromkeys(urls), key=lambda url:cursors.get(url,{}).get('checked',0))
    for url in urls:
        progress = cursors.get(url,{})
        if progress.get('finished') or progress.get('retry_after',0)>time.time():
            continue
        try:
            info = extract(url)
            title = info.get('title') or ''
            length = float(info.get('duration') or 0)
            when = info.get('timestamp')
            if not when and info.get('upload_date'):
                when = datetime.strptime(info['upload_date'],'%Y%m%d').replace(tzinfo=timezone.utc).timestamp()
            if info.get('is_live') or info.get('live_status') in {'is_upcoming','post_live'}:
                continue
            if not title or slot_context(title) or not when or time.time()-when > cfg['archive_max_age_hours']*3600:
                cursors[url] = {'finished':True}
                write_json(state,cursors)
                continue
            start = float(progress.get('cursor',cfg.get('archive_start_seconds',60)))
            duration = min(cfg['archive_segment_seconds'], length-start)
            if duration < 15:
                cursors[url] = {'finished':True}
                write_json(state,cursors)
                continue
            inputs = archive_inputs(info,start,cfg['live_record_height'])
            folder = root/f'archive_{source_key(info)}'
            folder.mkdir(parents=True,exist_ok=True)
            stem = f'{int(start):07}'
            dest, ready = folder/f'{stem}.mp4', folder/f'{stem}.ready.json'
            if not ready.exists():
                temp = dest.with_suffix('.part.mp4')
                ffmpeg([*inputs,'-t',duration,
                        '-c:v','libx264','-preset','ultrafast','-crf',19,'-threads',cfg['cpu_threads'],
                        '-c:a','aac','-movflags','+faststart',temp],timeout=180)
                actual = float(probe(temp)['format']['duration'])
                if actual < duration - 2:
                    raise RuntimeError('Recording download is incomplete')
                temp.replace(dest)
                write_json(ready,{'status':'pending','video':str(dest),'origin':'archive',
                    'source':{'name':'Twitch archive' if 'twitch.tv' in url else 'YouTube archive','url':url},
                    'stream_title':title,'stream_id':str(info['id']),'captured_at':time.time(),
                    'archive_timestamp':when+start,'archive_offset':start,'duration':actual,'attempts':0})
            test = read_json(ready)
            cursors[url] = {'cursor':start+duration,'checked':time.time()}
            write_json(state,cursors)
            if test.get('status')=='pending':
                LOG.info('Prepared archive segment: %s, starting at %.0f seconds',title,start)
                return ready
        except (RuntimeError,ValueError,OSError) as error:
            LOG.info('Archive segment deferred: %s',error)
            cursors[url] = {**progress,'retry_after':time.time()+900,'checked':time.time()}
            write_json(state,cursors)
    return None

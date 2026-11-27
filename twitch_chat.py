"""Capture public Twitch chat and line up candidate context with recorded media."""
import json
import logging
from pathlib import Path
import random
import re
import socket
import ssl
import time

LOG = logging.getLogger('factory')
REACTION = re.compile(r'ахах|хахах|лол|\blol\b|\blmao\b|\bkekw\b|😂|🤣', re.I)


def parse_message(line, channel):
    match = re.fullmatch(r'(?P<tags>@[^ ]+ )?:[^ ]+ PRIVMSG #' + re.escape(channel) + r' :(?P<message>.+)', line)
    if not match:
        return None
    text = re.sub(r'[\x00-\x1f\x7f]', '', match['message']).strip()
    if not 1 <= len(text) <= 175 or re.search(r'https?://|www\.|\b(?:discord\.gg|t\.me)/', text, re.I):
        return None
    # Capture and chat both use this PC's clock, even if Twitch's clock differs.
    return {'at': time.time(), 'text': text}


def watch(channel, folder, stop):
    if not re.fullmatch(r'[a-z0-9_]{1,25}', channel):
        return
    folder.mkdir(parents=True, exist_ok=True)
    context = ssl.create_default_context()
    host = 'irc.chat.twitch.tv'
    while not stop.is_set():
        try:
            with socket.create_connection((host, 6697), timeout=12) as raw, context.wrap_socket(raw, server_hostname=host) as conn:
                conn.settimeout(5)
                nick = f'justinfan{random.randrange(10000, 999999)}'
                conn.sendall(f'CAP REQ :twitch.tv/tags twitch.tv/commands\r\nPASS SCHMOOPIIE\r\nNICK {nick}\r\nJOIN #{channel}\r\n'.encode())
                buffer = b''
                last_receive = time.monotonic()
                logged = False
                active_hour = None
                while not stop.is_set():
                    try:
                        packet = conn.recv(16384)
                    except TimeoutError:
                        if time.monotonic()-last_receive > 360:
                            raise ConnectionError('Twitch chat stopped responding')
                        continue
                    if not packet:
                        break
                    last_receive = time.monotonic()
                    buffer += packet
                    while b'\r\n' in buffer:
                        part, buffer = buffer.split(b'\r\n', 1)
                        line = part.decode('utf-8', 'replace')
                        if line.startswith('PING '):
                            conn.sendall(b'PONG ' + part[5:] + b'\r\n')
                        message = parse_message(line, channel)
                        if message:
                            hour = int(message['at']//3600)
                            with (folder/f'{hour}.jsonl').open('a', encoding='utf-8') as out:
                                out.write(json.dumps(message, ensure_ascii=False)+'\n')
                            if not logged:
                                LOG.info('Twitch: received public chat messages from #%s', channel)
                                logged = True
                            if hour != active_hour:
                                active_hour = hour
                                for old in folder.glob('*.jsonl'):
                                    if old.stem.isdigit() and int(old.stem) < hour-24:
                                        old.unlink(missing_ok=True)
        except OSError as error:
            LOG.warning('Twitch chat #%s: %s', channel, error)
        stop.wait(10)


def read_window(folder: Path, start, end):
    messages = []
    for hour in range(int(start//3600), int(end//3600)+1):
        path = folder/f'{hour}.jsonl'
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                message = json.loads(line)
                if start <= message['at'] <= end:
                    messages.append(message)
            except (ValueError, KeyError, TypeError):
                continue
    return messages


def chat_context(messages, start, end):
    """Use chat as noisy corroboration, preserving the original message text."""
    near = [m for m in messages if start-22 <= m['offset'] <= end+24]
    peaks = {}
    for m in near:
        if REACTION.search(m['text']):
            bucket = int(m['offset']//5)*5
            peaks[bucket] = peaks.get(bucket, 0)+1
    relevant = [m for m in near if len(m['text']) >= 12 and not REACTION.fullmatch(m['text'])]
    if len(relevant)>12:
        relevant = [relevant[i*(len(relevant)-1)//11] for i in range(12)]
    unique = list({m['text'].casefold():m for m in relevant}.values())
    shown = {f'C{i}':m for i,m in enumerate(unique,1)}
    lines = [f'{key} ({m["offset"]:.0f}с): {json.dumps(m["text"][:120], ensure_ascii=False)}' for key,m in shown.items()]
    if peaks:
        lines.append('Всплески смеха в чате (секунда записи: количество за 5 секунд): '+str(dict(sorted(peaks.items()))))
    return shown, '\n'.join(lines)

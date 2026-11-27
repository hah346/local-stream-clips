"""Evidence and audio confidence checks for local editorial decisions."""
import math
import re

QUALITY_VERSION = 4
DIMENSIONS = ('hook', 'clarity', 'payoff', 'emotion', 'standalone')


def slot_context(stream_title='', transcript=''):
    """Identify casino streams and slot language before editorial scoring."""
    source = f'{stream_title} {transcript}'.lower().replace('ё', 'е')
    if re.search(r'\b(?:слот(?:ы|ах|ами|ов)?|казино|казик(?:а|е|у|ом)?|dragonmine|бонусба[её]в?\w*|фриспин\w*|free\s*spins?)\b', source):
        return True
    signals = (
        r'\b(?:прокрут\w*|спин\w*|барабан\w*)\b',
        r'\b(?:копе\w+|выигрыш\w*|выплат\w*|занос\w*)\b',
        r'\b(?:деп\s*[:=]|депозит\w*|ставк\w*)',
    )
    return sum(bool(re.search(pattern, source)) for pattern in signals) >= 2


def live_editorial_ready(item):
    return (item.get('quality_version') == QUALITY_VERSION
            and item.get('editorial_verified') is True
            and not slot_context(item.get('stream_title', ''), f"{item.get('text', '')} {item.get('chat_quote', '')}"))


def editorial_schema():
    properties = {
        'accept': {'type':'boolean'},
        'reason': {'type':'string'},
        'quality': {'type':'object','properties':{k:{'type':'integer','enum':[0,1,2]} for k in DIMENSIONS},
                    'required':list(DIMENSIONS),'additionalProperties':False},
        'hook_quote': {'type':'string'}, 'payoff_quote': {'type':'string'},
        **{k:{'type':'boolean'} for k in ('complete_start','complete_end','title_accurate','not_routine')},
        'kind': {'type':'string'}, 'title': {'type':'string'}, 'caption': {'type':'string'},
        'layout': {'enum':['game','chat','chat_game','chat_meme']},
        'chat_quote': {'type':'string'},
        'chat_message_id': {'type':'string'},
        'hashtags': {'type':'array','items':{'type':'string'},'minItems':3,'maxItems':6},
        'meme_id': {'type':['string','null']}, 'meme_reason': {'type':'string'}, 'meme_quote': {'type':'string'},
    }
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


def tokens(text):
    return re.findall(r'[\w]+', str(text).lower().replace('ё', 'е'))


def quote_position(text, quote, *, minimum_words=3):
    source, excerpt = tokens(text), tokens(quote)
    if len(excerpt) < minimum_words:
        return None
    for i in range(len(source)-len(excerpt)+1):
        if source[i:i+len(excerpt)] == excerpt:
            return i
    return None


def transcript_quality(rows, duration=None):
    words = [w for r in rows for w in r.get('words', []) if str(w.get('word', '')).strip()]
    values = [float(w['probability']) for w in words if 'probability' in w and math.isfinite(float(w['probability']))]
    if not values:
        return {'available': False, 'passed': False, 'reason': 'No word confidence'}
    mean = sum(values)/len(values)
    low = sum(p < .45 for p in values)/len(values)
    return {'available': True, 'passed': len(words) >= 8 and mean >= .65 and low <= .35,
            'words': len(words), 'mean_probability': round(mean, 3), 'low_confidence_ratio': round(low, 3)}


def editorial_verdict(clip, reply, minimum=8):
    if reply.get('accept') is not True:
        return None
    if any(reply.get(k) is not True for k in ('complete_start', 'complete_end', 'title_accurate', 'not_routine')):
        return None
    raw = reply.get('quality', {})
    if not isinstance(raw, dict):
        return None
    scores = {}
    for key in DIMENSIONS:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 2:
            return None
        scores[key] = float(value)
    total = sum(scores.values())
    if total < minimum or scores['clarity'] < 2 or scores['standalone'] < 2 or scores['hook'] < 1 or scores['payoff'] < 1:
        return None
    hook = quote_position(clip['text'], reply.get('hook_quote', ''))
    payoff_quote = reply.get('payoff_quote', '')
    payoff = quote_position(clip['text'], payoff_quote)
    if payoff is None and reply.get('layout') in {'chat','chat_game','chat_meme'}:
        question = reply.get('chat_quote', '')
        question_pos = quote_position(clip['text'], question)
        short_reply = quote_position(clip['text'], payoff_quote, minimum_words=1)
        if question_pos is not None and question_pos <= 15 and short_reply is not None:
            if short_reply >= question_pos + len(tokens(question)):
                payoff = short_reply
    if hook is None or hook > 35 or payoff is None:
        return None
    if len(str(reply.get('reason', '')).strip()) < 15:
        return None
    return {'quality_version': QUALITY_VERSION, 'quality': scores, 'score': total,
            'hook_quote': reply['hook_quote'], 'payoff_quote': reply['payoff_quote'], 'editorial_verified': True}


def meme_window(rows, quote, duration):
    words = [w for r in rows for w in r.get('words', [])]
    # Match normalized word tokens while retaining the original audio timestamps.
    timeline = [(t, w['start'], w['end']) for w in words for t in tokens(w.get('word', ''))]
    position = quote_position(' '.join(t[0] for t in timeline), quote)
    if position is None:
        return max(0, duration-4), duration
    end_index = min(len(timeline)-1, position+len(tokens(quote))-1)
    return max(0, timeline[position][1]-.15), min(duration, timeline[end_index][2]+1.2)

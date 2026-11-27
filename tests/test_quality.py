import copy
import json
from pathlib import Path
import tempfile
import unittest
from editorial_quality import editorial_verdict, transcript_quality, meme_window
from tiktok_bot import queue_sort_key


class EditorialQualityTests(unittest.TestCase):
    def setUp(self):
        self.clip={'text':'Купил дорогой микрофон для стрима. Теперь слышно как соседи играют лучше меня.'}
        self.reply={'accept':True,'complete_start':True,'complete_end':True,'title_accurate':True,
                    'not_routine':True,'quality':{'hook':2,'clarity':2,'payoff':2,'emotion':1,'standalone':2},
                    'hook_quote':'Купил дорогой микрофон','payoff_quote':'соседи играют лучше меня',
                    'reason':'Законченная шутка: дорогой микрофон слышит более умелых соседей.'}

    def test_invented_payoff_or_hook_cannot_pass(self):
        self.assertIsNotNone(editorial_verdict(self.clip,self.reply))
        for key in ('hook_quote','payoff_quote'):
            reply=copy.deepcopy(self.reply);reply[key]='Полетел на Луну вчера'
            self.assertIsNone(editorial_verdict(self.clip,reply))

    def test_high_total_does_not_override_missing_context_or_routine_moment(self):
        for key in ('complete_start','complete_end','title_accurate','not_routine'):
            reply=copy.deepcopy(self.reply);reply[key]=False
            self.assertIsNone(editorial_verdict(self.clip,reply))
        reply=copy.deepcopy(self.reply);reply['quality']['clarity']=1
        self.assertIsNone(editorial_verdict(self.clip,reply))
        reply=copy.deepcopy(self.reply);reply['quality']['emotion']=float('nan')
        self.assertIsNone(editorial_verdict(self.clip,reply))

    def test_poor_asr_or_empty_silence_cannot_pass(self):
        def rows(prob):return [{'words':[{'word':str(i),'probability':prob} for i in range(12)]}]
        self.assertTrue(transcript_quality(rows(.9))['passed'])
        self.assertFalse(transcript_quality(rows(.3))['passed'])
        self.assertFalse(transcript_quality([])['passed'])

    def test_meme_is_timed_to_actual_quote(self):
        rows=[{'words':[{'word':w,'start':i,'end':i+.7} for i,w in enumerate('вот это точно был мой план'.split())]}]
        start,end=meme_window(rows,'был мой план',8)
        self.assertAlmostEqual(start,2.85)
        self.assertAlmostEqual(end,6.9)
        self.assertEqual(meme_window(rows,'несуществующая длинная цитата',3),(0,3))

    def test_stronger_verified_clip_beats_newer_weaker_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            strong,new=Path(tmp)/'strong.mp4',Path(tmp)/'new.mp4'
            for p,score,captured in ((strong,9.5,100),(new,8,200)):
                p.write_bytes(b'video')
                p.with_suffix('.json').write_text(json.dumps({'origin':'live','captured_at':captured,
                    'score':score,'editorial_verified':True}),encoding='utf-8')
            self.assertGreater(queue_sort_key(strong),queue_sort_key(new))


if __name__=='__main__':unittest.main()

import tempfile
import unittest
from pathlib import Path
from clip_factory import ass_text, ass_time, deduplicate, make_ass, subtitle_events, validate_candidates, short_units, diverse_clips, generated_metadata
from night_runner import in_window
from datetime import datetime


class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"min_clip_seconds": 8, "max_clip_seconds": 55, "min_score": 7}
        self.rows = [{"start": 100+i*5, "end": 104+i*5, "text": str(i)} for i in range(20)]

    def test_model_cannot_invent_timestamps_or_out_of_bounds_ids(self):
        entries = [{"start_id": 0, "end_id": 2, "score": 8, "title": "ok"},
                   {"start_id": -1, "end_id": 2, "score": 9, "title": "bad"},
                   {"start_id": 0, "end_id": 99, "score": 9, "title": "bad"},
                   {"start_id": 0, "end_id": 19, "score": 9, "title": "too long"},
                   {"start_id": 0, "end_id": 2, "score": float("nan"), "title": "bad"}]
        valid = validate_candidates(entries, self.rows, self.cfg)
        self.assertEqual(len(valid), 1)
        self.assertEqual((valid[0]["start"], valid[0]["end"]), (99.78, 114.35))

    def test_overlap_is_removed_across_windows_and_previous_runs(self):
        clips = [{"start": 10, "end": 30, "score": 7}, {"start": 15, "end": 40, "score": 9},
                 {"start": 40, "end": 60, "score": 8}, {"start": 100, "end": 120, "score": 8}]
        selected = deduplicate(clips, 3, [{"start": 95, "end": 105}])
        self.assertEqual([c["start"] for c in selected], [15, 40])

    def test_subtitles_are_clamped_and_ass_injection_is_escaped(self):
        rows = [{"words": [{"start": -.2, "end": .5, "word": "Первое"},
                            {"start": .5, "end": 2.5, "word": "{\\pos(0,0)}"}]}]
        events = subtitle_events(rows, 2)
        self.assertTrue(events)
        self.assertTrue(all(0 <= a < b <= 2 for a, b, _ in events))
        self.assertNotIn("{\\pos", ass_text("{\\pos(0,0)}"))
        self.assertEqual(ass_time(59.999), "0:01:00.00")

    def test_ass_uses_relative_word_time_not_vod_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"test.ass"
            make_ass(dest, "Стример удивился", [{"words": [{"start": 0, "end": 1, "word": "Привет"}]}], 10)
            data = dest.read_text(encoding="utf-8-sig")
            self.assertIn("PlayResY: 1920", data)
            self.assertIn("Dialogue: 3,0:00:00.00,0:00:01.00", data)

    def test_meme_layout_keeps_subtitles_in_the_text_band(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'meme.ass'
            make_ass(p,'Думал, что бан',[{'words':[{'start':0,'end':1,'word':'Блять'}]}],3,meme_mode=True)
            content=p.read_text(encoding='utf-8-sig')
            self.assertIn('pos(540,665)',content)
            self.assertIn('pos(515,790)',content)
            self.assertIn('Блять',content)

    def test_generated_description_and_tags_are_bounded_and_deduplicated(self):
        result=generated_metadata({'caption':'Описание\nмомента','hashtags':['#Ведущий','ведущий','#Стример','реакция!']})
        self.assertEqual(result['caption'],'Описание момента')
        self.assertEqual(result['hashtags'],['ведущий','стример','реакция'])
        self.assertTrue(result['metadata_valid'])
        self.assertFalse(generated_metadata({})['metadata_valid'])

    def test_night_window_boundaries_and_cross_midnight(self):
        self.assertTrue(in_window(datetime(2026, 11, 20, 3, 0), "03:00", "09:00"))
        self.assertFalse(in_window(datetime(2026, 11, 20, 9, 0), "03:00", "09:00"))
        self.assertFalse(in_window(datetime(2026, 11, 20, 21, 0), "03:00", "09:00"))
        self.assertTrue(in_window(datetime(2026, 11, 20, 1, 0), "23:00", "07:00"))

    def test_long_whisper_segment_is_cut_at_existing_word_boundaries(self):
        words = [{"start": i, "end": i+.8, "word": str(i)} for i in range(30)]
        units = short_units([{"start": 0, "end": 30, "text": "long", "words": words}])
        self.assertGreater(len(units), 1)
        self.assertTrue(all(u["end"]-u["start"] <= 6 for u in units))
        self.assertEqual([w for u in units for w in u["words"]], words)

    def test_diversity_prefers_a_new_kind_among_comparable_candidates(self):
        clips=[{"start":0,"end":10,"score":8.5,"kind":"funny_story"},
               {"start":20,"end":30,"score":8,"kind":"unexpected_reaction"}]
        result=diverse_clips(clips,1,["funny_story"]*3)
        self.assertEqual(result[0]["kind"],"unexpected_reaction")

    def test_diversity_preserves_quality_and_nonoverlapping_selection(self):
        clips=[{"start":0,"end":10,"score":10,"kind":"funny_story"},
               {"start":5,"end":15,"score":9,"kind":"slip"},
               {"start":20,"end":30,"score":7,"kind":"game_fail"}]
        result=diverse_clips(clips,2,["funny_story"])
        self.assertEqual([c["start"] for c in result],[0,20])


if __name__ == "__main__": unittest.main()

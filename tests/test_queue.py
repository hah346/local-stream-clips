import tempfile
import unittest
from pathlib import Path
import sqlite3
from contextlib import closing

from tiktok_bot import fingerprint, mark, metadata, ai_disclosure, auto_ready, moscow_midnight
import json


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "кот_в_космосе.mp4"
        self.path.write_bytes(b"sample-content")
        self.config = {"hashtags": ["ии", "нейросеть", "aivideo"], "max_hashtags": 6}

    def test_sidecar_overrides_filename_and_preserves_explicit_tags(self):
        self.path.with_suffix(".txt").write_text("Робот гуляет #Роботы #роботы", encoding="utf-8")
        caption = metadata(self.path, self.config)
        self.assertIn("Робот гуляет", caption)
        self.assertNotIn("котики", caption)
        self.assertEqual(caption.count("#роботы"), 1)
        self.assertIn("Создано с помощью ИИ.", caption)
        self.assertLessEqual(caption.count("#"), 6)

    def test_rename_does_not_change_identity(self):
        original = fingerprint(self.path)
        renamed = self.path.rename(self.path.with_name("renamed.mp4"))
        self.assertEqual(original, fingerprint(renamed))
        renamed.write_bytes(b"changed-video")
        self.assertNotEqual(original, fingerprint(renamed))

    def test_stream_clip_is_not_mislabeled_as_synthetic(self):
        self.path.with_suffix(".json").write_text(json.dumps({"factory": True, "ai_generated": False,
             "caption": "Стример удивился\nYT: examplechannel", "hashtags": ["ведущий", "стример", "ведущий"]}), encoding="utf-8")
        caption = metadata(self.path, self.config)
        self.assertNotIn("Создано с помощью ИИ", caption)
        self.assertNotIn("космос", caption)
        self.assertEqual(caption.count("#ведущий"), 1)
        self.assertFalse(ai_disclosure(self.path))
        self.assertTrue(auto_ready({"post": "button", "success": ".ok"}, False))
        self.assertFalse(auto_ready({"post": "button", "success": ".ok"}, True))

    def test_daily_boundary_is_moscow_midnight(self):
        # 2026-11-19 22:00 UTC is 2026-11-20 01:00 Moscow.
        from datetime import datetime, timezone
        now = datetime(2026, 11, 19, 22, tzinfo=timezone.utc).timestamp()
        expected = datetime(2026, 11, 19, 21, tzinfo=timezone.utc).timestamp()
        self.assertEqual(moscow_midnight(now), expected)

    def test_uncertain_is_persisted_before_confirmation(self):
        db_path = Path(self.tmp.name) / "queue.sqlite"
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("CREATE TABLE jobs (hash TEXT PRIMARY KEY, file TEXT, status TEXT, updated REAL)")
            mark(db, "abc", self.path, "uncertain")
        with closing(sqlite3.connect(db_path)) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs WHERE hash='abc'").fetchone()[0], "uncertain")
            mark(db, "abc", self.path, "published")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()

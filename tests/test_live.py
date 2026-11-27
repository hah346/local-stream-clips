import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from live_watcher import stream_key, text_similarity, process_block, clean_live_cache, ready_blocks
from clip_factory import write_json, read_json
from tiktok_bot import queue_sort_key
import time


class LiveTests(unittest.TestCase):
    def test_unreadable_block_does_not_stop_scan_or_destroy_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'stream'
            folder.mkdir()
            corrupt=folder/'100.ready.json'
            corrupt.write_bytes(bytes(530))
            footage=folder/'100.mp4'
            footage.write_bytes(b'recorded footage')
            good=folder/'200.ready.json'
            write_json(good,{'status':'pending','captured_at':time.time()})
            with patch('live_watcher.LIVE',root), self.assertLogs('factory',level='WARNING'):
                self.assertEqual([path for path,_ in ready_blocks()],[good])
                clean_live_cache({'live_retention_hours':24})
            self.assertEqual(corrupt.read_bytes(),bytes(530))
            self.assertEqual(footage.read_bytes(),b'recorded footage')

    def test_stream_identity_changes_when_a_new_broadcast_starts(self):
        source={"url":"https://kick.com/examplechannel"}
        self.assertEqual(stream_key(source,{"id":"one"}),stream_key(source,{"id":"one"}))
        self.assertNotEqual(stream_key(source,{"id":"one"}),stream_key(source,{"id":"two"}))

    def test_simulcast_speech_is_deduplicated_despite_punctuation(self):
        a="Я только что увидел огромную тарелку прямо над лесом!"
        b="Я только что увидел огромную тарелку прямо над лесом"
        self.assertEqual(text_similarity(a,b),1)
        self.assertLess(text_similarity(a,"Сегодня мы начнём новую игру с самого начала"),.1)

    def test_expired_capture_is_not_sent_to_inference_or_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"old.ready.json"
            write_json(p,{"status":"pending","captured_at":time.time()-48*3600})
            with patch('live_watcher.transcribe') as transcribe:
                self.assertEqual(process_block(p,{"live_max_age_hours":24}),[])
                transcribe.assert_not_called()
            self.assertEqual(read_json(p)["status"],"expired")

    def test_cleanup_is_limited_to_our_raw_capture_and_keeps_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"live";folder=root/"stream";folder.mkdir(parents=True)
            raw=folder/"123.mp4";raw.write_bytes(b"raw")
            other=folder/"personal.mp4";other.write_bytes(b"keep")
            ready=folder/"123.ready.json"
            write_json(ready,{"captured_at":time.time()-48*3600,"status":"done","video":str(other)})
            with patch('live_watcher.LIVE',root):clean_live_cache({"live_retention_hours":24})
            self.assertFalse(raw.exists())
            self.assertTrue(other.exists())
            self.assertTrue(ready.exists())

    def test_upload_queue_prefers_fresh_live_material(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b=Path(tmp)/"a.mp4",Path(tmp)/"b.mp4"
            a.write_bytes(b"a");b.write_bytes(b"b")
            write_json(a.with_suffix('.json'),{"origin":"live","captured_at":100})
            write_json(b.with_suffix('.json'),{"origin":"live","captured_at":200})
            self.assertGreater(queue_sort_key(b),queue_sort_key(a))


if __name__=='__main__':unittest.main()

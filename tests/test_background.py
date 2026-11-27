import json
import os
import subprocess
import tempfile
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from background_runtime import NO_WINDOW, process_names
from clip_factory import active_games, ffmpeg, probe


class BackgroundTests(unittest.TestCase):
    def test_model_guard_stops_server_on_owner_death_and_stop_marker(self):
        root = Path(__file__).resolve().parents[1]
        for stop_owner in (True, False):
            with self.subTest(stop_owner=stop_owner), tempfile.TemporaryDirectory() as directory:
                marker = Path(directory) / 'stop'
                ready = Path(directory) / 'ready'
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                child = (
                    'import socket,time;from pathlib import Path;'
                    f's=socket.socket();s.bind(("127.0.0.1",{port}));s.listen();'
                    f'Path({str(ready)!r}).touch();time.sleep(60)'
                )
                owner = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'], creationflags=NO_WINDOW)
                guard = subprocess.Popen([sys.executable, str(root/'llm_guard.py'), '--owner', str(owner.pid),
                    '--stop-file', str(marker), '--', sys.executable, '-c', child], creationflags=NO_WINDOW)
                try:
                    deadline = time.monotonic()+10
                    while not ready.exists() and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue(ready.exists(), 'Guard did not launch server')
                    if stop_owner:
                        owner.terminate();owner.wait(timeout=5)
                    else:
                        marker.touch()
                    guard.wait(timeout=8)
                    with socket.socket() as sock:
                        self.assertNotEqual(sock.connect_ex(('127.0.0.1', port)), 0, 'Orphan server remains alive')
                finally:
                    marker.touch()
                    if owner.poll() is None:owner.terminate()
                    owner.wait(timeout=5)
                    try:guard.wait(timeout=15)
                    except subprocess.TimeoutExpired:guard.kill();guard.wait()

    def test_checking_games_does_not_spawn_a_console_process(self):
        with patch('clip_factory.process_names', return_value={'python.exe', 'cs2.exe'}), \
             patch('subprocess.run') as run:
            self.assertEqual(active_games({'pause_processes':['CS2.EXE']}), {'cs2.exe'})
            run.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows process enumeration')
    def test_native_process_list_contains_current_interpreter(self):
        import sys
        self.assertIn(Path(sys.executable).name.lower(), process_names())

    def test_media_helpers_hide_their_console_windows(self):
        with patch('clip_factory.shutil.which', return_value='ffmpeg.exe'), \
             patch('clip_factory.subprocess.run') as run:
            run.return_value.returncode=0
            ffmpeg(['-version'])
            self.assertEqual(run.call_args.kwargs['creationflags'], NO_WINDOW)
            run.return_value.stdout=b'{"streams":[]}'
            self.assertEqual(probe('sample.mp4'), {'streams':[]})
            self.assertEqual(run.call_args.kwargs['creationflags'], NO_WINDOW)


if __name__ == '__main__': unittest.main()

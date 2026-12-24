"""The health check ends a server that stopped answering, and only that one."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import signal
import socket
import tempfile
import threading

from django.test import SimpleTestCase

from api import healthwatch


class HealthWatchTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.memory, self.killed = Path(folder.name), Path(folder.name) / "misses", []

    def run_with(self, *states):
        return [healthwatch.check("url", self.memory, ask=lambda url, state=state: state, find=lambda: [7],
                                  kill=lambda *call: self.killed.append(call)) for state in states]

    def test_three_silent_checks_in_a_row_end_the_server_once(self):
        self.assertEqual((self.run_with(False, False, True, False, False), self.killed), ([1, 1, 0, 1, 1], []))
        self.assertEqual((self.run_with(False), self.killed), ([1], [(7, signal.SIGKILL)]))
        self.assertEqual((self.run_with(False, False), len(self.killed)), ([1, 1], 1))

    def test_a_server_that_is_starting_is_left_alone(self):
        self.assertEqual((self.run_with(None, None, None, None), self.killed), ([1, 1, 1, 1], []))

    def test_an_answer_of_any_kind_silence_and_nobody(self):
        class Broken(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_error(500)

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Broken)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertIs(healthwatch.answers(f"http://127.0.0.1:{server.server_port}/"), True)
        with socket.socket() as silent:  # accepts and never answers, as a stuck worker does
            silent.bind(("127.0.0.1", 0))
            silent.listen()
            self.assertIs(healthwatch.answers(f"http://127.0.0.1:{silent.getsockname()[1]}/", 0.3), False)
            port = silent.getsockname()[1]
        self.assertIsNone(healthwatch.answers(f"http://127.0.0.1:{port}/", 0.3))

    def test_only_uvicorn_and_never_process_one(self):
        for number, words in ((1, "/opt/venv/bin/uvicorn api"), (7, "/opt/venv/bin/python\0/opt/venv/bin/uvicorn\0api"),
                              (8, "/opt/venv/bin/python\0/opt/venv/bin/uvicorn\0api"), (9, "/bin/sh\0-c\0echo\0uvicorn"), (10, "postgres")):
            (self.folder / str(number)).mkdir()
            (self.folder / str(number) / "cmdline").write_text(words + "\0")
        (self.folder / "self").mkdir()
        self.assertEqual(sorted(healthwatch.servers(self.folder)), [7, 8])

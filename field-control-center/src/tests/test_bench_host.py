import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_host import journal_delta, quantile, run


class LocalStatus(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/status":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"system": self.server.sample}).encode())

    def log_message(self, *args):
        pass


class HostSamplerTests(unittest.TestCase):
    def test_measure_only_successful_get_and_keep_missing_values_null(self):
        with HTTPServer(("127.0.0.1", 0), LocalStatus) as server:
            server.sample = {"cpu_temp": 90, "throttled": {}, "is_stale": True}
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                args = SimpleNamespace(config="A", seconds=0.6, interval=.5, pid=None,
                                       scenario="fixture", disk="", nic="", port=server.server_port)
                stats = run(args)
                self.assertEqual(stats["http_ok"], 1)
                self.assertEqual(stats["http_failure"], 0)
                self.assertEqual(stats["stale_status_samples"], 1)
                self.assertIsNone(stats["cpu_temp_max_c"])
                self.assertIsNone(stats["disk_write_bytes"])
                self.assertIsNone(stats["throttled_positive_samples"])
            finally:
                server.shutdown()
                worker.join()

    def test_failed_probe_has_no_latency(self):
        args = SimpleNamespace(config="D", seconds=.6, interval=.5, pid=None,
                               scenario="fixture", disk="", nic="", port=1)
        with patch("bench_host.read_status", side_effect=TimeoutError), patch("bench_host.journal_health", return_value={}):
            stats = run(args)
        self.assertEqual(stats["http_failure"], 1)
        self.assertIsNone(stats["http_get_status_p95_ms"])
        self.assertEqual(quantile(range(1, 101), .95), 95)

    def test_journal_deltas_require_same_run_and_accounted_window(self):
        start = dict(run_id="example", submitted=10, written=10, dropped=0,
                     pending=0, write_failures=0, rotations=0)
        end = dict(start, submitted=14, written=13, dropped=1)
        self.assertEqual(journal_delta(start, end, 2)["loss_fraction"], .25)
        self.assertIsNone(journal_delta(start, dict(end, run_id="other"), 2))
        self.assertIsNone(journal_delta(start, dict(end, pending=1), 2)["loss_fraction"])


if __name__ == "__main__":
    unittest.main()

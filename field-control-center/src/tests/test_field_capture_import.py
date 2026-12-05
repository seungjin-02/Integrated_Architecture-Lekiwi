import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pc-operations"))
from import_field_capture import convert


class FieldCaptureImportTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "field-50cm-nav-goal-20261111-143620.jsonl"

    def write(self, rows):
        self.path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    def test_repeated_states_are_one_observation_per_goal(self):
        rows = []
        for n, goal in enumerate(("a" * 32, "a" * 32, "b" * 32)):
            rows.append({"elapsed": n, "message": {"type": "status", "navigation": {
                "goal_id": goal, "state": "rejected", "message": "private-text"}}})
        rows += [{"elapsed": 3, "message": {"type": "scan", "points": ["private-text"]}},
                 {"elapsed": 4, "step": "nav_stopped", "state": "stopped", "file": "private-text"}]
        self.write(rows)
        report = convert(self.path)
        self.assertEqual(report, convert(self.path))
        self.assertEqual(["rejected", "rejected", "stopped"], [e["outcome"] for e in report["events"]])
        self.assertEqual([1, 3, 5], [e["payload"]["source_line"] for e in report["events"]])
        self.assertEqual(report["events"][0]["occurred_at"], "2026-11-11T05:36:20.000+00:00")
        self.assertNotIn("private-text", json.dumps(report))
        self.assertEqual(report["import_summary"]["rows_without_event"], 2)
        self.assertNotIn("health", report)

    def test_cleanup_is_not_a_goal_result_and_unlinked_terminal_stays_unlinked(self):
        self.write([{"step": "roundtrip_goal", "elapsed": 1, "leg": "outbound", "goal_id": "a"*32},
                    {"step": "roundtrip_leg_succeeded", "elapsed": 2, "leg": "outbound"},
                    {"step": "nav_stopped", "elapsed": 3, "state": "failed"},
                    {"step": "stationary_nav_goal_blocked", "elapsed": 4}])
        goal, arrival, cleanup, guard = convert(self.path)["events"]
        self.assertEqual(goal["operation_id"], "a" * 32)
        self.assertNotIn("operation_id", arrival)
        self.assertEqual((cleanup["stage"], cleanup["outcome"]), ("process.navigation", "failed"))
        self.assertEqual((guard["stage"], guard["payload"]["severity"]), ("field.guard", "info"))

    def test_damaged_input_is_counted_and_sensor_only_input_is_rejected(self):
        self.path.write_bytes(b'{"elapsed": 0, "step": "prepared"}\n{torn\n'
                              b'{"elapsed": 2, "step": "nav_succeeded"}')
        report = convert(self.path)
        self.assertEqual(report["import_summary"]["invalid_rows"], 1)
        self.assertEqual(report["events"][0]["payload"]["source_line"], 3)
        self.write([{"elapsed": 0, "message": {"type": "scan", "points": []}}])
        with self.assertRaises(ValueError):
            convert(self.path)

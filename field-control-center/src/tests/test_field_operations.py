"""Fault-injection gates for the optional journal; no ROS, network or live storage."""

import ast
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lekiwi_web_operator"), str(ROOT / "prepared-native")]
from xlerobot_web_operator.field_operations import NAV_ABORT_REASONS, SENSOR_FRESH_AGE, OperationsJournal
from xlerobot_web_operator.shared_http import make_request_handler
import test_operator_coexistence as transport_fixture


class FieldOperationsTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))

    def journal(self, **options):
        journal = OperationsJournal(self.directory, **options)
        self.addCleanup(journal.close)
        return journal

    def native_fault(self, journal):
        journal.native_event({"type": "event", "level": "warn", "message": "자율 주행: 목표에 가지 못했습니다"})

    def test_queue_full_and_disk_blocked_do_not_block_estop(self):
        journal = self.journal(capacity=3)
        started, release, finished = Event(), Event(), Event()
        original_append = journal._append

        def slow_disk(record):
            started.set()
            self.assertTrue(release.wait(4))
            original_append(record)

        case = transport_fixture.OperatorCoexistence()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.robot._node = Mock()
        case.handler = make_request_handler(
            ROOT / "runtime/mobile.example.json", map_dir=self.directory,
            library=self.directory / "lib.json", operations=journal,
        )
        result = []

        def stop():
            result.append(case.request("/api/estop", "no-lease", {}))
            finished.set()

        with patch.object(journal, "_append", slow_disk):
            journal.start()
            try:
                journal.command_request("/api/nav/goal", {})
                self.assertTrue(started.wait(1))
                for _ in range(8):
                    journal.command_request("/api/nav/goal", {})
                runner = Thread(target=stop, daemon=True)
                runner.start()
                self.assertTrue(finished.wait(1), "emergency stop waited on journal I/O")
                self.assertEqual(result[0][0], 200)
                case.robot._node.post.assert_any_call(case.robot._emergency_stop_in_ros, 1)
            finally:
                release.set()
            journal.close()
        self.assertGreater(journal.summary()["dropped"], 0)
        self.assertIn("/api/estop", [r["payload"].get("route") for r in journal.export()["events"]])

    def test_failed_storage_is_visible_and_shutdown_does_not_retry_forever(self):
        journal = self.journal()
        with patch.object(journal, "_append", side_effect=OSError("sensitive disk path")):
            journal.start()
            self.native_fault(journal)
            journal.close()
        summary = journal.summary()
        self.assertGreaterEqual(summary["write_failures"], 1)
        self.assertGreaterEqual(summary["dropped"], 1)
        self.assertNotIn("sensitive disk path", json.dumps(summary))
        self.assertEqual(journal.export()["events"], [])

    def test_private_or_raw_data_does_not_cross_log_boundary(self):
        journal = self.journal()
        journal.start()
        journal.native_event({"type": "log", "lines": ["SECRET_CREDENTIAL"]})
        journal.native_event({"type": "event", "level": "error", "message": "SECRET_CREDENTIAL"})
        body = {"password": "SECRET_CREDENTIAL", "ranges": [999999], "token": "SECRET_CREDENTIAL"}
        trace = journal.command_request("/api/nav/goal", body)
        journal.command_result("/api/nav/goal", body, trace, {"ok": False, "code": "conflict", "message": "SECRET_CREDENTIAL"})
        journal.close()
        data = json.dumps(journal.export())
        self.assertNotIn("SECRET_CREDENTIAL", data)
        self.assertNotIn("999999", data)

    def test_goal_results_are_not_assigned_to_an_unproven_request(self):
        journal = self.journal()
        journal.start()
        traces = [journal.command_request("/api/nav/goal", {}) for _ in range(2)]
        self.assertTrue(all(traces))
        self.assertNotEqual(*traces)
        for trace in reversed(traces):
            journal.command_result("/api/nav/goal", {}, trace, {"ok": True, "code": "ok"})
        self.native_fault(journal)
        journal.close()
        records = journal.export()["events"]
        self.assertEqual([sum(r["trace_id"] == trace for r in records) for trace in traces], [2, 2])
        self.assertTrue(any(r["outcome"] == "aborted" and r["trace_id"] is None for r in records))

    def test_status_dedup_and_sensor_off_is_distinct_from_missing(self):
        journal = self.journal()
        journal.start()
        sample = {"rates": {"scan": 9}, "ages": {"scan": 0.03}, "navigation": {"state": "active"},
                  "system": {"cpu_temp": 44, "is_stale": False}}
        for _ in range(30):
            journal.observe_status(sample)
        for age in (1.5, 2.0, 2.1):
            sample["ages"] = {"scan": age}
            journal.observe_status(sample)
            self.assertEqual(bool(journal.summary()["recent"]), age > 2.0)
        sample["rates"] = {"scan": None}
        journal.observe_status(sample)
        journal.close()
        sensors = [r["outcome"] for r in journal.export()["events"] if r["stage"] == "sensor.scan"]
        self.assertEqual(sensors, ["fresh", "stale", "unobserved"])

    def test_aborted_retains_only_exact_native_reason_and_only_proven_goal_id(self):
        journal = self.journal()
        journal.start()
        label = "목표에 가지 못했습니다"
        known = "로봇의 이동 진행이 확인되지 않았습니다. 바퀴와 주변 장애물을 확인하세요."
        for suffix in (known, known + " PRIVATE_NOTE", "임의 메시지"):
            journal.native_event({"type": "event", "message": f"자율 주행: {label}: {suffix}"})
        journal.observe_status({"navigation": {"state": "aborted", "goal_id": "a" * 32,
                                               "message": f"{label}: {known}"}})
        journal.close()
        rows = journal.export()["events"]
        self.assertEqual([row["reason_code"] for row in rows],
                         ["no_progress", None, None, "no_progress"])
        self.assertEqual([row.get("operation_id") for row in rows], [None, None, None, "a" * 32])
        self.assertNotIn("PRIVATE_NOTE", json.dumps(rows))

    def test_reason_and_freshness_match_shipped_native_without_loading_ros(self):
        source = (ROOT / "prepared-native/lekiwi_web_operator/ros_node.py").read_text(encoding="utf-8")
        constants = {node.target.id: node.value for node in ast.parse(source).body
                     if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)}
        messages = set(ast.literal_eval(constants["GOAL_ABORT_DETAILS"]).values())
        self.assertEqual(messages, set(NAV_ABORT_REASONS) - {"주행 결과 응답을 받지 못했습니다."})
        age = constants["STALE_DATA_AGE"]
        if isinstance(age, ast.Name):
            age = constants[age.id]
        self.assertEqual(ast.literal_eval(age), SENSOR_FRESH_AGE)

    def test_two_active_goals_use_only_native_uuid_as_operation_evidence(self):
        journal = self.journal()
        journal.start()
        first, second = "a" * 32, "b" * 32
        path = "/api/nav/goal"
        trace = journal.command_request(path, {})
        journal.command_result(path, {}, trace, {"ok": True, "goal_id": first})
        for goal in (first, first, second, "private-unvalidated-value"):
            journal.observe_status({"navigation": {"state": "active", "goal_id": goal}})
        self.native_fault(journal)
        journal.close()
        rows = journal.export()["events"]
        self.assertEqual(next(r["operation_id"] for r in rows if r["stage"] == "command.result"), first)
        states = [r for r in rows if r["stage"] == "navigation.state"]
        self.assertEqual([r.get("operation_id") for r in states], [first, second, None])
        self.assertTrue(all(r["trace_id"] is None for r in states))
        self.assertNotIn("private-unvalidated-value", json.dumps(rows))
        self.assertNotIn("operation_id", next(r for r in rows if r["stage"] == "navigation.result"))

    def test_rotation_and_restart_read_previous_files(self):
        journal = self.journal(segment_bytes=4096, capacity=512)
        journal.start()
        for _ in range(100):
            self.native_fault(journal)
        journal.close()
        events = journal.export()["events"]
        self.assertGreater(len(events), 0)
        self.assertLess(len(events), 100)
        self.assertEqual(len(set(r["event_id"] for r in events)), len(events))
        files = list(self.directory.glob("*.jsonl"))
        self.assertLessEqual(len(files), 2)
        self.assertLessEqual(sum(f.stat().st_size for f in files), 8192)
        after_restart = self.journal(segment_bytes=4096)
        after_restart.start()
        after_restart.close()
        self.assertEqual([r["event_id"] for r in after_restart.export()["events"]],
                         [r["event_id"] for r in events])

    def test_late_snapshot_cannot_revert_sensor_recovery(self):
        journal = self.journal()
        journal.start()
        for stamp, age in [(1, 3), (3, 0.05), (2, 2.5)]:
            journal.observe_status({"time": stamp, "rates": {"scan": 8}, "ages": {"scan": age}})
        journal.close()
        records = journal.export()["events"]
        self.assertEqual([r["outcome"] for r in records], ["stale", "fresh"])

    def test_restart_with_torn_tail_keeps_both_neighboring_valid_records(self):
        journal = self.journal()
        journal.start()
        self.native_fault(journal)
        journal.close()
        with (self.directory / "current.jsonl").open("ab") as handle:
            handle.write(b'{"event_id":"incomplete')
        restarted = self.journal()
        restarted.start()
        self.native_fault(restarted)
        restarted.close()
        result = restarted.export()
        self.assertEqual([e["run_id"] for e in result["events"]], [journal.run_id, restarted.run_id])
        self.assertEqual(result["health"]["invalid_records"], 1)


if __name__ == "__main__":
    unittest.main()

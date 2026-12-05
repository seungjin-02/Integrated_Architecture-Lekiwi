"""WS resource bounds and viewer-independent safety contracts."""

import io
import json
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "prepared-native"))
from lekiwi_web_operator import hub as transport
from lekiwi_web_operator.processes import ProcessManager
from lekiwi_web_operator.system_info import SystemInfo

class SimulatedCondition:
    def __init__(self, session, duration):
        self.session = session
        self.duration = duration
        self.now = 0.0
        self.waits = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def monotonic(self):
        return self.now

    def wait(self, timeout):
        if timeout is None or timeout < 0 or self.waits > 10_000:
            raise AssertionError(f"sender lacks a finite next deadline at {self.now}")
        self.waits += 1
        self.now += timeout
        if self.now >= self.duration:
            self.session.is_closed = True


def sample(hub_module, channels, duration=2.0):
    robot = MagicMock()
    readers = {
        "map": robot.get_map, "scan": robot.get_scan,
        "plan": robot.get_plan, "camera": robot.get_camera_frame,
    }
    for reader in readers.values():
        reader.return_value = None
    hub = hub_module.Hub(robot, MagicMock(), MagicMock())
    hub.get_status = lambda viewer: {"type": "status"}
    hub._is_calibration_recording = lambda: False
    session = hub_module._ClientSession("fixture", MagicMock(), "fixture")
    clock = SimulatedCondition(session, duration)
    session.condition = clock
    session.channels = frozenset(channels)
    with patch.object(hub_module, "time", clock):
        hub._write_loop(session)
    if not session.is_closed:
        raise AssertionError("sender exited before the simulated disconnect")
    return {
        "timer_wakes": clock.waits,
        "status_messages": session.connection.send_text.call_count,
        "stream_reads": {name: reader.call_count for name, reader in readers.items()},
    }


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.robot = MagicMock()
        self.hub = transport.Hub(self.robot, MagicMock(), MagicMock())

    def session(self, name):
        return transport._ClientSession(name, MagicMock(), name)

    def test_absent_sources_respect_presentation_rates(self):
        idle = sample(transport, [])
        self.assertEqual(idle["status_messages"], 8)
        self.assertLessEqual(idle["timer_wakes"], 9)
        map_view = sample(transport, ["map", "scan", "plan"])
        self.assertLessEqual(map_view["stream_reads"]["map"], 2)
        self.assertLessEqual(map_view["stream_reads"]["plan"], 4)
        self.assertLessEqual(map_view["stream_reads"]["scan"], 11)
        self.assertEqual(map_view["status_messages"], 8)
        camera = sample(transport, ["camera/front"])
        self.assertLessEqual(camera["stream_reads"]["camera"], 31)
        self.assertGreaterEqual(camera["stream_reads"]["camera"], 28)

    def test_simultaneous_viewers_serialize_map_once_and_camera_stays_binary(self):
        self.robot.get_map.return_value = {"seq": 8, "png": b"png"}
        self.robot.get_camera_frame.return_value = (13, b"jpeg")
        viewers = [self.session(str(i)) for i in range(4)]
        barrier = threading.Barrier(len(viewers))

        def send(viewer):
            barrier.wait(timeout=2)
            self.hub._send_latest(viewer, {"map", "camera/front"}, {}, {}, 1.0)

        with patch.object(transport.base64, "b64encode", wraps=transport.base64.b64encode) as encoded:
            threads = [threading.Thread(target=send, args=(s,)) for s in viewers]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())
            self.assertEqual(encoded.call_count, 1)
        for viewer in viewers:
            message = json.loads(viewer.connection.send_text.call_args.args[0])
            self.assertEqual(message, {"type": "map", "seq": 8, "png": "cG5n"})
            viewer.connection.send_binary.assert_called_once_with(b"\x01jpeg")

    def test_status_redaction_is_viewer_specific(self):
        self.robot.get_status.return_value = {"control": {"holder": {"client_id": "owner"}}}
        self.assertEqual(self.hub.get_status("owner")["control"]["holder"]["client_id"], "owner")
        self.assertIsNone(self.hub.get_status("observer")["control"]["holder"]["client_id"])
        self.assertEqual(self.hub.get_status("owner")["control"]["holder"]["client_id"], "owner")

    def test_viewer_serializing_map_does_not_block_other_channels(self):
        self.robot.get_map.return_value = {"seq": 1, "png": b"png"}
        self.robot.get_scan.return_value = self.robot.get_plan.return_value = {"seq": 3}
        map_started, release_map = threading.Event(), threading.Event()
        viewer = self.session("live")
        events = {channel: threading.Event() for channel in ("scan", "plan")}
        viewer.connection.send_text.side_effect = lambda text: events[json.loads(text)["type"]].set()

        def hold_map(_):
            map_started.set()
            release_map.wait(5)
            return b"cG5n"

        def send(session, channels):
            self.hub._send_latest(session, channels, {}, {}, 1)

        with patch.object(transport.base64, "b64encode", side_effect=hold_map):
            map_thread = threading.Thread(target=send, args=(self.session("map"), {"map"}))
            live_thread = threading.Thread(target=send, args=(viewer, set(events)))
            map_thread.start()
            try:
                self.assertTrue(map_started.wait(2))
                live_thread.start()
                for event in events.values():
                    self.assertTrue(event.wait(1), "display update blocked by another viewer's map")
            finally:
                release_map.set()
                map_thread.join(3)
                if live_thread.ident is not None:
                    live_thread.join(3)

    def test_delayed_scan_result_cannot_replace_newer_snapshot(self):
        self.robot.get_scan.side_effect = [{"seq": seq} for seq in (9, 8, 9, 10)]
        current, delayed = self.session("current"), self.session("delayed")
        delivered = {}
        with patch.object(transport, "to_json", wraps=transport.to_json) as encode:
            self.hub._send_latest(current, {"scan"}, {}, {}, 1)
            for instant in (1, 2, 3):
                self.hub._send_latest(delayed, {"scan"}, delivered, {}, instant)
            self.assertEqual([json.loads(call.args[0])["seq"]
                              for call in delayed.connection.send_text.call_args_list], [9, 10])
            self.assertEqual(encode.call_count, 2)
            self.assertEqual(delivered, {"scan": 10})

    def test_process_output_burst_is_bounded_and_all_lines_reach_parser(self):
        emit = MagicMock()
        with patch.object(threading.Thread, "start"):
            manager = ProcessManager(emit)
        capacity = transport.config.PROCESS_LOG_LINES
        count = capacity * 100
        output = [str(n) for n in range(count)]
        seen = []
        child = SimpleNamespace(stdout=io.StringIO("\n".join(output)), wait=lambda: 0)
        self.assertEqual(manager._pump("navigation", child, on_line=seen.append), 0)
        self.assertEqual(seen, output)
        self.assertEqual(manager.get_log("navigation", capacity), output[-capacity:])
        manager.flush_logs()
        message = emit.call_args.args[0]
        self.assertLessEqual(len(message["lines"]), capacity + 1)
        self.assertEqual(message["lines"][1:], output[-capacity:])
        self.assertIn(str(count - capacity), message["lines"][0])
        manager._append_log("navigation", "last")
        manager.flush_logs()
        manager.flush_logs()
        self.assertEqual(emit.call_count, 2)
        self.assertEqual(emit.call_args.args[0], {"type": "log", "process": "navigation", "lines": ["last"]})

    def test_unwatched_process_log_does_not_encode_but_pro_console_gets_backlog_and_live(self):
        mobile, console = self.session("mobile"), self.session("console")
        row = {"type": "log", "process": "bringup", "lines": ["new line"]}
        self.robot.get_process_log.return_value = ["prior line"]
        with patch.object(transport, "to_json", wraps=transport.to_json) as encode:
            self.hub._on_robot_event(row)
            self.hub._sessions["mobile"] = mobile
            self.hub._subscribe(mobile, ["scan"])
            self.hub._on_robot_event(row)
            encode.assert_not_called()
            self.hub._sessions["console"] = console
            self.hub._subscribe(console, ["logs/bringup"])
            self.hub._on_robot_event(row)
            self.assertEqual(encode.call_count, 2)
        self.assertEqual(list(mobile.logs), [])
        self.assertEqual([json.loads(text) for text in console.logs], [
            {"type": "log", "process": "bringup", "lines": ["prior line"], "is_backlog": True},
            {**row, "is_backlog": False},
        ])

    def test_close_releases_system_worker_and_prevents_respawn(self):
        completed = threading.Event()
        system = SystemInfo()
        with patch.object(system, "_read", side_effect=lambda: completed.set() or {}):
            system.get()
            self.assertTrue(completed.wait(timeout=2))
            thread = system._refresh_thread
            system.close()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            system.close()
            with patch.object(threading.Thread, "start") as start:
                system.get()
                start.assert_not_called()

    def test_bind_failure_closes_auxiliary_services(self):
        from lekiwi_web_operator import __main__ as gateway
        args = SimpleNamespace(host="127.0.0.1", port=0, read_only=True)
        with patch.object(gateway, "SystemInfo") as system, \
             patch.object(gateway, "NetworkService") as network, \
             patch.object(gateway, "OperatorHttpServer", side_effect=OSError("fixture-bind")):
            self.assertEqual(gateway._serve(self.robot, args, threading.Event()), 1)
            system.return_value.close.assert_called_once()
            network.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

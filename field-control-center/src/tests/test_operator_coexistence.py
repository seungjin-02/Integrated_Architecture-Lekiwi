"""Exercise the production HTTP handler and lease supervisor with in-memory sockets."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lekiwi_web_operator"), str(ROOT / "prepared-native")]
from lekiwi_web_operator import config
from lekiwi_web_operator.hub import Hub
from lekiwi_web_operator.pick_motion_proxy import PickMotionProxy
from lekiwi_web_operator.robot import RobotService
from lekiwi_web_operator.teleop import TeleopSupervisor
from xlerobot_web_operator.shared_http import make_request_handler


class MemorySocket:
    def __init__(self, request):
        self.incoming = io.BytesIO(request)
        self.response = bytearray()

    def makefile(self, *args):
        return self.incoming

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        self.response.extend(data)


class OperatorCoexistence(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        with patch("lekiwi_web_operator.robot.ProcessManager"):
            self.robot = RobotService(False)  # start() is never called
        self.robot._teleop = TeleopSupervisor(clock=lambda: self.now)
        self.connected = {"mobile", "professional"}
        self.hub = SimpleNamespace(is_connected=self.connected.__contains__)
        self.server = SimpleNamespace(
            robot=self.robot, hub=self.hub,
            pick_motion=PickMotionProxy(self.robot, self.hub.is_connected),
        )
        temp = self.enterContext(TemporaryDirectory())
        self.handler = make_request_handler(
            ROOT / "runtime/mobile.example.json", map_dir=temp,
            library=Path(temp) / "library.json",
        )
        self.enterContext(patch.object(self.handler, "log_message"))

    def request(self, path, client, body=None, *, origin="http://127.0.0.1"):
        payload = b"" if body is None else json.dumps(body).encode()
        method = "GET" if body is None else "POST"
        request = (
            f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            f"Origin: {origin}\r\nUser-Agent: {client}\r\nX-Client-Id: {client}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode() + payload
        socket = MemorySocket(request)
        self.handler(socket, ("127.0.0.1", 42000), self.server)
        head, _, data = bytes(socket.response).partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(data) if method == "POST" else data

    def test_both_pages_share_one_live_lease(self):
        pro_status, pro = self.request("/", "professional")
        mobile_status, mobile = self.request("/mobile/", "mobile")
        self.assertEqual((pro_status, mobile_status), (200, 200))
        self.assertNotEqual(pro, mobile)
        for first, second in [("mobile", "professional"), ("professional", "mobile")]:
            with self.subTest(owner=first):
                self.assertEqual(self.request("/api/control/acquire", first, {})[0], 200)
                self.assertEqual(self.request("/api/control/acquire", second, {})[0], 409)
                denied = self.request("/api/nav/speed", second, {"percent": 50})[1]
                self.assertEqual(denied["code"], "not_operator")
                self.assertTrue(self.robot.is_operator(first))
                self.assertEqual(self.request("/api/control/release", first, {})[0], 200)

    def test_stale_lease_can_be_replaced_and_old_client_cannot_reclaim(self):
        self.request("/api/control/acquire", "mobile", {})
        old_token = self.robot.lease_token("mobile")
        self.now += config.OPERATOR_TIMEOUT + 1
        self.assertEqual(self.request("/api/control/acquire", "professional", {})[0], 200)
        self.assertNotEqual(self.robot.lease_token("professional"), old_token)
        self.robot.touch_operator("mobile")
        self.assertFalse(self.robot.is_operator("mobile"))
        self.assertEqual(self.request("/api/control/release", "mobile", {})[1]["code"], "not_operator")

    def test_simultaneous_acquire_has_exactly_one_owner(self):
        barrier = Barrier(2)

        def acquire(client):
            barrier.wait(timeout=2)
            return client, self.request("/api/control/acquire", client, {})[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = dict(pool.map(acquire, ("professional", "mobile")))
        self.assertEqual(sorted(results.values()), [200, 409])
        for client, status in results.items():
            self.assertEqual(self.robot.is_operator(client), status == 200)

    def test_disconnected_owner_must_reconnect_and_acquire(self):
        self.request("/api/control/acquire", "mobile", {})
        self.connected.remove("mobile")
        self.robot.client_disconnected("mobile")
        self.assertFalse(self.robot.is_operator("mobile"))
        self.assertEqual(self.request("/api/control/acquire", "mobile", {})[0], 403)
        self.connected.add("reconnected")
        self.assertFalse(self.robot.is_operator("reconnected"))
        self.assertEqual(self.request("/api/control/acquire", "reconnected", {})[0], 200)

    def test_disconnected_screen_can_estop_but_foreign_origin_is_rejected(self):
        self.robot._node = Mock()  # Capture ROS callbacks; never run them.
        self.assertEqual(self.request("/api/estop", "gone", {}, origin="http://elsewhere.local")[0], 403)
        self.robot._node.post.assert_not_called()
        self.assertEqual(self.request("/api/estop", "gone", {})[0], 200)
        self.robot._node.post.assert_any_call(self.robot._emergency_stop_in_ros, 1)
        self.assertFalse(self.robot.is_operator("gone"))

    def test_connected_observer_can_cancel_navigation_without_taking_lease(self):
        self.request("/api/control/acquire", "mobile", {})
        self.robot._features["has_navigation"] = True
        self.robot._node = Mock()
        with patch.object(self.robot, "_run_in_ros", side_effect=lambda fn: fn()):
            self.assertEqual(self.request("/api/nav/cancel", "professional", {})[0], 200)
            self.robot._node.cancel_goal.assert_called_once_with()
            self.assertEqual(self.request("/api/nav/cancel", "gone", {})[0], 403)
            self.robot._node.cancel_goal.assert_called_once_with()
        self.assertTrue(self.robot.is_operator("mobile"))

    def test_ws_manual_input_respects_owner_and_ws_stop_reaches_native_policy(self):
        self.request("/api/control/acquire", "mobile", {})
        self.robot._node = Mock()
        hub = Hub(self.robot, Mock(), Mock())
        command = json.dumps({"type": "teleop", "x": 1, "y": 0, "yaw": 0, "level": 1})
        owner = SimpleNamespace(client_id="mobile", label="phone")
        guest = SimpleNamespace(client_id="professional", label="desktop")
        hub._handle_message(guest, command)
        self.assertIn(self.robot._teleop.step(True), [None, (0, 0, 0)])
        hub._handle_message(owner, command)
        self.assertGreater(self.robot._teleop.step(True)[0], 0)
        hub._handle_message(guest, '{"type":"estop"}')
        self.robot._node.post.assert_any_call(self.robot._emergency_stop_in_ros, 1)
        self.assertEqual(self.robot._teleop.step(True), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()

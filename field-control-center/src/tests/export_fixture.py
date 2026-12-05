"""Write bytes returned by the real local export route using a simulated Nav2 response."""

from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import test_operator_coexistence as fixture
from xlerobot_web_operator.field_operations import OperationsJournal
from xlerobot_web_operator.shared_http import make_request_handler


def create(destination):
    case = fixture.OperatorCoexistence()
    case.setUp()
    try:
        with tempfile.TemporaryDirectory() as folder:
            journal = OperationsJournal(folder)
            journal.start()
            try:
                case.handler = make_request_handler(
                    fixture.ROOT / "runtime/mobile.example.json", map_dir=folder,
                    library=Path(folder) / "library.json", operations=journal,
                )
                goal_id = "0123456789abcdef0123456789abcdef"
                status, _ = case.request("/api/control/acquire", "mobile", {})
                assert status == 200
                with patch.object(case.handler, "device_status", return_value={"lekiwi_motor": True, "ydlidar": True}), \
                     patch.object(case.robot, "send_nav_goal", return_value={"ok": True, "code": "ok", "goal_id": goal_id}):
                    status, result = case.request("/api/nav/goal", "mobile", {"x": 1, "y": 0, "yaw": 0})
                    assert status == 200 and result["goal_id"] == goal_id
                case.server.hub.status_observer({"navigation": {"state": "succeeded", "goal_id": goal_id}})
            finally:
                journal.close()
            status, data = case.request("/api/mobile/operations/export", "professional")
            assert status == 200
            destination.write_bytes(data)
    finally:
        case.doCleanups()


if __name__ == "__main__":
    create(Path(sys.argv[1]))

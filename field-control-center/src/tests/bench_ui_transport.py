"""Measure the actual WS sender under a deterministic synthetic clock (no hardware)."""

import argparse
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="control-center source to load, including a baseline checkout")
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "prepared-native"))
    from lekiwi_web_operator import hub
    scenarios = {
        "status_only": [], "map_scan_plan_without_samples": ["map", "scan", "plan"],
        "front_camera_without_frames": ["camera/front"],
    }
    print(json.dumps({name: sample(hub, channels) for name, channels in scenarios.items()},
                     indent=2))


if __name__ == "__main__":
    main()

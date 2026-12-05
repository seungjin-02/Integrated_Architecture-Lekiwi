"""Start the shared control center using a verified native engine."""

import argparse
import importlib
import logging
import os
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xlerobot_web_operator.native_source import verify_prepared


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-source", required=True, type=Path)
    parser.add_argument(
        "--wheel-only-profile",
        type=Path,
        help="Opt-in prepared wheel-only device candidate; no arm/sensor launch",
    )
    parser.add_argument(
        "--navigation-profile",
        type=Path,
        help="Opt-in commissioned SLAM/Nav2 installation; requires wheel-only-profile",
    )
    parser.add_argument(
        "--enable-native-calibration",
        action="store_true",
        help="Expose original follower calibration; never starts a calibration automatically",
    )
    parser.add_argument("--web-config", required=True, type=Path,
                        help="Camera/device configuration for the shared web server")
    parser.add_argument("--library", type=Path,
                        default=Path.home()/'.local/share/xlerobot-mobile/library.json')
    parser.add_argument(
        "native_args",
        nargs=argparse.REMAINDER,
        help="After --: original --host/--port/--read-only options",
    )
    args = parser.parse_args(argv)
    try:
        source = verify_prepared(args.native_source)
    except (OSError, ValueError):
        parser.exit(
            1,
            "Unsupported or unprepared native source; prepare and review an explicit copy first.\n",
        )
    if args.enable_native_calibration and not args.wheel_only_profile:
        parser.error("--enable-native-calibration requires --wheel-only-profile")
    if args.navigation_profile and not args.wheel_only_profile:
        parser.error("--navigation-profile requires --wheel-only-profile")
    if args.navigation_profile:
        from xlerobot_web_operator.navigation_adapter import load_navigation_profile

        load_navigation_profile(args.navigation_profile)
    if args.wheel_only_profile:
        os.environ["XLEROBOT_SOURCE_ROOT"] = str(ROOT)
    # No import or launch of native ROS code occurs during module import/help.
    sys.path.insert(0, str(source))
    native = importlib.import_module("lekiwi_web_operator.__main__")
    if not Path(native.__file__).resolve().is_relative_to(source):
        parser.exit(
            1,
            "A different native package is already imported; use a fresh Python process.\n",
        )
    native_args = (
        args.native_args[1:] if args.native_args[:1] == ["--"] else args.native_args
    )
    original_args = native._parse_args(native_args)
    if args.wheel_only_profile:
        config = importlib.import_module("lekiwi_web_operator.config")
        if args.navigation_profile:
            from xlerobot_web_operator.navigation_adapter import install_command_adapter

            install_command_adapter(
                config,
                args.wheel_only_profile,
                args.navigation_profile,
                calibration_mode=args.enable_native_calibration,
            )
        else:
            from xlerobot_web_operator.wheel_only_adapter import install_command_adapter

            install_command_adapter(
                config,
                args.wheel_only_profile,
                calibration_mode=args.enable_native_calibration,
            )
    from xlerobot_web_operator.shared_http import make_request_handler
    from xlerobot_web_operator.field_operations import OperationsJournal
    config = importlib.import_module("lekiwi_web_operator.config")
    journal_dir = os.environ.get("XLEROBOT_OPERATIONS_DIR")
    journal = OperationsJournal(journal_dir) if journal_dir else None
    request_handler = make_request_handler(args.web_config, map_dir=config.map_dir(),
                                          library=args.library, operations=journal)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    stop = threading.Event()
    saved_signals = {}
    robot = None
    try:
        # Normal signal semantics are preserved, with portable SIGHUP handling.
        for number in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None)):
            if number is None or (
                number == getattr(signal, "SIGHUP", None)
                and signal.getsignal(number) is signal.SIG_IGN
            ):
                continue
            saved_signals[number] = signal.getsignal(number)
            signal.signal(number, lambda _number, _frame: stop.set())
        service = native.RobotService(original_args.read_only)
        if args.wheel_only_profile:
            from xlerobot_web_operator.wheel_only_adapter import WheelOnlyService

            wrapper = WheelOnlyService
            if args.navigation_profile:
                from xlerobot_web_operator.navigation_adapter import NavigationService

                wrapper = NavigationService
            service = wrapper(service, allow_calibration=args.enable_native_calibration)
        robot = service
        if journal is not None:
            journal.start()
            robot.add_listener(journal.native_event)
        return native._serve(robot, original_args, stop, request_handler=request_handler)
    finally:
        try:
            if robot is not None:
                robot.shutdown()
        finally:
            if journal is not None:
                journal.close()
            for number, handler in saved_signals.items():
                signal.signal(number, handler)


if __name__ == "__main__":
    raise SystemExit(main())

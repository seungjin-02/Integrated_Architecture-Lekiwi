"""Observe Nav2 velocity publication intervals. Requires the robot's ROS 2 environment."""

import argparse
import json
import math
import time


def interval_report(timestamps, duration, reason, publishers):
    intervals = sorted((b - a) / 1_000_000 for a, b in zip(timestamps, timestamps[1:]))

    def quantile(fraction):
        if intervals:
            return round(intervals[math.ceil(fraction * len(intervals)) - 1], 3)
        return None

    return {
        "topic": "/cmd_vel_nav",
        "clock": "observer monotonic callback arrival",
        "duration_s": round(duration, 3),
        "ended_by": reason,
        "publishers_at_end": publishers,
        "messages": len(timestamps),
        "intervals": len(intervals),
        "interval_p50_ms": quantile(.50),
        "interval_p95_ms": quantile(.95),
        "interval_max_ms": quantile(1),
    }


def observe(seconds, limit):
    import rclpy
    from geometry_msgs.msg import Twist
    from rclpy.qos import qos_profile_sensor_data

    timestamps = []
    rclpy.init(args=[])
    node = None
    try:
        node = rclpy.create_node("xlerobot_nav_interval_probe", enable_rosout=False,
                                 start_parameter_services=False)
        node.create_subscription(
            Twist, "/cmd_vel_nav", lambda raw: timestamps.append(time.monotonic_ns()),
            qos_profile_sensor_data, raw=True,
        )
        start = time.monotonic()
        deadline = start + seconds
        reason = "duration"
        while rclpy.ok():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if len(timestamps) >= limit:
                reason = "sample_limit"
                break
            rclpy.spin_once(node, timeout_sec=min(.5, remaining))
        else:
            reason = "shutdown"
        duration = time.monotonic() - start
        publishers = None
        if rclpy.ok():
            publishers = sorted({
                f"{item.node_namespace.rstrip('/')}/{item.node_name}"
                for item in node.get_publishers_info_by_topic("/cmd_vel_nav")
            })
        return interval_report(timestamps, duration, reason, publishers)
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=120)
    parser.add_argument("--max-samples", type=int, default=20000)
    args = parser.parse_args()
    if not .5 <= args.seconds <= 3600 or not 2 <= args.max_samples <= 100000:
        parser.error("seconds must be in [0.5, 3600], max-samples in [2, 100000]")
    try:
        result = observe(args.seconds, args.max_samples)
    except ImportError as error:
        parser.exit(2, f"ROS 2 dependencies unavailable: {error}\n")
    print(json.dumps(result, indent=2))
    return 0 if result["intervals"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

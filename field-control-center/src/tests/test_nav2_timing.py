import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bench_nav2_timing import interval_report, observe


class NavTimingTests(unittest.TestCase):
    def test_idle_or_single_sample_reports_missing_intervals(self):
        for times in ([], [10]):
            result = interval_report(times, 2.0, "duration", [])
            self.assertEqual(result["messages"], len(times))
            self.assertEqual(result["intervals"], 0)
            self.assertIsNone(result["interval_p95_ms"])

    def test_pause_is_included_and_time_is_measured_in_ms(self):
        times = [1_000_000 * ms for ms in (0, 100, 300, 1150)]
        result = interval_report(times, 1.15, "sample_limit", ["/controller_server"])
        self.assertEqual(result["intervals"], 3)
        self.assertEqual(result["interval_p50_ms"], 200.)
        self.assertEqual(result["interval_p95_ms"], 850.)
        self.assertEqual(result["ended_by"], "sample_limit")

    def test_observer_only_subscribes_then_stops_at_sample_limit(self):
        node = MagicMock()
        qos, twist = object(), object()
        ros = MagicMock()
        ros.create_node.return_value = node
        node.get_publishers_info_by_topic.return_value = [
            SimpleNamespace(node_namespace="/", node_name="controller_server"),
            SimpleNamespace(node_namespace="/", node_name="behavior_server"),
        ]
        def deliver(_node, timeout_sec):
            callback = node.create_subscription.call_args.args[2]
            callback(b"fixture")
        ros.spin_once.side_effect = deliver
        with patch.dict("sys.modules", {
            "rclpy": ros, "rclpy.qos": SimpleNamespace(qos_profile_sensor_data=qos),
            "geometry_msgs": MagicMock(), "geometry_msgs.msg": SimpleNamespace(Twist=twist),
        }):
            result = observe(30., 4)
        self.assertEqual((result["messages"], result["ended_by"]), (4, "sample_limit"))
        self.assertEqual(result["publishers_at_end"], ["/behavior_server", "/controller_server"])
        self.assertEqual(node.create_subscription.call_args.args[:2], (twist, "/cmd_vel_nav"))
        node.create_publisher.assert_not_called()
        node.destroy_node.assert_called_once()
        ros.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()

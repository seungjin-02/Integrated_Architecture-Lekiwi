"""Nav2 behavior-tree timing on packaged and previously installed ROS overlays."""

import copy
from pathlib import Path
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lekiwi_web_operator"))
from xlerobot_web_operator.navigation_adapter import navigation_parameters

CONFIG = ROOT / "ros_ws/src/lekiwi_navigation2/config/nav2_params.yaml"


class NavigationParameterTests(unittest.TestCase):
    def setUp(self):
        self.source = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
        self.bt = self.source["bt_navigator"]["ros__parameters"]

    def test_bundled_defaults_and_geometry(self):
        self.assertEqual(self.bt["bt_loop_duration"], 30)
        self.assertEqual(self.bt["default_server_timeout"], 200)
        self.assertEqual(navigation_parameters(self.source, {"robot_radius": 0.22}), self.source)
        for name in ("global_costmap", "local_costmap"):
            costmap = self.source[name][name]["ros__parameters"]
            self.assertEqual(costmap["robot_radius"], 0.22)
            self.assertEqual(costmap["inflation_layer"]["inflation_radius"], 0.22)
        monitor = self.source["collision_monitor"]["ros__parameters"]
        self.assertTrue(monitor["FootprintApproach"]["enabled"])
        self.assertTrue(monitor["scan"]["enabled"])

    def test_old_share_defaults_change_only_bt_timing_and_commissioned_radii(self):
        self.bt.update(bt_loop_duration=10, default_server_timeout=20)
        original = copy.deepcopy(self.source)
        expected = copy.deepcopy(self.source)
        expected["bt_navigator"]["ros__parameters"].update(bt_loop_duration=30, default_server_timeout=200)
        for name in ("global_costmap", "local_costmap"):
            expected[name][name]["ros__parameters"]["robot_radius"] = 0.26
        self.assertEqual(navigation_parameters(self.source, {"robot_radius": 0.26}), expected)
        self.assertEqual(self.source, original)

    def test_custom_installed_timing_is_preserved(self):
        for loop, timeout in [(10, 75), (40, 20), (40, 250), (30, 200)]:
            with self.subTest(loop=loop, timeout=timeout):
                self.bt.update(bt_loop_duration=loop, default_server_timeout=timeout)
                self.assertEqual(navigation_parameters(self.source, {"robot_radius": 0.22}), self.source)
        self.bt.pop("default_server_timeout")
        self.assertEqual(navigation_parameters(self.source, {"robot_radius": 0.22}), self.source)

    def test_polygon_still_requires_review(self):
        self.source["local_costmap"]["local_costmap"]["ros__parameters"]["footprint"] = "[[0.2, 0.3]]"
        with self.assertRaisesRegex(ValueError, "polygon"):
            navigation_parameters(self.source, {"robot_radius": 0.22})


if __name__ == "__main__":
    unittest.main()

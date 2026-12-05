"""Verify the pallet handoff without PyQt, model dependencies, or a robot."""
import ast
import hashlib
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


HERE = pathlib.Path(__file__).resolve().parent
HELPER = HERE / 'services/net/gated_pallet_demo.py'
WORKER = HERE / 'services/net/lekiwi_inference_worker.py'


def load_motion_helper():
    spec = importlib.util.spec_from_file_location('pallet_motion_candidate', HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SimulatedAbort:
    def __init__(self, clock, aborted=False):
        self.clock = clock
        self.aborted = aborted

    def is_set(self):
        return self.aborted

    def wait(self, duration):
        self.clock.now += duration
        return self.aborted


class MotionBindingTests(unittest.TestCase):
    def setUp(self):
        self.helper = load_motion_helper()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name) / 'motion.json'
        self.action = {joint + '.pos': 0.0 for joint in self.helper.JOINTS}
        self.recording = {'mode': 'real', 'robot_id': 'test-arm', 'frames': [{'t': 0, 'action': self.action}]}
        modules = patch.dict(sys.modules, {'services.net.lekiwi_units': SimpleNamespace(build_arm_action=dict)})
        modules.start()
        self.addCleanup(modules.stop)
        config = patch.dict(os.environ, {'LEKIWI_PICK_ROBOT_ID': 'test-arm', 'LEKIWI_PALLET_MOTION_PATH': str(self.path)})
        config.start()
        self.addCleanup(config.stop)

    def pin(self):
        raw = json.dumps(self.recording).encode()
        self.path.write_bytes(raw)
        os.environ['LEKIWI_PALLET_MOTION_SHA256'] = hashlib.sha256(raw).hexdigest()

    def test_only_pinned_recording_for_selected_arm_is_accepted(self):
        self.pin()
        self.assertEqual(self.helper.load_motion('test-arm'), [(0, self.action)])
        with self.assertRaises(ValueError):
            self.helper.load_motion('other-arm')
        self.path.write_bytes(self.path.read_bytes() + b' ')
        with self.assertRaises(ValueError):
            self.helper.load_motion('test-arm')

    def test_missing_digest_wrong_recording_or_wheel_motion_is_rejected(self):
        self.pin()
        del os.environ['LEKIWI_PALLET_MOTION_SHA256']
        with self.assertRaises(ValueError):
            self.helper.load_motion('test-arm')
        for change in ({'robot_id': 'other-arm'}, {'mode': 'sim'}, {'frames': [{'t': 0, 'action': {**self.action, 'x.vel': 0.1}}]}):
            with self.subTest(change=change), patch.dict(self.recording, change):
                self.pin()
                with self.assertRaises(ValueError):
                    self.helper.load_motion('test-arm')


class FinalPoseTests(unittest.TestCase):
    def setUp(self):
        self.helper = load_motion_helper()
        self.clock = SimpleNamespace(now=0.0)
        self.abort = SimulatedAbort(self.clock)
        self.poses = {f'arm_{joint}.pos': 0.0 for joint in self.helper.JOINTS}
        clock_patch = patch.object(self.helper, 'time', SimpleNamespace(monotonic=lambda: self.clock.now))
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def test_lift_waits_for_three_consistent_final_readings(self):
        start = dict(self.poses, **{'x.vel': 0, 'y.vel': 0, 'theta.vel': 0})
        finish = dict(start, **{'arm_elbow_flex.pos': 15})
        robot = Mock()
        robot.get_observation.side_effect = [start, start, finish, start, finish, finish, finish]
        base_stop = SimpleNamespace(BASE_STOP={'x.vel': 0, 'y.vel': 0, 'theta.vel': 0})
        with patch.dict(sys.modules, {'services.net.lekiwi_units': base_stop}):
            self.assertTrue(self.helper.replay_after_return(robot, [(0, start), (0.25, finish)], self.abort, Mock(), Mock()))
        self.assertEqual(robot.get_observation.call_count, 7)
        self.assertEqual([c.args[0] for c in robot.send_action.call_args_list], [start, finish])

    def test_commands_sent_but_no_observed_arrival_is_failure(self):
        finish = dict(self.poses, **{'arm_gripper.pos': 16})
        robot = Mock()
        robot.get_observation.return_value = self.poses
        with self.assertRaisesRegex(RuntimeError, '최종 관절'):
            self.helper.wait_for_final_pose(robot, finish, self.abort, Mock())

    def test_abort_during_observation_prevents_success(self):
        def interrupted_observation():
            self.abort.aborted = True
            return self.poses
        robot = SimpleNamespace(get_observation=interrupted_observation)
        self.assertFalse(self.helper.wait_for_final_pose(robot, self.poses, self.abort, Mock()))

    def test_nonfinite_feedback_and_missing_joint_cannot_confirm(self):
        with self.assertRaises(ValueError):
            self.helper.final_pose_matches(dict(self.poses, **{'arm_elbow_flex.pos': float('nan')}), self.poses)
        with self.assertRaises(KeyError):
            self.helper.final_pose_matches({}, self.poses)


class HandoffSignalTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(WORKER.read_text(encoding='utf-8'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'LekiwiInferenceWorker')
        run = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'run')
        final = next(n.finalbody for n in run.body if isinstance(n, ast.Try))
        self.finally_code = compile(ast.Module(body=final, type_ignores=[]), str(WORKER), 'exec')

    def complete(self, *, final_pose_verified, abort=False, disconnected=True):
        events = []
        def disconnect():
            events.append('disconnect')
            if not disconnected:
                raise OSError('disconnect failed')
        worker = SimpleNamespace(
            _pi_robot_id='test-arm', _abort_event=SimpleNamespace(is_set=lambda: abort),
            pallet_handoff_candidate=SimpleNamespace(emit=events.append),
            stopped=SimpleNamespace(emit=lambda: events.append('stopped')),
            error=SimpleNamespace(emit=lambda text: events.append('error')),
        )
        exec(self.finally_code, {'self': worker, 'robot': SimpleNamespace(disconnect=disconnect), 'final_pose_verified': final_pose_verified,
                                'client_disconnected': False, 'logger': Mock(), 'log_app': Mock()})
        return events

    def test_candidate_emitted_after_disconnect_and_before_generic_stop(self):
        self.assertEqual(self.complete(final_pose_verified=True), [
            'disconnect', {'phase': 'pallet_lift_observed', 'robot_id': 'test-arm',
                           'pose_verified': True, 'local_client_disconnected': True}, 'stopped',
        ])

    def test_unverified_abort_or_disconnect_failure_never_emits_candidate(self):
        for controls in ({'final_pose_verified': False}, {'final_pose_verified': True, 'abort': True},
                         {'final_pose_verified': True, 'disconnected': False}):
            with self.subTest(controls=controls):
                events = self.complete(**controls)
                self.assertEqual(events[-1], 'stopped')
                self.assertFalse(any(isinstance(event, dict) for event in events))


if __name__ == '__main__':
    unittest.main()

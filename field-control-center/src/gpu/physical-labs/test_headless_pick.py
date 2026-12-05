"""The headless arm protocol can be checked without Qt, CUDA, or robot access."""

import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock

from headless_pick import MAX_COMMAND_BYTES, PickRun, read_commands


EVIDENCE = {
    'phase': 'pallet_lift_observed',
    'robot_id': 'test-arm',
    'pose_verified': True,
    'local_client_disconnected': True,
}


class ArmRunTests(unittest.TestCase):
    def setUp(self):
        self.worker = Mock()
        self.worker.confirm_box_placement.return_value = True
        self.events = []
        self.run_state = PickRun(self.worker, self.emit, 'test-arm')

    def emit(self, phase, message, **evidence):
        self.events.append({'phase': phase, 'message': message, **evidence})

    def test_confirmation_only_after_pick_and_ready_only_after_worker_thread_finish(self):
        self.run_state.confirm()
        self.worker.confirm_box_placement.assert_not_called()
        self.run_state.started()
        self.run_state.confirm()
        self.run_state.confirm()
        self.worker.confirm_box_placement.assert_called_once()
        self.run_state.candidate(EVIDENCE)
        self.assertEqual([record['phase'] for record in self.events], ['picking', 'lifting'])
        self.assertEqual(self.run_state.finished(), 0)
        self.assertEqual(self.events[-1]['phase'], 'ready')
        self.assertTrue(self.events[-1]['pose_verified'])
        self.assertTrue(self.events[-1]['local_client_disconnected'])

    def test_stop_after_valid_evidence_does_not_emit_ready(self):
        self.run_state.started()
        self.run_state.confirm()
        self.run_state.candidate(EVIDENCE)
        self.run_state.stop()
        self.assertEqual(self.run_state.finished(), 0)
        self.assertEqual(self.events[-1]['phase'], 'stopped')
        self.worker.abort.assert_called_once()

    def test_wrong_robot_or_incomplete_cleanup_fails(self):
        for changed in ({'robot_id': 'other-arm'}, {'local_client_disconnected': False}):
            with self.subTest(changed=changed):
                state = PickRun(self.worker, self.emit, 'test-arm')
                state.started()
                state.confirm()
                state.candidate({**EVIDENCE, **changed})
                self.assertEqual(state.finished(), 1)
                self.assertEqual(self.events[-1]['phase'], 'failed')

    def test_worker_failure_after_evidence_blocks_ready(self):
        self.run_state.started()
        self.run_state.confirm()
        self.run_state.candidate(EVIDENCE)
        self.run_state.fail('팔 연결 오류')
        self.assertEqual(self.run_state.finished(), 1)
        self.assertEqual(self.events[-1]['phase'], 'failed')


class CommandProtocolTests(unittest.TestCase):
    def test_commands_are_line_delimited_and_stop_discards_future_commands(self):
        inbox, stopped = queue.Queue(), threading.Event()
        read_commands(io.BytesIO(b'{"action":"confirm"}\n{"action":"stop"}\n{"action":"confirm"}\n'), inbox, stopped)
        self.assertEqual(list(inbox.queue), ['confirm'])
        self.assertTrue(stopped.is_set())

    def test_invalid_overlong_and_unknown_commands_never_confirm(self):
        for raw in (b'wat\n', b'\xff\n', b'{"action":"move"}\n', b'x' * (MAX_COMMAND_BYTES + 1)):
            with self.subTest(raw=raw[:32]):
                inbox, stopped = queue.Queue(), threading.Event()
                read_commands(io.BytesIO(raw), inbox, stopped)
                self.assertEqual(list(inbox.queue), ['invalid'])

    def test_eof_aborts(self):
        inbox, stopped = queue.Queue(), threading.Event()
        read_commands(io.BytesIO(), inbox, stopped)
        self.assertTrue(stopped.is_set())
        self.assertTrue(inbox.empty())

    def test_process_without_runtime_config_has_json_only_failure(self):
        env = {name: value for name, value in os.environ.items() if not name.startswith('LEKIWI_PICK_')}
        program = Path(__file__).resolve().parent / 'headless_pick.py'
        process = subprocess.run([sys.executable, str(program)], input=b'', capture_output=True, env=env, timeout=6)
        self.assertEqual(process.returncode, 1, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result['phase'], 'failed')
        self.assertIn('LEKIWI_PICK_APP_ROOT', result['message'])


if __name__ == '__main__':
    unittest.main()

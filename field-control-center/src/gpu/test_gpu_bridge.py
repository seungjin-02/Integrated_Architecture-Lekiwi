from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpu_bridge import Bridge, Conflict, Handler


FAKE_PICK_WORKER = """
import json
import os
from pathlib import Path
import sys
import threading

mode = os.environ.get('TEST_PICK_WORKER_MODE')
assert 'LEKIWI_PICK_BRIDGE_TOKEN' not in os.environ

def emit(phase, **evidence):
    print(json.dumps(dict(phase=phase, **evidence)), flush=True)

def ready(**overrides):
    evidence = dict(robot_id='test-arm', pose_verified=True, local_client_disconnected=True)
    emit('ready', **(evidence | overrides))

if mode == 'startup_abort':
    assert json.loads(sys.stdin.readline()) == {'action': 'stop'}
    emit('stopped')
    sys.exit(0)

emit('picking')
if mode == 'premature_ready':
    ready()
    Path(os.environ['TEST_PICK_WORKER_SIGNAL']).touch()

action = json.loads(sys.stdin.readline())['action']
if action == 'stop':
    if mode == 'ignore_stop':
        threading.Event().wait()
    emit('stopped')
    sys.exit(0)

assert action == 'confirm'
if mode == 'premature_ready':
    sys.exit(0)
if mode == 'missing_lifting':
    ready()
    sys.exit(0)
emit('lifting')
if mode == 'withhold_exit':
    ready()
    action = json.loads(sys.stdin.readline())['action']
    assert action == 'stop'
    sys.exit(0)
if mode == 'bad_proof':
    ready(pose_verified=1)
elif mode == 'missing_cleanup':
    emit('ready', robot_id='test-arm', pose_verified=True)
elif mode == 'wrong_robot':
    ready(robot_id='other-arm')
elif mode == 'duplicate_terminal':
    emit('failed', message='lift failed')
    ready()
else:
    ready()
sys.exit(1 if mode == 'nonzero_exit' else 0)
"""


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.runner = Path(tmp) / 'worker.py'
        self.signal = Path(tmp) / 'signal'
        self.runner.write_text(FAKE_PICK_WORKER, encoding='utf-8')
        with patch.dict(os.environ, {'LEKIWI_PICK_ROBOT_ID': 'test-arm'}):
            self.bridge = Bridge(self.runner)
        self.addCleanup(self.finish_child)

    def finish_child(self):
        with self.bridge.lock:
            child = self.bridge.child
            if child and child.poll() is None:
                child.kill()
        self.await_phase({'ready', 'failed', 'stopped', 'idle'})

    def await_phase(self, phases, request_id=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            keys = {} if request_id is None else {'request_id': request_id}
            state = self.bridge.handle('status', keys)
            if state['phase'] in phases:
                return state
            time.sleep(0.01)
        self.fail(f'expected phase {phases}, got {state}')

    def start(self, request_id='pick-1', mode='success'):
        with patch.dict(os.environ, {
            'LEKIWI_PICK_BRIDGE_TOKEN': 'x' * 32,
            'TEST_PICK_WORKER_MODE': mode,
            'TEST_PICK_WORKER_SIGNAL': str(self.signal),
        }):
            return self.bridge.handle('start', {'request_id': request_id, 'robot_id': 'test-arm'})

    def confirm(self, run, **extra):
        return self.bridge.handle('confirm', {'run_id': run['run_id'], **extra})

    def test_mismatched_robot_id_cannot_start_worker(self):
        for supplied in (None, 'other-arm'):
            with self.subTest(supplied=supplied), self.assertRaises(Conflict):
                self.bridge.handle('start', {'request_id': 'pick', 'robot_id': supplied})
            self.assertIsNone(self.bridge.child)

    def test_success_requires_confirmation_and_returns_worker_evidence(self):
        run = self.start()
        state = self.await_phase({'picking'})
        self.assertTrue(state['awaiting_confirmation'])
        self.assertEqual(self.confirm(run)['phase'], 'lifting')
        ready = self.await_phase({'ready'})
        self.assertEqual(ready['robot_id'], 'test-arm')
        self.assertIs(ready['pose_verified'], True)
        self.assertIs(ready['local_client_disconnected'], True)
        self.assertIsNone(self.bridge.child)

    def test_stop_before_delayed_start_prevents_child_creation(self):
        self.assertEqual(self.bridge.handle('stop', {'request_id': 'pick-delayed'})['phase'], 'stopped')
        self.assertEqual(self.start('pick-delayed')['phase'], 'stopped')
        self.assertIsNone(self.bridge.child)

    def test_stop_at_worker_startup(self):
        run = self.start(mode='startup_abort')
        self.assertEqual(self.bridge.handle('stop', {'run_id': run['run_id']})['phase'], 'stopping')
        self.await_phase({'stopped'})

    def test_duplicate_start_and_in_progress_confirm_are_idempotent(self):
        run = self.start(mode='withhold_exit')
        self.await_phase({'picking'})
        self.assertEqual(self.start()['run_id'], run['run_id'])
        with self.assertRaises(Conflict):
            self.start('pick-other')
        self.assertEqual(self.confirm(run)['phase'], 'lifting')
        self.assertEqual(self.confirm(run)['phase'], 'lifting')
        self.bridge.handle('stop', {'run_id': run['run_id']})
        stopped = self.await_phase({'stopped'})
        self.assertEqual(self.start(), stopped)

    def test_stale_run_cannot_affect_new_worker(self):
        first = self.start(mode='startup_abort')
        self.bridge.handle('stop', {'run_id': first['run_id']})
        self.await_phase({'stopped'})
        second = self.start('pick-2')
        self.await_phase({'picking'})
        with self.assertRaises(Conflict):
            self.bridge.handle('confirm', {'run_id': first['run_id']})
        old_stop = self.bridge.handle('stop', {'run_id': first['run_id']})
        self.assertEqual(old_stop['phase'], 'stopped')
        self.assertEqual(old_stop['run_id'], first['run_id'])
        self.assertEqual(self.bridge.handle('status', {'request_id': 'pick-1'})['phase'], 'stopped')
        active = self.bridge.handle('status', {'request_id': 'pick-2'})
        self.assertEqual(active['run_id'], second['run_id'])
        self.assertEqual(active['phase'], 'picking')

    def test_watchdog_stops_and_kills_unresponsive_worker(self):
        self.start(mode='ignore_stop')
        self.await_phase({'picking'})
        self.bridge.heartbeat = time.monotonic() - 13
        self.bridge.tick()
        self.assertEqual(self.bridge.handle('status', {})['phase'], 'stopping')
        self.bridge.stop_time = time.monotonic() - 9
        self.bridge.tick()
        self.await_phase({'stopped'})
        self.assertIsNone(self.bridge.child)

    def test_readiness_requires_exact_flags_and_clean_exit(self):
        modes = ('bad_proof', 'missing_cleanup', 'wrong_robot', 'nonzero_exit',
                 'duplicate_terminal', 'missing_lifting')
        for mode in modes:
            with self.subTest(mode=mode):
                run = self.start(mode, mode)
                self.await_phase({'picking'})
                self.confirm(run)
                failed = self.await_phase({'failed', 'ready'})
                self.assertEqual(failed['phase'], 'failed')
                self.assertNotIn('pose_verified', failed)

    def test_mismatched_request_id_rejected_even_with_valid_run(self):
        run = self.start()
        self.await_phase({'picking'})
        with self.assertRaises(Conflict):
            self.confirm(run, request_id='different-pick')
        self.assertEqual(self.bridge.handle('status', {})['phase'], 'picking')

    def test_unsolicited_ready_rejected_even_if_confirmed_later(self):
        run = self.start(mode='premature_ready')
        deadline = time.monotonic() + 5
        while not self.signal.exists() and time.monotonic() < deadline:
            if self.bridge.handle('status', {})['phase'] == 'failed':
                break
            time.sleep(0.01)
        # A fail-closed implementation may kill the child before it creates the signal.
        if self.bridge.handle('status', {})['phase'] == 'picking':
            with self.bridge.lock:
                if self.bridge.state['phase'] == 'picking':
                    self.confirm(run)
        terminal = self.await_phase({'failed', 'ready'})
        self.assertEqual(terminal['phase'], 'failed')

    def http_response(self, raw):
        class InMemoryHandler(Handler):
            def setup(handler):
                handler.rfile = BytesIO(raw)
                handler.wfile = BytesIO()

            def finish(handler):
                pass

        server = SimpleNamespace(bridge=self.bridge, bearer=b'Bearer test-token')
        handler = InMemoryHandler(None, ('127.0.0.1', 0), server)
        headers, body = handler.wfile.getvalue().split(b'\r\n\r\n', 1)
        return int(headers.split()[1]), headers, json.loads(body)

    def test_http_requires_auth_and_valid_post_length(self):
        get_status = b'GET /api/pick-motion/status HTTP/1.0\r\n'
        auth = b'Authorization: Bearer test-token\r\n'
        code, _, body = self.http_response(get_status + b'\r\n')
        self.assertEqual(code, 403)
        self.assertIs(body['ok'], False)
        code, headers, body = self.http_response(get_status + auth + b'\r\n')
        self.assertEqual(code, 200)
        self.assertIn(b'Cache-Control: no-store', headers)
        self.assertEqual(body['phase'], 'idle')
        post_start = b'POST /api/pick-motion/start HTTP/1.0\r\n'
        code, _, body = self.http_response(post_start + auth + b'Content-Length: 4097\r\n\r\n')
        self.assertEqual(code, 400)
        self.assertIs(body['ok'], False)


if __name__ == '__main__':
    unittest.main()

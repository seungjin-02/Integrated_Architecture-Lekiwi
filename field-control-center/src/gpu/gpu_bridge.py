"""Local GPU service. Expose its loopback port to the robot through an SSH tunnel."""
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


ACTIVE = {'starting', 'picking', 'lifting', 'stopping'}
RUNNER = Path(__file__).parent / 'physical-labs' / 'headless_pick.py'


class Conflict(ValueError):
    pass


class Bridge:
    def __init__(self, runner=RUNNER):
        self.runner = runner
        robot_id = os.getenv('LEKIWI_PICK_ROBOT_ID', '').strip()
        self.robot_id = robot_id if re.fullmatch(r'[A-Za-z0-9_-]{1,40}', robot_id) else ''
        self.lock = threading.RLock()
        self.child = None
        self.history = {}
        self.state = dict(phase='idle', run_id='', request_id='', message='')
        self.heartbeat = 0
        self.stop_time = 0

    def target(self, data):
        for key in ('run_id', 'request_id'):
            if data.get(key):
                candidate = self.state if self.state[key] == data[key] else self.history.get(data.get('request_id',''))
                if candidate is None and key == 'run_id':
                    candidate = next((r for r in self.history.values() if r[key] == data[key]), None)
                if candidate and all(not data.get(k) or data[k] == candidate[k] for k in ('run_id','request_id')):
                    return candidate
                raise Conflict('요청과 일치하는 작업이 없습니다.')
        raise Conflict('작업 ID가 필요합니다.')

    def snapshot(self, state):
        return dict(state, ok=True, configured_robot_id=self.robot_id, awaiting_confirmation=state['phase'] == 'picking')

    def handle(self, action, data):
        with self.lock:
            rid = data.get('request_id', '')
            if rid and (not isinstance(rid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', rid)):
                raise Conflict('작업 요청 ID가 유효하지 않습니다.')
            if action == 'start':
                if not self.robot_id:
                    raise Conflict('LEKIWI_PICK_ROBOT_ID 설정을 확인하세요.')
                if data.get('robot_id') != self.robot_id:
                    raise Conflict('요청한 팔의 보정 ID가 GPU 설정과 다릅니다.')
                if not rid:
                    raise Conflict('작업 요청 ID가 필요합니다.')
                if rid in self.history:
                    return self.snapshot(self.history[rid])
                if self.child is not None:
                    raise Conflict('팔 작업이 진행 중입니다.')
                env = os.environ.copy()
                env.pop('LEKIWI_PICK_BRIDGE_TOKEN', None)
                self.child = subprocess.Popen([sys.executable, '-u', str(self.runner)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8',
                    env=dict(env, LEKIWI_PICK_ROBOT_ID=self.robot_id, PYTHONIOENCODING='utf-8'))
                self.state = dict(request_id=rid, run_id=secrets.token_hex(16), phase='starting', message='')
                self.history[rid] = self.state
                self.heartbeat = time.monotonic()
                threading.Thread(target=self.read_worker, args=(self.child,), daemon=True).start()
            elif action == 'status' and not (data.get('run_id') or rid):
                return self.snapshot(self.state)
            elif action == 'stop' and rid and rid not in self.history and not data.get('run_id'):
                self.history[rid] = dict(request_id=rid, run_id=secrets.token_hex(16), phase='stopped', message='')
                return self.snapshot(self.history[rid])
            else:
                state = self.target(data)
                if state is not self.state:
                    if action == 'confirm':
                        raise Conflict('이미 종료한 작업입니다.')
                    return self.snapshot(state)
                if action == 'status':
                    self.heartbeat = time.monotonic()
                elif action == 'stop':
                    self.stop()
                elif action == 'confirm' and self.state['phase'] == 'picking':
                    self.send('confirm')
                    self.state['phase'] = 'lifting'
                elif action != 'confirm' or self.state['phase'] != 'lifting':
                    raise Conflict('현재 단계에서 실행할 수 없습니다.')
            return self.snapshot(self.state)

    def send(self, action):
        try:
            self.child.stdin.write(json.dumps({'action': action}) + '\n')
            self.child.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            raise Conflict('팔 작업 연결이 종료되었습니다.')

    def stop(self):
        if self.child and self.state['phase'] in {'starting','picking','lifting'}:
            self.state['phase'] = 'stopping'
            self.stop_time = time.monotonic()
            try:
                self.send('stop')
            except Conflict:
                pass

    def tick(self):
        with self.lock:
            if self.child and time.monotonic() - self.heartbeat > 12:
                self.stop()
            if self.child and self.state['phase'] == 'stopping' and time.monotonic() - self.stop_time > 8:
                self.child.kill()

    def read_worker(self, child):
        terminal = {}
        lift_observed = False
        try:
            for line in child.stdout:
                event = json.loads(line)
                phase = event['phase']
                with self.lock:
                    if terminal:
                        raise ValueError('extra event after terminal')
                    if phase in {'failed','stopped','ready'}:
                        if phase == 'ready' and not (lift_observed and self.state['phase'] == 'lifting'):
                            raise ValueError('premature completion')
                        terminal = event
                    elif phase == 'picking' and self.state['phase'] == 'starting':
                        self.state.update(phase=phase, message=str(event.get('message','')))
                    elif phase == 'lifting' and self.state['phase'] == 'lifting':
                        lift_observed = True
                    else:
                        if self.state['phase'] != 'stopping':
                            raise ValueError('unexpected worker phase')
        except (ValueError, KeyError, TypeError, OSError):
            child.kill()
            terminal = dict(phase='failed', message='팔 작업 응답을 확인할 수 없습니다.')
        finally:
            code = child.wait()
            child.stdout.close()
            child.stdin.close()
            with self.lock:
                phase = terminal.get('phase')
                if self.state['phase'] == 'stopping':
                    self.state.update(phase='stopped', message='팔 작업을 중단했습니다.')
                elif (phase == 'ready' and code == 0 and self.state['phase'] == 'lifting'
                      and terminal.get('robot_id') == self.robot_id and terminal.get('pose_verified') is True
                      and terminal.get('local_client_disconnected') is True):
                    self.state.update(phase='ready', robot_id=self.robot_id, pose_verified=True,
                                      local_client_disconnected=True, message='팔레트 운반 자세를 확인했습니다.')
                else:
                    self.state.update(phase='failed', message=str(terminal.get('message') or '팔 작업이 완료되지 않았습니다.'))
                self.child = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body):
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        auth = self.headers.get('Authorization','')
        if not hmac.compare_digest(auth.encode(), self.server.bearer):
            return self.reply(403, dict(ok=False, message='인증 실패'))
        url = urlsplit(self.path)
        methods = {'GET':['status'], 'POST':['start','stop','confirm']}
        action = url.path.rsplit('/', 1)[-1]
        if url.path != '/api/pick-motion/' + action or action not in methods[self.command]:
            return self.reply(404, dict(ok=False, message='지원하지 않는 요청'))
        try:
            data = {k:v[-1] for k,v in parse_qs(url.query).items()}
            if self.command == 'POST':
                length = int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 4096:
                    raise ValueError()
                data = json.loads(self.rfile.read(length))
                if not isinstance(data,dict):
                    raise ValueError()
            result = self.server.bridge.handle(action, data)
        except Conflict as exc:
            return self.reply(409, dict(ok=False, message=str(exc)))
        except (ValueError, TypeError, OSError):
            return self.reply(400, dict(ok=False, message='작업 요청을 처리할 수 없습니다.'))
        self.reply(200, result)

    do_GET = do_POST = dispatch


if __name__ == '__main__':
    token = os.environ.get('LEKIWI_PICK_BRIDGE_TOKEN','')
    if len(token) < 32:
        sys.exit('LEKIWI_PICK_BRIDGE_TOKEN needs at least 32 characters')
    server = ThreadingHTTPServer(('127.0.0.1', int(os.getenv('LEKIWI_PICK_BRIDGE_PORT','8765'))), Handler)
    server.bridge = Bridge()
    server.bearer = ('Bearer ' + token).encode()
    server.service_actions = server.bridge.tick
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with server.bridge.lock:
            server.bridge.stop()
        while server.bridge.child is not None:
            server.bridge.tick()
            time.sleep(.1)
        server.server_close()

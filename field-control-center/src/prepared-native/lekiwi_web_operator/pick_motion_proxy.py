"""Transfer control from the web lease to the configured arm inference service."""

import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


PATH = '/api/pick-motion/'
MOTION_PHASES = ('starting', 'picking', 'lifting', 'stopping')
TERMINAL_PHASES = ('ready', 'stopped', 'failed')
PHASE_ORDER = {phase: index for index, phase in enumerate(MOTION_PHASES)}
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,80}\Z')
HEARTBEAT_TIMEOUT = 8.0
ACCESS_DENIED = object()


def result(code, message, **details):
    return {'ok': code == 'ok', 'code': code, 'message': message, **details}


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def fresh(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def wheel_off(snapshot):
    if (snapshot.get('motor') or {}).get('ready') is not False:
        return False
    if not fresh((snapshot.get('ages') or {}).get('motor_states'), 1.0):
        return False
    return all(any(motor.get('id') == motor_id and motor.get('online') is True
                   and motor.get('torque_enabled') is False for motor in snapshot.get('motors') or ())
               for motor_id in (7, 8, 9))


def odom_stationary(snapshot):
    if not fresh((snapshot.get('ages') or {}).get('odom'), 0.5):
        return False
    odom = snapshot.get('odom') or {}
    x, y, yaw = (odom.get(key) for key in ('vx', 'vy', 'wz'))
    return (all(type(value) in (int, float) and math.isfinite(value) for value in (x, y, yaw))
            and math.hypot(x, y) <= 0.01 and abs(yaw) <= 0.04)


def pc_idle(snapshot):
    pc = snapshot.get('zmq_host') or {}
    return pc.get('session') == 'idle' and fresh(pc.get('age'), 2.5)


def idle_arm(snapshot, robot_id):
    arm = snapshot.get('teleop_arm') or {}
    follower = arm.get('follower') or {}
    return (arm.get('is_follower_present') is True and fresh(arm.get('follower_age'), 1.5)
            and robot_id and follower.get('robot_id') == robot_id and follower.get('state') == 'idle'
            and arm.get('is_session_active') is False and (arm.get('leader') or {}).get('is_relaying') is False
            and all(any(motor.get('id') == motor_id and motor.get('online') is True
                        for motor in snapshot.get('motors') or ()) for motor_id in (1, 2, 3, 4, 5, 6)))


def arm_held(snapshot):
    return all(any(motor.get('id') == motor_id and motor.get('online') is True
                   and motor.get('torque_enabled') is True for motor in snapshot.get('motors') or ())
               for motor_id in (1, 2, 3, 4, 5, 6))


def navigation_stopped(snapshot):
    processes = snapshot.get('processes') or {}
    return (all((processes.get(name) or {}).get('state') in ('stopped', 'failed')
                for name in ('navigation', 'mapping'))
            and (snapshot.get('navigation') or {}).get('state') not in ('pending', 'accepted', 'active'))


def start_issue(snapshot, robot_id):
    if not robot_id:
        return '팔 보정 프로필과 팔레트 작업의 로봇 ID를 확인하세요.'
    if (snapshot.get('estop') or {}).get('is_latched') is not False:
        return '비상 정지 상태를 확인하세요.'
    if not navigation_stopped(snapshot):
        return '지도 작성과 주행을 종료한 뒤 팔 동작을 시작하세요.'
    if not wheel_off(snapshot) or not odom_stationary(snapshot):
        return '오도메트리 정지와 바퀴 토크 OFF를 확인하세요.'
    if not pc_idle(snapshot) or not idle_arm(snapshot, robot_id):
        return '팔과 PC 제어가 대기 중인지 확인하세요.'
    return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class BridgeTransport:
    def __init__(self, url, token):
        parsed = urlsplit(url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment or parsed.path not in ('', '/')
                or not token or not token.isascii() or not token.isprintable() or any(c.isspace() for c in token)):
            raise ValueError('invalid bridge configuration')
        self.url = url.rstrip('/')
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def __call__(self, action, parameters):
        headers = {'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json'}
        url = self.url + PATH + action
        data = None
        if action == 'status' and parameters:
            url += '?' + urlencode(parameters)
        elif action != 'status':
            headers['Content-Type'] = 'application/json'
            data = json.dumps(parameters).encode()
        try:
            request = Request(url, data=data, headers=headers)
            try:
                response = self.opener.open(request, timeout=2.0)
            except HTTPError as error:
                if error.code in (401, 403):
                    error.close()
                    return ACCESS_DENIED
                if error.code not in (400, 404, 409):
                    error.close()
                    return None
                response = error
            with response:
                body = response.read(16385)
            if len(body) > 16384:
                return None
            payload = json.loads(body)
            return payload if isinstance(payload, dict) else None
        except (URLError, OSError, ValueError, RecursionError):
            return None


@dataclass
class Run:
    client_id: str
    request_id: str
    heartbeat: float
    robot_id: str
    run_id: str | None = None
    abort: bool = False
    confirmed: bool = False
    latest: dict | None = None


class PickMotionProxy:
    def __init__(self, robot, is_connected, transport=None, *, clock=time.monotonic, supervise=True):
        self.robot = robot
        self.is_connected = is_connected
        self.transport = transport
        self.clock = clock
        self.supervise = supervise
        self.lock = threading.RLock()
        self.run = None
        self.recent = None

    @classmethod
    def from_environment(cls, robot, is_connected):
        try:
            transport = BridgeTransport(os.getenv('LEKIWI_PICK_BRIDGE_URL', ''),
                                        os.getenv('LEKIWI_PICK_BRIDGE_TOKEN', ''))
        except ValueError:
            transport = None
        return cls(robot, is_connected, transport)

    @contextmanager
    def web_command(self, path):
        """Exclude other browser motion producers until the PC has stopped and wheels are off."""
        guarded = path.startswith(('/api/control/', '/api/process/', '/api/nav/', '/api/motor/',
                                   '/api/explore/', '/api/arm/', '/api/calibration/', '/api/network/',
                                   '/api/agent/', '/api/map/', '/api/odom/'))
        if not self.transport or not guarded:
            yield True
            return
        with self.lock:
            yield self.run is None

    def request(self, action, client_id, body):
        if action not in ('start', 'status', 'confirm', 'stop'):
            return result('bad_request', '지원하지 않는 팔 작업 명령입니다.')
        if not self.is_connected(client_id):
            return result('not_operator', '제어센터 연결을 확인하세요.')
        if not self.transport:
            return result('unavailable', '제어센터 팔 추론 서비스 연결이 설정되지 않았습니다.')
        if action == 'start':
            return self.start(client_id, body)
        with self.lock:
            run = self.run or self.recent
            if not run or run.client_id != client_id:
                return result('not_operator', '이 팔 작업을 시작한 화면에서 확인하세요.')
            if not self.matches(run, body):
                return result('conflict', '현재 팔 작업의 실행 번호를 확인하세요.')
            if self.run is None:
                if action == 'stop' and run.latest.get('phase') == 'ready':
                    run.latest = result('ok', '랙으로 이동하기 전 팔 작업 인계를 취소했습니다.',
                                        run_id=run.run_id, phase='stopped', awaiting_confirmation=False)
                return run.latest
            run.heartbeat = self.clock()
            if action == 'stop':
                run.abort = True
            if action == 'confirm' and (run.abort or (run.latest or {}).get('awaiting_confirmation') is not True
                                        or body.get('confirm') is not True):
                return result('conflict', '상자 배치 완료 확인을 기다리는 단계가 아닙니다.')
            if action == 'confirm':
                run.latest = {**run.latest, 'awaiting_confirmation': False}
                run.confirmed = True
        return self.forward(run, action)

    @staticmethod
    def matches(run, body):
        run_id, request_id = body.get('run_id'), body.get('request_id')
        return ((identifier(run_id) and run_id == run.run_id and request_id is None)
                or (run_id is None and identifier(request_id) and request_id == run.request_id))

    def start(self, client_id, body):
        request_id = body.get('request_id')
        if not identifier(request_id) or body.get('confirm') is not True:
            return result('bad_request', '실행 요청 번호와 작업 공간 확인이 필요합니다.')
        with self.lock:
            if self.run:
                if self.run.client_id != client_id or self.run.request_id != request_id:
                    return result('conflict', '다른 팔 작업의 종료를 기다리고 있습니다.')
                if self.run.latest:
                    return self.run.latest
                return result('conflict', '팔 작업 실행 번호를 확인하고 있습니다.')
            if self.recent and self.recent.client_id == client_id and self.recent.request_id == request_id:
                return self.recent.latest
            if self.robot.get_info().get('is_read_only') is not False:
                return result('read_only', '이 제어센터에서 팔 작업을 실행할 수 없습니다.')
            if not self.robot.is_operator(client_id):
                return result('not_operator', '팔 작업을 시작하려면 조작 권한을 받으세요.')
            robot_id = self.robot.get_info().get('pick_motion_robot_id')
            issue = start_issue(self.robot.get_status(), robot_id)
            if issue:
                return result('conflict', issue)
            bridge = self.transport('status', {})
            if bridge is ACCESS_DENIED:
                return result('unavailable', '제어센터 팔 추론 서비스의 연결 인증을 확인하세요.')
            if not isinstance(bridge, dict) or bridge.get('ok') is not True:
                return result('unavailable', '제어센터 팔 추론 서비스에 연결할 수 없습니다.')
            if bridge.get('configured_robot_id') != robot_id:
                return result('conflict', 'GPU와 팔 보정 프로필의 로봇 ID가 일치하지 않습니다.')
            if bridge.get('phase') not in ('idle', *TERMINAL_PHASES):
                return result('conflict', '팔 추론 서비스에서 진행 중인 작업을 종료한 뒤 시작하세요.')
            if not self.is_connected(client_id) or not self.robot.is_operator(client_id):
                return result('not_operator', '팔 작업을 시작하려면 연결과 조작 권한을 확인하세요.')
            robot_id = self.robot.get_info().get('pick_motion_robot_id')
            issue = start_issue(self.robot.get_status(), robot_id)
            if issue:
                return result('conflict', issue)
            if bridge.get('configured_robot_id') != robot_id:
                return result('conflict', '팔 보정 프로필이 변경되었습니다.')
            released = self.robot.release_control(client_id)
            if released.get('ok') is not True:
                return result('conflict', '팔 추론 서비스에 조작 권한을 넘기지 못했습니다.')
            run = Run(client_id, request_id, self.clock(), robot_id)
            self.run = run
        try:
            return self.forward(run, 'start')
        finally:
            if self.supervise:
                threading.Thread(target=self.watch, args=(run,), daemon=True).start()

    def forward(self, run, action):
        with self.lock:
            if self.run is not run:
                return run.latest or result('conflict', '팔 작업이 종료되었습니다.')
            if action in ('start', 'confirm') and run.abort:
                return result('ok', '팔 작업 정지 확인 중입니다.', phase='stopping')
            parameters = {'run_id': run.run_id} if run.run_id else {'request_id': run.request_id}
            if action == 'start':
                parameters['robot_id'] = run.robot_id
        payload = self.transport(action, parameters)
        if payload is ACCESS_DENIED:
            with self.lock:
                if self.run is run and action == 'start' and run.run_id is None:
                    self.run = None
                    return result('unavailable', '제어센터 팔 추론 서비스의 연결 인증을 확인하세요.')
            payload = None
        # Native snapshots are taken outside the bridge network wait and never send motor commands.
        snapshot = {}
        safe = False
        terminal = payload and payload.get('phase') in TERMINAL_PHASES
        if terminal:
            try:
                snapshot = self.robot.get_status()
                safe = wheel_off(snapshot) and odom_stationary(snapshot) and pc_idle(snapshot)
            except Exception:
                pass
        with self.lock:
            if self.run is not run:
                return run.latest or result('conflict', '팔 작업이 종료되었습니다.')
            if payload is None:
                run.abort = True
                return result('unavailable', '팔 추론 서비스 응답이 끊겨 정지를 확인하고 있습니다.')
            upstream_id = payload.get('run_id')
            if not identifier(upstream_id) or run.run_id not in (None, upstream_id):
                run.abort = True
                return result('unavailable', '팔 추론 서비스의 작업 번호를 확인할 수 없습니다.')
            run.run_id = upstream_id
            phase = payload.get('phase')
            if phase not in (*MOTION_PHASES, *TERMINAL_PHASES):
                run.abort = True
                return result('unavailable', '팔 추론 서비스의 작업 진행 상태를 확인할 수 없습니다.')
            if payload.get('request_id', run.request_id) != run.request_id:
                run.abort = True
                return result('unavailable', '팔 추론 서비스의 요청 번호가 일치하지 않습니다.')
            if run.abort and phase in MOTION_PHASES:
                phase = 'stopping'
            if terminal and not safe:
                return result('ok', '팔 제어 종료와 로봇 정지를 확인하고 있습니다.', run_id=run.run_id,
                              phase='stopping')
            message = payload.get('message')
            if run.abort and terminal:
                phase = 'stopped'
                message = '팔 작업이 정지했고 바퀴 토크 OFF를 확인했습니다.'
            if phase == 'ready' and (not run.confirmed or not idle_arm(snapshot, run.robot_id) or not arm_held(snapshot)
                                     or payload.get('ok') is not True
                                     or payload.get('robot_id') != run.robot_id or payload.get('pose_verified') is not True
                                     or payload.get('local_client_disconnected') is not True):
                phase = 'failed'
                message = '상자 배치, 팔레트 운반 자세 또는 PC 제어 종료를 확인하지 못했습니다.'
            if phase in PHASE_ORDER and PHASE_ORDER[phase] < PHASE_ORDER.get((run.latest or {}).get('phase'), -1):
                return run.latest
            run.latest = result('ok', message[:240] if isinstance(message, str) else '팔 작업 상태 확인',
                                run_id=run.run_id, phase=phase,
                                awaiting_confirmation=phase == 'picking' and not run.confirmed)
            if phase in TERMINAL_PHASES:
                self.recent = run
                self.run = None
            return run.latest

    def watch(self, run):
        while True:
            time.sleep(0.3)
            with self.lock:
                if self.run is not run:
                    return
                expired = self.clock() - run.heartbeat > HEARTBEAT_TIMEOUT or not self.is_connected(run.client_id)
            try:
                snapshot = self.robot.get_status()
                estopped = (snapshot.get('estop') or {}).get('is_latched') is not False
                stationary = odom_stationary(snapshot) and navigation_stopped(snapshot)
            except Exception:
                estopped, stationary = True, False
            with self.lock:
                if self.run is not run:
                    return
                run.abort = run.abort or expired or estopped or not stationary
                abort = run.abort
            if abort:
                self.forward(run, 'stop')

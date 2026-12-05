"""정상 복귀 뒤 팔레트 들기. 동일 워커/연결로 실행하여 제어 명령 중복 방지."""
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

JOINTS = ('shoulder_pan','shoulder_lift','elbow_flex','wrist_flex','wrist_roll','gripper')
FINAL_POSE_TIMEOUT_S = 2.0
FINAL_POSE_SAMPLES = 3

def load_motion(robot_id):
    from services.net.lekiwi_units import build_arm_action

    expected_id = os.environ.get('LEKIWI_PICK_ROBOT_ID', '').strip()
    if not expected_id or robot_id != expected_id:
        raise ValueError('팔레트 모션과 연결한 로봇의 보정 ID를 확인하세요.')
    filename = os.environ.get('LEKIWI_PALLET_MOTION_PATH', '').strip()
    expected_sha = os.environ.get('LEKIWI_PALLET_MOTION_SHA256', '').strip().lower()
    if not filename or not re.fullmatch(r'[0-9a-f]{64}', expected_sha):
        raise ValueError('검증한 팔레트 모션 파일 경로와 SHA256을 설정하세요.')
    raw = Path(filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError('팔레트 기록이 변경됐습니다. 시작 자세와 기록을 다시 확인하세요.')
    data = json.loads(raw)
    if data.get('mode') != 'real' or data.get('robot_id') != expected_id:
        raise ValueError('팔레트 모션의 보정 ID 또는 녹화 모드를 확인하세요.')
    frames = data.get('frames', [])
    if not frames:
        raise ValueError('팔레트 기록이 비어 있습니다.')
    result = []
    previous = -1.0
    for f in frames:
        t = float(f['t']); a = f['action']
        if not math.isfinite(t) or t < 0 or t < previous:
            raise ValueError('모션 시간값이 잘못됐습니다.')
        for j in JOINTS:
            if not math.isfinite(float(a[j+'.pos'])):
                raise ValueError('관절값이 유효하지 않습니다.')
        if any(float(a.get(k,0)) != 0 for k in ('x.vel','y.vel','theta.vel')):
            raise ValueError('바퀴 이동이 포함된 기록은 자동 연결하지 않습니다.')
        result.append((t,build_arm_action(a)))
        previous = t
    if result[0][0] != 0:
        raise ValueError('첫 프레임 시간이 0이 아닙니다.')
    return result

def check_start(observation, target):
    for j in JOINTS:
        k = 'arm_'+j+'.pos'
        value = float(observation[k])
        tolerance = 5.0 if j == 'gripper' else 3.0
        if not math.isfinite(value) or abs(value-target[k]) > tolerance:
            raise ValueError(f'자동 재생 보류: {j}가 녹화 시작 자세와 다릅니다 (현재 {value:.2f}, 목표 {target[k]:.2f}).')


def final_pose_matches(observation, target):
    """Compare all six observed axes with the last recorded command."""
    matched = True
    for joint in JOINTS:
        key = f'arm_{joint}.pos'
        actual = float(observation[key])
        desired = float(target[key])
        tolerance = 5.0 if joint == 'gripper' else 3.0
        if not math.isfinite(actual) or not math.isfinite(desired):
            raise ValueError(f'팔레트 재생 후 {joint} 관측이 유효하지 않습니다.')
        if abs(actual - desired) > tolerance:
            matched = False
    return matched


def wait_for_final_pose(robot, target, abort, emit_observation):
    """Require consistent final readings after sending the last frame."""
    deadline = time.monotonic() + FINAL_POSE_TIMEOUT_S
    matching = 0
    while time.monotonic() < deadline:
        if abort.is_set():
            return False
        observation = robot.get_observation()
        if abort.is_set():
            return False
        if time.monotonic() > deadline:
            break
        emit_observation(observation)
        matched = final_pose_matches(observation, target)
        matching = matching + 1 if matched else 0
        if matching >= FINAL_POSE_SAMPLES:
            return not abort.is_set()
        if abort.wait(0.1):
            return False
    raise RuntimeError('팔레트 재생 후 최종 관절 자세를 확인하지 못했습니다.')

def align_to_start(robot, target, abort, status, emit_observation):
    """현재 실측 자세에서 첫 프레임까지 저속 보간. 도착 확인 후에만 재생."""
    from services.net.lekiwi_units import BASE_STOP
    if abort.is_set():
        return False
    observation = robot.get_observation()
    keys = ['arm_'+j+'.pos' for j in JOINTS]
    current = {k: float(observation[k]) for k in keys}
    if not all(math.isfinite(v) and math.isfinite(float(target[k])) for k,v in current.items()):
        raise ValueError('연결 이동: 실제 관절값 또는 목표값이 유효하지 않습니다.')
    try:
        check_start(observation, target)
        return not abort.is_set()
    except ValueError:
        pass
    # 이 연결은 근접한 대기 자세끼리의 이동용이다. 다른 자세에서 긴 경로를 생성하지 않는다.
    for k in keys:
        limit = 20.0 if k.endswith('gripper.pos') else 30.0
        if abs(target[k]-current[k]) > limit:
            raise ValueError(f'연결 이동 범위 초과: {k} 차이 {abs(target[k]-current[k]):.2f}. 시작 자세를 확인하세요.')
    duration = max(1.0, max(abs(target[k]-current[k]) /
                    (10.0 if k.endswith('gripper.pos') else 5.0) for k in keys))
    steps = math.ceil(duration*30)
    interval = duration/steps
    status(f'녹화 시작 자세로 연결 이동 중… 약 {duration:.1f}초 · 정지로 중단')
    for step in range(1,steps+1):
        # 지연 후 명령을 몰아 보내지 않는다. 각 명령 사이 최소 interval을 유지한다.
        if abort.wait(interval) or abort.is_set():
            return False
        ratio = step/steps
        action = {k:current[k]+(target[k]-current[k])*ratio for k in keys}
        action.update(BASE_STOP)
        robot.send_action(action)
        if step%3==0 or step==steps:
            measured = robot.get_observation()
            for k in keys:
                actual = float(measured[k])
                if not math.isfinite(actual) or abs(actual-action[k]) > 15.0:
                    raise ValueError(f'연결 이동 추종 이상: {k}. 모션 재생을 중단합니다.')
            emit_observation(measured)
    # 명령을 다 보낸 것과 실제 도착을 구분한다. 최종 오차 기준은 기존 그대로 유지.
    error = None
    for _ in range(20):
        if abort.is_set():
            return False
        try:
            check_start(robot.get_observation(),target)
            return not abort.is_set()
        except ValueError as exc:
            error = exc
        if abort.wait(0.1):
            return False
    raise ValueError(f'연결 이동 후 시작 자세에 도착하지 못했습니다: {error}')

def replay_after_return(robot, frames, abort, status, emit_observation):
    if abort.is_set():return False
    if not align_to_start(robot, frames[0][1], abort, status, emit_observation):
        return False
    started = time.monotonic()
    status('팔레트 들기 자동 재생 중… 정지를 누르면 즉시 중단')
    for i,(t,action) in enumerate(frames):
        delay=max(0.0,started+t-time.monotonic())
        if abort.wait(delay) or abort.is_set():return False
        # 네트워크 지연 뒤 프레임을 한꺼번에 몰아 보내지 않는다.
        if time.monotonic()-started-t > 0.5:
            raise RuntimeError('팔레트 모션 재생 지연이 커서 중단했습니다.')
        robot.send_action(action)
        if i%15==0:
            emit_observation(robot.get_observation())
            status(f'팔레트 들기 자동 재생 {(i+1)*100/len(frames):.0f}% · 정지로 중단')
    status('팔레트 재생 후 최종 관절 자세 확인 중')
    return wait_for_final_pose(robot, frames[-1][1], abort, emit_observation)

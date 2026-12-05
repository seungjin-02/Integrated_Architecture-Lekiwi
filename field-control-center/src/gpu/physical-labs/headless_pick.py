"""Run the existing ACT and pallet motion worker without the Physical Labs GUI."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import queue
import re
import signal
import sys
import threading


MAX_COMMAND_BYTES = 512


def install_protocol_output():
    """Keep application and library output away from the JSON stdout stream."""
    sys.stdout.flush()
    output = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8', buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return output


def read_commands(stream, inbox, stop_requested):
    while not stop_requested.is_set():
        try:
            raw = stream.readline(MAX_COMMAND_BYTES + 1)
        except OSError:
            stop_requested.set()
            return
        if not raw:
            stop_requested.set()
            return
        try:
            if len(raw) > MAX_COMMAND_BYTES or not raw.endswith(b'\n'):
                raise ValueError('command length or framing')
            command = json.loads(raw.decode('utf-8'))
            if command not in ({'action': 'confirm'}, {'action': 'stop'}):
                raise ValueError('unknown command')
        except (ValueError, UnicodeError):
            try:
                inbox.put_nowait('invalid')
            except queue.Full:
                stop_requested.set()
            return
        if command['action'] == 'stop':
            stop_requested.set()
            return
        try:
            inbox.put_nowait('confirm')
        except queue.Full:
            stop_requested.set()
            return


class PickRun:
    def __init__(self, worker, emit, robot_id):
        self.robot_id = robot_id
        self.worker = worker
        self.emit = emit
        self.phase = 'starting'
        self.error = None
        self.cancelled = False
        self.evidence = None

    def started(self):
        if not self.cancelled and self.error is None:
            self.phase = 'picking'
            self.emit('picking', '상자가 팔레트에 놓이면 확인을 누르세요.')

    def confirm(self):
        if self.phase != 'picking' or self.cancelled or self.error is not None:
            return
        if not self.worker.confirm_box_placement():
            self.fail('상자 작업 완료 요청을 처리할 수 없습니다.')
            return
        self.phase = 'lifting'
        self.emit('lifting', '시작 자세 복귀 후 팔레트 모션을 실행합니다.')

    def fail(self, message):
        self.error = str(message)
        self.worker.abort()

    def stop(self):
        if not self.cancelled:
            self.cancelled = True
            self.worker.abort()

    def candidate(self, evidence):
        if self.phase == 'lifting' and evidence == {
            'phase': 'pallet_lift_observed',
            'robot_id': self.robot_id,
            'pose_verified': True,
            'local_client_disconnected': True,
        }:
            self.evidence = {key: evidence[key] for key in (
                'robot_id', 'pose_verified', 'local_client_disconnected',
            )}

    def finished(self):
        if self.cancelled:
            self.emit('stopped', '팔 작업을 중단했습니다.')
            return 0
        if self.error is not None or self.evidence is None:
            self.emit('failed', self.error or '최종 관절 자세와 추론 연결 종료를 확인하지 못했습니다.')
            return 1
        self.emit('ready', '최종 관절 자세와 추론 연결 종료를 확인했습니다.', **self.evidence)
        return 0


def require_env(name):
    value = os.getenv(name, '').strip()
    if not value:
        raise ValueError(f'{name} 설정이 필요합니다.')
    return value


def configured_port(name, default):
    value = int(os.getenv(name, str(default)))
    if not 1 <= value <= 65535:
        raise ValueError(f'{name} 포트 번호가 유효하지 않습니다.')
    return value


def configure_worker():
    app_root = Path(require_env('LEKIWI_PICK_APP_ROOT')).resolve(strict=True)
    model = Path(require_env('LEKIWI_PICK_MODEL_PATH')).resolve(strict=True)
    motion = Path(require_env('LEKIWI_PALLET_MOTION_PATH')).resolve(strict=True)
    robot_id = require_env('LEKIWI_PICK_ROBOT_ID')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', robot_id):
        raise ValueError('팔 보정 ID의 형식을 확인하세요.')
    host = require_env('LEKIWI_PICK_ROBOT_HOST')
    ssh_user = require_env('LEKIWI_PICK_SSH_USER')
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]*', host) is None:
        raise ValueError('로봇 호스트 주소가 유효하지 않습니다.')
    if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', ssh_user) is None:
        raise ValueError('SSH 사용자 이름이 유효하지 않습니다.')
    for name in (
        'services/net/ros_lekiwi_client.py',
        'services/net/gated_pallet_demo.py',
        'services/net/lekiwi_inference_worker.py',
    ):
        if not (app_root / name).is_file():
            raise ValueError(f'GPU 런타임에서 필요한 소스가 없습니다. {name}')
    if not motion.is_file() or not (model / 'model.safetensors').is_file():
        raise ValueError('팔레트 원본 모션 또는 추론 모델이 없습니다.')
    config = json.loads((model / 'config.json').read_text(encoding='utf-8'))
    input_keys = config.get('input_features', {})
    camera_keys = {key for key in input_keys if key.startswith('observation.images.')}
    if config.get('type') != 'act_spatial_bbox' or camera_keys != {'observation.images.front', 'observation.images.wrist'}:
        raise ValueError('전방·손목 카메라를 쓰는 제공 모델의 추론 사본을 선택하세요.')
    detector_path = config.get('bbox_model')
    if not isinstance(detector_path, str) or not Path(detector_path).is_file():
        raise ValueError('모델에 설정된 YOLO 검출기 파일을 찾을 수 없습니다.')
    os.environ['LEKIWI_PALLET_MOTION_PATH'] = str(motion)
    sys.path.insert(0, str(app_root))

    # Import inference libraries on the main thread, before starting the worker.
    import lerobot.datasets.lerobot_dataset  # noqa: F401
    import torch
    import ultralytics  # noqa: F401
    if not torch.cuda.is_available():
        raise RuntimeError('팔 추론을 실행할 CUDA GPU를 사용할 수 없습니다.')

    from PyQt6.QtCore import QCoreApplication, QTimer
    from services.net.lekiwi_inference_worker import LekiwiInferenceWorker
    from services.net.ssh_service import SshTarget
    if not all(hasattr(LekiwiInferenceWorker, name) for name in ('pallet_handoff_candidate', 'box_inference_ready')):
        raise ValueError('GPU 런타임에 팔레트 인계 워커 변경본을 적용해야 합니다.')
    application = QCoreApplication(['lekiwi-pick'])
    worker = LekiwiInferenceWorker(
        remote_ip=host,
        pi_robot_id=robot_id,
        camera_names=('front', 'wrist'),
        ssh_target=SshTarget(
            host=host, user=ssh_user,
            port=configured_port('LEKIWI_PICK_SSH_PORT', 22),
            host_key_alias=os.getenv('LEKIWI_PICK_SSH_HOST_KEY_ALIAS', ''),
        ),
        protocol='ros',
        zmq_cmd_port=configured_port('LEKIWI_PICK_CMD_PORT', 5555),
        zmq_obs_port=configured_port('LEKIWI_PICK_OBS_PORT', 5556),
        gateway_port=configured_port('LEKIWI_PICK_GATEWAY_PORT', 8080),
        robot_kind='lekiwi',
        robot_id=robot_id,
        cameras=[],
        policy_path=str(model),
        instruction='',
        fps=30,
        return_to_start=True,
    )
    worker._pallet_demo_enabled = True
    return application, QTimer, worker, robot_id


def run(emit):
    inbox = queue.Queue(maxsize=16)
    stop_requested = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop_requested.set())
    # An unbuffered reader can still be blocked when the worker finishes. It
    # must not hold sys.stdin's buffered-reader lock during Python shutdown.
    command_stream = io.FileIO(os.dup(sys.stdin.fileno()), mode='rb')
    threading.Thread(target=read_commands, args=(command_stream, inbox, stop_requested), daemon=True).start()

    application, timer_type, worker, robot_id = configure_worker()
    state = PickRun(worker, emit, robot_id)

    def poll():
        if stop_requested.is_set():
            state.stop()
            return
        while True:
            try:
                action = inbox.get_nowait()
            except queue.Empty:
                return
            if action == 'confirm':
                state.confirm()
            else:
                state.fail('추론 제어 명령의 형식이 올바르지 않습니다.')

    def finish():
        poll()
        application.exit(state.finished())

    worker.box_inference_ready.connect(state.started)
    worker.error.connect(state.fail)
    worker.pallet_handoff_candidate.connect(state.candidate)
    worker.finished.connect(finish)

    timer = timer_type()
    timer.timeout.connect(poll)
    timer.start(25)

    poll()
    if state.cancelled or state.error is not None:
        return state.finished()
    worker.start()
    return application.exec()


def main():
    with install_protocol_output() as output, contextlib.redirect_stdout(sys.stderr):
        def emit(phase, message, **evidence):
            print(json.dumps({'phase': phase, 'message': message, **evidence}, ensure_ascii=False),
                  file=output, flush=True)

        try:
            if len(sys.argv) != 1:
                raise ValueError('이 실행기는 위치 인자 없이 시작합니다.')
            return run(emit)
        except Exception as exc:
            emit('failed', str(exc))
            return 1


if __name__ == '__main__':
    sys.exit(main())

"""SO-101 추론 워커 (QThread).

학습된 lerobot Policy 를 in-process 로 로드해 follower 에 액션을 송출하는
무한 추론 루프. `TeleopWorker` 와 동일한 시그널 카탈로그를 따라 같은 좌측
3D / 우측 카메라 패널을 재사용한다.

기준 스크립트: `lerobot/src/lerobot/scripts/lerobot_inference.py`
(설치 패키지 경로명에 맞춰 `lerobot.utils.control_utils.predict_action` 등을 사용).

내보내는 시그널:
    started                       — 모델/로봇 연결 완료, 루프 진입 직전
    motor_positions(dict)         — observation: {motor_name: float}
    action_positions(dict)        — policy 산출 action: {motor_name: float}
    camera_frame(name, ndarray)   — RGB uint8 (H,W,3)
    tick_rate(float)              — 직전 윈도우 평균 Hz
    status(str)                   — 단계별 진행 상태(한국어)
    error(str)                    — 오류 발생 (스레드 종료)
    stopped                       — 정상 종료 직후
"""

from __future__ import annotations

import logging
import threading
import time

from PyQt6.QtCore import QThread, pyqtSignal

from services.lerobot_connect import connect_lerobot_device
from services.motor_bus_errors import describe_exception
from services.scenario_logger import log_app

logger = logging.getLogger(__name__)

#: 시작 자세 복귀 속도(도/초). 사람이 보고 반응할 수 있어야 한다 — 정책 추종보다 느리게.
RETURN_DEG_PER_SEC = 45.0
#: 복귀에 쓰는 시간의 하한·상한(초). 상한은 "정지를 눌렀는데 안 멈춘다" 를 막는 안전장치.
RETURN_MIN_S = 0.5
RETURN_MAX_S = 5.0


class InferenceWorker(QThread):
    """학습된 policy 로 무한 추론 루프를 돌리는 워커."""

    started = pyqtSignal()
    motor_positions = pyqtSignal(dict)
    action_positions = pyqtSignal(dict)
    camera_frame = pyqtSignal(str, object)
    tick_rate = pyqtSignal(float)
    status = pyqtSignal(str)
    error = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(
        self,
        *,
        robot_kind: str,
        robot_id: str,
        robot_port: str,
        cameras: list[dict] | None,
        policy_path: str,
        instruction: str = "",
        fps: int = 25,
        return_to_start: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._robot_kind = robot_kind
        self._robot_id = robot_id
        self._robot_port = robot_port
        self._cameras = list(cameras or [])
        self._policy_path = policy_path
        self._instruction = (instruction or "").strip()
        self._fps = max(1, int(fps))
        self._stop_event = threading.Event()
        #: ⚠️ `_stop_event` 와 **따로** 둔다. 정지 후 복귀 동작은 `_stop_event` 가 이미
        #: set 된 상태에서 돌기 때문에, 그걸로는 복귀를 멈출 수 없다.
        self._abort_event = threading.Event()
        self._return_to_start = bool(return_to_start)
        self._return_completed = False
        #: 추론 시작 시점의 관절 자세 (`{"<관절>.pos": 값}`). 복귀 목표.
        self._start_pose: dict[str, float] = {}

    # ── 외부 API ────────────────────────────────────────────────
    def cancel(self) -> None:
        """정지 요청 — 다음 iteration 에 루프가 빠져나간다.

        `return_to_start` 가 켜져 있으면 루프를 빠져나온 뒤 **시작 자세로 천천히
        복귀**한 다음 종료한다. 즉시 멈춰야 하면 `abort()`.
        """
        self._stop_event.set()

    def abort(self) -> None:
        """**즉시** 정지 — 복귀 동작도 하지 않는다.

        사용자가 위험을 느껴 다시 [정지] 를 눌렀거나, 앱 종료·다른 탭이 포트를
        요구하는 경우처럼 더 기다릴 수 없을 때 쓴다.
        """
        self._stop_event.set()
        self._abort_event.set()
        log_app("INFERENCE_ABORT", "즉시 정지 요청")

    def is_returning(self) -> bool:
        """지금 시작 자세로 복귀 중인가 (화면이 버튼 문구를 바꾸는 데 쓴다)."""
        return self._stop_event.is_set() and not self._abort_event.is_set()

    # ── 메인 실행 ───────────────────────────────────────────────
    def run(self) -> None:  # noqa: C901
        robot = None
        try:
            self.status.emit("모델 로딩 중…")
            from lerobot.cameras.opencv.configuration_opencv import OpenCVCameraConfig
            from lerobot.configs.policies import PreTrainedConfig
            # 0.6.0: lerobot.datasets.feature_utils → lerobot.utils.feature_utils 로 이동
            from lerobot.utils.feature_utils import (
                build_dataset_frame,
                combine_feature_dicts,
            )
            from lerobot.datasets.pipeline_features import (
                aggregate_pipeline_dataset_features,
                create_initial_features,
            )
            from lerobot.policies.factory import (
                get_policy_class,
                make_pre_post_processors,
            )
            from lerobot.policies.utils import make_robot_action
            from lerobot.processor import make_default_processors
            from lerobot.utils.constants import OBS_STR
            # 0.6.0: lerobot.utils.control_utils 삭제 → predict_action 은 common 으로 이동
            from lerobot.common.control_utils import predict_action
            from lerobot.utils.device_utils import get_safe_torch_device

            # 1) Policy 로드
            policy_cfg = PreTrainedConfig.from_pretrained(self._policy_path)
            policy_cfg.pretrained_path = self._policy_path
            policy_cls = get_policy_class(policy_cfg.type)
            policy = policy_cls.from_pretrained(
                pretrained_name_or_path=self._policy_path,
                config=policy_cfg,
            )
            policy.to(policy_cfg.device)
            preprocessor, postprocessor = make_pre_post_processors(
                policy_cfg=policy_cfg,
                pretrained_path=self._policy_path,
            )
            device = get_safe_torch_device(policy.config.device)
            log_app(
                "INFERENCE_POLICY_LOADED",
                f"type={policy_cfg.type} device={device}",
            )

            # 2) 로봇/카메라 초기화
            self.status.emit("로봇 연결 중…")
            # `_robot_kind` 는 lerobot robot_type (`so101_follower` / `so102_follower`) —
            # SO-102 는 앱이 등록한 7모터 클래스를 쓴다.
            from services.so_arm_lerobot import follower_classes

            SO101Follower, SO101FollowerConfig = follower_classes(self._robot_kind)
            cam_configs = self._build_camera_configs(OpenCVCameraConfig)
            robot_cfg = SO101FollowerConfig(
                port=self._robot_port,
                id=self._robot_id,
                cameras=cam_configs,
                calibration_dir=None,  # lerobot HF 캐시 기본 경로
                disable_torque_on_disconnect=True,
            )
            robot = SO101Follower(robot_cfg)

            _, robot_action_processor, robot_observation_processor = (
                make_default_processors()
            )
            robot_features = combine_feature_dicts(
                aggregate_pipeline_dataset_features(
                    pipeline=robot_action_processor,
                    initial_features=create_initial_features(
                        action=robot.action_features,
                    ),
                    use_videos=True,
                ),
                aggregate_pipeline_dataset_features(
                    pipeline=robot_observation_processor,
                    initial_features=create_initial_features(
                        observation=robot.observation_features,
                    ),
                    use_videos=True,
                ),
            )

            policy.reset()
            preprocessor.reset()
            postprocessor.reset()

            connect_lerobot_device(robot, "팔로워")
            log_app(
                "INFERENCE_CONNECTED",
                f"port={self._robot_port} cameras={list(cam_configs.keys())}",
            )
            self.started.emit()

            # 3) 무한 루프
            self._run_loop(
                robot=robot,
                policy=policy,
                preprocessor=preprocessor,
                postprocessor=postprocessor,
                device=device,
                robot_features=robot_features,
                robot_action_processor=robot_action_processor,
                robot_observation_processor=robot_observation_processor,
                build_dataset_frame=build_dataset_frame,
                make_robot_action=make_robot_action,
                obs_str=OBS_STR,
                predict_action=predict_action,
                use_amp=getattr(policy.config, "use_amp", False),
                robot_type=getattr(robot_cfg, "type", self._robot_kind),
            )

        except Exception as exc:
            log_app("INFERENCE_ERROR", f"{type(exc).__name__}: {exc}")
            logger.exception("추론 워커 오류")
            self.error.emit(describe_exception(exc))
        finally:
            if robot is not None:
                try:
                    robot.disconnect()
                except Exception:
                    logger.debug("follower disconnect 실패", exc_info=True)
            log_app("INFERENCE_DISCONNECTED", "")
            self.stopped.emit()

    # ── 내부 헬퍼 ───────────────────────────────────────────────
    def _build_camera_configs(self, OpenCVCameraConfig) -> dict:
        """robot_config 카메라 dict 리스트 → lerobot OpenCVCameraConfig dict.

        TeleopWorker 와 동일한 폴백 전략(누락 fps 는 cv2 프로빙 후 채움).
        """
        from config.device_scan import probe_camera_profile

        DEFAULT_W, DEFAULT_H, DEFAULT_FPS = 640, 480, 30
        out: dict = {}
        for cam in self._cameras:
            name = (cam.get("name") or "").strip()
            device = (cam.get("device") or "").strip()
            if not name or not device:
                continue
            width = int(cam.get("width") or 0)
            height = int(cam.get("height") or 0)
            fps = int(cam.get("fps") or 0)
            if not (width and height and fps):
                pw, ph, pfps = probe_camera_profile(device)
                if not width and pw:
                    width = int(pw)
                if not height and ph:
                    height = int(ph)
                if not fps and pfps:
                    fps = int(round(pfps))
                log_app(
                    "INFERENCE_CAMERA_PROBE",
                    f"name={name} device={device} "
                    f"probed=({pw}x{ph}@{pfps}) used=({width}x{height}@{fps})",
                )
            out[name] = OpenCVCameraConfig(
                index_or_path=device,
                width=width or DEFAULT_W,
                height=height or DEFAULT_H,
                fps=fps or DEFAULT_FPS,
            )
        return out

    def _run_loop(
        self,
        *,
        robot,
        policy,
        preprocessor,
        postprocessor,
        device,
        robot_features,
        robot_action_processor,
        robot_observation_processor,
        build_dataset_frame,
        make_robot_action,
        obs_str,
        predict_action,
        use_amp,
        robot_type,
    ) -> None:
        last_tick = time.monotonic()
        ticks = 0
        TICK_WINDOW_S = 1.0
        target_dt = 1.0 / self._fps
        instruction = self._instruction or None

        while not self._stop_event.is_set():
            t_loop_start = time.perf_counter()
            try:
                obs = robot.get_observation()
                if not self._start_pose:
                    # ⚠️ **정책이 팔을 움직이기 전에** 잡아야 시작 자세다.
                    self._start_pose = self._extract_pos_keys(obs)
                obs_processed = robot_observation_processor(obs)
                observation_frame = build_dataset_frame(
                    robot_features, obs_processed, prefix=obs_str,
                )
                action_values = predict_action(
                    observation=observation_frame,
                    policy=policy,
                    device=device,
                    preprocessor=preprocessor,
                    postprocessor=postprocessor,
                    use_amp=use_amp,
                    task=instruction,
                    robot_type=robot_type,
                )
                act_processed_policy = make_robot_action(action_values, robot_features)
                robot_action_to_send = robot_action_processor(
                    (act_processed_policy, obs),
                )
                if self._stop_event.is_set():
                    break
                robot.send_action(self._sanitize_action(robot_action_to_send))
            except Exception as exc:
                log_app("INFERENCE_LOOP_ERROR", f"{type(exc).__name__}: {exc}")
                self.error.emit(describe_exception(exc))
                return          # ⚠️ 오류 경로에서는 복귀하지 않는다 — 로봇 상태를 모른다

            self._emit_observation(obs)
            self._emit_action(act_processed_policy)

            ticks += 1
            now = time.monotonic()
            elapsed = now - last_tick
            if elapsed >= TICK_WINDOW_S:
                self.tick_rate.emit(ticks / elapsed)
                ticks = 0
                last_tick = now

            # FPS 유지 — cancel 응답성 위해 잘게 sleep.
            dt = time.perf_counter() - t_loop_start
            sleep_t = target_dt - dt
            if sleep_t > 0:
                deadline = time.perf_counter() + sleep_t
                while not self._stop_event.is_set():
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        break
                    time.sleep(min(rem, 0.02))

        # 사용자가 [정지] 를 눌러 정상적으로 빠져나온 경로에서만 복귀한다.
        self._roll_back_to_start(robot)

    # ── 시작 자세 복귀 ──────────────────────────────────────────
    def _roll_back_to_start(self, robot) -> None:
        """정지 후 **시작 자세로 천천히** 되돌린다.

        추론이 끝난 팔은 작업 도중 자세로 멈춘다. 수업에서는 다음 사람이 바로
        시작할 수 있도록 처음 자세로 돌아가 있는 편이 낫다.

        ⚠️ **이것도 자율 동작이다.** 사용자는 방금 [정지] 를 눌렀는데 로봇이 더
        움직인다 — 위험을 느껴 누른 것일 수도 있다. 그래서:

        - `RETURN_DEG_PER_SEC` 로 **정책 추종보다 느리게** 간다 (사람이 반응할 시간)
        - `abort()` 가 **매 스텝** 확인된다 — 다시 [정지] 를 누르면 즉시 멈춘다
        - `RETURN_MAX_S` 상한이 있다 — "정지를 눌렀는데 안 멈춘다" 를 막는다
        - 오류로 빠져나온 경로에서는 **아예 하지 않는다** (`_run_loop` 참조)
        - 실패해도 조용히 넘어간다 — 종료를 막는 것보다 낫다
        """
        self._return_completed = False
        if not self._return_to_start or not self._start_pose:
            return
        if self._abort_event.is_set():
            return
        try:
            current = self._extract_pos_keys(robot.get_observation())
        except Exception:
            logger.debug("복귀 전 관측 실패 — 복귀를 건너뛴다", exc_info=True)
            return

        joints = [k for k in self._start_pose if k in current]
        if not joints:
            return
        max_delta = max(abs(self._start_pose[k] - current[k]) for k in joints)
        if max_delta < 0.5:
            self._return_completed = True
            return                              # 이미 시작 자세 — 움직일 필요 없다

        duration = min(RETURN_MAX_S, max(RETURN_MIN_S, max_delta / RETURN_DEG_PER_SEC))
        total = max(1, int(duration * self._fps))
        log_app(
            "INFERENCE_RETURN_START",
            f"max_delta={max_delta:.1f} duration={duration:.1f}s steps={total}",
        )
        self.status.emit("시작 자세로 복귀 중…")

        interval = 1.0 / self._fps
        for step in range(1, total + 1):
            if self._abort_event.is_set():
                log_app("INFERENCE_RETURN_ABORTED", f"step={step}/{total}")
                return
            ratio = step / total
            action = {
                k: current[k] + (self._start_pose[k] - current[k]) * ratio
                for k in joints
            }
            try:
                robot.send_action(self._sanitize_action(action))
                self._emit_observation(robot.get_observation())
            except Exception as exc:
                log_app("INFERENCE_RETURN_ERR", f"{type(exc).__name__}: {exc}")
                return
            self._abort_event.wait(interval)

        self._return_completed = not self._abort_event.is_set()
        log_app("INFERENCE_RETURN_DONE", "")

    @staticmethod
    def _extract_pos_keys(d: dict) -> dict[str, float]:
        """관측/액션에서 `*.pos` 키만 **원래 이름 그대로** 추린다.

        ⚠️ `_extract_motor_positions` 와 달리 접미사를 **떼지 않는다.** 여기서 나온
        dict 은 그대로 `send_action` 에 들어가므로 로봇이 아는 키여야 한다
        (SO-101 은 `shoulder_pan.pos`, LeKiwi 는 `arm_shoulder_pan.pos` — 관측 키가
        곧 액션 키라 기종을 가릴 필요가 없다).
        """
        out: dict[str, float] = {}
        for key, value in (d or {}).items():
            if not isinstance(key, str) or not key.endswith(".pos"):
                continue
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    # ── 기종 훅 ─────────────────────────────────────────────────
    def _sanitize_action(self, action: dict) -> dict:
        """로봇으로 보내기 **직전 마지막 관문**. 기종별로 다르다.

        SO-101 은 정책 출력을 그대로 보낸다. LeKiwi 는 바퀴 속도를 0 으로 덮어쓴다 —
        정책이 뭘 내든 굴러가지 않게 하는 안전 장치다 (`LekiwiInferenceWorker`).

        ⚠️ 추론은 **사람이 루프 안에 없는 유일한 모드**다. 정책 출력을 믿지 않는
        지점을 여기 한 곳으로 모아 둔다.
        """
        return action

    @staticmethod
    def _extract_motor_positions(d: dict) -> dict[str, float]:
        """`*.pos` 키만 추려 `{joint_name: float}` 로 변환."""
        out: dict[str, float] = {}
        for key, value in d.items():
            if not isinstance(key, str) or not key.endswith(".pos"):
                continue
            try:
                out[key[: -len(".pos")]] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    def _emit_observation(self, obs: dict) -> None:
        positions = self._extract_motor_positions(obs)
        for key, value in obs.items():
            if isinstance(key, str) and key.endswith(".pos"):
                continue
            if value is None:
                continue
            self.camera_frame.emit(str(key), value)
        if positions:
            self.motor_positions.emit(positions)

    def _emit_action(self, action: dict) -> None:
        positions = self._extract_motor_positions(action)
        if positions:
            self.action_positions.emit(positions)

"""LeKiwi 추론 워커 (QThread) — `InferenceWorker` 를 상속해 로봇만 갈아 끼운다.

## 이 탭은 성격이 다르다

텔레옵·수집은 리더암을 놓으면 멈추고, Motion Replay 는 녹화된 궤적만 따라간다.
**추론은 정책이 스스로 판단해 팔을 움직인다 — 사람이 루프 안에 없는 유일한 모드다.**
그래서 이 파일의 무게는 기능이 아니라 **정책 출력을 어디까지 믿느냐**에 있다.

## 상속 경계

추론 루프(`_run_loop`)·FPS 유지·cancel 응답성·tick 계산은 로봇과 무관하다.
다른 건 셋뿐이라 `run()` 과 훅 둘만 덮어쓴다 (`LekiwiRecordWorker` 와 같은 판단):

| | SO-101 | LeKiwi |
|---|---|---|
| 로봇 | `SO101Follower` (시리얼 + 로컬 카메라) | `LeKiwiClient` (ZMQ) |
| 송신 | 정책 출력 그대로 | **바퀴 0 강제** (`_sanitize_action`) |
| 관측 emit | 전 non-`.pos` 가 카메라 | `arm_` 떼고 `ndim==3` 만 |

## ⚠️ 함정

1. **기본 정책은 9차원, 명시적으로 등록한 팔 전용 정책은 6차원이다.** `make_robot_action` 이
   `robot_features["action"]["names"]`(= `LeKiwiClient._state_ft`, 9개)로 텐서를 푼다.
   학습 데이터에서 바퀴가 늘 0 이었으니 값도 0 근처로 나오지만(lerobot 의 역정규화는
   std=0·mean=0 이면 정확히 0), **그걸 믿지 않는다.** 다른 데이터셋으로 학습한 정책을
   실수로 고르면 그대로 굴러간다.
2. **카메라 이름이 어긋나면 `KeyError` 로 루프가 죽는다.** `build_dataset_frame` 은
   `values[...]` 로 **무조건 인덱싱**하고, `LeKiwiClient` 는 설정에 없는 이름의 프레임을
   **조용히 버린다.** 그래서 첫 관측을 받아 이름을 먼저 확인한다.
   (반면 카메라 **shape** 은 추론에서 검증되지 않는다 — 데이터 수집과 다르다.)
3. **관측 단위.** 로봇이 정규화값을 보내면(구버전 lerobot) 정책 입력이 통째로 틀린다.
   `use_degrees=True` 가 아니면 시작하지 않는다.
4. **최초 lerobot 임포트를 워커에서 하면 세그폴트** — 호출부가
   `ensure_lerobot_datasets()` 로 선임포트한 뒤 `start()` 해야 한다 (CLAUDE.md).
5. **호스트가 떠 있어야 한다** — 카메라가 ZMQ 관측에 실려 온다 (.agent/LEKIWI.md §11).
"""
from __future__ import annotations

import logging
import time

from PyQt6.QtCore import pyqtSignal

from services.inference_worker import InferenceWorker
from services.net import lekiwi_units
from services.scenario_logger import log_app

logger = logging.getLogger(__name__)

#: 첫 관측을 이 시간 안에 못 받으면 호스트가 안 떠 있다고 본다.
_FIRST_OBS_TIMEOUT_S = 8.0


class LekiwiInferenceWorker(InferenceWorker):
    """`InferenceWorker` 와 같은 시그널 계약으로 LeKiwi 를 추론 구동한다."""

    pallet_handoff_candidate = pyqtSignal(dict)
    box_inference_ready = pyqtSignal()

    def __init__(
        self,
        *,
        remote_ip: str,
        pi_robot_id: str,
        camera_names: "tuple[str, ...] | list[str]",
        ssh_target=None,
        zmq_cmd_port: int = 5555,
        zmq_obs_port: int = 5556,
        protocol: str = "",
        gateway_port: int = 8080,
        **kwargs,
    ) -> None:
        """`InferenceWorker` 의 인자를 그대로 받고 원격 접속 정보를 더한다.

        Args:
            pi_robot_id: **Pi 의** 보정 id (`lekiwi01`). ⚠️ 앱 폼의 `robot_id` 가 아니다
                (.agent/LEKIWI.md §2-3).
            camera_names: 기대하는 카메라 이름 (`spec.camera.fixed_names`).
            protocol: 저장된 `remote.protocol` (`"ros"` = ROS2 LeKiwi, 빈 값 = 구 lerobot 호스트).
        """
        kwargs.setdefault("robot_port", "")     # 팔로워 버스가 Pi 에 있다 — PC 포트 없음
        super().__init__(**kwargs)
        self._remote_ip = remote_ip
        self._pi_robot_id = pi_robot_id
        self._camera_names = tuple(camera_names)
        self._ssh_target = ssh_target
        self._zmq_cmd_port = int(zmq_cmd_port)
        self._zmq_obs_port = int(zmq_obs_port)
        self._protocol = protocol or ""
        #: ROS2 LeKiwi 게이트웨이 포트 (`remote.gateway_port`) — 보정 이름 · 연결 실패 이유를 읽는다.
        self._gateway_port = int(gateway_port or 8080)
        self._box_placement_confirmed = False
        #: 첫 관측에서 잰 카메라 shape — 화면·경고용 (feature 로는 쓰지 않는다).
        self.measured_camera_shapes: dict[str, tuple] = {}

    def confirm_box_placement(self) -> bool:
        """Operator confirms the box is placed and requests the normal lift sequence."""
        if (
            not getattr(self, "_pallet_demo_enabled", False)
            or self._stop_event.is_set()
            or self._abort_event.is_set()
        ):
            return False
        self._box_placement_confirmed = True
        self.cancel()
        return True

    # ── 기종 훅 ─────────────────────────────────────────────────
    def _sanitize_action(self, action: dict) -> dict:
        """⚠️ **바퀴를 0 으로 덮어쓴다 — 정책이 뭘 내든.**

        수업에서는 LeKiwi 를 SO-101 처럼 팔만 쓴다 (2026-08-07 결정). 정책은 학습
        데이터를 따라 0 근처를 낼 테지만, **그걸 믿고 바퀴를 맡기는 건 안전 설계가
        아니다.** 다른 데이터셋으로 학습한 정책을 실수로 고르면 로봇이 굴러간다.

        `x.vel` 키 자체는 **빼면 안 된다** — `LeKiwi.send_action` 이 무조건 인덱싱해
        KeyError 를 내고, `lekiwi_host` 가 그걸 삼켜 **팔이 조용히 안 움직인다.**
        """
        out = dict(action or {})
        out.update(lekiwi_units.BASE_STOP)
        return out

    def _emit_observation(self, obs: dict) -> None:
        """관측 → 화면. `arm_` 를 떼고 카메라는 `ndim == 3` 만 보낸다.

        ⚠️ 3D 뷰의 이름표(`_MOTOR_NAME_TO_ID`)는 SO-101 기준이라 접두사가 남으면
        조회가 전부 실패해 **3D 만 조용히 멈춘다** (.agent/LEKIWI.md §12 — 세 번 밟았다).
        `observation.state` 는 shape (9,) 라 `hasattr(shape)` 로 거르면 통과한다.
        """
        positions: dict[str, float] = {}
        for key, value in (obs or {}).items():
            if not isinstance(key, str):
                continue
            if key.endswith(".pos"):
                try:
                    positions[lekiwi_units.strip_arm_prefix(key[: -len(".pos")])] = float(value)
                except (TypeError, ValueError):
                    continue
                continue
            if key.endswith(".vel"):
                continue                       # 바퀴 속도 — 3D 뷰 대상이 아니다
            if not self._is_camera_frame(value):
                continue
            self.camera_frame.emit(key, value)
        if positions:
            self.motor_positions.emit(positions)

    def _emit_action(self, action: dict) -> None:
        """정책이 낸 액션 → 그래프. 관측과 **같은 이름 공간**이어야 겹쳐 볼 수 있다."""
        positions: dict[str, float] = {}
        for key, value in (action or {}).items():
            if not isinstance(key, str) or not key.endswith(".pos"):
                continue
            try:
                positions[lekiwi_units.strip_arm_prefix(key[: -len(".pos")])] = float(value)
            except (TypeError, ValueError):
                continue
        if positions:
            self.action_positions.emit(positions)

    @staticmethod
    def _is_camera_frame(value) -> bool:
        """카메라 영상(H, W, C)인가. `observation.state` 는 (9,) 라 걸러진다."""
        shape = getattr(value, "shape", None)
        return bool(shape is not None and len(shape) == 3)

    # ── 메인 ────────────────────────────────────────────────────
    def run(self) -> None:  # noqa: C901
        robot = None
        final_pose_verified = False
        client_disconnected = False
        try:
            # ⚠️ 단위를 **먼저** 확정한다. 관측 단위가 다르면 정책 입력이 통째로 틀리고,
            # 로봇은 그럴듯하게 엉뚱한 곳으로 간다 — 조용히 어긋나느니 멈춘다.
            problem = self._check_units()
            if problem:
                self.error.emit(problem)
                return

            self.status.emit("모델 로딩 중…")
            from lerobot.common.control_utils import predict_action
            from lerobot.configs.policies import PreTrainedConfig
            from lerobot.datasets.pipeline_features import (
                aggregate_pipeline_dataset_features,
                create_initial_features,
            )
            from lerobot.policies.factory import get_policy_class, make_pre_post_processors
            from lerobot.policies.utils import make_robot_action
            from lerobot.processor import make_default_processors
            from lerobot.utils.constants import OBS_STR
            from lerobot.utils.device_utils import get_safe_torch_device
            from lerobot.utils.feature_utils import (
                build_dataset_frame,
                combine_feature_dicts,
            )

            # 1) 정책 로드 — 부모와 완전히 같다 (로봇 무관).
            from services.net.spatial_policy_loader import load_policy_config, policy_class
            policy_cfg = load_policy_config(self._policy_path)
            policy_cfg.pretrained_path = self._policy_path
            pallet_motion = None
            if getattr(self, "_pallet_demo_enabled", False):
                if policy_cfg.type != "act_spatial_bbox":
                    raise ValueError("팔레트 자동 연결은 gated 또는 spatial 모델에서 사용할 수 있습니다.")
                if not self._return_to_start:
                    raise ValueError("팔레트 자동 연결에는 시작 자세 복귀가 필요합니다.")
                from services.net.gated_pallet_demo import MOTION_ROBOT_ID, load_motion
                if self._pi_robot_id != MOTION_ROBOT_ID:
                    raise ValueError('팔레트 기록과 연결한 로봇의 보정 ID가 일치하지 않습니다.')
                if self._protocol != 'ros':
                    raise ValueError('팔레트 인계는 ROS LeKiwi 연결에서만 지원합니다.')
                if self._ssh_target is None:
                    raise ValueError('팔레트 인계에 필요한 관절 단위 확인 경로가 없습니다.')
                pallet_motion = load_motion()
            from services.net.lekiwi_arm_policy import arm_policy_names, arm_policy_features
            from services.policy_compat import read_policy_spec
            from services.net.lekiwi_arm_policy import ARM_NAMES, BASE_NAMES

            arm_names = arm_policy_names(
                self._policy_path, read_policy_spec(self._policy_path), ARM_NAMES + BASE_NAMES,
            )
            policy = policy_class(policy_cfg.type).from_pretrained(
                pretrained_name_or_path=self._policy_path, config=policy_cfg,
            )
            policy.to(policy_cfg.device)
            preprocessor, postprocessor = make_pre_post_processors(
                policy_cfg=policy_cfg, pretrained_path=self._policy_path,
            )
            device = get_safe_torch_device(policy.config.device)
            log_app("LEKIWI_INFER_POLICY", f"type={policy_cfg.type} device={device}")

            # 2) 로봇 연결 (ZMQ)
            if self._stop_event.is_set():
                return
            self.status.emit("로봇 연결 중…")
            from services.net.ros_lekiwi_client import make_lekiwi_client

            robot = make_lekiwi_client(
                self._protocol,
                remote_ip=self._remote_ip,
                robot_id=self._pi_robot_id,
                cmd_port=self._zmq_cmd_port,
                obs_port=self._zmq_obs_port,
                gateway_port=self._gateway_port,
            )
            if self._stop_event.is_set():
                return
            robot.connect()
            log_app(
                "LEKIWI_INFER_CONNECT",
                f"{self._remote_ip}:{self._zmq_obs_port} pi_id={self._pi_robot_id}",
            )

            # 3) ⚠️ 카메라 **이름**을 먼저 확인한다 — 어긋나면 루프에서 KeyError 로 죽는다.
            self.status.emit("카메라 확인 중…")
            self.measured_camera_shapes = self._await_cameras(robot)
            # ROS 로봇: 이 뒤로 카메라가 끊기면 KeyError 대신 한국어 오류 (구 방식 클라이언트엔 영향 없음).
            robot.required_cameras = self._camera_names
            self._warn_camera_shapes()

            _, robot_action_processor, robot_observation_processor = make_default_processors()
            robot_features = combine_feature_dicts(
                aggregate_pipeline_dataset_features(
                    pipeline=robot_action_processor,
                    initial_features=create_initial_features(action=robot.action_features),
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

            # 관측 9개 중 학습한 팔 6개만 모델에 전달한다. 액션 이름도 같은 순서다.
            # 송신 직전 _sanitize_action 에서 바퀴 정지 3개를 반드시 추가한다.
            if arm_names is not None:
                arm_policy_names(
                    self._policy_path, read_policy_spec(self._policy_path),
                    list(robot.action_features),
                )
                robot_features = arm_policy_features(robot_features, arm_names, self._policy_path)
                from services.net.lekiwi_arm_policy import arm_policy_observation_processor
                self.status.emit("모델 입력 준비 중… 박스 모델은 전면 영상에서 좌표를 생성합니다")
                robot_observation_processor = arm_policy_observation_processor(
                    self._policy_path, robot_observation_processor, device,
                )
                self.status.emit("팔 전용 모델: 팔 6개 제어 · 바퀴 정지 고정")
                log_app("LEKIWI_INFER_ARM_ONLY", str(list(arm_names)))

            if policy_cfg.type in ("act_bbox", "act_spatial_bbox"):
                from services.net.yolo_bbox_runtime import prepare_bbox_input
                robot_features, robot_observation_processor = prepare_bbox_input(
                    self._policy_path, policy_cfg, robot_features,
                    robot_observation_processor, device,
                )
                self.status.emit("상자·팔레트 YOLO 입력 준비 완료 · 팔 제어 / 바퀴 정지")

            policy.reset()
            preprocessor.reset()
            postprocessor.reset()
            if self._stop_event.is_set():
                return
            self.started.emit()
            if pallet_motion is not None:
                self.box_inference_ready.emit()

            # 4) 부모의 추론 루프를 그대로 쓴다.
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
                robot_type=robot.name,          # "lekiwi_client"
            )

            if pallet_motion is not None and self._box_placement_confirmed and not self._abort_event.is_set():
                if not self._return_completed:
                    raise RuntimeError('복귀를 확인하지 못해 팔레트 재생을 시작하지 않았습니다.')
                from services.net.gated_pallet_demo import replay_after_return, wait_for_final_pose
                if wait_for_final_pose(robot, self._start_pose, self._abort_event, self._emit_observation):
                    final_pose_verified = replay_after_return(
                        robot, pallet_motion, self._abort_event,
                        self.status.emit, self._emit_observation,
                    )

        except Exception as exc:
            log_app("LEKIWI_INFER_ERROR", f"{type(exc).__name__}: {exc}")
            logger.exception("lekiwi 추론 워커 오류")
            self.error.emit(self._friendly(exc))
        finally:
            if robot is not None:
                try:
                    robot.disconnect()
                    client_disconnected = True
                except Exception:
                    logger.debug("lekiwi 클라이언트 disconnect 실패", exc_info=True)
                    if final_pose_verified:
                        self.error.emit('팔레트 재생 후 추론 연결 종료를 확인하지 못했습니다.')
            log_app("LEKIWI_INFER_DISCONNECTED", "")
            if final_pose_verified and client_disconnected and not self._abort_event.is_set():
                self.pallet_handoff_candidate.emit({
                    'phase': 'pallet_lift_observed',
                    'robot_id': self._pi_robot_id,
                    'pose_verified': True,
                    'local_client_disconnected': True,
                })
            self.stopped.emit()

    # ── 내부 ────────────────────────────────────────────────────
    def _check_units(self) -> str:
        """로봇이 도(°)로 관측을 보내는지 확인. 문제가 있으면 사용자용 문구를 반환.

        텔레옵·수집과 **같은 세션 캐시**를 쓴다 — 이미 연결한 적이 있으면 SSH 왕복이 없다.
        """
        from services.net.lekiwi_teleop_worker import UNITS_UNKNOWN_MSG, probe_units

        if self._ssh_target is None:
            return ""                                   # 테스트 등 — 확인 생략

        use_degrees, _calibration = probe_units(
            self._remote_ip, self._pi_robot_id, self._ssh_read, protocol=self._protocol,
        )
        log_app("LEKIWI_INFER_UNITS", f"use_degrees={use_degrees}")
        if use_degrees is None:
            return UNITS_UNKNOWN_MSG
        if not use_degrees:
            return (
                "이 로봇의 lerobot 이 관절값을 **정규화값**으로 다룹니다 (구버전).\n"
                "정책은 도(°) 로 학습됐으므로 관측이 통째로 다르게 해석됩니다 — "
                "로봇이 엉뚱하게 움직입니다.\n\n"
                "로봇에서 lerobot 을 올린 뒤 다시 시도해 주세요:\n"
                "    pip install 'lerobot[lekiwi]==0.6.0'"
            )
        return ""

    def _ssh_read(self, script: str, args=()) -> str:
        """Pi 에서 읽기 전용 스크립트를 돌려 stdout 을 돌려준다. 실패하면 빈 문자열."""
        import subprocess

        from services.net import ssh_service

        try:
            done = subprocess.run(
                ssh_service.run_argv(self._ssh_target, script, list(args)),
                capture_output=True, text=True, timeout=25.0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log_app("LEKIWI_INFER_SSH_ERR", f"{type(exc).__name__}: {exc}")
            return ""
        if done.returncode != 0:
            log_app("LEKIWI_INFER_SSH_ERR", (done.stdout or done.stderr or "").strip()[:200])
            return ""
        return done.stdout or ""

    def _await_cameras(self, robot) -> dict[str, tuple]:
        """첫 관측을 받아 카메라 이름을 확인하고 shape 을 잰다.

        ⚠️ 이름이 하나라도 없으면 여기서 **명확히 실패**시킨다. 그대로 두면
        `build_dataset_frame` 이 추론 **첫 스텝에서** `KeyError` 를 낸다 — 그때는
        정책 로딩까지 끝난 뒤라 사용자가 원인을 못 찾는다.

        shape 은 feature 로 쓰지 않는다 (추론에는 shape 검증이 없다). 화면 표시와
        정책 해상도 비교 경고에만 쓴다.
        """
        deadline = time.monotonic() + _FIRST_OBS_TIMEOUT_S
        shapes: dict[str, tuple] = {}
        while time.monotonic() < deadline and not self._stop_event.is_set():
            observation = robot.get_observation() or {}
            shapes = {
                name: tuple(observation[name].shape)
                for name in self._camera_names
                if self._is_camera_frame(observation.get(name))
            }
            if len(shapes) == len(self._camera_names):
                log_app("LEKIWI_INFER_CAMERAS", str(shapes))
                return shapes
            time.sleep(0.1)

        if self._stop_event.is_set():
            raise RuntimeError("추론이 시작 전에 취소되었습니다.")
        missing = [n for n in self._camera_names if n not in shapes]
        raise RuntimeError(
            "로봇에서 카메라 영상을 받지 못했습니다: " + ", ".join(missing) + "\n\n"
            "• 로봇 호스트가 실행 중인지 확인하세요\n"
            "• 호스트의 카메라 이름이 앱이 기대하는 이름"
            f"({', '.join(self._camera_names)})과 같은지 확인하세요\n\n"
            "(이름이 어긋나면 lerobot 이 그 영상을 조용히 버려 추론이 곧바로 실패합니다.)"
        )

    def _warn_camera_shapes(self) -> None:
        """정책이 학습한 해상도와 실제 영상이 다르면 **알리기만** 한다.

        ⚠️ 막지 않는다 — 추론 경로에는 shape 검증이 없고(데이터 수집과 다르다) 정책이
        내부에서 리사이즈할 수도 있다. 다만 결과가 나빠질 수 있으니 로그로 남긴다.
        화면 선택 시점에는 실제 프레임을 아직 못 봐서 여기서만 알 수 있다.
        """
        from services.policy_compat import check_camera_shapes, read_policy_spec

        for msg in check_camera_shapes(
            read_policy_spec(self._policy_path), self.measured_camera_shapes
        ):
            log_app("LEKIWI_INFER_SHAPE_WARN", msg)
            self.status.emit(f"⚠ {msg}")

    @staticmethod
    def _friendly(exc: Exception) -> str:
        """호스트 미기동이 압도적으로 흔하다 — 텔레옵과 같은 안내를 쓴다."""
        from services.net.lekiwi_teleop_worker import friendly_error

        return friendly_error(exc)

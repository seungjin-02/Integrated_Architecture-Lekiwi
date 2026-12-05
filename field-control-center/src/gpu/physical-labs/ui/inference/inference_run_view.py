"""추론 탭 > 추론 실행 화면 (InferenceRunView).

모델 선택 후 옵션 설정 + InferenceWorker(QThread) in-process 실행 +
텔레옵 탭과 동일한 우측 패널(Follower 3D + 카메라 그리드 + 상태/로그) 구성.

레이아웃:
    QHBoxLayout
    ├─ Left (40%): 설정 폼 (← 뒤로 / 모델·지시문·FPS / 로봇 정보 / 명령 미리보기 / 실행)
    └─ Right (60%): 텔레옵 스타일 모니터링 패널
       └─ QSplitter(Vertical)
          ├─ QSplitter(Horizontal)  [Follower 3D | 카메라 그리드]
          └─ 상태바 + 로그

시그널:
    back()              — 모델 선택 화면으로 복귀
    inference_started() — 워커 루프 진입
    inference_stopped() — 워커 종료
"""
from __future__ import annotations

import logging
import math
import os
import re
import time
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from config import robot_config, robot_kinds
from services.lerobot_preload import ensure_lerobot_datasets
from services.inference_worker import InferenceWorker
from services.robot_urdf import robot_urdf_auto_fit, robot_urdf_path, robot_view_layout
from services.scenario_logger import log_app
from services.so_arm_lerobot import ensure_registered, follower_classes, is_so102
from ui.camera_tile import CameraTile
from ui.lekiwi_host_banner import LekiwiHostBanner
from ui.robot_3d_view import Robot3DView
from ui.theme import (
    ACCENT,
    ACCENT_DEEP,
    ACCENT_SOFT,
    CANVAS,
    DANGER,
    INK,
    INK_2,
    INK_3,
    INK_4,
    LINE_SOFT,
    FONT_MONO,
)

logger = logging.getLogger(__name__)

_VLA_TYPES = frozenset({"smolvla", "xvla", "groot"})

# Robot3DView 페이로드 키 (관절 이름 → 모터 ID) 의 SO-101(LeKiwi 팔 포함) 기준표.
# 화면은 기종별 표 `RobotKindSpec.joint_motor_ids("follower")` 를 쓴다 (`_on_motor_positions`) —
# SO-102 는 5 wrist_yaw · 6 wrist_roll · 7 gripper 라 이 표로 풀면 ID 가 어긋난다.
_MOTOR_NAME_TO_ID: dict[str, int] = robot_kinds.get_spec("so101").joint_motor_ids("follower")

# 명령 미리보기 맨 위에 붙는 안내 — 앱 안에서 실행할 때는 앱이 SO-102 클래스를 등록하므로 필요 없다.
_SO102_CLI_NOTE = (
    "# SO-102 는 lerobot 기본에 없는 기종입니다. 터미널에서 이 명령을 쓰려면\n"
    "# SO-102 확장(dual_a-ba_edu 의 solution/)을 lerobot 에 덮어써야 합니다.\n"
)


STYLESHEET = f"""
QWidget#inferenceRunView {{
    background: {CANVAS};
}}
QFrame#formPanel {{
    background: {CANVAS};
    border: 1px solid {LINE_SOFT};
    border-radius: 10px;
}}
QFrame#monitorPanel {{
    background: {CANVAS};
    border: 1px solid {LINE_SOFT};
    border-radius: 10px;
}}
QPushButton#backBtn {{
    background: transparent;
    border: 1px solid {LINE_SOFT};
    border-radius: 6px;
    color: {INK_3};
    font-size: 13px;
    padding: 6px 14px;
}}
QPushButton#backBtn:hover {{
    border-color: {ACCENT};
    color: {ACCENT};
    background: {ACCENT_SOFT};
}}
QPushButton#startBtn {{
    background: {ACCENT};
    border: none;
    border-radius: 8px;
    color: white;
    font-size: 14px;
    font-weight: 700;
    padding: 10px 24px;
}}
QPushButton#startBtn:hover {{
    background: {ACCENT_DEEP};
}}
QPushButton#startBtn:disabled {{
    background: {INK_4};
}}
QPushButton#stopBtn {{
    background: transparent;
    border: 2px solid {DANGER};
    border-radius: 8px;
    color: {DANGER};
    font-size: 14px;
    font-weight: 700;
    padding: 10px 24px;
}}
QPushButton#stopBtn:hover {{
    background: #FDE8E8;
}}
QPushButton#stopBtn:disabled {{
    border-color: {INK_4};
    color: {INK_4};
}}
QLabel#fieldLabel {{
    font-size: 13px;
    font-weight: 600;
    color: {INK_2};
}}
QLabel#statusLabel {{
    font-size: 14px;
    font-weight: 700;
}}
"""


class InferenceRunView(QWidget):
    """추론 옵션 설정 + in-process 워커 실행 + 모니터링 표시."""

    back = pyqtSignal()
    inference_started = pyqtSignal()
    inference_stopped = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inferenceRunView")
        self.setStyleSheet(STYLESHEET)

        self._model_path: str = ""
        self._policy_type: str = ""
        self._robot_key: str = ""
        self._robot_cfg: dict = {}
        self._pre_start_hook: Optional[Callable] = None
        self._worker: Optional[InferenceWorker] = None
        self._camera_tiles: dict[str, CameraTile] = {}
        self._start_time: float = 0.0

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed)

        self._build_ui()

    # ── UI 빌드 ─────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(20)

        root.addWidget(self._build_left_form(), 4)
        root.addWidget(self._build_right_monitor(), 6)

    def _build_left_form(self) -> QWidget:
        left_panel = QFrame()
        left_panel.setObjectName("formPanel")
        left = QVBoxLayout(left_panel)
        left.setContentsMargins(20, 20, 20, 20)
        left.setSpacing(12)

        # 뒤로
        header_row = QHBoxLayout()
        back_btn = QPushButton("← 뒤로")
        back_btn.setObjectName("backBtn")
        back_btn.setFixedWidth(80)
        back_btn.clicked.connect(self._on_back_clicked)
        header_row.addWidget(back_btn)
        header_row.addStretch(1)
        left.addLayout(header_row)

        # 호스트 배너 — 텔레옵·수집과 **같은 위젯**. 원격 기종이 아니면 스스로 숨는다.
        # 추론도 카메라가 ZMQ 관측에 실려 오므로 호스트가 떠 있어야 한다.
        self._host_banner = LekiwiHostBanner(
            self,
            off_reason=(
                "추론은 카메라 영상이 이 호스트를 거쳐 들어옵니다. "
                "(캘리브레이션·엔드이펙터를 쓰면 자동으로 내려갑니다.)"
            ),
        )
        self._host_banner.state_changed.connect(self._update_start_tooltip)
        left.addWidget(self._host_banner)

        # 선택된 모델
        self._model_lbl = QLabel("")
        self._model_lbl.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {INK};"
        )
        self._model_lbl.setWordWrap(True)
        left.addWidget(self._model_lbl)

        self._type_lbl = QLabel("")
        self._type_lbl.setStyleSheet(f"font-size: 12px; color: {ACCENT};")
        left.addWidget(self._type_lbl)

        left.addSpacing(4)

        # 지시문
        instr_label = QLabel("지시문 (Instruction)")
        instr_label.setObjectName("fieldLabel")
        left.addWidget(instr_label)

        self._instruction_edit = QTextEdit()
        self._instruction_edit.setPlaceholderText(
            "예: Pick up the red pen and place it in the pencil case"
        )
        self._instruction_edit.setMaximumHeight(72)
        self._instruction_edit.textChanged.connect(self._on_instruction_changed)
        left.addWidget(self._instruction_edit)

        self._instr_hint = QLabel("")
        self._instr_hint.setStyleSheet(f"font-size: 11px; color: {INK_4};")
        left.addWidget(self._instr_hint)

        # FPS
        fps_row = QHBoxLayout()
        fps_label = QLabel("FPS")
        fps_label.setObjectName("fieldLabel")
        fps_row.addWidget(fps_label)
        fps_row.addStretch(1)
        self._fps_spin = QSpinBox()
        self._fps_spin.setRange(5, 120)
        self._fps_spin.setValue(25)
        self._fps_spin.setFixedWidth(80)
        self._fps_spin.valueChanged.connect(self._update_preview)
        fps_row.addWidget(self._fps_spin)
        left.addLayout(fps_row)

        # 로봇 정보
        left.addSpacing(4)
        robot_label = QLabel("로봇 정보")
        robot_label.setObjectName("fieldLabel")
        left.addWidget(robot_label)

        self._robot_info_lbl = QLabel("로봇이 선택되지 않았습니다.")
        self._robot_info_lbl.setStyleSheet(f"font-size: 12px; color: {INK_3};")
        self._robot_info_lbl.setWordWrap(True)
        left.addWidget(self._robot_info_lbl)

        # 명령 미리보기
        left.addSpacing(4)
        preview_label = QLabel("명령 미리보기")
        preview_label.setObjectName("fieldLabel")
        left.addWidget(preview_label)

        self._preview_edit = QPlainTextEdit()
        self._preview_edit.setReadOnly(True)
        self._preview_edit.setMinimumHeight(220)
        self._preview_edit.setStyleSheet(
            f"font-family: {FONT_MONO}; font-size: 11px; "
            f"color: {INK_3}; background: #F5F0FA; border: 1px solid {LINE_SOFT}; "
            "border-radius: 6px; padding: 8px;"
        )
        left.addWidget(self._preview_edit)

        # 버튼
        # 정지 시 시작 자세 복귀 — 수업에서는 다음 사람이 바로 시작할 수 있어야 한다.
        # ⚠️ 이것도 자율 동작이라 끌 수 있어야 한다 (위험을 느껴 정지를 누른 경우).
        self._return_chk = QCheckBox("정지하면 시작 자세로 복귀")
        self._return_chk.setChecked(True)
        self._return_chk.setToolTip(
            "추론을 정지할 때 팔을 추론 시작 시점의 자세로 천천히 되돌립니다.\n"
            "복귀 중에 [정지] 를 다시 누르면 즉시 멈춥니다."
        )
        self._return_chk.setStyleSheet(f"font-size: 12px; color: {INK_3};")
        left.addWidget(self._return_chk)
        self._pallet_demo_chk = QCheckBox("gated / spatial 종료·복귀 후 팔레트 들기 자동 재생")
        self._pallet_demo_chk.setToolTip("pick_pallette2_2를 1배속으로 재생합니다. 복귀·재생 중 정지를 다시 누르면 중단합니다.")
        self._pallet_demo_chk.setChecked(False)
        left.addWidget(self._pallet_demo_chk)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        self._start_btn = QPushButton("▶  추론하기")
        self._start_btn.setObjectName("startBtn")
        self._start_btn.clicked.connect(self._on_start_clicked)
        btn_row.addWidget(self._start_btn)

        self._stop_btn = QPushButton("■  정지")
        self._stop_btn.setObjectName("stopBtn")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        btn_row.addWidget(self._stop_btn)
        left.addLayout(btn_row)

        self._box_complete_btn = QPushButton("상자 놓기 확인 · 팔레트 들기")
        self._box_complete_btn.setToolTip("상자가 팔레트에 놓였음을 직접 확인한 뒤 누르세요.")
        self._box_complete_btn.clicked.connect(self._on_box_placement_confirmed)
        self._box_complete_btn.hide()
        left.addWidget(self._box_complete_btn)

        left.addStretch(1)
        return left_panel

    def _build_right_monitor(self) -> QWidget:
        right_panel = QFrame()
        right_panel.setObjectName("monitorPanel")
        outer = QVBoxLayout(right_panel)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)

        # 상단: 3D 뷰 + 카메라 그리드 (수평 split)
        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.setHandleWidth(6)
        body.setStyleSheet(
            f"QSplitter::handle:horizontal {{ background: {ACCENT}; border-radius: 3px; }}"
            f"QSplitter::handle:horizontal:hover {{ background: {ACCENT_DEEP}; }}"
        )

        # 3D 뷰
        view_wrap = QFrame()
        view_col = QVBoxLayout(view_wrap)
        view_col.setContentsMargins(0, 0, 0, 0)
        view_col.setSpacing(6)
        view_title = QLabel("Follower 3D 뷰")
        view_title.setStyleSheet(f"color: {INK}; font-weight: 600;")
        view_title.setFixedHeight(24)
        view_col.addWidget(view_title)
        self._view_3d = Robot3DView()
        self._view_3d.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding,
        )
        view_col.addWidget(self._view_3d, 1)
        body.addWidget(view_wrap)

        # 카메라 그리드
        cam_wrap = QFrame()
        cam_col = QVBoxLayout(cam_wrap)
        cam_col.setContentsMargins(0, 0, 0, 0)
        cam_col.setSpacing(6)
        cam_title = QLabel("카메라 뷰")
        cam_title.setStyleSheet(f"color: {INK}; font-weight: 600;")
        cam_title.setFixedHeight(24)
        cam_col.addWidget(cam_title)
        self._cam_grid_wrap = QFrame()
        self._cam_grid_wrap.setStyleSheet(
            f"QFrame {{ background: {ACCENT_SOFT}; border: 1px solid {LINE_SOFT}; "
            f"border-radius: 6px; }}"
        )
        self._cam_grid = QGridLayout(self._cam_grid_wrap)
        self._cam_grid.setContentsMargins(8, 8, 8, 8)
        self._cam_grid.setSpacing(8)
        cam_col.addWidget(self._cam_grid_wrap, 1)
        self._cam_empty_lbl = QLabel(
            "등록된 카메라가 없습니다.\n"
            "로봇 설정에서 카메라를 추가하면 여기 영상이 뜹니다."
        )
        self._cam_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_empty_lbl.setStyleSheet(f"color: {INK_3};")
        self._cam_empty_lbl.setWordWrap(True)
        cam_col.addWidget(self._cam_empty_lbl)
        body.addWidget(cam_wrap)

        body.setStretchFactor(0, 3)
        body.setStretchFactor(1, 2)

        # 하단: 상태바 + 로그
        bottom = QFrame()
        bottom_col = QVBoxLayout(bottom)
        bottom_col.setContentsMargins(0, 0, 0, 0)
        bottom_col.setSpacing(6)

        status_row = QHBoxLayout()
        self._status_lbl = QLabel("대기 중")
        self._status_lbl.setObjectName("statusLabel")
        self._status_lbl.setStyleSheet(
            f"color: {INK_3}; font-size: 14px; font-weight: 700;"
        )
        status_row.addWidget(self._status_lbl)
        self._tick_lbl = QLabel("")
        self._tick_lbl.setStyleSheet(f"color: {INK_3};")
        status_row.addWidget(self._tick_lbl)
        status_row.addStretch(1)
        self._elapsed_lbl = QLabel("")
        self._elapsed_lbl.setStyleSheet(f"font-size: 12px; color: {INK_4};")
        status_row.addWidget(self._elapsed_lbl)
        bottom_col.addLayout(status_row)

        self._log_edit = QPlainTextEdit()
        self._log_edit.setReadOnly(True)
        self._log_edit.setMinimumHeight(120)
        self._log_edit.setStyleSheet(
            f"font-family: {FONT_MONO}; font-size: 11px; "
            f"color: {INK_2}; background: #FAFAFA; "
            f"border: 1px solid {LINE_SOFT}; border-radius: 6px; padding: 8px;"
        )
        bottom_col.addWidget(self._log_edit, 1)

        outer_split = QSplitter(Qt.Orientation.Vertical)
        outer_split.setChildrenCollapsible(False)
        outer_split.setHandleWidth(6)
        outer_split.setStyleSheet(
            f"QSplitter::handle:vertical {{ background: {ACCENT}; border-radius: 3px; }}"
            f"QSplitter::handle:vertical:hover {{ background: {ACCENT_DEEP}; }}"
        )
        outer_split.addWidget(body)
        outer_split.addWidget(bottom)
        outer_split.setStretchFactor(0, 3)
        outer_split.setStretchFactor(1, 1)
        outer.addWidget(outer_split, 1)

        return right_panel

    # ── 공개 API ──
    def load_model(self, model_path: str, policy_type: str) -> None:
        """모델 선택 후 호출 — 폼에 모델 정보 채움."""
        self._model_path = model_path
        self._policy_type = policy_type

        self._model_lbl.setText(model_path)
        self._type_lbl.setText(f"정책: {policy_type.upper()}")

        if policy_type in _VLA_TYPES:
            self._instr_hint.setText("이 모델은 지시문이 필요합니다.")
        elif policy_type == "auto":
            self._instr_hint.setText(
                "모델 타입을 자동 감지합니다. 지시문을 입력하면 VLA 모델에 전달됩니다."
            )
        else:
            self._instr_hint.setText("ACT 모델은 지시문 없이도 동작합니다. (선택사항)")

        self._log_edit.clear()
        self._update_preview()
        self._update_start_tooltip()

    def set_robot_config(self, robot_key: str) -> None:
        """활성 로봇 변경 시 호출. 워커가 돌고 있으면 먼저 안전 종료."""
        if self._worker is not None and self._worker.isRunning():
            self._stop_worker()

        self._robot_key = robot_key
        self._robot_cfg = robot_config.get(robot_key) or {}

        if not self._robot_cfg:
            self._robot_info_lbl.setText("로봇이 선택되지 않았습니다.")
        else:
            robot_type = self._robot_type()
            robot_id = self._robot_cfg.get("robot_id", "follower")
            port = self._resolve_robot_port()
            cams = self._robot_cfg.get("cameras", [])
            cam_names = ", ".join(c.get("name", "") for c in cams) or "없음"
            self._robot_info_lbl.setText(
                f"type: {robot_type}\n"
                f"id: {robot_id}\n"
                f"port: {port}\n"
                f"cameras: {cam_names}"
            )

        self._host_banner.set_robot(robot_key, self._robot_cfg, self._spec())
        # 3D 뷰는 팔로워(로봇 본체) 를 그린다 — LeKiwi 면 옴니 베이스까지 포함.
        # 관절 매핑 표(`joint_layout`)는 URDF 와 **같이** 넘긴다 — SO-102 URDF 는 관절 이름이
        # 달라 기본(so101) 표로는 3D 가 전혀 안 움직인다.
        kind = self._spec().key
        self._view_3d.set_urdf_path(
            robot_urdf_path(kind),
            auto_fit=robot_urdf_auto_fit(kind),
            joint_layout=robot_view_layout(kind),
        )
        self._apply_fps_cap()
        self._refresh_camera_tiles()
        self._update_preview()

    def _apply_fps_cap(self) -> None:
        """원격 기종은 **호스트 루프 주파수**가 상한이다 (`max_loop_freq_hz` = 30).

        더 높게 잡으면 `LeKiwiClient.get_observation()` 이 직전 관측을 그대로 돌려주므로
        예외 없이 **같은 관측으로 반복 추론**하게 된다 — Hz 숫자만 높고 실제 제어는
        안 빨라진다.
        """
        from services.net.lekiwi_record_worker import MAX_FPS

        cap = MAX_FPS if self._is_remote_follower() else 120
        self._fps_spin.setMaximum(cap)
        if self._fps_spin.value() > cap:
            self._fps_spin.setValue(cap)

    def set_pre_start_hook(self, hook: Callable | None) -> None:
        self._pre_start_hook = hook

    def has_active_session(self) -> bool:
        """추론 워커가 실행 중이면 True (탭 이동 시 중지 확인용)."""
        return self._worker is not None and self._worker.isRunning()

    def stop_process(self) -> None:
        """외부에서 워커 종료 요청 (포트 충돌 방지 등)."""
        self._stop_worker()

    # ── 카메라 타일 ─────────────────────────────────────────────
    def _spec(self):
        """현재 로봇의 기종 스펙."""
        return robot_kinds.get_spec((self._robot_cfg or {}).get("kind"))

    def _is_remote_follower(self) -> bool:
        """팔로워가 원격(Pi)인 기종인가. kind 하드코딩 금지 (.agent/ROBOT_SETTINGS.md §12)."""
        slot = self._spec().arm("follower")
        return bool(slot is not None and not slot.is_local)

    def _camera_names(self) -> list[str]:
        """이 로봇에서 실제로 올 카메라 이름 — 타일 이름이자 정책 비교 기준."""
        if self._is_remote_follower():
            return list(self._spec().camera.fixed_names)
        return [
            (c.get("name") or "").strip()
            for c in (self._robot_cfg.get("cameras") or [])
            if (c.get("name") or "").strip() and (c.get("device") or "").strip()
        ]

    def _refresh_camera_tiles(self) -> None:
        """robot_config 의 cameras 목록에 맞춰 타일을 재생성.

        원격 기종은 카메라가 **Pi 에 있고 영상이 ZMQ 관측에 실려 온다** — 로컬 장치
        경로가 없어서 `cfg["cameras"]` 를 보면 타일이 하나도 안 뜬다.
        """
        self._camera_tiles = {}
        while self._cam_grid.count():
            item = self._cam_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        if self._is_remote_follower():
            valid = [{"name": n} for n in self._spec().camera.fixed_names]
        else:
            cameras = list(self._robot_cfg.get("cameras") or [])
            valid = [
                c for c in cameras
                if (c.get("name") or "").strip() and (c.get("device") or "").strip()
            ]
        if not valid:
            self._cam_grid_wrap.setVisible(False)
            self._cam_empty_lbl.setVisible(True)
            return

        self._cam_grid_wrap.setVisible(True)
        self._cam_empty_lbl.setVisible(False)
        for idx, cam in enumerate(valid):
            name = cam["name"].strip()
            tile = CameraTile(name)
            self._camera_tiles[name] = tile
            self._cam_grid.addWidget(tile, idx, 0)

    def _clear_camera_tiles(self) -> None:
        for tile in self._camera_tiles.values():
            tile.clear()

    # ── CLI 미리보기 (정보 전달용) ──────────────────────────────
    def _build_args(self) -> list[str]:
        """`lerobot-inference` CLI 등가 인자 리스트(미리보기용)."""
        cfg = self._robot_cfg
        args: list[str] = []

        args.append(f"--robot.type={self._robot_type()}")

        port = self._resolve_robot_port()
        args.append(f"--robot.port={port}")

        robot_id = cfg.get("robot_id", "follower")
        args.append(f"--robot.id={robot_id}")

        cameras = cfg.get("cameras", [])
        if cameras:
            cam_parts = []
            for cam in cameras:
                cam_name = cam.get("name", "cam")
                device = cam.get("device", "0")
                idx = self._extract_video_index(device)
                w = cam.get("width", 640)
                h = cam.get("height", 480)
                fps = cam.get("fps", 25)
                cam_parts.append(
                    f"{cam_name}: {{type: opencv, index_or_path: {idx}, "
                    f"width: {w}, height: {h}, fps: {fps}}}"
                )
            cameras_str = "{" + ", ".join(cam_parts) + "}"
            args.append(f"--robot.cameras={cameras_str}")

        args.append(f"--policy.path={self._model_path}")

        instruction = self._instruction_edit.toPlainText().strip()
        if instruction:
            args.append(f"--instruction={instruction}")

        args.append(f"--fps={self._fps_spin.value()}")
        return args

    def _robot_type(self) -> str:
        """lerobot 이 실제로 등록한 `--robot.type` 문자열.

        예전에는 `f"{kind}_follower"` 로 합성했는데, 그러면 lekiwi 에서
        **존재하지 않는** `lekiwi_follower` 가 나온다 (실제 이름은 `lekiwi_client`).
        기종별 정답은 `config/robot_kinds.py` 가 갖고 있다.
        """
        kind = (self._robot_cfg or {}).get("kind", "")
        return robot_kinds.get_spec(kind).lerobot_robot_type

    def _resolve_robot_port(self) -> str:
        """robots.json 의 follower_arm.port 를 udev 심볼릭 링크로 우선 해석."""
        follower = self._robot_cfg.get("follower_arm", {}) if self._robot_cfg else {}
        port = follower.get("port", "")
        name = follower.get("name", "")
        if name:
            symlink = f"/dev/{name}"
            if os.path.exists(symlink):
                return symlink
        return port

    @staticmethod
    def _extract_video_index(device: str) -> str:
        m = re.search(r"/dev/video(\d+)", device)
        if m:
            return m.group(1)
        return device

    def _update_preview(self) -> None:
        if not self._model_path:
            self._preview_edit.setPlainText("")
            return
        args = self._build_args()
        rendered = [self._render_arg_for_preview(a) for a in args]
        preview = "lerobot-inference \\\n  " + " \\\n  ".join(rendered)
        if is_so102(self._robot_type()):
            preview = _SO102_CLI_NOTE + preview
        self._preview_edit.setPlainText(preview)

    @staticmethod
    def _render_arg_for_preview(arg: str) -> str:
        """`--robot.cameras={...}` 같은 dict 인자를 가독성 좋게 줄바꿈."""
        if not arg.startswith("--robot.cameras="):
            return arg
        prefix, _, body = arg.partition("=")
        if not (body.startswith("{") and body.endswith("}")):
            return arg
        inner = body[1:-1].strip()
        if not inner:
            return arg
        items: list[str] = []
        depth = 0
        buf: list[str] = []
        for ch in inner:
            if ch == "{":
                depth += 1
                buf.append(ch)
            elif ch == "}":
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        if buf:
            items.append("".join(buf).strip())
        if len(items) <= 1:
            return arg
        joined = ",\n      ".join(items)
        return f"{prefix}={{\n      {joined}\n  }}"

    def _update_start_tooltip(self) -> None:
        is_vla = self._policy_type in _VLA_TYPES
        instruction_empty = not self._instruction_edit.toPlainText().strip()
        if is_vla and instruction_empty:
            self._start_btn.setToolTip("VLA 모델은 지시문이 필요합니다.")
        else:
            self._start_btn.setToolTip("")

    def _on_instruction_changed(self) -> None:
        self._update_preview()
        self._update_start_tooltip()

    # ── 실행 제어 ───────────────────────────────────────────────
    def _on_start_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return

        # 1) 모델 경로
        if not self._model_path:
            QMessageBox.warning(self, "오류", "모델 경로를 선택하세요.")
            return
        path = self._model_path
        if "/" in path or "\\" in path:
            if not os.path.exists(path):
                # 슬래시가 있어도 Hub repo_id 일 수 있음 — 패턴 검증으로 fallback
                if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", path):
                    QMessageBox.warning(
                        self, "오류",
                        f"로컬 모델 경로를 찾을 수 없습니다:\n{path}",
                    )
                    return
        else:
            QMessageBox.warning(
                self, "오류",
                "모델 경로 형식이 올바르지 않습니다. "
                "'user/repo' 형식의 Hub 경로 또는 로컬 폴더를 선택하세요.",
            )
            return

        # 2) 로봇 설정
        if not self._robot_cfg:
            QMessageBox.warning(
                self, "오류",
                "로봇 설정 탭에서 로봇을 먼저 등록하세요.",
            )
            return

        # 2-1) 로봇이 준비됐는가 (기종별로 요구가 다르다)
        blocked = self._robot_blocking_reason()
        if blocked:
            QMessageBox.warning(self, "로봇 준비 안 됨", blocked)
            log_app("INFERENCE_ROBOT_BLOCKED", blocked.replace("\n", " ")[:120])
            return

        # 2-2) ⚠️ 정책이 **이 로봇에서 돌아가는가** — 로딩 전에 막는다.
        # 정책 로딩은 수십 초라, 그 뒤에 실패하면 사용자가 원인을 못 찾는다.
        if not self._check_policy_compatibility():
            return

        # 3) lerobot 가용성 (in-process 임포트 가능 여부)
        try:
            from lerobot.robots.so_follower import SO101Follower  # noqa: F401
            from lerobot.policies.factory import get_policy_class  # noqa: F401
            if self._policy_type in ("act_spatial_v1", "act_bbox", "act_spatial_bbox"):
                from services.net.spatial_policy_loader import load_policy_config, policy_class
                load_policy_config(self._model_path)
                policy_class(self._policy_type)  # 메인 스레드에서 C 확장 선임포트
            # SO-102 lerobot 클래스는 앱이 정의한다 — 워커가 아니라 메인 스레드에서 미리.
            # SO-101·LeKiwi 는 건드리지 않는다 (SO-102 정의 문제가 번지지 않도록).
            if is_so102(self._robot_type()):
                ensure_registered()
        except ImportError:
            from ui.pack_gate import missing_library_message

            QMessageBox.warning(self, "lerobot 미설치", missing_library_message("inference"))
            return
        except Exception as exc:  # noqa: BLE001 — 슬롯 밖으로 새면 PyQt 가 앱을 abort 시킨다
            log_app("INFERENCE_ARM_CLASSES_ERR", f"{type(exc).__name__}: {exc}")
            QMessageBox.critical(
                self, "추론",
                f"로봇 클래스를 준비하지 못했습니다:\n{type(exc).__name__}: {exc}",
            )
            return

        # 4) VLA / auto — 지시문 비어 있을 때 confirm
        instruction = self._instruction_edit.toPlainText().strip()
        if self._policy_type in _VLA_TYPES or self._policy_type == "auto":
            if not instruction:
                reply = QMessageBox.question(
                    self, "지시문 없음",
                    "선택한 모델이 VLA 계열일 수 있습니다. "
                    "지시문 없이 계속 진행하시겠습니까?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if reply == QMessageBox.StandardButton.No:
                    return

        # 5) ⚠️ 자율 동작 경고 — 이 탭은 **사람이 루프 안에 없는 유일한 모드**다.
        if not self._confirm_autonomous_start():
            return

        # pre-start hook (포트 해제)
        if self._pre_start_hook:
            try:
                self._pre_start_hook()
            except Exception as exc:
                log_app(
                    "INFERENCE_PRE_START_HOOK_ERR",
                    f"{type(exc).__name__}: {exc}",
                )

        self._start_worker()

    # ── 시작 전 게이트 ──────────────────────────────────────────
    def _robot_blocking_reason(self) -> str:
        """지금 추론을 시작할 수 없는 이유. 없으면 빈 문자열.

        기종에 따라 요구가 다르다:

        | | SO-101 | LeKiwi |
        |---|---|---|
        | 포트 | follower 포트 필요 | **없다** (버스가 Pi 에 있다) |
        | 추가 | — | 로봇 IP + **호스트 실행 중** |

        추론은 리더암을 쓰지 않으므로 **양쪽 다 leader 포트를 요구하지 않는다.**
        """
        if self._is_remote_follower():
            return self._host_banner.blocking_reason()
        if not self._resolve_robot_port():
            return (
                "로봇 설정 탭에서 follower 포트를 먼저 저장하세요.\n\n"
                "설정 → 로봇 설정 → follower 포트 입력 후 저장 버튼을 클릭하세요."
            )
        return ""

    def _check_policy_compatibility(self) -> bool:
        """정책이 이 로봇에서 돌아가는지 `config.json` 으로 판정한다.

        ⚠️ **로딩 전에** 본다. 액션 차원이나 카메라 이름이 어긋나면 추론 첫 스텝에서
        `IndexError`/`KeyError` 로 죽는데, 그때는 정책 로딩(수십 초)이 끝난 뒤라
        사용자가 원인을 못 찾는다.

        정보를 못 읽으면(Hub 모델 등) **막지 않는다** — 확실한 불일치만 차단한다.
        기종을 가리지 않는다 (SO-101 도 지금은 잘못 고르면 알 수 없는 오류로 죽는다).
        """
        from services.policy_compat import check_compatibility, read_policy_spec

        spec = read_policy_spec(self._model_path)
        if not spec.known:
            log_app("INFERENCE_COMPAT_UNKNOWN", self._model_path)
            return True

        action_names = self._robot_action_names()
        if self._is_remote_follower():
            from services.net.lekiwi_arm_policy import arm_policy_names, arm_policy_compat_spec

            try:
                arm_names = arm_policy_names(self._model_path, spec, action_names)
            except ValueError as exc:
                QMessageBox.warning(self, "팔 전용 모델 설정 오류", str(exc))
                return False
            if arm_names is not None:
                action_names = list(arm_names)
                spec = arm_policy_compat_spec(self._model_path, spec)
                self._log_edit.appendPlainText("[알림] 팔 전용 모델: 팔 6개 제어 · 바퀴 정지 고정")

        result = check_compatibility(
            spec,
            robot_action_names=action_names,
            robot_camera_names=self._camera_names(),
            robot_label=f"이 로봇({self._robot_type()})",
        )
        if result.blocked:
            log_app(
                "INFERENCE_COMPAT_BLOCKED",
                f"model={self._model_path} action_dim={spec.action_dim} "
                f"cams={sorted(spec.camera_names)}",
            )
            QMessageBox.warning(self, "정책과 로봇이 맞지 않습니다", result.reason)
            return False
        for msg in result.warnings:
            self._log_edit.appendPlainText(f"[알림] {msg}")
            log_app("INFERENCE_COMPAT_WARN", msg)
        return True

    def _robot_action_names(self) -> list[str]:
        """이 로봇의 액션 키 목록 — 정책 차원과 비교할 기준.

        **개수를 하드코딩하지 않는다** — lerobot 이 정한 값을 그대로 묻는다.
        로봇 인스턴스를 만들기만 하고 `connect()` 는 하지 않으므로 포트를 열지 않는다
        (실측 확인: 시리얼은 `connect()` 에서 열리고, ZMQ 소켓도 마찬가지).
        SO-101 은 6개, SO-102 는 7개 — 기종별 클래스(`follower_classes`)가 알려 준다.

        lerobot 이 없거나 기종을 몰라도 **죽지 않는다** — 빈 목록이면 호출부가
        비교를 건너뛴다 (정보가 없다고 막으면 안 되므로).
        """
        try:
            if self._is_remote_follower():
                from lerobot.robots.lekiwi import LeKiwiClient, LeKiwiClientConfig

                # 상태 목록은 `config.cameras` 와 무관한 고정 9개라 연결이 필요 없다.
                client = LeKiwiClient.__new__(LeKiwiClient)
                client.config = LeKiwiClientConfig(remote_ip="0.0.0.0")
                return list(client.action_features)

            # 워커와 **같은 입력**(`_robot_type()`)으로 클래스를 골라야 검사한 로봇과 실제로
            # 돌릴 로봇이 어긋나지 않는다.
            robot_cls, config_cls = follower_classes(self._robot_type())
            robot = robot_cls(config_cls(
                port=self._resolve_robot_port() or "",
                id=(self._robot_cfg or {}).get("robot_id") or "probe",
            ))
            return list(robot.action_features)
        except Exception:
            logger.debug("액션 이름 조회 실패 — 호환성 비교를 건너뛴다", exc_info=True)
            return []

    def _confirm_autonomous_start(self) -> bool:
        """⚠️ 추론은 **사람이 루프 안에 없는 유일한 모드**다.

        텔레옵·수집은 리더암을 놓으면 멈추고 재생은 녹화된 궤적만 따라간다.
        추론은 정책이 스스로 판단해 팔을 움직인다 — 시작 순간 팔이 정책이 예측한
        자세로 즉시 이동한다.
        """
        reply = QMessageBox.warning(
            self, "자율 동작 시작",
            "지금부터 <b>학습된 정책이 스스로 로봇 팔을 움직입니다.</b><br>"
            "리더암을 놓아도 멈추지 않습니다.<br><br>"
            "⚠️ <b>시작하는 순간 팔이 정책이 예측한 자세로 즉시 이동합니다.</b><br><br>"
            "• 로봇 주변에 사람·물건이 없는지 확인하세요<br>"
            "• 팔을 대략 작업 시작 자세에 두고 시작하세요<br>"
            "• 이상하면 즉시 [■ 정지] 를 누르세요<br><br>"
            "계속할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            log_app("INFERENCE_AUTONOMOUS_DECLINED", "")
            return False
        return True

    def _start_worker(self) -> None:
        if self._is_remote_follower():
            self._start_remote_worker()
            return

        cfg = self._robot_cfg
        robot_id = cfg.get("robot_id", "follower")
        port = self._resolve_robot_port()

        cameras: list[dict] = []
        for cam in cfg.get("cameras") or []:
            c = dict(cam)
            cam_name = (c.get("name") or "").strip()
            if cam_name:
                alias = f"/dev/{cam_name}"
                if os.path.exists(alias):
                    c["device"] = alias
            cameras.append(c)

        if not ensure_lerobot_datasets():   # 워커의 최초 lerobot 임포트 = 세그폴트 (CLAUDE.md)
            from ui.pack_gate import warn_lerobot_preload_failed

            warn_lerobot_preload_failed(self)
            return
        # SO-102 클래스의 최초 정의도 워커가 아니라 메인 스레드에서 (위 3단계에서 이미 했으면
        # 즉시 반환 — 거기서 실패했다면 여기까지 오지 않는다).
        if is_so102(self._robot_type()):
            ensure_registered()
        worker = InferenceWorker(
            robot_kind=self._robot_type(),
            robot_id=robot_id,
            robot_port=port,
            cameras=cameras,
            policy_path=self._model_path,
            instruction=self._instruction_edit.toPlainText().strip(),
            fps=self._fps_spin.value(),
            return_to_start=self._return_chk.isChecked(),
            parent=self,
        )
        self._wire_worker(worker)

        self._log_edit.clear()
        self._log_edit.appendPlainText("[시작] 추론 워커를 실행합니다…")
        self._log_edit.appendPlainText(
            f"[모델] {self._model_path}  |  fps={self._fps_spin.value()}"
        )
        if self._instruction_edit.toPlainText().strip():
            self._log_edit.appendPlainText(
                f"[지시문] {self._instruction_edit.toPlainText().strip()}"
            )

        self._set_state_starting()
        self._start_time = time.time()
        self._elapsed_timer.start()

        log_app(
            "INFERENCE_START",
            f"policy={self._model_path} fps={self._fps_spin.value()}",
        )
        self.inference_started.emit()
        worker.start()

    def _wire_worker(self, worker) -> None:
        """워커 시그널을 화면에 연결한다. 로컬·원격이 **같은 계약**이라 한 곳이면 된다."""
        worker.started.connect(self._on_worker_started)
        worker.motor_positions.connect(self._on_motor_positions)
        worker.camera_frame.connect(self._on_camera_frame)
        worker.tick_rate.connect(self._on_tick_rate)
        worker.status.connect(self._on_worker_status)
        worker.error.connect(self._on_worker_error)
        worker.stopped.connect(self._on_worker_stopped)
        if hasattr(worker, "pallet_handoff_candidate"):
            worker.pallet_handoff_candidate.connect(self._on_pallet_handoff_candidate)
            worker.box_inference_ready.connect(self._on_pallet_box_ready)
        self._worker = worker

    def _start_remote_worker(self) -> None:
        """LeKiwi — 팔·카메라가 전부 Pi 에 있다. PC 쪽 포트를 쓰지 않는다.

        `LekiwiInferenceWorker` 는 `InferenceWorker` 를 상속하므로 시그널 배선과
        `_stop_worker` 가 그대로 맞는다.
        """
        from services.net import pi_robot_id
        from services.net.lekiwi_host_session import resolve_ssh_target
        from services.net.lekiwi_inference_worker import LekiwiInferenceWorker

        remote = self._robot_cfg.get("remote") or {}
        # 실행 중인 호스트의 주소를 우선한다 — 저장값은 [로봇 저장] 전이면 낡아 있다.
        target = resolve_ssh_target(remote, self._robot_key)
        host = target.host if target is not None else ""

        if not ensure_lerobot_datasets():   # 워커의 최초 lerobot 임포트 = 세그폴트 (CLAUDE.md)
            from ui.pack_gate import warn_lerobot_preload_failed

            warn_lerobot_preload_failed(self)
            return
        worker = LekiwiInferenceWorker(
            remote_ip=host,
            # ⚠️ Pi 의 보정 id 는 앱 폼의 robot_id 가 아니다 (.agent/LEKIWI.md §2-3).
            pi_robot_id=pi_robot_id.resolve(host),
            camera_names=self._spec().camera.fixed_names,
            ssh_target=target,
            zmq_cmd_port=int(remote.get("zmq_cmd_port") or 5555),
            zmq_obs_port=int(remote.get("zmq_obs_port") or 5556),
            protocol=remote.get("protocol", ""),
            gateway_port=int(remote.get("gateway_port") or 8080),
            robot_kind=self._robot_type(),
            robot_id=(self._robot_cfg.get("robot_id") or "").strip(),
            cameras=[],                 # 카메라는 ZMQ 로 온다 — 로컬 장치가 없다
            policy_path=self._model_path,
            instruction=self._instruction_edit.toPlainText().strip(),
            fps=self._fps_spin.value(),
            return_to_start=self._return_chk.isChecked(),
            parent=self,
        )
        worker._pallet_demo_enabled = self._pallet_demo_chk.isChecked()
        self._wire_worker(worker)

        self._log_edit.clear()
        self._log_edit.appendPlainText("[시작] 추론 워커를 실행합니다…")
        self._log_edit.appendPlainText(
            f"[모델] {self._model_path}  |  fps={self._fps_spin.value()}"
        )
        self._log_edit.appendPlainText(f"[로봇] {host} (원격 · 바퀴 정지 고정)")
        if self._instruction_edit.toPlainText().strip():
            self._log_edit.appendPlainText(
                f"[지시문] {self._instruction_edit.toPlainText().strip()}"
            )

        self._set_state_starting()
        self._start_time = time.time()
        self._elapsed_timer.start()

        log_app(
            "INFERENCE_START_REMOTE",
            f"policy={self._model_path} host={host} fps={self._fps_spin.value()}",
        )
        self.inference_started.emit()
        worker.start()

    def _stop_worker(self) -> None:
        """활성 워커 **즉시** 종료 — 프로그램 경로 전용.

        앱 종료·탭 이동·다른 탭의 포트 요구처럼 **기다릴 수 없는** 상황에서 불린다.
        그래서 시작 자세 복귀를 하지 않는다 (`abort()`). 사용자가 누르는 [정지] 는
        `_on_stop_clicked` 가 따로 처리한다.

        ⚠️ `terminate()` 를 쓰지 않는다. 정책이 GPU 를 잡고 있고 (원격이면) ZMQ 소켓이
        도는 중에 강제 종료하면 무엇이 남을지 알 수 없다. 못 멈추면 부모에서 분리해
        위젯 파괴와 운명을 끊는다 (CLAUDE.md "프로세스가 통째로 죽는 함정" 2번).
        """
        worker = self._worker
        if worker is None:
            return
        self._box_complete_btn.hide()
        worker.abort()
        if hasattr(worker, "pallet_handoff_candidate"):
            try:
                worker.pallet_handoff_candidate.disconnect(self._on_pallet_handoff_candidate)
                worker.box_inference_ready.disconnect(self._on_pallet_box_ready)
            except (TypeError, RuntimeError):
                pass
        try:
            worker.started.disconnect()
            worker.motor_positions.disconnect()
            worker.camera_frame.disconnect()
            worker.tick_rate.disconnect()
            worker.status.disconnect()
            worker.error.disconnect()
            worker.stopped.disconnect()
        except (TypeError, RuntimeError):
            pass

        if worker.isRunning():
            self._status_lbl.setText("정지 중…")
            self._status_lbl.setStyleSheet(
                f"color: {INK_4}; font-size: 14px; font-weight: 700;"
            )
            self._start_btn.setEnabled(False)
            self._stop_btn.setEnabled(False)

            from services.qthread_stop import stop_qthread

            if not stop_qthread(worker, 5000):
                log_app("INFERENCE_WORKER_DETACHED", "정지 실패 — 부모에서 분리")
                self._worker = None
                return
        worker.deleteLater()
        self._worker = None

        elapsed = time.time() - self._start_time if self._start_time else 0
        if elapsed:
            self._log_edit.appendPlainText(
                f"\n[종료] 정지됨 (경과 {int(elapsed)}초)"
            )
        log_app("INFERENCE_STOP", f"elapsed={int(elapsed)}s")

        self._set_state_idle()
        self._clear_camera_tiles()
        self.inference_stopped.emit()

    def _on_stop_clicked(self) -> None:
        """[■ 정지] — **두 단계**다.

        1회차: 부드럽게 멈추고 **시작 자세로 복귀**한다 (체크돼 있을 때).
        복귀 중 2회차: **즉시 정지.** 위험을 느껴 다시 누른 것이므로 더 안 움직인다.

        ⚠️ 여기서 워커를 **동기 대기하지 않는다.** 복귀에 최대 5초가 걸리는데
        UI 스레드에서 기다리면 화면이 그동안 멎어 [즉시 정지] 를 누를 수가 없다.
        `stopped` 시그널이 뒷정리를 이어받는다.
        """
        worker = self._worker
        if worker is None or not worker.isRunning():
            self._stop_worker()
            return

        if getattr(worker, "_pallet_demo_enabled", False):
            worker.abort()
            self._box_complete_btn.hide()
            self._stop_btn.setEnabled(False)
            self._status_lbl.setText("상자 작업 또는 팔레트 동작 정지 중…")
            return

        if worker.is_returning():
            # 이미 복귀 중 — 두 번째 누름은 비상 정지다.
            log_app("INFERENCE_STOP", "복귀 중 즉시 정지")
            self._log_edit.appendPlainText("[정지] 즉시 정지 — 복귀를 중단합니다")
            worker.abort()
            self._stop_btn.setEnabled(False)
            return

        if not self._return_chk.isChecked():
            self._stop_worker()          # abort 는 여기서 한다
            return

        log_app("INFERENCE_STOP", "정지 요청 — 시작 자세로 복귀")
        self._log_edit.appendPlainText(
            "[정지] 시작 자세로 복귀합니다 — 다시 누르면 즉시 정지"
        )
        self._status_lbl.setText("시작 자세로 복귀 중…")
        self._status_lbl.setStyleSheet(
            f"color: {INK_3}; font-size: 14px; font-weight: 700;"
        )
        self._stop_btn.setText("■ 즉시 정지")
        # ⚠️ **반드시 눌릴 수 있어야 한다.** 복귀는 자율 동작이라 사용자가 언제든
        # 끊을 수 있는 게 이 기능의 안전선이다.
        self._stop_btn.setEnabled(True)
        self._start_btn.setEnabled(False)
        worker.cancel()

    def _on_box_placement_confirmed(self) -> None:
        worker = self._worker
        if worker is None or not worker.isRunning() or not worker.confirm_box_placement():
            return
        self._box_complete_btn.hide()
        self._stop_btn.setText("■ 즉시 정지")
        self._status_lbl.setText("상자 놓기 확인 · 팔 시작 자세로 복귀 중…")

    def _on_pallet_handoff_candidate(self, evidence: dict) -> None:
        if self.sender() is not self._worker:
            return
        self._log_edit.appendPlainText(
            f"[팔레트] {evidence['robot_id']} 최종 관절 자세와 추론 연결 종료 확인. "
            "팔레트가 실제로 잡혀 있는지 확인한 뒤 제어센터에서 랙 이동을 진행하세요."
        )

    def _on_pallet_box_ready(self) -> None:
        if self.sender() is self._worker:
            self._box_complete_btn.show()

    # ── 워커 시그널 슬롯 ──────────────────────────────────────────
    def _on_worker_started(self) -> None:
        self._status_lbl.setText("추론 중")
        self._status_lbl.setStyleSheet(
            f"color: {ACCENT}; font-size: 14px; font-weight: 700;"
        )
        self._log_edit.appendPlainText("[연결] 모델·로봇 연결 완료")

    def _on_worker_status(self, msg: str) -> None:
        self._status_lbl.setText(msg)
        self._log_edit.appendPlainText(f"[상태] {msg}")

    def _on_motor_positions(self, positions: dict) -> None:
        # 기종별 관절 이름 → 모터 ID (SO-102 는 wrist_yaw=5, wrist_roll=6, gripper=7).
        # 값은 lerobot 이 준 그대로 3D 뷰에 넘긴다 — 단위는 `view_layout` 이 정한다.
        joint_ids = self._spec().joint_motor_ids("follower")
        payload: dict[int, float] = {}
        for name, val in positions.items():
            mid = joint_ids.get(name)
            if mid is None:
                continue
            try:
                f = float(val)
            except (TypeError, ValueError):
                continue
            if math.isnan(f) or math.isinf(f):
                continue
            payload[mid] = f
        if payload:
            self._view_3d.update_positions(payload)

    def _on_camera_frame(self, name: str, frame) -> None:
        tile = self._camera_tiles.get(name)
        if tile is None:
            return
        tile.update_frame(frame)

    def _on_tick_rate(self, hz: float) -> None:
        self._tick_lbl.setText(f"{hz:.1f} Hz")

    def _on_worker_error(self, msg: str) -> None:
        self._log_edit.appendPlainText(f"\n[오류] {msg}")
        QMessageBox.critical(self, "추론 오류", msg)
        self._stop_worker()

    def _on_worker_stopped(self) -> None:
        # 외부 종료(루프 자연 종료) 대비 — _stop_worker 가 이미 정리했을 수도 있음.
        if self._worker is not None:
            self._stop_worker()

    # ── 상태 UI ──
    def _set_state_starting(self) -> None:
        self._status_lbl.setText("연결 중…")
        self._status_lbl.setStyleSheet(
            f"color: {INK_3}; font-size: 14px; font-weight: 700;"
        )
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)

    def _set_state_idle(self) -> None:
        self._box_complete_btn.hide()
        self._status_lbl.setText("대기 중")
        self._stop_btn.setText("■  정지")      # 복귀 중에 바꿨을 수 있다
        self._status_lbl.setStyleSheet(
            f"color: {INK_3}; font-size: 14px; font-weight: 700;"
        )
        self._tick_lbl.setText("")
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._elapsed_timer.stop()

    def _update_elapsed(self) -> None:
        if self._start_time:
            elapsed = int(time.time() - self._start_time)
            m, s = divmod(elapsed, 60)
            h, m = divmod(m, 60)
            self._elapsed_lbl.setText(f"{h:02d}:{m:02d}:{s:02d}")

    def _on_back_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            reply = QMessageBox.question(
                self, "추론 중",
                "추론이 진행 중입니다. 중단하고 돌아가시겠습니까?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.No:
                return
            self._stop_worker()
        self.back.emit()

    # ── 위젯 라이프사이클 ────────────────────────────────────────
    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._stop_worker()
        super().closeEvent(event)

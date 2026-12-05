"""Opt-in local field events. Producers never perform I/O or wait for queue space."""

from collections import deque
from datetime import datetime, timezone
import json
import math
import os
import re
from pathlib import Path
import threading
import time
from uuid import uuid4


COMMANDS = frozenset({
    "/api/control/acquire", "/api/control/release", "/api/estop", "/api/motor/power",
    "/api/process/start", "/api/process/stop", "/api/map/save", "/api/nav/goal",
    "/api/nav/cancel", "/api/nav/initial_pose", "/api/nav/speed", "/api/arm/start",
    "/api/arm/stop", "/api/arm/relax", "/api/arm/fold",
    "/api/pick-motion/start", "/api/pick-motion/confirm", "/api/pick-motion/stop",
    "/api/odom/reset", "/api/explore/start", "/api/explore/stop",
    "/api/library/route", "/api/library/rename", "/api/library/delete",
})
RESULT_CODES = frozenset({"ok", "bad_request", "not_operator", "read_only", "conflict",
                          "unavailable", "not_found", "failed", "timeout"})
NAV_RESULTS = {"목표가 거부되었습니다": "rejected", "목표에 도착했습니다": "succeeded",
               "목표를 취소했습니다": "canceled", "목표에 가지 못했습니다": "aborted"}
# OperatorNode exposes translated result text, sometimes containing an arbitrary
# controller message. Persist only exact known translations as fixed codes.
NAV_ABORT_REASONS = {
    "지도와 로봇 위치를 연결하지 못했습니다. 초기 위치를 확인하세요.": "transform_unavailable",
    "따라갈 경로가 유효하지 않습니다. 목표를 다시 선택하세요.": "invalid_path",
    "로봇의 이동 진행이 확인되지 않았습니다. 바퀴와 주변 장애물을 확인하세요.": "no_progress",
    "현재 위치에서 안전한 이동 명령을 만들지 못했습니다. 주변 통로를 확인하세요.": "no_valid_control",
    "경로 추종 응답이 지연되었습니다. 로봇 상태를 확인하세요.": "controller_timeout",
    "로봇 위치가 지도 범위 밖입니다. 초기 위치를 다시 확인하세요.": "start_outside_map",
    "목표가 지도 범위 밖입니다. 지도 안에서 목표를 선택하세요.": "goal_outside_map",
    "로봇 위치가 통과 불가 구역으로 표시됩니다. 초기 위치와 주변을 확인하세요.": "start_occupied",
    "목표가 통과 불가 구역입니다. 장애물에서 떨어진 빈 곳을 선택하세요.": "goal_occupied",
    "경로 계산 시간이 초과됐습니다. 가까운 목표로 다시 시도하세요.": "planner_timeout",
    "목표까지 통과할 경로를 찾지 못했습니다. 통로를 확인하고 가까운 목표를 선택하세요.": "no_path",
    "주행 결과 응답을 받지 못했습니다.": "result_unavailable",
}
SENSOR_FRESH_AGE = 2.0  # Native OperatorNode.STALE_DATA_AGE in seconds.
PROCESS_STATES = {"stopped", "starting", "running", "stopping", "failed", "external", "idle"}
NAV_STATES = {"idle", "pending", "accepted", "active", "canceling", *NAV_RESULTS.values()}


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _goal_uuid(data):
    # OperatorNode.send_goal emits UUID.hex; accept that exact public format.
    value = data.get("goal_id")
    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) else None


def _abort_reason(message):
    if isinstance(message, str) and message.startswith("목표에 가지 못했습니다: "):
        return NAV_ABORT_REASONS.get(message.removeprefix("목표에 가지 못했습니다: "))
    return None


def disabled_summary():
    return dict(enabled=False, running=False, run_id=None, last_observed_at=None,
                recent=[], submitted=0, pending=0, written=0, dropped=0, write_failures=0,
                rotations=0, invalid_records=0, error=None)


class OperationsJournal:
    def __init__(self, directory, *, capacity=128, segment_bytes=256 * 1024):
        self.directory = Path(directory)
        self.capacity = capacity
        self.segment_bytes = segment_bytes
        self.run_id = uuid4().hex
        self._cv = threading.Condition()
        self._disk = threading.Lock()
        self._queue = deque()
        self._recent = deque(maxlen=8)
        self._seen = {}
        self._sequence = 0
        self._health = {**disabled_summary(), "enabled": True, "run_id": self.run_id}
        self._closing = False
        self._inflight = False
        self._thread = None
        self._last_system = 0.0
        self._last_status_at = None
        self._last_status_received = 0.0
        self._tail_uncertain = True

    def start(self):
        with self._cv:
            if self._thread is not None or self._closing:
                return
            self._thread = threading.Thread(target=self._worker, name="field-events", daemon=True)
            try:
                self._thread.start()
            except RuntimeError:
                self._health["error"] = "worker_start_failed"
                self._thread = None
                return
            self._health["running"] = True

    def _enqueue(self, stage, outcome, *, level="info", trace=None, reason=None, operation=None, **evidence):
        stamp = _utc()
        with self._cv:
            health = self._health
            health["last_observed_at"] = stamp
            health["submitted"] += 1
            self._sequence += 1
            row = dict(schema_version=1, event_id=f"{self.run_id}-{self._sequence}",
                       source="native_engine", run_id=self.run_id, sequence=self._sequence,
                       occurred_at=stamp, observed_at=stamp, trace_id=trace, command_id=trace,
                       stage=stage, outcome=outcome, reason_code=reason,
                       payload={"severity": level, **evidence})
            if operation is not None:
                row["operation_id"] = operation
            important = level in {"warn", "error"}
            if important:
                self._recent.appendleft(row)
            if self._closing or not health["running"]:
                health["dropped"] += 1
                return
            if len(self._queue) >= self.capacity:
                health["dropped"] += 1
                victim = next((i for i, (priority, _) in enumerate(self._queue) if not priority), None) if important else None
                if victim is None:
                    return
                del self._queue[victim]
            self._queue.append((important, row))
            self._cv.notify()

    def command_request(self, path, _body):
        if path not in COMMANDS:
            return None
        trace = uuid4().hex
        self._enqueue("command.request", "requested", trace=trace, route=path,
                      level="warn" if path == "/api/estop" else "info")
        return trace

    def command_result(self, path, _body, trace, result):
        if trace is None or path not in COMMANDS:
            return
        code = result.get("code")
        code = code if isinstance(code, str) and code in RESULT_CODES else "unknown"
        ok = result.get("ok") is True
        outcome = "accepted" if ok else ("failed" if code in {"failed", "unavailable"} else "rejected")
        self._enqueue("command.result", outcome,
                      trace=trace, route=path, reason=code,
                      operation=_goal_uuid(result) if path == "/api/nav/goal" and ok else None,
                      level="warn" if not ok or path == "/api/estop" else "info")

    def native_event(self, event):
        if event.get("type") != "event":
            return
        text = event.get("message")
        if not isinstance(text, str):
            return
        # Only classify known text. Labels, paths and arbitrary native messages
        # may contain identifiers, credentials or other user-provided values.
        if text.startswith("자율 주행: "):
            message = text[len("자율 주행: "):]
            phrase = message[:40].split(":", 1)[0]
            if phrase in NAV_RESULTS:
                result = NAV_RESULTS[phrase]
                self._enqueue("navigation.result", result, level="info" if result == "succeeded" else "warn",
                              reason=_abort_reason(message) if result == "aborted" else None)
                return
        if text.startswith("비상 정지 ("):
            self._enqueue("safety.estop", "latched", level="warn")
        elif text.startswith("조작 화면 신호가 끊겨"):
            self._enqueue("control.lease", "lost", level="warn")
        elif text.partition(": ")[0] in {"로봇", "지도 작성", "자율 주행"}:
            label, _, message = text.partition(": ")
            process = {"로봇": "bringup", "지도 작성": "mapping", "자율 주행": "navigation"}[label]
            for prefix, state in (("시작했습니다", "running"), ("끄는 중입니다", "stopping"),
                                  ("껐습니다", "stopped"), ("꺼졌습니다", "stopped"), ("실패 (", "failed")):
                if message.startswith(prefix):
                    self._transition("process." + process, state, "error" if state == "failed" else "info")
                    return
            if event.get("level") in {"warn", "error"}:
                self._enqueue("native.warning", "observed", level=event["level"])
        elif event.get("level") in {"warn", "error"}:
            level = event["level"]
            self._enqueue("native.error" if level == "error" else "native.warning", "observed", level=level)

    def _transition(self, stage, outcome, level="info", *, operation=None, **evidence):
        with self._cv:
            key = (outcome, operation)
            if self._seen.get(stage) == key:
                return
            self._seen[stage] = key
            self._enqueue(stage, outcome, level=level, operation=operation, **evidence)

    def observe_status(self, status):
        # Multiple browser writers may finish the same native snapshot out of order.
        # An actual backward clock step may resume after a short observation gap.
        stamp, now = status.get("time"), time.monotonic()
        with self._cv:
            if type(stamp) in (int, float) and math.isfinite(stamp):
                if (self._last_status_at is not None and stamp <= self._last_status_at
                        and now - self._last_status_received < 3):
                    return
                self._last_status_at = stamp
                self._last_status_received = now
            self._observe_transitions(status)

    def _observe_transitions(self, status):
        for topic in ("scan", "odom", "imu", "motor_states"):
            rates, ages = status.get("rates") or {}, status.get("ages") or {}
            if topic not in rates:
                continue
            age = ages.get(topic)
            outcome = "unobserved" if rates[topic] is None else "awaiting"
            if rates[topic] is not None and isinstance(age, (int, float)) and math.isfinite(age):
                outcome = "fresh" if 0 <= age <= SENSOR_FRESH_AGE else "stale"
            self._transition("sensor." + topic, outcome, "warn" if outcome == "stale" else "info")
        navigation = status.get("navigation") or {}
        state = navigation.get("state")
        if state in NAV_STATES:
            self._transition("navigation.state", state, "warn" if state in {"rejected", "aborted"} else "info",
                             operation=_goal_uuid(navigation),
                             reason=_abort_reason(navigation.get("message")) if state == "aborted" else None)
        for name in ("bringup", "mapping", "navigation"):
            state = ((status.get("processes") or {}).get(name) or {}).get("state")
            if state in PROCESS_STATES:
                self._transition("process." + name, state, "error" if state == "failed" else "info")
        system = status.get("system") or {}
        temp = system.get("cpu_temp")
        if system.get("is_stale") is False and type(temp) in (int, float) and math.isfinite(temp):
            throttle = system.get("throttled") or {}
            evidence = {"cpu_temp": round(temp, 1)}
            for key in ("is_throttled_now", "is_undervoltage_now"):
                if type(throttle.get(key)) is bool:
                    evidence[key] = throttle[key]
            now = time.monotonic()
            flags = (evidence.get("is_throttled_now"), evidence.get("is_undervoltage_now"))
            with self._cv:
                if now - self._last_system >= 60 or self._seen.get("system.flags") != flags:
                    self._last_system = now
                    self._seen["system.flags"] = flags
                    self._enqueue("system.sample", "observed", level="warn" if any(flags) else "info", **evidence)

    def _append(self, row):
        data = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        if len(data) > self.segment_bytes:
            raise ValueError("event_too_large")
        with self._disk:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            current = self.directory / "current.jsonl"
            if self._tail_uncertain and current.exists():
                with current.open("rb") as read:
                    if read.seek(0, os.SEEK_END):
                        read.seek(-1, os.SEEK_END)
                        if read.read(1) != b"\n":
                            data = b"\n" + data
            if current.exists() and current.stat().st_size + len(data) > self.segment_bytes:
                current.replace(self.directory / "previous.jsonl")
                with self._cv:
                    self._health["rotations"] += 1
            with os.fdopen(os.open(current, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600), "ab") as output:
                output.write(data)
            self._tail_uncertain = False

    def _worker(self):
        try:
            try:
                saved, invalid = self._read_records()
                with self._cv:
                    self._health["invalid_records"] = invalid
                    for row in reversed(saved):
                        if len(self._recent) >= self._recent.maxlen:
                            break
                        if row["payload"]["severity"] in {"warn", "error"}:
                            self._recent.append(row)
            except (OSError, ValueError):
                with self._cv:
                    self._health["error"] = "storage_read_failed"
            while True:
                with self._cv:
                    self._cv.wait_for(lambda: self._queue or self._closing)
                    if not self._queue:
                        return
                    _, row = self._queue.popleft()
                    self._inflight = True
                try:
                    self._append(row)
                except Exception:
                    self._tail_uncertain = True
                    with self._cv:
                        self._health["write_failures"] += 1
                        self._health["dropped"] += 1
                        self._health["error"] = "storage_failed"
                else:
                    with self._cv:
                        self._health["written"] += 1
                        self._health["error"] = None
                finally:
                    with self._cv:
                        self._inflight = False
        finally:
            with self._cv:
                if self._queue or self._inflight:
                    self._health["dropped"] += len(self._queue) + int(self._inflight)
                    self._queue.clear()
                    self._inflight = False
                    self._health["error"] = "worker_stopped"
                self._health["running"] = False

    def summary(self):
        with self._cv:
            return {**self._health, "pending": len(self._queue) + int(self._inflight),
                    "recent": list(self._recent)}

    def _read_records(self):
        groups = []
        if not self._disk.acquire(timeout=0.1):
            raise OSError("storage_busy")
        try:
            for filename in ("previous.jsonl", "current.jsonl"):
                try:
                    with (self.directory / filename).open("rb") as handle:
                        data = handle.read(self.segment_bytes + 1)
                except FileNotFoundError:
                    continue
                if len(data) > self.segment_bytes:
                    raise ValueError("invalid_segment_size")
                groups.append(data)
        finally:
            self._disk.release()
        records, identifiers, invalid = [], set(), 0
        for group in groups:
            for line in group.splitlines():
                if not line:
                    continue
                try:
                    if len(line) > 2048:
                        raise ValueError("oversized_record")
                    row = json.loads(line)
                    if (not isinstance(row, dict) or row.get("schema_version") != 1
                            or row.get("source") != "native_engine" or type(row.get("sequence")) is not int
                            or not isinstance(row.get("payload"), dict)
                            or row["payload"].get("severity") not in ("info", "warn", "error")
                            or not all(isinstance(row.get(k), str) for k in
                                       ("run_id", "stage", "outcome", "event_id", "occurred_at", "observed_at"))
                            or row["event_id"] in identifiers):
                        raise ValueError("invalid_record")
                    identifiers.add(row["event_id"])
                    records.append(row)
                except (ValueError, RecursionError):
                    invalid += 1
        return records, invalid

    def export(self):
        records, invalid = self._read_records()
        with self._cv:
            self._health["invalid_records"] = invalid
        return {"schema_version": 1, "events": records, "health": self.summary()}

    def close(self):
        with self._cv:
            self._closing = True
            self._cv.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=1.0)

"""Convert a saved field-test JSONL to a local Operations Center export."""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re


# field_50.py reports these checkpoints only after the corresponding observation.
STEPS = {
    "nav_goal_requested": ("navigation.request", "requested"),
    "roundtrip_goal": ("navigation.request", "requested"),
    "nav_succeeded": ("navigation.result", "succeeded"),
    "roundtrip_leg_succeeded": ("navigation.result", "succeeded"),
    "stationary_nav_goal_blocked": ("field.guard", "expected_block"),
    "return_blocked": ("field.return", "blocked"),
    "roundtrip_near_obstacle": ("field.clearance", "limited"),
    "wall_stop": ("field.clearance", "limited"),
    "corridor_limit": ("field.path", "limited"),
    "roundtrip_corridor_limit": ("field.path", "limited"),
    "slam_disagreement": ("field.localization", "disagreement"),
    "mapping_no_progress": ("field.mapping", "no_progress"),
    "map_saved": ("field.map", "saved"),
    "stationary_map_saved": ("field.map", "saved"),
    "nav_localized": ("field.localization", "localized"),
}
NAV_STATES = {"idle", "pending", "accepted", "active", "canceling", "canceled",
              "succeeded", "aborted", "rejected", "failed"}
PROCESS_STATES = {"stopped", "starting", "running", "stopping", "failed", "external"}
ATTENTION = {"blocked", "limited", "disagreement", "no_progress", "aborted", "rejected", "failed"}
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_EXPORT_BYTES = 2 * 1024 * 1024


def capture_start(path, explicit):
    if explicit:
        start = datetime.fromisoformat(explicit.replace("Z", "+00:00"))
        if start.utcoffset() is None:
            raise ValueError("시작 시각에 시간대를 포함하세요.")
        return start
    match = re.fullmatch(r"field-50cm-[\w-]+-(\d{8}-\d{6})\.jsonl", path.name)
    if not match:
        raise ValueError("파일 이름에서 시작 시각을 확인할 수 없습니다. --started-at을 지정하세요.")
    # The archived trials were captured on the Korean operator laptop.
    return datetime.strptime(match[1], "%Y%m%d-%H%M%S").replace(tzinfo=timezone(timedelta(hours=9)))


def goal_id(data):
    value = data.get("goal_id")
    return value if isinstance(value, str) and re.fullmatch("[a-f0-9]{32}", value) else None


def observations(row, previous):
    step = row.get("step")
    if isinstance(step, str):
        if step == "nav_stopped" and isinstance(row.get("state"), str) and row["state"] in PROCESS_STATES:
            yield "process.navigation", row["state"], None, {"checkpoint": step}
        elif step in STEPS:
            stage, outcome = STEPS[step]
            evidence = {"checkpoint": step}
            if row.get("leg") in ("stand_off", "outbound", "return"):
                evidence["leg"] = row["leg"]
            yield stage, outcome, goal_id(row), evidence
        return
    message = row.get("message")
    if not isinstance(message, dict) or message.get("type") != "status":
        return
    status = message.get("status", message)
    if not isinstance(status, dict):
        return
    processes = status.get("processes")
    process = processes.get("navigation") if isinstance(processes, dict) else None
    for stage, data, allowed in (("process.navigation", process, PROCESS_STATES),
                                 ("navigation.state", status.get("navigation"), NAV_STATES)):
        if not isinstance(data, dict):
            continue
        state = data.get("state")
        if not isinstance(state, str) or state not in allowed:
            continue
        operation = goal_id(data) if stage == "navigation.state" else None
        if previous.get(stage) != (state, operation):
            previous[stage] = (state, operation)
            yield stage, state, operation, {}


def convert(path, started_at=None):
    start = capture_start(path, started_at).astimezone(timezone.utc)
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("32 MiB 이하의 현장 기록 파일을 선택하세요.")
    with path.open("rb") as source:
        events, counts, fingerprint = read_events(source, start)
    if not events:
        raise ValueError("지원하는 주행 상태나 현장 점검 단계가 없습니다.")
    run = "field-" + fingerprint[:20]
    for event in events:
        event["run_id"] = run
        event["event_id"] = f"{run}-{event['sequence']}"
    return {"schema_version": 1, "events": events, "import_summary": {
        **counts, "clock": "explicit_start_plus_elapsed" if started_at else "kst_filename_plus_elapsed"}}


def read_events(source, start):
    digest = hashlib.sha256(start.isoformat().encode())
    events, previous = [], {}
    counts = {"rows": 0, "invalid_rows": 0, "rows_without_event": 0}
    size = 0
    for line_no, line in enumerate(source, 1):
        size += len(line)
        if size > MAX_SOURCE_BYTES:
            raise ValueError("32 MiB 이하의 현장 기록 파일을 선택하세요.")
        digest.update(line)
        counts["rows"] += 1
        try:
            row = json.loads(line)
            elapsed = row.get("elapsed") if isinstance(row, dict) else None
            if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError
            stamp = (start + timedelta(seconds=elapsed)).isoformat(timespec="milliseconds")
        except (ValueError, OverflowError, RecursionError):
            counts["invalid_rows"] += 1
            continue
        before = len(events)
        for stage, outcome, operation, evidence in observations(row, previous):
            sequence = len(events) + 1
            if sequence > 10000:
                raise ValueError("조회 화면의 이벤트 수 한도를 초과했습니다.")
            event = dict(schema_version=1, sequence=sequence, source="field_capture", stage=stage,
                         outcome=outcome, observed_at=stamp, occurred_at=stamp,
                         payload=dict(source_line=line_no, elapsed_s=round(elapsed, 3),
                                      severity="warn" if outcome in ATTENTION else "info", **evidence))
            if operation:
                event["operation_id"] = operation
            events.append(event)
        if len(events) == before:
            counts["rows_without_event"] += 1
    return events, counts, digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--started-at", help="시간대를 포함한 기록 시작 시각 (ISO 8601)")
    args = parser.parse_args()
    try:
        report = convert(args.capture, args.started_at)
        data = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_EXPORT_BYTES:
            raise ValueError("변환 결과가 조회 화면의 2 MiB 한도를 초과했습니다.")
        with args.output.open("xb") as output:
            output.write(data)
    except (OSError, ValueError) as error:
        parser.exit(1, f"변환 실패: {error}\n")
    print(f"{len(report['events'])}개 이벤트 변환 · 읽을 수 없는 행 {report['import_summary']['invalid_rows']}개")


if __name__ == "__main__":
    main()

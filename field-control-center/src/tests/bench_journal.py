"""Burst-test the real journal with synthetic requests and a fresh temporary disk sink."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lekiwi_web_operator"))
from xlerobot_web_operator.field_operations import OperationsJournal


def sample(requests, requests_per_second):
    with tempfile.TemporaryDirectory() as directory:
        journal = OperationsJournal(directory)
        elapsed_us = []
        journal.start()
        try:
            for _ in range(requests):
                start = time.perf_counter_ns()
                trace = journal.command_request("/api/nav/goal", {})
                journal.command_result("/api/nav/goal", {}, trace, {"ok": True, "code": "ok"})
                elapsed_us.append((time.perf_counter_ns() - start) / 1000)
                if requests_per_second:
                    time.sleep(1 / requests_per_second)
            deadline = time.monotonic() + 10
            while journal.summary()["pending"] and time.monotonic() < deadline:
                time.sleep(.01)
        finally:
            journal.close()
        s = journal.summary()
        elapsed_us.sort()
        return dict(
            synthetic_requests=requests, pacing_limit_requests_per_s=requests_per_second,
            submitted=s["submitted"], written=s["written"],
            dropped=s["dropped"], pending=s["pending"], write_failures=s["write_failures"],
            producer_pair_p50_us=round(elapsed_us[(requests * 50 + 99) // 100 - 1], 2),
            producer_pair_p95_us=round(elapsed_us[(requests * 95 + 99) // 100 - 1], 2),
            reconciled=(s["pending"] == 0 and s["submitted"] == requests * 2 == s["written"] + s["dropped"]),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, choices=(500, 5000), default=500)
    parser.add_argument("--rate", type=int, choices=(0, 50), default=0, help="0 for an unpaced burst")
    args = parser.parse_args()
    data = sample(args.requests, args.rate)
    print(json.dumps(data, indent=2))
    sys.exit(0 if data["reconciled"] and not data["write_failures"] else 1)

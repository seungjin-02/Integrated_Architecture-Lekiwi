"""Read-only, local host sampler. Does not start ROS, a recorder, or a mission."""

import argparse
import http.client
import json
import math
import statistics
import sys
import time

import psutil


def quantile(values, fraction):
    if not values:
        return None
    return round(sorted(values)[math.ceil(len(values) * fraction) - 1], 3)


def read_json(port, path):
    started = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", path)
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError(f"HTTP {reply.status}")
        body = reply.read(1024 * 1024 + 1)
        elapsed = (time.perf_counter() - started) * 1000
        if len(body) > 1024 * 1024:
            raise ValueError("status exceeds size limit")
        return json.loads(body), elapsed
    finally:
        conn.close()


def read_status(port):
    status, elapsed = read_json(port, "/api/status")
    if not isinstance(status, dict) or not isinstance(status.get("system"), dict):
        raise ValueError("no system snapshot")
    return status["system"], elapsed


def journal_health(port):
    try:
        report, _ = read_json(port, "/api/mobile/operations")
        if isinstance(report, dict) and report.get("enabled"):
            return report
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return {}


def journal_delta(before, after, duration):
    if not before.get("run_id") or before["run_id"] != after.get("run_id"):
        return None
    delta = {}
    for field in ("submitted", "written", "dropped", "write_failures", "rotations"):
        a, b = before.get(field), after.get(field)
        if type(a) is not int or type(b) is not int or not 0 <= a <= b:
            return None
        delta[field] = b - a
    delta["submitted_per_s"] = round(delta["submitted"] / duration, 3) if duration > 0 else None
    # Attribute lost entries to this window only when there is no carry-over.
    drained = before.get("pending") == after.get("pending") == 0
    reconciled = delta["submitted"] == delta["written"] + delta["dropped"]
    delta["loss_fraction"] = (delta["dropped"] / delta["submitted"]
                              if drained and reconciled and delta["submitted"] else None)
    return delta


def io_counts(disk, nic):
    disks = psutil.disk_io_counters(perdisk=True) or {}
    network = psutil.net_io_counters(pernic=True) or {}
    dev = disks.get(disk)
    link = network.get(nic)
    return {
        "disk_write_bytes": getattr(dev, "write_bytes", None),
        "net_tx_bytes": getattr(link, "bytes_sent", None),
        "net_rx_bytes": getattr(link, "bytes_recv", None),
    }


def run(args):
    cpu, ram, rss, latency, temperatures = [], [], [], [], []
    throttled_samples = undervoltage_samples = sensor_samples = voltage_samples = stale = failures = 0
    try:
        process = psutil.Process(args.pid) if args.pid else None
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        process = None
    psutil.cpu_percent(interval=None)
    initial_health = journal_health(args.port) if args.config in ("C", "D") else {}
    initial = io_counts(args.disk, args.nic)
    start = time.monotonic()
    due = start + args.interval
    end = start + args.seconds
    while due <= end:
        time.sleep(max(0, due - time.monotonic()))
        cpu.append(psutil.cpu_percent(interval=None))
        ram.append(psutil.virtual_memory().percent)
        if process:
            try:
                rss.append(process.memory_info().rss)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                process = None
        try:
            system, ms = read_status(args.port)
        except (OSError, ValueError, http.client.HTTPException):
            failures += 1
        else:
            latency.append(ms)
            if system.get("is_stale"):
                stale += 1
            else:
                temp = system.get("cpu_temp")
                if isinstance(temp, (int, float)) and math.isfinite(temp):
                    temperatures.append(temp)
                flags = system.get("throttled")
                if isinstance(flags, dict) and isinstance(flags.get("is_throttled_now"), bool):
                    sensor_samples += 1
                    throttled_samples += flags["is_throttled_now"]
                if isinstance(flags, dict) and isinstance(flags.get("is_undervoltage_now"), bool):
                    voltage_samples += 1
                    undervoltage_samples += flags["is_undervoltage_now"]
        # A timeout consumes its slot. Never issue a burst of catch-up requests.
        due = start + (math.floor((time.monotonic() - start) / args.interval) + 1) * args.interval
    elapsed = time.monotonic() - start
    final = io_counts(args.disk, args.nic)
    final_health = journal_health(args.port) if args.config in ("C", "D") else {}
    deltas = {name: end_value - initial[name]
              if end_value is not None and initial[name] is not None and end_value >= initial[name] else None
              for name, end_value in final.items()}
    return {
        "configuration_label": args.config, "scenario": args.scenario,
        "duration_s": round(elapsed, 3), "interval_s": args.interval,
        "system_samples": len(cpu), "disk": args.disk, "interface": args.nic,
        "host_cpu_mean_pct": round(statistics.mean(cpu), 2) if cpu else None,
        "host_memory_peak_pct": max(ram, default=None), "gateway_peak_rss_bytes": max(rss, default=None),
        "gateway_rss_samples": len(rss), "cpu_temp_max_c": max(temperatures, default=None),
        "thermal_flag_samples": sensor_samples,
        "throttled_positive_samples": throttled_samples if sensor_samples else None,
        "voltage_flag_samples": voltage_samples,
        "undervoltage_positive_samples": undervoltage_samples if voltage_samples else None,
        "http_ok": len(latency), "http_failure": failures, "stale_status_samples": stale,
        "http_get_status_p50_ms": quantile(latency, .50), "http_get_status_p95_ms": quantile(latency, .95),
        "journal_window": journal_delta(initial_health, final_health, elapsed), **deltas,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", choices=tuple("ABCD"), required=True)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--disk", help="single Linux block device, e.g. mmcblk0")
    parser.add_argument("--nic", help="one interface, e.g. wlan0")
    parser.add_argument("--pid", type=int, help="optional gateway PID for resident memory")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if not 0.5 <= args.interval <= args.seconds <= 3600 or not 0 < args.port < 65536:
        parser.error("require 0.5 <= interval <= seconds <= 3600 and a valid port")
    result = run(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["http_ok"] else 2


if __name__ == "__main__":
    sys.exit(main())

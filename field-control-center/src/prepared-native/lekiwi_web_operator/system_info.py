"""로봇 컴퓨터 상태: CPU · 온도 · 메모리 · 디스크 · 전원 경고 (SPEC §6 system · §10)."""

import os
import logging
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Final

import psutil

from lekiwi_web_operator import config

THERMAL_ZONE_PATH: Final[Path] = Path('/sys/class/thermal/thermal_zone0/temp')
VCGENCMD_TIMEOUT: Final[float] = 1.0       # [s]
logger = logging.getLogger(__name__)
# vcgencmd get_throttled 비트 (Raspberry Pi 문서)
UNDERVOLTAGE_NOW_BIT: Final[int] = 0x1
THROTTLED_NOW_BIT: Final[int] = 0x4
UNDERVOLTAGE_OCCURRED_BIT: Final[int] = 0x10000


def parse_throttled(output: str) -> dict | None:
	"""`vcgencmd get_throttled` 출력 ('throttled=0x50005') 을 해석한다.

	Returns:
		{'raw', 'is_undervoltage_now', 'has_undervoltage_occurred', 'is_throttled_now'},
		모양이 다르면 None.
	"""
	name, _, raw = output.strip().partition('=')
	if name != 'throttled':
		return None
	try:
		bits = int(raw, 16)
	except ValueError:
		return None
	return {
		'raw': raw,
		'is_undervoltage_now': bool(bits & UNDERVOLTAGE_NOW_BIT),
		'has_undervoltage_occurred': bool(bits & UNDERVOLTAGE_OCCURRED_BIT),
		'is_throttled_now': bool(bits & THROTTLED_NOW_BIT),
	}


def _cpu_temperature() -> float | None:
	"""[℃] thermal_zone0, 없으면 psutil 온도 센서의 첫 값."""
	try:
		return round(int(THERMAL_ZONE_PATH.read_text()) / 1000.0, 1)
	except (OSError, ValueError):
		pass
	for entries in psutil.sensors_temperatures().values():
		if entries:
			return round(entries[0].current, 1)
	return None


def _throttled() -> dict | None:
	try:
		completed = subprocess.run(
			['vcgencmd', 'get_throttled'], capture_output=True, text=True,
			timeout=VCGENCMD_TIMEOUT, check=False)
	except (OSError, subprocess.TimeoutExpired):
		return None
	if completed.returncode != 0:
		return None
	return parse_throttled(completed.stdout)


class SystemInfo:
	"""status.system 값. 한 백그라운드 worker 가 갱신하는 보조 정보 캐시."""

	def __init__(self) -> None:
		self._lock = threading.Lock()
		self._cache: dict | None = None
		self._cache_time = 0.0
		self._refreshing = False
		self._next_refresh = 0.0
		self._refresh_error: str | None = None
		self._refresh_event = threading.Event()
		self._refresh_thread: threading.Thread | None = None
		self._closed = threading.Event()
		self._has_cpu_sample = False
		self._has_vcgencmd = shutil.which('vcgencmd') is not None

	def get(self) -> dict:
		"""§6 system 캐시 스냅숏. 느린 OS 명령을 기다리지 않는다.

		Returns:
			hostname, cpu_percent, cpu_temp [℃], load, memory_percent, memory_used ·
			memory_total [B], disk_percent, uptime [s], throttled (vcgencmd 가 없으면 None).
		"""
		new_thread = None
		with self._lock:
			now = time.monotonic()
			age = None if self._cache is None else max(0.0, now - self._cache_time)
			stale = age is None or age >= config.SYSTEM_INFO_PERIOD
			start_refresh = not self._closed.is_set() and stale and not self._refreshing and now >= self._next_refresh
			if start_refresh:
				self._refreshing = True
				if self._refresh_thread is None:
					new_thread = threading.Thread(target=self._refresh_loop,
						name='system-status-refresh', daemon=True)
					self._refresh_thread = new_thread
			base = self._cache or {
				'hostname': socket.gethostname(), 'cpu_percent': None, 'cpu_temp': None,
				'load': [], 'memory_percent': None, 'memory_used': None, 'memory_total': None,
				'disk_percent': None, 'uptime': None, 'throttled': None,
			}
			result = {**base, 'sample_age': age, 'is_stale': stale,
				'is_refreshing': self._refreshing, 'refresh_error': self._refresh_error}
		if start_refresh:
			try:
				if new_thread is not None:
					new_thread.start()
				self._refresh_event.set()
			except RuntimeError:
				with self._lock:
					self._refresh_thread = None
					self._refreshing = False
					self._next_refresh = time.monotonic() + config.SYSTEM_INFO_PERIOD
					self._refresh_error = 'refresh_failed'
				result.update(is_refreshing=False, refresh_error='refresh_failed')
		return result

	def _refresh_loop(self) -> None:
		# cpu_percent(None) stores its baseline per thread. Reuse this worker
		# across samples rather than returning a new thread's initial zero each time.
		while True:
			self._refresh_event.wait()
			self._refresh_event.clear()
			if self._closed.is_set():
				return
			self._refresh()

	def close(self) -> None:
		"""Let an in-flight bounded OS probe finish without delaying robot shutdown."""
		self._closed.set()
		self._refresh_event.set()

	def _refresh(self) -> None:
		"""Collect auxiliary host data without blocking live robot snapshots."""
		started = time.monotonic()
		try:
			value = self._read()
			with self._lock:
				self._cache = value
				self._cache_time = started
				self._refresh_error = None
		except Exception:
			logger.exception('시스템 보조 상태 갱신 실패')
			with self._lock:
				self._refresh_error = 'refresh_failed'
		finally:
			with self._lock:
				self._next_refresh = time.monotonic() + config.SYSTEM_INFO_PERIOD
				self._refreshing = False

	def _read(self) -> dict:
		memory = psutil.virtual_memory()
		cpu_percent = psutil.cpu_percent(None)
		cpu_value = cpu_percent if self._has_cpu_sample else None
		self._has_cpu_sample = True   # first reading establishes a baseline, not measured idle
		return {
			'hostname': socket.gethostname(),
			'cpu_percent': cpu_value,
			'cpu_temp': _cpu_temperature(),
			'load': [round(value, 2) for value in os.getloadavg()],
			'memory_percent': memory.percent,
			# percent 와 같은 기준 (psutil 의 used 는 total - free - 버퍼 - 캐시라 percent 와 맞지 않는다)
			'memory_used': memory.total - memory.available,
			'memory_total': memory.total,
			'disk_percent': psutil.disk_usage('/').percent,
			'uptime': round(time.time() - psutil.boot_time(), 1),
			'throttled': _throttled() if self._has_vcgencmd else None,
		}

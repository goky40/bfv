from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import Any


def rotate_file_if_large(path: Path, max_bytes: int = 4 * 1024 * 1024) -> bool:
    """Keep log files bounded on disk so multi-hour sessions never bloat storage."""
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".prev")
            if backup.exists():
                backup.unlink()
            path.replace(backup)
            return True
    except Exception:
        pass
    return False


class HealthMonitor:
    """
    Lightweight, zero-overhead runtime telemetry & future-bug tracker for BFV Overlay:
      - Captures all unhandled/caught exceptions to `logs/errors.jsonl` (auto-rotated at 2 MB)
      - Tracks live frame latency p50/p95, capture backend health, OCR errors, and auto-recoveries
      - Periodically writes `cache/health_status.json` so `doctor.bat` (or an engineer) can diagnose
        any issue in seconds without guessing!
    """

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir)
        self.logs_dir = self.base_dir / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.errors_path = self.logs_dir / "errors.jsonl"
        self.status_path = self.base_dir / "cache" / "health_status.json"
        self.status_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._started_at = time.time()
        self._last_flush = 0.0
        self._latencies: deque[float] = deque(maxlen=300)
        self._backends: Counter = Counter()
        self._error_counts: Counter = Counter()
        self._consecutive_loop_errors: int = 0
        self._recoveries: int = 0
        self._total_frames: int = 0
        self._last_heartbeat: float = time.time()
        self._last_error_summary: str = ""

        # Rotate oversized logs cleanly at startup
        rotate_file_if_large(self.errors_path, max_bytes=2 * 1024 * 1024)
        rotate_file_if_large(self.base_dir / "trace.log", max_bytes=5 * 1024 * 1024)
        rotate_file_if_large(self.base_dir / "overlay_events.jsonl", max_bytes=5 * 1024 * 1024)

    def install_global_hooks(self) -> None:
        """Install sys & threading exception hooks so NO crash ever disappears silently."""
        prev_sys_hook = sys.excepthook

        def _sys_hook(exc_type, exc_val, exc_tb) -> None:
            self.record_exception("main_thread", exc_val, tb=exc_tb)
            self.flush_status(force=True)
            if prev_sys_hook:
                prev_sys_hook(exc_type, exc_val, exc_tb)

        sys.excepthook = _sys_hook

        def _thread_hook(args: threading.ExceptHookArgs) -> None:
            tname = args.thread.name if args.thread else "unknown_thread"
            if args.exc_value is not None:
                self.record_exception(f"thread:{tname}", args.exc_value, tb=args.exc_traceback)
                self.flush_status(force=True)

        threading.excepthook = _thread_hook

    def record_frame(self, backend: str, elapsed_ms: float) -> None:
        now = time.time()
        with self._lock:
            self._total_frames += 1
            self._last_heartbeat = now
            self._consecutive_loop_errors = 0
            if backend:
                self._backends[backend] += 1
            if elapsed_ms > 0.0:
                self._latencies.append(float(elapsed_ms))
        if (now - self._last_flush) >= 15.0:
            self.flush_status(force=False)

    def record_recovery(self, reason: str) -> None:
        with self._lock:
            self._recoveries += 1
        self._append_error_record(
            {
                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "component": "watchdog_recovery",
                "type": "AutoRecovery",
                "message": reason,
                "traceback": "",
            }
        )

    def record_exception(
        self,
        component: str,
        exc: BaseException,
        tb: Any = None,
        extra: dict[str, Any] | None = None,
    ) -> int:
        """Log structured exception with compact traceback; returns consecutive error count for component."""
        tb_str = "".join(traceback.format_exception(type(exc), exc, tb or exc.__traceback__))
        # Keep last 1200 chars of traceback so logs stay crisp
        if len(tb_str) > 1200:
            tb_str = "...\n" + tb_str[-1200:]
        err_type = type(exc).__name__
        err_msg = str(exc)

        with self._lock:
            self._error_counts[f"{component}:{err_type}"] += 1
            if component == "capture_loop":
                self._consecutive_loop_errors += 1
            consec = self._consecutive_loop_errors
            self._last_error_summary = f"[{component}] {err_type}: {err_msg}"

        rec: dict[str, Any] = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "component": component,
            "type": err_type,
            "message": err_msg,
            "traceback": tb_str.strip(),
        }
        if extra:
            rec["extra"] = extra
        self._append_error_record(rec)
        return consec

    def _append_error_record(self, rec: dict[str, Any]) -> None:
        try:
            rotate_file_if_large(self.errors_path, max_bytes=2 * 1024 * 1024)
            with self.errors_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            lats = sorted(self._latencies)
            n = len(lats)
            p50 = lats[n // 2] if n else 0.0
            p95 = lats[min(n - 1, int(n * 0.95))] if n else 0.0
            mx = lats[-1] if n else 0.0
            return {
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "uptime_sec": round(time.time() - self._started_at, 1),
                "total_frames": self._total_frames,
                "latency_ms": {
                    "p50": round(p50, 1),
                    "p95": round(p95, 1),
                    "max": round(mx, 1),
                },
                "backends": dict(self._backends),
                "error_counts": dict(self._error_counts),
                "total_errors": sum(self._error_counts.values()),
                "recoveries": self._recoveries,
                "last_error": self._last_error_summary,
            }

    def flush_status(self, force: bool = False) -> None:
        now = time.time()
        if not force and (now - self._last_flush) < 12.0:
            return
        self._last_flush = now
        try:
            data = self.snapshot()
            tmp = self.status_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.status_path)
        except Exception:
            pass

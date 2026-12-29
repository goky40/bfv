from __future__ import annotations

import py_compile
import subprocess
import sys
import time
from pathlib import Path


def _watched_py_files(base_dir: Path) -> list[Path]:
    files: list[Path] = []
    main_py = base_dir / "main.py"
    if main_py.exists():
        files.append(main_py)
    bfv_dir = base_dir / "bfv"
    if bfv_dir.exists():
        files.extend(sorted(bfv_dir.rglob("*.py")))
    return files


def _snapshot_mtimes(base_dir: Path) -> dict[Path, float]:
    snap: dict[Path, float] = {}
    for p in _watched_py_files(base_dir):
        try:
            snap[p] = p.stat().st_mtime
        except OSError:
            pass
    return snap


def _compile_all_ok(files: list[Path]) -> tuple[bool, str]:
    for p in files:
        try:
            py_compile.compile(str(p), doraise=True)
        except Exception as exc:
            return False, f"{p.name}: {exc}"
    return True, ""


def _stop_child(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        # Use taskkill /T on Windows so .venv redirector stub + real Python child both exit cleanly
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            timeout=3.0,
            creationflags=0x08000000,
        )
        proc.wait(timeout=2.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def main() -> int:
    base_dir = Path(__file__).resolve().parent
    cmd = [sys.executable, str(base_dir / "main.py"), *sys.argv[1:]]
    silent_mode = (
        Path(sys.executable).name.lower() == "pythonw.exe"
        and "--debug" not in sys.argv
        and "--console" not in sys.argv
    )
    popen_kwargs: dict = {"cwd": str(base_dir)}
    if silent_mode:
        popen_kwargs["creationflags"] = 0x08000000

    print("[LiveRunner] Hot-Reload Supervisor active (edits to main.py / bfv/**/*.py auto-apply in ~1s)")
    last_snap = _snapshot_mtimes(base_dir)
    pending_change_since: float | None = None
    crash_timestamps: list[float] = []

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        while True:
            time.sleep(0.8)
            rc = proc.poll()
            if rc is not None:
                if rc == 0:
                    # User pressed F12 (clean quit) -> exit supervisor cleanly!
                    return 0
                now = time.monotonic()
                crash_timestamps = [t for t in crash_timestamps if (now - t) < 60.0]
                crash_timestamps.append(now)
                if len(crash_timestamps) >= 5:
                    print(f"[LiveRunner] Overlay crashed {len(crash_timestamps)} times in 60s (exit={rc}). Stopping.")
                    return rc
                print(f"[LiveRunner] Overlay exited unexpectedly (code={rc}) -> auto-restarting in 1.5s...")
                time.sleep(1.5)
                last_snap = _snapshot_mtimes(base_dir)
                pending_change_since = None
                proc = subprocess.Popen(cmd, **popen_kwargs)
                continue

            cur_snap = _snapshot_mtimes(base_dir)
            if cur_snap != last_snap:
                if pending_change_since is None:
                    pending_change_since = time.monotonic()
                last_snap = cur_snap
                continue

            if pending_change_since is not None and (time.monotonic() - pending_change_since) >= 1.0:
                pending_change_since = None
                ok, err = _compile_all_ok(list(cur_snap.keys()))
                if not ok:
                    print(f"[LiveRunner] Skipping reload until edit finishes cleanly ({err})")
                    continue
                print("\n[LiveRunner] ⚡ Code update verified -> seamlessly reloading overlay...")
                _stop_child(proc)
                proc = subprocess.Popen(cmd, **popen_kwargs)
    except KeyboardInterrupt:
        _stop_child(proc)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

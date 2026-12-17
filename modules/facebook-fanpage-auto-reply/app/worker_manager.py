# -*- coding: utf-8 -*-
"""Fast local single-instance background worker manager (zero external dependencies)."""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import resolve_runtime_python


STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001


def is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_file(app_root: Path) -> Path:
    return Path(app_root) / "worker.pid"


def _heartbeat_file(app_root: Path) -> Path:
    return Path(app_root) / "worker-heartbeat.json"


def read_worker_pid(app_root: Path) -> int:
    pf = _pid_file(app_root)
    if not pf.is_file():
        return 0
    try:
        return int(pf.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def get_worker_status(app_root: Path) -> dict[str, Any]:
    pid = read_worker_pid(app_root)
    running = is_pid_running(pid) if pid > 0 else False
    hb_path = _heartbeat_file(app_root)
    hb: dict[str, Any] = {}
    if hb_path.is_file():
        try:
            hb = json.loads(hb_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            hb = {}
    return {
        "running": running,
        "pid": pid if running else 0,
        "last_heartbeat": str(hb.get("updated_at") or ""),
        "last_cycle": hb.get("last_cycle") or {},
    }


def acquire_worker_lock(app_root: Path) -> bool:
    app_root = Path(app_root)
    app_root.mkdir(parents=True, exist_ok=True)
    existing = read_worker_pid(app_root)
    my_pid = os.getpid()
    if existing > 0 and existing != my_pid and is_pid_running(existing):
        return False
    _pid_file(app_root).write_text(f"{my_pid}\n", encoding="utf-8")
    write_heartbeat(app_root, {"status": "starting"})
    return True


def write_heartbeat(app_root: Path, last_cycle: dict[str, Any] | None = None) -> None:
    hb_path = _heartbeat_file(app_root)
    payload = {
        "pid": os.getpid(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "last_cycle": last_cycle or {},
    }
    try:
        tmp = hb_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, hb_path)
    except OSError:
        pass


def release_worker_lock(app_root: Path) -> None:
    pf = _pid_file(app_root)
    if read_worker_pid(app_root) == os.getpid():
        try:
            pf.unlink()
        except OSError:
            pass


def ensure_worker_running(app_root: Path) -> dict[str, Any]:
    if os.environ.get("EMTROLY_DISABLE_WORKER_SPAWN", "").strip() == "1":
        return get_worker_status(app_root)
    st = get_worker_status(app_root)
    if st["running"]:
        return st

    app_root = Path(app_root).resolve()
    cli_py = app_root / "app" / "cli.py"
    if not cli_py.is_file():
        cli_py = Path(__file__).resolve().parent / "cli.py"

    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    py_cmd = resolve_runtime_python()
    if len(py_cmd) >= 2 and py_cmd[-1] == "--run-python-script":
        cmd = [*py_cmd, str(cli_py), "--app-root", str(app_root), "run-loop"]
    else:
        cmd = [*py_cmd, "-X", "utf8", "-m", "app.cli", "--app-root", str(app_root), "run-loop"]

    proc = subprocess.Popen(
        cmd,
        cwd=str(cli_py.parent.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=(os.name != "nt"),
    )
    return {
        "running": True,
        "pid": proc.pid,
        "last_heartbeat": datetime.now(timezone.utc).isoformat(),
        "last_cycle": {"status": "spawned"},
    }


def stop_worker(app_root: Path) -> bool:
    pid = read_worker_pid(app_root)
    if pid <= 0 or not is_pid_running(pid):
        try:
            _pid_file(app_root).unlink()
        except OSError:
            pass
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
        if handle:
            try:
                kernel32.TerminateProcess(handle, 0)
            finally:
                kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        _pid_file(app_root).unlink()
    except OSError:
        pass
    return True

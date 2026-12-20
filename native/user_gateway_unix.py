"""Run the OpenClaw Gateway as a user process when systemd --user is unavailable."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time


PID_NAME = "user-gateway.pid.json"
STOP_NAME = "user-gateway.stop"
MANUAL_STOP_NAME = "user-gateway.manual-stop"
LOG_NAME = "user-gateway.log"
MANIFEST_NAME = "installer-instance.json"
CJS_NAME = "user-gateway.cjs"
HELPER_NAME = "user_gateway_unix.py"
CRON_MARKER = "# emtroly-user-gateway "


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_private(path: Path, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)


def _pid_alive(pid) -> bool:
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    try:
        os.kill(value, 0)
        return True
    except OSError:
        return False


def _cmdline(pid: int) -> str:
    proc = Path(f"/proc/{pid}/cmdline")
    if proc.is_file():
        try:
            return proc.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
        except OSError:
            return ""
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def load_manifest(root: Path) -> dict:
    path = Path(root) / MANIFEST_NAME
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("User gateway manifest is missing")
    data = _read_json(path)
    if not isinstance(data, dict):
        raise RuntimeError("User gateway manifest is invalid")
    return data


def uses_user_gateway(root: Path | str | None) -> bool:
    if not root:
        return False
    directory = Path(root)
    return (directory / CJS_NAME).is_file() and (directory / MANIFEST_NAME).is_file()


def write_manifest(root, home, node, cli_entry, profile, port, path_value) -> Path:
    root = Path(root)
    payload = {
        "mode": "user",
        "root": str(root),
        "home": str(home),
        "node": str(node),
        "cli_entry": str(cli_entry),
        "profile": str(profile),
        "port": int(port),
        "path": str(path_value),
    }
    target = root / MANIFEST_NAME
    _write_private(target, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return target


def install_files(root, source_native) -> None:
    root = Path(root)
    source_native = Path(source_native)
    for name in (CJS_NAME, HELPER_NAME):
        src = source_native / name
        if not src.is_file() or src.is_symlink():
            raise RuntimeError("User gateway helper is missing: " + name)
        shutil.copy2(src, root / name)
        os.chmod(root / name, 0o700)


def _record(root: Path) -> dict:
    path = root / PID_NAME
    if not path.is_file():
        return {}
    try:
        data = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _belongs(pid, root: Path, needle: str) -> bool:
    if not _pid_alive(pid):
        return False
    command = _cmdline(int(pid))
    return needle in command and str(root) in command


def start(root, wait_seconds=60) -> None:
    root = Path(root)
    manifest = load_manifest(root)
    node = Path(manifest["node"])
    cjs = root / CJS_NAME
    if not node.is_file() or not cjs.is_file():
        raise RuntimeError("User gateway runtime is missing")
    for name in (STOP_NAME, MANUAL_STOP_NAME):
        try:
            (root / name).unlink()
        except FileNotFoundError:
            pass
    subprocess.run(
        [str(node), str(cjs), "start"],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
        check=False,
    )
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if _health_ok(root, manifest):
            return
        time.sleep(1)
    raise RuntimeError("User gateway did not become healthy. Inspect user-gateway.log")


def stop(root, manual=True) -> None:
    root = Path(root)
    if manual:
        _write_private(root / MANUAL_STOP_NAME, "manual-stop\n")
    _write_private(root / STOP_NAME, "stop\n")
    record = _record(root)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        supervisor_alive = _belongs(record.get("supervisorPid"), root, CJS_NAME)
        gateway_alive = _pid_alive(record.get("pid"))
        if not supervisor_alive and not gateway_alive:
            break
        time.sleep(0.2)
        record = _record(root) or record
    for key, needle in (("supervisorPid", CJS_NAME), ("pid", "gateway")):
        pid = record.get(key)
        if _belongs(pid, root, needle) or (key == "pid" and _pid_alive(pid) and str(root) in _cmdline(int(pid))):
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
    time.sleep(0.3)
    record = _record(root) or record
    for key in ("supervisorPid", "pid"):
        pid = record.get(key)
        if _pid_alive(pid) and str(root) in _cmdline(int(pid)):
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass
    for name in (PID_NAME, STOP_NAME):
        try:
            (root / name).unlink()
        except FileNotFoundError:
            pass


def restart(root, wait_seconds=60) -> None:
    stop(root, manual=False)
    start(root, wait_seconds=wait_seconds)


def ensure(root) -> None:
    root = Path(root)
    if (root / MANUAL_STOP_NAME).is_file():
        return
    manifest = load_manifest(root)
    node = Path(manifest["node"])
    subprocess.run(
        [str(node), str(root / CJS_NAME), "ensure"],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
        check=False,
    )


def _health_ok(root: Path, manifest: dict) -> bool:
    node = str(manifest["node"])
    entry = str(manifest["cli_entry"])
    env = dict(os.environ)
    env.update({
        "HOME": str(manifest["home"]),
        "OPENCLAW_PROFILE": str(manifest["profile"]),
        "OPENCLAW_STATE_DIR": str(root),
        "OPENCLAW_CONFIG_PATH": str(root / "openclaw.json"),
        "OPENCLAW_WORKSPACE_DIR": str(root / "workspace"),
        "PATH": str(manifest.get("path") or env.get("PATH", "")),
    })
    try:
        result = subprocess.run(
            [node, entry, "gateway", "health", "--json"],
            cwd=str(root),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        return False
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return False
    return isinstance(payload, dict) and payload.get("ok") is True


def status(root) -> dict:
    root = Path(root)
    manifest = load_manifest(root)
    healthy = _health_ok(root, manifest)
    record = _record(root)
    return {
        "ok": healthy,
        "mode": "user",
        "port": manifest.get("port"),
        "pid": record.get("pid"),
        "supervisorPid": record.get("supervisorPid"),
    }


def _autostart_path(home: Path, profile: str) -> Path:
    return Path(home) / ".config/autostart" / f"OpenClaw-{profile}.desktop"


def install_autostart(root, home, profile) -> None:
    root = Path(root)
    home = Path(home)
    manifest = load_manifest(root)
    desktop_dir = home / ".config/autostart"
    desktop_dir.mkdir(parents=True, exist_ok=True)
    desktop = _autostart_path(home, profile)
    python = shutil.which("python3") or sys.executable
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name=OpenClaw Gateway ({profile})\n"
        "Comment=Keep the Em Tro Ly gateway running without systemd --user\n"
        f"Exec={python} {root / HELPER_NAME} ensure\n"
        "X-GNOME-Autostart-enabled=true\n"
        "Terminal=false\n",
        encoding="utf-8",
    )
    crontab = shutil.which("crontab")
    if not crontab:
        return
    marker = CRON_MARKER + profile
    line = f"@reboot {python} {root / HELPER_NAME} ensure {marker}\n"
    watch = f"*/2 * * * * {python} {root / HELPER_NAME} ensure {marker}\n"
    try:
        current = subprocess.run(
            [crontab, "-l"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        existing = current.stdout if current.returncode == 0 else ""
        kept = [row for row in existing.splitlines(True) if marker not in row]
        payload = "".join(kept) + line + watch
        subprocess.run(
            [crontab, "-"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def remove_autostart(home, profile) -> None:
    home = Path(home)
    desktop = _autostart_path(home, profile)
    try:
        if desktop.is_file() and not desktop.is_symlink():
            desktop.unlink()
    except OSError:
        pass
    crontab = shutil.which("crontab")
    if not crontab:
        return
    marker = CRON_MARKER + profile
    try:
        current = subprocess.run(
            [crontab, "-l"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if current.returncode != 0:
            return
        kept = [row for row in current.stdout.splitlines(True) if marker not in row]
        subprocess.run(
            [crontab, "-"],
            input="".join(kept),
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def install_and_start(root, home, node, cli_entry, profile, port, path_value, source_native, wait_seconds=60) -> None:
    write_manifest(root, home, node, cli_entry, profile, port, path_value)
    install_files(root, source_native)
    install_autostart(root, home, profile)
    start(root, wait_seconds=wait_seconds)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else ""
    root = Path(__file__).resolve().parent
    if action not in {"start", "stop", "restart", "ensure", "status"}:
        print("Usage: user_gateway_unix.py start|stop|restart|ensure|status", file=sys.stderr)
        return 2
    try:
        if action == "start":
            start(root)
        elif action == "stop":
            stop(root)
        elif action == "restart":
            restart(root)
        elif action == "ensure":
            ensure(root)
        else:
            payload = status(root)
            print(json.dumps(payload, ensure_ascii=False))
            return 0 if payload.get("ok") else 1
    except (OSError, RuntimeError, KeyError, ValueError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

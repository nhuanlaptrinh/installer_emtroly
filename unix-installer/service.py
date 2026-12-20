"""Install and verify the private gateway without replacing existing services."""

import getpass
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import time

from runtime import _run


def _populate_linux_user_bus_env(target_env: dict | None = None) -> dict:
    env = target_env if target_env is not None else os.environ
    if hasattr(os, "geteuid"):
        uid = os.geteuid()
        run_dir = Path(f"/run/user/{uid}")
        if not env.get("XDG_RUNTIME_DIR") and run_dir.is_dir():
            env["XDG_RUNTIME_DIR"] = str(run_dir)
        bus = run_dir / "bus"
        if not env.get("DBUS_SESSION_BUS_ADDRESS") and bus.exists():
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    return env


def ensure_linux_linger() -> bool:
    if platform.system() != "Linux":
        return True
    try:
        user = os.environ.get("USER") or getpass.getuser()
        if not user:
            return False
        linger_marker = Path("/var/lib/systemd/linger") / user
        if linger_marker.exists():
            return True
        loginctl = shutil.which("loginctl")
        if loginctl:
            subprocess.run(
                [loginctl, "enable-linger", user],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                check=False,
            )
        return linger_marker.exists()
    except Exception:
        return False


def check_linux_user_service():
    systemctl = shutil.which("systemctl")
    if not systemctl:
        raise RuntimeError("linux-user-service-unavailable")
    _populate_linux_user_bus_env(os.environ)
    try:
        result = subprocess.run([systemctl, "--user", "show-environment"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("linux-user-service-unavailable") from None
    if result.returncode != 0:
        raise RuntimeError("linux-user-service-unavailable")


def _json(node, entry, env, arguments):
    text = _run([node, entry, *arguments], env, 45, "Gateway verification")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise RuntimeError("Gateway returned invalid status") from None


def install_and_verify(node, entry, env, port, wait_seconds=90, enable_zalo=True, force_reinstall=False, has_telegram=True):
    if platform.system() == "Linux" and isinstance(env, dict):
        _populate_linux_user_bus_env(env)
        ensure_linux_linger()
    install_cmd = [node, entry, "gateway", "install"]
    if force_reinstall:
        install_cmd.append("--force")
    install_cmd.extend(["--port", str(port)])
    _run(install_cmd, env, 120, "Gateway service installation")
    _run([node, entry, "gateway", "restart" if force_reinstall else "start"], env, 120, "Gateway start")
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            health = _json(node, entry, env, ["gateway", "health", "--json"])
            loaded = set(health.get("plugins", {}).get("loaded") or [])
            if enable_zalo:
                required_plugins = {"zalouser", "telegram-zalo-owner-login"} if has_telegram else {"zalouser"}
            else:
                required_plugins = set()
            if health.get("ok") is True and required_plugins.issubset(loaded):
                break
        except RuntimeError:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Gateway or required plugins did not become healthy")
        time.sleep(2)
    if not enable_zalo or not has_telegram:
        return health
    inspection = _json(node, entry, env, ["plugins", "inspect", "telegram-zalo-owner-login", "--runtime", "--json"])
    plugin = inspection.get("plugin", {})
    tools = set(plugin.get("toolNames") or [])
    for tool in inspection.get("tools") or []:
        tools.update(tool.get("names") or [])
    if (plugin.get("status") != "loaded" or plugin.get("enabled") is not True or
            "telegram_zalo_login_qr" not in tools or
            not {"zaloqr", "zalostatus"}.issubset(set(inspection.get("commands") or []))):
        raise RuntimeError("Zalo commands were not registered")
    return health


def _gateway_ready(health, enable_zalo=True, has_telegram=True):
    if not isinstance(health, dict) or health.get("ok") is not True:
        return False
    if not enable_zalo:
        return True
    loaded = set((health.get("plugins") or {}).get("loaded") or [])
    required = {"zalouser", "telegram-zalo-owner-login"} if has_telegram else {"zalouser"}
    return required.issubset(loaded)


def ensure_gateway_healthy(node, entry, env, wait_seconds=30, enable_zalo=True, has_telegram=True):
    """Restart the existing gateway if needed and require a healthy JSON probe."""
    try:
        health = _json(node, entry, env, ["gateway", "health", "--json"])
        if _gateway_ready(health, enable_zalo=enable_zalo, has_telegram=has_telegram):
            return health
    except RuntimeError:
        pass
    try:
        _run([node, entry, "gateway", "restart"], env, 120, "Gateway restart")
    except RuntimeError:
        _run([node, entry, "gateway", "start"], env, 120, "Gateway start")
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            health = _json(node, entry, env, ["gateway", "health", "--json"])
            if _gateway_ready(health, enable_zalo=enable_zalo, has_telegram=has_telegram):
                return health
        except RuntimeError:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Gateway did not become healthy")
        time.sleep(2)

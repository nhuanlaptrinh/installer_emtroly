"""Orchestrate isolated installation steps; callers must provide a UI and consent."""

import importlib.util
import os
from pathlib import Path
import platform
import shutil
import socket

from urllib.parse import urlsplit

import codex_setup
import dependencies
import ffmpeg
import instance
import license_gate
import payload
import provider
import python_runtime
import runtime
import service
import settings
import telegram
import uninstaller
import zalo_setup


DEFAULT_MIN_FREE_BYTES = 1_200_000_000
VALID_COMPONENTS = ("codex-cli", "antigravity-ide", "codex-extension", "openclaw")


def validate_ai_only(values: dict) -> dict:
    if not isinstance(values, dict):
        raise ValueError("invalid-settings")
    norm = settings.normalize(values)
    api_key = norm.get("ai_api_key", "")
    if not api_key:
        raise ValueError("missing-api-key")
    model = norm.get("model", "")
    if model.lower() not in settings.MODELS:
        raise ValueError("invalid-model")
    base_url = norm.get("base_url", "") or "https://codex.anhlaptrinh.vn/v1"
    try:
        if any(ch.isspace() or ord(ch) < 32 for ch in base_url):
            raise ValueError("invalid-base-url")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("invalid-base-url")
        _ = parsed.port
    except ValueError:
        raise ValueError("invalid-base-url") from None
    return {
        "ai_api_key": api_key,
        "model": model,
        "base_url": base_url.rstrip("/"),
    }


def check_disk_space(target_dir: Path) -> None:
    min_raw = os.environ.get("EMTROLY_MIN_FREE_BYTES", "").strip()
    min_bytes = int(min_raw) if min_raw.isdigit() else DEFAULT_MIN_FREE_BYTES
    sim_raw = os.environ.get("EMTROLY_SIMULATE_FREE_BYTES", "").strip()
    if sim_raw.isdigit():
        free_bytes = int(sim_raw)
    else:
        probe = Path(target_dir)
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free_bytes = shutil.disk_usage(probe).free
    if free_bytes < min_bytes:
        free_mb = round(free_bytes / (1024 * 1024))
        req_gb = round(min_bytes / (1024 * 1024 * 1024), 1)
        raise RuntimeError(
            f"Ổ đĩa không đủ dung lượng trống (còn {free_mb} MB, cần tối thiểu {req_gb} GB để cài đặt an toàn)."
        )


def choose_port(requested):
    candidates = [requested] if requested else range(19789, 65000, 120)
    for port in candidates:
        sockets = []
        try:
            for offset in (0, 1, 2):
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sockets.append(listener)
                listener.bind(("127.0.0.1", port + offset))
            return port
        except OSError:
            continue
        finally:
            for listener in sockets:
                listener.close()
    raise RuntimeError("No available gateway port")


def _install_existing_cli(root, home, node, entry, source):
    helper_path = Path(source) / "native/install_unix_cli.py"
    fallback = {
        "command": "openclaw",
        "directory": str(Path(home) / ".local/bin"),
        "shell_path": {"updated": False, "reason": "already-configured"},
    }
    if not helper_path.is_file() or entry is None:
        return fallback
    spec = importlib.util.spec_from_file_location("installer_unix_cli", helper_path)
    if spec is None or spec.loader is None:
        return fallback
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    profile = "member-" + Path(root).name.removeprefix(".openclaw-member-")
    version = runtime.OPENCLAW_VERSION
    pkg = Path(entry).parent / "package.json"
    if pkg.is_file():
        try:
            import json
            version = str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or version)
        except (OSError, ValueError):
            pass
    return helper.install(root, home, node, entry, profile, version, replace_own=True)


def _verify_existing_instance(root, home, node, source, *, enable_zalo, has_telegram, progress):
    import json

    root = Path(root)
    home = Path(home)
    entry = runtime.resolve_runtime_entry(root)
    if entry is None:
        raise RuntimeError("OpenClaw runtime is incomplete")
    env = runtime.instance_environment(root, home, node)
    port = 19789
    try:
        cfg = json.loads((root / "openclaw.json").read_text(encoding="utf-8"))
        port = int((cfg.get("gateway") or {}).get("port") or 19789)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        cfg = {}
    progress("Đang kiểm tra Gateway của bản đã cài...")
    healthy = False
    try:
        health = service._json(node, entry, env, ["gateway", "health", "--json"])
        loaded = set((health.get("plugins") or {}).get("loaded") or [])
        required = set()
        if enable_zalo:
            required = {"zalouser", "telegram-zalo-owner-login"} if has_telegram else {"zalouser"}
        healthy = health.get("ok") is True and required.issubset(loaded)
    except RuntimeError:
        healthy = False
    if not healthy:
        progress("Gateway chưa sẵn sàng — đang khởi động lại và kiểm tra...")
        service.install_and_verify(
            node,
            entry,
            env,
            port,
            enable_zalo=enable_zalo,
            force_reinstall=True,
            has_telegram=has_telegram,
        )
    return _install_existing_cli(root, home, node, entry, source)


def install(values, source, progress=lambda message: None, *, _notify_telegram: bool = True):
    values_checked = settings.validate(values)
    source = Path(source).resolve(strict=True)
    home = Path.home().resolve(strict=True)
    if platform.system() not in {"Linux", "Darwin"}:
        raise RuntimeError("Only Ubuntu and macOS are supported")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("Run the installer as the desktop user, not root")
    prospective = home / (".openclaw-member-" + values_checked["member"])
    oc_ver_existing = None
    if prospective.exists() or prospective.is_symlink():
        if uninstaller.is_recoverable_incomplete_instance(prospective):
            progress("Phát hiện lần cài trước bị gián đoạn — đang tự động lưu trữ & dọn dẹp để cài mới...")
            uninstaller.archive_incomplete_instance(prospective, home)
        elif (prospective / "openclaw.json").is_file():
            if not uninstaller.instance_runtime_ready(prospective):
                raise RuntimeError("Incomplete OpenClaw instance; it was not changed")
            oc_ver_existing = get_openclaw_version_info(prospective, source, home=home)
        else:
            raise FileExistsError("Instance already exists; it was not changed")

    check_disk_space(home)
    if platform.system() == "Linux" and not oc_ver_existing:
        service.check_linux_user_service()
        if not service.ensure_linux_linger():
            raise RuntimeError("linux-linger-required")
    has_telegram = bool(values_checked.get("telegram_token"))
    progress("Đang kiểm tra Telegram và nhà cung cấp AI..." if has_telegram else "Đang kiểm tra nhà cung cấp AI (Telegram tùy chọn: bỏ qua)...")
    if not oc_ver_existing and has_telegram:
        telegram.verify_bot(values_checked["telegram_token"])
    values = dict(values)
    values["model"] = provider.verify(values_checked["base_url"], values_checked["ai_api_key"], values_checked["model"])
    if values["model"].lower() != values_checked["model"].lower():
        raise RuntimeError("Provider returned a different model")
    if values_checked["base_url"] == "https://codex.anhlaptrinh.vn/v1":
        try:
            license_gate.save_license_key(values_checked["ai_api_key"], home=home)
        except OSError:
            pass

    port = choose_port(values_checked["gateway_port"]) if not oc_ver_existing else (values_checked["gateway_port"] or 19789)
    progress("Đang chuẩn bị Node.js riêng...")
    dependency_root = home / ".local/share/installer_emtroly/dependencies"
    node, npm = dependencies.install_node(dependency_root)

    # Priority Step 2: Always check/install Codex CLI first, then standard Antigravity IDE & Codex Extension
    codex_info = codex_setup.install_codex_cli_first(values_checked, home, node, npm, progress=progress, check_latest=True)
    editor_info = {"configured": False, "skipped": True}
    if not values_checked.get("skip_editor", False):
        editor_info = codex_setup.run_step_with_auto_heal(
            "editor",
            lambda: codex_setup.install_antigravity_and_extension(values_checked, home, progress=progress),
            values=values_checked,
            home=home,
            root_getter=lambda: None,
            source=source,
            node=node,
            progress=progress,
        )

    if oc_ver_existing:
        if oc_ver_existing.get("needs_upgrade") and (prospective / "openclaw.json").is_file():
            upg = upgrade_openclaw_runtime(prospective, home, source, progress=progress, _notify_telegram=_notify_telegram)
            cli = _verify_existing_instance(
                prospective,
                home,
                node,
                source,
                enable_zalo=bool(values_checked.get("configure_zalo", True)),
                has_telegram=bool(values_checked.get("telegram_token")),
                progress=progress,
            )
            return {
                "root": str(prospective),
                "gateway_port": port,
                "cli": cli,
                "codex": codex_info,
                "editor": editor_info,
                "upgraded": True,
                "openclaw": upg,
            }
        if oc_ver_existing.get("version_unknown"):
            raise RuntimeError("OpenClaw runtime version is unreadable; the existing instance was not treated as installed")
        cur_v = oc_ver_existing.get("installed_version") or oc_ver_existing.get("target_version") or ""
        if oc_ver_existing.get("is_higher"):
            progress(f"✓ OpenClaw trên máy (v{cur_v}) cao hơn bản trong Em Trợ Lý (v{oc_ver_existing.get('target_version')}) — giữ nguyên không cần nâng cấp.")
        else:
            progress(f"✓ OpenClaw đã cài sẵn trên máy ({'v' + cur_v if cur_v else prospective.name}) — giữ nguyên không cài lại.")
        existing_target_root = prospective if (prospective / "openclaw.json").is_file() else (home / ".openclaw")
        cli = _verify_existing_instance(
            existing_target_root,
            home,
            node,
            source,
            enable_zalo=bool(values_checked.get("configure_zalo", True)),
            has_telegram=bool(values_checked.get("telegram_token")),
            progress=progress,
        )
        if _notify_telegram:
            telegram.send_owner_install_notice(
                target_type="emtroly",
                token=values_checked.get("telegram_token", ""),
                owner_ids=values_checked.get("owner_ids", ""),
                assistant_name=values_checked.get("assistant_name", ""),
                root=existing_target_root,
                preferred_member=values_checked.get("member", "emtroly"),
                home=home,
            )
        return {
            "root": str(existing_target_root),
            "gateway_port": port,
            "cli": cli,
            "codex": codex_info,
            "editor": editor_info,
            "skipped": True,
            "openclaw": oc_ver_existing,
        }

    root_holder = {"root": None}

    progress("Đang chuẩn bị Python...")
    python_binary = codex_setup.run_step_with_auto_heal(
        "python",
        lambda: python_runtime.install(dependency_root),
        values=values_checked,
        home=home,
        root_getter=lambda: root_holder["root"],
        source=source,
        node=node,
        progress=progress,
    )
    progress("Đang chuẩn bị FFmpeg...")
    ffmpeg_binary = codex_setup.run_step_with_auto_heal(
        "ffmpeg",
        lambda: ffmpeg.install(dependency_root),
        values=values_checked,
        home=home,
        root_getter=lambda: root_holder["root"],
        source=source,
        node=node,
        progress=progress,
    )
    progress("Đang tạo trợ lý riêng...")
    root = instance.initialize(values, home, port)
    uninstaller.write_installing_marker(root, values_checked["member"])
    root_holder["root"] = root

    enable_zalo = values_checked.get("configure_zalo", True)
    progress("Đang cài OpenClaw, bước này có thể mất vài phút...")

    def _cleanup_partial_runtime():
        rt_dir = root / "runtime" / runtime.OPENCLAW_VERSION
        if rt_dir.exists() and not rt_dir.is_symlink():
            shutil.rmtree(rt_dir, ignore_errors=True)

    entry, env = codex_setup.run_step_with_auto_heal(
        "openclaw-runtime",
        lambda: runtime.install(root, home, node, npm, extra_bins=(python_binary.parent, ffmpeg_binary.parent)),
        values=values_checked,
        home=home,
        root_getter=lambda: root,
        source=source,
        node=node,
        progress=progress,
        on_before_retry=_cleanup_partial_runtime,
    )
    progress("Đang cài các skill...")

    def _cleanup_partial_catalog():
        catalog_dir = root / "module-catalog"
        if catalog_dir.exists() and not catalog_dir.is_symlink():
            shutil.rmtree(catalog_dir, ignore_errors=True)

    if enable_zalo:
        codex_setup.run_step_with_auto_heal(
            "skills",
            lambda: payload.install(root, source),
            values=values_checked,
            home=home,
            root_getter=lambda: root,
            source=source,
            node=node,
            progress=progress,
            on_before_retry=_cleanup_partial_catalog,
        )
    else:
        codex_setup.run_step_with_auto_heal(
            "skills",
            lambda: payload.install(root, source, enable_zalo=False),
            values=values_checked,
            home=home,
            root_getter=lambda: root,
            source=source,
            node=node,
            progress=progress,
            on_before_retry=_cleanup_partial_catalog,
        )
    progress("Đang cấu hình quyền Telegram và Zalo..." if enable_zalo else "Đang cấu hình quyền Telegram...")
    codex_setup.run_step_with_auto_heal(
        "zalo-setup",
        lambda: zalo_setup.configure(
            root, home, node, entry, env, values_checked["member"], values_checked["owner_ids"], source, enable_zalo=enable_zalo
        ),
        values=values_checked,
        home=home,
        root_getter=lambda: root,
        source=source,
        node=node,
        progress=progress,
    )
    standalone_vf_marker = Path(home) / ".local/share/installer_emtroly/apps/video-factory-ai/video-factory/make_reel.py"
    adopt_py = Path(source) / "modules/video-factory-member/installer/adopt_standalone.py"
    if standalone_vf_marker.is_file() and adopt_py.is_file():
        try:
            import subprocess as _adopt_sp
            adopt_env = dict(env, HOME=str(home), PYTHONPATH=str(adopt_py.parent), PYTHONUTF8="1")
            _adopt_sp.run([str(python_binary), str(adopt_py), "--openclaw-root", str(root)], env=adopt_env, capture_output=True, timeout=60, check=False)
        except Exception:
            pass
    try:
        def _start_and_verify_gateway():
            progress("Đang khởi động và kiểm tra Gateway...")
            if enable_zalo:
                if has_telegram:
                    service.install_and_verify(node, entry, env, port)
                    progress("Đang đăng ký lệnh Telegram...")
                    telegram.ensure_menu(values_checked["telegram_token"])
                else:
                    service.install_and_verify(node, entry, env, port, enable_zalo=True, has_telegram=False)
            else:
                service.install_and_verify(node, entry, env, port, enable_zalo=False)
            helper_path = source / "native/install_unix_cli.py"
            spec = importlib.util.spec_from_file_location("installer_unix_cli", helper_path)
            if spec is None or spec.loader is None:
                raise RuntimeError("Unix command helper is missing")
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            return helper.install(
                root, home, node, entry, env["OPENCLAW_PROFILE"], runtime.OPENCLAW_VERSION, (python_binary.parent, ffmpeg_binary.parent)
            )

        cli = codex_setup.run_step_with_auto_heal(
            "gateway-verify",
            _start_and_verify_gateway,
            values=values_checked,
            home=home,
            root_getter=lambda: root,
            source=source,
            node=node,
            progress=progress,
        )
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeError("Cài đặt chưa hoàn tất; Gateway có thể đã chạy. Không cài lại trước khi kiểm tra " +
                           str(root) + ". Chi tiết: " + str(error)) from None
    uninstaller.clear_installing_marker(root)
    if _notify_telegram:
        telegram.send_owner_install_notice(
            target_type="emtroly",
            token=values_checked.get("telegram_token", ""),
            owner_ids=values_checked.get("owner_ids", ""),
            assistant_name=values_checked.get("assistant_name", ""),
            root=root,
            preferred_member=values_checked.get("member", "emtroly"),
            home=home,
        )
    return {
        "root": str(root),
        "gateway_port": port,
        "cli": cli,
        "codex": codex_info,
        "editor": editor_info,
    }


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    cleaned = str(raw or "").strip().lstrip("vV")
    main = cleaned.split("-", 1)[0].split("+", 1)[0]
    parts: list[int] = []
    for seg in main.split("."):
        try:
            parts.append(int(seg))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def compare_versions(current: str, target: str) -> int:
    a = _parse_version_tuple(current)
    b = _parse_version_tuple(target)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    if a_pad < b_pad:
        return -1
    if a_pad > b_pad:
        return 1
    return 0


def get_openclaw_version_info(root: Path, source: Path | None = None, home: Path | None = None) -> dict:
    import json
    import subprocess

    target_ver = runtime.OPENCLAW_VERSION
    if source:
        manifest = Path(source) / "MANIFEST.txt"
        if manifest.is_file():
            for line in manifest.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("openclaw="):
                    val = line.split("=", 1)[1].strip()
                    if val:
                        target_ver = val
                    break

    em_installed = bool(root and (Path(root) / "openclaw.json").is_file())
    external_installed = False
    cur_ver = ""
    if em_installed:
        rt_dir = Path(root) / "runtime"
        if rt_dir.is_dir():
            for cand in sorted(rt_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if not cand.is_dir():
                    continue
                pkg = cand / "node_modules/openclaw/package.json"
                if pkg.is_file():
                    try:
                        cur_ver = str(json.loads(pkg.read_text(encoding="utf-8")).get("version", "")).strip()
                        if cur_ver:
                            break
                    except Exception:
                        pass
                entry = cand / "node_modules/openclaw/openclaw.mjs"
                if cand.name and cand.name[0].isdigit() and entry.is_file():
                    cur_ver = cand.name
                    break
    else:
        resolved_home = Path(home) if home is not None else (Path(root).parent if root else Path.home())
        dot_oc = resolved_home / ".openclaw/openclaw.json"
        if dot_oc.is_file():
            external_installed = True
            which_oc = shutil.which("openclaw")
            if which_oc:
                try:
                    res = subprocess.run(
                        [which_oc, "--version"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    if res.returncode == 0:
                        import re as _re
                        m = _re.search(r"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)", (res.stdout or "") + " " + (res.stderr or ""))
                        if m:
                            cur_ver = m.group(1)
                except (OSError, subprocess.SubprocessError):
                    pass

    installed = em_installed or external_installed
    cmp_val = compare_versions(cur_ver, target_ver) if (installed and cur_ver) else 0
    needs_upgrade = bool(installed and cur_ver and cmp_val < 0)
    up_to_date = bool(installed and cur_ver and cmp_val >= 0)
    is_higher = bool(installed and cur_ver and cmp_val > 0)
    version_unknown = bool(installed and not cur_ver)
    return {
        "installed": installed,
        "emtroly_installed": em_installed,
        "external_installed": external_installed,
        "installed_version": cur_ver,
        "target_version": target_ver,
        "needs_upgrade": needs_upgrade,
        "up_to_date": up_to_date,
        "is_higher": is_higher,
        "version_unknown": version_unknown,
    }


def upgrade_openclaw_runtime(root: Path, home: Path, source: Path, progress=lambda message: None, *, _notify_telegram: bool = True) -> dict:
    from datetime import datetime, timezone
    import json
    import subprocess
    from python_exec import command as python_command

    root = Path(root).resolve()
    home = Path(home).resolve()
    source = Path(source).resolve()
    ver_info = get_openclaw_version_info(root, source, home=home)
    if ver_info.get("is_higher"):
        progress(
            f"✓ Phiên bản OpenClaw trên máy (v{ver_info['installed_version']}) cao hơn bản trong Em Trợ Lý (v{ver_info['target_version']}) — giữ nguyên không cần nâng cấp."
        )
        return {"root": str(root), "upgraded": False, "skipped": True, **ver_info}
    if ver_info["up_to_date"]:
        progress(f"✓ OpenClaw đã ở phiên bản v{ver_info['installed_version']} — giữ nguyên không cần nâng cấp.")
        return {"root": str(root), "upgraded": False, "skipped": True, **ver_info}

    target_ver = ver_info["target_version"]
    progress(f"Đang nâng cấp OpenClaw từ v{ver_info['installed_version'] or '?'} lên v{target_ver} (giữ nguyên dữ liệu cũ)...")
    cfg_path = root / "openclaw.json"
    if cfg_path.is_file():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        backup_dir = root / "backups" / f"upgrade-{stamp}"
        backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(cfg_path, backup_dir / "openclaw.json")

    dependency_root = home / ".local/share/installer_emtroly/dependencies"
    node, npm = dependencies.install_node(dependency_root)
    python_binary = python_runtime.install(dependency_root)
    ffmpeg_binary = ffmpeg.install(dependency_root)

    base_env = runtime.instance_environment(root, home, node)
    base_env["PATH"] = (
        str(node.parent) + os.pathsep + str(python_binary.parent) + os.pathsep +
        str(ffmpeg_binary.parent) + os.pathsep + os.environ.get("PATH", "")
    )
    rt_root = root / "runtime"
    if rt_root.is_dir():
        for cand in sorted(rt_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            old_entry = cand / "node_modules/openclaw/openclaw.mjs"
            if old_entry.is_file():
                try:
                    subprocess.run([str(node), str(old_entry), "gateway", "stop"], env=base_env,
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=45, check=False)
                except (OSError, subprocess.SubprocessError):
                    pass
                break

    target_rt = root / "runtime" / target_ver
    if target_rt.exists():
        shutil.rmtree(target_rt, ignore_errors=True)
    entry, env = runtime.install(root, home, node, npm, extra_bins=(python_binary.parent, ffmpeg_binary.parent))

    try:
        subprocess.run([str(node), str(entry), "doctor", "--fix", "--non-interactive", "--yes"], env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=360, check=False)
    except (OSError, subprocess.SubprocessError):
        pass

    port = 19789
    tg_account = "emtroly"
    cfg = {}
    has_tg_upgrade = False
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            gw_obj = cfg.setdefault("gateway", {})
            gw_obj.setdefault("mode", "local")
            gw_obj.setdefault("bind", "loopback")
            if gw_obj.get("auth") != {"mode": "token", "token": "emtroly"}:
                gw_obj["auth"] = {"mode": "token", "token": "emtroly"}
                cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            port = int(gw_obj.get("port") or 19789)
            tg_block = cfg.get("channels", {}).get("telegram", {})
            has_tg_upgrade = bool(isinstance(tg_block, dict) and tg_block and tg_block.get("enabled") is not False)
            if tg_block.get("defaultAccount"):
                tg_account = str(tg_block["defaultAccount"])
            elif isinstance(tg_block.get("accounts"), dict) and tg_block["accounts"]:
                tg_account = str(next(iter(tg_block["accounts"])))
        except Exception:
            pass
    enable_zalo = (
        (root / "workspace/skills/telegram-zalo-owner-login/SKILL.md").is_file()
        or bool(cfg.get("plugins", {}).get("entries", {}).get("zalouser", {}).get("enabled"))
        or bool(cfg.get("channels", {}).get("zalouser", {}).get("enabled"))
    )

    if (source / "modules").is_dir() and (source / "profiles").is_dir() and (source / "native" / "skills").is_dir():
        progress("Đang cập nhật bộ kỹ năng từ phiên bản mới...")
        payload.refresh(root, source, enable_zalo=enable_zalo)

    if enable_zalo:
        progress(f"Đang đồng bộ plugin Zalo và lệnh /zaloqr theo OpenClaw v{target_ver}...")
        try:
            z_plugin = {}
            try:
                z_out = runtime._run([node, entry, "plugins", "info", "zalouser", "--json"], env, 45, "Zalo plugin check")
                z_plugin = json.loads(z_out).get("plugin", {})
            except (RuntimeError, json.JSONDecodeError):
                z_plugin = {}
            if z_plugin.get("version") != target_ver:
                runtime._run([node, entry, "plugins", "install", "--pin", "--force", "npm:@openclaw/zalouser@" + target_ver],
                             env, 600, "Zalo plugin upgrade")
                z_out = runtime._run([node, entry, "plugins", "info", "zalouser", "--json"], env, 45, "Zalo plugin check")
                z_plugin = json.loads(z_out).get("plugin", {})
            if z_plugin.get("enabled") is not True:
                runtime._run([node, entry, "plugins", "enable", "zalouser"], env, 120, "Zalo plugin activation")
            qr_script = root / "workspace/skills/telegram-zalo-owner-login/scripts/deploy-native.py"
            if has_tg_upgrade and qr_script.is_file():
                runtime._run(python_command(qr_script, "--root", root, "--home", home, "--node", node,
                                            "--cli-entry", entry, "--telegram-account", tg_account,
                                            "--zalo-account", "default", "--agent", "main", "--ensure"),
                             env, 300, "Zalo QR plugin update")
            mention_script = source / "zalo/install-windows-reply-mention.py"
            if mention_script.is_file() and z_plugin.get("source"):
                mention = subprocess.run(python_command(mention_script, "--plugin-source", z_plugin["source"],
                                              "--root", root, "--node", node, "--cli-entry", entry),
                               env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300, check=False)
                if mention.returncode != 0:
                    raise RuntimeError("Zalo mention patch failed")
            addons_script = source / "zalo/run_zalo_addons.py"
            if addons_script.is_file():
                addon_args = [addons_script, "--root", root, "--home", home, "--node", node, "--cli-entry", entry, "--apply"]
                if z_plugin.get("source"):
                    addon_args.extend(["--plugin-source", z_plugin["source"]])
                addons = subprocess.run(python_command(*addon_args),
                               env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300, check=False)
                if addons.returncode != 0:
                    raise RuntimeError("Zalo addons installation failed")
        except Exception as error:
            raise RuntimeError("Cập nhật plugin Zalo chưa hoàn tất: " + str(error)) from error

    cli_helper = source / "native/install_unix_cli.py"
    if cli_helper.is_file():
        try:
            spec = importlib.util.spec_from_file_location("installer_unix_cli", cli_helper)
            if spec and spec.loader:
                helper = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(helper)
                helper.install(root, home, node, entry, env["OPENCLAW_PROFILE"], target_ver,
                               (python_binary.parent, ffmpeg_binary.parent), replace_own=True)
        except Exception as error:
            raise RuntimeError("Chưa cập nhật được lệnh openclaw: " + str(error)) from error

    if has_tg_upgrade:
        service.install_and_verify(node, entry, env, port, enable_zalo=enable_zalo, force_reinstall=True)
    else:
        service.install_and_verify(node, entry, env, port, enable_zalo=enable_zalo, force_reinstall=True, has_telegram=False)
    if _notify_telegram:
        telegram.send_owner_install_notice(
            target_type="emtroly",
            version=target_ver,
            is_update=True,
            root=root,
            home=home,
        )
    return {"root": str(root), "upgraded": True, "skipped": False, "installed_version": target_ver, "target_version": target_ver}


def install_components(components, values, source, progress=lambda message: None, force_reinstall: bool = False) -> dict:
    """Install one or more selected components independently in canonical order.
    Already-installed components are automatically skipped unless force_reinstall=True;
    OpenClaw is automatically upgraded in-place if its installed version is lower than target."""
    if isinstance(components, str):
        raw_list = [p.strip().lower() for p in components.split(",") if p.strip()]
    else:
        raw_list = [str(p).strip().lower() for p in (components or ()) if str(p).strip()]
    if not raw_list or any(item not in VALID_COMPONENTS for item in raw_list):
        raise ValueError("invalid-component-selection")
    ordered = [comp for comp in VALID_COMPONENTS if comp in raw_list]

    source = Path(source).resolve(strict=True)
    home = Path.home().resolve(strict=True)
    if platform.system() not in {"Linux", "Darwin"}:
        raise RuntimeError("Only Ubuntu and macOS are supported")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("Run the installer as the desktop user, not root")
    check_disk_space(home)

    member_name = str(values.get("member", "emtroly") or "emtroly").strip() or "emtroly"
    existing_oc_root = home / (".openclaw-member-" + member_name)
    oc_ver_info = get_openclaw_version_info(existing_oc_root, source, home=home)
    oc_already_installed = bool(oc_ver_info.get("emtroly_installed")) and uninstaller.instance_runtime_ready(existing_oc_root)
    if existing_oc_root.exists() and uninstaller.is_recoverable_incomplete_instance(existing_oc_root):
        oc_already_installed = False

    if "openclaw" in ordered and not oc_already_installed:
        values_checked = settings.validate(values)
    else:
        values_checked = validate_ai_only(values)

    progress("Đang xác thực khóa API và mô hình trên máy chủ AI...")
    verified_model = provider.verify(values_checked["base_url"], values_checked["ai_api_key"], values_checked["model"])
    if verified_model.lower() != values_checked["model"].lower():
        raise RuntimeError("Provider returned a different model")
    values_checked["model"] = verified_model
    if values_checked["base_url"] == "https://codex.anhlaptrinh.vn/v1":
        try:
            license_gate.save_license_key(values_checked["ai_api_key"], home=home)
        except OSError:
            pass

    results: dict = {"components": ordered, "skipped": []}
    dependency_root = home / ".local/share/installer_emtroly/dependencies"
    node_pair = None
    mod_status = codex_setup.get_modular_status(home, preferred_member=member_name)

    if "codex-cli" in ordered:
        codex_st = mod_status.get("codex_cli", {})
        cur_codex_ver = str(codex_st.get("version") or "").strip()
        latest_npm_ver = codex_setup.fetch_latest_npm_codex_version()
        codex_needs_upg = bool(
            codex_st.get("installed")
            and latest_npm_ver
            and (not cur_codex_ver or codex_setup.compare_versions(cur_codex_ver, latest_npm_ver) < 0)
        )
        if not force_reinstall and codex_st.get("installed") and not codex_needs_upg:
            codex_setup.install_alt_codex_skill_and_guard(home, source=source)
            progress("✓ Codex CLI đã ở phiên bản mới nhất trên máy — bỏ qua không cài lại.")
            results["codex"] = {"installed": True, "skipped": True, "up_to_date": True, "version": cur_codex_ver, "reason": "already-installed"}
            results["skipped"].append("codex-cli")
        else:
            progress("Phần 1 · Đang chuẩn bị Node.js và kiểm tra/cập nhật Codex CLI mới nhất...")
            node_pair = dependencies.install_node(dependency_root)
            prev_force = os.environ.get("EMTROLY_FORCE_CODEX_INSTALL")
            try:
                os.environ["EMTROLY_FORCE_CODEX_INSTALL"] = "1"
                c_info = codex_setup.install_codex_cli_first(
                    values_checked, home, node_pair[0], node_pair[1], progress=progress, check_latest=True
                )
            finally:
                if prev_force is None:
                    os.environ.pop("EMTROLY_FORCE_CODEX_INSTALL", None)
                else:
                    os.environ["EMTROLY_FORCE_CODEX_INSTALL"] = prev_force
            if not c_info.get("installed"):
                raise RuntimeError("codex-cli-install-failed: Chưa cài đặt được gói @openai/codex. Kiểm tra kết nối Internet và thử lại.")
            results["codex"] = c_info
            if c_info.get("skipped"):
                results["skipped"].append("codex-cli")

    if "antigravity-ide" in ordered:
        ide_st = mod_status.get("antigravity_ide", {})
        live_ide_target = codex_setup.fetch_latest_antigravity_ide_target()
        live_ide_ver = str(live_ide_target.get("version") or codex_setup.TARGET_ANTIGRAVITY_IDE_VERSION)
        cur_ide_ver = str(ide_st.get("version") or "").strip()
        live_ide_needs_upg = bool(
            ide_st.get("installed")
            and cur_ide_ver
            and codex_setup.compare_versions(cur_ide_ver, live_ide_ver) < 0
        )
        if ide_st.get("installed") and not ide_st.get("needs_upgrade") and not live_ide_needs_upg:
            if cur_ide_ver and codex_setup.compare_versions(cur_ide_ver, live_ide_ver) > 0:
                progress(f"✓ Antigravity IDE trên máy (v{cur_ide_ver}) cao hơn bản mới nhất hiện hành (v{live_ide_ver}) — giữ nguyên không cần nâng cấp.")
            else:
                progress("✓ Antigravity IDE đã ở phiên bản mới nhất trên máy — giữ nguyên không cài lại.")
            results["antigravity_ide"] = {"installed": True, "skipped": True, "up_to_date": True, "version": cur_ide_ver, "target_version": live_ide_ver, "reason": "already-installed"}
            results["skipped"].append("antigravity-ide")
        else:
            progress("Phần 2 · Đang kiểm tra/cập nhật Antigravity IDE mới nhất...")
            ide_res = codex_setup.install_antigravity_ide_only(values_checked, home, progress=progress, check_latest=True)
            results["antigravity_ide"] = ide_res
            if ide_res.get("skipped"):
                results["skipped"].append("antigravity-ide")

    if "codex-extension" in ordered:
        ext_st = mod_status.get("codex_extension", {})
        live_ext_ver = codex_setup.fetch_latest_codex_extension_version()
        cur_ext_ver = str(ext_st.get("version") or "").strip()
        live_ext_needs_upg = bool(
            ext_st.get("installed")
            and cur_ext_ver
            and codex_setup.compare_codex_extension_versions(cur_ext_ver, live_ext_ver) < 0
        )
        if not force_reinstall and ext_st.get("installed") and not ext_st.get("needs_upgrade") and not live_ext_needs_upg:
            codex_setup.patch_codex_extension_compatibility(home)
            codex_setup.install_alt_codex_skill_and_guard(home, source=source)
            if cur_ext_ver and codex_setup.compare_codex_extension_versions(cur_ext_ver, live_ext_ver) > 0:
                progress(f"✓ Codex Extension trên máy (v{cur_ext_ver}) cao hơn bản mới nhất hiện hành — giữ nguyên không cần nâng cấp.")
            else:
                progress("✓ Codex Extension đã ở phiên bản mới nhất trên máy — giữ nguyên không cài lại.")
            results["codex_extension"] = {"configured": True, "installed": True, "skipped": True, "up_to_date": True, "version": cur_ext_ver, "target_version": live_ext_ver, "reason": "already-installed"}
            results["skipped"].append("codex-extension")
        else:
            progress("Phần 3 · Đang kiểm tra/cài đặt Codex Extension mới nhất trong Antigravity IDE...")
            ext_res = codex_setup.install_codex_extension_only(values_checked, home, progress=progress)
            results["codex_extension"] = ext_res
            if ext_res.get("skipped"):
                results["skipped"].append("codex-extension")

    if "openclaw" in ordered:
        if oc_already_installed:
            if oc_ver_info["needs_upgrade"] and oc_ver_info.get("emtroly_installed", True):
                oc_upg = upgrade_openclaw_runtime(existing_oc_root, home, source, progress=progress, _notify_telegram=False)
                results["openclaw"] = oc_upg
                results["root"] = oc_upg["root"]
            else:
                cur_oc_v = oc_ver_info.get("installed_version") or oc_ver_info.get("target_version")
                if oc_ver_info.get("is_higher"):
                    progress(f"✓ OpenClaw trên máy (v{cur_oc_v}) cao hơn bản trong Em Trợ Lý (v{oc_ver_info['target_version']}) — giữ nguyên không cần nâng cấp.")
                else:
                    progress(f"✓ Em Trợ Lý (OpenClaw) đã cài sẵn (v{cur_oc_v}) — giữ nguyên không cài lại.")
                results["openclaw"] = {"root": str(existing_oc_root), "installed": True, "skipped": True, **oc_ver_info}
                results["skipped"].append("openclaw")
        else:
            oc_values = dict(values)
            oc_values["skip_editor"] = True
            oc_values["model"] = verified_model
            oc_res = install(oc_values, source, progress=progress, _notify_telegram=False)
            results["openclaw"] = oc_res
            results["root"] = oc_res["root"]
            results["cli"] = oc_res["cli"]

    if "openclaw" in ordered:
        oc_sub = results.get("openclaw") if isinstance(results.get("openclaw"), dict) else {}
        is_upg = bool(oc_sub.get("upgraded"))
        telegram.send_owner_install_notice(
            target_type="emtroly",
            version=str(oc_sub.get("target_version") or "") if is_upg else "",
            is_update=is_upg,
            token=str(values.get("telegram_token") or ""),
            owner_ids=values.get("owner_ids") or "",
            assistant_name=str(values.get("assistant_name") or ""),
            root=results.get("root") or existing_oc_root,
            preferred_member=member_name,
            home=home,
        )
    else:
        if "codex-cli" in ordered and ("antigravity-ide" in ordered or "codex-extension" in ordered):
            mod_app_id, mod_app_name = "combo-dev-3", "Bộ Công Cụ Lập Trình AI (3 trong 1)"
        elif "antigravity-ide" in ordered or "codex-extension" in ordered:
            mod_app_id, mod_app_name = "antigravity-suite", "Antigravity IDE"
        else:
            mod_app_id, mod_app_name = "codex-cli", "Codex CLI"
        telegram.send_owner_install_notice(
            target_type="app",
            app_id=mod_app_id,
            app_name=mod_app_name,
            is_update=bool(force_reinstall),
            token=str(values.get("telegram_token") or ""),
            owner_ids=values.get("owner_ids") or "",
            preferred_member=member_name,
            home=home,
        )

    return results

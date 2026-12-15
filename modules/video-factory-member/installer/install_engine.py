# -*- coding: utf-8 -*-
"""7-step installation engine with automatic Codex self-healing & rollback."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from codex_healer import auto_heal, redact_secrets
from openclaw_detect import OpenClawEnv, detect_openclaw, standalone_state_dir
from openclaw_merge import _load_shared_telegram_access, grant_exec_approvals, merge_openclaw_config, restore_latest_backup

STEPS = [
    "Kiểm tra OpenClaw & sao lưu cấu hình",
    "Kiểm tra môi trường (Python 3.12, Node.js, FFmpeg)",
    "Cài đặt Video Factory & bộ skill OpenClaw",
    "Cài thư viện Python (.venv) & HyperFrames",
    "Ghép cấu hình OpenClaw & cấp quyền toàn phần",
    "Kiểm tra hợp lệ & khởi động lại Gateway",
    "Xác nhận bot đã sẵn sàng nhận lệnh",
]


@dataclass
class InstallOptions:
    env: OpenClawEnv
    mode: str = "separate_bot"  # "separate_bot" | "existing_bot"
    bot_token: str = ""
    owner_ids: List[str] = None
    group_ids: List[str] = None
    api_key: str = ""
    pixabay_key: str = ""
    enable_codex_heal: bool = True
    # Optional brand logo
    brand_logo_enabled: bool = False
    brand_logo_path: str = ""
    preserve_existing_brand: bool = False
    # Modular selection flags (Cài từng phần)
    install_video_core: bool = True
    install_google: bool = False
    install_facebook: bool = False
    install_youtube: bool = False
    # Auto-publish channels (Google Sheet / Drive / Facebook / YouTube)
    google_sheet_url: str = ""
    google_cred_json: str = ""
    google_drive_url: str = ""
    fb_page_id: str = ""
    fb_page_token: str = ""
    fb_enabled: bool = False
    yt_channel_url: str = ""
    yt_client_id: str = ""
    yt_client_secret: str = ""
    yt_enabled: bool = False
    # Reuse the existing runtime and only synchronize files/configuration.
    update_only: bool = False
    # Optional extra API keys passed from Kho ung dung (.env slots)
    api_keys: Optional[List[Dict[str, str]]] = None
    # Populated automatically on failure with sanitized step & reason
    last_error: str = ""


def extract_sheet_id(url_or_id: str) -> str:
    s = (url_or_id or "").strip()
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", s)
    return m.group(1) if m else s


def bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]


def video_factory_src() -> Path:
    mod_dir = Path(__file__).resolve().parent.parent / "video_factory"
    if (mod_dir / "make_reel.py").is_file():
        return mod_dir
    return bundle_root() / "src" / "video_factory"


def skill_src() -> Path:
    mod_dir = Path(__file__).resolve().parent.parent / "skills" / "tao-video-reel"
    if (mod_dir / "SKILL.md").is_file():
        return mod_dir
    return bundle_root() / "src" / "skill"


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _resolve_staging_video_env_path() -> Optional[Path]:
    """Locate pre-configured video-factory-ai .env written before Video Factory was installed."""
    candidates: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "EmTroLy" / "Apps" / "video-factory-ai" / ".env")
    candidates.append(Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / "video-factory-ai" / ".env")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _format_env_value(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError("Environment value cannot contain newlines")
    if value == "":
        return ""
    if any(ch.isspace() or ch in '#"\'=\\' for ch in value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def merge_video_factory_env_file(
    env_path: Path,
    extra_keys: Optional[List[Dict[str, str]]] = None,
    codex_api_key: str = "",
    pixabay_key: str = "",
    seed_path: Optional[Path] = None,
) -> bool:
    """Merge Video Factory .env entries without wiping user-configured keys or # emtroly-slots metadata."""
    env_key_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    assign_re = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
    slot_meta_prefixes = ("# emtroly-slots:", "# emtroly-url-slots:")

    def read_lines(p: Optional[Path]) -> List[str]:
        if p and p.is_file():
            return p.read_text(encoding="utf-8", errors="ignore").splitlines()
        return []

    def parse_kv(raw_lines: List[str]) -> tuple[Dict[str, str], Dict[str, str]]:
        kv: Dict[str, str] = {}
        metas: Dict[str, str] = {}
        for ln in raw_lines:
            s = ln.strip()
            matched_prefix = next((pref for pref in slot_meta_prefixes if s.startswith(pref)), None)
            if matched_prefix:
                metas[matched_prefix] = ln
                continue
            m = assign_re.match(s)
            if m:
                val = m.group(2).strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                kv[m.group(1).strip()] = val
        return kv, metas

    primary_lines = read_lines(env_path)
    seed_target = seed_path if seed_path is not None else _resolve_staging_video_env_path()
    seed_lines = read_lines(seed_target) if seed_target != env_path else []

    primary_kv, primary_metas = parse_kv(primary_lines)
    seed_kv, seed_metas = parse_kv(seed_lines)

    merged_updates: Dict[str, str] = {}
    if isinstance(extra_keys, list):
        for item in extra_keys:
            if not isinstance(item, dict):
                continue
            k = str(item.get("name") or item.get("key") or "").strip()
            v = str(item.get("value") or "").strip()
            if k and v and env_key_re.fullmatch(k) and k not in primary_kv and "\r" not in v and "\n" not in v:
                merged_updates[k] = v
    for k, v in seed_kv.items():
        if k not in primary_kv and v and "\r" not in v and "\n" not in v:
            merged_updates[k] = v

    if codex_api_key.strip() and "\r" not in codex_api_key and "\n" not in codex_api_key:
        merged_updates["TOKEN_CODEX_API_KEY"] = codex_api_key.strip()
    if pixabay_key.strip() and "\r" not in pixabay_key and "\n" not in pixabay_key:
        merged_updates["PIXABAY_API_KEY"] = pixabay_key.strip()

    if not primary_lines and not seed_lines and not merged_updates:
        return False

    base_lines = primary_lines if primary_lines else seed_lines
    effective_metas = {pref: (primary_metas.get(pref) or seed_metas.get(pref) or "") for pref in slot_meta_prefixes}
    out_lines: List[str] = []
    handled: set[str] = set()
    wrote_metas: set[str] = set()

    for ln in base_lines:
        s = ln.strip()
        matched_prefix = next((pref for pref in slot_meta_prefixes if s.startswith(pref)), None)
        if matched_prefix:
            if matched_prefix not in wrote_metas:
                out_lines.append(effective_metas[matched_prefix] or ln)
                wrote_metas.add(matched_prefix)
            continue
        m = assign_re.match(s)
        if m:
            k = m.group(1).strip()
            if k in handled:
                continue
            handled.add(k)
            if k in merged_updates:
                out_lines.append(f"{k}={_format_env_value(merged_updates[k])}")
            else:
                out_lines.append(ln)
            continue
        out_lines.append(ln)

    insert_pos = 0
    for pref in slot_meta_prefixes:
        if effective_metas[pref] and pref not in wrote_metas:
            out_lines.insert(insert_pos, effective_metas[pref])
            insert_pos += 1
    for k, v in merged_updates.items():
        if k not in handled:
            out_lines.append(f"{k}={_format_env_value(v)}")
            handled.add(k)

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    if not out_lines:
        return False
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return True


def _run(cmd, cwd=None, timeout=300, env=None):
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )


def _find_message_id(value) -> str:
    if isinstance(value, dict):
        for key in ("messageId", "message_id", "primaryPlatformMessageId", "id"):
            candidate = value.get(key)
            if candidate not in (None, "") and isinstance(candidate, (str, int)):
                return str(candidate)
        for child in value.values():
            found = _find_message_id(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_message_id(child)
            if found:
                return found
    return ""


def _telegram_notice_account(state_dir: Path, mode: str) -> str:
    if mode == "separate_bot":
        return "trolyvideo"
    try:
        cfg = json.loads((state_dir / "openclaw.json").read_text(encoding="utf-8-sig"))
        telegram = (cfg.get("channels") or {}).get("telegram") or {}
        account = str(telegram.get("defaultAccount") or "").strip()
        if account:
            return account
        accounts = telegram.get("accounts") or {}
        if isinstance(accounts, dict) and accounts:
            return str(next(iter(accounts)))
    except (OSError, json.JSONDecodeError):
        pass
    return ""


def _resolve_direct_telegram_targets(state_dir: Path, opts: InstallOptions) -> tuple[str, list[str]]:
    def _clean_tok(raw: str) -> str:
        s = re.sub(r"\s+", "", str(raw or "").strip())
        m = re.fullmatch(r"(?i)(?:bot)?([0-9]{5,}:[A-Za-z0-9_-]{20,})", s)
        return m.group(1) if m else ""

    def _parse_owners(items) -> list[str]:
        out: list[str] = []
        seq = re.split(r"[,;\s]+", items) if isinstance(items, str) else list(items or [])
        for raw in seq:
            tok = str(raw or "").strip()
            if not tok or tok.lower().startswith("zalouser:"):
                continue
            m = re.fullmatch(r"(?i)(?:telegram:)?([1-9][0-9]*)", tok)
            if m and m.group(1) not in out:
                out.append(m.group(1))
        return out

    owners = _parse_owners(opts.owner_ids or [])
    token = _clean_tok(opts.bot_token) if opts.mode == "separate_bot" else ""

    candidate_dirs: list[Path] = [state_dir]
    home = Path.home()
    for extra in (home / "openclaw", home / ".openclaw-member-emtroly", home / ".openclaw"):
        if extra not in candidate_dirs and (extra / "openclaw.json").is_file():
            candidate_dirs.append(extra)

    for cand in candidate_dirs:
        if not token:
            tf = cand / "telegram.token"
            if tf.is_file():
                try:
                    token = _clean_tok(tf.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
        cfg_file = cand / "openclaw.json"
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                cfg = {}
            tg = (cfg.get("channels") or {}).get("telegram") or {}
            accounts = tg.get("accounts") if isinstance(tg.get("accounts"), dict) else {}
            if not token:
                preferred_acct = "trolyvideo" if opts.mode == "separate_bot" else str(tg.get("defaultAccount") or "emtroly")
                acct_order = [preferred_acct] + [k for k in accounts if k != preferred_acct]
                for a_name in acct_order:
                    acc = accounts.get(a_name)
                    if not isinstance(acc, dict):
                        continue
                    if acc.get("botToken"):
                        token = _clean_tok(str(acc["botToken"]))
                        if token:
                            break
                    if acc.get("tokenFile"):
                        tp = Path(str(acc["tokenFile"]).strip())
                        for p_try in (tp, cand / tp.name):
                            if p_try.is_file():
                                try:
                                    token = _clean_tok(p_try.read_text(encoding="utf-8", errors="ignore"))
                                    if token:
                                        break
                                except OSError:
                                    pass
                        if token:
                            break
            if not owners:
                cmd_owners = (cfg.get("commands") or {}).get("ownerAllowFrom") or []
                if isinstance(cmd_owners, list):
                    owners = _parse_owners([x for x in cmd_owners if str(x).strip().lower().startswith("telegram:")])
                if not owners:
                    for acc in accounts.values():
                        if isinstance(acc, dict) and acc.get("allowFrom"):
                            for oid in _parse_owners(acc["allowFrom"]):
                                if oid not in owners:
                                    owners.append(oid)
                if not owners and tg.get("allowFrom"):
                    owners = _parse_owners(tg["allowFrom"])

    if not token and opts.bot_token:
        token = _clean_tok(opts.bot_token)
    return token, owners


def _send_install_completion_notice(
    opts: InstallOptions,
    state_dir: Path,
    owner_ids: list[str],
    on_log: Callable[[str], None],
) -> bool:
    if os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1":
        return False
    direct_token, resolved_owners = _resolve_direct_telegram_targets(state_dir, opts)
    targets = list(dict.fromkeys([*([x.strip() for x in (owner_ids or []) if re.fullmatch(r"[1-9][0-9]*", str(x).strip())]), *resolved_owners]))
    if not targets:
        return False

    account = _telegram_notice_account(state_dir, opts.mode)
    action = "cập nhật xong" if opts.update_only else "cài xong"
    message = (
        f'✅ Ứng dụng "Video Ngắn AI" (Xưởng Video AI) trong Kho ứng dụng đã {action}, xin mời sử dụng!\n\n'
        "👉 Anh/chị vào Telegram của bot và gửi thử (hoặc gửi kèm video tự quay):\n"
        "Tạo video dọc 9:16 về chủ đề ...\n\n"
        "Có thể mở Kho ứng dụng → Video Ngắn AI để chỉnh Owner ID, Group ID, API Key "
        "hoặc các kênh đăng bài bất cứ lúc nào."
    )
    delivered = True
    import urllib.request

    for owner in targets:
        if direct_token:
            try:
                api_url = f"https://api.telegram.org/bot{direct_token}/sendMessage"
                req_body = json.dumps(
                    {"chat_id": str(owner), "text": message, "disable_web_page_preview": True}
                ).encode("utf-8")
                req = urllib.request.Request(
                    api_url,
                    data=req_body,
                    headers={"Content-Type": "application/json; charset=utf-8"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    resp_obj = json.loads(resp.read(256 * 1024))
                msg_id = _find_message_id(resp_obj)
                if isinstance(resp_obj, dict) and resp_obj.get("ok") is True and msg_id:
                    on_log(f"  ✓ Đã gửi tin nhắn hoàn tất tới Owner {owner} (messageId {msg_id}).")
                    continue
            except Exception:
                pass

        if not (opts.env and opts.env.openclaw_cmd):
            delivered = False
            on_log(f"  ⚠ Chưa gửi được tin nhắn tới Owner {owner} (chưa có Bot Token hợp lệ hoặc Owner chưa bấm /start).")
            continue

        command = [
            opts.env.openclaw_cmd,
            "message",
            "send",
            "--channel",
            "telegram",
        ]
        if account:
            command.extend(["--account", account])
        command.extend(["--target", owner, "--message", message, "--json"])
        try:
            result = _run(command, cwd=state_dir, timeout=45)
        except Exception as exc:
            delivered = False
            on_log(f"  ⚠ Chưa gửi được tin nhắn tới Owner {owner}: {str(exc)[-240:]}")
            continue
        raw_out = (result.stdout or "").strip()
        payload = None
        if raw_out:
            try:
                payload = json.loads(raw_out)
            except json.JSONDecodeError:
                brace = raw_out.find("{")
                if brace >= 0:
                    try:
                        payload = json.loads(raw_out[brace:])
                    except json.JSONDecodeError:
                        payload = None
        message_id = _find_message_id(payload)
        if not message_id:
            m_txt = re.search(r"Message ID:\s*([0-9]+)", raw_out, flags=re.IGNORECASE)
            if m_txt:
                message_id = m_txt.group(1)
        if result.returncode == 0 and message_id:
            on_log(f"  ✓ Đã gửi tin nhắn hoàn tất tới Owner {owner} (messageId {message_id}).")
        else:
            delivered = False
            detail = (result.stderr or result.stdout or "Không có biên nhận gửi Telegram").strip()
            on_log(f"  ⚠ Chưa gửi được tin nhắn tới Owner {owner}: {detail[-240:]}")
    return delivered


def _prepend_emtroly_toolchain_path() -> None:
    extra_dirs: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
        if dep_base.is_dir():
            for d in sorted(dep_base.iterdir(), reverse=True):
                if not d.is_dir():
                    continue
                if d.name.startswith(("node-v", "python")):
                    extra_dirs.append(d)
                elif d.name.startswith("ffmpeg-") and (d / "bin").is_dir():
                    extra_dirs.append(d / "bin")
        oc_bin = Path(local_app) / "OpenClaw" / "bin"
        if oc_bin.is_dir():
            extra_dirs.append(oc_bin)
        wg_links = Path(local_app) / "Microsoft" / "WinGet" / "Links"
        if wg_links.is_dir():
            extra_dirs.append(wg_links)
        wg_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if wg_pkgs.is_dir():
            for ff_bin in sorted(wg_pkgs.glob("Gyan.FFmpeg*/*/bin"), reverse=True):
                if ff_bin.is_dir():
                    extra_dirs.append(ff_bin)
            for nd_dir in sorted(wg_pkgs.glob("OpenJS.NodeJS*/*"), reverse=True):
                if (nd_dir / "node.exe").is_file():
                    extra_dirs.append(nd_dir)
        for sys_dir in (
            Path(r"C:\Program Files\nodejs"),
            Path(local_app) / "Programs" / "nodejs",
            Path(r"C:\ffmpeg\bin"),
        ):
            if sys_dir.is_dir():
                extra_dirs.append(sys_dir)
    else:
        unix_dep = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_dep.is_dir():
            for d in sorted(unix_dep.iterdir(), reverse=True):
                if not d.is_dir():
                    continue
                if (d / "bin").is_dir():
                    extra_dirs.append(d / "bin")
                else:
                    extra_dirs.append(d)
        for sys_dir in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
            if sys_dir.is_dir():
                extra_dirs.append(sys_dir)

    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    normal_parts = [p for p in cur_parts if "windowsapps" not in p.lower()]
    winapps_parts = [p for p in cur_parts if "windowsapps" in p.lower()]
    merged: List[str] = []
    seen: set[str] = set()
    for item in [str(p) for p in extra_dirs] + normal_parts + winapps_parts:
        key = item.lower() if os.name == "nt" else item
        if item and key not in seen:
            seen.add(key)
            merged.append(item)
    os.environ["PATH"] = os.pathsep.join(merged)


def _ensure_windows_vc_runtime(on_log: Callable[[str], None]) -> None:
    """Ensure Microsoft VC++ 2015-2022 x64 runtime DLLs exist on fresh Windows PCs for Piper ONNX & Whisper."""
    if os.name != "nt":
        return
    sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    required_dlls = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
    if all((sys_root / dll).is_file() for dll in required_dlls):
        return
    if not shutil.which("winget"):
        on_log("  ⚠ Máy thiếu Microsoft VC++ Runtime (vcruntime140_1.dll); hãy cài VC++ Redistributable x64 nếu Piper báo lỗi DLL.")
        return
    on_log("  Phát hiện máy mới chưa có Microsoft VC++ Redistributable x64 — đang cài tự động qua winget...")
    r = _run(
        [
            "winget", "install", "-e", "--id", "Microsoft.VCRedist.2015+.x64",
            "--accept-package-agreements", "--accept-source-agreements", "--silent",
        ],
        timeout=300,
    )
    if r.returncode == 0 or all((sys_root / dll).is_file() for dll in required_dlls):
        on_log("  ✓ Đã trang bị Microsoft VC++ Redistributable x64 (hỗ trợ Piper ONNX & Faster-Whisper).")
    else:
        on_log("  ⚠ Chưa tự cài được VC++ Redistributable x64 (có thể cần quyền Admin): " + (r.stderr or r.stdout)[-180:].strip())


def _hyperframes_cli_entry(vf_dir: Path) -> Optional[Path]:
    for rel in (
        "node_modules/hyperframes/bin/hyperframes.mjs",
        "node_modules/hyperframes/dist/cli.js",
    ):
        cand = vf_dir / rel
        if cand.is_file():
            return cand
    return None


def _ensure_hyperframes_browser(vf_dir: Path, on_log: Callable[[str], None]) -> bool:
    """Pre-download/verify headless Chromium for HyperFrames so Pro engine never degrades to fast-fallback."""
    if os.environ.get("VIDEO_FACTORY_SKIP_BROWSER_ENSURE") == "1":
        return True
    node_bin = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
    cli_entry = _hyperframes_cli_entry(vf_dir)
    if not node_bin or not cli_entry:
        return False
    on_log("  Đang chuẩn bị trình duyệt đồ họa Headless cho HyperFrames Pro (browser ensure)...")
    env = dict(os.environ, DO_NOT_TRACK="1", HYPERFRAMES_TELEMETRY_DISABLED="1")
    r = _run([node_bin, str(cli_entry), "browser", "ensure"], cwd=vf_dir, timeout=600, env=env)
    if r.returncode == 0:
        on_log("  ✓ Trình duyệt kết xuất HyperFrames Pro đã sẵn sàng.")
        return True
    on_log("  ⚠ Chưa tải sẵn được trình duyệt HyperFrames (sẽ tự thử lại khi render): " + (r.stderr or r.stdout)[-220:].strip())
    return False


def _prewarm_piper_and_verify_studio(vf_dir: Path, state_dir: Path, venv_py: Path, on_log: Callable[[str], None]) -> dict:
    """Pre-cache Piper Quang Huy model and verify fonts, TTS, Whisper, and HyperFrames Pro readiness."""
    checks = {
        "fonts": (vf_dir / "assets/fonts/BeVietnamPro-Regular.ttf").is_file()
        and (vf_dir / "assets/fonts/BeVietnamPro-Bold.ttf").is_file(),
        "hyperframes": _hyperframes_cli_entry(vf_dir) is not None,
        "piper_model": False,
        "piper_import": False,
        "whisper_import": False,
    }
    piper_helper = vf_dir / "piper_voice.py"
    piper_cache = state_dir / "media" / "piper"
    if os.environ.get("VIDEO_FACTORY_SKIP_MODEL_PREWARM") == "1":
        checks["piper_model"] = (piper_cache / "vi_VN-csa-voice-piper-v3-medium.onnx").is_file()
    elif piper_helper.is_file() and venv_py.is_file():
        piper_cache.mkdir(parents=True, exist_ok=True)
        model_onnx = piper_cache / "vi_VN-csa-voice-piper-v3-medium.onnx"
        model_json = piper_cache / "vi_VN-csa-voice-piper-v3-medium.onnx.json"
        if not (model_onnx.is_file() and model_json.is_file()):
            on_log("  Đang tải sẵn model giọng chuẩn Studio (Piper Quang Huy)...")
        probe_code = (
            "import importlib.util, pathlib, runpy, sys\n"
            "helper, cache_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
            "mod = runpy.run_path(str(helper))\n"
            "m = mod['_ensure_model'](cache_dir)\n"
            "p_ok = importlib.util.find_spec('piper') is not None\n"
            "w_ok = importlib.util.find_spec('faster_whisper') is not None\n"
            "print(f'MODEL={int(pathlib.Path(m).is_file())} PIPER={int(p_ok)} WHISPER={int(w_ok)}')\n"
        )
        r = _run([str(venv_py), "-X", "utf8", "-c", probe_code, str(piper_helper), str(piper_cache)], cwd=vf_dir, timeout=300)
        out = (r.stdout or "") + "\n" + (r.stderr or "")
        checks["piper_model"] = "MODEL=1" in out or (model_onnx.is_file() and model_json.is_file())
        checks["piper_import"] = "PIPER=1" in out
        checks["whisper_import"] = "WHISPER=1" in out
    if checks["fonts"] and checks["hyperframes"] and checks["piper_model"]:
        w_tag = "✓" if checks["whisper_import"] else "(tự tải khi cần)"
        on_log(
            f"  ✓ Kiểm định Studio Pro: Font BeVietnamPro ✓ · HyperFrames 0.9.106 ✓ · Giọng Piper Quang Huy ✓ · Whisper Karaoke {w_tag}"
        )
    return checks


def _venv_python_path(vf_dir: Path) -> Path:
    return vf_dir / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _find_python312() -> str:
    _prepend_emtroly_toolchain_path()
    candidates: List[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
        candidates.extend([
            dep_base / "python312" / "python.exe",
            Path(local_app) / "Programs" / "Python" / "Python312" / "python.exe",
            Path(r"C:\Program Files\Python312\python.exe"),
            dep_base / "python313" / "python.exe",
            Path(local_app) / "Programs" / "Python" / "Python313" / "python.exe",
        ])
    else:
        unix_dep = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_dep.is_dir():
            for d in sorted(unix_dep.glob("python*"), reverse=True):
                candidates.extend([d / "bin" / "python3.12", d / "bin" / "python3"])

    for c in candidates:
        if c.is_file() and "windowsapps" not in str(c).lower():
            r = _run([str(c), "-c", "import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"], timeout=15)
            if r.returncode == 0:
                return str(c)

    if os.name == "nt" and shutil.which("py"):
        for flag in ("-3.12", "-3"):
            r = _run(["py", flag, "-c", "import sys; assert sys.version_info >= (3,11); print(sys.executable)"], timeout=15)
            if r.returncode == 0 and r.stdout.strip() and Path(r.stdout.strip()).is_file():
                return r.stdout.strip()

    for name in ("python3.12", "python3", "python"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower() and Path(found).is_file():
            r = _run([found, "-c", "import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"], timeout=15)
            if r.returncode == 0:
                return found

    if not getattr(sys, "frozen", False) and sys.version_info >= (3, 11) and Path(sys.executable).is_file():
        if "windowsapps" not in sys.executable.lower():
            return sys.executable
    return ""


def _sync_brand_logo_config(
    vf_dir: Path,
    brand_logo_enabled: bool,
    brand_logo_path: str,
    preserve_existing: bool,
    on_log: Callable[[str], None],
) -> None:
    brand_dir = vf_dir / "assets" / "brand"
    brand_dir.mkdir(parents=True, exist_ok=True)
    logo_dst = brand_dir / "logo.png"
    brand_cfg_path = vf_dir / "config" / "brand.json"
    brand_cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if brand_logo_enabled and brand_logo_path.strip() and Path(brand_logo_path.strip()).is_file():
        shutil.copy2(Path(brand_logo_path.strip()), logo_dst)
        brand_cfg_path.write_text(
            json.dumps({"enabled": True, "logo_path": str(logo_dst)}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        on_log(f"  Đã gắn logo thương hiệu: {logo_dst}")
        return
    if preserve_existing and brand_cfg_path.is_file():
        return
    brand_cfg_path.write_text(
        json.dumps({"enabled": False, "logo_path": ""}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _ensure_worker_started(vf_dir: Path, state_dir: Path, on_log: Callable[[str], None]) -> bool:
    """Start the durable Video Factory queue worker in the background if not already running."""
    if os.environ.get("VIDEO_FACTORY_SKIP_WORKER_START") == "1":
        return True
    worker_py = vf_dir / "worker.py"
    if os.name == "nt":
        venv_py = vf_dir / ".venv" / "Scripts" / "python.exe"
    else:
        venv_py = vf_dir / ".venv" / "bin" / "python"
    if not worker_py.is_file() or not venv_py.is_file():
        return False

    launcher_ps1 = Path(__file__).resolve().parent.parent / "launch-video-worker.ps1"
    env = dict(os.environ, OPENCLAW_STATE_DIR=str(state_dir), PYTHONUTF8="1")
    try:
        if os.name == "nt" and launcher_ps1.is_file():
            appdata = os.environ.get("APPDATA", "").strip()
            if appdata:
                startup_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
                if startup_dir.is_dir():
                    try:
                        sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
                        ps_exe = sys_root / "WindowsPowerShell/v1.0/powershell.exe"
                        vbs_ok = (sys_root / "vbscript.dll").is_file()
                        if vbs_ok:
                            try:
                                import winreg  # type: ignore[import-not-found]
                                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                                    try:
                                        with winreg.OpenKey(hive, r"Software\Microsoft\Windows Script Host\Settings") as k:
                                            val, _ = winreg.QueryValueEx(k, "Enabled")
                                            if int(val) == 0:
                                                vbs_ok = False
                                    except OSError:
                                        pass
                            except ImportError:
                                pass
                        vbs_file = startup_dir / "OpenClaw-VideoWorker.vbs"
                        cmd_file = startup_dir / "OpenClaw-VideoWorker.cmd"
                        cmd_line = f'"{ps_exe}" -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{launcher_ps1}"'
                        if vbs_ok:
                            vbs_escaped = cmd_line.replace('"', '""')
                            vbs_body = f'CreateObject("WScript.Shell").Run "{vbs_escaped}", 0, False\r\n'
                            vbs_file.write_bytes(b"\xff\xfe" + vbs_body.encode("utf-16-le"))
                            if cmd_file.is_file():
                                cmd_file.unlink(missing_ok=True)
                        else:
                            if vbs_file.is_file():
                                vbs_file.unlink(missing_ok=True)
                            cmd_body = f'@echo off\r\nstart "" /min {cmd_line}\r\n'
                            cmd_file.write_text(cmd_body, encoding="utf-8")
                    except OSError:
                        pass
            res = _run(
                ["powershell", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(launcher_ps1)],
                cwd=vf_dir,
                timeout=30,
                env=env,
            )
            if res.returncode == 0:
                on_log("  ✓ Đã kích hoạt tiến trình nền Video Factory Worker.")
                return True
        flags = NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [str(venv_py), "-X", "utf8", str(worker_py), "--state-dir", str(state_dir)],
            cwd=str(vf_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags if os.name == "nt" else 0,
            start_new_session=(os.name != "nt"),
        )
        on_log("  ✓ Đã kích hoạt tiến trình nền Video Factory Worker.")
        return True
    except Exception as exc:
        on_log(f"  ⚠ Không bật sẵn được worker nền (sẽ tự chạy --once khi có lệnh): {str(exc)[:160]}")
        return False


def _write_google_credentials(value: str, destination: Path) -> None:
    """Accept either a local credentials path or pasted JSON content."""
    raw = (value or "").strip()
    if not raw:
        return
    text = raw
    if "\n" not in raw and "\r" not in raw and len(raw) < 512:
        try:
            source = Path(raw).expanduser()
            if source.is_file():
                text = source.read_text(encoding="utf-8-sig")
        except OSError:
            text = raw
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Credentials Google JSON không hợp lệ hoặc không tìm thấy tệp.") from exc
    if not isinstance(data, dict):
        raise ValueError("Credentials Google phải là một JSON object.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _ensure_windows_user_dependencies(on_log: Callable[[str], None]) -> None:
    """Provision portable Node.js, Python 3.12 & FFmpeg on fresh Windows PCs without requiring Em Trợ Lý first."""
    if os.name != "nt" or os.environ.get("VIDEO_FACTORY_SKIP_USER_DEPS") == "1":
        return
    user_deps = next(
        (
            p for p in (
                bundle_root() / "native" / "user-dependencies.ps1",
                bundle_root().parent / "native" / "user-dependencies.ps1",
            )
            if p.is_file()
        ),
        bundle_root().parent / "native" / "user-dependencies.ps1",
    )
    if not user_deps.is_file():
        return
    on_log("  Đang tự động chuẩn bị bộ công cụ độc lập (Python 3.12, Node.js, FFmpeg)...")
    ps_cmd = f'. "{user_deps}"; Initialize-UserDependencies'
    res = _run(
        ["powershell", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
        timeout=900,
    )
    _prepend_emtroly_toolchain_path()
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[-220:]
        if detail:
            on_log(f"  ⚠ user-dependencies lưu ý: {detail}")


def migrate_standalone_to_openclaw_dir(src_state_dir: Path, dst_state_dir: Path, on_log: Callable[[str], None]) -> bool:
    """Migrate an existing standalone Video Factory runtime into the newly installed OpenClaw root."""
    src_vf = src_state_dir / "video-factory"
    dst_vf = dst_state_dir / "video-factory"
    if not (src_vf / "make_reel.py").is_file() or src_vf.resolve() == dst_vf.resolve():
        return False
    dst_vf.mkdir(parents=True, exist_ok=True)
    for item in src_vf.iterdir():
        dest_item = dst_vf / item.name
        if item.name in ("node_modules", "jobs", "output", "workspaces", "scripts_in") and not dest_item.exists():
            try:
                shutil.move(str(item), str(dest_item))
                continue
            except OSError:
                pass
        if item.name == ".venv":
            # Python venv script launchers store absolute paths; only move if on same volume when missing
            if not dest_item.exists():
                try:
                    shutil.move(str(item), str(dest_item))
                except OSError:
                    pass
            continue
        vta_mig = _load_shared_telegram_access()
        if item.is_dir():
            vta_mig.copy_tree_resilient(item, dest_item)
        elif not dest_item.exists():
            vta_mig.copy_file_resilient(item, dest_item)
    on_log(f"  ✓ Đã kế thừa dữ liệu Xưởng Video AI độc lập sang {dst_vf}")
    return True


def _bootstrap_openclaw_for_video(opts: InstallOptions, on_log: Callable[[str], None]) -> bool:
    """Automatically bootstrap OpenClaw runtime & Gateway when Bot Token is provided before Em Trợ Lý is installed."""
    if os.environ.get("VIDEO_FACTORY_SKIP_OPENCLAW_BOOTSTRAP") == "1":
        return False
    if os.name != "nt":
        return False
    native_script = next(
        (
            p for p in (
                bundle_root() / "install-native-windows.ps1",
                bundle_root().parent / "install-native-windows.ps1",
            )
            if p.is_file()
        ),
        bundle_root().parent / "install-native-windows.ps1",
    )
    if not native_script.is_file():
        return False
    owners = [str(x).strip() for x in (opts.owner_ids or []) if re.fullmatch(r"[1-9][0-9]*", str(x).strip())]
    groups = [str(x).strip() for x in (opts.group_ids or []) if re.fullmatch(r"-[1-9][0-9]*", str(x).strip())]
    tok = opts.bot_token.strip()
    key = opts.api_key.strip()
    if not (tok and key and owners):
        return False
    user_home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    install_root = user_home / "openclaw"
    on_log("  Chưa cài Em Trợ Lý — đang tự động khởi tạo OpenClaw Gateway nền cho Bot Video...")
    with tempfile.TemporaryDirectory(prefix="emtroly-vf-bootstrap-") as td:
        cred_file = Path(td) / "credentials.json"
        cred_file.write_text(
            json.dumps({"telegram_token": tok, "ai_api_key": key}, ensure_ascii=False),
            encoding="utf-8",
        )
        cmd = [
            "powershell",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(native_script),
            "-Name",
            "emtroly",
            "-OwnerIds",
            ",".join(owners),
            "-GroupId",
            ",".join(groups),
            "-AssistantName",
            "Trợ Lý Video",
            "-BaseUrl",
            "https://codex.anhlaptrinh.vn/v1",
            "-Model",
            "gpt-6.2-sol",
            "-Profile",
            "installer-basic",
            "-Modules",
            "basic-assistant,telegram-basic-lite,image-generation-basic",
            "-InstallMode",
            "new",
            "-InstallRoot",
            str(install_root),
            "-UserInstall",
            "-CredentialFile",
            str(cred_file),
        ]
        res = _run(cmd, cwd=native_script.parent, timeout=1500)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()[-400:]
            raise RuntimeError(f"Không thể tự khởi tạo OpenClaw Gateway cho Bot Video: {detail}")
    prev_env = dict(os.environ)
    os.environ["OPENCLAW_STATE_DIR"] = str(install_root)
    os.environ["OPENCLAW_CONFIG_PATH"] = str(install_root / "openclaw.json")
    new_env = detect_openclaw()
    if not new_env.found:
        os.environ.clear()
        os.environ.update(prev_env)
        return False
    standalone_sd = standalone_state_dir()
    migrate_standalone_to_openclaw_dir(standalone_sd, Path(new_env.state_dir), on_log)
    opts.env = new_env
    # Primary account already owns this bot_token; avoid duplicate polling on the same token.
    opts.mode = "existing_bot"
    opts.update_only = _venv_python_path(Path(new_env.state_dir) / "video-factory").is_file()
    on_log(f"  ✓ Đã khởi tạo OpenClaw Gateway tại {new_env.state_dir}")
    return True


def run_install(
    opts: InstallOptions,
    on_step: Callable[[int, str, str], None],
    on_log: Callable[[str], None],
) -> bool:
    """Execute all 7 installation steps with optional Codex self-healing."""
    if not str(opts.api_key or "").strip():
        opts.api_key = str(getattr(opts.env, "existing_api_key", "") or "").strip()
    if not str(opts.env.state_dir or "").strip():
        opts.env.state_dir = str(standalone_state_dir())
    sd = Path(opts.env.state_dir)
    vf_dir = sd / "video-factory"
    secrets = [opts.bot_token, opts.api_key, opts.pixabay_key, opts.fb_page_token, opts.yt_client_secret]
    if isinstance(opts.api_keys, list):
        for item in opts.api_keys:
            if isinstance(item, dict) and item.get("value"):
                secrets.append(str(item["value"]))
    opts.last_error = ""
    session_logs: List[str] = [f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Bắt đầu cài đặt / cập nhật Xưởng Video AI"]
    orig_on_log = on_log

    def _logged_on_log(msg: str) -> None:
        clean_msg = redact_secrets(str(msg or ""), secrets)
        session_logs.append(clean_msg)
        orig_on_log(clean_msg)

    on_log = _logged_on_log

    def _flush_engine_log_file() -> None:
        try:
            if vf_dir.is_dir():
                log_dir = vf_dir / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                (log_dir / "install-latest.log").write_text("\n".join(session_logs) + "\n", encoding="utf-8")
        except OSError:
            pass

    py_exe = {"path": ""}
    gateway_ready = {"value": False}

    def exec_with_heal(idx: int, fn: Callable[[], None]):
        title = STEPS[idx]
        on_step(idx, "running", "Đang thực hiện...")
        on_log(f"\n=== Bước {idx + 1}/7: {title} ===")
        for attempt in range(2):
            try:
                fn()
                on_step(idx, "done", "Hoàn tất")
                on_log(f"✓ Hoàn tất bước {idx + 1}: {title}")
                _flush_engine_log_file()
                return
            except Exception as exc:
                err_text = redact_secrets(str(exc), secrets)
                opts.last_error = f"Bước {idx + 1}/7 ({title}): {err_text}"
                on_log(f"✗ Lỗi bước {idx + 1}: {err_text}")
                if attempt == 0 and opts.enable_codex_heal:
                    on_step(idx, "healing", "Codex đang tự chẩn đoán & sửa lỗi...")
                    ok, msg = auto_heal(
                        opts.env.codex_cmd,
                        opts.api_key,
                        title,
                        err_text,
                        str(sd),
                        secrets,
                        on_log,
                    )
                    if ok:
                        on_log("↻ Đang thử chạy lại bước vừa sửa...")
                        continue
                    on_log(f"  Codex tự sửa chưa thành công: {msg[:200]}")
                on_step(idx, "error", err_text[:240])
                _flush_engine_log_file()
                raise

    try:
        # Step 1: Verify OpenClaw (or enable standalone / auto-bootstrap mode) & backup
        def s1():
            nonlocal sd, vf_dir
            if not any([opts.install_video_core, opts.install_google, opts.install_facebook, opts.install_youtube]):
                raise RuntimeError("Vui lòng tích chọn ít nhất 1 module để cài đặt.")
            has_oc = bool(opts.env.found and opts.env.config_path and Path(opts.env.config_path).is_file())
            if has_oc:
                existing_sep_tok = (Path(opts.env.state_dir) / "telegram-video.token").is_file()
                if opts.install_video_core and opts.mode == "separate_bot" and not opts.bot_token.strip() and not existing_sep_tok:
                    has_emtroly_bot = (Path(opts.env.state_dir) / "telegram.token").is_file()
                    if not has_emtroly_bot:
                        try:
                            raw_oc = json.loads(Path(opts.env.config_path).read_text(encoding="utf-8-sig"))
                            has_emtroly_bot = bool((raw_oc.get("channels") or {}).get("telegram"))
                        except Exception:
                            has_emtroly_bot = False
                    if has_emtroly_bot:
                        opts.mode = "existing_bot"
                        on_log("  Chưa nhập Telegram Bot Token riêng — tự động mặc định dùng Bot Telegram của Em Trợ Lý.")
                    else:
                        raise RuntimeError(
                            "Bạn chọn dùng Bot Telegram riêng nhưng chưa nhập Telegram Bot Token (và chưa có Bot mặc định của Em Trợ Lý)."
                        )
            else:
                if opts.bot_token.strip():
                    norm_owners = [str(x).strip() for x in (opts.owner_ids or []) if str(x).strip()]
                    if not norm_owners and getattr(opts.env, "existing_owners", None):
                        norm_owners = [str(x).strip() for x in opts.env.existing_owners if str(x).strip()]
                        opts.owner_ids = norm_owners
                    if not opts.api_key.strip():
                        raise RuntimeError("Vui lòng nhập Provider API Key để kích hoạt Bot Video.")
                    if _bootstrap_openclaw_for_video(opts, on_log):
                        sd = Path(opts.env.state_dir)
                        vf_dir = sd / "video-factory"
                        has_oc = True
                if not has_oc:
                    if not str(opts.env.state_dir or "").strip():
                        opts.env.state_dir = str(standalone_state_dir())
                    sd = Path(opts.env.state_dir)
                    vf_dir = sd / "video-factory"
                    opts.update_only = bool(opts.update_only and _venv_python_path(vf_dir).is_file())

            mods = [name for flag, name in [
                (opts.install_video_core, "Tạo Video 9:16"),
                (opts.install_google, "Google Sheet/Drive"),
                (opts.install_facebook, "Facebook Fanpage"),
                (opts.install_youtube, "YouTube Shorts"),
            ] if flag]
            on_log(f"  Module đã chọn: {', '.join(mods)}")
            if has_oc:
                on_log(f"  OpenClaw state: {sd}")
                on_log(f"  OpenClaw CLI:   {opts.env.openclaw_cmd}")
            else:
                on_log(f"  Chế độ cài đặt độc lập (chưa cài Em Trợ Lý): {vf_dir}")
                on_log("  (Có thể sản xuất video ngay trên máy, và tự động gắn vào Telegram khi cài thêm Em Trợ Lý sau.)")
            on_log(f"  Codex CLI:      {opts.env.codex_cmd or '(dùng Codex API dự phòng)'}")

        exec_with_heal(0, s1)

        # Step 2: Check Python, Node, FFmpeg
        def s2():
            _prepend_emtroly_toolchain_path()
            py = _find_python312()
            if opts.update_only:
                if not py:
                    raise RuntimeError("Không tìm thấy Python hiện có để cập nhật Xưởng Video AI.")
                py_exe["path"] = py
                venv_py = _venv_python_path(vf_dir)
                if not venv_py.is_file():
                    raise RuntimeError("Chưa tìm thấy môi trường Xưởng Video AI. Hãy cài mới một lần trước.")
                on_log("  Cập nhật tại chỗ: giữ nguyên Python, npm, FFmpeg và thư viện đã cài.")
                return
            need_user_deps = (
                not py
                or (opts.install_video_core and (not shutil.which("node") or not shutil.which("ffmpeg")))
            )
            if need_user_deps and os.name == "nt":
                _ensure_windows_user_dependencies(on_log)
                py = _find_python312()

            if not py and os.name == "nt" and shutil.which("winget"):
                on_log("  Không thấy Python 3.12 — đang cài tự động qua winget...")
                r = _run(["winget", "install", "-e", "--id", "Python.Python.3.12", "--scope", "user",
                          "--accept-package-agreements", "--accept-source-agreements"], timeout=300)
                if r.returncode != 0:
                    raise RuntimeError("Không cài được Python 3.12: " + (r.stderr or r.stdout)[-300:])
                _prepend_emtroly_toolchain_path()
                py = _find_python312()
            if not py:
                raise RuntimeError("Không tìm thấy môi trường Python 3.11+ trên máy.")
            py_exe["path"] = py
            on_log(f"  Python: {py}")

            if opts.install_video_core:
                node = shutil.which("node")
                if not node and os.name == "nt" and shutil.which("winget"):
                    on_log("  Không thấy Node.js — đang cài tự động Node.js LTS qua winget...")
                    r = _run(["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS",
                              "--accept-package-agreements", "--accept-source-agreements"], timeout=360)
                    if r.returncode != 0:
                        raise RuntimeError("Không cài được Node.js LTS: " + (r.stderr or r.stdout)[-300:])
                    _prepend_emtroly_toolchain_path()
                    node = shutil.which("node")
                if not node:
                    raise RuntimeError("Không tìm thấy Node.js trên PATH.")
                on_log(f"  Node:   {node}")

                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg and os.name == "nt" and shutil.which("winget"):
                    on_log("  Không thấy FFmpeg — đang cài tự động qua winget...")
                    r = _run(["winget", "install", "-e", "--id", "Gyan.FFmpeg",
                              "--accept-package-agreements", "--accept-source-agreements"], timeout=300)
                    if r.returncode != 0:
                        raise RuntimeError("Không cài được FFmpeg: " + (r.stderr or r.stdout)[-300:])
                    _prepend_emtroly_toolchain_path()
                    ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    raise RuntimeError("Không tìm thấy FFmpeg trên máy.")
                on_log(f"  FFmpeg: {ffmpeg}")
                _ensure_windows_vc_runtime(on_log)

        exec_with_heal(1, s2)

        # Step 3: Copy selected core/social files + parameterized skills
        def s3():
            src_vf = video_factory_src()
            src_skill = skill_src()
            for sub in ("config", "assets/fonts", "templates/fast-reel", "templates/pro-reel", "scripts_in", "workspaces", "output", "secrets", "jobs", "logs"):
                (vf_dir / sub).mkdir(parents=True, exist_ok=True)
            runtime_cfg = vf_dir / "runtime.json"
            if not runtime_cfg.is_file():
                runtime_cfg.write_text(
                    json.dumps(
                        {"schema_version": 1, "queue": {"max_retries": 2, "poll_seconds": 5}, "delivery": {"stage_outbound": True}},
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )

            vta_fs = _load_shared_telegram_access()
            if opts.install_video_core:
                for rel in (
                    "make_reel.py",
                    "video_library.py",
                    "fast_renderer.py",
                    "runtime.py",
                    "job_queue.py",
                    "worker.py",
                    "package.json",
                    "config/pronunciation.json",
                    "assets/fonts/BeVietnamPro-Regular.ttf",
                    "assets/fonts/BeVietnamPro-Bold.ttf",
                    "templates/fast-reel/index.template.html",
                    "templates/fast-reel/styles.css",
                    "templates/pro-reel/index.template.html",
                    "templates/pro-reel/styles.css",
                ):
                    if not vta_fs.copy_file_resilient(src_vf / rel, vf_dir / rel):
                        shutil.copy2(src_vf / rel, vf_dir / rel)
                piper_src = src_vf / "piper_voice.py"
                if not piper_src.is_file():
                    for cand_piper in (
                        bundle_root() / "native/skills/core-audio-voice/scripts/piper_voice.py",
                        bundle_root().parent / "native/skills/core-audio-voice/scripts/piper_voice.py",
                    ):
                        if cand_piper.is_file():
                            piper_src = cand_piper
                            break
                if not vta_fs.copy_file_resilient(piper_src, vf_dir / "piper_voice.py"):
                    shutil.copy2(piper_src, vf_dir / "piper_voice.py")
                social_src = src_vf / "social"
                if social_src.is_dir():
                    vta_fs.copy_tree_resilient(social_src, vf_dir / "social")

            if opts.install_google or opts.install_facebook or opts.install_youtube:
                if not vta_fs.copy_file_resilient(src_vf / "publish_social.py", vf_dir / "publish_social.py"):
                    shutil.copy2(src_vf / "publish_social.py", vf_dir / "publish_social.py")
                if not vta_fs.copy_file_resilient(src_vf / "sheet_autopost.py", vf_dir / "sheet_autopost.py"):
                    shutil.copy2(src_vf / "sheet_autopost.py", vf_dir / "sheet_autopost.py")

            # Merge into existing social_config.json so previously configured channels are preserved
            soc_path = vf_dir / "social_config.json"
            social_cfg = json.loads(soc_path.read_text(encoding="utf-8-sig")) if soc_path.is_file() else {}

            if opts.install_google:
                cred_dst = vf_dir / "secrets" / "googlesheetcn.json"
                if opts.google_cred_json.strip():
                    _write_google_credentials(opts.google_cred_json, cred_dst)
                previous_google = social_cfg.get("google_sheet") if isinstance(social_cfg.get("google_sheet"), dict) else {}
                previous_drive = social_cfg.get("google_drive") if isinstance(social_cfg.get("google_drive"), dict) else {}
                sheet_url = opts.google_sheet_url.strip() or str(previous_google.get("url") or "").strip()
                credentials_file = str(cred_dst) if cred_dst.is_file() else str(previous_google.get("credentials_file") or "").strip()
                social_cfg["google_sheet"] = {
                    "url": sheet_url,
                    "sheet_id": extract_sheet_id(sheet_url),
                    "tab": str(previous_google.get("tab") or "aid_video"),
                    "credentials_file": credentials_file,
                }
                social_cfg["google_drive"] = {
                    "folder_url": opts.google_drive_url.strip() or str(previous_drive.get("folder_url") or "").strip()
                }
                on_log("  Đã lưu cấu hình Google Sheet / Drive.")

            if opts.install_facebook:
                fb_secret = vf_dir / "secrets" / "facebook-page.token"
                if opts.fb_page_token.strip():
                    fb_secret.write_text(opts.fb_page_token.strip() + "\n", encoding="utf-8")
                    try:
                        fb_secret.chmod(0o600)
                    except OSError:
                        pass
                previous_fb = social_cfg.get("facebook") if isinstance(social_cfg.get("facebook"), dict) else {}
                social_cfg["facebook"] = {
                    "enabled": True,
                    "page_id": opts.fb_page_id.strip() or str(previous_fb.get("page_id") or "").strip(),
                    "page_access_token_file": str(fb_secret) if fb_secret.is_file() else str(previous_fb.get("page_access_token_file") or "").strip(),
                }
                on_log("  Đã lưu cấu hình tự động đăng Facebook Fanpage.")

            if opts.install_youtube:
                yt_secret = vf_dir / "secrets" / "youtube-client.json"
                yt_cfg = {}
                if yt_secret.is_file():
                    try:
                        yt_cfg = json.loads(yt_secret.read_text(encoding="utf-8-sig"))
                    except (OSError, json.JSONDecodeError):
                        yt_cfg = {}
                if opts.yt_client_id.strip():
                    yt_cfg["client_id"] = opts.yt_client_id.strip()
                if opts.yt_client_secret.strip():
                    yt_cfg["client_secret"] = opts.yt_client_secret.strip()
                yt_secret.write_text(json.dumps(yt_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                previous_yt = social_cfg.get("youtube") if isinstance(social_cfg.get("youtube"), dict) else {}
                social_cfg["youtube"] = {
                    "enabled": True,
                    "channel_url": opts.yt_channel_url.strip() or str(previous_yt.get("channel_url") or "").strip(),
                    "client_config_file": str(yt_secret) if yt_secret.is_file() else str(previous_yt.get("client_config_file") or "").strip(),
                    "token_file": str(previous_yt.get("token_file") or vf_dir / "secrets" / "token_youtube_oauth.json"),
                }
                on_log("  Đã lưu cấu hình tự động đăng YouTube Shorts.")

            if social_cfg:
                soc_path.write_text(json.dumps(social_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            # Optional brand logo config
            if opts.install_video_core:
                _sync_brand_logo_config(
                    vf_dir=vf_dir,
                    brand_logo_enabled=opts.brand_logo_enabled,
                    brand_logo_path=opts.brand_logo_path,
                    preserve_existing=bool(opts.preserve_existing_brand or opts.update_only),
                    on_log=on_log,
                )

            # Merge .env without overwriting pre-existing or custom 3-slot API keys
            if opts.install_video_core:
                if opts.api_key.strip() and os.name == "nt" and os.environ.get("VIDEO_FACTORY_SKIP_USER_ENV_WRITE") != "1":
                    ps_val = opts.api_key.strip().replace("'", "''")
                    subprocess.run(
                        ["powershell", "-NoLogo", "-NoProfile", "-Command",
                         f"[Environment]::SetEnvironmentVariable('TOKEN_CODEX_API_KEY', '{ps_val}', 'User')"],
                        capture_output=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                    )
                merge_video_factory_env_file(
                    env_path=vf_dir / ".env",
                    extra_keys=opts.api_keys,
                    codex_api_key=opts.api_key,
                    pixabay_key=opts.pixabay_key,
                )
                tg_meta = {
                    "mode": opts.mode,
                    "owner_ids": [str(x).strip() for x in (opts.owner_ids or []) if str(x).strip()],
                    "group_ids": [str(x).strip() for x in (opts.group_ids or []) if str(x).strip()],
                    "standalone": not bool(opts.env.found and opts.env.config_path and Path(opts.env.config_path).is_file()),
                }
                (vf_dir / "config" / "telegram.json").write_text(
                    json.dumps(tg_meta, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                if tg_meta["standalone"]:
                    sd.mkdir(parents=True, exist_ok=True)
                    if opts.api_key.strip():
                        sec_file = sd / "member-provider.secret"
                        sec_file.write_text(opts.api_key.strip() + "\n", encoding="utf-8")
                        try:
                            sec_file.chmod(0o600)
                        except OSError:
                            pass
                    if opts.bot_token.strip():
                        tok_file = sd / "telegram-video.token"
                        tok_file.write_text(opts.bot_token.strip() + "\n", encoding="utf-8")
                        try:
                            tok_file.chmod(0o600)
                        except OSError:
                            pass

            def render_tpl(src_file: Path, dst_file: Path, *, allow_skip: bool = False) -> bool:
                txt = src_file.read_text(encoding="utf-8")
                txt = txt.replace("{{VIDEO_FACTORY_DIR}}", str(vf_dir)).replace("{{OPENCLAW_STATE_DIR}}", str(sd))
                if vta_fs.write_text_resilient(dst_file, txt):
                    return True
                if allow_skip:
                    on_log(f"  [Lưu ý] Bỏ qua ghi đè {dst_file} do thư mục cũ bị khóa quyền đọc/ghi.")
                    return False
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                dst_file.write_text(txt, encoding="utf-8")
                return True

            is_sep_mode = (opts.mode == "separate_bot")
            render_tpl(src_skill / "SKILL.md", sd / "workspace" / "skills" / "tao-video-reel" / "SKILL.md", allow_skip=is_sep_mode)
            pro_formula_src = Path(__file__).resolve().parent.parent / "skills" / "xuong-video-ai-pro" / "SKILL.md"
            if not pro_formula_src.is_file():
                pro_formula_src = bundle_root().parent / "native" / "skills" / "xuong-video-ai-pro" / "SKILL.md"
            if pro_formula_src.is_file():
                render_tpl(pro_formula_src, sd / "workspace" / "skills" / "xuong-video-ai-pro" / "SKILL.md", allow_skip=is_sep_mode)
                src_ex = pro_formula_src.parent / "examples"
                if src_ex.is_dir():
                    vta_fs.copy_tree_resilient(src_ex, sd / "workspace" / "skills" / "xuong-video-ai-pro" / "examples")
            main_agents = sd / "workspace" / "AGENTS.md"
            _approval_rule = (
                "\n<!-- emtroly-video-script-approval:start -->\n"
                "## Quy tắc vận hành ứng dụng bằng AI Ngữ Cảnh (Duyệt đúng 1 lần — Không bắt từ khóa cứng)\n"
                "- **Áp dụng AI hiểu ngữ cảnh tự nhiên cho TẤT CẢ ứng dụng trong Em Trợ Lý** (Video Ngắn AI, Video Người Dẫn AI, Video Đồ Họa Studio, Đăng Bài Đa Kênh, Kết Nối Zalo Cá Nhân, Tạo Ảnh AI, Giọng Đọc TTS, Tài Liệu DOCX/PDF):\n"
                "  1. Tự hiểu mọi cách diễn đạt tự nhiên tiếng Việt, viết tắt (`a`, `e`, `ko`, `dc`, `triển`, `chốt`, `quất luôn`...), tin nhắn gửi rời nhiều câu (gửi ảnh/tệp trước, gõ yêu cầu sau) và Reply trích dẫn.\n"
                "  2. Lượt 1 khi tạo video mới chỉ lên kịch bản nháp (`--draft-only` / `--draft` / `--plan-only`) gửi duyệt đúng 1 lần trước.\n"
                "  3. Lượt 2 khi người dùng chốt tự nhiên (*“A duyệt nhé”*, *“Ổn đó làm thôi”*), truyền `--approved` chạy trọn gói đến khi giao xong MP4. Nếu người dùng **vừa dặn chỉnh sửa nhẹ vừa bảo làm luôn trong 1 câu** (*“Sửa câu 2 ngắn lại rồi xuất luôn nhé”*), tự cập nhật bản nháp và chạy thẳng ra kết quả luôn, không hỏi duyệt lần 2.\n"
                "  4. Đọc `unified-app-context.json` trong thư mục state OpenClaw để kế thừa chủ đề & tệp đính kèm khi người dùng hỏi ngắn (*“Xong chưa?”*) hoặc đổi giữa các ứng dụng.\n"
                "  5. **Ưu tiên số 1 Video tự quay trong Telegram (Giữ nguyên 100% độ sáng tự nhiên)**: Nếu người dùng gửi kèm hoặc vừa gửi video tự quay vào Telegram (`unified-app-context.json` / `--find-recent-videos`), BẮT BUỘC ưu tiên sử dụng video tự quay đó (`source_videos` / `--source-videos` / `--clips`), **giữ nguyên độ sáng tự nhiên của video thật như bình thường (tuyệt đối KHÔNG làm tối màu video tự quay)**, lọc ồn `-16 LUFS`, nhạc nền auto-ducking, thẻ đồ họa kính mờ & phụ đề Karaoke thật đẹp và chuyên nghiệp.\n"
                "  6. Tuyệt đối không trả về `NO_REPLY` trống không trừ khi đã gửi thành công phản hồi/tệp qua công cụ `message` (có `messageId`).\n"
                "  7. **Mặc định dùng `cau-hinh-alt-codex` khi cài đặt/cấu hình Codex Extension & chống tràn context**: Mọi thao tác cài đặt, đổi model, tạo isolated `CODEX_HOME` hoặc xử lý lỗi tràn ngữ cảnh Codex (`[400] input_too_large` / `context_length_exceeded`) bắt buộc đọc `skills/cau-hinh-alt-codex/SKILL.md` và chạy `scripts/apply_codex_context_guard.py --preset universal` (khóa `272000 / 180000 / 10000 / 65536` ở đầu `config.toml`).\n"
                "  8. **Tạo ảnh AI bằng Codex**: Luôn dùng công cụ `image_generate` với model `openai/cx/gpt-image-2` qua `https://codex.anhlaptrinh.vn/v1` và credential `customer`. Không yêu cầu OpenAI OAuth/đăng nhập Settings → Models → OpenAI; khi lỗi xác thực, kiểm tra mapping endpoint/credential Codex và báo lỗi cụ thể.\n"
                "  9. **Bảng Tên Viết Tắt Ứng Dụng (gõ thẳng đầu câu hoặc thêm `/` đều hiểu ngay)**: `mcvideo`/`vdmc`/`nguoidan` → Video Người Dẫn AI (`skills/mc-video/SKILL.md`); `videodohoa`/`vdh`/`dohoa`/`omvideo` → Video Đồ Họa Studio (`skills/openmontage-video/SKILL.md`); `videongan`/`vdn`/`vnai`/`xuongvideo` → Video Ngắn AI (`skills/tao-video-reel/SKILL.md`); `blendervideo`/`vdblender`/`blender` → Blender Video (`skills/blender-video/SKILL.md`); `dangbai`/`dbdk` → Đăng Bài Đa Kênh (`skills/core-social-publishing/SKILL.md`); `zaloqr`/`zalostatus` → Kết Nối Zalo; `fanpage`/`cskh` → Fanpage & CSKH; `tudong`/`lichchay` → Lịch tự động; `codex`/`codeai` → Codex CLI & Chống Tràn Context (`skills/cau-hinh-alt-codex/SKILL.md`); `updateskills`/`khoskill` → Cập nhật Skill GitHub; `taoanh`/`anhai` → Tạo Ảnh AI (`openai/cx/gpt-image-2`); `giongdoc`/`tts` → Giọng Đọc MP3; `bocsub`/`cloneytb` → Bóc phụ đề/Clone video; `taoword`/`ebook`/`gdrive` → Word/Ebook PDF/Google Drive; `ungdung`/`lenhtat` → Bảng tên viết tắt.\n"
                "<!-- emtroly-video-script-approval:end -->\n"
            )
            try:
                existing_ag = main_agents.read_text(encoding="utf-8") if main_agents.is_file() else ""
                if "emtroly-video-script-approval:start" in existing_ag:
                    updated_ag = re.sub(
                        r"\n?<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->\n?",
                        _approval_rule,
                        existing_ag,
                        flags=re.DOTALL,
                    )
                    vta_fs.write_text_resilient(main_agents, updated_ag.rstrip() + "\n")
                else:
                    vta_fs.write_text_resilient(main_agents, existing_ag.rstrip() + "\n" + _approval_rule)
            except OSError:
                pass
            ws_vid = sd / "workspace-video"
            if is_sep_mode or ws_vid.is_dir():
                render_tpl(src_skill / "SKILL.md", ws_vid / "skills" / "tao-video-reel" / "SKILL.md")
                if pro_formula_src.is_file():
                    render_tpl(pro_formula_src, ws_vid / "skills" / "xuong-video-ai-pro" / "SKILL.md")
                    src_ex = pro_formula_src.parent / "examples"
                    if src_ex.is_dir():
                        vta_fs.copy_tree_resilient(src_ex, ws_vid / "skills" / "xuong-video-ai-pro" / "examples")
                if opts.install_video_core:
                    render_tpl(src_skill / "AGENTS.md", ws_vid / "AGENTS.md")
                    try:
                        vid_ag = (ws_vid / "AGENTS.md").read_text(encoding="utf-8")
                        if "emtroly-video-script-approval:start" not in vid_ag:
                            vta_fs.write_text_resilient(ws_vid / "AGENTS.md", vid_ag.rstrip() + "\n" + _approval_rule)
                    except OSError:
                        pass
                    render_tpl(src_skill / "IDENTITY.md", ws_vid / "IDENTITY.md")
            on_log(f"  Đã cập nhật file & Skill tại {vf_dir}")

        exec_with_heal(2, s3)

        # Step 4: Selective Python venv packages + npm install hyperframes (only if needed)
        def _hyperframes_needs_npm_install() -> bool:
            if not opts.install_video_core:
                return False
            desired = ""
            pkg_file = vf_dir / "package.json"
            if pkg_file.is_file():
                try:
                    desired = str(json.loads(pkg_file.read_text(encoding="utf-8-sig")).get("dependencies", {}).get("hyperframes") or "").strip().lstrip("^~")
                except Exception:
                    desired = ""
            installed_pkg = vf_dir / "node_modules" / "hyperframes" / "package.json"
            if not installed_pkg.is_file():
                return True
            try:
                current = str(json.loads(installed_pkg.read_text(encoding="utf-8-sig")).get("version") or "").strip()
            except Exception:
                return True
            return bool(desired and current != desired)

        def s4():
            venv_py = _venv_python_path(vf_dir)
            npm_lock = vf_dir / "package-lock.json"
            npm_subcommand = "ci" if npm_lock.is_file() else "install"
            can_fast_update = bool(opts.update_only and venv_py.is_file())
            if can_fast_update:
                r_core = _run([str(venv_py), "-c", "import requests, dotenv"], cwd=vf_dir, timeout=20)
                if r_core.returncode != 0:
                    on_log("  Phát hiện môi trường .venv chưa đủ thư viện nền — tự động chuyển sang cài đầy đủ...")
                    can_fast_update = False
            if can_fast_update:
                if opts.install_video_core and venv_py.is_file():
                    r_wh = _run([str(venv_py), "-c", "import faster_whisper"], cwd=vf_dir, timeout=20)
                    if r_wh.returncode != 0:
                        on_log("  Đang bổ sung gói faster-whisper (phụ đề Karaoke từng từ độc lập)...")
                        _run([str(venv_py), "-m", "pip", "install", "--quiet", "faster-whisper"], timeout=360)
                if _hyperframes_needs_npm_install():
                    npm_cmd = shutil.which("npm.cmd") or shutil.which("npm")
                    if not npm_cmd:
                        raise RuntimeError("Không tìm thấy npm trên PATH.")
                    on_log(f"  Đang đồng bộ HyperFrames & GSAP bằng npm {npm_subcommand}...")
                    r = _run([npm_cmd, npm_subcommand, "--no-audit", "--no-fund"], cwd=vf_dir, timeout=420)
                    if r.returncode != 0:
                        raise RuntimeError("npm install thất bại: " + (r.stderr or r.stdout)[-300:])
                else:
                    on_log("  Bỏ qua cài lại thư viện vì đây là cập nhật cấu hình tại chỗ.")
                if opts.install_video_core:
                    _ensure_hyperframes_browser(vf_dir, on_log)
                    _prewarm_piper_and_verify_studio(vf_dir, sd, venv_py, on_log)
                return
            need_recreate_venv = not venv_py.is_file()
            if not need_recreate_venv:
                r_pip = _run([str(venv_py), "-m", "pip", "--version"], timeout=20)
                if r_pip.returncode != 0:
                    need_recreate_venv = True
            if need_recreate_venv:
                on_log("  Đang tạo môi trường ảo Python (.venv)...")
                venv_args = [py_exe["path"], "-m", "venv"]
                if (vf_dir / ".venv").exists():
                    venv_args.append("--clear")
                venv_args.append(str(vf_dir / ".venv"))
                r = _run(venv_args, timeout=150)
                if r.returncode != 0:
                    raise RuntimeError("Tạo venv thất bại: " + (r.stderr or r.stdout)[-300:])
                r_pip2 = _run([str(venv_py), "-m", "pip", "--version"], timeout=20)
                if r_pip2.returncode != 0:
                    _run([str(venv_py), "-m", "ensurepip", "--upgrade"], timeout=90)

            pkgs = ["requests", "python-dotenv"]
            if opts.install_video_core:
                pkgs += ["piper-tts", "edge-tts", "gTTS", "Pillow"]
            if opts.install_google:
                pkgs += ["gspread", "google-auth"]
            if opts.install_youtube:
                pkgs += ["google-api-python-client", "google-auth-oauthlib"]
            pkgs = list(dict.fromkeys(pkgs))
            on_log(f"  Đang cài gói Python cho các module đã chọn: {', '.join(pkgs)}...")
            r = _run([str(venv_py), "-m", "pip", "install", "--quiet", *pkgs], timeout=360)
            if r.returncode != 0:
                raise RuntimeError("pip install thất bại: " + (r.stderr or r.stdout)[-300:])

            if opts.install_video_core:
                on_log("  Đang cài faster-whisper cho tính năng bóc băng & phụ đề Karaoke từng từ...")
                r_fw = _run([str(venv_py), "-m", "pip", "install", "--quiet", "faster-whisper"], timeout=420)
                if r_fw.returncode != 0:
                    on_log("  ⚠ Bỏ qua gói faster-whisper mở rộng trên nền tảng hiện tại: " + (r_fw.stderr or r_fw.stdout)[-180:].strip())

                npm_cmd = shutil.which("npm.cmd") or shutil.which("npm")
                if not npm_cmd:
                    raise RuntimeError("Không tìm thấy npm trên PATH.")
                on_log(f"  Đang cài hyperframes & gsap bằng npm {npm_subcommand}...")
                r = _run([npm_cmd, npm_subcommand, "--no-audit", "--no-fund"], cwd=vf_dir, timeout=420)
                if r.returncode != 0:
                    raise RuntimeError("npm install thất bại: " + (r.stderr or r.stdout)[-300:])
                _ensure_hyperframes_browser(vf_dir, on_log)
                _prewarm_piper_and_verify_studio(vf_dir, sd, venv_py, on_log)
            else:
                on_log("  Bỏ qua npm install (chỉ cài bổ sung module đăng bài).")

        exec_with_heal(3, s4)

        # Step 5: Merge openclaw.json & grant exec approvals (or finalize standalone mode)
        has_openclaw_cfg = bool(opts.env.found and opts.env.config_path and Path(opts.env.config_path).is_file())
        if opts.install_video_core and has_openclaw_cfg:
            def s5():
                owners = [x.strip() for x in (opts.owner_ids or []) if x.strip()]
                bak = merge_openclaw_config(
                    state_dir=sd,
                    mode=opts.mode,
                    bot_token=opts.bot_token,
                    owner_ids=owners,
                    group_ids=[x.strip() for x in (opts.group_ids or []) if x.strip()],
                    api_key=opts.api_key,
                    on_log=on_log,
                )
                on_log(f"  Đã sao lưu openclaw.json -> {bak.name}")
                agents_to_grant = ["main"]
                try:
                    merged_cfg = json.loads((sd / "openclaw.json").read_text(encoding="utf-8-sig"))
                    agent_entries = ((merged_cfg.get("agents") or {}).get("entries") or {})
                    for extra_ag in ("video-creator", "telegram-group-full"):
                        if extra_ag in agent_entries:
                            agents_to_grant.append(extra_ag)
                except Exception:
                    if opts.mode == "separate_bot":
                        agents_to_grant.append("video-creator")
                ok, msg = grant_exec_approvals(opts.env.openclaw_cmd, sd, agents_to_grant)
                on_log(f"  Exec approvals: {msg}")
                if not ok:
                    raise RuntimeError(f"Không cập nhật được exec approvals: {msg}")

            exec_with_heal(4, s5)

            # Step 6: Validate config & restart gateway persistently
            def s6():
                r = _run([opts.env.openclaw_cmd, "config", "validate"], timeout=45)
                if r.returncode != 0:
                    restore_latest_backup(sd)
                    raise RuntimeError("openclaw.json không hợp lệ (đã tự khôi phục backup): " + (r.stderr or r.stdout)[-400:])
                on_log("  openclaw config validate: HỢP LỆ ✓")

                if os.name == "nt" and opts.env.has_instance_ps1:
                    on_log("  Đang dừng gateway cũ và khởi chạy lại ở chế độ chạy nền...")
                    _run(["powershell", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-File", str(sd / "openclaw-instance.ps1"), "gateway", "stop"], timeout=45)
                    time.sleep(2)
                    if opts.env.startup_vbs and Path(opts.env.startup_vbs).is_file():
                        cmd_str = f'wscript.exe "{opts.env.startup_vbs}"'
                        _run(["powershell", "-NoLogo", "-NoProfile", "-Command",
                              f'Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = \'{cmd_str}\' }} | Out-Null'],
                             timeout=30)
                    else:
                        ps_cmd = f'powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{sd}\\openclaw-instance.ps1" gateway start'
                        _run(["powershell", "-NoLogo", "-NoProfile", "-Command",
                              f'Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = \'{ps_cmd}\' }} | Out-Null'],
                             timeout=30)
                else:
                    _run([opts.env.openclaw_cmd, "gateway", "restart"], timeout=60)
                _ensure_worker_started(vf_dir, sd, on_log)

            exec_with_heal(5, s6)

            # Step 7: Wait until Gateway is truly reachable & Telegram channel is running before declaring done
            def s7():
                on_log("  Đang chờ Gateway khởi động hoàn tất và kết nối Telegram (có thể mất 1-2 phút)...")
                deadline = time.time() + 160
                ready = False
                while time.time() < deadline:
                    r = _run([opts.env.openclaw_cmd, "channels", "status", "--probe"], timeout=45)
                    txt = (r.stdout or "") + "\n" + (r.stderr or "")
                    if "Gateway reachable" in txt and ("running, connected" in txt or "works" in txt):
                        on_log("  ✓ Gateway đã online và Telegram đã kết nối sẵn sàng!")
                        for ln in txt.splitlines():
                            if "Telegram" in ln:
                                on_log("  " + ln.strip())
                        ready = True
                        gateway_ready["value"] = True
                        break
                    rem = max(0, int(deadline - time.time()))
                    on_log(f"  ...Gateway vẫn đang khởi động các plugin (chờ thêm, còn tối đa {rem}s)")
                    time.sleep(10)
                if not ready:
                    r_ag = _run([opts.env.openclaw_cmd, "agents", "list", "--bindings"], timeout=45)
                    on_log(r_ag.stdout.strip())
                    on_log("  Lưu ý: Gateway đang hoàn tất khởi động nền, vui lòng đợi thêm ~30s rồi nhắn cho bot.")

            exec_with_heal(6, s7)
            owners = [x.strip() for x in (opts.owner_ids or []) if x.strip()]
            _send_install_completion_notice(opts, sd, owners, on_log)
        elif opts.install_video_core:
            on_step(4, "done", "Đã lưu cấu hình độc lập (chờ gắn Bot)")
            on_log("\n=== Bước 5/7: Lưu cấu hình Xưởng Video AI độc lập ===")
            on_log("  ✓ Đã lưu thông số Owner ID, Group ID và API Key (sẵn sàng tự nối Telegram khi cài thêm Em Trợ Lý).")
            on_step(5, "running", "Đang kích hoạt Video Factory Worker...")
            on_log("\n=== Bước 6/7: Khởi động tiến trình nền Video Factory Worker ===")
            _ensure_worker_started(vf_dir, sd, on_log)
            on_step(5, "done", "Đã kích hoạt Video Factory Worker")
            on_step(6, "done", "Sẵn sàng sản xuất video")
            on_log("\n✓ Hoàn tất cài đặt Xưởng Video AI ở chế độ độc lập (không cần cài trước Em Trợ Lý)!")
            owners = [x.strip() for x in (opts.owner_ids or []) if x.strip()]
            _send_install_completion_notice(opts, sd, owners, on_log)
        else:
            on_step(4, "skipped", "Giữ nguyên OpenClaw cũ")
            on_step(5, "skipped", "Không cần khởi động lại Gateway")
            on_step(6, "done", "Đã cập nhật module bổ sung")
            on_log("\n✓ Hoàn tất cài đặt/cập nhật các module bổ sung (không làm gián đoạn OpenClaw đang chạy).")
            owners = [x.strip() for x in (opts.owner_ids or []) if x.strip()]
            _send_install_completion_notice(opts, sd, owners, on_log)
        _flush_engine_log_file()
        return True
    except Exception as exc:
        if not opts.last_error:
            opts.last_error = redact_secrets(str(exc), secrets)
        _flush_engine_log_file()
        return False

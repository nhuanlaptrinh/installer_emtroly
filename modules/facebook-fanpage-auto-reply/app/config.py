# -*- coding: utf-8 -*-
"""Configuration loader, .env parser/updater, and OpenClaw discovery helpers."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import APP_ID


DEFAULT_SYSTEM_PROMPT = (
    "Bạn là trợ lý chăm sóc khách hàng chuyên nghiệp của Fanpage. "
    "Hãy trả lời lịch sự, ngắn gọn, đúng trọng tâm bằng tiếng Việt tự nhiên, "
    "chỉ dựa vào thông tin trong kho tri thức được cung cấp; nếu không chắc chắn, "
    "hãy hẹn khách để nhân viên tư vấn hỗ trợ thêm."
)

DEFAULT_FALLBACK_REPLY = (
    "Cảm ơn anh/chị đã nhắn tin cho Fanpage! Hiện trợ lý đang bận xử lý, "
    "nhân viên tư vấn sẽ phản hồi anh/chị trong ít phút tới ạ."
)

DEFAULT_MOOD_APOLOGY_REPLY = (
    "Dạ em thành thật xin lỗi {name} vì trải nghiệm chưa tốt này ạ. "
    "Em đã chuyển ngay phản ánh của mình lên Quản lý Fanpage để kiểm tra và trực tiếp liên hệ hỗ trợ mình sớm nhất. "
    "Mong mình thông cảm chờ bên em ít phút nhé ạ!"
)


def get_app_root(explicit_root: str | Path | None = None) -> Path:
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()
    env_root = os.environ.get("FANPAGE_APP_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        return (Path(local_app) / "EmTroLy" / "Apps" / APP_ID).resolve()
    return (Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / APP_ID).resolve()


def resolve_runtime_python() -> list[str]:
    """Resolve a real Python 3.10+ interpreter (safe under frozen PyInstaller & WindowsApps Store stubs)."""
    if not getattr(sys, "frozen", False) and sys.executable and "windowsapps" not in sys.executable.lower():
        exe_path = Path(sys.executable)
        if exe_path.is_file():
            return [str(exe_path)]

    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        prog_files = os.environ.get("ProgramFiles", "").strip()
        candidates: list[Path] = []
        if local_app:
            dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
            candidates.extend([dep_base / "python313" / "python.exe", dep_base / "python312" / "python.exe"])
            candidates.extend(sorted((Path(local_app) / "Programs" / "Python").glob("Python3*/python.exe"), reverse=True))
        if prog_files:
            candidates.extend(sorted(Path(prog_files).glob("Python3*/python.exe"), reverse=True))
        for cand in candidates:
            if cand.is_file() and "windowsapps" not in str(cand).lower():
                return [str(cand)]
        which_py = shutil.which("python")
        if which_py and "windowsapps" not in which_py.lower():
            return [which_py]
        which_launcher = shutil.which("py")
        if which_launcher:
            return [which_launcher, "-3"]
        return [sys.executable]

    dep_root = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
    if dep_root.is_dir():
        for d in sorted(dep_root.glob("python*"), reverse=True):
            for name in ("python3.13", "python3.12", "python3"):
                cand = d / "bin" / name
                if cand.is_file() and os.access(cand, os.X_OK):
                    return [str(cand)]
    for sys_py in ("python3.13", "python3.12", "python3.11", "python3"):
        found = shutil.which(sys_py)
        if found:
            return [found]
    if getattr(sys, "frozen", False) and Path(sys.executable).is_file():
        return [str(sys.executable), "--run-python-script"]
    return [sys.executable]


def _unquote_env_value(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        inner = val[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                if nxt in ('"', "\\"):
                    out.append(nxt)
                    i += 2
                    continue
                if nxt == "n":
                    out.append("\n")
                    i += 2
                    continue
                if nxt == "r":
                    out.append("\r")
                    i += 2
                    continue
            out.append(ch)
            i += 1
        return "".join(out)
    if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
        return val[1:-1]
    if " #" in val:
        return val.split(" #", 1)[0].strip()
    return val


def format_env_value(value: Any) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ").strip()
    if text == "":
        return ""
    if any(ch.isspace() for ch in text) or any(ch in text for ch in ('"', "'", "#", "=", "\\")):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        trimmed = raw_line.strip()
        if not trimmed or trimmed.startswith("#"):
            continue
        match = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", trimmed)
        if not match:
            continue
        key = match.group(1).strip()
        val = _unquote_env_value(match.group(2))
        values[key] = val
    return values


def parse_env_file(env_path: Path) -> dict[str, str]:
    if not env_path.is_file():
        return {}
    return parse_env_text(env_path.read_text(encoding="utf-8", errors="replace"))


def restrict_private_path(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    try:
        username = os.environ.get("USERNAME", "").strip()
        domain = os.environ.get("USERDOMAIN", "").strip()
        user = f"{domain}\\{username}" if domain and username else username
        if not user:
            return
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=12,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def update_env_file(env_path: Path, updates: dict[str, Any], *, remove_keys: tuple[str, ...] = ()) -> dict[str, str]:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing = env_path.read_text(encoding="utf-8", errors="replace") if env_path.is_file() else ""
    lines = existing.splitlines()
    pending = {str(k).strip(): str(v if v is not None else "") for k, v in updates.items() if str(k).strip()}
    remove_set = {str(k).strip() for k in remove_keys if str(k).strip()}

    output: list[str] = []
    for raw_line in lines:
        trimmed = raw_line.strip()
        if trimmed and not trimmed.startswith("#"):
            match = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", trimmed)
            if match:
                key = match.group(1).strip()
                if key in remove_set and key not in pending:
                    continue
                if key in pending:
                    val = pending.pop(key)
                    output.append(f"{key}={format_env_value(val)}")
                    continue
        output.append(raw_line)

    if pending:
        if output and output[-1].strip():
            output.append("")
        for key, val in pending.items():
            output.append(f"{key}={format_env_value(val)}")

    content = ("\n".join(output).rstrip() + "\n") if output else ""
    tmp_path = env_path.with_suffix(env_path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8", newline="\n")
    os.replace(tmp_path, env_path)
    restrict_private_path(env_path)
    return parse_env_file(env_path)


def _as_bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "bat", "bật"}


def _as_int(raw: str | None, default: int, *, minimum: int = 1, maximum: int = 86400) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def _as_float(raw: str | None, default: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def resolve_openclaw_roots() -> list[Path]:
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    if configured:
        cfg = Path(configured).expanduser()
        if cfg.is_file():
            return [cfg.parent.resolve()]

    raw_home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
    home = Path(raw_home).expanduser() if raw_home else Path.home()
    candidates = [
        home / "openclaw",
        *sorted(home.glob(".openclaw-member-*")),
        home / ".openclaw",
    ]
    roots: list[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        if (cand / "openclaw.json").is_file():
            resolved = cand.resolve()
            if resolved not in seen:
                seen.add(resolved)
                roots.append(resolved)
    return roots


def _read_codex_dir_ai_config(codex_dir: Path) -> dict[str, str]:
    info = {"api_key": "", "base_url": "", "model": ""}
    if not codex_dir.is_dir():
        return info
    auth_file = codex_dir / "auth.json"
    if auth_file.is_file():
        try:
            auth_doc = json.loads(auth_file.read_text(encoding="utf-8-sig"))
            if isinstance(auth_doc, dict) and str(auth_doc.get("OPENAI_API_KEY") or "").strip():
                info["api_key"] = str(auth_doc["OPENAI_API_KEY"]).strip()
        except (OSError, ValueError):
            pass
    if not info["api_key"]:
        parsed_env = parse_env_file(codex_dir / ".env")
        if parsed_env.get("OPENAI_API_KEY"):
            info["api_key"] = parsed_env["OPENAI_API_KEY"].strip()
        if parsed_env.get("OPENAI_BASE_URL"):
            info["base_url"] = parsed_env["OPENAI_BASE_URL"].strip()
    toml_file = codex_dir / "config.toml"
    if toml_file.is_file():
        try:
            toml_txt = toml_file.read_text(encoding="utf-8-sig", errors="replace")
            m_model = re.search(r'(?m)^\s*model\s*=\s*["\']([^"\']+)["\']', toml_txt)
            if m_model and m_model.group(1).strip():
                info["model"] = m_model.group(1).strip()
            m_url = re.search(r'(?m)^\s*base_url\s*=\s*["\']([^"\']+)["\']', toml_txt)
            if m_url and m_url.group(1).strip():
                info["base_url"] = m_url.group(1).strip()
        except OSError:
            pass
    return info


def discover_inherited_ai_candidates() -> list[dict[str, str]]:
    """Return ordered fallback AI {api_key, base_url, model} candidates from local Codex & OpenClaw."""
    candidates: list[dict[str, str]] = []
    seen_keys: set[str] = set()

    def _push(api_key: str, base_url: str, model: str) -> None:
        k = (api_key or "").strip()
        if not k or k in seen_keys:
            return
        seen_keys.add(k)
        candidates.append(
            {
                "api_key": k,
                "base_url": (base_url or "https://codex.anhlaptrinh.vn/v1").strip(),
                "model": (model or "gpt-6.2-sol").strip(),
            }
        )

    raw_home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
    home = Path(raw_home).expanduser() if raw_home else Path.home()
    local_app = os.environ.get("LOCALAPPDATA", "").strip()

    codex_dirs: list[Path] = []
    if local_app:
        codex_dirs.append(Path(local_app) / "EmTroLy" / "Codex")
    codex_dirs.append(home / ".codex")

    for cdir in codex_dirs:
        cinfo = _read_codex_dir_ai_config(cdir)
        if cinfo["api_key"]:
            _push(cinfo["api_key"], cinfo["base_url"], cinfo["model"])

    for root in resolve_openclaw_roots():
        sec_file = root / "member-provider.secret"
        sec_key = ""
        if sec_file.is_file():
            try:
                sec_key = sec_file.read_text(encoding="utf-8-sig", errors="ignore").strip()
            except OSError:
                sec_key = ""
        cfg_file = root / "openclaw.json"
        if not cfg_file.is_file():
            if sec_key:
                _push(sec_key, "https://codex.anhlaptrinh.vn/v1", "")
            continue
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            if sec_key:
                _push(sec_key, "https://codex.anhlaptrinh.vn/v1", "")
            continue

        oc_key = ""
        oc_url = ""
        oc_model = ""
        providers = (cfg.get("models") or {}).get("providers") or {}
        if isinstance(providers, dict):
            for prov in providers.values():
                if not isinstance(prov, dict):
                    continue
                ak = prov.get("apiKey")
                if not oc_key and isinstance(ak, str) and ak.strip():
                    oc_key = ak.strip()
                if not oc_url and str(prov.get("baseUrl") or "").strip():
                    oc_url = str(prov["baseUrl"]).strip()
                models_list = prov.get("models") or []
                if not oc_model and isinstance(models_list, list) and models_list:
                    first = models_list[0]
                    if isinstance(first, dict) and first.get("id"):
                        oc_model = str(first["id"]).strip()
                    elif isinstance(first, str):
                        oc_model = first.strip()
        default_model = (((cfg.get("agents") or {}).get("defaults") or {}).get("model") or {}).get("primary")
        if not oc_model and isinstance(default_model, str) and default_model.strip():
            model_val = default_model.strip()
            if "/" in model_val:
                model_val = model_val.split("/", 1)[1]
            oc_model = model_val
        if sec_key:
            _push(sec_key, oc_url, oc_model)
        if oc_key:
            _push(oc_key, oc_url, oc_model)

    return candidates


def discover_inherited_ai_config() -> dict[str, str]:
    """Read primary fallback AI API key/base_url/model from EmTroLy Codex or OpenClaw."""
    cands = discover_inherited_ai_candidates()
    if cands:
        return dict(cands[0])
    return {"api_key": "", "base_url": "", "model": ""}


def load_bundled_facebook_oauth(app_root: Path | None = None) -> dict[str, str]:
    """Load build-time bundled Facebook OAuth App ID/Secret if available."""
    module_dir = Path(__file__).resolve().parents[1]
    repo_modules = module_dir.parent
    candidates: list[Path] = []
    if app_root is not None:
        candidates.append(Path(app_root) / "installer" / "app_oauth_config.json")
    candidates.extend(
        [
            module_dir / "installer" / "app_oauth_config.json",
            repo_modules / "video-factory-member" / "installer" / "app_oauth_config.json",
        ]
    )
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8-sig"))
            fb = data.get("facebook") if isinstance(data, dict) else None
            if isinstance(fb, dict):
                aid = str(fb.get("app_id") or "").strip()
                asec = str(fb.get("app_secret") or "").strip()
                if aid and asec:
                    return {"app_id": aid, "app_secret": asec}
        except (OSError, ValueError):
            continue
    return {"app_id": "", "app_secret": ""}


def discover_telegram_owners(roots: list[Path] | None = None) -> tuple[str, list[str]]:
    token = ""
    owners: list[str] = []
    for oc_root in roots if roots is not None else resolve_openclaw_roots():
        tf = oc_root / "telegram.token"
        if not token and tf.is_file():
            try:
                raw = re.sub(r"\s+", "", tf.read_text(encoding="utf-8", errors="ignore").strip())
                m = re.fullmatch(r"(?i)(?:bot)?([0-9]{5,}:[A-Za-z0-9_-]{20,})", raw)
                if m:
                    token = m.group(1)
            except OSError:
                pass
        cfg_file = oc_root / "openclaw.json"
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                tg = (cfg.get("channels") or {}).get("telegram") or {}
                if not token and isinstance(tg, dict):
                    cand_tokens: list[str] = [str(tg.get("botToken") or "").strip()]
                    accts = tg.get("accounts")
                    if isinstance(accts, dict):
                        def_acct = str(tg.get("defaultAccount") or "default").strip()
                        if isinstance(accts.get(def_acct), dict):
                            cand_tokens.append(str(accts[def_acct].get("botToken") or "").strip())
                        for av in accts.values():
                            if isinstance(av, dict):
                                cand_tokens.append(str(av.get("botToken") or "").strip())
                    for ct in cand_tokens:
                        m_t = re.fullmatch(r"(?i)(?:bot)?([0-9]{5,}:[A-Za-z0-9_-]{20,})", re.sub(r"\s+", "", ct))
                        if m_t:
                            token = m_t.group(1)
                            break
                for item in (cfg.get("commands") or {}).get("ownerAllowFrom") or []:
                    m_o = re.fullmatch(r"(?i)telegram:([1-9][0-9]*)", str(item).strip())
                    if m_o and m_o.group(1) not in owners:
                        owners.append(m_o.group(1))
                if not owners and isinstance(tg, dict):
                    for item in tg.get("allowFrom") or []:
                        m_a = re.fullmatch(r"(?i)(?:telegram:)?([1-9][0-9]*)", str(item).strip())
                        if m_a and m_a.group(1) not in owners:
                            owners.append(m_a.group(1))
            except (OSError, ValueError):
                pass
    return token, owners


@dataclass
class AppConfig:
    app_root: Path
    env_path: Path
    db_path: Path
    knowledge_dir: Path
    history_dir: Path
    reports_dir: Path
    meta_access_token: str = ""
    meta_page_id: str = ""
    meta_page_name: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    oauth_app_id: str = ""
    oauth_app_secret: str = ""
    bundled_oauth_ready: bool = False
    meta_verify_token: str = ""
    meta_graph_base_url: str = "https://graph.facebook.com"
    meta_graph_version: str = "v22.0"
    ai_reply_api_key: str = ""
    ai_reply_base_url: str = ""
    ai_reply_model: str = "gpt-4o-mini"
    webhook_api_key: str = ""
    webhook_base_url: str = ""
    dry_run: bool = True
    paused: bool = True
    auto_reply_comments: bool = True
    auto_like_comments: bool = True
    auto_reply_inbox: bool = True
    private_reply_on_comment: bool = False
    hide_phone_comments: bool = True
    hot_lead_telegram_alert: bool = True
    returning_customer_memory: bool = True
    mood_guard_enabled: bool = True
    mood_apology_reply: str = DEFAULT_MOOD_APOLOGY_REPLY
    poll_interval_seconds: int = 5
    human_pause_minutes: int = 60
    lookback_hours: int = 24
    webhook_enabled: bool = False
    webhook_host: str = "127.0.0.1"
    webhook_port: int = 8820
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8825
    daily_report_time: str = "21:00"
    daily_report_telegram: bool = True
    timezone_offset_hours: float = 7.0
    brand_name: str = "Fanpage"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    fallback_reply: str = DEFAULT_FALLBACK_REPLY
    psid_salt: str = "emtroly-fanpage"
    workspace_knowledge_dir: Path | None = None
    mirror_knowledge_dir: Path | None = None
    role_preset: str = "custom"
    knowledge_sheet_url: str = ""
    last_sheet_sync_at: str = ""

    @property
    def mirror_dirs(self) -> list[Path]:
        if self.mirror_knowledge_dir and self.mirror_knowledge_dir.resolve() != self.knowledge_dir.resolve():
            return [self.mirror_knowledge_dir]
        return []

    @classmethod
    def load(cls, app_root: str | Path | None = None) -> "AppConfig":
        root = get_app_root(app_root)
        env_path = root / ".env"
        env = parse_env_file(env_path)

        page_name = env.get("META_PAGE_NAME", "").strip()
        brand_name = env.get("BRAND_NAME", "").strip() or page_name or "Fanpage"
        graph_base = (env.get("META_GRAPH_BASE_URL", "").strip() or "https://graph.facebook.com").rstrip("/")
        ai_key = env.get("AI_REPLY_API_KEY", "").strip()
        ai_base = env.get("AI_REPLY_BASE_URL", "").strip()
        ai_model = env.get("AI_REPLY_MODEL", "").strip()
        if not ai_key or not ai_base:
            inherited = discover_inherited_ai_config()
            if not ai_key:
                ai_key = inherited["api_key"]
            if not ai_base:
                ai_base = inherited["base_url"]
            if not ai_model and inherited["model"]:
                ai_model = inherited["model"]

        custom_app_id = env.get("META_APP_ID", "").strip()
        custom_app_secret = env.get("META_APP_SECRET", "").strip()
        bundled_fb = load_bundled_facebook_oauth(root)
        use_bundled = False
        eff_app_id = custom_app_id
        eff_app_secret = custom_app_secret
        if not (eff_app_id and eff_app_secret) and bundled_fb["app_id"] and bundled_fb["app_secret"]:
            eff_app_id = bundled_fb["app_id"]
            eff_app_secret = bundled_fb["app_secret"]
            use_bundled = True

        page_id = env.get("META_PAGE_ID", "").strip()
        page_bucket = re.sub(r"[^A-Za-z0-9_-]+", "_", page_id) if page_id else "default"

        # Resolve primary workspace knowledge directory when running on an OpenClaw host
        # (kept isolated in sandboxed temp unit tests unless EMTROLY_FANPAGE_WORKSPACE_DIR is explicitly set)
        explicit_ws = os.environ.get("EMTROLY_FANPAGE_WORKSPACE_DIR", "").strip()
        ws_kb_dir: Path | None = None
        if explicit_ws:
            ws_kb_dir = Path(explicit_ws).expanduser().resolve() / "fanpage-knowledge" / page_bucket
        else:
            try:
                is_default_app_root = root.resolve() == get_app_root(None).resolve()
            except OSError:
                is_default_app_root = False
            if is_default_app_root:
                oc_roots = resolve_openclaw_roots()
                if oc_roots:
                    ws_kb_dir = oc_roots[0] / "workspace" / "fanpage-knowledge" / page_bucket

        legacy_kb_dir = root / "knowledge"
        per_page_mirror = legacy_kb_dir / page_bucket if ws_kb_dir is not None else legacy_kb_dir
        primary_kb_dir = ws_kb_dir if ws_kb_dir is not None else legacy_kb_dir

        if ws_kb_dir is not None:
            ws_kb_dir.mkdir(parents=True, exist_ok=True)
            per_page_mirror.mkdir(parents=True, exist_ok=True)
            # One-time migration of any existing top-level knowledge/*.md into workspace/fanpage-knowledge/<page_id>/
            has_ws_docs = any(
                p.is_file() and p.suffix.lower() in {".md", ".txt"}
                for p in ws_kb_dir.iterdir()
            )
            if not has_ws_docs and legacy_kb_dir.is_dir():
                for old_doc in legacy_kb_dir.iterdir():
                    if old_doc.is_file() and old_doc.suffix.lower() in {".md", ".txt"}:
                        txt = old_doc.read_text(encoding="utf-8", errors="replace")
                        (ws_kb_dir / old_doc.name).write_text(txt, encoding="utf-8", newline="\n")
                        (per_page_mirror / old_doc.name).write_text(txt, encoding="utf-8", newline="\n")

        from .knowledge import load_page_profile, save_page_profile

        profile = load_page_profile(primary_kb_dir)
        if ws_kb_dir is not None and page_id and (
            profile.get("page_id") != page_id or (page_name and profile.get("page_name") != page_name)
        ):
            profile = save_page_profile(
                primary_kb_dir,
                {"page_id": page_id, "page_name": page_name or brand_name},
                mirror_dirs=[per_page_mirror],
            )

        eff_system_prompt = (
            str(profile.get("system_prompt") or "").strip()
            or env.get("SYSTEM_PROMPT", "").strip()
            or DEFAULT_SYSTEM_PROMPT
        )
        eff_role_preset = str(profile.get("role_preset") or "custom").strip() or "custom"
        eff_sheet_url = (
            str(profile.get("knowledge_sheet_url") or "").strip()
            or env.get("KNOWLEDGE_SHEET_URL", "").strip()
        )
        eff_brand = str(profile.get("brand_name") or "").strip() or brand_name

        return cls(
            app_root=root,
            env_path=env_path,
            db_path=root / "state.sqlite3",
            knowledge_dir=primary_kb_dir,
            history_dir=root / "history",
            reports_dir=root / "reports",
            meta_access_token=env.get("META_ACCESS_TOKEN", "").strip(),
            meta_page_id=page_id,
            meta_page_name=page_name,
            meta_app_id=custom_app_id,
            meta_app_secret=custom_app_secret,
            oauth_app_id=eff_app_id,
            oauth_app_secret=eff_app_secret,
            bundled_oauth_ready=use_bundled,
            meta_verify_token=env.get("META_VERIFY_TOKEN", "").strip(),
            meta_graph_base_url=graph_base,
            meta_graph_version=env.get("META_GRAPH_VERSION", "").strip() or "v22.0",
            ai_reply_api_key=ai_key,
            ai_reply_base_url=ai_base.rstrip("/") if ai_base else "https://api.openai.com/v1",
            ai_reply_model=ai_model or "gpt-4o-mini",
            webhook_api_key=env.get("WEBHOOK_API_KEY", "").strip(),
            webhook_base_url=env.get("WEBHOOK_BASE_URL", "").strip().rstrip("/"),
            dry_run=_as_bool(env.get("DRY_RUN"), True),
            paused=_as_bool(env.get("PAUSED"), True),
            auto_reply_comments=_as_bool(env.get("AUTO_REPLY_COMMENTS"), True),
            auto_like_comments=_as_bool(env.get("AUTO_LIKE_COMMENTS"), True),
            auto_reply_inbox=_as_bool(env.get("AUTO_REPLY_INBOX"), True),
            private_reply_on_comment=_as_bool(env.get("PRIVATE_REPLY_ON_COMMENT"), False),
            hide_phone_comments=_as_bool(env.get("HIDE_PHONE_COMMENTS"), True),
            hot_lead_telegram_alert=_as_bool(env.get("HOT_LEAD_TELEGRAM_ALERT"), True),
            returning_customer_memory=_as_bool(env.get("RETURNING_CUSTOMER_MEMORY"), True),
            mood_guard_enabled=_as_bool(env.get("MOOD_GUARD_ENABLED"), True),
            mood_apology_reply=env.get("MOOD_APOLOGY_REPLY", "").strip() or DEFAULT_MOOD_APOLOGY_REPLY,
            poll_interval_seconds=_as_int(env.get("POLL_INTERVAL_SECONDS"), 5, minimum=3, maximum=3600),
            human_pause_minutes=_as_int(env.get("HUMAN_PAUSE_MINUTES"), 60, minimum=1, maximum=1440),
            lookback_hours=_as_int(env.get("LOOKBACK_HOURS"), 24, minimum=1, maximum=720),
            webhook_enabled=_as_bool(env.get("WEBHOOK_ENABLED"), False),
            webhook_host=env.get("WEBHOOK_HOST", "").strip() or "127.0.0.1",
            webhook_port=_as_int(env.get("WEBHOOK_PORT"), 8820, minimum=1024, maximum=65535),
            dashboard_host=env.get("DASHBOARD_HOST", "").strip() or "127.0.0.1",
            dashboard_port=_as_int(env.get("DASHBOARD_PORT"), 8825, minimum=1024, maximum=65535),
            daily_report_time=env.get("DAILY_REPORT_TIME", "").strip() or "21:00",
            daily_report_telegram=_as_bool(env.get("DAILY_REPORT_TELEGRAM"), True),
            timezone_offset_hours=_as_float(env.get("TIMEZONE_OFFSET_HOURS"), 7.0),
            brand_name=eff_brand,
            system_prompt=eff_system_prompt,
            fallback_reply=env.get("FALLBACK_REPLY", "").strip() or DEFAULT_FALLBACK_REPLY,
            psid_salt=env.get("PSID_HASH_SALT", "").strip() or "emtroly-fanpage",
            workspace_knowledge_dir=ws_kb_dir,
            mirror_knowledge_dir=per_page_mirror if ws_kb_dir is not None else None,
            role_preset=eff_role_preset,
            knowledge_sheet_url=eff_sheet_url,
            last_sheet_sync_at=str(profile.get("last_sheet_sync_at") or ""),
        )


def ensure_initialized_env(app_root: str | Path | None = None) -> Path:
    root = get_app_root(app_root)
    root.mkdir(parents=True, exist_ok=True)
    env_path = root / ".env"
    existing = parse_env_file(env_path)
    defaults: dict[str, str] = {
        "DRY_RUN": "true",
        "PAUSED": "true",
        "AUTO_REPLY_COMMENTS": "true",
        "AUTO_LIKE_COMMENTS": "true",
        "AUTO_REPLY_INBOX": "true",
        "PRIVATE_REPLY_ON_COMMENT": "false",
        "HIDE_PHONE_COMMENTS": "true",
        "HOT_LEAD_TELEGRAM_ALERT": "true",
        "RETURNING_CUSTOMER_MEMORY": "true",
        "MOOD_GUARD_ENABLED": "true",
        "POLL_INTERVAL_SECONDS": "5",
        "HUMAN_PAUSE_MINUTES": "60",
        "LOOKBACK_HOURS": "24",
        "WEBHOOK_ENABLED": "false",
        "WEBHOOK_HOST": "127.0.0.1",
        "WEBHOOK_PORT": "8820",
        "DASHBOARD_HOST": "127.0.0.1",
        "DASHBOARD_PORT": "8825",
        "DAILY_REPORT_TIME": "21:00",
        "DAILY_REPORT_TELEGRAM": "true",
        "TIMEZONE_OFFSET_HOURS": "7",
        "META_GRAPH_BASE_URL": "https://graph.facebook.com",
        "META_GRAPH_VERSION": "v22.0",
    }
    if not existing.get("META_VERIFY_TOKEN"):
        defaults["META_VERIFY_TOKEN"] = f"emtroly_{secrets.token_hex(12)}"
    if not existing.get("PSID_HASH_SALT"):
        defaults["PSID_HASH_SALT"] = secrets.token_hex(16)
    missing = {k: v for k, v in defaults.items() if not existing.get(k, "").strip()}
    if missing or not env_path.is_file():
        update_env_file(env_path, missing)
    return env_path

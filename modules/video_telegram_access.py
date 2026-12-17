#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared Telegram Bot, Owner ID, and Full-Access Group ID configurator for EmTroLy video apps.

Supports all three video applications:
- video-factory-ai (Video Ngắn AI / Xưởng Video AI)
- mc-video (Video Người Dẫn AI / MC Video)
- openmontage-video (Video Đồ Họa Studio / OpenMontage)

Rules:
1. Each video app may configure its own separate Telegram Bot Token, separate Owner ID(s),
   and/or separate Group ID(s).
2. All members inside a configured Group ID receive full runtime/tool permissions
   (no @mention required, full exec/process/fs/messaging tools, auto-approved without prompts).
3. Any omitted field (Bot Token or Owner/Group IDs) cleanly defaults to Em Trợ Lý's primary
   Telegram Bot, Owner IDs, and Group IDs without overwriting other apps' bots or Em Trợ Lý's owners.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import urllib.request
import uuid
from typing import Any


VIDEO_APP_SPECS: dict[str, dict[str, str | None]] = {
    "video-factory-ai": {
        "account_id": "trolyvideo",
        "agent_id": "video-creator",
        "agent_name": "Trợ Lý Video Ngắn AI",
        "token_filename": "telegram-video.token",
        "workspace_subdir": "workspace-video",
        "config_rel_path": "video-factory/config/telegram.json",
        "backup_tag": "videofactory",
        "plugin_id": None,
    },
    "mc-video": {
        "account_id": "trolymcvideo",
        "agent_id": "mc-video-creator",
        "agent_name": "Trợ Lý Video Người Dẫn AI",
        "token_filename": "telegram-mc-video.token",
        "workspace_subdir": "workspace-mc-video",
        "config_rel_path": "phongbanai-video/telegram.json",
        "backup_tag": "mc-video",
        "plugin_id": "phongbanai-video",
    },
    "openmontage-video": {
        "account_id": "trolyvideodohoa",
        "agent_id": "openmontage-creator",
        "agent_name": "Trợ Lý Video Đồ Họa Studio",
        "token_filename": "telegram-openmontage.token",
        "workspace_subdir": "workspace-openmontage",
        "config_rel_path": "openmontage-video/telegram.json",
        "backup_tag": "openmontage-video",
        "plugin_id": "openmontage-video",
    },
}

VIDEO_APP_ALIASES: dict[str, str] = {
    "video-factory-member": "video-factory-ai",
    "video-factory": "video-factory-ai",
    "phongbanai-video": "mc-video",
    "higgsfield": "higgsfield-video-mcp",
    "hfvideo": "higgsfield-video-mcp",
    "beatapi": "beatapi-video-mcp",
    "musevideo": "beatapi-video-mcp",
    "muse-video-2": "beatapi-video-mcp",
    "muse-video": "beatapi-video-mcp",
}

VIDEO_APP_SPECS["blender-video"] = {
    "account_id": "trolyblendervideo",
    "agent_id": "blender-video-creator",
    "agent_name": "Trợ Lý Blender Video",
    "token_filename": "telegram-blender-video.token",
    "workspace_subdir": "workspace-blender-video",
    "config_rel_path": "blender-video/telegram.json",
    "backup_tag": "blender-video",
    "plugin_id": "blender-video",
}

VIDEO_APP_SPECS["higgsfield-video-mcp"] = {
    "account_id": "trolyhiggsfield",
    "agent_id": "higgsfield-video-creator",
    "agent_name": "Trợ Lý Video Higgsfield",
    "token_filename": "telegram-higgsfield.token",
    "workspace_subdir": "workspace-higgsfield",
    "config_rel_path": "higgsfield-video-mcp/telegram.json",
    "backup_tag": "higgsfield-mcp",
    "plugin_id": None,
}

VIDEO_APP_SPECS["beatapi-video-mcp"] = {
    "account_id": "trolymusevideo",
    "agent_id": "beatapi-video-creator",
    "agent_name": "Trợ Lý Muse Video 2 (BeatAPI)",
    "token_filename": "telegram-beatapi-video.token",
    "workspace_subdir": "workspace-beatapi-video",
    "config_rel_path": "beatapi-video-mcp/telegram.json",
    "backup_tag": "beatapi-mcp",
    "plugin_id": None,
}

DEDICATED_VIDEO_ACCOUNTS: frozenset[str] = frozenset(
    str(spec["account_id"]) for spec in VIDEO_APP_SPECS.values() if spec.get("account_id")
)

GROUP_FULL_AGENT_ID = "telegram-group-full"

GROUP_FULL_ALSO_ALLOW = [
    "exec",
    "process",
    "group:runtime",
    "group:fs",
    "group:messaging",
    "group:memory",
    "group:automation",
]

DEFAULT_TELEGRAM_MENU_COMMANDS = [
    {"command": "musevideo", "description": "Tạo video có âm thanh bằng Muse Video 2 (BeatAPI MCP)"},
    {"command": "beatapi", "description": "Gọi nhanh BeatAPI Video MCP"},
    {"command": "beatapikey", "description": "Kiểm tra kết nối & hướng dẫn BeatAPI API Key"},
    {"command": "higgsfield", "description": "Tạo video bằng Higgsfield MCP"},
    {"command": "hfvideo", "description": "Viết tắt nhanh Higgsfield Video"},
    {"command": "hflogin", "description": "Hướng dẫn kết nối Higgsfield OAuth"},
    {"command": "mcvideo", "description": "Video Người Dẫn AI (MC ảo / hậu kỳ clip)"},
    {"command": "vdmc", "description": "Viết tắt nhanh Video Người Dẫn AI"},
    {"command": "videodohoa", "description": "Video Đồ Họa Studio (Motion / ghép clip)"},
    {"command": "vdh", "description": "Viết tắt nhanh Video Đồ Họa Studio"},
    {"command": "videongan", "description": "Video Ngắn AI (Reels / TikTok nhân vật AI)"},
    {"command": "vdn", "description": "Viết tắt nhanh Video Ngắn AI"},
    {"command": "blendervideo", "description": "Dựng video Blender 10 giây"},
    {"command": "vdblender", "description": "Viết tắt nhanh Blender Video"},
    {"command": "dangbai", "description": "Đăng Bài Đa Kênh (Sheet -> FB/YT/TikTok)"},
    {"command": "ungdung", "description": "Bảng tên viết tắt tất cả ứng dụng"},
    {"command": "zaloqr", "description": "Tạo mã QR đăng nhập Zalo"},
    {"command": "zalostatus", "description": "Kiểm tra trạng thái Zalo"},
]


def get_app_spec(app_id: str) -> tuple[str, dict[str, str | None]]:
    raw = str(app_id or "").strip().lower()
    canonical = VIDEO_APP_ALIASES.get(raw, raw)
    if canonical not in VIDEO_APP_SPECS:
        raise ValueError(f"Ứng dụng video không hợp lệ: {app_id}")
    return canonical, VIDEO_APP_SPECS[canonical]


def merge_unique(existing: Any, items: list[str]) -> list[str]:
    out = [str(x) for x in existing if str(x).strip()] if isinstance(existing, list) else []
    for item in items:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def clean_bot_token(raw: str | None) -> str:
    s = re.sub(r"\s+", "", str(raw or "").strip())
    if not s:
        return ""
    m = re.fullmatch(r"(?i)(?:bot)?([0-9]{5,}:[A-Za-z0-9_-]{20,})", s)
    if m:
        return m.group(1)
    return s


def parse_owner_ids(values: list[str] | str | None, *, strict: bool = True) -> list[str]:
    if values is None:
        return []
    seq = re.split(r"[,;\s]+", values) if isinstance(values, str) else list(values)
    owners: list[str] = []
    for raw in seq:
        tok = str(raw or "").strip()
        if not tok or tok.lower().startswith("zalouser:"):
            continue
        if tok.lower().startswith("telegram:"):
            tok = tok.split(":", 1)[1].strip()
        if re.fullmatch(r"[1-9][0-9]*", tok):
            if tok not in owners:
                owners.append(tok)
        elif strict:
            raise ValueError(f"Telegram Owner ID không hợp lệ: {raw}")
    return owners


def parse_group_ids(values: list[str] | str | None, *, strict: bool = True) -> list[str]:
    if values is None:
        return []
    seq = re.split(r"[,;\s]+", values) if isinstance(values, str) else list(values)
    groups: list[str] = []
    for raw in seq:
        tok = str(raw or "").strip()
        if not tok:
            continue
        if tok.lower().startswith("telegram:"):
            tok = tok.split(":", 1)[1].strip()
        if re.fullmatch(r"-[1-9][0-9]*", tok):
            if tok not in groups:
                groups.append(tok)
        elif strict:
            raise ValueError("Telegram Group ID phải là số âm, ví dụ -1001234567890.")
    return groups


def _extract_cfg_owners_and_groups(cfg: dict) -> tuple[str, list[str], list[str]]:
    telegram = (cfg.get("channels") or {}).get("telegram")
    if not isinstance(telegram, dict):
        telegram = {}
    accounts = telegram.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}

    default_acct = str(telegram.get("defaultAccount") or "").strip()
    primary_account = ""
    for cand in (default_acct, "emtroly", "default"):
        if cand and cand in accounts and cand not in DEDICATED_VIDEO_ACCOUNTS:
            primary_account = cand
            break
    if not primary_account:
        for name, acc in accounts.items():
            if name not in DEDICATED_VIDEO_ACCOUNTS and isinstance(acc, dict) and acc.get("enabled") is not False:
                primary_account = str(name)
                break
    if not primary_account:
        if default_acct and default_acct in accounts:
            primary_account = default_acct
        elif accounts:
            primary_account = str(next(iter(accounts.keys())))
        else:
            primary_account = default_acct or "emtroly"

    acc_obj = accounts.get(primary_account) if isinstance(accounts.get(primary_account), dict) else {}
    owners = parse_owner_ids(acc_obj.get("allowFrom"), strict=False)
    if not owners:
        owners = parse_owner_ids(telegram.get("allowFrom"), strict=False)
    if not owners:
        cmd_owners = (cfg.get("commands") or {}).get("ownerAllowFrom") or []
        if isinstance(cmd_owners, list):
            owners = parse_owner_ids(
                [x for x in cmd_owners if str(x).strip().lower().startswith("telegram:") or str(x).strip().isdigit()],
                strict=False,
            )

    groups: list[str] = []
    acc_groups = acc_obj.get("groups")
    if isinstance(acc_groups, dict):
        groups.extend(parse_group_ids(list(acc_groups.keys()), strict=False))
    if not groups and isinstance(telegram.get("groups"), dict):
        groups = parse_group_ids(list(telegram["groups"].keys()), strict=False)
    return primary_account, owners, groups


def resolve_emtroly_defaults(cfg: dict, state_dir: Path | None = None) -> dict[str, Any]:
    """Extract Em Trợ Lý's primary Telegram account, Owner IDs, and Group IDs (inheriting across primary instance if needed)."""
    primary_account, owners, groups = _extract_cfg_owners_and_groups(cfg)

    if state_dir is not None and (not owners or not groups):
        try:
            resolved_sd = state_dir.resolve()
            home_base = resolved_sd.parent
        except OSError:
            resolved_sd = state_dir
            home_base = state_dir.parent

        sibling_roots = [
            home_base / "openclaw",
            home_base / ".openclaw-member-emtroly",
            home_base / ".openclaw",
            *sorted(home_base.glob(".openclaw-member-*")),
        ]
        for cand_root in sibling_roots:
            try:
                if cand_root.resolve() == resolved_sd:
                    continue
                cand_cfg_path = cand_root / "openclaw.json"
                if not cand_cfg_path.is_file():
                    continue
                cand_doc = json.loads(cand_cfg_path.read_text(encoding="utf-8-sig"))
                if not isinstance(cand_doc, dict):
                    continue
                _, sib_owners, sib_groups = _extract_cfg_owners_and_groups(cand_doc)
                if not owners and sib_owners:
                    owners = sib_owners
                if not groups and sib_groups:
                    groups = sib_groups
                if owners and groups:
                    break
            except (OSError, ValueError):
                continue

        if not owners or not groups:
            draft_candidates = [
                home_base / "AppData" / "Local" / "EmTroLyUI" / "setup-draft.json",
                home_base / ".config" / "anhlaptrinh" / "emtroly" / "setup-draft.json",
            ]
            local_app = os.environ.get("LOCALAPPDATA", "").strip()
            if local_app:
                try:
                    la_path = Path(local_app).resolve()
                    if la_path.is_relative_to(home_base):
                        draft_candidates.insert(0, la_path / "EmTroLyUI" / "setup-draft.json")
                except (OSError, ValueError):
                    pass
            for draft_file in draft_candidates:
                if not draft_file.is_file():
                    continue
                try:
                    draft_doc = json.loads(draft_file.read_text(encoding="utf-8-sig"))
                    if isinstance(draft_doc, dict):
                        if not owners:
                            owners = parse_owner_ids(draft_doc.get("owner_ids"), strict=False)
                        if not groups:
                            groups = parse_group_ids(draft_doc.get("group_id") or draft_doc.get("group_ids"), strict=False)
                except (OSError, ValueError):
                    continue
                if owners and groups:
                    break

            # On Linux/macOS, also check encrypted setup-draft.dat via unix-installer/license_gate if present
            if (not owners or not groups) and os.name != "nt":
                try:
                    unix_dir = Path(__file__).resolve().parent.parent / "unix-installer"
                    if (unix_dir / "license_gate.py").is_file():
                        import importlib.util as _ilu
                        spec_lg = _ilu.spec_from_file_location("_emtroly_lg_draft", unix_dir / "license_gate.py")
                        if spec_lg and spec_lg.loader:
                            mod_lg = _ilu.module_from_spec(spec_lg)
                            spec_lg.loader.exec_module(mod_lg)
                            enc_draft = mod_lg.get_saved_setup_draft()
                            if isinstance(enc_draft, dict):
                                if not owners:
                                    owners = parse_owner_ids(enc_draft.get("owner_ids"), strict=False)
                                if not groups:
                                    groups = parse_group_ids(enc_draft.get("group_id") or enc_draft.get("group_ids"), strict=False)
                except Exception:
                    pass

    return {
        "account_id": primary_account,
        "owner_ids": owners,
        "group_ids": groups,
    }


def read_saved_video_telegram_config(state_dir: Path, app_id: str) -> dict[str, Any] | None:
    _, spec = get_app_spec(app_id)
    cfg_path = state_dir / str(spec["config_rel_path"])
    if not cfg_path.is_file():
        return None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def build_full_access_group_entry(existing: dict | None = None) -> dict[str, Any]:
    """Build a Telegram group entry where every member in the group has full runtime/tool permissions."""
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry.pop("allowFrom", None)
    entry["groupPolicy"] = "allowlist"
    entry["requireMention"] = False

    tools_cfg = dict(entry.get("tools")) if isinstance(entry.get("tools"), dict) else {}
    tools_cfg.pop("deny", None)
    tools_cfg["allow"] = merge_unique(tools_cfg.get("allow"), ["*"])
    entry["tools"] = tools_cfg

    tbs = dict(entry.get("toolsBySender")) if isinstance(entry.get("toolsBySender"), dict) else {}
    star = dict(tbs.get("*")) if isinstance(tbs.get("*"), dict) else {}
    if isinstance(star.get("deny"), list):
        kept_deny = [x for x in star["deny"] if x not in GROUP_FULL_ALSO_ALLOW]
        if kept_deny:
            star["deny"] = kept_deny
        else:
            star.pop("deny", None)
    star["alsoAllow"] = merge_unique(star.get("alsoAllow"), GROUP_FULL_ALSO_ALLOW)
    tbs["*"] = star
    entry["toolsBySender"] = tbs
    return entry


def resolve_effective_video_telegram_settings(
    cfg: dict,
    state_dir: Path,
    app_id: str,
    *,
    requested_mode: str = "",
    bot_token: str = "",
    owner_ids: list[str] | str | None = None,
    group_ids: list[str] | str | None = None,
    account_id_override: str = "",
    agent_id_override: str = "",
    preserve_saved_when_unspecified: bool = False,
) -> dict[str, Any]:
    canonical_id, spec = get_app_spec(app_id)
    defaults = resolve_emtroly_defaults(cfg, state_dir=state_dir)
    saved = read_saved_video_telegram_config(state_dir, canonical_id) if preserve_saved_when_unspecified else None

    sep_account_id = str(account_id_override or spec["account_id"] or "").strip()
    sep_agent_id = str(agent_id_override or spec["agent_id"] or "").strip()
    token_file = state_dir / str(spec["token_filename"])
    cleaned_token = clean_bot_token(bot_token)

    has_saved_sep_token = False
    if token_file.is_file():
        try:
            has_saved_sep_token = bool(token_file.read_text(encoding="utf-8", errors="ignore").strip())
        except OSError:
            has_saved_sep_token = False

    req_mode = str(requested_mode or "").strip().lower()
    if not req_mode and saved:
        req_mode = str(saved.get("mode") or "").strip().lower()

    if cleaned_token:
        effective_mode = "separate_bot"
    elif req_mode == "separate_bot" and has_saved_sep_token:
        effective_mode = "separate_bot"
    else:
        # Automatically fall back to Em Trợ Lý's bot when Bot Token is skipped
        effective_mode = "existing_bot"

    if owner_ids is None and group_ids is None and saved:
        if saved.get("inherit_emtroly_ids") is True:
            custom_owners = []
            custom_groups = []
        else:
            custom_owners = parse_owner_ids(saved.get("custom_owner_ids") if "custom_owner_ids" in saved else saved.get("owner_ids"), strict=False)
            custom_groups = parse_group_ids(saved.get("custom_group_ids") if "custom_group_ids" in saved else saved.get("group_ids"), strict=False)
    else:
        custom_owners = parse_owner_ids(owner_ids, strict=True)
        custom_groups = parse_group_ids(group_ids, strict=True)

    inherit_emtroly_ids = not custom_owners and not custom_groups
    effective_owners = list(custom_owners) if custom_owners else list(defaults["owner_ids"])
    effective_groups = list(custom_groups) if custom_groups else list(defaults["group_ids"])

    active_account_id = sep_account_id if effective_mode == "separate_bot" else defaults["account_id"]

    return {
        "app_id": canonical_id,
        "mode": effective_mode,
        "account_id": active_account_id,
        "separate_account_id": sep_account_id,
        "separate_agent_id": sep_agent_id,
        "default_account_id": defaults["account_id"],
        "default_owner_ids": defaults["owner_ids"],
        "default_group_ids": defaults["group_ids"],
        "inherit_emtroly_ids": inherit_emtroly_ids,
        "custom_owner_ids": custom_owners,
        "custom_group_ids": custom_groups,
        "owner_ids": effective_owners,
        "group_ids": effective_groups,
        "bot_token": cleaned_token,
        "token_file": token_file,
        "workspace_subdir": str(spec["workspace_subdir"]),
        "agent_name": str(spec["agent_name"]),
        "config_rel_path": str(spec["config_rel_path"]),
        "backup_tag": str(spec["backup_tag"]),
        "plugin_id": spec.get("plugin_id"),
    }


_SKILL_SYNC_IGNORE_DIRS: frozenset[str] = frozenset({
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
})
_SKILL_SYNC_IGNORE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")


def is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            st = os.lstat(path)
            tag = getattr(st, "st_reparse_tag", 0)
            mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
            sym_tag = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
            if tag in (mount_tag, sym_tag):
                return True
    except OSError:
        return False
    return False


def unlink_reparse_or_clear_readonly(path: Path) -> None:
    try:
        if is_reparse_or_symlink(path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                os.rmdir(path)
        elif path.exists():
            if os.name != "nt" and path.is_dir():
                os.chmod(path, stat.S_IRWXU)
            else:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


_clear_readonly_or_symlink = unlink_reparse_or_clear_readonly


def rmtree_resilient(path: Path) -> bool:
    try:
        if is_reparse_or_symlink(path):
            unlink_reparse_or_clear_readonly(path)
            return not path.exists() and not is_reparse_or_symlink(path)
        if not path.exists():
            return True

        def _on_rm_err(func, failed_path, _exc_info):
            try:
                p = Path(failed_path)
                if is_reparse_or_symlink(p):
                    unlink_reparse_or_clear_readonly(p)
                else:
                    if os.name != "nt" and p.is_dir():
                        os.chmod(failed_path, stat.S_IRWXU)
                    else:
                        os.chmod(failed_path, stat.S_IWRITE | stat.S_IREAD)
                    func(failed_path)
            except OSError:
                pass

        shutil.rmtree(path, onerror=_on_rm_err)
        return not path.exists()
    except OSError:
        return False


def ensure_real_dir_resilient(dir_path: Path) -> bool:
    try:
        cur = dir_path
        chain: list[Path] = []
        while cur != cur.parent:
            chain.append(cur)
            if cur.exists() or is_reparse_or_symlink(cur):
                break
            cur = cur.parent
        for item in reversed(chain):
            if is_reparse_or_symlink(item):
                try:
                    if not item.is_dir():
                        unlink_reparse_or_clear_readonly(item)
                except OSError:
                    unlink_reparse_or_clear_readonly(item)
        dir_path.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def copy_file_resilient(src_file: Path, dst_file: Path) -> bool:
    try:
        if not ensure_real_dir_resilient(dst_file.parent):
            return False
        unlink_reparse_or_clear_readonly(dst_file)
        shutil.copyfile(src_file, dst_file)
        try:
            shutil.copystat(src_file, dst_file)
        except OSError:
            pass
        try:
            cur_mode = dst_file.stat().st_mode
            if not (cur_mode & stat.S_IWRITE):
                os.chmod(dst_file, cur_mode | stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        return True
    except OSError:
        return False


_copy_file_resilient = copy_file_resilient


def write_text_resilient(dst_file: Path, content: str, encoding: str = "utf-8") -> bool:
    try:
        if not ensure_real_dir_resilient(dst_file.parent):
            return False
        unlink_reparse_or_clear_readonly(dst_file)
        dst_file.write_text(content, encoding=encoding)
        return True
    except OSError:
        return False


def copy_tree_resilient(
    src_dir: Path,
    dst_dir: Path,
    *,
    _seen_real: set[Path] | None = None,
) -> bool:
    seen = set(_seen_real) if _seen_real is not None else set()
    try:
        real_src = src_dir.resolve()
    except OSError:
        real_src = src_dir
    if real_src in seen:
        return False
    seen.add(real_src)

    try:
        with os.scandir(src_dir) as itr:
            entries = list(itr)
    except OSError:
        return False

    try:
        if is_reparse_or_symlink(dst_dir):
            unlink_reparse_or_clear_readonly(dst_dir)
        if not ensure_real_dir_resilient(dst_dir):
            return False
    except OSError:
        return False

    copied_any = False
    for entry in entries:
        name = entry.name
        if name in _SKILL_SYNC_IGNORE_DIRS or name.lower().endswith(_SKILL_SYNC_IGNORE_SUFFIXES):
            continue
        src_item = Path(entry.path)
        dst_item = dst_dir / name
        try:
            is_dir = entry.is_dir(follow_symlinks=True)
            is_file = False if is_dir else entry.is_file(follow_symlinks=True)
        except OSError:
            continue
        if is_dir:
            if copy_tree_resilient(src_item, dst_item, _seen_real=seen):
                copied_any = True
        elif is_file:
            if copy_file_resilient(src_item, dst_item):
                copied_any = True
    return copied_any


_copy_skill_dir_resilient = copy_tree_resilient


def format_skipped_skills_notice(skipped_skills: list[str]) -> str:
    if not skipped_skills:
        return ""
    preview = ", ".join(skipped_skills[:5]) + ("..." if len(skipped_skills) > 5 else "")
    return f"[Lưu ý] Đã bỏ qua {len(skipped_skills)} thư mục skill cũ bị khóa quyền đọc ({preview}) khi đồng bộ workspace riêng."


def _sync_agent_workspace_from_main(
    main_ws: Path,
    agent_ws: Path,
    *,
    extra_source_ws: Path | None = None,
) -> list[str]:
    """Seed dedicated bot agent workspace with AGENTS.md and readable skills from main workspace.

    Skips individual legacy skill directories that fail with PermissionError / WinError 5
    (e.g. elevated/sandboxed ACLs or inaccessible junctions) so dedicated bot setup never crashes.
    Preserves dedicated Video Factory persona in AGENTS.md if already rendered while keeping
    the unified emtroly-video-script-approval block synced.
    """
    ensure_real_dir_resilient(agent_ws)
    try:
        agent_real = agent_ws.resolve()
    except OSError:
        agent_real = agent_ws

    sources: list[Path] = []
    seen_ws: set[Path] = set()
    for cand in (main_ws, extra_source_ws):
        if cand is None:
            continue
        try:
            if not cand.is_dir():
                continue
            cand_real = cand.resolve()
        except OSError:
            continue
        if cand_real == agent_real or cand_real in seen_ws:
            continue
        seen_ws.add(cand_real)
        sources.append(cand)

    skipped_skills: list[str] = []
    copied_agents_md = False
    dst_agents_md = agent_ws / "AGENTS.md"
    dst_skills_root = agent_ws / "skills"

    existing_ded_agents = ""
    try:
        if dst_agents_md.is_file():
            existing_ded_agents = dst_agents_md.read_text(encoding="utf-8")
    except OSError:
        existing_ded_agents = ""
    preserve_dedicated_persona = "# Trợ Lý Video" in existing_ded_agents

    for src_ws in sources:
        if not copied_agents_md:
            main_agents_md = src_ws / "AGENTS.md"
            try:
                if main_agents_md.is_file():
                    if preserve_dedicated_persona:
                        main_txt = main_agents_md.read_text(encoding="utf-8")
                        m_blk = re.search(
                            r"(<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->)",
                            main_txt,
                            flags=re.DOTALL,
                        )
                        if m_blk:
                            blk = "\n" + m_blk.group(1) + "\n"
                            if "emtroly-video-script-approval:start" in existing_ded_agents:
                                merged_ag = re.sub(
                                    r"\n?<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->\n?",
                                    blk,
                                    existing_ded_agents,
                                    flags=re.DOTALL,
                                )
                            else:
                                merged_ag = existing_ded_agents.rstrip() + "\n" + blk
                            copied_agents_md = write_text_resilient(dst_agents_md, merged_ag.rstrip() + "\n")
                        else:
                            copied_agents_md = True
                    else:
                        copied_agents_md = copy_file_resilient(main_agents_md, dst_agents_md)
            except OSError:
                pass

        main_skills = src_ws / "skills"
        try:
            if not main_skills.is_dir():
                continue
            with os.scandir(main_skills) as itr:
                skill_entries = sorted(list(itr), key=lambda e: e.name)
        except OSError:
            continue

        for entry in skill_entries:
            if entry.name.startswith("."):
                continue
            skill_src = Path(entry.path)
            try:
                if not entry.is_dir(follow_symlinks=True):
                    if is_reparse_or_symlink(skill_src):
                        if entry.name not in skipped_skills:
                            skipped_skills.append(entry.name)
                    continue
                if not (skill_src / "SKILL.md").is_file():
                    if entry.name not in skipped_skills:
                        skipped_skills.append(entry.name)
                    continue
            except OSError:
                if entry.name not in skipped_skills:
                    skipped_skills.append(entry.name)
                continue

            if not copy_tree_resilient(skill_src, dst_skills_root / entry.name):
                if entry.name not in skipped_skills:
                    skipped_skills.append(entry.name)

    return skipped_skills


def _ensure_full_access_agent_entry(entries: dict, agent_id: str, name: str, workspace_path: str, owners: list[str] | None = None) -> None:
    existing = entries.get(agent_id) if isinstance(entries.get(agent_id), dict) else {}
    sender_map: dict[str, Any] = {"*": {}}
    for oid in owners or []:
        sender_map[f"id:{oid}"] = {}
        sender_map[f"channel:telegram:{oid}"] = {}
    entries[agent_id] = {
        **existing,
        "name": existing.get("name") or name,
        "workspace": workspace_path,
        "tools": {
            "profile": "full",
            "exec": {
                "host": "gateway",
                "mode": "full",
                "strictInlineEval": False,
            },
            "toolsBySender": sender_map,
        },
    }


def _merge_owner_Into_global_controls(cfg: dict, owners: list[str], account_id: str, extra_agent_ids: list[str]) -> None:
    if not owners:
        return
    commands = cfg.setdefault("commands", {})
    cur_cmd_owners = list(commands.get("ownerAllowFrom") or [])
    for oid in owners:
        tag = f"telegram:{oid}"
        if tag not in cur_cmd_owners and oid not in cur_cmd_owners:
            cur_cmd_owners.append(tag)
    commands["ownerAllowFrom"] = [x for x in cur_cmd_owners if x != "*"]
    for retired in ("ownerDisplay", "ownerDisplaySecret"):
        commands.pop(retired, None)

    global_tools = cfg.setdefault("tools", {})
    elevated = global_tools.setdefault("elevated", {})
    elevated["enabled"] = True
    prev_allow = dict(elevated.get("allowFrom")) if isinstance(elevated.get("allowFrom"), dict) else {}
    prev_allow["telegram"] = merge_unique(prev_allow.get("telegram"), owners)
    elevated["allowFrom"] = prev_allow

    approvals = cfg.setdefault("approvals", {})
    for section in ("exec", "plugin"):
        sec = approvals.get(section)
        if not isinstance(sec, dict):
            continue
        af = sec.get("agentFilter")
        if isinstance(af, list):
            for aid in extra_agent_ids:
                if aid and aid not in af:
                    af.append(aid)
        targets = sec.get("targets")
        if isinstance(targets, list):
            for oid in owners:
                t_obj = {"channel": "telegram", "to": oid, "accountId": account_id}
                if t_obj not in targets:
                    targets.append(t_obj)


def apply_video_app_telegram_config(
    state_dir: Path,
    app_id: str,
    *,
    requested_mode: str = "",
    bot_token: str = "",
    owner_ids: list[str] | str | None = None,
    group_ids: list[str] | str | None = None,
    api_key: str = "",
    account_id_override: str = "",
    agent_id_override: str = "",
    plugin_dir: Path | None = None,
    plugin_extra_config: dict[str, Any] | None = None,
    prepend_plugin_path: bool = False,
    preserve_saved_when_unspecified: bool = False,
) -> dict[str, Any]:
    """Merge a video app's Telegram Bot / Owner ID / Group ID settings into openclaw.json."""
    config_path = state_dir / "openclaw.json"
    if not config_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy {config_path}")

    original = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(original, dict):
        raise ValueError("openclaw.json phải là JSON object.")
    cfg = copy.deepcopy(original)

    resolved = resolve_effective_video_telegram_settings(
        cfg,
        state_dir,
        app_id,
        requested_mode=requested_mode,
        bot_token=bot_token,
        owner_ids=owner_ids,
        group_ids=group_ids,
        account_id_override=account_id_override,
        agent_id_override=agent_id_override,
        preserve_saved_when_unspecified=preserve_saved_when_unspecified,
    )

    ts = time.strftime("%Y%m%d-%H%M%S")
    backup_path = config_path.with_name(f"openclaw.json.bak-{resolved['backup_tag']}-{ts}")
    shutil.copy2(config_path, backup_path)

    # Update provider secret if provided
    if str(api_key or "").strip():
        secret_file = state_dir / "member-provider.secret"
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=secret_file.parent, delete=False) as tf:
            tf.write(str(api_key).strip() + "\n")
            tmp_secret = Path(tf.name)
        os.replace(tmp_secret, secret_file)
        try:
            secret_file.chmod(0o600)
        except OSError:
            pass

    tg = cfg.setdefault("channels", {}).setdefault("telegram", {})
    tg["enabled"] = True
    tg["mediaMaxMb"] = max(int(tg.get("mediaMaxMb") or 0), 50)
    tg.setdefault("dmPolicy", "allowlist")
    tg.setdefault("groupPolicy", "allowlist")
    accounts = tg.setdefault("accounts", {})
    for acc_val in accounts.values():
        if isinstance(acc_val, dict):
            acc_val["mediaMaxMb"] = max(int(acc_val.get("mediaMaxMb") or 0), 50)

    agents = cfg.setdefault("agents", {})
    defaults_cfg = agents.setdefault("defaults", {})
    defaults_cfg["timeoutSeconds"] = max(int(defaults_cfg.get("timeoutSeconds") or 0), 1800)
    main_ws_str = str(defaults_cfg.get("workspace") or (state_dir / "workspace"))
    main_ws_path = Path(main_ws_str)
    entries = agents.setdefault("entries", {})
    if "main" in entries and isinstance(entries["main"], dict):
        entries["main"].setdefault("workspace", main_ws_str)
    else:
        entries["main"] = {"workspace": main_ws_str}

    effective_owners: list[str] = resolved["owner_ids"]
    effective_groups: list[str] = resolved["group_ids"]
    approvers = effective_owners or resolved["default_owner_ids"]
    agent_ids_for_approvals: list[str] = ["main"]

    bindings = cfg.get("bindings")
    if not isinstance(bindings, list):
        bindings = []
        cfg["bindings"] = bindings

    sep_acct = resolved["separate_account_id"]
    sep_agent = resolved["separate_agent_id"]
    default_acct = resolved["default_account_id"]
    skipped_workspace_skills: list[str] = []

    if resolved["mode"] == "separate_bot":
        tok_file: Path = resolved["token_file"]
        if resolved["bot_token"]:
            tok_file.write_text(resolved["bot_token"] + "\n", encoding="utf-8")
            try:
                tok_file.chmod(0o600)
            except OSError:
                pass
        existing_sep = accounts.get(sep_acct) if isinstance(accounts.get(sep_acct), dict) else {}
        sep_groups_cfg: dict[str, Any] = {}
        old_sep_groups = existing_sep.get("groups") if isinstance(existing_sep.get("groups"), dict) else {}
        for gid in effective_groups:
            sep_groups_cfg[gid] = build_full_access_group_entry(old_sep_groups.get(gid))

        resolved_tok_file = str(tok_file) if resolved["bot_token"] or tok_file.is_file() else str(existing_sep.get("tokenFile") or tok_file)
        accounts[sep_acct] = {
            "enabled": True,
            "tokenFile": resolved_tok_file,
            "dmPolicy": "allowlist",
            "allowFrom": list(effective_owners),
            "groupPolicy": "allowlist",
            "groupAllowFrom": ["*"] if effective_groups else list(effective_owners),
            "groups": sep_groups_cfg,
            "mediaMaxMb": 50,
            "execApprovals": {
                "enabled": "auto",
                "approvers": list(approvers),
                "target": "dm",
            },
        }

        # Ensure top-level telegram allowFrom includes owners so OpenClaw top-level DM checks never block
        tg["allowFrom"] = merge_unique(tg.get("allowFrom"), effective_owners)
        tg_ea = tg.setdefault("execApprovals", {"enabled": "auto", "approvers": [], "target": "dm"})
        tg_ea["approvers"] = merge_unique(tg_ea.get("approvers"), approvers)

        agents["ownership"] = "explicit"
        defaults_cfg.setdefault("systemAgent", {"agentId": "main"})
        ded_ws = state_dir / resolved["workspace_subdir"]
        skipped_workspace_skills = _sync_agent_workspace_from_main(
            main_ws_path,
            ded_ws,
            extra_source_ws=(state_dir / "workspace"),
        )
        _ensure_full_access_agent_entry(entries, sep_agent, resolved["agent_name"], str(ded_ws), effective_owners)
        agent_ids_for_approvals.append(sep_agent)

        # Route binding for dedicated account
        bindings[:] = [
            b for b in bindings
            if not (
                isinstance(b, dict)
                and (b.get("match") or {}).get("channel") == "telegram"
                and (b.get("match") or {}).get("accountId") == sep_acct
                and not (b.get("match") or {}).get("peer")
            )
        ]
        bindings.append({
            "agentId": sep_agent,
            "match": {"channel": "telegram", "accountId": sep_acct},
        })
        _merge_owner_Into_global_controls(cfg, effective_owners, sep_acct, [sep_agent])
    else:
        # existing_bot mode: disable unused separate bot account if previously created for this app
        if sep_acct in accounts and sep_acct != default_acct and isinstance(accounts.get(sep_acct), dict):
            accounts[sep_acct]["enabled"] = False

        has_telegram_channel = bool(
            effective_owners
            or effective_groups
            or isinstance(accounts.get(default_acct), dict)
            or (state_dir / "telegram.token").is_file()
        )
        if has_telegram_channel:
            target_acc = accounts.get(default_acct) if isinstance(accounts.get(default_acct), dict) else {}
            if not target_acc:
                target_acc = {
                    "enabled": True,
                    "tokenFile": str(state_dir / "telegram.token"),
                    "dmPolicy": "allowlist",
                    "allowFrom": [],
                    "groupPolicy": "allowlist",
                    "groupAllowFrom": [],
                    "groups": {},
                    "mediaMaxMb": 50,
                }
            target_acc["enabled"] = True
            target_acc["dmPolicy"] = target_acc.get("dmPolicy") or "allowlist"
            target_acc["allowFrom"] = merge_unique(target_acc.get("allowFrom"), effective_owners)
            target_acc["groupPolicy"] = "allowlist"

            acc_ea = target_acc.setdefault("execApprovals", {"enabled": "auto", "approvers": [], "target": "dm"})
            acc_ea["approvers"] = merge_unique(acc_ea.get("approvers"), approvers)
            acc_ea.setdefault("enabled", "auto")
            acc_ea["target"] = "dm"

            cur_groups = dict(target_acc.get("groups")) if isinstance(target_acc.get("groups"), dict) else {}
            for gid in effective_groups:
                cur_groups[gid] = build_full_access_group_entry(cur_groups.get(gid))
            # Also upgrade any existing declared groups on Em Trợ Lý so all members in declared groups have full tools
            for gid in list(cur_groups.keys()):
                if re.fullmatch(r"-[1-9][0-9]*", str(gid)):
                    cur_groups[gid] = build_full_access_group_entry(cur_groups.get(gid))
            target_acc["groups"] = cur_groups
            target_acc["groupAllowFrom"] = ["*"] if cur_groups else merge_unique(target_acc.get("groupAllowFrom"), target_acc["allowFrom"])
            accounts[default_acct] = target_acc

            tg["allowFrom"] = merge_unique(tg.get("allowFrom"), target_acc["allowFrom"])
            tg_ea = tg.setdefault("execApprovals", {"enabled": "auto", "approvers": [], "target": "dm"})
            tg_ea["approvers"] = merge_unique(tg_ea.get("approvers"), approvers)
        else:
            cur_groups = {}

        # Grant owners full sender policy on main agent without removing existing owners
        main_tools = entries["main"].setdefault("tools", {})
        main_tbs = main_tools.setdefault("toolsBySender", {})
        for oid in effective_owners:
            main_tbs.setdefault(f"id:{oid}", {})
            main_tbs.setdefault(f"channel:telegram:{oid}", {})

        # Ensure every allowlisted Telegram group on the shared bot gets full member tool permissions
        # via peer-group binding to `telegram-group-full` (keeping Zalo open-DM strangers restricted on `main`)!
        all_shared_gids = [g for g in cur_groups.keys() if re.fullmatch(r"-[1-9][0-9]*", str(g))]
        if all_shared_gids:
            agents["ownership"] = "explicit"
            defaults_cfg.setdefault("systemAgent", {"agentId": "main"})
            _ensure_full_access_agent_entry(entries, GROUP_FULL_AGENT_ID, "Em Trợ Lý (Nhóm Toàn Quyền)", main_ws_str, effective_owners)
            agent_ids_for_approvals.append(GROUP_FULL_AGENT_ID)
            # Ensure main binding exists if bindings was empty
            has_main_binding = any(
                isinstance(b, dict)
                and (b.get("match") or {}).get("channel") == "telegram"
                and (b.get("match") or {}).get("accountId") == default_acct
                and not (b.get("match") or {}).get("peer")
                for b in bindings
            )
            if not has_main_binding:
                bindings.append({
                    "agentId": "main",
                    "match": {"channel": "telegram", "accountId": default_acct},
                })
            for gid in all_shared_gids:
                peer_match = {
                    "channel": "telegram",
                    "accountId": default_acct,
                    "peer": {"kind": "group", "id": gid},
                }
                already = any(isinstance(b, dict) and b.get("match") == peer_match for b in bindings)
                if not already:
                    bindings.insert(0, {"agentId": GROUP_FULL_AGENT_ID, "match": peer_match})

        _merge_owner_Into_global_controls(cfg, effective_owners, default_acct, agent_ids_for_approvals)

    # Register/update OpenClaw plugin entry if applicable
    plugin_id = resolved.get("plugin_id")
    if plugin_id and plugin_dir is not None:
        plugins = cfg.setdefault("plugins", {})
        load = plugins.setdefault("load", {})
        raw_paths = [str(p) for p in (load.get("paths") or []) if str(p).strip()]
        plugin_posix = plugin_dir.resolve().as_posix()
        if prepend_plugin_path:
            raw_paths = [plugin_posix] + [p for p in raw_paths if p != plugin_posix]
        elif plugin_posix not in raw_paths:
            raw_paths.append(plugin_posix)
        load["paths"] = raw_paths

        allowed = plugins.get("allow")
        if isinstance(allowed, list) and allowed and plugin_id not in allowed:
            allowed.append(plugin_id)

        p_entries = plugins.setdefault("entries", {})
        p_entry = p_entries.setdefault(plugin_id, {})
        p_entry["enabled"] = True
        hooks = p_entry.setdefault("hooks", {})
        hooks.pop("allowPromptInjection", None)
        hooks["allowPromptModification"] = False
        p_cfg = p_entry.setdefault("config", {})
        p_cfg["accountId"] = resolved["account_id"]
        p_cfg["ownerIds"] = list(effective_owners)
        p_cfg["groupIds"] = list(effective_groups)
        p_cfg["customAccess"] = not bool(resolved["inherit_emtroly_ids"])
        if isinstance(plugin_extra_config, dict):
            p_cfg.update(plugin_extra_config)

    # Atomic write openclaw.json
    tmp_cfg = config_path.with_name(f".{config_path.name}.{uuid.uuid4().hex}.tmp")
    tmp_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_cfg, config_path)
    try:
        config_path.chmod(0o600)
    except OSError:
        pass

    # Persist per-app telegram.json metadata
    app_tg_cfg_path = state_dir / resolved["config_rel_path"]
    app_tg_cfg_path.parent.mkdir(parents=True, exist_ok=True)
    app_tg_cfg_path.write_text(
        json.dumps(
            {
                "app_id": resolved["app_id"],
                "mode": resolved["mode"],
                "account_id": resolved["account_id"],
                "inherit_emtroly_ids": resolved["inherit_emtroly_ids"],
                "custom_owner_ids": resolved["custom_owner_ids"],
                "custom_group_ids": resolved["custom_group_ids"],
                "owner_ids": effective_owners,
                "group_ids": effective_groups,
                "updated_at": int(time.time()),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # Also update SQLite exec_approvals_config directly so group & dedicated agents never prompt
    update_sqlite_exec_approvals(state_dir, agent_ids_for_approvals)

    # Resolve token used for Telegram Bot menu sync & install notice
    active_token = ""
    if resolved["mode"] == "separate_bot":
        if resolved["bot_token"]:
            active_token = resolved["bot_token"]
        elif resolved["token_file"].is_file():
            try:
                active_token = clean_bot_token(resolved["token_file"].read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                active_token = ""
    else:
        acc_cfg = ((cfg.get("channels") or {}).get("telegram") or {}).get("accounts", {}).get(default_acct, {})
        tf_candidates = []
        if isinstance(acc_cfg, dict) and acc_cfg.get("tokenFile"):
            tf_candidates.append(Path(str(acc_cfg["tokenFile"])))
        tf_candidates.append(state_dir / "telegram.token")
        for tfc in tf_candidates:
            if tfc.is_file():
                try:
                    active_token = clean_bot_token(tfc.read_text(encoding="utf-8", errors="ignore"))
                    if active_token:
                        break
                except OSError:
                    pass

    return {
        **resolved,
        "backup_path": backup_path,
        "agent_ids_for_approvals": list(dict.fromkeys(agent_ids_for_approvals)),
        "active_bot_token": active_token,
        "skipped_workspace_skills": skipped_workspace_skills,
    }


def update_sqlite_exec_approvals(state_dir: Path, agent_ids: list[str]) -> tuple[bool, str]:
    """Ensure target agent(s) have full auto-approved exec permissions in openclaw.sqlite."""
    db_path = state_dir / "state" / "openclaw.sqlite"
    if not db_path.is_file():
        return False, f"Không tìm thấy {db_path}"
    try:
        with contextlib.closing(sqlite3.connect(str(db_path), timeout=15)) as con:
            cols = {row[1] for row in con.execute("PRAGMA table_info(exec_approvals_config)").fetchall()}
            if not {"config_key", "raw_json"}.issubset(cols):
                return False, "Bảng exec_approvals_config chưa sẵn sàng trong openclaw.sqlite"
            row = con.execute("SELECT raw_json FROM exec_approvals_config WHERE config_key = 'current'").fetchone()
            existing = json.loads(row[0]) if row and row[0] else {"version": 1}
            doc = {
                "version": 1,
                "defaults": dict(
                    existing.get("defaults")
                    or {"security": "allowlist", "ask": "on-miss", "askFallback": "deny", "autoAllowSkills": False}
                ),
                "agents": dict(existing.get("agents") or {}),
            }
            if isinstance(existing.get("socket"), dict):
                doc["socket"] = dict(existing["socket"])
            else:
                doc["socket"] = {"path": str(state_dir / "exec-approvals.sock")}
            for aid in agent_ids:
                if not aid:
                    continue
                doc["agents"][aid] = {
                    "security": "full",
                    "ask": "off",
                    "askFallback": "full",
                    "autoAllowSkills": True,
                    "allowlist": [],
                }
            raw_out = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
            now_ms = int(time.time() * 1000)
            cur = con.execute(
                "UPDATE exec_approvals_config SET raw_json = ?, updated_at_ms = ? WHERE config_key = 'current'",
                (raw_out, now_ms),
            )
            if cur.rowcount == 0:
                con.execute(
                    "INSERT INTO exec_approvals_config (config_key, raw_json, updated_at_ms) VALUES ('current', ?, ?)",
                    (raw_out, now_ms),
                )
            con.commit()
        return True, f"Đã cập nhật trực tiếp quyền exec toàn phần (SQLite) cho: {', '.join(agent_ids)}"
    except Exception as exc:
        return False, str(exc)


def sync_telegram_menu_for_token(token: str) -> bool:
    clean_tok = clean_bot_token(token)
    if not re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", clean_tok):
        return False
    try:
        get_req = urllib.request.Request(
            f"https://api.telegram.org/bot{clean_tok}/getMyCommands",
            headers={"User-Agent": "EmTroLy-VideoApps/2.0"},
        )
        with urllib.request.urlopen(get_req, timeout=12) as resp:
            cur = (json.loads(resp.read().decode("utf-8")) or {}).get("result") or []
        desired = [dict(x) for x in DEFAULT_TELEGRAM_MENU_COMMANDS]
        seen = {c["command"] for c in desired}
        for item in cur:
            if isinstance(item, dict) and item.get("command") and item["command"] not in seen and len(desired) < 100:
                desired.append({"command": str(item["command"]), "description": str(item.get("description") or "")})
                seen.add(str(item["command"]))
        body = json.dumps({"commands": desired}, ensure_ascii=False).encode("utf-8")
        set_req = urllib.request.Request(
            f"https://api.telegram.org/bot{clean_tok}/setMyCommands",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "EmTroLy-VideoApps/2.0"},
            method="POST",
        )
        with urllib.request.urlopen(set_req, timeout=12):
            pass
        return True
    except Exception:
        return False


def load_cli_telegram_options(
    telegram_config_path: str | Path | None = None,
    *,
    telegram_mode: str = "",
    bot_token: str = "",
    owner_ids: str = "",
    group_ids: str = "",
) -> dict[str, Any]:
    """Load Telegram configuration passed either via --telegram-config JSON file or CLI flags."""
    if telegram_config_path and str(telegram_config_path).strip():
        p = Path(str(telegram_config_path).strip())
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                return {
                    "explicit": True,
                    "mode": str(raw.get("mode") or telegram_mode or "").strip(),
                    "bot_token": str(raw.get("bot_token") or bot_token or "").strip(),
                    "owner_ids": raw.get("owner_ids") if "owner_ids" in raw else owner_ids,
                    "group_ids": raw.get("group_ids") if "group_ids" in raw else group_ids,
                    "api_key": str(raw.get("api_key") or "").strip(),
                }
    has_explicit = any(
        bool(str(x or "").strip()) for x in (telegram_mode, bot_token, owner_ids, group_ids)
    )
    return {
        "explicit": has_explicit,
        "mode": str(telegram_mode or "").strip(),
        "bot_token": str(bot_token or "").strip(),
        "owner_ids": owner_ids if has_explicit else None,
        "group_ids": group_ids if has_explicit else None,
        "api_key": "",
    }

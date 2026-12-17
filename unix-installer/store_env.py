"""Per-app 6 API key + 6 Base URL (.env) management for Kho ung dung (Em Tro Ly)."""

from __future__ import annotations

import os
from pathlib import Path
import re
from urllib.parse import urlsplit


SLOT_COUNT = 6
SLOT_META_PREFIX = "# emtroly-slots:"
URL_SLOT_META_PREFIX = "# emtroly-url-slots:"
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ENV_ASSIGN_RE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
SAFE_APP_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
PINNED_CATALOG_SLOT_APP_IDS = {"social-auto-publisher", "fanpage-auto-reply", "beatapi-video-mcp"}


def data_root(home: Path | None = None) -> Path:
    resolved_home = Path(home) if home is not None else Path.home()
    return resolved_home / ".local/share/installer_emtroly"


def _find_existing_instance_root(home: Path, preferred_member: str = "emtroly") -> Path | None:
    member = (preferred_member or "emtroly").strip().lower() or "emtroly"
    preferred = home / f".openclaw-member-{member}"
    if (preferred / "openclaw.json").is_file():
        return preferred
    for cand in sorted(home.glob(".openclaw-member-*")):
        if (cand / "openclaw.json").is_file():
            return cand
    if (home / "openclaw/openclaw.json").is_file():
        return home / "openclaw"
    return None


def _expand_catalog_path(raw_path: str, home: Path) -> Path:
    text = (raw_path or "").strip()
    text = text.replace("%USERPROFILE%", str(home))
    local_app = os.environ.get("LOCALAPPDATA") or str(home / ".local/share")
    text = text.replace("%LOCALAPPDATA%", local_app)
    text = text.replace("\\", "/")
    if text.startswith("~/"):
        return home / text[2:]
    return Path(os.path.expanduser(text))


def _normalize_slot_specs(
    app_item: dict | str | None,
    field_name: str,
    default_prefix: str,
    label_prefix: str,
) -> list[dict[str, str]]:
    """Return exact 6 normalized .env slot definitions for either api_keys or base_urls."""
    raw_specs = app_item.get(field_name) if isinstance(app_item, dict) else None
    specs: list[dict[str, str]] = []
    if isinstance(raw_specs, list):
        for idx, entry in enumerate(raw_specs[:SLOT_COUNT]):
            if not isinstance(entry, dict):
                continue
            raw_key = str(entry.get("env_key") or f"{default_prefix}_{idx + 1}").strip()
            if not ENV_KEY_RE.fullmatch(raw_key):
                raw_key = f"{default_prefix}_{idx + 1}"
            raw_label = str(entry.get("label") or f"{label_prefix} {idx + 1}").strip() or f"{label_prefix} {idx + 1}"
            specs.append({"env_key": raw_key, "label": raw_label})
    while len(specs) < SLOT_COUNT:
        idx = len(specs) + 1
        specs.append({"env_key": f"{default_prefix}_{idx}", "label": f"{label_prefix} {idx}"})
    return specs


def normalize_app_api_key_specs(app_item: dict | str | None) -> list[dict[str, str]]:
    return _normalize_slot_specs(app_item, "api_keys", "API_KEY", "API Key")


def normalize_app_base_url_specs(app_item: dict | str | None) -> list[dict[str, str]]:
    return _normalize_slot_specs(app_item, "base_urls", "BASE_URL", "Base URL")


def _app_id(app_item: dict | str | None) -> str:
    if isinstance(app_item, dict):
        return str(app_item.get("id") or "").strip()
    return str(app_item or "").strip()


def resolve_app_env_paths(
    app_or_id: dict | str,
    home: Path | None = None,
    preferred_member: str = "emtroly",
) -> tuple[Path, Path]:
    """Return (read_path, write_path) for an app's .env file."""
    resolved_home = Path(home) if home is not None else Path.home()
    base_data = data_root(resolved_home)
    app_id = (
        str(app_or_id.get("id") or "").strip()
        if isinstance(app_or_id, dict)
        else str(app_or_id or "").strip()
    )
    if isinstance(app_or_id, dict) and str(app_or_id.get("env_path") or "").strip():
        explicit = _expand_catalog_path(str(app_or_id.get("env_path") or ""), resolved_home)
        return explicit, explicit

    if app_id == "codex-cli":
        p = base_data / "codex-home/.env"
        return p, p
    if app_id == "antigravity-suite":
        p = base_data / "antigravity/.env"
        return p, p
    if app_id == "video-factory-ai":
        inst = _find_existing_instance_root(resolved_home, preferred_member=preferred_member)
        fallback = base_data / "apps/video-factory-ai/.env"
        if inst is not None:
            primary = inst / "video-factory/.env"
            read_path = primary if primary.is_file() else (fallback if fallback.is_file() else primary)
            return read_path, primary
        vf_legacy = resolved_home / "openclaw/video-factory"
        if vf_legacy.is_dir():
            primary = vf_legacy / ".env"
            read_path = primary if primary.is_file() else (fallback if fallback.is_file() else primary)
            return read_path, primary
        standalone_vf = base_data / "apps/video-factory-ai/video-factory"
        if standalone_vf.is_dir():
            primary = standalone_vf / ".env"
            read_path = primary if primary.is_file() else (fallback if fallback.is_file() else primary)
            return read_path, primary
        return fallback, fallback
    if app_id == "mc-video":
        p = base_data / "apps/mc-video/raw-editor/.env"
        return p, p
    if app_id == "openmontage-video":
        p = base_data / "apps/openmontage-video/.env"
        return p, p

    safe_id = SAFE_APP_ID_RE.sub("_", app_id).strip("_") or "custom-app"
    p = base_data / "apps" / safe_id / ".env"
    return p, p


def _unquote_env_value(raw_val: str) -> str:
    val = raw_val.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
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
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    comment_split = re.split(r"\s+#", val, maxsplit=1)
    return comment_split[0].strip()


def format_env_value(value: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError("Giá trị không được chứa ký tự xuống dòng.")
    if value == "":
        return ""
    needs_quotes = any(ch.isspace() or ch in '#"\'=\\' for ch in value)
    if not needs_quotes:
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def parse_env_document(text: str) -> dict:
    """Parse .env content preserving comments, ordering, and both API key & Base URL slot headers."""
    values: dict[str, str] = {}
    slot_meta: list[str] = []
    url_slot_meta: list[str] = []
    records: list[dict[str, str]] = []
    for raw_line in (text or "").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith(SLOT_META_PREFIX):
            raw_list = stripped[len(SLOT_META_PREFIX):].strip()
            slot_meta = [item.strip() for item in raw_list.split(",") if item.strip()]
            records.append({"kind": "slot_meta", "raw": raw_line})
            continue
        if stripped.startswith(URL_SLOT_META_PREFIX):
            raw_list = stripped[len(URL_SLOT_META_PREFIX):].strip()
            url_slot_meta = [item.strip() for item in raw_list.split(",") if item.strip()]
            records.append({"kind": "url_slot_meta", "raw": raw_line})
            continue
        if not stripped or stripped.startswith("#"):
            records.append({"kind": "raw", "raw": raw_line})
            continue
        match = ENV_ASSIGN_RE.match(stripped)
        if match:
            key = match.group(1).strip()
            val = _unquote_env_value(match.group(2))
            values[key] = val
            records.append({"kind": "kv", "key": key, "raw": raw_line})
        else:
            records.append({"kind": "raw", "raw": raw_line})
    return {
        "values": values,
        "slot_meta": slot_meta,
        "url_slot_meta": url_slot_meta,
        "records": records,
    }


def parse_env_text(text: str) -> tuple[dict[str, str], list[str], list[dict[str, str]]]:
    doc = parse_env_document(text)
    return doc["values"], doc["slot_meta"], doc["records"]


def merge_env_text(
    existing_text: str,
    updates: dict[str, str],
    remove_keys: set[str] | list[str] | tuple[str, ...] = (),
    slot_names: list[str] | None = None,
    url_slot_names: list[str] | None = None,
) -> str:
    """Update/remove variables in existing .env text while preserving unrelated entries."""
    doc = parse_env_document(existing_text)
    remove_set = {k.strip() for k in remove_keys if k and k.strip()}
    clean_updates: dict[str, str] = {}
    for k, v in updates.items():
        clean_k = str(k or "").strip()
        if not ENV_KEY_RE.fullmatch(clean_k):
            raise ValueError(f"Tên biến .env không hợp lệ: {clean_k}")
        if "\r" in v or "\n" in v:
            raise ValueError(f"Giá trị của {clean_k} không được chứa ký tự xuống dòng.")
        clean_updates[clean_k] = v

    handled: set[str] = set()
    out_lines: list[str] = []
    meta_specs = [
        ("slot_meta", SLOT_META_PREFIX, slot_names),
        ("url_slot_meta", URL_SLOT_META_PREFIX, url_slot_names),
    ]
    wrote_meta: set[str] = set()

    for rec in doc["records"]:
        kind = rec.get("kind")
        matched_meta = next((item for item in meta_specs if item[0] == kind), None)
        if matched_meta is not None:
            mkind, mprefix, mnames = matched_meta
            if mnames is not None:
                if mkind not in wrote_meta:
                    out_lines.append(f"{mprefix} {','.join(mnames)}")
                    wrote_meta.add(mkind)
            else:
                out_lines.append(rec["raw"])
            continue
        if kind == "kv":
            key = rec["key"]
            if key in remove_set and key not in clean_updates:
                continue
            if key in handled:
                continue
            handled.add(key)
            if key in clean_updates:
                out_lines.append(f"{key}={format_env_value(clean_updates[key])}")
            else:
                out_lines.append(rec["raw"])
            continue
        out_lines.append(rec["raw"])

    insert_at = 0
    for mkind, mprefix, mnames in meta_specs:
        if mnames is not None and mkind not in wrote_meta:
            out_lines.insert(insert_at, f"{mprefix} {','.join(mnames)}")
            insert_at += 1

    for key, val in clean_updates.items():
        if key not in handled:
            out_lines.append(f"{key}={format_env_value(val)}")
            handled.add(key)

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    return ("\n".join(out_lines) + "\n") if out_lines else ""


def _write_private_env_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def load_app_env_dict(
    app_or_id: dict | str,
    home: Path | None = None,
    preferred_member: str = "emtroly",
) -> dict[str, str]:
    read_path, write_path = resolve_app_env_paths(app_or_id, home=home, preferred_member=preferred_member)
    merged: dict[str, str] = {}
    if read_path != write_path and read_path.is_file():
        merged.update(parse_env_document(read_path.read_text(encoding="utf-8", errors="ignore"))["values"])
    if write_path.is_file():
        merged.update(parse_env_document(write_path.read_text(encoding="utf-8", errors="ignore"))["values"])
    return merged


def _build_slots_list(
    specs: list[dict[str, str]],
    meta_names: list[str],
    parsed_vals: dict[str, str],
    used_names: set[str],
    prefer_catalog_names: bool = False,
) -> tuple[list[dict[str, str | int]], list[str]]:
    slots: list[dict[str, str | int]] = []
    loaded_names: list[str] = []
    for idx in range(SLOT_COUNT):
        spec = specs[idx]
        candidate = (
            meta_names[idx]
            if not prefer_catalog_names and idx < len(meta_names) and ENV_KEY_RE.fullmatch(meta_names[idx])
            else spec["env_key"]
        )
        if candidate.upper() in used_names:
            candidate = spec["env_key"]
        used_names.add(candidate.upper())
        val = parsed_vals.get(candidate, "")
        loaded_names.append(candidate)
        slots.append(
            {
                "index": idx,
                "key_name": candidate,
                "key_value": val,
                "default_key": spec["env_key"],
                "label": spec["label"],
            }
        )
    return slots, loaded_names


def read_app_env_state(
    app_or_id: dict | str,
    home: Path | None = None,
    preferred_member: str = "emtroly",
) -> dict:
    """Load the 6 managed API key slots + 6 Base URL slots + metadata for UI editing."""
    key_specs = normalize_app_api_key_specs(app_or_id)
    url_specs = normalize_app_base_url_specs(app_or_id)
    read_path, write_path = resolve_app_env_paths(app_or_id, home=home, preferred_member=preferred_member)

    parsed_vals: dict[str, str] = {}
    slot_meta: list[str] = []
    url_slot_meta: list[str] = []
    target_to_read = write_path if write_path.is_file() else (read_path if read_path.is_file() else None)
    if target_to_read is not None:
        doc = parse_env_document(target_to_read.read_text(encoding="utf-8", errors="ignore"))
        parsed_vals = doc["values"]
        slot_meta = doc["slot_meta"]
        url_slot_meta = doc["url_slot_meta"]
    if write_path != read_path and write_path.is_file() and read_path.is_file():
        fb_doc = parse_env_document(read_path.read_text(encoding="utf-8", errors="ignore"))
        for k, v in fb_doc["values"].items():
            parsed_vals.setdefault(k, v)
        if not slot_meta and fb_doc["slot_meta"]:
            slot_meta = fb_doc["slot_meta"]
        if not url_slot_meta and fb_doc["url_slot_meta"]:
            url_slot_meta = fb_doc["url_slot_meta"]

    prefer_catalog_names = _app_id(app_or_id) in PINNED_CATALOG_SLOT_APP_IDS
    used_names: set[str] = set()
    slots, loaded_names = _build_slots_list(
        key_specs,
        slot_meta,
        parsed_vals,
        used_names,
        prefer_catalog_names=prefer_catalog_names,
    )
    url_slots, loaded_url_names = _build_slots_list(
        url_specs,
        url_slot_meta,
        parsed_vals,
        used_names,
        prefer_catalog_names=prefer_catalog_names,
    )

    managed_upper = {s["key_name"].upper() for s in slots + url_slots}
    other_vars = {k: v for k, v in parsed_vals.items() if k.upper() not in managed_upper}
    configured_count = sum(1 for s in slots if str(s["key_value"]).strip())
    configured_url_count = sum(1 for s in url_slots if str(s["key_value"]).strip())
    return {
        "read_path": read_path,
        "env_path": write_path,
        "exists": write_path.is_file() or read_path.is_file(),
        "slots": slots,
        "loaded_slot_names": loaded_names,
        "configured_count": configured_count,
        "url_slots": url_slots,
        "loaded_url_slot_names": loaded_url_names,
        "configured_url_count": configured_url_count,
        "other_vars": other_vars,
    }


def _validate_base_url_value(url_val: str, line_num: int) -> None:
    if any(ch.isspace() for ch in url_val):
        raise ValueError(f"Base URL ở dòng số {line_num} không được chứa khoảng trắng.")
    parts = urlsplit(url_val)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(
            f"Base URL ở dòng số {line_num} phải bắt đầu bằng http:// hoặc https:// (ví dụ: https://api.openai.com/v1)."
        )


def _normalize_slots_input(
    raw_slots: list[dict[str, str]],
    specs: list[dict[str, str]],
    kind_label: str,
    seen_upper: set[str],
    is_url: bool = False,
) -> list[tuple[str, str]]:
    padded = list(raw_slots or [])[:SLOT_COUNT]
    while len(padded) < SLOT_COUNT:
        i = len(padded)
        padded.append({"key_name": specs[i]["env_key"], "key_value": ""})

    normalized: list[tuple[str, str]] = []
    for idx in range(SLOT_COUNT):
        entry = padded[idx] if isinstance(padded[idx], dict) else {}
        raw_val = str(entry.get("key_value") or "")
        if "\r" in raw_val or "\n" in raw_val:
            raise ValueError(f"Giá trị {kind_label} ở dòng số {idx + 1} không được chứa ký tự xuống dòng.")
        raw_name = str(entry.get("key_name") or "")
        if "\r" in raw_name or "\n" in raw_name:
            raise ValueError(f"Tên {kind_label} ở dòng số {idx + 1} không được chứa ký tự xuống dòng.")
        key_val = raw_val.strip()
        key_name = raw_name.strip()
        if not key_name:
            if key_val:
                raise ValueError(f"Vui lòng nhập Tên {kind_label} cho dòng số {idx + 1} (ví dụ: {specs[idx]['env_key']}).")
            key_name = specs[idx]["env_key"]
        if not ENV_KEY_RE.fullmatch(key_name):
            raise ValueError(
                f"Tên {kind_label} ở dòng số {idx + 1} ('{key_name}') chỉ được dùng chữ cái không dấu, số, dấu '_' và không bắt đầu bằng số."
            )
        if key_name.upper() in seen_upper:
            raise ValueError(f"Các ô .env đang dùng trùng tên '{key_name}'. Vui lòng đặt tên khác nhau.")
        if is_url and key_val:
            _validate_base_url_value(key_val, idx + 1)
        seen_upper.add(key_name.upper())
        normalized.append((key_name, key_val))
    return normalized


def save_app_env_slots(
    app_or_id: dict | str,
    slots: list[dict[str, str]],
    previous_slot_names: list[str] | tuple[str, ...] | None = None,
    url_slots: list[dict[str, str]] | None = None,
    previous_url_slot_names: list[str] | tuple[str, ...] | None = None,
    home: Path | None = None,
    preferred_member: str = "emtroly",
) -> dict:
    """Validate and save 6 API key pairs and optional 6 Base URL pairs to the app's .env file."""
    key_specs = normalize_app_api_key_specs(app_or_id)
    url_specs = normalize_app_base_url_specs(app_or_id)
    read_path, write_path = resolve_app_env_paths(app_or_id, home=home, preferred_member=preferred_member)

    existing_text = ""
    if write_path.is_file():
        existing_text = write_path.read_text(encoding="utf-8", errors="ignore")
    elif read_path != write_path and read_path.is_file():
        existing_text = read_path.read_text(encoding="utf-8", errors="ignore")

    existing_doc = parse_env_document(existing_text)
    if url_slots is None:
        current_state = read_app_env_state(app_or_id, home=home, preferred_member=preferred_member)
        effective_url_slots = current_state["url_slots"]
        prev_url_names = current_state["loaded_url_slot_names"]
    else:
        effective_url_slots = url_slots
        prev_url_names = previous_url_slot_names or []

    seen_upper: set[str] = set()
    norm_keys = _normalize_slots_input(slots, key_specs, "API Key", seen_upper, is_url=False)
    norm_urls = _normalize_slots_input(effective_url_slots, url_specs, "Base URL", seen_upper, is_url=True)

    new_key_names = [p[0] for p in norm_keys]
    new_url_names = [p[0] for p in norm_urls]
    new_all_names = set(new_key_names + new_url_names)

    tracked_old = set(existing_doc["url_slot_meta"])
    if _app_id(app_or_id) not in PINNED_CATALOG_SLOT_APP_IDS:
        tracked_old.update(existing_doc["slot_meta"])
    for prev_list in (previous_slot_names, prev_url_names):
        if prev_list:
            tracked_old.update(str(n).strip() for n in prev_list if str(n or "").strip())

    remove_keys = {old_name for old_name in tracked_old if old_name not in new_all_names}
    updates: dict[str, str] = {}
    for key_name, key_val in norm_keys + norm_urls:
        if key_val:
            updates[key_name] = key_val
        else:
            remove_keys.add(key_name)

    merged_text = merge_env_text(
        existing_text=existing_text,
        updates=updates,
        remove_keys=remove_keys,
        slot_names=new_key_names,
        url_slot_names=new_url_names,
    )
    _write_private_env_file(write_path, merged_text)
    return read_app_env_state(app_or_id, home=home, preferred_member=preferred_member)


def collect_all_app_env_secrets(
    apps: list[dict] | tuple[dict, ...],
    home: Path | None = None,
    preferred_member: str = "emtroly",
) -> list[str]:
    """Gather sensitive secrets from app .env files (skips plain endpoint URLs without '@' userinfo)."""
    secrets: list[str] = []
    seen: set[str] = set()
    for app_item in apps or ():
        state = read_app_env_state(app_item, home=home, preferred_member=preferred_member)
        candidates = [str(s["key_value"] or "").strip() for s in state["slots"]]
        for u in state["url_slots"]:
            uval = str(u["key_value"] or "").strip()
            if "@" in urlsplit(uval).netloc:
                candidates.append(uval)
        candidates.extend(str(v or "").strip() for v in state["other_vars"].values())
        for clean in candidates:
            if len(clean) >= 6 and clean not in seen:
                seen.add(clean)
                secrets.append(clean)
    return secrets

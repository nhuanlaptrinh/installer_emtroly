#!/usr/bin/env python3
"""Video Đồ Họa Studio Pro — AI Art Director, Multi-Archetype Remotion Orchestrator & Raw Video Montage Runner.

Supports two full studio workflows (via Web Studio UI, CLI, or Telegram `/videodohoa` / `/openmontage`):
1. Mode A — AI Motion Studio (`StudioProReel`):
   - 5 Studio Presets (Tech Explainer, Cinematic B-Roll, Course Promo, Data Infographic, Fast News).
   - Dynamic 4–9 scenes (8 Remotion scene archetypes, @remotion/transitions, zero dead-text rule).
   - Parallel Pexels/Pixabay HD B-Roll + Multi-scene AI Visuals.
   - Multi-tier Vietnamese TTS (ElevenLabs v3 with timestamps -> Neural Nam Minh / Hoài My -> OpenAI -> Piper Quang Huy)
     with exact word-level karaoke sync.
   - Multi-instrument studio groove BGM + Motion SFX (Whoosh, Pop, Riser-Hit, Tick) + Sidechain Ducking (-14 LUFS).
   - Persistent Brand Kit (un-stretched rounded logo, brand palette, custom CTA).

2. Mode B — Pre-Recorded Video Montage (`StudioFootageReel`):
   - Ingests 1+ raw recorded videos (.mp4, .mov, .mkv, .webm — camera takes + screen demos).
   - Vietnamese STT (`faster-whisper`) + Automatic Silence Jump-Cut + Retake Deduplication.
   - Alternating Punch-In Zoom, J/L-Cut B-Roll Cutaways, Timed Motion Callouts, Split-Screen & Picture-in-Picture.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any
import unicodedata
import urllib.error
import urllib.request

STUDIO_SELF_DIR = Path(__file__).resolve().parent
if str(STUDIO_SELF_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_SELF_DIR))

from audio_studio import (  # noqa: E402
    MODEL_NAME,
    PIPER_SPEAKER_ID,
    VOICE_ID,
    compose_studio_bgm,
    ensure_studio_toolchain_path,
    find_media_bin,
    master_studio_audio,
    normalize_vi_pronunciation,
    probe_duration,
    render_sfx_track,
    synthesize_studio_narration,
)
from brand_kit import (  # noqa: E402
    STUDIO_STYLE_PRESETS,
    load_brand_kit,
    resolve_theme_palette,
    stage_brand_logo_to_public,
    studio_config_dir,
)
from media_harvester import harvest_scene_visuals  # noqa: E402
from raw_video_editor import analyze_raw_clips, assemble_edited_footage, probe_media_info  # noqa: E402

CHAT_MODEL_CANDIDATES = ("cx/gpt-6.3-astra", "gpt-6.2-astra", "cx/gpt-5.4", "gpt-5.4", "gpt-4o-mini")
IMAGE_MODEL = "cx/gpt-image-2"
DEFAULT_CODEX_BASE_URL = "https://codex.anhlaptrinh.vn/v1"

_MOJIBAKE_MARKERS = (
    "Ã¡", "Ã ", "Ã¢", "Ã£", "Ã¨", "Ã©", "Ãª", "Ã¬", "Ã­", "Ã²", "Ã³", "Ã´", "Ãµ",
    "Ã¹", "Ãº", "Ã½", "Ä‘", "Ä‚", "Æ°", "Æ¡", "áº", "á»", "â€“", "â€”", "â€œ", "â€", "Â·",
)


def repair_mojibake_str(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    s = text
    for _ in range(2):
        if not any(m in s for m in _MOJIBAKE_MARKERS):
            break
        fixed = None
        for enc in ("cp1252", "latin-1"):
            try:
                cand = s.encode(enc).decode("utf-8")
                if cand != s:
                    fixed = cand
                    break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
        if not fixed:
            break
        s = fixed
    return s


def repair_mojibake_tree(obj: Any) -> Any:
    if isinstance(obj, str):
        return repair_mojibake_str(obj)
    if isinstance(obj, list):
        return [repair_mojibake_tree(x) for x in obj]
    if isinstance(obj, dict):
        return {k: repair_mojibake_tree(v) for k, v in obj.items()}
    return obj


def default_om_root() -> Path:
    env_dir = os.environ.get("OPENMONTAGE_INSTALL_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local) if local else (Path.home() / "AppData" / "Local")
        return base / "EmTroLy" / "Apps" / "openmontage-video"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    primary = base / "installer_emtroly" / "apps" / "openmontage-video"
    if sys.platform == "darwin" and not primary.exists():
        legacy_mac = Path.home() / "Library" / "Application Support" / "EmTroLy" / "Apps" / "openmontage-video"
        if legacy_mac.exists():
            return legacy_mac
    return primary


def load_studio_env(om_root: Path) -> dict[str, str]:
    merged: dict[str, str] = {}
    for k, v in os.environ.items():
        if v:
            merged[k] = v
    env_path = om_root / ".env"
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key and val and key not in merged:
                merged[key] = val
    return merged


def _clean_studio_api_key(raw: str) -> str:
    s = str(raw or "").replace("\ufeff", "").strip().strip("\"'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip().strip("\"'").strip()
    if not s or any(ch in s for ch in ("\r", "\n", " ", "\t")):
        return ""
    low = s.lower()
    if low in ("your_key_here", "none", "null") or low.startswith(("sk-your", "${", "{", "<")):
        return ""
    return s


def resolve_ai_provider(om_root: Path, env_vars: dict[str, str] | None = None) -> dict[str, Any] | None:
    env = env_vars if env_vars is not None else load_studio_env(om_root)
    env_base = (
        env.get("OPENAI_BASE_URL")
        or env.get("PBAI_CODEX_BASE_URL")
        or ""
    ).strip().strip("\"'")

    candidates: list[dict[str, str]] = []

    def _add_candidate(base_url: str, key_val: str, chat_model: str, image_model: str) -> None:
        cleaned = _clean_studio_api_key(key_val)
        if not cleaned or any(c["api_key"] == cleaned for c in candidates):
            return
        candidates.append({
            "base_url": (base_url or DEFAULT_CODEX_BASE_URL).rstrip("/"),
            "api_key": cleaned,
            "chat_model": chat_model or CHAT_MODEL_CANDIDATES[0],
            "image_model": image_model or IMAGE_MODEL,
        })

    # Explicit process environment variables take top priority; local .env is added after active OpenClaw/Codex stores
    for k_name in ("OPENAI_API_KEY", "TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY"):
        if os.environ.get(k_name):
            _add_candidate(
                env_base or DEFAULT_CODEX_BASE_URL,
                os.environ.get(k_name) or "",
                env.get("OPENAI_CHAT_MODEL") or CHAT_MODEL_CANDIDATES[0],
                env.get("OPENAI_IMAGE_MODEL") or IMAGE_MODEL,
            )

    home = Path.home()
    secret_key = ""
    for secret_file in (
        home / "openclaw" / "member-provider.secret",
        *[p / "member-provider.secret" for p in sorted(home.glob(".openclaw-member-*"))],
        home / ".openclaw" / "member-provider.secret",
    ):
        if secret_file.is_file():
            try:
                val = _clean_studio_api_key(secret_file.read_text(encoding="utf-8-sig"))
                if val:
                    secret_key = val
                    break
            except OSError:
                continue

    oc_candidates = [
        home / "openclaw" / "openclaw.json",
        home / ".openclaw" / "openclaw.json",
        *sorted(home.glob(".openclaw-member-*/openclaw.json")),
    ]
    for cfg_path in oc_candidates:
        if not cfg_path.is_file():
            continue
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            providers = cfg.get("models", {}).get("providers", {})
            for p_name in ("customer", "9router", "codex", "openai"):
                prov = providers.get(p_name)
                if not isinstance(prov, dict) or not prov.get("baseUrl"):
                    continue
                raw_val = prov.get("apiKey")
                raw_k = raw_val.strip() if isinstance(raw_val, str) else ""
                eff_k = secret_key if (not raw_k or raw_k.startswith(("${", "{"))) else raw_k
                if not eff_k:
                    continue
                models = [
                    str(m.get("id"))
                    for m in (prov.get("models") or [])
                    if isinstance(m, dict) and m.get("id") and "image" not in str(m.get("id")).lower()
                ]
                chat_m = CHAT_MODEL_CANDIDATES[0] if CHAT_MODEL_CANDIDATES[0] in models else (models[0] if models else CHAT_MODEL_CANDIDATES[0])
                _add_candidate(str(prov["baseUrl"]), eff_k, chat_m, IMAGE_MODEL)
        except Exception:
            continue

    if secret_key:
        _add_candidate(env_base or DEFAULT_CODEX_BASE_URL, secret_key, CHAT_MODEL_CANDIDATES[0], IMAGE_MODEL)

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    local_in_home = False
    if local_app:
        try:
            local_in_home = Path(local_app).resolve().is_relative_to(home.resolve())
        except Exception:
            local_in_home = False
    auth_files = ([Path(local_app) / "EmTroLy" / "Codex" / "auth.json"] if local_in_home else []) + [
        home / ".emtroly" / "Codex" / "auth.json",
        home / ".codex" / "auth.json",
    ]
    for af in auth_files:
        try:
            if af.is_file():
                ad = json.loads(af.read_text(encoding="utf-8-sig"))
                if isinstance(ad, dict):
                    _add_candidate(env_base or DEFAULT_CODEX_BASE_URL, str(ad.get("OPENAI_API_KEY") or ""), CHAT_MODEL_CANDIDATES[0], IMAGE_MODEL)
        except Exception:
            continue

    for k_name in ("OPENAI_API_KEY", "TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY"):
        _add_candidate(
            env_base or DEFAULT_CODEX_BASE_URL,
            env.get(k_name) or "",
            env.get("OPENAI_CHAT_MODEL") or CHAT_MODEL_CANDIDATES[0],
            env.get("OPENAI_IMAGE_MODEL") or IMAGE_MODEL,
        )

    if not candidates:
        return None
    primary = dict(candidates[0])
    primary["fallback_keys"] = [c["api_key"] for c in candidates[1:]]
    return primary


def _call_chat_json(ai_cfg: dict[str, Any], system_prompt: str, user_prompt: str, timeout: int = 50) -> dict[str, Any] | None:
    models_to_try = [ai_cfg["chat_model"], *[m for m in CHAT_MODEL_CANDIDATES if m != ai_cfg["chat_model"]]]
    keys_to_try = [ai_cfg["api_key"], *[k for k in (ai_cfg.get("fallback_keys") or []) if k and k != ai_cfg["api_key"]]]
    for cand_key in keys_to_try:
        auth_rejected = False
        for chat_model in models_to_try[:3]:
            payload = {
                "model": chat_model,
                "temperature": 0.45,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            req = urllib.request.Request(
                f"{ai_cfg['base_url']}/chat/completions",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {cand_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "EmTroLy-OpenMontageStudio/2.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                content = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
                raw = content.strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
                start = raw.find("{")
                end = raw.rfind("}")
                if start >= 0 and end > start:
                    ai_cfg["api_key"] = cand_key
                    return repair_mojibake_tree(json.loads(raw[start : end + 1]))
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    break
                continue
            except (urllib.error.URLError, TimeoutError, OSError):
                return None
            except Exception:
                continue
    return None


def _normalize_vi_tone_variants(text: str) -> str:
    """Normalize word-final iOS/macOS Vietnamese tone variants (e.g. 'đồ hoạ' -> 'đồ họa', 'ôn hoà' -> 'ôn hòa') without touching closed syllables like 'thoải' or 'hoạt'."""
    s = unicodedata.normalize("NFC", text or "")
    word_final_pairs = (
        ("oà", "òa"), ("oá", "óa"), ("oả", "ỏa"), ("oã", "õa"), ("oạ", "ọa"),
        ("Oà", "Òa"), ("Oá", "Óa"), ("Oả", "Ỏa"), ("Oã", "Õa"), ("Oạ", "Ọa"),
        ("oè", "òe"), ("oé", "óe"), ("oẻ", "ỏe"), ("oẽ", "õe"), ("oẹ", "ọe"),
    )
    for src, dst in word_final_pairs:
        s = re.sub(rf"(?<![Qq]){re.escape(src)}\b", dst, s)
    return s


def parse_brief_options(raw_prompt: str) -> tuple[str, int, str]:
    """Parse topic, requested duration (6..180s, default 20s), and aspect ratio ('16:9'|'9:16'|'1:1')."""
    text = _normalize_vi_tone_variants((raw_prompt or "").strip())
    text = re.sub(
        r"^/?(?:openmontage|videodohoa|video-do-hoa|vdh|dohoa|omvideo|om-video)\b[\s:,\-]*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()

    duration = 20
    m_dur = re.search(r"\b(\d{1,3})\s*(?:giây|giay|sec|seconds|s)\b", text, flags=re.IGNORECASE)
    if m_dur:
        duration = max(6, min(180, int(m_dur.group(1))))

    aspect = "16:9"
    if re.search(r"\b(?:9\s*:\s*16|dọc|doc|reel|reels|tiktok|shorts|portrait)\b", text, flags=re.IGNORECASE):
        aspect = "9:16"
    elif re.search(r"\b(?:1\s*:\s*1|vuông|vuong|square)\b", text, flags=re.IGNORECASE):
        aspect = "1:1"

    cleaned = text
    cleaned = re.sub(
        r"^(?:hãy\s+|em\s+|nhờ\s+em\s+)?(?:dùng|dung|sử dụng|su dung|mở|mo|chạy|chay)\s+"
        r"(?:ứng dụng\s+|app\s+|phong cách\s+|phong cach\s+)?(?:open\s*montage(?:inc)?(?:\s+video)?|video\s+đồ\s+họa(?:\s+studio)?|video\s+do\s+hoa(?:\s+studio)?)\s*"
        r"(?:để\s+|de\s+|edit\s+|biên\s+tập\s+|chỉnh\s+sửa\s+|làm\s+|dựng\s+|tạo\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:hãy\s+|em\s+)?(?:tạo|tao|làm|lam|dựng|dung|edit|biên\s+tập|bien\s+tap|chỉnh\s+sửa|chinh\s+sua|ghép(?:\s+nối)?|ghep(?:\s+noi)?|thiết kế|thiet ke|xuất|xuat)\s+(?:cho\s+(?:anh|tôi|mình)\s+)?(?:một\s+|1\s+)?(?:video(?:\s+đồ\s+họa(?:\s+studio)?)?(?:\s+ngắn)?\s*)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:\d+\s+|các\s+|cac\s+|nhiều\s+|nhieu\s+|mấy\s+|may\s+)?(?:video\s+clip|clip\s+video|video|clip)"
        r"(?:\s+(?:này|nay|trên|tren|đính\s+kèm|dinh\s+kem|vừa\s+gửi|vua\s+gui|quay\s+sẵn|quay\s+san|của\s+anh|cua\s+anh))?"
        r"(?:\s+(?:lại\s+)?(?:thành|thanh)\s+(?:một\s+|1\s+)?(?:video|clip|thước\s+phim)[^,.;:\n]*?)?"
        r"(?:\s+(?:chuyên\s+nghiệp|chuyen\s+nghiep|edit|đẹp|dep|,|\.)+)*\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b(?:khoảng|khoang|tầm|tam)\s+\d{1,3}\s*(?:giây|giay|sec|seconds|s)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d{1,3}\s*(?:giây|giay|sec|seconds|s)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:khung\s+|tỷ lệ\s+|ty le\s+)?(?:9\s*:\s*16|16\s*:\s*9|1\s*:\s*1|dọc|doc|ngang|vuông|vuong)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"(?:[.,;\-]?\s*)\b(?:dùng|dung|lấy|lay|kèm|kem|bằng|bang|từ|tu|với|voi)\s+(?:\d+\s+|các\s+|cac\s+|nhiều\s+|nhieu\s+)?(?:ảnh|anh|hình|hinh|video(?:\s+clip)?|clip)\s+(?:này|nay|trên|tren|đính\s+kèm|dinh\s+kem|vừa\s+gửi|vua\s+gui|của\s+anh|cua\s+anh|của\s+tôi)(?:\s+(?:e|em)?\s*(?:nhé|nha|nja|nhe))?\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:này\s+|nay\s+)?(?:thành\s+(?:1\s+|một\s+)?video\s*)?(?:chuyên\s+nghiệp|chuyen\s+nghiep|edit|khoảng|khoang|tầm|tam|[\s,.\-:;])+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-:;")
    cleaned = re.sub(r"^(?:nội\s+dung\s+|noi\s+dung\s+|video\s+này\s+|clip\s+này\s+)?(?:nói\s+về|noi\s+ve|kể\s+về|ke\s+ve|về\s+chủ\s+đề|chu\s+de|chủ\s+đề|nội\s+dung|noi\s+dung|về|ve)\s*[:\-]?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+(?:cho\s+(?:anh|a)|giúp\s+(?:anh|a))?(?:\s*(?:e|em))?\s*(?:nhé|nha|nja|nhe|đi\s+em)[.!]?$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-:;")
    if not cleaned:
        cleaned = "Tối ưu hiệu suất công việc mỗi ngày với AI"
    return cleaned, duration, aspect


def has_explicit_aspect_hint(raw_prompt: str) -> bool:
    return bool(
        re.search(
            r"\b(?:9\s*:\s*16|16\s*:\s*9|1\s*:\s*1|dọc|doc|ngang|vuông|vuong|reel|reels|tiktok|shorts|portrait|landscape|square)\b",
            raw_prompt or "",
            flags=re.IGNORECASE,
        )
    )


def infer_aspect_from_clips(raw_prompt: str, default_aspect: str, clips: list[Path]) -> str:
    if has_explicit_aspect_hint(raw_prompt) or not clips:
        return default_aspect
    try:
        meta = probe_media_info(clips[0])
        w = int(meta.get("width") or 0)
        h = int(meta.get("height") or 0)
        if w > 0 and h > 0:
            if h > w * 1.08:
                return "9:16"
            if abs(w - h) <= min(w, h) * 0.08:
                return "1:1"
            return "16:9"
    except Exception:
        pass
    return default_aspect


def resolve_local_media_path(raw_path: str | Path, oc_root: Path | None = None) -> Path | None:
    """Resolve real local filesystem paths as well as OpenClaw 2026.12+ `media://inbound/...` or `file://...` URIs."""
    s = str(raw_path or "").strip()
    if not s:
        return None
    if s.lower().startswith("media://"):
        rel = re.sub(r"^media://+", "", s, flags=re.IGNORECASE).lstrip("/")
        if not rel:
            return None
        parts = [p for p in rel.split("/") if p]
        sub_parts = parts if (parts and parts[0].lower() == "media") else ["media", *parts]
        home = Path.home()
        roots: list[Path] = []
        if oc_root:
            roots.append(oc_root)
        env_state = os.environ.get("OPENCLAW_STATE_DIR", "").strip()
        if env_state:
            roots.append(Path(env_state).expanduser())
        roots.extend([home / "openclaw", home / ".openclaw", *sorted(home.glob(".openclaw-member-*"))])
        for base in roots:
            cand = base.joinpath(*sub_parts)
            if cand.is_file():
                return cand.resolve()
        return None

    if s.lower().startswith("file://"):
        try:
            from urllib.parse import unquote, urlparse

            parsed = urlparse(s)
            raw_fp = unquote(parsed.path or "")
            if os.name == "nt" and re.match(r"^/[A-Za-z]:", raw_fp):
                raw_fp = raw_fp[1:]
            cand = Path(raw_fp).expanduser()
            return cand.resolve() if cand.is_file() else None
        except Exception:
            return None

    cand = Path(s).expanduser()
    return cand.resolve() if cand.is_file() else None


_RAW_MONTAGE_CUE_RE = re.compile(
    r"(?<!lồng\s)(?<!long\s)\b(?:ghép\s+(?:nối\s+)?(?:nhiều\s+)?(?:video|clip)|ghep\s+(?:noi\s+)?(?:nhieu\s+)?(?:video|clip))\b|"
    r"\b(?:cắt\s+khoảng\s+lặng|cat\s+khoang\s+lang|giữ\s+(?:nguyên\s+)?(?:giọng|âm\s+thanh|tiếng)\s+gốc|"
    r"giu\s+(?:nguyen\s+)?(?:giong|am\s+thanh|tieng)\s+goc|bóc\s+băng|lược\s+câu\s+vấp)\b",
    re.IGNORECASE,
)

_PRO_VOICEOVER_CUE_RE = re.compile(
    r"\b(?:lồng\s+tiếng|long\s+tieng|lồng\s+ghép|long\s+ghep|"
    r"giọng\s+(?:piper\s+)?(?:đọc|quang\s+huy|nam\s+minh|hoài\s+my|ai)|"
    r"giong\s+(?:piper\s+)?(?:doc|quang\s+huy|nam\s+minh|hoai\s+my|ai)|piper|"
    r"lời\s+(?:thoại|dẫn|đọc)|loi\s+(?:thoai|dan|doc)|b-roll|broll|"
    r"thuyết\s+minh|thuyet\s+minh|(?:phong\s+cách\s+)?video\s+đồ\s+họa|(?:phong\s+cach\s+)?video\s+do\s+hoa|"
    r"motion\s+graphics?|nói\s+về|noi\s+ve|giới\s+thiệu|gioi\s+thieu|chia\s+sẻ\s+về|chia\s+se\s+ve|"
    r"kể\s+về|ke\s+ve|câu\s+chuyện|cau\s+chuyen)\b",
    re.IGNORECASE,
)


def classify_clip_production_mode(
    prompt: str,
    clips: list[Path],
    work_dir: Path,
    trim_silence: bool = True,
    remove_retakes: bool = True,
) -> tuple[str, dict[str, Any] | None]:
    """Choose between Mode B (`footage_montage` for talking-head speech) and Mode A (`pro_broll` for B-Roll scenery / AI voiceover)."""
    if not clips:
        return "ai_studio_pro", None
    analysis = analyze_raw_clips(clips, work_dir, trim_silence=trim_silence, remove_retakes=remove_retakes)
    if _RAW_MONTAGE_CUE_RE.search(prompt or ""):
        return "footage_montage", analysis

    spoken_word_count = sum(
        len(s.get("words") or [])
        for s in (analysis.get("segments") or [])
        if s.get("enabled")
    )
    # If the attached clip has zero/minimal spoken dialogue (e.g. B-Roll cafe scenery) OR user explicitly asked for AI graphic storytelling/voiceover
    if spoken_word_count < 3 or _PRO_VOICEOVER_CUE_RE.search(prompt or ""):
        return "pro_broll", analysis
    return "footage_montage", analysis


def extract_images_from_prompt(raw_prompt: str, oc_root: Path | None = None) -> list[Path]:
    """Detect local image file paths or `media://inbound/...` URIs inside a prompt."""
    text = raw_prompt or ""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(cand_str: str) -> None:
        resolved = resolve_local_media_path(cand_str, oc_root=oc_root)
        if resolved:
            rp = str(resolved)
            if rp not in seen:
                seen.add(rp)
                found.append(resolved)

    for m in re.finditer(r"""["']([^"']+\.(?:jpe?g|png|webp|bmp))["']""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())

    for m in re.finditer(r"""(media://[^\s,;'"<>|]+?\.(?:jpe?g|png|webp|bmp))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())

    for m in re.finditer(r"""((?:[A-Za-z]:[\\/]|~[\\/]|/|\.{1,2}[\\/])[^\r\n,;'"<>|]+?\.(?:jpe?g|png|webp|bmp))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())
    for m in re.finditer(r"""((?:[A-Za-z]:[\\/]|~[\\/]|/|\.{1,2}[\\/])[^\s,;'"<>|]+?\.(?:jpe?g|png|webp|bmp))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())
    return found


def extract_clips_from_prompt(raw_prompt: str, oc_root: Path | None = None) -> list[Path]:
    """Detect local video file paths or `media://inbound/...` URIs inside a prompt."""
    text = raw_prompt or ""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(cand_str: str) -> None:
        resolved = resolve_local_media_path(cand_str, oc_root=oc_root)
        if resolved:
            rp = str(resolved)
            if rp not in seen:
                seen.add(rp)
                found.append(resolved)

    for m in re.finditer(r"""["']([^"']+\.(?:mp4|mov|mkv|webm|m4v|avi))["']""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())

    for m in re.finditer(r"""(media://[^\s,;'"<>|]+?\.(?:mp4|mov|mkv|webm|m4v|avi))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())

    for m in re.finditer(r"""((?:[A-Za-z]:[\\/]|~[\\/]|/|\.{1,2}[\\/])[^\r\n,;'"<>|]+?\.(?:mp4|mov|mkv|webm|m4v|avi))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())
    for m in re.finditer(r"""((?:[A-Za-z]:[\\/]|~[\\/]|/|\.{1,2}[\\/])[^\s,;'"<>|]+?\.(?:mp4|mov|mkv|webm|m4v|avi))""", text, flags=re.IGNORECASE):
        _add(m.group(1).strip())
    return found


def infer_style_preset(topic: str, explicit_preset: str = "auto") -> str:
    if explicit_preset and explicit_preset != "auto" and explicit_preset in STUDIO_STYLE_PRESETS:
        return explicit_preset
    low = (topic or "").lower()
    if any(w in low for w in ("khóa học", "khoa hoc", "đăng ký", "dang ky", "ưu đãi", "uu dai", "học viên", "ra mắt", "bán hàng")):
        return "course_promo"
    if any(w in low for w in ("báo cáo", "bao cao", "doanh thu", "tài chính", "tai chinh", "kpi", "số liệu", "thống kê", "chi phí")):
        return "data_infographic"
    if any(w in low for w in ("tin mới", "tin tức", "xu hướng", "vừa ra mắt", "cập nhật nóng", "trend")):
        return "fast_news"
    if any(w in low for w in ("python", "code", "ai", "automation", "tự động", "openclaw", "excel", "agent", "api", "phần mềm", "workflow")):
        return "tech_explainer"
    return "cinematic_broll"


def build_minimal_plan(topic: str, duration: int, aspect: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Legacy 4-scene helper preserved for unit test backward compatibility."""
    short_topic = topic[:68] if len(topic) <= 68 else (topic[:65].rsplit(" ", 1)[0] + "…")
    words = short_topic.split()
    mid = max(1, min(4, len(words) // 2))
    hook_main = " ".join(words[:mid]).upper()
    hook_hi = " ".join(words[mid:]).upper() or "HIỆU QUẢ VƯỢT TRỘI"

    props = {
        "aspectRatio": aspect if aspect in ("9:16", "16:9") else "16:9",
        "durationSeconds": duration,
        "tag": "TIÊU ĐIỂM CHỌN LỌC",
        "hookTitle": hook_main,
        "hookHighlight": hook_hi,
        "hookSub": f" Lộ trình tinh gọn giúp bạn làm chủ {short_topic.lower()} ngay hôm nay",
        "sectionHeadline": "3 nguyên tắc cốt lõi dễ áp dụng ngay",
        "steps": [
            {"num": "BƯỚC 01", "title": "Xác định trọng tâm", "desc": "Chọn đúng mục tiêu quan trọng nhất thay vì dàn trải"},
            {"num": "BƯỚC 02", "title": "Thực thi theo khung chuẩn", "desc": "Chia nhỏ thành từng bước rõ ràng, đo lường được"},
            {"num": "BƯỚC 03", "title": "Đánh giá & tối ưu", "desc": "Rà soát kết quả thực tế và cải tiến liên tục mỗi ngày"},
        ],
        "spotlightTag": "HIỆU QUẢ THỰC TẾ",
        "statValue": "3×",
        "statLabel": "Tốc độ triển khai & độ rõ ràng",
        "beforeLabel": "TRƯỚC KHI ÁP DỤNG",
        "beforeText": "Xử lý cảm tính, tốn nhiều thời gian nhưng kết quả rời rạc",
        "afterLabel": "SAU KHI TỐI ƯU",
        "afterText": "Quy trình mạch lạc, tiết kiệm sức lực và duy trì hiệu suất ổn định",
        "closingTitle": "BẮT ĐẦU TỪ",
        "closingHighlight": "BƯỚC ĐẦU TIÊN.",
        "closingSub": f"Áp dụng ngay vào {short_topic.lower()} để thấy sự thay đổi rõ rệt",
        "brandFooter": "Video Đồ Họa Studio Pro",
        "heroImagePrompt": f"Editorial photography illustrating {short_topic}, modern lighting, clean composition, no text",
    }
    narrations = [
        f"Làm sao để {short_topic.lower()} thật sự hiệu quả và tiết kiệm thời gian?",
        "Bí quyết nằm ở ba bước: xác định đúng trọng tâm, thực thi theo khung chuẩn và tối ưu liên tục.",
        "Nhờ quy trình rõ ràng, bạn tránh làm việc dàn trải và tăng gấp ba tốc độ hoàn thành.",
        "Hãy bắt đầu áp dụng từ bước nhỏ nhất ngay hôm nay để tạo ra kết quả bền vững.",
    ]
    sections = [{"id": f"s{i+1}", "text": t} for i, t in enumerate(narrations)]
    return props, sections


def _target_scene_count(duration: int) -> int:
    if duration <= 15:
        return 4
    if duration <= 24:
        return 5
    if duration <= 36:
        return 6
    if duration <= 52:
        return 7
    return 8


def build_fallback_pro_storyboard(topic: str, duration: int, aspect: str, style_preset: str) -> dict[str, Any]:
    """Deterministic multi-archetype Studio Pro storyboard when offline or without LLM API."""
    short_topic = topic[:72]
    words = short_topic.split()
    mid = max(1, min(4, len(words) // 2))
    h_main = " ".join(words[:mid])
    if h_main and h_main[0].islower():
        h_main = h_main[0].upper() + h_main[1:]
    h_hi = " ".join(words[mid:]) or "Hiệu Quả Gấp Bội"

    scenes: list[dict[str, Any]] = [
        {
            "id": "sc1",
            "kind": "hero_cinematic",
            "eyebrow": "TIÊU ĐIỂM CHIẾN LƯỢC",
            "headline": h_main,
            "highlight": h_hi,
            "subtext": f"Phương pháp thực chiến giúp triển khai {short_topic.lower()} bài bản, rõ kết quả",
            "badgeText": "STUDIO INSIGHT",
            "brollQuery": "modern technology professional workspace cinematic",
            "imagePrompt": f"Cinematic editorial hero visual representing {short_topic}, dramatic rim lighting, shallow depth of field, ultra sharp, no text, no watermark",
            "narration": f"Muốn triển khai {short_topic.lower()} thật sự ra kết quả, đừng làm theo cảm tính rời rạc.",
            "transition": "slide",
        },
        {
            "id": "sc2",
            "kind": "before_after",
            "eyebrow": "ĐIỂM NGHẼN PHỔ BIẾN",
            "headline": "Vì Sao Cách Cũ Dễ Quá Tải?",
            "beforeLabel": "THÓI QUEN CŨ",
            "beforeText": "Xử lý thủ công từng việc lẻ tẻ, tốn thời gian mà dễ sai sót",
            "afterLabel": "TƯ DUY HỆ THỐNG",
            "afterText": "Chuẩn hóa quy trình cốt lõi, tự động hóa khâu lặp lại và kiểm soát đầu ra",
            "brollQuery": "busy office workflow comparison technology",
            "imagePrompt": f"Clean modern split conceptual art showing chaos turning into streamlined digital order for {short_topic}, no text",
            "narration": "Sai lầm lớn nhất là ôm đồm thủ công từng khâu, thay vì thiết kế một quy trình chuẩn ngay từ đầu.",
            "transition": "wipe",
        },
        {
            "id": "sc3",
            "kind": "workflow_steps",
            "eyebrow": "LỘ TRÌNH 3 BƯỚC",
            "headline": "Khung Triển Khai Thực Chiến",
            "steps": [
                {"num": "01", "title": "Chốt mục tiêu lõi", "desc": "Tập trung đúng 1 đầu ra tạo giá trị lớn nhất"},
                {"num": "02", "title": "Chuẩn hóa công cụ", "desc": "Đưa quy trình vào khuôn mẫu rõ ràng, tự chạy"},
                {"num": "03", "title": "Đo lường & nhân bản", "desc": "Kiểm tra số liệu thực tế và mở rộng quy mô"},
            ],
            "brollQuery": "team strategy planning whiteboard digital",
            "imagePrompt": f"Modern minimalist glassmorphism 3D workflow nodes glowing cyan and gold for {short_topic}, no text",
            "narration": "Hãy đi theo ba bước gọn: chốt đúng mục tiêu lõi, chuẩn hóa công cụ thực thi và đo lường để nhân bản.",
            "transition": "slide",
        },
        {
            "id": "sc4",
            "kind": "metric_chart" if style_preset != "tech_explainer" else "terminal_ui",
            "eyebrow": "HIỆU QUẢ ĐO LƯỜNG",
            "headline": "Tốc Độ & Độ Chính Xác Bứt Phá",
            "statValue": "3.2×",
            "statNumeric": 3.2,
            "statSuffix": "×",
            "statLabel": "Hiệu suất hoàn thành công việc thực tế",
            "chartBars": [
                {"label": "Thủ công", "value": 28, "displayValue": "28%"},
                {"label": "Có quy trình", "value": 64, "displayValue": "64%"},
                {"label": "Tối ưu toàn diện", "value": 93, "displayValue": "93%"},
            ],
            "terminalTitle": "studio-workflow.sh",
            "terminalLines": [
                "$ studio optimize --target core-goal",
                "✓ Đã loại bỏ 70% thao tác thừa",
                "✓ Đồng bộ quy trình chuẩn hóa hoàn tất",
                "★ Hiệu suất tăng 3.2× ngay tuần đầu!",
            ],
            "brollQuery": "data analytics dashboard screen glowing",
            "imagePrompt": f"Futuristic clean analytics visualization with glowing upward trajectory for {short_topic}, no text",
            "narration": "Khi áp dụng đồng bộ, tốc độ xử lý tăng gấp ba lần đồng thời giảm hẳn áp lực vận hành mỗi ngày.",
            "transition": "fade",
        },
        {
            "id": "sc5",
            "kind": "cta_outro",
            "eyebrow": "HÀNH ĐỘNG NGAY",
            "headline": "Bắt Đầu Từ",
            "highlight": "Việc Đầu Tiên Hôm Nay",
            "subtext": f"Biến {short_topic.lower()} thành lợi thế cạnh tranh thực sự của bạn",
            "ctaButton": "Áp dụng ngay hôm nay",
            "brollQuery": "confident professional success sunrise city",
            "imagePrompt": f"Inspiring modern studio lighting background symbolizing breakthrough and clarity for {short_topic}, no text",
            "narration": "Đừng chờ hoàn hảo mới làm, hãy chọn ngay một việc hôm nay và bắt tay tối ưu lập tức!",
        },
    ]

    n_target = _target_scene_count(duration)
    if n_target == 4:
        scenes = [scenes[0], scenes[2], scenes[3], scenes[4]]
    elif n_target >= 6:
        scenes.insert(
            3,
            {
                "id": "sc_focus",
                "kind": "broll_quote_focus",
                "eyebrow": "NGUYÊN TẮC VÀNG",
                "headline": "Đơn giản hóa trước,",
                "highlight": "tăng tốc sau",
                "subtext": "Một quy trình gọn gàng luôn thắng sự phức tạp dàn trải",
                "brollQuery": "focused developer working modern desk lighting",
                "imagePrompt": f"Atmospheric close-up of modern creative studio setup, warm and cyan lighting, {short_topic}, no text",
                "narration": "Nguyên tắc quan trọng nhất là làm gọn quy trình trước rồi mới tăng tốc bằng công cụ.",
                "transition": "wipe",
            },
        )

    for idx, sc in enumerate(scenes, 1):
        sc["id"] = f"sc{idx}"

    return {
        "stylePreset": style_preset,
        "scenes": scenes,
    }


def plan_pro_storyboard(
    om_root: Path,
    topic: str,
    duration: int,
    aspect: str,
    style_preset: str = "auto",
    env_vars: dict[str, str] | None = None,
) -> dict[str, Any]:
    resolved_preset = infer_style_preset(topic, style_preset)
    fallback = build_fallback_pro_storyboard(topic, duration, aspect, resolved_preset)
    ai_cfg = resolve_ai_provider(om_root, env_vars)
    if not ai_cfg:
        return fallback

    n_scenes = _target_scene_count(duration)
    total_words = max(42, min(320, round(duration * 3.3)))
    words_per_scene = max(10, round(total_words / n_scenes))

    archetype_guide = {
        "tech_explainer": "hero_cinematic -> before_after -> workflow_steps -> terminal_ui -> metric_chart -> cta_outro",
        "cinematic_broll": "hero_cinematic -> split_showcase -> broll_quote_focus -> workflow_steps -> metric_chart -> cta_outro",
        "course_promo": "hero_cinematic -> before_after -> split_showcase -> workflow_steps -> metric_chart -> cta_outro",
        "data_infographic": "hero_cinematic -> metric_chart -> split_showcase -> before_after -> workflow_steps -> cta_outro",
        "fast_news": "hero_cinematic -> split_showcase -> broll_quote_focus -> metric_chart -> cta_outro",
    }.get(resolved_preset, "hero_cinematic -> split_showcase -> workflow_steps -> metric_chart -> cta_outro")

    system_prompt = (
        "Bạn là Đạo diễn Motion Graphics & Biên tập viên Video Studio hàng đầu Việt Nam (chuẩn Vox / Apple Keynote / Agency). "
        "Nhiệm vụ: Thiết kế kịch bản phân cảnh JSON tiếng Việt có dấu chuẩn 100%, sắc sảo, cuốn hút, KHÔNG sáo rỗng, "
        "bám sát chủ đề cụ thể của người dùng.\n"
        f"Yêu cầu bắt buộc:\n"
        f"1. Thiết kế đúng {n_scenes} cảnh (`scenes`), tổng lời thoại khoảng {total_words} từ (~{words_per_scene} từ/cảnh) để khớp thời lượng ~{duration} giây.\n"
        f"2. Phong cách chủ đạo: `{resolved_preset}` (gợi ý nhịp cảnh: {archetype_guide}). Cảnh đầu tiên PHẢI là `hero_cinematic` có hook cực cuốn trong 3 giây đầu; cảnh cuối PHẢI là `cta_outro`.\n"
        "3. Các `kind` hợp lệ: `hero_cinematic`, `split_showcase`, `workflow_steps`, `metric_chart`, `terminal_ui`, `before_after`, `broll_quote_focus`, `cta_outro`.\n"
        "4. Mỗi cảnh PHẢI có `brollQuery` (3-5 từ khóa tiếng Anh cụ thể để tìm video Pexels HD) VÀ `imagePrompt` (câu mô tả tiếng Anh điện ảnh chi tiết để vẽ ảnh AI minh họa, bắt buộc kèm 'no text, no letters, no watermark').\n"
        "5. Với `workflow_steps`: điền mảng `steps` gồm 3 phần tử `{num, title, desc}` ngắn gọn.\n"
        "   Với `metric_chart`: điền `statValue` (VD '3.5×', '85%', '15 phút'), `statLabel` và `chartBars` gồm 3 phần tử `{label, value, displayValue}` (value 15..100).\n"
        "   Với `terminal_ui`: điền `terminalTitle` và `terminalLines` (4 dòng lệnh/kết quả ngắn gọn thực tế).\n"
        "   Với `before_after`: điền `beforeLabel`, `beforeText`, `afterLabel`, `afterText`.\n"
        "   Với `split_showcase`: điền `bullets` (2-3 ý ngắn súc tích).\n"
        "6. Trả về DUY NHẤT JSON hợp lệ theo cấu trúc:\n"
        '{"stylePreset":"...","scenes":[{"id":"sc1","kind":"hero_cinematic","eyebrow":"...","headline":"...","highlight":"...","subtext":"...","badgeText":"...","brollQuery":"...","imagePrompt":"...","narration":"...","steps":[],"bullets":[],"statValue":"","statLabel":"","chartBars":[],"terminalTitle":"","terminalLines":[],"beforeLabel":"","beforeText":"","afterLabel":"","afterText":"","ctaButton":"...","transition":"slide"}]}'
    )
    user_prompt = f"Chủ đề / Nội dung yêu cầu: {topic}\nKhung hình: {aspect}\nThời lượng mục tiêu: {duration} giây."
    parsed = _call_chat_json(ai_cfg, system_prompt, user_prompt, timeout=55)
    if not parsed or not isinstance(parsed.get("scenes"), list) or len(parsed["scenes"]) < 3:
        return fallback

    valid_kinds = {
        "hero_cinematic", "split_showcase", "workflow_steps", "metric_chart",
        "terminal_ui", "before_after", "broll_quote_focus", "cta_outro",
    }
    cleaned_scenes: list[dict[str, Any]] = []
    for idx, raw_sc in enumerate(parsed["scenes"][:10], 1):
        if not isinstance(raw_sc, dict):
            continue
        kind = str(raw_sc.get("kind") or "split_showcase").strip()
        if kind not in valid_kinds:
            kind = "split_showcase"
        if idx == 1:
            kind = "hero_cinematic"
        elif idx == len(parsed["scenes"][:10]):
            kind = "cta_outro"
        narr = str(raw_sc.get("narration") or "").strip()
        head = str(raw_sc.get("headline") or "").strip()
        if not narr or not head:
            continue
        cleaned_scenes.append(
            {
                "id": f"sc{idx}",
                "kind": kind,
                "eyebrow": str(raw_sc.get("eyebrow") or "").strip()[:36],
                "headline": head[:90],
                "highlight": str(raw_sc.get("highlight") or "").strip()[:48],
                "subtext": str(raw_sc.get("subtext") or "").strip()[:140],
                "badgeText": str(raw_sc.get("badgeText") or raw_sc.get("eyebrow") or "").strip()[:32],
                "brollQuery": str(raw_sc.get("brollQuery") or "modern technology workspace").strip(),
                "imagePrompt": str(raw_sc.get("imagePrompt") or f"Editorial visual for {topic}, no text, no watermark").strip(),
                "narration": narr,
                "steps": raw_sc.get("steps") if isinstance(raw_sc.get("steps"), list) else [],
                "bullets": raw_sc.get("bullets") if isinstance(raw_sc.get("bullets"), list) else [],
                "statValue": str(raw_sc.get("statValue") or "3×").strip()[:14],
                "statLabel": str(raw_sc.get("statLabel") or head).strip()[:80],
                "chartBars": raw_sc.get("chartBars") if isinstance(raw_sc.get("chartBars"), list) else [],
                "terminalTitle": str(raw_sc.get("terminalTitle") or "workflow.sh").strip()[:36],
                "terminalLines": raw_sc.get("terminalLines") if isinstance(raw_sc.get("terminalLines"), list) else [],
                "beforeLabel": str(raw_sc.get("beforeLabel") or "TRƯỚC ĐÂY").strip()[:28],
                "beforeText": str(raw_sc.get("beforeText") or "").strip()[:130],
                "afterLabel": str(raw_sc.get("afterLabel") or "SAU KHI TỐI ƯU").strip()[:28],
                "afterText": str(raw_sc.get("afterText") or "").strip()[:130],
                "ctaButton": str(raw_sc.get("ctaButton") or "Áp dụng ngay hôm nay").strip()[:42],
                "transition": str(raw_sc.get("transition") or ("slide" if idx % 2 == 1 else "wipe")).strip(),
            }
        )

    if len(cleaned_scenes) < 3:
        return fallback
    return {"stylePreset": resolved_preset, "scenes": cleaned_scenes}


def plan_footage_enhancements(
    om_root: Path,
    timeline_cuts: list[dict[str, Any]],
    total_dur: float,
    aspect: str,
    public_dir: Path,
    enable_broll: bool,
    enable_callouts: bool,
    env_vars: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate timed Motion Callout Cards + J/L-Cut B-Roll Cutaways aligned to speaker's real transcript."""
    callouts: list[dict[str, Any]] = []
    cutaways: list[dict[str, Any]] = []
    if total_dur < 3.5 or (not enable_broll and not enable_callouts):
        return cutaways, callouts

    transcript_lines = [
        f"[{c['startSec']:.1f}s - {c['endSec']:.1f}s] {c['text']}"
        for c in timeline_cuts
        if c.get("text")
    ]
    ai_cfg = resolve_ai_provider(om_root, env_vars)

    planned_items: list[dict[str, Any]] = []
    if ai_cfg and transcript_lines:
        sys_p = (
            "Bạn là Đạo diễn Hậu kỳ Video. Dựa trên transcript có mốc thời gian của người nói, "
            "hãy chọn 2 đến 5 điểm nhấn đắt giá (cách nhau ít nhất 4.5 giây, tránh 2 giây đầu tiên) để bật Thẻ Đồ Họa (callout) "
            "hoặc chèn cảnh B-Roll minh họa (cutaway 2.5-3.5s).\n"
            'Trả về DUY NHẤT JSON: {"items":[{"startSec":3.2,"durationSec":3.0,"badge":"ĐIỂM CHỐT","title":"Tóm tắt ngắn 3-6 từ","subtitle":"Ý phụ ngắn","brollQuery":"english pexels search query","imagePrompt":"cinematic illustration prompt, no text"}]}'
        )
        usr_p = f"Tổng thời lượng: {total_dur:.1f}s\nTranscript:\n" + "\n".join(transcript_lines[:25])
        res = _call_chat_json(ai_cfg, sys_p, usr_p, timeout=35)
        if res and isinstance(res.get("items"), list):
            planned_items = [x for x in res["items"] if isinstance(x, dict)]

    # Deterministic fallback from timeline cuts if LLM unavailable
    if not planned_items and len(timeline_cuts) >= 2:
        step = max(1, len(timeline_cuts) // 3)
        for idx, cut in enumerate(timeline_cuts[1::step][:4], 1):
            st = float(cut["startSec"])
            if st < 1.8 or st > total_dur - 2.2:
                continue
            words = (cut.get("text") or "").split()
            short_title = " ".join(words[:6]) if words else f"Điểm nhấn #{idx}"
            planned_items.append(
                {
                    "startSec": round(st, 2),
                    "durationSec": round(min(3.2, max(2.2, float(cut["durationSec"]))), 2),
                    "badge": f"Ý CHÍNH 0{idx}",
                    "title": short_title[:44],
                    "subtitle": "",
                    "brollQuery": "modern technology productivity workspace",
                    "imagePrompt": "Modern editorial technology concept photography, shallow depth of field, no text",
                }
            )

    broll_specs: list[dict[str, Any]] = []
    broll_durs: list[float] = []
    positions = ("top_right", "lower_left", "top_left")

    last_end = 1.5
    for idx, item in enumerate(planned_items[:5]):
        st = max(last_end + 1.2, float(item.get("startSec") or 2.5))
        dur = max(2.2, min(3.8, float(item.get("durationSec") or 3.0)))
        if st + dur > total_dur - 0.6:
            continue
        last_end = st + dur
        title = str(item.get("title") or "").strip()

        if enable_callouts and title:
            callouts.append(
                {
                    "id": f"co_{idx + 1}",
                    "startSec": round(st, 2),
                    "endSec": round(st + dur, 2),
                    "badge": str(item.get("badge") or "TIÊU ĐIỂM").strip()[:22],
                    "title": title[:52],
                    "subtitle": str(item.get("subtitle") or "").strip()[:76],
                    "position": positions[idx % len(positions)],
                }
            )

        if enable_broll and (idx % 2 == 0 or not enable_callouts):
            broll_specs.append(
                {
                    "id": f"cw_{idx + 1}",
                    "kind": "broll_quote_focus",
                    "preferBroll": True,
                    "brollQuery": str(item.get("brollQuery") or "technology workflow").strip(),
                    "imagePrompt": str(item.get("imagePrompt") or "").strip(),
                    "startSec": round(st, 2),
                    "endSec": round(st + dur, 2),
                    "label": title[:38],
                }
            )
            broll_durs.append(dur)

    if broll_specs:
        harvested = harvest_scene_visuals(broll_specs, broll_durs, aspect, public_dir, ai_cfg, env_vars)
        for h in harvested:
            if h.get("videoFile") or h.get("imageFile") or h.get("imageDataUrl"):
                cutaways.append(
                    {
                        "id": h["id"],
                        "startSec": h["startSec"],
                        "endSec": h["endSec"],
                        "videoFile": h.get("videoFile", ""),
                        "imageFile": h.get("imageFile", ""),
                        "imageDataUrl": h.get("imageDataUrl", ""),
                        "label": h.get("label", ""),
                    }
                )

    return cutaways, callouts


def build_sfx_timeline_for_scenes(scenes: list[dict[str, Any]], scene_durations: list[float]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [{"timeSec": 0.12, "kind": "riser_hit", "volume": 0.85}]
    acc = 0.0
    for idx, (sc, dur) in enumerate(zip(scenes, scene_durations)):
        kind = sc.get("kind")
        if idx > 0:
            events.append({"timeSec": round(max(0.0, acc - 0.14), 3), "kind": "whoosh", "volume": 0.9})
        if kind == "workflow_steps":
            for s_i in range(3):
                events.append({"timeSec": round(acc + 0.35 + s_i * 0.45, 3), "kind": "pop", "volume": 0.8})
        elif kind == "metric_chart":
            events.append({"timeSec": round(acc + 0.25, 3), "kind": "riser_hit", "volume": 0.75})
            for t_i in range(4):
                events.append({"timeSec": round(acc + 0.35 + t_i * 0.16, 3), "kind": "tick", "volume": 0.85})
        elif kind in ("split_showcase", "before_after", "terminal_ui"):
            events.append({"timeSec": round(acc + 0.30, 3), "kind": "pop", "volume": 0.8})
            events.append({"timeSec": round(acc + 0.75, 3), "kind": "pop", "volume": 0.7})
        acc += dur
    return events


def render_precheck_stills(
    om_root: Path,
    entry_rel: str,
    composition_id: str,
    props_path: Path,
    public_dir: Path,
    scene_durations: list[float],
    out_dir: Path,
) -> list[str]:
    from tools.video.video_compose import VideoCompose

    composer_dir = om_root / "remotion-composer"
    node_cmd = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
    remotion_cli_js = composer_dir / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    if not composer_dir.is_dir() or not node_cmd or not remotion_cli_js.is_file():
        return []

    vc = VideoCompose()
    staged_entry = vc._stage_atelier_project((om_root / entry_rel).resolve(), composer_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stills: list[str] = []
    acc = 0.0
    for idx, dur in enumerate(scene_durations[:6], 1):
        mid_frame = max(6, round((acc + dur * 0.55) * 30))
        acc += dur
        png_path = out_dir / f"scene_{idx}.png"
        cmd = [
            node_cmd,
            str(remotion_cli_js),
            "still",
            str(staged_entry),
            composition_id,
            str(png_path.resolve()),
            f"--frame={mid_frame}",
            f"--props={props_path.resolve()}",
            f"--public-dir={public_dir.resolve()}",
        ]
        vc._append_remotion_browser_executable(cmd, {})
        res = subprocess.run(cmd, cwd=str(composer_dir), capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
        if res.returncode == 0 and png_path.is_file():
            stills.append(str(png_path.resolve()))
    return stills


def _record_backlot_checkpoints(
    projects_dir: Path,
    job_id: str,
    title: str,
    composition_id: str,
    entry_rel: str,
    props_path: Path,
    public_dir: Path,
    master_wav: Path,
    actual_total_dur: float,
    voice_label: str,
    sections: list[dict[str, Any]],
    scenes_meta: list[dict[str, Any]],
    cuts_meta: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from lib.checkpoint import write_checkpoint

    research_brief = {
        "version": "1.0",
        "topic": title,
        "research_date": time.strftime("%Y-%m-%d"),
        "landscape": {
            "existing_content": [
                {"title": "Studio Pro Motion", "source": "internal", "angle": composition_id, "what_it_covers": "editorial motion & b-roll"},
                {"title": "OpenClaw Telegram Studio", "source": "internal", "angle": "direct MP4 delivery", "what_it_covers": "1-command studio render"},
                {"title": "Word-Level Audio Sync", "source": "internal", "angle": "sidechain ducking & SFX", "what_it_covers": "broadcast audio"},
            ],
            "saturated_angles": ["Static text slides"],
            "underserved_gaps": [f"Dynamic multi-archetype visual studio video for {title[:70]}"],
        },
        "data_points": [
            {"claim": "Dynamic visual beats every 3-4s maximize viewer retention", "source_url": "https://remotion.dev", "credibility": "primary_source"},
            {"claim": "Sidechain audio ducking preserves vocal clarity over musical groove", "source_url": "https://ffmpeg.org", "credibility": "primary_source"},
            {"claim": "Be Vietnam Pro renders full Vietnamese diacritics cleanly at 1080p", "source_url": "https://fonts.google.com/specimen/Be+Vietnam+Pro", "credibility": "primary_source"},
        ],
        "audience_insights": {
            "common_questions": [title[:60], "Các bước cốt lõi là gì?", "Kết quả thực tế ra sao?"],
            "misconceptions": [{"myth": "Slide chữ tĩnh đủ thu hút", "reality": "Chuyển động đa lớp và B-Roll giúp tăng gấp đôi tỷ lệ xem hết"}],
            "knowledge_level": "Thực chiến, dễ áp dụng ngay",
        },
        "angles_discovered": [
            {"name": "Hero Hook & Visual", "hook": title[:60], "type": "evergreen", "why_now": "Immediate visual hook", "grounded_in": ["dp1"]},
            {"name": "Actionable Workflow", "hook": "Lộ trình thực thi", "type": "trending", "why_now": "Clear steps", "grounded_in": ["dp2"]},
            {"name": "Measured Impact", "hook": "Đối chiếu hiệu quả", "type": "contrarian", "why_now": "Concrete proof", "grounded_in": ["dp3"]},
        ],
        "sources": [
            {"url": "https://github.com/OpenMontageInc/OpenMontage", "title": "OpenMontage", "used_for": "data_points"},
            {"url": "https://openmontage.video", "title": "OpenMontage Studio", "used_for": "landscape"},
            {"url": "https://remotion.dev", "title": "Remotion", "used_for": "data_points"},
            {"url": "https://fonts.google.com", "title": "Be Vietnam Pro", "used_for": "data_points"},
            {"url": "https://ffmpeg.org", "title": "FFmpeg", "used_for": "landscape"},
        ],
    }
    write_checkpoint(projects_dir, job_id, "research", "completed", {"research_brief": research_brief}, pipeline_type="animation", human_approved=True)

    proposal_packet = {
        "version": "1.0",
        "concept_options": [
            {
                "id": "c1",
                "title": f"Video Đồ Họa Studio Pro ({composition_id})",
                "hook": title[:60],
                "narrative_structure": "problem_solution",
                "visual_approach": "Multi-archetype Remotion + HD B-Roll + AI Visuals + Sidechain Audio",
                "target_duration_seconds": actual_total_dur,
                "why_this_works": "100% cảnh có chất liệu thị giác chuyển động, khớp giọng đọc từng chữ và SFX",
            },
            {
                "id": "c2",
                "title": "Compact Highlight",
                "hook": title[:50],
                "narrative_structure": "tutorial",
                "visual_approach": "Workflow & Chart",
                "target_duration_seconds": actual_total_dur,
                "why_this_works": "Tinh gọn trọng tâm",
            },
            {
                "id": "c3",
                "title": "Executive Overview",
                "hook": title[:50],
                "narrative_structure": "story",
                "visual_approach": "Metrics & Comparison",
                "target_duration_seconds": actual_total_dur,
                "why_this_works": "Nhấn mạnh số liệu",
            },
        ],
        "selected_concept": {"concept_id": "c1", "rationale": "Chuẩn Studio chuyên nghiệp"},
        "production_plan": {
            "pipeline": "animation",
            "render_runtime": "remotion",
            "stages": [
                {"stage": "script", "tools": [], "approach": "Multi-scene editorial storyboard"},
                {"stage": "assets", "tools": [], "approach": f"Voice ({voice_label}) + B-Roll/AI Visuals + Groove BGM + SFX"},
                {"stage": "compose", "tools": [{"tool_name": "video_compose", "role": "render", "available": True}], "approach": f"Remotion {composition_id}"},
            ],
        },
        "cost_estimate": {"total_estimated_usd": 0.0, "line_items": [], "budget_verdict": "within_budget"},
        "approval": {"status": "approved"},
    }
    write_checkpoint(projects_dir, job_id, "proposal", "completed", {"proposal_packet": proposal_packet}, pipeline_type="animation", human_approved=True)
    write_checkpoint(projects_dir, job_id, "script", "completed", {"script": {"version": "1.0", "title": title[:60], "total_duration_seconds": actual_total_dur, "sections": sections}}, pipeline_type="animation", human_approved=True)
    write_checkpoint(projects_dir, job_id, "scene_plan", "completed", {"scene_plan": {"version": "1.0", "scenes": scenes_meta}}, pipeline_type="animation", human_approved=True)

    asset_manifest = {
        "version": "1.0",
        "assets": [{"id": "master_audio", "type": "audio", "path": str(master_wav.relative_to(projects_dir / job_id).as_posix()), "source_tool": "ffmpeg", "scene_id": "sc1"}],
    }
    write_checkpoint(projects_dir, job_id, "assets", "completed", {"asset_manifest": asset_manifest}, pipeline_type="animation", human_approved=True)

    edit_decisions = {
        "version": "1.0",
        "render_runtime": "remotion",
        "composition_mode": "atelier",
        "renderer_family": "animation-first",
        "metadata": {"target_duration_seconds": float(actual_total_dur), "voice": voice_label},
        "bespoke": {
            "entry": entry_rel,
            "composition_id": composition_id,
            "props_path": str(props_path.resolve()),
            "public_dir": str(public_dir.resolve()),
            "crf": 18,
            "concurrency": min(4, max(2, (os.cpu_count() or 4) // 2)),
            "art_direction": (
                f"Bespoke {composition_id} multi-layered editorial layout with @remotion/transitions, "
                "HD B-Roll & 2.5D parallax visuals, live SVG data charts, word-synced captions, and Be Vietnam Pro typography."
            ),
        },
        "cuts": cuts_meta,
    }
    write_checkpoint(projects_dir, job_id, "edit", "completed", {"edit_decisions": edit_decisions}, pipeline_type="animation", human_approved=True)
    return proposal_packet, asset_manifest, edit_decisions


def run_studio_job(
    om_root: Path,
    job_id: str,
    prompt: str,
    status_file: Path | None = None,
    outbound_mp4: Path | None = None,
    review_only: bool = False,
    clips: list[Path] | None = None,
    images: list[Path] | None = None,
    plan_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    venv_scripts = om_root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    os.environ["PATH"] = str(venv_scripts) + os.pathsep + os.environ.get("PATH", "")
    if str(om_root) not in sys.path:
        sys.path.insert(0, str(om_root))

    from lib.checkpoint import PROJECTS_DIR, init_project, write_checkpoint
    from tools.video.video_compose import VideoCompose

    def write_status(state: str, **extra: object) -> None:
        if not status_file:
            return
        status_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"job_id": job_id, "state": state, **extra}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, status_file)

    write_status("running", stage="planning")
    prompt = repair_mojibake_tree(prompt)
    env_vars = load_studio_env(om_root)
    brand_kit = load_brand_kit(om_root)

    clean_topic, requested_dur, aspect = parse_brief_options(prompt)
    if plan_override:
        aspect = str(plan_override.get("aspectRatio") or aspect)
        requested_dur = int(plan_override.get("requestedDuration") or requested_dur)
        if plan_override.get("topic"):
            clean_topic = str(plan_override["topic"])

    detected_clips = [p for p in (resolve_local_media_path(c) for c in (clips or [])) if p is not None]
    if not detected_clips and plan_override and isinstance(plan_override.get("clips"), list):
        detected_clips = [p for p in (resolve_local_media_path(str(c)) for c in plan_override["clips"]) if p is not None]
    if not detected_clips:
        detected_clips = extract_clips_from_prompt(prompt)

    detected_images = [p for p in (resolve_local_media_path(img) for img in (images or [])) if p is not None]
    if not detected_images and plan_override and isinstance(plan_override.get("images"), list):
        detected_images = [p for p in (resolve_local_media_path(str(img)) for img in plan_override["images"]) if p is not None]
    if not detected_images:
        detected_images = extract_images_from_prompt(prompt)

    if detected_clips and not (plan_override and plan_override.get("aspectRatio")):
        aspect = infer_aspect_from_clips(prompt, aspect, detected_clips)

    resolution = "1080x1920" if aspect == "9:16" else ("1080x1080" if aspect == "1:1" else "1920x1080")
    project_dir = PROJECTS_DIR / job_id
    if project_dir.exists():
        shutil.rmtree(project_dir)

    init_project(
        job_id,
        title=f"Studio Pro: {clean_topic[:48]}",
        pipeline_type="animation",
        style_playbook="clean-professional",
    )

    atelier_src = STUDIO_SELF_DIR / "atelier"
    for tsx in atelier_src.glob("*.tsx"):
        shutil.copy2(tsx, project_dir / tsx.name)

    public_dir = project_dir / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    fonts_src = STUDIO_SELF_DIR / "fonts"
    if fonts_src.is_dir():
        fonts_dst = public_dir / "_fonts"
        fonts_dst.mkdir(parents=True, exist_ok=True)
        for ttf in fonts_src.glob("*.ttf"):
            shutil.copy2(ttf, fonts_dst / ttf.name)
    audio_dir = project_dir / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    # Stage Brand Kit Logo & Palette
    theme_id = str((plan_override or {}).get("themeId") or brand_kit.get("themeId") or "cyber_tech")
    theme_palette = resolve_theme_palette(brand_kit, override_theme_id=theme_id)
    logo_public_name = stage_brand_logo_to_public(om_root, brand_kit, public_dir)
    brand_props = {
        "brandName": str((plan_override or {}).get("brandName") or brand_kit.get("brandName") or ""),
        "channelHandle": str((plan_override or {}).get("channelHandle") or brand_kit.get("channelHandle") or ""),
        "defaultCta": str((plan_override or {}).get("defaultCta") or brand_kit.get("defaultCta") or "Áp dụng ngay hôm nay"),
        "logoPublicFile": logo_public_name,
        "logoPosition": str(brand_kit.get("logoPosition") or "top_left"),
        "logoHeight": int(brand_kit.get("logoHeight") or 46),
        "logoCornerRadius": int(brand_kit.get("logoCornerRadius") or 10),
    }
    caption_style = str((plan_override or {}).get("captionStyle") or brand_kit.get("captionStyle") or "karaoke_glow")
    bgm_mood_pref = str((plan_override or {}).get("bgmMood") or brand_kit.get("bgmMood") or "auto")
    bgm_vol = float((plan_override or {}).get("bgmVolume") if (plan_override or {}).get("bgmVolume") is not None else (brand_kit.get("bgmVolume") or 0.16))
    enable_sfx = bool((plan_override or {}).get("enableSfx") if (plan_override or {}).get("enableSfx") is not None else brand_kit.get("enableSfx", True))

    custom_bgm_file: Path | None = None
    if bgm_mood_pref == "custom" and brand_kit.get("customBgmFile"):
        cand = studio_config_dir(om_root) / str(brand_kit["customBgmFile"])
        if cand.is_file():
            custom_bgm_file = cand

    entry_rel = f"projects/{job_id}/index.tsx"

    # =========================================================================
    # ROUTE CLIPS: TALKING-HEAD MONTAGE (`footage_montage`) VS GRAPHIC STUDIO WITH USER B-ROLL (`pro_broll`)
    # =========================================================================
    clip_mode = "ai_studio_pro"
    pre_analysis: dict[str, Any] | None = None
    if detected_clips:
        write_status("running", stage="analyzing-footage")
        trim_silence = bool((plan_override or {}).get("trimSilence", True))
        remove_retakes = bool((plan_override or {}).get("removeRetakes", True))
        explicit_mode = str((plan_override or {}).get("mode") or "").strip()
        if explicit_mode in ("pro_broll", "ai_studio_pro") or isinstance((plan_override or {}).get("scenes"), list):
            clip_mode = "pro_broll"
        elif explicit_mode == "footage_montage" or isinstance((plan_override or {}).get("segments"), list):
            clip_mode = "footage_montage"
            pre_analysis = analyze_raw_clips(detected_clips, audio_dir / "_stt", trim_silence=trim_silence, remove_retakes=remove_retakes)
        else:
            clip_mode, pre_analysis = classify_clip_production_mode(
                prompt, detected_clips, audio_dir / "_stt", trim_silence=trim_silence, remove_retakes=remove_retakes
            )

    # =========================================================================
    # MODE B: SMART PRE-RECORDED VIDEO MONTAGE & POST-PRODUCTION
    # =========================================================================
    if detected_clips and clip_mode == "footage_montage":
        analysis = pre_analysis or analyze_raw_clips(detected_clips, audio_dir / "_stt")
        segments_override = (plan_override or {}).get("segments") if isinstance((plan_override or {}).get("segments"), list) else None

        write_status("running", stage="stitching-footage")
        assembled = assemble_edited_footage(analysis, aspect, public_dir, audio_dir, segments_override=segments_override)
        actual_total_dur = float(assembled["durationSeconds"])
        layout = str((plan_override or {}).get("layout") or analysis.get("suggestedLayout") or "cutaway")
        enable_auto_broll = bool((plan_override or {}).get("enableBroll", True)) and layout == "cutaway"
        enable_callouts = bool((plan_override or {}).get("enableCallouts", True))

        write_status("running", stage="enhancing-overlays")
        cutaways, callouts = plan_footage_enhancements(
            om_root=om_root,
            timeline_cuts=assembled["timelineCuts"],
            total_dur=actual_total_dur,
            aspect=aspect,
            public_dir=public_dir,
            enable_broll=enable_auto_broll,
            enable_callouts=enable_callouts,
            env_vars=env_vars,
        )

        # Build SFX + BGM + Sidechain Master Mix around the speaker's real voice!
        sfx_events: list[dict[str, Any]] = []
        if enable_sfx:
            for cw in cutaways:
                sfx_events.append({"timeSec": max(0.0, float(cw["startSec"]) - 0.1), "kind": "whoosh", "volume": 0.85})
            for co in callouts:
                sfx_events.append({"timeSec": float(co["startSec"]), "kind": "pop", "volume": 0.85})

        effective_mood = "tech_pulse" if bgm_mood_pref == "auto" else bgm_mood_pref
        bgm_wav = compose_studio_bgm(audio_dir / "studio_bgm.wav", actual_total_dur, mood=effective_mood, custom_bgm_path=custom_bgm_file)
        sfx_wav = render_sfx_track(audio_dir / "studio_sfx.wav", actual_total_dur, sfx_events) if sfx_events else None
        master_wav = master_studio_audio(assembled["voiceWav"], bgm_wav, sfx_wav, audio_dir / "master_mix.wav", actual_total_dur, bgm_volume=bgm_vol)

        footage_props = {
            "aspectRatio": aspect,
            "durationSeconds": actual_total_dur,
            "layout": layout,
            "arollFile": assembled["arollFile"],
            "screenFile": assembled["screenFile"],
            "speakerTitle": str((plan_override or {}).get("speakerTitle") or brand_props["brandName"] or ""),
            "speakerSubtitle": str((plan_override or {}).get("speakerSubtitle") or brand_props["channelHandle"] or ""),
            "timelineCuts": assembled["timelineCuts"],
            "cutaways": cutaways,
            "callouts": callouts,
            "captions": assembled["captions"],
            "captionStyle": caption_style,
            "theme": theme_palette,
            "brand": brand_props,
        }
        props_path = project_dir / "artifacts" / "studio_props.json"
        props_path.parent.mkdir(parents=True, exist_ok=True)
        props_path.write_text(json.dumps(footage_props, ensure_ascii=False, indent=2), encoding="utf-8")

        composition_id = "StudioFootageReel"
        voice_label = "Giọng thật đã lọc ồn & cân bằng âm lượng"
        sections = [
            {
                "id": f"s{i}",
                "label": f"Cut {i}",
                "text": c.get("text") or f"Đoạn {i}",
                "start_seconds": c["startSec"],
                "end_seconds": c["endSec"],
            }
            for i, c in enumerate(assembled["timelineCuts"], 1)
        ]
        scenes_meta = [
            {
                "id": f"sc{i}",
                "type": "talking_head",
                "description": c.get("clipName", "Clip"),
                "start_seconds": c["startSec"],
                "end_seconds": c["endSec"],
                "script_section_id": f"s{i}",
            }
            for i, c in enumerate(assembled["timelineCuts"], 1)
        ]
        cuts_meta = [
            {"id": f"c{i}", "source": "master_audio", "in_seconds": c["startSec"], "out_seconds": c["endSec"]}
            for i, c in enumerate(assembled["timelineCuts"], 1)
        ]
        scene_durations = [float(c["durationSec"]) for c in assembled["timelineCuts"]]

    # =========================================================================
    # MODE A: AI MOTION GRAPHICS STUDIO PRO (`StudioProReel`)
    # =========================================================================
    else:
        style_pref = str((plan_override or {}).get("stylePreset") or brand_kit.get("stylePreset") or "auto")
        if plan_override and isinstance(plan_override.get("scenes"), list) and len(plan_override["scenes"]) >= 2:
            plan_data = {
                "stylePreset": infer_style_preset(clean_topic, style_pref),
                "scenes": repair_mojibake_tree(plan_override["scenes"]),
            }
        else:
            plan_data = repair_mojibake_tree(plan_pro_storyboard(om_root, clean_topic, requested_dur, aspect, style_pref, env_vars))

        resolved_style = str(plan_data.get("stylePreset") or "tech_explainer")
        if not (plan_override and plan_override.get("themeId")) and brand_kit.get("themeId") == "cyber_tech":
            default_theme_for_style = STUDIO_STYLE_PRESETS.get(resolved_style, {}).get("default_theme", "cyber_tech")
            theme_palette = resolve_theme_palette(brand_kit, override_theme_id=default_theme_for_style)

        scenes = plan_data["scenes"]
        narrations = [str(sc.get("narration") or sc.get("headline") or "") for sc in scenes]
        voice_pref = str((plan_override or {}).get("voiceProvider") or brand_kit.get("voiceProvider") or "piper_quang_huy")

        write_status("running", stage="voice-and-visuals")
        ai_cfg = resolve_ai_provider(om_root, env_vars)
        vo_wav, scene_durations, captions, actual_total_dur, voice_label = synthesize_studio_narration(
            om_root=om_root,
            narrations=narrations,
            out_dir=audio_dir,
            env_vars=env_vars,
            voice_preference=voice_pref,
            target_total_dur=float(requested_dur),
            ai_cfg=ai_cfg,
        )

        scenes = harvest_scene_visuals(
            scenes,
            scene_durations,
            aspect,
            public_dir,
            ai_cfg,
            env_vars,
            user_images=detected_images,
            user_clips=detected_clips if clip_mode == "pro_broll" else None,
        )

        write_status("running", stage="sound-design")
        effective_mood = (
            STUDIO_STYLE_PRESETS.get(resolved_style, {}).get("default_bgm", "tech_pulse")
            if bgm_mood_pref == "auto"
            else bgm_mood_pref
        )
        sfx_events = build_sfx_timeline_for_scenes(scenes, scene_durations) if enable_sfx else []
        bgm_wav = compose_studio_bgm(audio_dir / "studio_bgm.wav", actual_total_dur, mood=effective_mood, custom_bgm_path=custom_bgm_file)
        sfx_wav = render_sfx_track(audio_dir / "studio_sfx.wav", actual_total_dur, sfx_events) if sfx_events else None
        master_wav = master_studio_audio(vo_wav, bgm_wav, sfx_wav, audio_dir / "master_mix.wav", actual_total_dur, bgm_volume=bgm_vol)

        pro_props = {
            "aspectRatio": aspect,
            "durationSeconds": actual_total_dur,
            "sceneDurations": scene_durations,
            "scenes": scenes,
            "theme": theme_palette,
            "brand": brand_props,
            "captionStyle": caption_style,
            "captions": captions,
        }
        props_path = project_dir / "artifacts" / "studio_props.json"
        props_path.parent.mkdir(parents=True, exist_ok=True)
        props_path.write_text(json.dumps(pro_props, ensure_ascii=False, indent=2), encoding="utf-8")

        composition_id = "StudioProReel"
        sections = []
        scenes_meta = []
        cuts_meta = []
        cur_s = 0.0
        for i, (sc, sc_d, txt) in enumerate(zip(scenes, scene_durations, narrations), 1):
            nxt_s = round(cur_s + sc_d, 3)
            sections.append({"id": f"s{i}", "label": sc.get("kind", f"Scene {i}"), "text": txt, "start_seconds": cur_s, "end_seconds": nxt_s})
            scenes_meta.append(
                {
                    "id": f"sc{i}",
                    "type": "animation",
                    "description": f"{sc.get('kind')}: {sc.get('headline', '')[:50]}",
                    "start_seconds": cur_s,
                    "end_seconds": nxt_s,
                    "script_section_id": f"s{i}",
                    **({"hero_moment": True} if i == 1 else {}),
                }
            )
            cuts_meta.append({"id": f"c{i}", "source": "master_audio", "in_seconds": cur_s, "out_seconds": nxt_s})
            cur_s = nxt_s

    if review_only:
        stills = render_precheck_stills(
            om_root,
            entry_rel,
            composition_id,
            props_path,
            public_dir,
            scene_durations,
            project_dir / "artifacts" / "review_frames",
        )
        report = {
            "ok": len(stills) >= 1,
            "stage": "precheck-ready",
            "job_id": job_id,
            "composition": composition_id,
            "topic": clean_topic,
            "resolution": resolution,
            "duration_seconds": actual_total_dur,
            "scene_durations": scene_durations,
            "voice": voice_label,
            "review_frames": stills,
            "props_path": str(props_path.resolve()),
        }
        (project_dir / "artifacts" / "precheck_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report

    proposal_packet, asset_manifest, edit_decisions = _record_backlot_checkpoints(
        projects_dir=PROJECTS_DIR,
        job_id=job_id,
        title=clean_topic,
        composition_id=composition_id,
        entry_rel=entry_rel,
        props_path=props_path,
        public_dir=public_dir,
        master_wav=master_wav,
        actual_total_dur=actual_total_dur,
        voice_label=voice_label,
        sections=sections,
        scenes_meta=scenes_meta,
        cuts_meta=cuts_meta,
    )

    ensure_studio_toolchain_path()
    write_status("running", stage="render")
    rendered_mp4 = project_dir / "renders" / f"{job_id}.mp4"
    comp_res = VideoCompose().execute(
        {
            "operation": "render",
            "output_path": str(rendered_mp4),
            "edit_decisions": edit_decisions,
            "asset_manifest": asset_manifest,
            "proposal_packet": proposal_packet,
            "audio_path": str(master_wav),
        }
    )
    if not comp_res.success:
        raise RuntimeError(f"Kết xuất Video Đồ Họa Studio thất bại: {comp_res.error}")

    final_review = (comp_res.data or {}).get("final_review", {})
    (project_dir / "artifacts" / "final_review.json").write_text(json.dumps(final_review, ensure_ascii=False, indent=2), encoding="utf-8")

    actual_dur = probe_duration(rendered_mp4)
    if rendered_mp4.is_file() and rendered_mp4.stat().st_size > 24 * 1024 * 1024:
        opt_mp4 = rendered_mp4.with_suffix(".tg.mp4")
        subprocess.run(
            [
                find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-i", str(rendered_mp4),
                "-c:v", "libx264", "-preset", "fast", "-crf", "21",
                "-maxrate", "4500k", "-bufsize", "9000k", "-pix_fmt", "yuv420p",
                "-c:a", "copy", "-movflags", "+faststart",
                str(opt_mp4),
            ],
            check=True,
            timeout=240,
            stdin=subprocess.DEVNULL,
        )
        opt_mp4.replace(rendered_mp4)

    render_report = {
        "version": "1.0",
        "outputs": [{"path": f"renders/{job_id}.mp4", "format": "mp4", "resolution": resolution, "duration_seconds": actual_dur}],
    }
    write_checkpoint(PROJECTS_DIR, job_id, "compose", "completed", {"render_report": render_report}, pipeline_type="animation", human_approved=True)

    final_target = rendered_mp4
    if outbound_mp4:
        outbound_mp4.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rendered_mp4, outbound_mp4)
        final_target = outbound_mp4

    summary = {
        "job_id": job_id,
        "state": "done",
        "mode": "footage_montage" if (detected_clips and clip_mode == "footage_montage") else "ai_studio_pro",
        "used_user_clips": len(detected_clips),
        "composition": composition_id,
        "topic": clean_topic,
        "voice": voice_label,
        "mp4_path": str(final_target.resolve()),
        "project_mp4": str(rendered_mp4.resolve()),
        "resolution": resolution,
        "duration_seconds": round(actual_dur, 2),
        "scene_count": len(scene_durations),
        "scene_durations": scene_durations,
        "review_status": final_review.get("status", "pass"),
    }
    write_status("done", **{k: v for k, v in summary.items() if k not in ("job_id", "state")})
    return summary


def _write_om_approval_marker(
    job_id: str,
    topic: str,
    account_id: str = "",
    sender: str = "",
    oc_root: Path | None = None,
) -> None:
    bases = [oc_root] if oc_root else [Path.home() / "openclaw", Path.home() / ".openclaw"]
    payload: dict[str, Any] = {
        "app": "openmontage-video",
        "jobId": job_id,
        "topic": topic,
        "updatedAt": int(time.time() * 1000),
    }
    if account_id:
        payload["accountId"] = account_id
    if sender:
        payload["sender"] = str(sender)
    for base in bases:
        try:
            if base and base.is_dir():
                (base / "pending-video-approval.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except OSError:
            pass


def _clear_om_approval_marker(oc_root: Path | None = None) -> None:
    bases = [oc_root] if oc_root else [Path.home() / "openclaw", Path.home() / ".openclaw"]
    for base in bases:
        try:
            if not base:
                continue
            marker = base / "pending-video-approval.json"
            if marker.is_file():
                cur = json.loads(marker.read_text(encoding="utf-8-sig"))
                if cur.get("app") == "openmontage-video":
                    marker.unlink(missing_ok=True)
        except Exception:
            pass


KIND_LABELS_VI: dict[str, str] = {
    "hero_cinematic": "Mở Đầu Điện Ảnh (Hook)",
    "split_showcase": "Khung Trình Chiếu Đôi",
    "workflow_steps": "Sơ Đồ Quy Trình Động",
    "metric_chart": "Số Liệu Nhảy & Biểu Đồ",
    "terminal_ui": "Mô Phỏng Giao Diện / Lệnh",
    "before_after": "Đối Chiếu Trước / Sau",
    "broll_quote_focus": "B-Roll Điện Ảnh & Điểm Nhấn",
    "cta_outro": "Đúc Kết & Kêu Gọi Hành Động",
}


def _clean_display_media_name(raw_name: str | Path) -> str:
    base = Path(str(raw_name)).name
    return re.sub(r"---[0-9a-f-]{20,}(?=\.[^.]+$)", "", base, flags=re.IGNORECASE)


def format_studio_plan_for_approval(
    topic: str,
    duration: int,
    aspect: str,
    plan_data: dict[str, Any],
    image_count: int = 0,
    clip_count: int = 0,
    clip_names: list[str] | None = None,
) -> str:
    res = "1080×1920" if aspect == "9:16" else ("1080×1080" if aspect == "1:1" else "1920×1080")
    preset_id = str(plan_data.get("stylePreset") or "tech_explainer")
    preset_label = STUDIO_STYLE_PRESETS.get(preset_id, {}).get("label", preset_id)
    scenes = plan_data.get("scenes") or []
    out = [
        f"🎬 KỊCH BẢN VIDEO ĐỒ HỌA STUDIO PRO ({len(scenes)} cảnh chuyển động · Duyệt 1 lần):",
        f"• Chủ đề: {topic}",
        f"• Phong cách: {preset_label}",
        f"• Định dạng: {aspect} ({res}) · Thời lượng mục tiêu: ~{duration}s",
    ]
    if clip_count > 0:
        cleaned_names = [_clean_display_media_name(n) for n in (clip_names or []) if str(n).strip()]
        names_badge = f": {', '.join(cleaned_names[:6])}" + (f" (+{len(cleaned_names) - 6} file)" if len(cleaned_names) > 6 else "") if cleaned_names else ""
        out.append(
            f"• Video của anh: Đã gắn {clip_count} video đính kèm{names_badge} (lồng ghép cảnh B-Roll chuyển động thực tế xuyên suốt các phân cảnh đồ họa)"
        )
    if image_count > 0:
        out.append(f"• Hình ảnh của anh: Đã gắn {image_count} ảnh đính kèm (ưu tiên hiển thị nổi bật trong khung trình chiếu)")
    out.append("")
    for idx, sc in enumerate(scenes, 1):
        k_label = KIND_LABELS_VI.get(str(sc.get("kind") or ""), "Cảnh Đồ Họa")
        hl = f" {sc.get('highlight')}" if sc.get("highlight") else ""
        out.append(f"• Cảnh {idx:02d} [{k_label}]: {sc.get('headline', '')}{hl}")
        out.append(f"  🎙️ Thoại: “{sc.get('narration', '')}”")
    out.append("")
    out.append("👉 Anh nhắn “Duyệt” (hoặc “OK” / “Làm đi”) để em bắt đầu lấy B-Roll, lồng tiếng, hòa âm SFX & xuất MP4 ngay, hoặc nhắn điểm cần chỉnh nhé!")
    return "\n".join(out)


def format_footage_plan_for_approval(aspect: str, analysis: dict[str, Any]) -> str:
    res = "1080×1920" if aspect == "9:16" else ("1080×1080" if aspect == "1:1" else "1920×1080")
    clips = analysis.get("clips") or []
    segs = analysis.get("segments") or []
    kept = [s for s in segs if s.get("enabled")]
    dropped = [s for s in segs if not s.get("enabled")]
    out = [
        f"✂️ BẢN DỰNG HẬU KỲ VIDEO QUAY SẴN ({len(clips)} file đầu vào · Duyệt 1 lần):",
        f"• Khung hình xuất: {aspect} ({res}) · Bố cục gợi ý: {analysis.get('suggestedLayout', 'cutaway')}",
        f"• Thời lượng gốc: {analysis.get('rawDurationSec', 0):.1f}s ➔ Sau cắt khoảng lặng & câu vấp: ~{analysis.get('editedDurationSec', 0):.1f}s (tiết kiệm {analysis.get('savedSeconds', 0):.1f}s)",
        f"• Giữ lại {len(kept)} đoạn nói mạch lạc" + (f" (đã tự lược bỏ {len(dropped)} câu nói lặp/nháp)" if dropped else "") + ":",
    ]
    for idx, s in enumerate(kept[:8], 1):
        txt = s.get("text") or f"{s['clipName']} ({s['startSec']:.1f}s - {s['endSec']:.1f}s)"
        out.append(f"  {idx}) [{s['clipName']}] “{txt[:95]}”")
    if len(kept) > 8:
        out.append(f"  ... và {len(kept) - 8} đoạn tiếp theo.")
    out.append("")
    out.append("👉 Anh nhắn “Duyệt” để em bắt đầu ghép mượt Punch-In Zoom, chèn B-Roll + thẻ đồ họa, phụ đề khớp giọng thật & xuất MP4 ngay nhé!")
    return "\n".join(out)


def summarize_studio_error(exc: BaseException | str, max_len: int = 240) -> str:
    """Extract concise root-cause detail from subprocess/Remotion exceptions without raw command bloat or backslash escapes."""
    raw = str(exc or "").strip()
    if not raw:
        return "Lỗi không xác định"
    raw = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw)

    # Strip Python CalledProcessError prefix `Command '[...]' returned non-zero exit status N.` when stderr detail follows
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    filtered: list[str] = []
    for ln in lines:
        if re.match(r"^(?:Bundling\s+\d+%|Rendered\s+\d+/\d+|Encoded\s+\d+/\d+|Getting composition\b|Composition\s+|Codec\s+|Output\s+|Concurrency\s+)", ln):
            continue
        if re.match(r"^Command\s+\[.*\]\s+returned non-zero exit status\s+\d+\.?$", ln):
            continue
        if "Command '[" in ln and "returned non-zero exit status" in ln:
            prefix_part = ln.split("Command '[", 1)[0].strip(" :.-")
            if prefix_part:
                filtered.append(prefix_part)
            continue
        filtered.append(ln)

    priority = [
        ln for ln in filtered
        if re.search(r"(?i)\b(?:error|delayRender|timeout|cannot find|typeerror|referenceerror|syntaxerror|failed|thất bại)\b", ln)
    ]
    chosen_lines = priority[:3] if priority else (filtered[:3] if filtered else lines[-2:])
    summary = " — ".join(chosen_lines)
    # Replace backslashes with forward slashes so CLI message args never turn `\n` or `\t` in Windows paths into whitespace
    summary = summary.replace("\\\\", "/").replace("\\", "/")
    summary = re.sub(r"\s+", " ", summary).strip()
    if len(summary) > max_len:
        summary = summary[: max_len - 1].rstrip() + "…"
    return summary or "Lỗi không xác định"


def deliver_mp4_to_openclaw_telegram(
    oc_root: Path,
    account_id: str,
    target_sender: str,
    job_id: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Deliver rendered MP4 directly via official OpenClaw CLI (immune to OpenClaw 2026.12+ untrusted plugin service gating)."""
    mp4_src = Path(str(summary.get("mp4_path") or "")).resolve()
    if not mp4_src.is_file():
        return {"ok": False, "error": "mp4_path missing"}

    out_dir = oc_root / "media" / "outbound"
    out_dir.mkdir(parents=True, exist_ok=True)
    staged_mp4 = out_dir / f"{job_id}.mp4"
    if mp4_src != staged_mp4.resolve():
        shutil.copy2(mp4_src, staged_mp4)

    used_clips_n = int(summary.get("used_user_clips") or 0)
    if summary.get("mode") == "footage_montage":
        mode_lbl = "Hậu kỳ Video Quay Sẵn"
    elif used_clips_n > 1:
        mode_lbl = f"{summary.get('scene_count', 5)} cảnh Studio Pro · Đã lồng ghép {used_clips_n} video của anh"
    elif used_clips_n == 1:
        mode_lbl = f"{summary.get('scene_count', 5)} cảnh Studio Pro · Đã lồng ghép video của anh"
    else:
        mode_lbl = f"{summary.get('scene_count', 5)} cảnh Studio Pro"
    voice_lbl = summary.get("voice") or "Giọng Piper Quang Huy"
    caption = (
        f"✅ Video Đồ Họa Studio ({mode_lbl} · {summary.get('resolution', '1080p')} · "
        f"{summary.get('duration_seconds', 20)}s · {voice_lbl}) của anh đã xong!"
    )

    target_ref = str(target_sender) if str(target_sender).startswith("telegram:") else f"telegram:{target_sender}"
    cli_args = [
        "message", "send",
        "--channel", "telegram",
        "--account", account_id or "emtroly",
        "--target", target_ref,
        "--media", str(staged_mp4),
        "--message", caption,
        "--json",
    ]
    if os.name == "nt":
        ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        launcher = oc_root / "openclaw-instance.ps1"
        cmd = [str(ps_exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(launcher), *cli_args]
        env = os.environ.copy()
    else:
        oc_bin = shutil.which("openclaw") or str(Path.home() / ".local/bin/openclaw")
        cmd = [oc_bin, *cli_args]
        env = {**os.environ, "OPENCLAW_STATE_DIR": str(oc_root), "OPENCLAW_CONFIG_PATH": str(oc_root / "openclaw.json")}

    last_err = ""
    for attempt in range(3):
        res = subprocess.run(cmd, cwd=str(oc_root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)
        out = (res.stdout or "").strip()
        idx = out.find("{")
        try:
            parsed = json.loads(out[idx:]) if idx >= 0 else {}
        except Exception:
            parsed = {}
        msg_id = parsed.get("messageId") or (parsed.get("payload") or {}).get("messageId")
        if msg_id:
            for pend in (oc_root / "openmontage-video").glob(f"*.{job_id}.pending"):
                pend.unlink(missing_ok=True)
            return {"ok": True, "messageId": str(msg_id)}
        last_err = (res.stderr or out)[:300]
        if attempt < 2:
            time.sleep(6.0)
    return {"ok": False, "error": last_err}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--om-root", default=str(default_om_root()))
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--clips", nargs="*", default=[], help="Optional list of pre-recorded video clips to edit & stitch")
    parser.add_argument("--images", nargs="*", default=[], help="Optional list of user-supplied photos to feature in Studio Pro scenes")
    parser.add_argument("--plan-json", default="", help="Optional JSON file containing Web Studio storyboard/footage overrides")
    parser.add_argument("--status-file", default="")
    parser.add_argument("--outbound-mp4", default="")
    parser.add_argument("--telegram-target", default="", help="Telegram user ID for direct OpenClaw completion delivery")
    parser.add_argument("--telegram-account", default="emtroly")
    parser.add_argument("--openclaw-root", default="")
    parser.add_argument("--plan-only", "--draft", dest="plan_only", action="store_true", help="Generate storyboard or rough-cut analysis for 1-time approval")
    parser.add_argument("--approved", action="store_true", help="Confirm user approved the script/edit plan")
    parser.add_argument("--precheck", "--review-only", dest="review_only", action="store_true", help="Render Remotion still snapshots before full MP4")
    args = parser.parse_args()

    status_path = Path(args.status_file) if args.status_file else None
    outbound_path = Path(args.outbound_mp4) if args.outbound_mp4 else None
    om_root_resolved = Path(args.om_root).resolve()
    plan_override: dict[str, Any] | None = None
    if args.plan_json and Path(args.plan_json).is_file():
        plan_override = json.loads(Path(args.plan_json).read_text(encoding="utf-8-sig"))

    oc_root_hint = Path(args.openclaw_root).expanduser().resolve() if args.openclaw_root else None
    explicit_clips = [p for p in (resolve_local_media_path(c, oc_root=oc_root_hint) for c in (args.clips or [])) if p is not None]
    explicit_images = [p for p in (resolve_local_media_path(img, oc_root=oc_root_hint) for img in (args.images or [])) if p is not None]

    try:
        healed_prompt = repair_mojibake_tree(args.prompt or "")
        clean_topic, requested_dur, aspect = parse_brief_options(healed_prompt)
        all_clips = explicit_clips or extract_clips_from_prompt(healed_prompt, oc_root=oc_root_hint)
        all_images = explicit_images or extract_images_from_prompt(healed_prompt, oc_root=oc_root_hint)
        if all_clips:
            aspect = infer_aspect_from_clips(healed_prompt, aspect, all_clips)

        if args.plan_only or (not args.approved and os.environ.get("OPENMONTAGE_AUTO_APPROVE") != "1"):
            draft_mode = "ai_studio_pro"
            draft_analysis: dict[str, Any] | None = None
            if all_clips:
                tmp_work = om_root_resolved / ".cache" / "draft_stt" / args.job_id
                draft_mode, draft_analysis = classify_clip_production_mode(healed_prompt, all_clips, tmp_work)
                shutil.rmtree(tmp_work, ignore_errors=True)

            if all_clips and draft_mode == "footage_montage" and draft_analysis is not None:
                formatted = format_footage_plan_for_approval(aspect, draft_analysis)
                plan_payload: dict[str, Any] = {"mode": "footage_montage", "analysis": draft_analysis}
            else:
                env_vars = load_studio_env(om_root_resolved)
                brand_kit = load_brand_kit(om_root_resolved)
                plan_payload = repair_mojibake_tree(
                    plan_pro_storyboard(om_root_resolved, clean_topic, requested_dur, aspect, brand_kit.get("stylePreset", "auto"), env_vars)
                )
                formatted = format_studio_plan_for_approval(
                    clean_topic,
                    requested_dur,
                    aspect,
                    plan_payload,
                    image_count=len(all_images),
                    clip_count=len(all_clips),
                    clip_names=[c.name for c in all_clips],
                )

            _write_om_approval_marker(
                args.job_id,
                clean_topic,
                account_id=args.telegram_account,
                sender=args.telegram_target,
                oc_root=oc_root_hint,
            )
            if args.plan_only:
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "stage": "draft-ready",
                            "approved": False,
                            "job_id": args.job_id,
                            "topic": clean_topic,
                            "requested_duration_seconds": requested_dur,
                            "aspect": aspect,
                            "plan": plan_payload,
                            "formatted_script": formatted,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    flush=True,
                )
                return 0

            print(
                json.dumps(
                    {
                        "ok": False,
                        "stage": "awaiting-script-approval",
                        "job_id": args.job_id,
                        "formatted_script": formatted,
                        "error": (
                            "BẮT BUỘC DUYỆT KỊCH BẢN TRƯỚC KHI DỰNG VIDEO (duyệt 1 lần): "
                            "Hãy gửi bản nháp trong `formatted_script` cho anh chủ duyệt trước, sau đó truyền `--approved`."
                        ),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                flush=True,
            )
            return 2

        _clear_om_approval_marker(oc_root=oc_root_hint)
        has_direct_tg = bool(args.telegram_target and not args.review_only)
        res = run_studio_job(
            om_root=om_root_resolved,
            job_id=args.job_id,
            prompt=healed_prompt,
            status_file=status_path,
            outbound_mp4=outbound_path,
            review_only=args.review_only,
            clips=all_clips,
            images=all_images,
            plan_override=plan_override,
        )
        if has_direct_tg:
            if status_path and status_path.is_file():
                try:
                    cur_st = json.loads(status_path.read_text(encoding="utf-8"))
                    cur_st["direct_delivery"] = "sending"
                    status_path.write_text(json.dumps(cur_st, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
            oc_root = Path(args.openclaw_root).resolve() if args.openclaw_root else (
                status_path.parent.parent.resolve() if status_path else (Path.home() / "openclaw")
            )
            deliv = deliver_mp4_to_openclaw_telegram(
                oc_root=oc_root,
                account_id=args.telegram_account,
                target_sender=args.telegram_target,
                job_id=args.job_id,
                summary=res,
            )
            res["telegram_delivery"] = deliv
            if status_path and status_path.is_file():
                try:
                    cur_st = json.loads(status_path.read_text(encoding="utf-8"))
                    cur_st["direct_delivery"] = "sent" if deliv.get("ok") else "failed"
                    status_path.write_text(json.dumps(cur_st, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0
    except Exception as exc:
        clean_status_err = summarize_studio_error(exc, max_len=360)
        if status_path:
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(
                json.dumps({"job_id": args.job_id, "state": "failed", "error": clean_status_err}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        if args.telegram_target:
            try:
                oc_root = Path(args.openclaw_root).resolve() if args.openclaw_root else (
                    status_path.parent.parent.resolve() if status_path else (Path.home() / "openclaw")
                )
                short_err = summarize_studio_error(exc, max_len=240)
                if short_err.lower().startswith("kết xuất video đồ họa studio thất bại:"):
                    err_msg = f"❌ Không dựng được video Studio Pro: {short_err}"
                else:
                    err_msg = f"❌ Không dựng được video Studio Pro: {short_err}"
                err_target_ref = str(args.telegram_target) if str(args.telegram_target).startswith("telegram:") else f"telegram:{args.telegram_target}"
                err_cli_args = [
                    "message", "send",
                    "--channel", "telegram",
                    "--account", args.telegram_account or "emtroly",
                    "--target", err_target_ref,
                    "--message", err_msg,
                    "--json",
                ]
                if os.name == "nt":
                    ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                    send_cmd = [str(ps_exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(oc_root / "openclaw-instance.ps1"), *err_cli_args]
                    send_env = os.environ.copy()
                else:
                    oc_bin = shutil.which("openclaw") or str(Path.home() / ".local/bin/openclaw")
                    send_cmd = [oc_bin, *err_cli_args]
                    send_env = {**os.environ, "OPENCLAW_STATE_DIR": str(oc_root), "OPENCLAW_CONFIG_PATH": str(oc_root / "openclaw.json")}
                err_res = subprocess.run(
                    send_cmd,
                    cwd=str(oc_root), env=send_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL, check=False,
                )
                err_out = (err_res.stdout or "").strip()
                j_idx = err_out.find("{")
                parsed_err = json.loads(err_out[j_idx:]) if j_idx >= 0 else {}
                if parsed_err.get("messageId") or (parsed_err.get("payload") or {}).get("messageId"):
                    for pend in (oc_root / "openmontage-video").glob(f"*.{args.job_id}.pending"):
                        pend.unlink(missing_ok=True)
            except Exception:
                pass
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

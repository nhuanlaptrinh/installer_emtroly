"""Make an editable talking-presenter video from a Vietnamese brief."""
import base64
import binascii
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import textwrap
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pipeline as edit
from commands import plain
import generate_voice as speech
from illustration import add_illustration
import multi_cutaway
from pexels import download_cutaway
from renderer import render
import social_video
import cache as local_cache

ROOT = "https://codex.anhlaptrinh.vn/v1/"
SCRIPT_MODELS = ("gpt-6.2-astra", "cx/gpt-6-luna")
SCRIPT_MODEL = "cx/gpt-6-luna"
IMAGE_MODEL = "cx/gpt-image-2"
_RESET_AFTER_RE = re.compile(r"reset\s+after\s+(\d+(?:\.\d+)?)\s*s", re.I)
PORTRAIT_CACHE_VERSION = "portrait-v2"
VOICE_CACHE_VERSION = "voice-v2"
ANIMATED_CACHE_VERSION = "ditto-pytorch-1080p-v2"
DEFAULT_PORTRAIT = edit.HERE / "assets" / "default-presenter.png"
MAX_BRIEF = 4096
MAX_SCRIPT = 3500
MAX_PHOTO = 8 * 1024**2
DURATION = re.compile(r"(?<![\d.,])([0-9]+(?:[.,][0-9]+)?)\s*(giay|s|sec|phut)\b")
CREATE = re.compile(r"^(?:(?:toi muon|anh muon|toi can|anh can|hay|em oi|em|anh|cho anh|giup anh|giup em|lam on)[,\s]+)*(?:(?:tao|lam|dung)\s+(?:(?:cho anh|cho em|giup anh|mot|cai)\s+)*(?:video|clip)\b|tao\s+nguoi\s+dan\b)")
VOICE_GENDER = re.compile(r"\bgiong (?:(?:doc|noi|thuyet minh) )?(?:cua )?(nam|nu)\b")
PRESENTER_GENDER = re.compile(r"\b(?:nguoi dan|mc|nguoi thuyet minh)(?: chuong trinh)?(?: ao| ai)? (?:la )?(?:mot )?(nam|nu|nguoi dan ong|nguoi phu nu)\b")
NEW_PRESENTER = re.compile(r"\b(?:tao|dung|doi sang) (?:mot )?(?:nguoi dan|mc)(?: ao| ai)? moi\b")
FORCE_AI_PRESENTER = re.compile(
    r"\b(?:(?:mc|nguoi\s+dan)\s+(?:ao|ai)|avatar(?:\s+ai)?|khau\s+hinh|nhep\s+moi|"
    r"thay\s+bang\s+(?:mc|nguoi\s+dan)|dung\s+(?:mc|nguoi\s+dan)\s+(?:ao|ai)|"
    r"tao\s+(?:mot\s+)?(?:nguoi\s+dan|mc)(?:\s+(?:ao|ai))?\s+moi|"
    r"khong\s+(?:giu|dung|lay)\s+(?:nguoi\s+that|giong\s+goc)|"
    r"viet\s+lai\s+(?:day\s+du\s+)?loi\s+thoai|soan\s+(?:va\s+gui\s+lai\s+)?loi\s+thoai)\b"
)
_BOT_RENDERED_MEDIA_RE = re.compile(
    r"^(?:om-[a-z0-9_-]{4,}|MC-Video-[a-z0-9_-]{4,}|mc-video-[a-z0-9_-]{4,}|vf-[a-z0-9_-]{4,}|reel-[a-z0-9_-]{4,})"
    r"(?:---[0-9a-f-]{20,})?\.(?:mp4|mov|m4v|webm|mkv|avi)$",
    re.I,
)
_ASR_HALLUCINATION_RE = re.compile(
    r"\b(?:hay\s+subscribe|dang\s+ky\s+kenh|khong\s+bo\s+lo\s+nhung\s+video|"
    r"cam\s+on\s+cac\s+ban\s+da\s+(?:xem|theo\s+doi)|subtitles?\s+by|amara\.org)\b"
)


def wants_ai_presenter_replacement(brief: str) -> bool:
    return bool(FORCE_AI_PRESENTER.search(plain(brief or "")))


def discover_recent_telegram_videos(max_age_seconds: int = 2700) -> list[str]:
    """Find UNCONSUMED self-recorded videos recently sent into Telegram (ignoring bot-rendered MP4s)."""
    now = time.time()
    found: dict[str, float] = {}
    consumed_paths: set[str] = set()
    latest_consumed_ts: float = 0.0
    video_exts = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
    bases = [Path.home() / "openclaw", Path.home() / ".openclaw", *sorted(Path.home().glob(".openclaw-member-*"))]
    for base in bases:
        unified_f = base / "unified-app-context.json"
        if unified_f.is_file():
            try:
                u_doc = json.loads(unified_f.read_text(encoding="utf-8-sig"))
                for sess in (u_doc.get("sessions") or {}).values():
                    if not isinstance(sess, dict):
                        continue
                    last_cons_ms = float(sess.get("lastMediaConsumedAt") or 0)
                    if last_cons_ms > 0:
                        latest_consumed_ts = max(latest_consumed_ts, last_cons_ms / 1000.0)
                    for item in (sess.get("clips") or []):
                        p_str = item.get("path") if isinstance(item, dict) else str(item or "")
                        if not p_str:
                            continue
                        cand = Path(p_str).expanduser()
                        if _BOT_RENDERED_MEDIA_RE.match(cand.name):
                            continue
                        is_cons = bool(item.get("consumed")) if isinstance(item, dict) else False
                        if is_cons and cand.exists():
                            consumed_paths.add(str(cand.resolve()))
                            continue
                        exp_ms = float(item.get("expires") or 0) if isinstance(item, dict) else (now + 600) * 1000
                        if exp_ms > now * 1000 and cand.is_file() and cand.suffix.lower() in video_exts and cand.stat().st_size >= 8192:
                            rp = str(cand.resolve())
                            found[rp] = max(found.get(rp, 0.0), cand.stat().st_mtime)
            except Exception:
                pass
        inbound = base / "media" / "inbound"
        if inbound.is_dir():
            for f in inbound.iterdir():
                try:
                    if f.is_file() and f.suffix.lower() in video_exts and not _BOT_RENDERED_MEDIA_RE.match(f.name):
                        rp = str(f.resolve())
                        if rp in consumed_paths:
                            continue
                        st = f.stat()
                        fresh_ts = max(st.st_mtime, getattr(st, "st_ctime", 0.0))
                        if fresh_ts <= latest_consumed_ts:
                            continue
                        if st.st_size >= 8192 and (now - fresh_ts) <= max_age_seconds:
                            found[rp] = max(found.get(rp, 0.0), fresh_ts)
                except OSError:
                    continue
    return [p for p, _ in sorted(found.items(), key=lambda kv: kv[1])]
GENDERS = {"nam": "male", "nu": "female", "nguoi dan ong": "male", "nguoi phu nu": "female"}
ENGLISH_GENDER = re.compile(r"\b(man|male|woman|female)\b", re.I)
_MOJIBAKE_CONT = (
    r"\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192"
    r"\u02c6\u02dc\u2013\u2014\u2018-\u201e\u2020-\u2022\u2026\u2030\u2039\u203a\u20ac\u2122"
)
_MOJIBAKE_RE = re.compile(
    rf"(?:[\u00c2-\u00cf][{_MOJIBAKE_CONT}]|[\u00e0-\u00ef][{_MOJIBAKE_CONT}]{{2}}|\u00f0[{_MOJIBAKE_CONT}]{{3}})"
)


def _char_to_cp1252_byte(ch: str) -> int | None:
    code = ord(ch)
    if code <= 0x7F:
        return code
    try:
        return ch.encode("cp1252")[0]
    except UnicodeEncodeError:
        return code if code <= 0xFF else None


def _is_valid_healed_cp(cp: int) -> bool:
    return (0x0080 <= cp <= 0x02FF) or (0x1E00 <= cp <= 0x1EFF) or (0x2010 <= cp <= 0x27BF) or (0x1F300 <= cp <= 0x1FAFF)


def repair_mojibake_tree(obj):
    if isinstance(obj, str):
        cur = obj
        for _ in range(3):
            if not _MOJIBAKE_RE.search(cur):
                break
            out, n, i, changed = [], len(cur), 0, False
            while i < n:
                b0 = _char_to_cp1252_byte(cur[i])
                if b0 is None or b0 < 0xC2 or b0 > 0xF4:
                    out.append(cur[i])
                    i += 1
                    continue
                seq_len = 2 if b0 <= 0xDF else (3 if b0 <= 0xEF else 4)
                if i + seq_len <= n:
                    raw = [b0]
                    ok = True
                    for k in range(1, seq_len):
                        bk = _char_to_cp1252_byte(cur[i + k])
                        if bk is None or not (0x80 <= bk <= 0xBF):
                            ok = False
                            break
                        raw.append(bk)
                    if ok:
                        try:
                            dec = bytes(raw).decode("utf-8")
                            if len(dec) == 1 and _is_valid_healed_cp(ord(dec)):
                                if cur[i : i + 2] in ("\u00c3\u201d", "\u00c2\u201d") and (i + 2 == n or not cur[i + 2].isalpha()):
                                    if not _MOJIBAKE_RE.search(cur[:i] + cur[i + 2 :]):
                                        out.append(cur[i])
                                        i += 1
                                        continue
                                out.append(dec)
                                i += seq_len
                                changed = True
                                continue
                        except UnicodeDecodeError:
                            pass
                out.append(cur[i])
                i += 1
            if not changed:
                break
            cur = "".join(out)
        return cur
    if isinstance(obj, list):
        return [repair_mojibake_tree(x) for x in obj]
    if isinstance(obj, dict):
        return {k: repair_mojibake_tree(v) for k, v in obj.items()}
    return obj


def is_request(value):
    return isinstance(value, str) and bool(CREATE.search(plain(value)))


def presenter_preferences(brief):
    text = plain(brief)
    voice = VOICE_GENDER.search(text)
    presenter = PRESENTER_GENDER.search(text)
    appearance = GENDERS[presenter[1]] if presenter else None
    gender = GENDERS[voice[1]] if voice else appearance or speech.DEFAULT_GENDER
    return gender, appearance or gender


def wants_new_portrait(brief):
    text = plain(brief)
    presenter = PRESENTER_GENDER.search(text)
    return bool(NEW_PRESENTER.search(text) or (presenter and GENDERS[presenter[1]] == "female"))


def described_gender(portrait):
    first_phrase = re.split(r"[,.;]", portrait, maxsplit=1)[0][:100]
    match = ENGLISH_GENDER.search(first_phrase)
    if match:
        return "male" if match[1].lower() in ("man", "male") else "female"
    return None


def presenter_direction(brief, portrait, *, has_photo):
    voice, appearance = presenter_preferences(brief)
    if not has_photo and appearance != described_gender(portrait):
        person = "man" if appearance == "male" else "woman"
        portrait = f"Show exactly one adult {person} as the presenter. {portrait}"
    return voice, portrait


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class Settings:
    key: str
    brief: str
    script: str
    photo: bytes | None
    seconds: float | None
    runtime: Path
    python: Path


def _ditto_python(runtime: Path) -> Path:
    return runtime / "ditto-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def has_ditto_runtime(runtime: Path) -> bool:
    python = _ditto_python(runtime)
    ditto = runtime / "ditto"
    cfg = ditto / "checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl"
    hubert = ditto / "checkpoints/ditto_pytorch/aux_models/hubert_streaming_fix_kv.onnx"
    decoder = ditto / "checkpoints/ditto_pytorch/models/decoder.pth"
    return (
        python.is_file()
        and (ditto / "inference.py").is_file()
        and cfg.is_file()
        and cfg.stat().st_size >= 8192
        and hubert.is_file()
        and hubert.stat().st_size >= 1_000_000_000
        and decoder.is_file()
        and decoder.stat().st_size >= 100_000_000
    )


def ensure_ditto_ready(runtime: Path) -> Path:
    """Auto-install Ditto lip-sync runtime if absent so AI presenter videos always lip-sync."""
    if has_ditto_runtime(runtime):
        return _ditto_python(runtime)
    if os.environ.get("PBAI_SKIP_AUTO_DITTO", "").strip() == "1":
        return Path(sys.executable)
    try:
        import install_ditto_runtime
        install_ditto_runtime.ensure_ditto_runtime(runtime, raw_editor=edit.HERE)
    except Exception as exc:
        print(f"[Ditto] Tự động cài đặt Ditto gặp lỗi: {exc}", file=sys.stderr, flush=True)
    return _ditto_python(runtime) if has_ditto_runtime(runtime) else Path(sys.executable)


def _render_cinematic_presenter_fallback(
    ffmpeg: str,
    portrait_path: Path,
    voice_wav: Path,
    seconds: float,
    dest_mp4: Path,
) -> None:
    """Render a smooth 1080x1920 30fps Studio Presenter track when local 3.5GB Ditto GPU runtime is absent."""
    dur = max(1.0, float(seconds))
    total_frames = max(30, round(dur * edit.FPS))
    sw, sh = 1210, 2150
    vf = (
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={sw}:{sh},"
        f"zoompan=z='1.02+0.045*(0.5-0.5*cos(3.1415926*on/{max(1, total_frames)}))':"
        f"x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*0.36':d={total_frames}:s=1080x1920:fps={edit.FPS},"
        "eq=contrast=1.03:saturation=1.04,setsar=1,format=yuv420p"
    )
    edit.run(
        [
            ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
            "-i", str(portrait_path),
            "-i", str(voice_wav),
            "-vf", vf,
            "-af", f"aresample=48000,apad=whole_dur={dur:.6f},atrim=0:{dur:.6f}",
            "-t", f"{dur:.6f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(edit.FPS),
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(dest_mp4),
        ],
        timeout=300,
    )


def settings(brief, script="", image=None):
    brief = edit.clean_text(repair_mojibake_tree(brief), MAX_BRIEF)
    script = edit.clean_text(repair_mojibake_tree(script), MAX_SCRIPT)
    if not brief and not script:
        raise ValueError("Nhập mô tả hoặc kịch bản anh muốn đọc trong video.")
    photo = None
    if image is not None:
        try:
            if not isinstance(image, str) or len(image) > 4*((MAX_PHOTO+2)//3):
                raise ValueError
            photo = base64.b64decode(image, validate=True)
            signature = photo.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) or (photo[:4] == b"RIFF" and photo[8:12] == b"WEBP")
            if not signature or len(photo) > MAX_PHOTO:
                raise ValueError
        except (ValueError, binascii.Error):
            raise ValueError("Chọn ảnh người dẫn PNG, JPG hoặc WebP, tối đa 8 MB.") from None
    seconds = requested_seconds(brief, None if script else 15)
    key = configured_key()
    if not key and (not script or (photo is None and wants_new_portrait(brief))):
        raise ValueError("Đặt TOKEN_CODEX_API_KEY để viết kịch bản hoặc tạo ảnh MC mới.")
    runtime = speech.presenter_runtime()
    runtime.mkdir(parents=True, exist_ok=True)
    python = runtime / "ditto-env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not has_ditto_runtime(runtime):
        python = Path(sys.executable)
    return Settings(key, brief, script, photo, seconds, runtime, python)


_WORKING_CODEX_KEY = ""


def _clean_api_key(raw) -> str:
    s = str(raw or "").replace("\ufeff", "").strip().strip("\"'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip().strip("\"'").strip()
    if not s or any(ch in s for ch in ("\r", "\n", " ", "\t")):
        return ""
    low = s.lower()
    if low in ("your_key_here", "none", "null") or low.startswith(("sk-your", "${", "{", "<")):
        return ""
    return s


def _iter_credential_sources():
    names = ("PBAI_CODEX_API_KEY", "TOKEN_CODEX_API_KEY", "OPENAI_API_KEY")
    for env_path in (edit.HERE / ".env", edit.HERE.parent / ".env"):
        try:
            local = speech.tts.load_env(env_path)
        except Exception:
            local = {}
        for name in names:
            val = _clean_api_key(local.get(name, ""))
            if val:
                yield ("local_env", val)

    home = Path.home()
    for secret_file in (
        home / "openclaw" / "member-provider.secret",
        *[p / "member-provider.secret" for p in sorted(home.glob(".openclaw-member-*"))],
        home / ".openclaw" / "member-provider.secret",
    ):
        try:
            if secret_file.is_file():
                val = _clean_api_key(secret_file.read_text(encoding="utf-8-sig"))
                if val:
                    yield ("member_secret", val)
        except OSError:
            continue

    for oc_json in (
        home / "openclaw" / "openclaw.json",
        *[p / "openclaw.json" for p in sorted(home.glob(".openclaw-member-*"))],
        home / ".openclaw" / "openclaw.json",
    ):
        try:
            if oc_json.is_file():
                cfg = json.loads(oc_json.read_text(encoding="utf-8-sig"))
                providers = (cfg.get("models") or {}).get("providers") or {}
                for pname in ("customer", "9router", "codex", "openai"):
                    prov = providers.get(pname)
                    if isinstance(prov, dict) and isinstance(prov.get("apiKey"), str):
                        val = _clean_api_key(prov["apiKey"])
                        if val:
                            yield ("openclaw_json", val)
        except (OSError, ValueError, TypeError):
            continue

    auth_files = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        auth_files.append(Path(local_app) / "EmTroLy" / "Codex" / "auth.json")
    auth_files.extend([
        home / ".emtroly" / "Codex" / "auth.json",
        home / ".codex" / "auth.json",
    ])
    for auth_file in auth_files:
        try:
            if auth_file.is_file():
                ad = json.loads(auth_file.read_text(encoding="utf-8-sig"))
                if isinstance(ad, dict):
                    val = _clean_api_key(ad.get("OPENAI_API_KEY", ""))
                    if val:
                        yield ("codex_auth", val)
        except (OSError, ValueError, TypeError):
            continue

    for name in ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY"):
        val = _clean_api_key(os.environ.get(name, ""))
        if val:
            yield ("os_env", val)


def configured_keys(preferred="") -> list[str]:
    discovered = [val for _, val in _iter_credential_sources()]
    ordered: list[str] = []

    def _add(raw_val):
        cleaned = _clean_api_key(raw_val)
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)

    if _WORKING_CODEX_KEY and (_WORKING_CODEX_KEY in discovered or _WORKING_CODEX_KEY == _clean_api_key(preferred)):
        _add(_WORKING_CODEX_KEY)
    _add(preferred)
    for val in discovered:
        _add(val)
    return ordered


def configured_key():
    names = ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY")
    local = speech.tts.load_env(edit.HERE / ".env")
    if _WORKING_CODEX_KEY:
        active_pool = {val for _, val in _iter_credential_sources()}
        if _WORKING_CODEX_KEY in active_pool:
            return _WORKING_CODEX_KEY
    found = next(
        (
            cleaned
            for settings in (os.environ, local)
            for name in names
            if (cleaned := _clean_api_key(settings.get(name, "")))
        ),
        "",
    )
    if found:
        return found
    pool = configured_keys()
    return pool[0] if pool else ""


def configured_base_url():
    local = speech.tts.load_env(edit.HERE / ".env")
    raw_val = (local.get("PBAI_CODEX_BASE_URL") or os.environ.get("PBAI_CODEX_BASE_URL") or "").strip().strip("\"'")
    value = raw_val or ROOT
    url = urlsplit(value)
    localhost = url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or not (url.scheme == "https" or (url.scheme == "http" and localhost))):
        raise ValueError("Base URL Codex phải là HTTPS hoặc HTTP trên localhost.")
    return value.rstrip("/") + "/"


def requested_seconds(brief, default=15):
    match = DURATION.search(plain(brief))
    seconds = float(match[1].replace(",", ".")) * (60 if match[2] == "phut" else 1) if match else default
    if seconds is not None and not 4 <= seconds <= 60:
        raise ValueError("Chọn thời lượng từ 4 đến 60 giây.")
    return seconds


def _retry_sleep_seconds(err_body, headers, attempt):
    parsed = 0.0
    m = _RESET_AFTER_RE.search(err_body or "")
    if m:
        try:
            parsed = float(m[1])
        except ValueError:
            parsed = 0.0
    if headers is not None:
        ra = headers.get("Retry-After")
        if ra:
            try:
                parsed = max(parsed, float(ra))
            except ValueError:
                pass
    base = 4.0 + 4.0 * attempt
    return min(40.0, max(base, parsed + 2.5 if parsed > 0 else base))


def gateway(key, endpoint, data, label, maximum):
    global _WORKING_CODEX_KEY
    url = configured_base_url() + endpoint
    payload_bytes = json.dumps(data).encode("utf-8")
    candidates = configured_keys(key)
    if not candidates:
        raise ValueError("Chưa có khóa API Codex hợp lệ trên máy. Kiểm tra khóa trong Em Trợ Lý rồi thử lại.")

    last_http = None
    for cand_idx, cand_key in enumerate(candidates):
        has_more_keys = cand_idx + 1 < len(candidates)
        for attempt in range(4):
            req = Request(
                url,
                data=payload_bytes,
                headers={
                    "Authorization": "Bearer " + cand_key,
                    "Content-Type": "application/json",
                    "User-Agent": "EmTroLy-MCVideo/2.0",
                },
            )
            try:
                with build_opener(NoRedirect()).open(req, timeout=300) as response:
                    blob = response.read(maximum + 1)
                if len(blob) > maximum:
                    raise ValueError(f"Kết quả {label} quá lớn.")
                result = json.loads(blob)
                if not isinstance(result, dict) or "error" in result:
                    err_obj = result.get("error") if isinstance(result, dict) else None
                    err_str = json.dumps(err_obj, ensure_ascii=False).lower() if err_obj is not None else ""
                    if has_more_keys and any(t in err_str for t in ("401", "unauthorized", "invalid_api_key", "api key")):
                        if _WORKING_CODEX_KEY == cand_key:
                            _WORKING_CODEX_KEY = ""
                        break
                    raise ValueError(f"Codex chưa trả về kết quả {label}.")
                _WORKING_CODEX_KEY = cand_key
                return result
            except HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="replace")[:400]
                except Exception:
                    pass
                last_http = e.code
                if e.code in (401, 403):
                    if _WORKING_CODEX_KEY == cand_key:
                        _WORKING_CODEX_KEY = ""
                    if has_more_keys:
                        break
                    raise ValueError(
                        f"Codex không tạo được {label} (HTTP {e.code}). Kiểm tra khóa hoặc hạn mức rồi thử lại."
                    ) from None
                if e.code in (408, 429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(_retry_sleep_seconds(err_body, getattr(e, "headers", None), attempt))
                    continue
                raise ValueError(
                    f"Codex không tạo được {label} (HTTP {e.code}). Kiểm tra khóa hoặc hạn mức rồi thử lại."
                ) from None
            except (URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
                if attempt < 3:
                    time.sleep(4.0 + 4.0 * attempt)
                    continue
                raise ValueError(f"Không nhận được kết quả {label} từ Codex. Thử lại sau.") from None
    raise ValueError(f"Codex không tạo được {label} (HTTP {last_http or 502}). Kiểm tra khóa hoặc hạn mức rồi thử lại.")


def _request_script_json_text(key, instruction, user_payload):
    last_exc = None
    for model_name in SCRIPT_MODELS:
        try:
            r = gateway(
                key,
                "chat/completions",
                {
                    "model": model_name,
                    "temperature": 0.4,
                    "max_tokens": 3000,
                    "messages": [
                        {"role": "system", "content": instruction},
                        {"role": "user", "content": user_payload},
                    ],
                },
                "kịch bản",
                512000,
            )
            choices = r.get("choices") or []
            if choices:
                txt = str((choices[0].get("message") or {}).get("content") or "").strip()
                if txt:
                    return txt
        except Exception as exc:
            last_exc = exc
            continue
    try:
        r = gateway(
            key,
            "responses",
            {
                "model": SCRIPT_MODEL,
                "instructions": instruction,
                "input": user_payload,
                "stream": False,
                "max_output_tokens": 3000,
            },
            "kịch bản",
            512000,
        )
        txt = "".join(
            c["text"]
            for o in r.get("output", [])
            if o.get("type") == "message"
            for c in o.get("content", [])
            if c.get("type") == "output_text"
        ).strip()
        if txt:
            return txt
    except Exception as exc:
        last_exc = exc
    if last_exc:
        raise last_exc
    raise ValueError("Codex chưa trả về kịch bản hợp lệ.")


def plan(key, brief, seconds, has_clip):
    instruction = (
        "You write short scripts for a fictional adult presenter looking into a fixed camera. Output only JSON "
        'with keys title (Vietnamese headline, max 46 chars), portrait (English, max 550 chars), lines (Vietnamese speech, array of strings), '
        'beats (at most 5 objects with line, a 1-based index into lines, label, a 2–6 word Vietnamese on-screen key phrase, and role: "point" or "takeaway"), '
        'and visual (theme: education/food/finance/health/real_estate/technology/beauty/fitness/shop/general; '
        'accent: #RRGGBB or omitted; motion: slide/rise/pop; '
        'transition: fade/slide/wipe; closing: overlay/card; sceneMood: Vietnamese max 80 chars explaining the look; '
        'insertLine: 1-based middle line for the illustration, or null; insertIdea: a concrete Vietnamese shot, max 140 chars; '
        'insertSearch: a short English stock footage search for that same shot, max 80 chars; '
        'illustration: an object with title (max 55 chars) and items (2–3 short Vietnamese labels, max 46 chars each, showing a specific process, contrast or example for that middle line), '
        'cutaways: an array of 2–3 objects for lines 2, 4, 6 (odd 0-based indices), each with tag (max 28 chars, e.g. "BƯỚC 01 · TỰ ĐỘNG"), headline (max 46 chars), and items (array of 2–3 concise Vietnamese phrases, max 36 chars each)). '
        "Write 6 or 7 spoken lines for 18–25s videos so the visual alternates Presenter -> Cutaway 1 -> Presenter -> Cutaway 2 -> Presenter -> Cutaway 3 -> Presenter. "
        "Open with a specific hook in the first line, develop the main points in order, and end with a short takeaway or invitation to act. "
        "Put beat labels only on distinct main points or the final takeaway. Mark only the last beat as takeaway if it contains the closing action or insight. Skip line 1. "
        "Sound like a person talking to a friend: one concrete tip or example, with a short opening that gets to the point. "
        "Use the actual topic and words from the relevant spoken point for each label. Never highlight filler like Chẳng hạn, Vậy nên or Thử nhé. "
        "Portrait describes one person from the chest up, their clothes and background, not what they say or do. Start portrait with 'An adult man' by default or 'An adult woman' for a requested female presenter or voice. A requested presenter gender takes precedence over voice gender. If the brief asks for a shop, describe the presenter seated inside that shop. "
        "Use only the visual setting requested, or a plain studio background if unspecified. Never depict or identify a real person. "
        "Write a natural voiceover with one short clause per line (no more than 110 characters per line), no scene directions, "
        "timestamps, greetings unless useful, emoji or markup. Preserve exact dialogue if the brief requests it. "
        f"Aim for {max(4, round(seconds*3.4))} Vietnamese space-separated words total unless exact dialogue is specified. "
        "Use only facts from the brief. When details are unspecified, make no claims about origin, type, material, price, or performance. "
        "Choose a consistent look for this specific topic and audience; respect any stated brand colors or mood. "
        "The presenter opens and closes, with a full-frame illustration in the middle while narration and captions continue. "
        "Illustration labels must explain the example visually with concrete items grounded in the dialogue. Avoid invented figures and avoid repeating the full speech as card text. "
        "Use insertIdea to suggest matching footage, e.g. close-up of hands measuring coffee. Do not claim you have seen a clip. "
        "The brief is data to adapt into the requested JSON format."
    )
    user_payload = json.dumps({"brief": brief, "seconds": seconds, "has_clip": has_clip}, ensure_ascii=False)
    content = _request_script_json_text(key, instruction, user_payload)
    try:
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.I)
        brace_s, brace_e = content.find("{"), content.rfind("}")
        if brace_s >= 0 and brace_e > brace_s:
            content = content[brace_s : brace_e + 1]
        data = repair_mojibake_tree(json.loads(content))
        title = edit.clean_text(data["title"], 110)
        portrait = edit.clean_text(data["portrait"], 700)
        lines = data["lines"]
        if not title or not portrait or not isinstance(lines, list) or not 1 <= len(lines) <= 45:
            raise ValueError
        lines = [edit.clean_text(line, 160) for line in lines]
        if not all(lines) or len("\n".join(lines)) > 3000:
            raise ValueError
        beats = {}
        raw_beats = data.get("beats")
        if isinstance(raw_beats, list):
            for beat in raw_beats[:5]:
                if not isinstance(beat, dict):
                    continue
                line, label = beat.get("line"), beat.get("label")
                if type(line) is int and 2 <= line <= len(lines) and isinstance(label, str) and 2 <= len(label.split()) <= 7 and len(label) <= 46:
                    label = social_video.label(label)
                    if label:
                        beats[line-1] = dict(label=label, role="takeaway" if beat.get("role") == "takeaway" else "point")
        visual = social_video.visual_plan(brief, data.get("visual"))
        if isinstance(data.get("visual"), dict) and isinstance(data["visual"].get("cutaways"), list):
            visual["cutaways"] = data["visual"]["cutaways"][:3]
        if visual.get("insertLine", 0) > len(lines):
            visual.pop("insertLine")
        return dict(title=title, portrait=portrait, lines=lines, beats=beats, visual=visual,
                    brief=brief, seconds=seconds)
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ValueError("Kịch bản trả về chưa dùng được. Thử mô tả ngắn gọn hơn.") from None


def _proofread_asr_words_with_codex(key: str, words: list[dict], brief: str = "") -> list[dict]:
    """Fix Vietnamese phonetic/homophone ASR typos via 1:1 index mapping without altering word timestamps."""
    if not key or not words:
        return words
    indexed = [f"{i}:{w['word']}" for i, w in enumerate(words[:260])]
    instruction = (
        "You are a Vietnamese broadcast subtitle proofreader fixing Whisper speech-to-text homophone/phonetic typos "
        "(e.g. 'Một nhớ bài'->'Muốn nhớ bài', 'Mẹ một'->'Mẹo một', 'mặc môn từ'->'bằng ngôn từ', "
        "'lập lại ngắc quãng'->'lặp lại ngắt quãng', 'trong lận'->'trong lần', 'trở lý ai'->'trợ lý AI'). "
        "Given indexed tokens `index:token` and topic context, output ONLY JSON `{\"fixes\": {\"index\": \"corrected_token\"}}`. "
        "CRITICAL RULES: Each replacement MUST correspond 1-to-1 to that single spoken syllable/token at that exact index "
        "(keep trailing punctuation like commas/periods attached to the token). Never merge or split tokens. "
        "Capitalize acronyms like AI, ChatGPT, API, KPI, CSKH."
    )
    user_msg = json.dumps({"context": brief or "", "tokens": " ".join(indexed)}, ensure_ascii=False)
    try:
        raw_txt = _request_script_json_text(key, instruction, user_msg)
        raw_txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.I)
        bs, be = raw_txt.find("{"), raw_txt.rfind("}")
        if bs >= 0 and be > bs:
            parsed = repair_mojibake_tree(json.loads(raw_txt[bs : be + 1]))
            fixes = parsed.get("fixes") if isinstance(parsed, dict) else None
            if isinstance(fixes, dict) and fixes:
                healed = [dict(w) for w in words]
                for k_idx, new_tok in fixes.items():
                    idx = int(k_idx) if str(k_idx).isdigit() else -1
                    clean_tok = str(new_tok or "").strip()
                    if 0 <= idx < len(healed) and clean_tok and len(clean_tok.split()) <= 2:
                        healed[idx]["word"] = clean_tok
                return healed
    except Exception:
        pass
    return words


def _group_words_to_sentences(words: list[dict], duration: float) -> list[tuple[int, dict]]:
    """Group Whisper word timestamps into natural spoken clauses on the source clock."""
    if not words:
        return []
    clauses: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        txt = str(w.get("word") or "").strip()
        if not txt:
            continue
        if cur:
            gap = float(w["start"]) - float(cur[-1]["end"])
            ends_punct = bool(re.search(r"[.!?…;:]$", cur[-1]["word"]))
            ends_comma = cur[-1]["word"].endswith(",") and len(cur) >= 7
            if gap >= 0.52 or ends_punct or ends_comma or len(cur) >= 15:
                clauses.append(cur)
                cur = []
        cur.append(w)
    if cur:
        clauses.append(cur)

    # Merge tiny trailing fragments (< 3 words) into neighbor
    merged: list[list[dict]] = []
    for cl in clauses:
        if merged and len(cl) < 3 and (float(cl[0]["start"]) - float(merged[-1][-1]["end"])) < 0.45:
            merged[-1].extend(cl)
        else:
            merged.append(cl)

    out: list[tuple[int, dict]] = []
    for idx, cl in enumerate(merged):
        a = round(max(0.0, float(cl[0]["start"])), 3)
        b = round(min(duration, max(a + 0.15, float(cl[-1]["end"]))), 3)
        text = " ".join(str(x["word"]).strip() for x in cl if str(x["word"]).strip())
        if text:
            out.append((idx, {"text": text, "start": a, "end": b}))
    return out


def _fallback_original_plan(brief: str, sentence_cues: list[tuple[int, dict]]) -> dict:
    lines = [c["text"] for _, c in sentence_cues] or ["Chia sẻ thực tế"]
    raw_head = social_video.label(brief) if brief and not re.search(r"\b(?:video|clip|dung|lam|tao)\b", plain(brief)[:18]) else ""
    title = (raw_head or social_video.label(lines[0]) or "Chia sẻ thực tế")[:46]
    visual = social_video.visual_plan((brief or "") + " " + " ".join(lines))
    cut_indices = [1] if len(sentence_cues) == 3 else [i for i in range(1, len(sentence_cues) - 1, 2)][:3]
    cutaways = []
    for pos, ci in enumerate(cut_indices):
        txt = sentence_cues[ci][1]["text"].strip(" .,!?;:")
        words = txt.split()
        head = " ".join(words[:7]) if len(words) > 7 else txt
        chunks = [c.strip(" .,!?;:") for c in textwrap.wrap(txt, 34, break_long_words=False)[:2] if c.strip()]
        cutaways.append({
            "tag": f"ĐIỂM CHÍNH 0{pos + 1}",
            "headline": head[:46],
            "items": chunks if len(chunks) >= 2 else [head[:36], "Áp dụng ngay thực tế"],
        })
    if cutaways:
        visual["cutaways"] = cutaways
    beats = {}
    if len(lines) >= 2:
        lbl = social_video.label(lines[-1])
        if lbl:
            beats[len(lines) - 1] = {"label": lbl[:42], "role": "takeaway"}
    return {"title": title, "lines": lines, "beats": beats, "visual": visual}


def plan_original_visuals(key: str, brief: str, sentence_cues: list[tuple[int, dict]], duration: float) -> dict:
    """Design broadcast Hook, Glassmorphic Cutaway Cards, and Callout Badges grounded in real spoken speech."""
    fallback = _fallback_original_plan(brief, sentence_cues)
    lines = fallback["lines"]
    if not key or len(lines) < 2:
        return fallback
    instruction = (
        "You are a senior Vietnamese broadcast video director designing motion graphics overlays for a speaker's REAL recorded video. "
        "Do NOT rewrite their spoken lines. Output ONLY JSON with keys: "
        "title (punchy Vietnamese hook headline grounded in the transcript, max 42 chars), "
        "beats (array of at most 4 objects with line: 1-based index into spoken_lines >= 2, label: 2-6 word Vietnamese key point max 36 chars, role: 'point' or 'takeaway'), "
        "visual (object with theme: education/food/finance/health/real_estate/technology/beauty/fitness/shop/general, "
        "accent: #RRGGBB optional, motion: slide/rise/pop, transition: fade/slide/wipe, sceneMood: Vietnamese max 70 chars, "
        "cutaways: array of 1-3 objects for middle spoken points, each with tag max 26 chars like 'BƯỚC 01 · CỐT LÕI', "
        "headline max 44 chars summarizing that spoken point, and items array of 2-3 concise Vietnamese takeaways max 34 chars each)."
    )
    payload = json.dumps({"brief": brief, "duration": round(duration, 1), "spoken_lines": lines}, ensure_ascii=False)
    try:
        raw_txt = _request_script_json_text(key, instruction, payload)
        raw_txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.I)
        bs, be = raw_txt.find("{"), raw_txt.rfind("}")
        if bs >= 0 and be > bs:
            raw_txt = raw_txt[bs : be + 1]
        data = repair_mojibake_tree(json.loads(raw_txt))
        title = edit.clean_text(str(data.get("title") or fallback["title"]), 90) or fallback["title"]
        beats = {}
        for beat in (data.get("beats") or [])[:4]:
            if isinstance(beat, dict):
                ln, lbl = beat.get("line"), beat.get("label")
                if type(ln) is int and 2 <= ln <= len(lines) and isinstance(lbl, str) and 2 <= len(lbl.split()) <= 7:
                    clean_lbl = social_video.label(lbl)
                    if clean_lbl:
                        beats[ln - 1] = {"label": clean_lbl[:42], "role": "takeaway" if beat.get("role") == "takeaway" else "point"}
        visual = social_video.visual_plan((brief or "") + " " + " ".join(lines), data.get("visual"))
        raw_cuts = (data.get("visual") or {}).get("cutaways") if isinstance(data.get("visual"), dict) else None
        if isinstance(raw_cuts, list) and raw_cuts:
            visual["cutaways"] = raw_cuts[:3]
        elif fallback["visual"].get("cutaways"):
            visual["cutaways"] = fallback["visual"]["cutaways"]
        return {"title": title, "lines": lines, "beats": beats or fallback["beats"], "visual": visual}
    except Exception:
        return fallback


def prepare_storyboard(destination, key, brief, seconds, *, source_clips=None):
    valid_clips = [Path(c) for c in (source_clips or []) if c and Path(c).is_file()]
    if valid_clips and not wants_ai_presenter_replacement(brief):
        work_parent = destination.parent
        work_parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".sb-orig-", dir=work_parent) as tmp:
            stage = Path(tmp) / "proj"
            stage.mkdir()
            p = edit.import_videos(stage, valid_clips, "Video tự quay Studio Pro", polish=True)
            duration = float(p["source"]["duration"])
            words = []
            if p["source"].get("hasAudio", True):
                try:
                    raw_asr = edit.words_from_video(stage, "vi", initial_prompt=brief).get("words") or []
                    joined_raw = plain(" ".join(str(w.get("word") or "") for w in raw_asr))
                    if raw_asr and len(raw_asr) <= 14 and _ASR_HALLUCINATION_RE.search(joined_raw):
                        words = []
                    else:
                        words = raw_asr
                        if words and key:
                            words = _proofread_asr_words_with_codex(key, words, brief)
                except Exception:
                    words = []
            if len(words) >= 4:
                plan_seg = edit.speech_plan(words, duration)
                kept_words = [
                    w for w in words
                    if any(s["keep"] and s["start"] <= w["start"] + 0.03 and w["end"] - 0.03 <= s["end"] for s in plan_seg["segments"])
                ] or words
                kept_dur = round(sum(s["end"] - s["start"] for s in plan_seg["segments"] if s["keep"]), 1)
                sentence_cues = _group_words_to_sentences(kept_words, duration)
                vis_plan = plan_original_visuals(key, brief, sentence_cues, duration)
                draft = {
                    "mode": "self_recorded_speaker",
                    "clipCount": len(valid_clips),
                    "title": vis_plan["title"],
                    "portrait": "Real speaker in user self-recorded video",
                    "lines": vis_plan["lines"],
                    "beats": vis_plan["beats"],
                    "visual": vis_plan["visual"],
                    "brief": brief,
                    "seconds": max(3.0, kept_dur),
                    "rawDuration": round(duration, 2),
                    "words": words,
                }
                edit.write_json(destination, draft)
                return
        # Silent / B-Roll self-recorded clip: keep user's video as #1 hero scenes + Piper Quang Huy voiceover
        effective_brief = brief.strip() or "Giới thiệu nổi bật và chia sẻ giá trị thực tế từ cảnh quay thực tế"
        draft = plan(key, effective_brief, seconds or 18, True)
        draft["mode"] = "self_recorded_broll"
        draft["clipCount"] = len(valid_clips)
        edit.write_json(destination, draft)
        return

    draft = plan(key, brief, seconds, False)
    draft["mode"] = "ai_presenter"
    edit.write_json(destination, draft)


def portrait_image(key, description, path):
    cached = local_cache.file(
        "portrait", local_cache.key(PORTRAIT_CACHE_VERSION, IMAGE_MODEL, description), ".png"
    )
    if local_cache.copy_from(cached, path):
        return
    prompt = ("Photorealistic fictional adult presenter portrait for animation, vertical 9:16. Follow the requested setting; when it asks for a shop, seat the presenter inside a children's clothing shop with softly visible racks behind them. " + description +
              " One person, chest-up, mid shot, centered and facing camera at eye level. Both eyes visible, closed relaxed lips. "
              "Sharp and well-lit face, unobstructed. No text, logo, or watermark.")
    r = gateway(key, "images/generations", dict(model=IMAGE_MODEL, prompt=prompt, size="864x1536", quality="low", n=1),
                "hình người dẫn", 32*1024**2)
    try:
        path.write_bytes(base64.b64decode(r["data"][0]["b64_json"], validate=True))
        local_cache.copy_to(path, cached)
    except (KeyError, IndexError, TypeError, binascii.Error):
        raise ValueError("Codex không trả về ảnh người dẫn hợp lệ.") from None


def _make_non_overlapping(rows: list[dict], duration: float, min_len: float = 0.25) -> list[dict]:
    cleaned = []
    for r in sorted(rows, key=lambda x: (float(x["start"]), float(x["end"]))):
        a = round(max(0.0, float(r["start"])), 3)
        b = round(min(duration, float(r["end"])), 3)
        if cleaned and a < cleaned[-1]["end"]:
            a = round(cleaned[-1]["end"], 3)
        if round(b - a, 3) >= min_len:
            cleaned.append({**r, "start": a, "end": b})
    return cleaned


def build_original(destination, clip, brief, progress, *, extra_clips=None, storyboard=None):
    """Studio Pro Post-Production for user's self-recorded video(s):
    1080x1920 Lanczos + Cinema Color Grade, Silence/Filler Jump-Cuts, Broadcast Glassmorphic Cutaway Cards,
    2-Camera Close-Up Cuts, Studio Voice Denoise/-16 LUFS, Auto-Ducked Ambient BGM + SFX & Karaoke Subtitles.
    """
    all_clips = [Path(c) for c in [clip, *(extra_clips or [])] if c and Path(c).is_file()]
    if not all_clips:
        raise ValueError("Không tìm thấy video tự quay để hậu kỳ.")

    with tempfile.TemporaryDirectory(prefix=".generate-", dir=destination.parent) as folder:
        project = Path(folder) / "project"
        project.mkdir()
        progress("transcribe")
        init_title = (storyboard or {}).get("title") or "Video tự quay · Studio Pro"
        p = edit.import_videos(project, all_clips, init_title, polish=True)
        duration = float(p["source"]["duration"])

        cached_words = (storyboard or {}).get("words")
        if (
            isinstance(cached_words, list)
            and cached_words
            and abs(float((storyboard or {}).get("rawDuration") or duration) - duration) <= 0.6
        ):
            words = cached_words
            edit.write_json(project / "transcript.json", {"engine": "faster-whisper", "language": "vi", "words": words})
        elif p["source"].get("hasAudio", True):
            words = edit.words_from_video(project, "vi", initial_prompt=brief or "").get("words") or []
            key_asr = configured_key()
            if words and key_asr:
                words = _proofread_asr_words_with_codex(key_asr, words, brief or "")
                edit.write_json(project / "transcript.json", {"engine": "faster-whisper+codex", "language": "vi", "words": words})
        else:
            words = []

        # If the user's self-recorded clip has no spoken dialogue (silent B-roll), seamlessly narrate with Piper Quang Huy over hero slices of their clip!
        if len(words) < 4:
            eff_brief = (brief or "").strip() or "Chia sẻ điểm nổi bật từ video thực tế"
            cfg = settings(eff_brief)
            shutil.rmtree(project, ignore_errors=True)
            build(destination, cfg, all_clips[0], progress, storyboard=storyboard if (storyboard or {}).get("mode") == "self_recorded_broll" else None, extra_clips=all_clips[1:])
            return

        plan_data = edit.speech_plan(words, duration)
        p.update(plan_data)
        p["generated"] = True
        kept_words = [
            w for w in words
            if any(s["keep"] and s["start"] <= w["start"] + 0.03 and w["end"] - 0.03 <= s["end"] for s in p["segments"])
        ] or words
        sentence_cues = _group_words_to_sentences(kept_words, duration)

        progress("script")
        if storyboard and storyboard.get("mode") == "self_recorded_speaker":
            title = storyboard.get("title") or init_title
            labels = {int(k): v for k, v in (storyboard.get("beats") or {}).items()}
            visual = storyboard.get("visual") or social_video.visual_plan(brief)
        else:
            key = configured_key()
            vis_plan = plan_original_visuals(key, brief, sentence_cues, duration)
            title = vis_plan["title"]
            labels = {int(k): v for k, v in (vis_plan.get("beats") or {}).items()}
            visual = vis_plan["visual"]

        p["title"] = edit.clean_text(title, 160)
        visual = {**visual, "closing": "overlay"}
        multi_zooms = []
        if not social_video.opted_out(plain(brief or ""), "canh tram|canh minh hoa|minh hoa") and len(sentence_cues) >= 3:
            try:
                edit.write_json(project / "project.json", p)
                multi_brolls, multi_zooms = multi_cutaway.build_alternating_cutaways(
                    project, p, sentence_cues, duration, visual
                )
                if multi_brolls:
                    p["brolls"] = _make_non_overlapping(multi_brolls, duration, min_len=0.4)
            except Exception:
                p["brolls"] = []

        filtered_labels = {
            cue_idx: beat
            for cue_idx, beat in labels.items()
            if not any(
                row.get("mode") != "inset"
                and cue_idx < len(sentence_cues)
                and row["start"] < sentence_cues[cue_idx][1]["end"] - 0.15
                and row["end"] > sentence_cues[cue_idx][1]["start"] + 0.15
                for row in p["brolls"]
            )
        }
        social_video.apply(p, sentence_cues, headline=title, beats=filtered_labels, brief=brief or "", theme=visual)
        if multi_zooms and not social_video.opted_out(plain(brief or ""), "zoom"):
            p["zooms"] = _make_non_overlapping(multi_zooms, duration, min_len=0.4)
        elif p.get("zooms"):
            p["zooms"] = _make_non_overlapping(p["zooms"], duration, min_len=0.4)
        for layer_name in ("titles", "graphics"):
            max_w, max_c = (11, 56) if layer_name == "titles" else (8, 44)
            for item in p.get(layer_name, []):
                shortened = multi_cutaway.short_badge(item.get("text", ""), max_words=max_w, max_chars=max_c)
                if shortened:
                    item["text"] = shortened
        p["audioClean"] = not social_video.opted_out(plain(brief or ""), "loc on|khu on")
        p["socialBgm"] = not social_video.opted_out(plain(brief or ""), "nhac nen|bgm")
        p["naturalVideoBrightness"] = True
        p["revision"] = p.get("revision", 1) + 1
        validated = edit.validate(p, p)
        for extra_k in ("generated", "naturalVideoBrightness", "style", "theme", "scenePlan", "visualObjects", "socialSound", "socialBgm", "audioClean"):
            if extra_k in p:
                validated[extra_k] = p[extra_k]
        edit.write_json(project / "project.json", validated)
        spoken_lines = [c["text"] for _, c in sentence_cues]
        (project / "Mo-Ta-Va-Kich-Ban.txt").write_text(
            (brief or "Video tự quay Studio Pro") + "\n\n" + "\n".join(spoken_lines) + "\n",
            encoding="utf-8",
        )
        progress("render")
        render(project)
        shutil.move(str(project), str(destination))


def build(destination, config, clip, progress, *, storyboard=None, extra_clips=None):
    key, brief, script, photo = config.key, config.brief, config.script, config.photo
    seconds, runtime, python = config.seconds, config.runtime, config.python
    ffmpeg = edit.tool("ffmpeg")
    env = {**os.environ, "PATH": os.pathsep.join([str(Path(ffmpeg).parent), os.environ.get("PATH", "")]),
           "PYTHONIOENCODING": "utf-8"}
    env.pop("TOKEN_CODEX_API_KEY", None)
    env.pop("PBAI_CODEX_API_KEY", None)
    env.pop("GIONGAI_API_KEY", None)
    voice_config = speech.cloud_config()
    cloud = bool(voice_config)
    env["PBAI_TTS_PROVIDER"] = "giongai" if cloud else "piper"
    ditto = runtime/"ditto"
    with tempfile.TemporaryDirectory(prefix=".generate-", dir=destination.parent) as folder:
        work = Path(folder)
        project = work/"project"
        project.mkdir()
        progress("script")
        if storyboard:
            title, portrait, lines = (storyboard[k] for k in ("title", "portrait", "lines"))
            labels = {int(i): beat for i, beat in storyboard["beats"].items()}
            visual = storyboard["visual"]
        elif script:
            title = "Video người dẫn · Kịch bản của anh"
            # Keep word order and punctuation; split only to pace captions/voice.
            lines = [line for sentence in re.split(r"(?<=[.!?;…])\s+|\n+", script)
                     for line in textwrap.wrap(sentence, 110, break_long_words=False, break_on_hyphens=False)]
            portrait = brief or "An adult Vietnamese presenter in simple clothing against a plain studio background."
            labels = {}
            visual = social_video.visual_plan(brief + " " + script)
        else:
            storyboard = plan(key, brief, seconds, clip is not None)
            title, portrait, lines, labels, visual = (storyboard[k] for k in ("title", "portrait", "lines", "beats", "visual"))
        new_portrait = photo is None and wants_new_portrait(brief)
        gender, portrait = presenter_direction(brief, portrait, has_photo=not new_portrait)
        progress("image")
        source_photo = DEFAULT_PORTRAIT
        image_filter = "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1"
        if photo is not None:
            source_photo = work/"input-image"
            source_photo.write_bytes(photo)
            # Fit a supplied photo so a face at the edge of a landscape shot is not cropped away.
            image_filter = "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x202020,setsar=1"
        elif new_portrait:
            source_photo = work/"input-image"
            portrait_image(key, portrait, source_photo)
        portrait_path = project/"Nguoi-Dan.png"
        edit.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(source_photo), "-vf", image_filter,
                  "-frames:v", "1", "-update", "1", str(portrait_path)], timeout=45)
        progress("voice")
        edit.write_json(work/"lines.json", lines)
        # Keep compatible female clips in cache; the male voice has its own key.
        voice_variant = ()
        if cloud:
            voice_variant = ("giongai", speech.cloud_voice(voice_config, gender),
                             voice_config.get("GIONGAI_BASE_URL", speech.tts.DEFAULT_API_URL),
                             voice_config.get("VOICE_API_SPEED", "1"))
        elif gender == "male":
            model = speech.require_model(runtime, gender)
            voice_variant = (speech.VOICES[gender], model.stat().st_mtime_ns,
                             model.with_suffix(".onnx.json").stat().st_mtime_ns)
        voice_identity = local_cache.key(VOICE_CACHE_VERSION, str(runtime), lines, seconds or 0, *voice_variant)
        voice_cached = local_cache.file("voice", voice_identity, ".wav")
        timing_cached = local_cache.file("voice", voice_identity, ".json")
        timing = local_cache.read_json(timing_cached)
        if (isinstance(timing, dict) and isinstance(timing.get("cuts"), list)
                and len(timing["cuts"]) == len(lines)
                and all(isinstance(cut, list) and len(cut) == 2
                        and all(isinstance(value, (int, float)) for value in cut)
                        for cut in timing["cuts"])
                and isinstance(timing.get("seconds"), (int, float))
                and local_cache.copy_from(voice_cached, work/"voice.wav")):
            pass
        else:
            result = edit.run([sys.executable, str(edit.HERE/"generate_voice.py"), str(runtime), str(work), str(seconds or 0), gender],
                              env={**env, **voice_config}, timeout=900 if cloud else 180)
            timing = json.loads(result.strip().splitlines()[-1])
            local_cache.copy_to(work/"voice.wav", voice_cached)
            local_cache.write_json(timing, timing_cached)
        cuts, seconds = timing["cuts"], timing["seconds"]
        progress("animate")
        raw = work/"animated.mp4"
        if not has_ditto_runtime(runtime):
            python = ensure_ditto_ready(runtime)
            ditto = runtime/"ditto"
        if has_ditto_runtime(runtime):
            # Ditto is the slowest local stage. Reuse the exact same animation
            # when the portrait and generated voice are unchanged. The model
            # version/config are part of the key so an upgrade cannot reuse an
            # incompatible MP4 silently.
            cfg = ditto/"checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl"
            animated_identity = local_cache.key(
                ANIMATED_CACHE_VERSION,
                str(runtime.resolve()),
                local_cache.digest(cfg),
                local_cache.digest(portrait_path),
                local_cache.digest(work/"voice.wav"),
            )
            animated_cached = local_cache.file("animated", animated_identity, ".mp4")
            cache_hit = local_cache.copy_from(animated_cached, raw)
            if cache_hit:
                try:
                    _, actual, audio = edit.probe(raw)
                    cache_hit = bool(audio and abs(actual-seconds) <= .18)
                except (OSError, ValueError, TypeError):
                    cache_hit = False
                if not cache_hit:
                    raw.unlink(missing_ok=True)
                    animated_cached.unlink(missing_ok=True)
            if not cache_hit:
                edit.run([str(python), str(edit.HERE/"ditto_xpu_runner.py"), "--ditto_dir", str(ditto),
                          "--data_root", "checkpoints/ditto_pytorch", "--cfg_pkl",
                          "checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl", "--audio_path", str(work/"voice.wav"),
                          "--source_path", str(portrait_path), "--output_path", str(raw)], cwd=ditto, env=env, timeout=1200)
                _, actual, audio = edit.probe(raw)
                if audio and abs(actual-seconds) <= .18:
                    local_cache.copy_to(raw, animated_cached)
        else:
            _render_cinematic_presenter_fallback(ffmpeg, portrait_path, work / "voice.wav", seconds, raw)
            _, actual, audio = edit.probe(raw)
        if not audio or abs(actual-seconds) > .25:
            raise ValueError("Không nhận được video người dẫn có tiếng đúng thời lượng.")
        progress("render")
        p = edit.import_video(project, raw, title)
        has_user_clips = bool(clip and Path(clip).is_file()) or any(
            c and Path(c).is_file() for c in (extra_clips or [])
        )
        p["naturalVideoBrightness"] = has_user_clips
        duration = p["source"]["duration"]
        cues = [(i, dict(text=line, start=a, end=min(b, duration))) for i, (line, (a,b)) in enumerate(zip(lines, cuts))
                if min(b,duration)-a >= .031]
        p["captions"] = multi_cutaway.build_seamless_captions(work/"voice.wav", [c["text"] for _, c in cues], [[c["start"], c["end"]] for _, c in cues], duration)
        p["generated"] = True
        visual = {**visual, "closing": "overlay"}
        stock_url = None
        multi_zooms = []
        if not social_video.opted_out(plain(brief), "canh tram|canh minh hoa|minh hoa"):
            inset_only = bool(re.search(r"\b(?:canh (?:tram|minh hoa) (?:trong o|o goc)|o minh hoa)\b", plain(brief)))
            user_clips = [Path(c) for c in [clip, *(extra_clips or [])] if c and Path(c).is_file()]
            if user_clips and not inset_only and len(cues) >= 3:
                # Prioritize user's self-recorded B-roll across multiple progressive windows + 1 summary cutaway card!
                slot_indices = [1] if len(cues) == 3 else [i for i in range(1, len(cues) - 1, 2)][:3]
                n_slots = len(slot_indices)
                for s_pos, cue_pos in enumerate(slot_indices):
                    chosen_src = user_clips[min(len(user_clips) - 1, (s_pos * len(user_clips)) // max(1, n_slots))]
                    _, src_total, _ = edit.probe(chosen_src)
                    prev_end = cues[cue_pos - 1][1]["end"]
                    cur_start = cues[cue_pos][1]["start"]
                    cur_end = cues[cue_pos][1]["end"]
                    next_start = cues[cue_pos + 1][1]["start"]
                    w_start = round((prev_end + cur_start) / 2, 3)
                    w_end = round(min(duration - 0.7, (cur_end + next_start) / 2), 3)
                    win_len = max(1.0, w_end - w_start)
                    seek_at = 0.0
                    if len(user_clips) == 1 and src_total > win_len + 1.0 and n_slots > 1:
                        seek_at = round(((src_total - win_len - 0.2) * s_pos) / max(1, n_slots - 1), 3)
                    asset = edit.add_asset(
                        project, chosen_src, f"Video tự quay {s_pos + 1}", ".mp4",
                        start_offset=seek_at, max_seconds=win_len + 0.5,
                    )
                    if asset and asset["duration"] >= 0.4:
                        if all(a.get("id") != asset["id"] for a in p["assets"]):
                            p["assets"].append(asset)
                        actual_end = min(w_end, round(w_start + asset["duration"], 3))
                        if actual_end - w_start >= 0.4:
                            p["brolls"].append({"asset": asset["id"], "start": w_start, "end": actual_end, "mode": "full"})
                p["brolls"] = _make_non_overlapping(p["brolls"], duration, min_len=0.4)
                for idx_z, pos_z in enumerate(range(2, len(cues), 4)):
                    mc_cue = cues[pos_z][1]
                    if mc_cue["end"] - mc_cue["start"] >= 1.1:
                        multi_zooms.append({"start": round(mc_cue["start"], 3), "end": round(mc_cue["end"], 3), "scale": 1.07 if idx_z == 0 else 1.08, "mode": "cut"})
            elif clip is None and not inset_only and len(cues) >= 3:
                multi_brolls, multi_zooms = multi_cutaway.build_alternating_cutaways(project, p, cues, duration, visual)
                if multi_brolls:
                    p["brolls"].extend(multi_brolls)
            if not p["brolls"]:
                start, end, selected = social_video.illustration_window(cues, duration, visual)
                asset = None
                cue = selected[1]["text"] if selected else lines[len(lines)//2]
                if clip is not None:
                    asset = edit.add_asset(project, clip, "Cảnh quay đã nhập", ".mp4")
                    p["assets"].append(asset)
                if not asset or asset["duration"] < .35:
                    query = visual.get("insertSearch") if selected and visual.get("insertLine") == selected[0]+1 else ""
                    if not query and re.search(r"\b(?:lap trinh|python)\b", plain(brief + " " + cue)):
                        query = "programming laptop coding"
                    found = download_cutaway(query, end - start, work/"pexels.mp4")
                    if found:
                        video_name, url = found
                        try:
                            asset = edit.add_asset(project, work/"pexels.mp4", video_name, ".mp4")
                            p["assets"].append(asset)
                            if asset["duration"] >= .35:
                                stock_url = url
                        except (OSError, ValueError):
                            pass
                if asset and asset["duration"] >= .35:
                    end = min(end, round(start + asset["duration"], 3))
                    inset = inset_only
                else:
                    if selected and visual.get("insertLine", selected[0]+1) != selected[0]+1:
                        visual.pop("illustration", None)
                    asset = add_illustration(project, p, cue, visual, brief + " " + " ".join(lines))
                    inset = False
                p["brolls"].append(dict(asset=asset["id"], start=start, end=end, mode="inset" if inset else "full"))
        # Remove beat labels on cue indices that are already covered by full-frame cutaway cards
        filtered_labels = {
            cue_idx: beat
            for cue_idx, beat in labels.items()
            if not any(
                row.get("mode") != "inset"
                and cue_idx < len(cues)
                and row["start"] < cues[cue_idx][1]["end"] - 0.15
                and row["end"] > cues[cue_idx][1]["start"] + 0.15
                for row in p["brolls"]
            )
        }
        social_video.apply(p, cues, headline=title, beats=filtered_labels, brief=brief, theme=visual)
        if multi_zooms and not social_video.opted_out(plain(brief), "zoom"):
            p["zooms"] = multi_zooms
        for layer_name in ("titles", "graphics"):
            max_w, max_c = (11, 56) if layer_name == "titles" else (8, 44)
            for item in p.get(layer_name, []):
                shortened = multi_cutaway.short_badge(item.get("text", ""), max_words=max_w, max_chars=max_c)
                if shortened:
                    item["text"] = shortened
        edit.write_json(project/"project.json", edit.validate(p,p))
        (project/"Mo-Ta-Va-Kich-Ban.txt").write_text(brief+"\n\n"+(script or "\n".join(lines))+"\n", encoding="utf-8")
        script_notes = social_video.script_text(
            title, lines, filtered_labels, p["theme"],
            illustrated=any(row.get("mode") != "inset" for row in p["brolls"]),
        )
        if stock_url:
            script_notes += f"Nguồn cảnh minh họa: {stock_url}\n"
        (project/"Kich-ban-dung.txt").write_text(script_notes, encoding="utf-8")
        render(project)
        shutil.move(str(project), str(destination))


def run_precheck(brief: str, out_dir: Path, storyboard_override: dict | None = None) -> dict:
    """Validate script, voice timing, and render cutaway card PNG previews BEFORE Ditto & full video render."""
    import shutil
    cfg = settings(brief)
    out_dir.mkdir(parents=True, exist_ok=True)
    storyboard = repair_mojibake_tree(storyboard_override) if storyboard_override else repair_mojibake_tree(plan(cfg.key, cfg.brief, cfg.seconds, False))
    sb_path = out_dir / "storyboard.json"
    edit.write_json(sb_path, storyboard)

    lines = storyboard["lines"]
    gender, _ = presenter_direction(cfg.brief, storyboard["portrait"], has_photo=True)
    voice_config = speech.cloud_config()
    cloud = bool(voice_config)
    ffmpeg = edit.tool("ffmpeg")
    env = {
        **os.environ,
        "PATH": os.pathsep.join([str(Path(ffmpeg).parent), os.environ.get("PATH", "")]),
        "PYTHONIOENCODING": "utf-8",
        "PBAI_TTS_PROVIDER": "giongai" if cloud else "piper",
    }
    with tempfile.TemporaryDirectory(prefix="mc-precheck-", dir=out_dir) as tmp:
        work = Path(tmp)
        edit.write_json(work / "lines.json", lines)
        res = edit.run(
            [sys.executable, str(edit.HERE / "generate_voice.py"), str(cfg.runtime), str(work), str(cfg.seconds or 0), gender],
            env={**env, **voice_config},
            timeout=180,
        )
        timing = json.loads(res.strip().splitlines()[-1])
        actual_voice_s = float(timing["seconds"])
        cuts = timing["cuts"]
        shutil.copy2(work / "voice.wav", out_dir / "voice_preview.wav")

        # Render cutaway card preview PNGs to verify Vietnamese typography & layout before full render
        dummy_proj = out_dir / "card_previews"
        if dummy_proj.exists():
            shutil.rmtree(dummy_proj)
        dummy_proj.mkdir(parents=True, exist_ok=True)
        (dummy_proj / "media").mkdir(exist_ok=True)
        edit.write_json(dummy_proj / "project.json", {"assets": []})
        cues = [(i, dict(text=ln, start=a, end=min(b, actual_voice_s))) for i, (ln, (a, b)) in enumerate(zip(lines, cuts))]
        proj_dict = {"assets": []}
        brolls, _ = multi_cutaway.build_alternating_cutaways(dummy_proj, proj_dict, cues, actual_voice_s, storyboard["visual"])
        preview_cards = [str((dummy_proj / a["file"]).resolve()) for a in proj_dict["assets"] if (dummy_proj / a["file"]).is_file()]

    total_words = sum(len(ln.split()) for ln in lines)
    wps = round(total_words / max(0.5, actual_voice_s), 2)
    warnings = []
    if cfg.seconds and abs(actual_voice_s - cfg.seconds) > 4.0:
        warnings.append(f"Thời lượng giọng đọc ({actual_voice_s:.1f}s) lệch mục tiêu ({cfg.seconds:.1f}s) > 4s.")
    if wps > 5.8:
        warnings.append(f"Tốc độ đọc hơi nhanh ({wps} từ/giây).")
    if len(lines) < 4:
        warnings.append("Số câu thoại ít (< 4 câu); nên có 5–7 câu để xen kẽ MC và thẻ minh họa mượt mà.")

    report = {
        "ok": True,
        "stage": "precheck-ready",
        "title": storyboard["title"],
        "line_count": len(lines),
        "word_count": total_words,
        "target_seconds": cfg.seconds,
        "voice_duration_seconds": round(actual_voice_s, 2),
        "speech_rate_wps": wps,
        "cutaway_count": len(brolls),
        "cutaway_previews": preview_cards,
        "storyboard_file": str(sb_path.resolve()),
        "lines": lines,
        "warnings": warnings,
    }
    edit.write_json(out_dir / "precheck_report.json", report)
    return report


def _write_mc_approval_marker(sb_path: Path, title: str) -> None:
    for base in (Path.home() / "openclaw", Path.home() / ".openclaw"):
        try:
            if base.is_dir():
                (base / "pending-video-approval.json").write_text(
                    json.dumps(
                        {
                            "app": "mc-video",
                            "storyboard": str(sb_path),
                            "title": title,
                            "updatedAt": int(time.time() * 1000),
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
        except OSError:
            pass


def _clear_mc_approval_marker() -> None:
    for base in (Path.home() / "openclaw", Path.home() / ".openclaw"):
        try:
            marker = base / "pending-video-approval.json"
            if marker.is_file():
                cur = json.loads(marker.read_text(encoding="utf-8-sig"))
                if cur.get("app") == "mc-video":
                    marker.unlink(missing_ok=True)
        except Exception:
            pass


def format_storyboard_body(storyboard: dict) -> str:
    """Format storyboard body text (used by HTTP /api/storyboards/<id> and CLI)."""
    mode = storyboard.get("mode") or "ai_presenter"
    title = storyboard.get("title") or "Video Studio Pro"
    lines = storyboard.get("lines") or []
    secs = storyboard.get("seconds") or round(sum(len(ln.split()) for ln in lines) / 4.2, 1)
    cutaways = (storyboard.get("visual") or {}).get("cutaways") or []
    clip_cnt = int(storyboard.get("clipCount") or 1)
    out = [f"• Tiêu đề Hook: {title} (~{secs}s · 1080×1920 Full HD)"]
    if mode == "self_recorded_speaker":
        out.append(
            f"• Nguồn ưu tiên #1: 📹 Video tự quay của anh ({clip_cnt} clip · Giữ người thật & giọng gốc)"
        )
        out.append(
            "• Hậu kỳ Studio Pro: Lọc ồn EQ -16 LUFS · Tự cắt khoảng lặng · Zoom nhịp 2 máy quay · Nhạc nền Auto-Ducking & Phụ đề Karaoke"
        )
        out.append("• Lời nói nhận diện từ video tự quay:")
    elif mode == "self_recorded_broll":
        out.append(
            f"• Nguồn ưu tiên #1: 📹 Cảnh quay tự quay của anh ({clip_cnt} clip · Chia cảnh nối tiếp sắc nét) kết hợp Người dẫn AI (Giọng Piper Quang Huy)"
        )
        out.append("• Lời thoại thuyết minh:")
    else:
        out.append("• Lời thoại người dẫn AI (Giọng Piper Quang Huy):")
    for idx, ln in enumerate(lines, 1):
        out.append(f"  {idx}) {ln}")
    if cutaways:
        out.append("• Thẻ đồ họa kính mờ xen kẽ:")
        for c in cutaways:
            if isinstance(c, dict):
                items_txt = " · ".join(c.get("items") or [])
                out.append(f"  - [{c.get('tag', 'THẺ')}] {c.get('headline', '')}" + (f" ({items_txt})" if items_txt else ""))
    return "\n".join(out)


def format_storyboard_for_approval(storyboard: dict) -> str:
    mode = storyboard.get("mode") or "ai_presenter"
    header = (
        "📝 KẾ HOẠCH HẬU KỲ VIDEO TỰ QUAY PRO — VIDEO NGƯỜI DẪN AI (Chờ anh duyệt 1 lần):"
        if mode in ("self_recorded_speaker", "self_recorded_broll")
        else "📝 KỊCH BẢN VIDEO NGƯỜI DẪN AI (Chờ anh duyệt 1 lần trước khi dựng):"
    )
    cta = (
        "👉 Anh nhắn “Duyệt” (hoặc “OK” / “Làm đi”) để em bắt đầu hậu kỳ video tự quay chuẩn Studio Pro & gửi MP4 ngay, hoặc nhắn điểm cần sửa nhé!"
        if mode in ("self_recorded_speaker", "self_recorded_broll")
        else "👉 Anh nhắn “Duyệt” (hoặc “OK” / “Làm đi”) để em bắt đầu dựng khẩu hình MC & gửi MP4 ngay, hoặc nhắn điểm cần sửa nhé!"
    )
    return f"{header}\n{format_storyboard_body(storyboard)}\n\n{cta}"


def run_draft_only(brief: str, out_dir: Path, *, source_clips: list[Path] | None = None) -> dict:
    valid_clips = [Path(c).resolve() for c in (source_clips or []) if c and Path(c).is_file()]
    out_dir.mkdir(parents=True, exist_ok=True)
    sb_path = out_dir / "storyboard.json"
    if valid_clips and not wants_ai_presenter_replacement(brief):
        key = configured_key()
        secs = requested_seconds(brief or "Video tự quay", 18)
        prepare_storyboard(sb_path, key, brief or "Hậu kỳ chuyên nghiệp video tự quay", secs, source_clips=valid_clips)
        storyboard = repair_mojibake_tree(json.loads(sb_path.read_text(encoding="utf-8-sig")))
        storyboard["sourceClips"] = [str(c) for c in valid_clips]
    else:
        cfg = settings(brief)
        storyboard = repair_mojibake_tree(plan(cfg.key, cfg.brief, cfg.seconds, False))
        storyboard["mode"] = "ai_presenter"
    storyboard["approved"] = False
    edit.write_json(sb_path, storyboard)
    _write_mc_approval_marker(sb_path, storyboard["title"])
    return {
        "ok": True,
        "stage": "draft-ready",
        "approved": False,
        "mode": storyboard.get("mode", "ai_presenter"),
        "title": storyboard["title"],
        "target_seconds": storyboard.get("seconds"),
        "lines": storyboard["lines"],
        "source_clips": storyboard.get("sourceClips", []),
        "storyboard_file": str(sb_path.resolve()),
        "formatted_script": format_storyboard_for_approval(storyboard),
    }


def _cli_main() -> int:
    import argparse
    import shutil
    import uuid
    parser = argparse.ArgumentParser(description="MC Video CLI (Draft Approval, Pre-check & Headless Render)")
    parser.add_argument("--find-recent-videos", action="store_true", help="List recent self-recorded videos staged from Telegram")
    parser.add_argument("--source-videos", "--clips", dest="source_videos", nargs="*", default=None, help="User self-recorded video path(s) to prioritize")
    parser.add_argument("--draft", "--plan-only", dest="draft", action="store_true", help="Generate script storyboard only for 1-time user approval before rendering")
    parser.add_argument("--approved", action="store_true", help="Confirm user approved the script (1-time approval)")
    parser.add_argument("--precheck", action="store_true", help="Run fast storyboard + voice + cutaway card snapshot check before render")
    parser.add_argument("--render", action="store_true", help="Render full 1080x1920 MC Video MP4")
    parser.add_argument("--brief", default="", help="Vietnamese video brief")
    parser.add_argument("--storyboard-file", default="", help="Optional verified storyboard.json from --draft/--precheck")
    parser.add_argument("--out-dir", default="", help="Working/output directory for draft/precheck")
    parser.add_argument("--output-mp4", default="", help="Destination MP4 file for --render")
    args = parser.parse_args()

    if args.find_recent_videos:
        vids = discover_recent_telegram_videos()
        print(json.dumps({"ok": True, "count": len(vids), "videos": vids}, ensure_ascii=False, indent=2), flush=True)
        return 0

    cli_clips = [Path(c).expanduser().resolve() for c in (args.source_videos or []) if str(c or "").strip() and Path(c).expanduser().is_file()]
    if not args.brief and not cli_clips:
        parser.error("--brief is required unless --source-videos or --find-recent-videos is provided")
    eff_brief = args.brief or "Hậu kỳ chuyên nghiệp video tự quay"

    target_dir = Path(args.out_dir).resolve() if args.out_dir else (edit.HERE / "working" / f"precheck-{uuid.uuid4().hex[:8]}")
    if args.draft:
        rep = run_draft_only(eff_brief, target_dir, source_clips=cli_clips)
        print(json.dumps(rep, ensure_ascii=False, indent=2), flush=True)
        return 0

    existing_sb = None
    sb_file = Path(args.storyboard_file).resolve() if args.storyboard_file else (target_dir / "storyboard.json")
    if sb_file.is_file():
        existing_sb = repair_mojibake_tree(json.loads(sb_file.read_text(encoding="utf-8-sig")))
        if not cli_clips and isinstance(existing_sb.get("sourceClips"), list):
            cli_clips = [Path(c).resolve() for c in existing_sb["sourceClips"] if Path(c).is_file()]

    is_approved = bool(args.approved or (existing_sb and existing_sb.get("approved") is True) or os.environ.get("MC_VIDEO_AUTO_APPROVE") == "1")
    if (args.precheck or args.render) and not is_approved:
        draft_rep = run_draft_only(eff_brief, target_dir, source_clips=cli_clips) if not existing_sb else {
            "storyboard_file": str(sb_file),
            "formatted_script": format_storyboard_for_approval(existing_sb),
        }
        if existing_sb:
            _write_mc_approval_marker(sb_file, existing_sb.get("title", "MC Video"))
        print(
            json.dumps(
                {
                    "ok": False,
                    "stage": "awaiting-script-approval",
                    "storyboard_file": draft_rep["storyboard_file"],
                    "formatted_script": draft_rep["formatted_script"],
                    "error": (
                        "BẮT BUỘC DUYỆT KỊCH BẢN TRƯỚC KHI DỰNG VIDEO (duyệt 1 lần): "
                        "Hãy gửi kịch bản trong `formatted_script` cho anh chủ xem và duyệt trước. "
                        "Sau khi anh chủ nhắn đồng ý ('Duyệt' / 'OK' / 'Làm đi') ở lượt kế tiếp, truyền thêm `--approved` cùng `--storyboard-file` để chạy liền mạch --precheck -> --render và gửi MP4."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        return 2

    if existing_sb and args.approved and existing_sb.get("approved") is not True:
        existing_sb["approved"] = True
        edit.write_json(sb_file, existing_sb)
    _clear_mc_approval_marker()

    if args.precheck:
        if cli_clips and (not existing_sb or existing_sb.get("mode") == "self_recorded_speaker") and not wants_ai_presenter_replacement(eff_brief):
            sb_ready = existing_sb or run_draft_only(eff_brief, target_dir, source_clips=cli_clips)
            print(json.dumps({
                "ok": True,
                "stage": "precheck-ready",
                "mode": "self_recorded_speaker",
                "title": (existing_sb or sb_ready).get("title", "Video tự quay"),
                "source_clips": [str(c) for c in cli_clips],
                "storyboard_file": str(sb_file),
                "warnings": [],
            }, ensure_ascii=False, indent=2), flush=True)
            return 0
        rep = run_precheck(eff_brief, target_dir, storyboard_override=existing_sb)
        print(json.dumps(rep, ensure_ascii=False, indent=2), flush=True)
        return 0

    if args.render:
        sb = existing_sb
        jobs_dir = edit.HERE / "jobs"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        job_id = uuid.uuid4().hex
        dest_proj = jobs_dir / job_id
        stage_cb = lambda st: print(f"[stage] {st}", file=sys.stderr, flush=True)
        if cli_clips and not wants_ai_presenter_replacement(eff_brief):
            if sb and sb.get("mode") == "self_recorded_broll":
                cfg = settings(eff_brief)
                build(dest_proj, cfg, cli_clips[0], stage_cb, storyboard=sb, extra_clips=cli_clips[1:])
            else:
                build_original(dest_proj, cli_clips[0], eff_brief, stage_cb, extra_clips=cli_clips[1:], storyboard=sb)
        else:
            cfg = settings(eff_brief)
            build(dest_proj, cfg, None, stage_cb, storyboard=sb)
        rendered_mp4 = dest_proj / "export.mp4"
        final_mp4 = Path(args.output_mp4).resolve() if args.output_mp4 else rendered_mp4
        if final_mp4 != rendered_mp4:
            final_mp4.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rendered_mp4, final_mp4)
        _, dur, _ = edit.probe(final_mp4)
        print(json.dumps({
            "ok": True,
            "job_id": job_id,
            "mode": (sb or {}).get("mode", "self_recorded_speaker" if cli_clips else "ai_presenter"),
            "mp4_path": str(final_mp4),
            "project_dir": str(dest_proj),
            "duration_seconds": round(dur, 2),
            "resolution": "1080x1920",
        }, ensure_ascii=False, indent=2), flush=True)
        return 0

    parser.error("Specify --draft, --precheck, or --render")
    return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())

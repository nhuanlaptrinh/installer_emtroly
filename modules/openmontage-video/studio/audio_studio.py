"""Studio Audio Engine: Multi-Tier Vietnamese TTS, Exact Word Sync, Real Groove BGM, Motion SFX & Sidechain Mastering."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional outside studio venv
    np = None  # type: ignore[assignment]

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def ensure_studio_toolchain_path() -> None:
    """Prepend EmTroLy portable FFmpeg, Node.js, and Winget directories onto PATH for all child tools."""
    extra_dirs: list[Path] = []
    home = Path.home()
    for oc_base in (home / "openclaw", home / ".openclaw", *sorted(home.glob(".openclaw-member-*"))):
        if (oc_base / "tools").is_dir():
            extra_dirs.append(oc_base / "tools")
        inst_json = oc_base / "installer-instance.json"
        if inst_json.is_file():
            try:
                meta = json.loads(inst_json.read_text(encoding="utf-8-sig"))
                for k in ("ffmpeg", "ffprobe", "node", "binDir"):
                    val = str(meta.get(k) or "").strip()
                    if val:
                        p = Path(val)
                        cand_d = p.parent if p.suffix else p
                        if cand_d.is_dir():
                            extra_dirs.append(cand_d)
            except Exception:
                pass
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt":
        if local_app:
            la = Path(local_app)
            dep_base = la / "MemberInstaller" / "dependencies"
            if dep_base.is_dir():
                for d in sorted(dep_base.iterdir(), reverse=True):
                    if not d.is_dir():
                        continue
                    if d.name.startswith(("node-v", "python")):
                        extra_dirs.append(d)
                    elif d.name.startswith("ffmpeg-") and (d / "bin").is_dir():
                        extra_dirs.append(d / "bin")
            wg_links = la / "Microsoft" / "WinGet" / "Links"
            if wg_links.is_dir():
                extra_dirs.append(wg_links)
            wg_pkgs = la / "Microsoft" / "WinGet" / "Packages"
            if wg_pkgs.is_dir():
                for ff_bin in sorted(wg_pkgs.glob("Gyan.FFmpeg*/*/bin"), reverse=True):
                    if ff_bin.is_dir():
                        extra_dirs.append(ff_bin)
        for sys_win in (Path(r"C:\Program Files\nodejs"), Path(r"C:\ffmpeg\bin")):
            if sys_win.is_dir():
                extra_dirs.append(sys_win)
    else:
        unix_dep = home / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_dep.is_dir():
            for d in sorted(unix_dep.iterdir(), reverse=True):
                if d.is_dir():
                    extra_dirs.append(d / "bin" if (d / "bin").is_dir() else d)
        for sys_dir in (home / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")):
            if sys_dir.is_dir():
                extra_dirs.append(sys_dir)

    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    merged: list[str] = []
    seen: set[str] = set()
    for item in [str(p) for p in extra_dirs] + cur_parts:
        key = item.lower() if os.name == "nt" else item
        if item and key not in seen:
            seen.add(key)
            merged.append(item)
    if merged:
        os.environ["PATH"] = os.pathsep.join(merged)


def find_media_bin(name: str) -> str:
    """Resolve ffmpeg/ffprobe/node/npx reliably across PATH and EmTroLy portable dependency folders."""
    found = shutil.which(name)
    if found:
        return found
    ensure_studio_toolchain_path()
    return shutil.which(name) or name


ensure_studio_toolchain_path()

VOICE_ID = "piper-quang-huy"
MODEL_NAME = "vi_VN-csa-voice-piper-v3-medium.onnx"
PIPER_SPEAKER_ID = 2
MODEL_REVISION = "8ea50134bea762f6a1faac671e1a33c41871289c"
MODEL_BASE_URL = (
    "https://huggingface.co/CakeByVPBank/piper-pgl-v4-vi_VN-version39_epoch39"
    f"/resolve/{MODEL_REVISION}/"
)
MODEL_HASHES = {
    MODEL_NAME: "99424831c88afec929eba3aef83a1b3d92f261b0bdc771bc2458f7f1ba63b6d2",
    MODEL_NAME + ".json": "919c6f45f16e6549e5f72ae4961bf191abbb661830574e7786ab13da496a408e",
}

VOICE_CATALOG: list[dict[str, str]] = [
    {"id": "piper_quang_huy", "label": "Giọng Piper Quang Huy (Mặc Định Chuẩn Studio · Khớp Từng Từ)"},
    {"id": "elevenlabs", "label": "ElevenLabs Studio v3 (Tùy chọn · Cần ELEVENLABS_API_KEY)"},
    {"id": "edge_namminh", "label": "Nam Minh Neural (Tùy chọn trực tuyến)"},
    {"id": "edge_hoaimy", "label": "Hoài My Neural (Giọng Nữ tùy chọn)"},
    {"id": "openai", "label": "OpenAI / Router HD Voice (Tùy chọn)"},
]

BGM_MOODS: list[dict[str, str]] = [
    {"id": "auto", "label": "Tự Động Theo Phong Cách Video"},
    {"id": "tech_pulse", "label": "Tech Pulse (Nhịp Công Nghệ & AI Hiện Đại - 108 BPM)"},
    {"id": "inspiring_corporate", "label": "Inspiring Momentum (Truyền Cảm Hứng & Khóa Học - 114 BPM)"},
    {"id": "cinematic_deep", "label": "Cinematic Deep (Điện Ảnh Sâu Lắng & Phân Tích - 86 BPM)"},
    {"id": "fast_reels", "label": "Fast Reels Beat (Năng Động TikTok / Shorts - 122 BPM)"},
    {"id": "clean_minimal", "label": "Clean Minimal Lo-Fi (Tinh Tế Tập Trung - 94 BPM)"},
    {"id": "custom", "label": "Nhạc Nền Riêng Tải Lên Trong Brand Kit"},
    {"id": "none", "label": "Không Dùng Nhạc Nền (Chỉ Giọng Đọc + SFX)"},
]

_VI_ACRONYM_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bOpenMontageInc\b", re.IGNORECASE), "Ô pần Mông ta"),
    (re.compile(r"\bOpenMontage\b", re.IGNORECASE), "Ô pần Mông ta"),
    (re.compile(r"\bOpenClaw\b", re.IGNORECASE), "Ô pần Clo"),
    (re.compile(r"\bRemotion\b", re.IGNORECASE), "Ri mâu sần"),
    (re.compile(r"\bTelegram\b", re.IGNORECASE), "Tê lê gram"),
    (re.compile(r"\bFull\s*HD\b", re.IGNORECASE), "phun hát đê"),
    (re.compile(r"\bMP4\b", re.IGNORECASE), "em pi bốn"),
    (re.compile(r"\bAI\b"), "ây ai"),
    (re.compile(r"\bKPI\b", re.IGNORECASE), "ca pi ai"),
    (re.compile(r"\bCEO\b", re.IGNORECASE), "xi i ô"),
    (re.compile(r"\bAPI\b", re.IGNORECASE), "ây pi ai"),
    (re.compile(r"\b1080p\b", re.IGNORECASE), "một không tám không pê"),
]


def normalize_vi_pronunciation(text: str) -> str:
    """Normalize tech acronyms into natural Vietnamese phonetic equivalents for offline TTS."""
    out = (text or "").strip()
    for pat, repl in _VI_ACRONYM_MAP:
        out = pat.sub(repl, out)
    out = re.sub(r"\s*[/|•·]\s*", ", ", out)
    out = re.sub(r"\s+", " ", out).strip()
    if out and out[-1] not in ".!?…":
        out += "."
    return out


def probe_duration(path: Path) -> float:
    res = subprocess.run(
        [find_media_bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    try:
        return round(float((res.stdout or "0").strip()), 3)
    except ValueError:
        return 0.0


def _clean_display_words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", (text or "").strip()) if w]


def _align_display_words_to_raw_timings(
    display_text: str,
    raw_words: list[dict[str, Any]],
    seg_start: float,
    seg_end: float,
) -> list[dict[str, Any]]:
    """Map native/STT word timings cleanly onto original Vietnamese display words."""
    disp = _clean_display_words(display_text)
    if not disp:
        return []
    total_dur = max(0.12, seg_end - seg_start)

    if raw_words and len(raw_words) == len(disp):
        tokens = []
        for dw, rw in zip(disp, raw_words):
            ws = round(seg_start + max(0.0, float(rw.get("start", 0.0))), 3)
            we = round(seg_start + max(float(rw.get("start", 0.0)) + 0.05, float(rw.get("end", 0.0))), 3)
            tokens.append({"text": dw, "startSec": ws, "endSec": min(round(seg_end, 3), we)})
        return tokens

    if raw_words:
        # Anchor start and end to actual first/last spoken word boundaries from TTS/Whisper
        speech_on = max(0.0, float(raw_words[0].get("start", 0.0)))
        speech_off = min(total_dur, max(speech_on + 0.12, float(raw_words[-1].get("end", total_dur))))
        # Interpolate cumulatively through raw_words timeline weighted by display word syllable length
        span = max(0.10, speech_off - speech_on)
        weights = []
        for w in disp:
            base_w = max(1.0, len(re.sub(r"[^\w]", "", w)) ** 0.65)
            if w.endswith((",", ";", ":")):
                base_w += 0.85
            elif w.endswith((".", "!", "?", "…")):
                base_w += 1.25
            weights.append(base_w)
        w_sum = sum(weights) or 1.0
        tokens = []
        cur = seg_start + speech_on
        for i, (dw, wt) in enumerate(zip(disp, weights)):
            dur_w = span * (wt / w_sum)
            nxt = (seg_start + speech_off) if i == len(disp) - 1 else round(cur + dur_w, 3)
            tokens.append({"text": dw, "startSec": round(cur, 3), "endSec": max(round(cur + 0.04, 3), round(nxt, 3))})
            cur = nxt
        return tokens

    # Fallback weighted by punctuation pauses
    weights = []
    for w in disp:
        base_w = max(1.0, len(re.sub(r"[^\w]", "", w)) ** 0.65)
        if w.endswith((",", ";", ":")):
            base_w += 0.9
        elif w.endswith((".", "!", "?", "…")):
            base_w += 1.3
        weights.append(base_w)
    w_sum = sum(weights) or 1.0
    tokens = []
    cur = seg_start
    usable = max(0.10, total_dur - 0.06)
    for i, (dw, wt) in enumerate(zip(disp, weights)):
        nxt = round(seg_start + usable, 3) if i == len(disp) - 1 else round(cur + usable * (wt / w_sum), 3)
        tokens.append({"text": dw, "startSec": round(cur, 3), "endSec": max(round(cur + 0.04, 3), nxt)})
        cur = nxt
    return tokens


def chunk_caption_cues(
    display_text: str,
    word_tokens: list[dict[str, Any]],
    seg_start: float,
    seg_end: float,
    max_words_per_cue: int = 8,
) -> list[dict[str, Any]]:
    """Split long scene sentences into punchy 5-8 word cues so subtitles never crowd the frame."""
    if not word_tokens:
        return [{"startSec": round(seg_start, 3), "endSec": round(seg_end, 3), "text": display_text.strip(), "words": []}]
    if len(word_tokens) <= max_words_per_cue + 2:
        return [
            {
                "startSec": round(seg_start, 3),
                "endSec": round(seg_end, 3),
                "text": " ".join(w["text"] for w in word_tokens),
                "words": word_tokens,
            }
        ]

    cues: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    for i, tok in enumerate(word_tokens):
        buf.append(tok)
        has_punct_break = tok["text"].endswith((",", ";", ":", ".", "!", "?", "—"))
        remaining = len(word_tokens) - (i + 1)
        if (len(buf) >= max_words_per_cue or (len(buf) >= 4 and has_punct_break)) and remaining >= 3:
            cues.append(
                {
                    "startSec": buf[0]["startSec"],
                    "endSec": buf[-1]["endSec"],
                    "text": " ".join(w["text"] for w in buf),
                    "words": list(buf),
                }
            )
            buf = []
    if buf:
        buf[-1] = {**buf[-1], "endSec": max(buf[-1]["endSec"], round(seg_end - 0.04, 3))}
        cues.append(
            {
                "startSec": buf[0]["startSec"],
                "endSec": round(seg_end, 3),
                "text": " ".join(w["text"] for w in buf),
                "words": list(buf),
            }
        )
    if cues:
        cues[0]["startSec"] = round(seg_start, 3)
    return cues


def _convert_to_wav_48k(src_audio: Path, dst_wav: Path) -> bool:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(src_audio),
            "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
            str(dst_wav),
        ],
        capture_output=True,
        timeout=45,
        stdin=subprocess.DEVNULL,
    )
    return res.returncode == 0 and dst_wav.is_file() and dst_wav.stat().st_size > 800


def _elevenlabs_scene_tts(
    text: str,
    api_key: str,
    voice_id: str,
    base_url: str,
    out_wav: Path,
) -> tuple[bool, list[dict[str, Any]]]:
    clean_base = (base_url or "https://api.elevenlabs.io").rstrip("/")
    if clean_base.endswith("/v1"):
        clean_base = clean_base[:-3]
    vid = (voice_id or "I17U3AyPj7ZvX0kSQB9n").strip()

    for model_id in ("eleven_v3", "eleven_multilingual_v2"):
        url = f"{clean_base}/v1/text-to-speech/{vid}/with-timestamps"
        # Do NOT pass language_code='vi' on eleven_v3 to prevent API timeout
        payload = {
            "text": text.strip(),
            "model_id": model_id,
            "voice_settings": {"stability": 0.48, "similarity_boost": 0.78, "style": 0.22, "use_speaker_boost": True},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"xi-api-key": api_key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            b64_audio = data.get("audio_base64") or ""
            if not b64_audio:
                continue
            tmp_mp3 = out_wav.with_suffix(".el.mp3")
            tmp_mp3.write_bytes(base64.b64decode(b64_audio))
            ok = _convert_to_wav_48k(tmp_mp3, out_wav)
            tmp_mp3.unlink(missing_ok=True)
            if not ok:
                continue

            align = data.get("alignment") or data.get("normalized_alignment") or {}
            chars = align.get("characters") or []
            c_starts = align.get("character_start_times_seconds") or []
            c_ends = align.get("character_end_times_seconds") or []
            raw_words: list[dict[str, Any]] = []
            cur_chars: list[str] = []
            w_start: float | None = None
            w_end: float = 0.0
            for ch, cs, ce in zip(chars, c_starts, c_ends):
                if str(ch).isspace():
                    if cur_chars and w_start is not None:
                        raw_words.append({"word": "".join(cur_chars), "start": float(w_start), "end": float(w_end)})
                        cur_chars = []
                        w_start = None
                else:
                    if w_start is None:
                        w_start = float(cs)
                    w_end = float(ce)
                    cur_chars.append(str(ch))
            if cur_chars and w_start is not None:
                raw_words.append({"word": "".join(cur_chars), "start": float(w_start), "end": float(w_end)})
            return True, raw_words
        except Exception:
            continue
    return False, []


async def _edge_tts_async(text: str, voice_name: str, rate_str: str, out_mp3: Path) -> list[dict[str, Any]]:
    import edge_tts

    comm = edge_tts.Communicate(text, voice=voice_name, rate=rate_str, boundary="WordBoundary")
    words: list[dict[str, Any]] = []
    with out_mp3.open("wb") as fp:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                fp.write(chunk["data"])
            elif ctype == "WordBoundary":
                offset_sec = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_sec = float(chunk.get("duration", 0)) / 10_000_000.0
                words.append(
                    {
                        "word": str(chunk.get("text", "")).strip(),
                        "start": round(offset_sec, 3),
                        "end": round(offset_sec + max(0.05, dur_sec), 3),
                    }
                )
    return words


def _edge_scene_tts(text: str, voice_name: str, speed_pct: int, out_wav: Path) -> tuple[bool, list[dict[str, Any]]]:
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return False, []
    rate_str = f"{speed_pct:+d}%"
    tmp_mp3 = out_wav.with_suffix(".edge.mp3")
    try:
        words = asyncio.run(_edge_tts_async(text.strip(), voice_name, rate_str, tmp_mp3))
        if not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 400:
            return False, []
        ok = _convert_to_wav_48k(tmp_mp3, out_wav)
        tmp_mp3.unlink(missing_ok=True)
        return ok, words
    except Exception:
        tmp_mp3.unlink(missing_ok=True)
        return False, []


def _openai_scene_tts(
    text: str,
    api_key: str,
    base_url: str,
    out_wav: Path,
    prefer_female: bool = False,
) -> tuple[bool, list[dict[str, Any]], str]:
    clean_base = (base_url or "https://api.openai.com/v1").rstrip("/")
    if not clean_base.endswith("/v1"):
        clean_base += "/v1"
    edge_model = "edge-tts/vi-VN-HoaiMyNeural" if prefer_female else "edge-tts/vi-VN-NamMinhNeural"
    candidates = [
        (edge_model, None, "Hoài My Neural (Router)" if prefer_female else "Nam Minh Neural (Router)"),
        ("el/eleven_multilingual_v2", None, "ElevenLabs Studio (Router)"),
        ("gpt-4o-mini-tts", "nova" if prefer_female else "onyx", "OpenAI HD Voice"),
        ("tts-1-hd", "nova" if prefer_female else "onyx", "OpenAI TTS HD"),
    ]
    for model, voice_field, label in candidates:
        body: dict[str, Any] = {"model": model, "input": text.strip()}
        if voice_field:
            body["voice"] = voice_field
            body["response_format"] = "mp3"
        req = urllib.request.Request(
            f"{clean_base}/audio/speech",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                raw = resp.read()
            if len(raw) < 500 or raw[:1] == b"{":
                continue
            tmp_mp3 = out_wav.with_suffix(".oai.mp3")
            tmp_mp3.write_bytes(raw)
            ok = _convert_to_wav_48k(tmp_mp3, out_wav)
            tmp_mp3.unlink(missing_ok=True)
            if ok:
                return True, _whisper_align_words(out_wav), label
        except Exception:
            continue
    return False, [], ""


_WHISPER_SINGLETON: Any = None


def _whisper_align_words(wav_path: Path) -> list[dict[str, Any]]:
    if os.environ.get("EMTROLY_SKIP_WHISPER", "").strip() == "1":
        return []
    global _WHISPER_SINGLETON
    try:
        from faster_whisper import WhisperModel

        if _WHISPER_SINGLETON is None:
            _WHISPER_SINGLETON = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _ = _WHISPER_SINGLETON.transcribe(str(wav_path), language="vi", word_timestamps=True, vad_filter=True)
        words: list[dict[str, Any]] = []
        for seg in segments:
            for w in seg.words or []:
                txt = str(w.word or "").strip()
                if txt:
                    words.append({"word": txt, "start": round(float(w.start), 3), "end": round(float(w.end), 3)})
        return words
    except Exception:
        return []


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while chunk := fp.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest().lower()


def ensure_piper_quang_huy(om_root: Path) -> Path:
    """Locate cached Piper Quang Huy ONNX model across local EmTroLy paths or download & verify SHA-256."""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    home = Path.home()
    search_dirs = [
        om_root / "models" / "piper",
        home / "openclaw" / "media" / "piper",
        *[p / "media" / "piper" for p in sorted(home.glob(".openclaw-member-*"))],
        home / ".openclaw" / "media" / "piper",
    ]
    if local_app:
        la = Path(local_app)
        search_dirs.extend(
            [
                la / "EmTroLy/Apps/video-factory-ai/demo-telegram-state/media/piper",
                la / "PhongBanAI/presenter-runtime",
            ]
        )
    for d in search_dirs:
        onnx_p = d / MODEL_NAME
        json_p = d / (MODEL_NAME + ".json")
        if onnx_p.is_file() and json_p.is_file():
            return onnx_p

    cache_dir = om_root / "models" / "piper"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for fname, expected in MODEL_HASHES.items():
        dest = cache_dir / fname
        if dest.is_file() and _sha256_file(dest) == expected:
            continue
        with tempfile.TemporaryDirectory(dir=cache_dir) as td:
            cand = Path(td) / fname
            req = urllib.request.Request(MODEL_BASE_URL + fname, headers={"User-Agent": "EmTroLy-OpenMontageStudio/2.0"})
            with urllib.request.urlopen(req, timeout=180) as resp, cand.open("wb") as out:
                shutil.copyfileobj(resp, out)
            if _sha256_file(cand) != expected:
                raise RuntimeError(f"Checksum Piper Quang Huy không khớp: {fname}")
            os.replace(cand, dest)
    return cache_dir / MODEL_NAME


def _piper_scene_tts(om_root: Path, text: str, length_scale: float, out_wav: Path) -> tuple[bool, list[dict[str, Any]]]:
    try:
        model_path = ensure_piper_quang_huy(om_root)
        spoken = normalize_vi_pronunciation(text)
        tts_cache_dir = om_root / ".cache" / "tts"
        tts_cache_dir.mkdir(parents=True, exist_ok=True)
        ck = hashlib.sha256(
            json.dumps(["om-piper-pro-v2", MODEL_NAME, PIPER_SPEAKER_ID, round(length_scale, 3), spoken]).encode("utf-8")
        ).hexdigest()
        cached_wav = tts_cache_dir / f"{ck}.wav"

        if not cached_wav.is_file() or cached_wav.stat().st_size < 800:
            generated = False
            if str(om_root) not in os.sys.path:
                os.sys.path.insert(0, str(om_root))
            try:
                from tools.audio.piper_tts import PiperTTS

                res = PiperTTS().execute(
                    {
                        "text": spoken,
                        "model": str(model_path),
                        "speaker_id": PIPER_SPEAKER_ID,
                        "length_scale": float(length_scale),
                        "sentence_silence": 0.12,
                        "output_path": str(cached_wav),
                    }
                )
                generated = bool(res.success and cached_wav.is_file())
            except Exception:
                generated = False

            if not generated:
                from piper.voice import PiperVoice
                from piper.config import SynthesisConfig

                voice = PiperVoice.load(str(model_path), config_path=str(model_path) + ".json")
                syn_cfg = SynthesisConfig(
                    speaker_id=PIPER_SPEAKER_ID,
                    length_scale=float(length_scale),
                    noise_scale=0.62,
                    noise_w_scale=0.75,
                )
                with wave.open(str(cached_wav), "wb") as wf:
                    voice.synthesize_wav(spoken, wf, syn_config=syn_cfg)

        ok = _convert_to_wav_48k(cached_wav, out_wav)
        raw_words = _whisper_align_words(out_wav) if ok else []
        return ok, raw_words
    except Exception:
        return False, []


def synthesize_studio_narration(
    om_root: Path,
    narrations: list[str],
    out_dir: Path,
    env_vars: dict[str, str],
    voice_preference: str = "piper_quang_huy",
    target_total_dur: float = 24.0,
    ai_cfg: dict[str, str] | None = None,
) -> tuple[Path, list[float], list[dict[str, Any]], float, str]:
    """Synthesize per-scene narration (default: Giọng Piper Quang Huy) with exact word-level sync."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pref = (voice_preference or "piper_quang_huy").strip().lower()

    el_key = (env_vars.get("ELEVENLABS_API_KEY") or env_vars.get("ELEVANLABS_API_KEY") or "").strip()
    el_voice = (env_vars.get("ELEVENLABS_VOICE_ID") or env_vars.get("ELEVENLABS_VOICE_THANG") or "I17U3AyPj7ZvX0kSQB9n").strip()
    el_base = (env_vars.get("ELEVENLABS_BASE_URL") or "https://api.elevenlabs.io").strip()
    oai_key = (env_vars.get("OPENAI_API_KEY") or (ai_cfg or {}).get("api_key") or "").strip()
    oai_base = (env_vars.get("OPENAI_BASE_URL") or (ai_cfg or {}).get("base_url") or "https://api.openai.com/v1").strip()

    order: list[str]
    if pref == "elevenlabs":
        order = ["elevenlabs", "piper_quang_huy", "edge_namminh"]
    elif pref == "openai":
        order = ["openai", "piper_quang_huy", "edge_namminh"]
    elif pref == "edge_hoaimy":
        order = ["edge_hoaimy", "piper_quang_huy"]
    elif pref == "edge_namminh":
        order = ["edge_namminh", "piper_quang_huy"]
    else:
        # Universal default requested by user: ALWAYS prioritize Giọng Piper Quang Huy!
        order = ["piper_quang_huy", "edge_namminh"]

    lead_pad = 0.16
    inter_gap = 0.22
    tail_pad = 0.34
    n_scenes = max(1, len(narrations))

    chosen_label = f"{VOICE_ID} ({MODEL_NAME})"
    scene_wavs: list[Path] = []
    scene_raw_words: list[list[dict[str, Any]]] = []
    synthesized_count = 0

    for idx, line in enumerate(narrations, 1):
        sc_wav = out_dir / f"scene_{idx}.wav"
        clean_line = (line or "").strip() or f"Điểm trọng tâm số {idx}."
        synthesized = False
        raw_words: list[dict[str, Any]] = []

        for engine in order:
            if engine == "elevenlabs" and el_key:
                ok, rw = _elevenlabs_scene_tts(clean_line, el_key, el_voice, el_base, sc_wav)
                if ok:
                    synthesized = True
                    raw_words = rw
                    chosen_label = "ElevenLabs Studio v3"
                    break
            elif engine in ("openai", "openai_female") and oai_key:
                ok, rw, lbl = _openai_scene_tts(
                    clean_line, oai_key, oai_base, sc_wav, prefer_female=(engine == "openai_female")
                )
                if ok:
                    synthesized = True
                    raw_words = rw
                    chosen_label = lbl or "OpenAI HD Voice"
                    break
            elif engine in ("edge_namminh", "edge_hoaimy"):
                v_name = "vi-VN-HoaiMyNeural" if engine == "edge_hoaimy" else "vi-VN-NamMinhNeural"
                ok, rw = _edge_scene_tts(clean_line, v_name, speed_pct=5, out_wav=sc_wav)
                if ok:
                    synthesized = True
                    raw_words = rw
                    chosen_label = "Hoài My Neural" if engine == "edge_hoaimy" else "Nam Minh Neural"
                    break
            elif engine == "piper_quang_huy":
                ok, rw = _piper_scene_tts(om_root, clean_line, 1.0, sc_wav)
                if ok:
                    synthesized = True
                    raw_words = rw
                    chosen_label = "Giọng Piper Quang Huy"
                    break

        if synthesized:
            synthesized_count += 1
        else:
            # Generate 2.5s silent track only if an individual scene failed while others succeeded
            sr = 48000
            with wave.open(str(sc_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(np.zeros(int(sr * 2.5), dtype=np.int16).tobytes())

        scene_wavs.append(sc_wav)
        scene_raw_words.append(raw_words)

    if len(narrations) > 0 and synthesized_count == 0 and os.environ.get("OPENMONTAGE_ALLOW_SILENT_FALLBACK") != "1":
        vc_hint = (
            " Trên Windows mới, hãy cài Microsoft Visual C++ Redistributable x64 (https://aka.ms/vs/17/release/vc_redist.x64.exe) "
            "để bộ đọc giọng Piper Quang Huy ONNX hoạt động ngoại tuyến."
            if os.name == "nt"
            else ""
        )
        raise RuntimeError(
            "Không tổng hợp được giọng đọc cho bất kỳ phân cảnh nào (cả Piper Quang Huy ngoại tuyến và giọng dự phòng đều lỗi)."
            + vc_hint
        )

    # Assemble master voiceover WAV at 48kHz mono and compute frame-exact scene boundaries
    sr = 48000
    pcm_chunks: list[np.ndarray] = [np.zeros(int(sr * lead_pad), dtype=np.int16)]
    scene_durs: list[float] = []
    all_captions: list[dict[str, Any]] = []
    cursor_sec = 0.0

    for idx, (sc_wav, raw_words, display_line) in enumerate(zip(scene_wavs, scene_raw_words, narrations), 1):
        with wave.open(str(sc_wav), "rb") as rf:
            raw_bytes = rf.readframes(rf.getnframes())
            arr = np.frombuffer(raw_bytes, dtype=np.int16)
        raw_dur = len(arr) / float(sr)

        pre = lead_pad if idx == 1 else inter_gap * 0.45
        post = tail_pad if idx == n_scenes else inter_gap * 0.55
        seg_dur = round(pre + raw_dur + post, 3)

        speech_start = round(cursor_sec + pre, 3)
        speech_end = round(speech_start + raw_dur, 3)
        word_tokens = _align_display_words_to_raw_timings(display_line, raw_words, speech_start, speech_end)
        all_captions.extend(chunk_caption_cues(display_line, word_tokens, speech_start, speech_end))

        pcm_chunks.append(arr)
        if idx < n_scenes:
            pcm_chunks.append(np.zeros(int(sr * inter_gap), dtype=np.int16))
        else:
            pcm_chunks.append(np.zeros(int(sr * tail_pad), dtype=np.int16))

        scene_durs.append(seg_dur)
        cursor_sec = round(cursor_sec + seg_dur, 3)

    total_dur = round(sum(scene_durs), 3)
    if target_total_dur > total_dur + 0.35:
        extra = round(target_total_dur - total_dur, 3)
        scene_durs[-1] = round(scene_durs[-1] + extra, 3)
        pcm_chunks.append(np.zeros(int(sr * extra), dtype=np.int16))
        total_dur = round(sum(scene_durs), 3)

    vo_raw = out_dir / "voice_raw.wav"
    vo_clean = out_dir / "quang_huy_vo.wav"
    full_pcm = np.concatenate(pcm_chunks)
    with wave.open(str(vo_raw), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(full_pcm.tobytes())

    # Broadcast voice polish: warm clarity EQ + gentle compression
    subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(vo_raw),
            "-af", "highpass=f=75,treble=g=1.5:f=5500,acompressor=threshold=-19dB:ratio=2.6:attack=8:release=110,loudnorm=I=-15:TP=-1.5:LRA=8",
            "-ar", "48000", "-ac", "2", str(vo_clean),
        ],
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    if not vo_clean.is_file():
        vo_clean = vo_raw

    return vo_clean, scene_durs, all_captions, total_dur, chosen_label


# ---------------------------------------------------------------------------
# Multi-Instrument Musical Groove & Harmonic BGM Engine (Replaces 4-sine drone!)
# ---------------------------------------------------------------------------

_MOOD_RECIPES: dict[str, dict[str, Any]] = {
    "tech_pulse": {
        "bpm": 108,
        "chords": [
            (220.00, [261.63, 329.63, 392.00, 493.88]),  # Am9
            (174.61, [261.63, 349.23, 440.00, 523.25]),  # Fmaj7
            (130.81, [261.63, 329.63, 392.00, 493.88]),  # Cmaj7
            (196.00, [246.94, 293.66, 392.00, 440.00]),  # G6
        ],
        "kick_steps": {0, 6, 8, 14},
        "hat_steps": {2, 4, 6, 10, 12, 14, 15},
        "arp_gain": 0.24,
        "drum_gain": 0.30,
        "bass_gain": 0.34,
    },
    "inspiring_corporate": {
        "bpm": 114,
        "chords": [
            (130.81, [261.63, 329.63, 392.00, 523.25]),  # C
            (196.00, [246.94, 293.66, 392.00, 493.88]),  # G
            (220.00, [261.63, 329.63, 440.00, 523.25]),  # Am7
            (174.61, [261.63, 349.23, 440.00, 523.25]),  # Fadd9
        ],
        "kick_steps": {0, 4, 8, 12},
        "hat_steps": {2, 4, 6, 10, 12, 14},
        "arp_gain": 0.28,
        "drum_gain": 0.26,
        "bass_gain": 0.30,
    },
    "cinematic_deep": {
        "bpm": 86,
        "chords": [
            (146.83, [220.00, 293.66, 349.23, 440.00]),  # Dm7
            (116.54, [233.08, 293.66, 349.23, 440.00]),  # Bbmaj7
            (174.61, [261.63, 349.23, 440.00, 523.25]),  # Fmaj7
            (164.81, [246.94, 329.63, 392.00, 493.88]),  # Em7
        ],
        "kick_steps": {0, 10},
        "hat_steps": {4, 12},
        "arp_gain": 0.20,
        "drum_gain": 0.20,
        "bass_gain": 0.36,
    },
    "fast_reels": {
        "bpm": 122,
        "chords": [
            (164.81, [246.94, 329.63, 392.00, 493.88]),  # Em7
            (130.81, [261.63, 329.63, 392.00, 493.88]),  # Cmaj7
            (196.00, [293.66, 392.00, 493.88, 587.33]),  # Gmaj7
            (146.83, [293.66, 369.99, 440.00, 587.33]),  # Dadd9
        ],
        "kick_steps": {0, 3, 6, 8, 11, 14},
        "hat_steps": {2, 4, 6, 8, 10, 12, 14, 15},
        "arp_gain": 0.27,
        "drum_gain": 0.34,
        "bass_gain": 0.34,
    },
    "clean_minimal": {
        "bpm": 94,
        "chords": [
            (174.61, [261.63, 329.63, 349.23, 440.00]),  # Fmaj7
            (164.81, [246.94, 293.66, 392.00, 493.88]),  # Em7
            (146.83, [220.00, 261.63, 349.23, 440.00]),  # Dm7
            (130.81, [261.63, 329.63, 392.00, 493.88]),  # Cmaj7
        ],
        "kick_steps": {0, 9},
        "hat_steps": {4, 8, 12, 14},
        "arp_gain": 0.22,
        "drum_gain": 0.22,
        "bass_gain": 0.28,
    },
}


def compose_studio_bgm(
    out_wav: Path,
    duration_sec: float,
    mood: str = "tech_pulse",
    custom_bgm_path: Path | None = None,
) -> Path | None:
    """Produce a rich stereo musical soundtrack (custom file or multi-instrument studio groove)."""
    if mood == "none":
        return None

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    dur = max(3.0, float(duration_sec) + 0.6)

    if custom_bgm_path and custom_bgm_path.is_file():
        res = subprocess.run(
            [
                find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-stream_loop", "-1", "-i", str(custom_bgm_path),
                "-t", f"{dur:.3f}",
                "-af", f"afade=t=in:st=0:d=0.6,afade=t=out:st={max(0.2, dur - 1.4):.3f}:d=1.4,loudnorm=I=-20:TP=-2:LRA=8",
                "-ar", "48000", "-ac", "2", str(out_wav),
            ],
            capture_output=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
        if res.returncode == 0 and out_wav.is_file():
            return out_wav

    recipe = _MOOD_RECIPES.get(mood) or _MOOD_RECIPES["tech_pulse"]
    sr = 48000
    n_samples = int(sr * dur)
    left = np.zeros(n_samples, dtype=np.float32)
    right = np.zeros(n_samples, dtype=np.float32)

    bpm = float(recipe["bpm"])
    step_sec = (60.0 / bpm) / 4.0  # 16th-note grid
    bar_sec = step_sec * 16.0
    chords = recipe["chords"]
    rng = np.random.default_rng(20261204)

    # 1. Warm evolving analog stereo pad across chord changes
    total_bars = int(math.ceil(dur / bar_sec)) + 1
    for bar_idx in range(total_bars):
        b_start = int(bar_idx * bar_sec * sr)
        b_end = min(n_samples, int((bar_idx + 1) * bar_sec * sr))
        if b_start >= n_samples or b_end <= b_start:
            continue
        seg_len = b_end - b_start
        t_seg = np.arange(seg_len, dtype=np.float32) / sr
        root_f, notes = chords[bar_idx % len(chords)]

        env = np.ones(seg_len, dtype=np.float32)
        fade_n = min(seg_len // 3, int(0.18 * sr))
        if fade_n > 1:
            env[:fade_n] = np.linspace(0.15, 1.0, fade_n, dtype=np.float32)
            env[-fade_n:] = np.linspace(1.0, 0.20, fade_n, dtype=np.float32)

        pad_l = np.zeros(seg_len, dtype=np.float32)
        pad_r = np.zeros(seg_len, dtype=np.float32)
        for ni, nf in enumerate(notes[:3]):
            # Detuned warm triangle-like dual oscillator
            osc_l = np.sin(2.0 * math.pi * (nf * 0.9985) * t_seg) + 0.25 * np.sin(2.0 * math.pi * (nf * 2.0) * t_seg)
            osc_r = np.sin(2.0 * math.pi * (nf * 1.0015) * t_seg + 0.4 * (ni + 1)) + 0.25 * np.sin(2.0 * math.pi * (nf * 2.0) * t_seg + 0.7)
            pad_l += osc_l * (0.065 / (1.0 + 0.2 * ni))
            pad_r += osc_r * (0.065 / (1.0 + 0.2 * ni))
        left[b_start:b_end] += pad_l * env
        right[b_start:b_end] += pad_r * env

    # 2. Step-sequenced Kick, Crisp Shaker/Rim, Plucked Sub-Bass & Stereo Rhodes Arpeggio
    total_steps = int(math.ceil(dur / step_sec))
    for st in range(total_steps):
        bar_idx = st // 16
        step_in_bar = st % 16
        swing = (0.014 * step_sec) if (step_in_bar % 2 == 1) else 0.0
        st_start = int((st * step_sec + swing) * sr)
        if st_start >= n_samples:
            break
        root_f, notes = chords[bar_idx % len(chords)]

        # Soft punchy studio kick
        if step_in_bar in recipe["kick_steps"]:
            k_len = min(int(0.20 * sr), n_samples - st_start)
            tk = np.arange(k_len, dtype=np.float32) / sr
            freq_sweep = 44.0 + 96.0 * np.exp(-tk * 34.0)
            phase = 2.0 * math.pi * np.cumsum(freq_sweep) / sr
            kick = np.sin(phase) * np.exp(-tk * 13.5) * float(recipe["drum_gain"])
            left[st_start : st_start + k_len] += kick
            right[st_start : st_start + k_len] += kick

        # Plucked bass on 8th pulses
        if step_in_bar in (0, 3, 6, 8, 12, 14):
            b_len = min(int(step_sec * 1.85 * sr), n_samples - st_start)
            tb = np.arange(b_len, dtype=np.float32) / sr
            bf = root_f * (0.5 if root_f > 155 else 1.0)
            bass = (
                np.sin(2.0 * math.pi * bf * tb)
                + 0.42 * np.sin(2.0 * math.pi * (bf * 2.0) * tb) * np.exp(-tb * 9.0)
                + 0.16 * np.sin(2.0 * math.pi * (bf * 3.0) * tb) * np.exp(-tb * 15.0)
            )
            b_env = np.minimum(1.0, tb / 0.008) * np.exp(-tb * 5.2)
            b_sig = bass * b_env * float(recipe["bass_gain"]) * 0.52
            left[st_start : st_start + b_len] += b_sig
            right[st_start : st_start + b_len] += b_sig

        # Crisp shaker / hi-hat transient
        if step_in_bar in recipe["hat_steps"]:
            h_len = min(int(0.055 * sr), n_samples - st_start)
            th = np.arange(h_len, dtype=np.float32) / sr
            vel = 0.055 if step_in_bar in (4, 12) else 0.028
            noise = rng.standard_normal(h_len).astype(np.float32)
            # Differentiate noise twice for crisp high-frequency shimmer
            shimmer = np.diff(noise, n=2, prepend=[0.0, 0.0])
            hat = shimmer * np.exp(-th * 55.0) * vel * float(recipe["drum_gain"])
            pan = 0.62 if (st % 2 == 0) else 0.38
            left[st_start : st_start + h_len] += hat * pan
            right[st_start : st_start + h_len] += hat * (1.0 - pan)

        # Warm Electric Piano / Pluck Arpeggio
        if step_in_bar in (0, 2, 4, 7, 8, 10, 12, 14):
            a_len = min(int(0.36 * sr), n_samples - st_start)
            ta = np.arange(a_len, dtype=np.float32) / sr
            note_f = notes[(step_in_bar // 2 + bar_idx) % len(notes)]
            if step_in_bar in (7, 14):
                note_f *= 2.0  # sparkling upper octave grace note
            # FM-tinted Rhodes pluck
            mod = 0.65 * np.sin(2.0 * math.pi * (note_f * 2.0) * ta) * np.exp(-ta * 14.0)
            pluck = np.sin(2.0 * math.pi * note_f * ta + mod) * np.minimum(1.0, ta / 0.006) * np.exp(-ta * 6.8)
            gain = float(recipe["arp_gain"]) * (0.28 if step_in_bar % 4 == 0 else 0.20)
            pan_l = 0.68 if (step_in_bar % 4 < 2) else 0.34
            left[st_start : st_start + a_len] += pluck * gain * pan_l
            right[st_start : st_start + a_len] += pluck * gain * (1.02 - pan_l)

    # Fade in & out cleanly
    fi = min(int(0.55 * sr), n_samples // 4)
    fo = min(int(1.25 * sr), n_samples // 3)
    if fi > 1:
        ramp_in = np.linspace(0.0, 1.0, fi, dtype=np.float32)
        left[:fi] *= ramp_in
        right[:fi] *= ramp_in
    if fo > 1:
        ramp_out = np.linspace(1.0, 0.0, fo, dtype=np.float32)
        left[-fo:] *= ramp_out
        right[-fo:] *= ramp_out

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-4)
    scale = 0.72 / peak
    stereo = np.empty((n_samples, 2), dtype=np.int16)
    stereo[:, 0] = np.clip(left * scale * 32767.0, -32767, 32767).astype(np.int16)
    stereo[:, 1] = np.clip(right * scale * 32767.0, -32767, 32767).astype(np.int16)

    raw_bgm = out_wav.with_suffix(".rawbgm.wav")
    with wave.open(str(raw_bgm), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())

    # Warm studio lowpass + gentle room ambience so instruments sit naturally behind speech
    subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(raw_bgm),
            "-af", "highpass=f=38,lowpass=f=4800,aecho=0.8:0.86:52:0.16,extrastereo=m=1.25",
            "-ar", "48000", "-ac", "2", str(out_wav),
        ],
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    raw_bgm.unlink(missing_ok=True)
    return out_wav if out_wav.is_file() else None


# ---------------------------------------------------------------------------
# Cinema Motion Sound Effects (SFX: Whoosh, Pop, Riser-Hit, Counter Tick)
# ---------------------------------------------------------------------------

def render_sfx_track(out_wav: Path, duration_sec: float, events: list[dict[str, Any]]) -> Path | None:
    """Render timed motion design foley/SFX aligned to visual transitions & card pops."""
    if not events:
        return None
    sr = 48000
    n_samples = int(sr * (max(2.0, duration_sec) + 0.4))
    left = np.zeros(n_samples, dtype=np.float32)
    right = np.zeros(n_samples, dtype=np.float32)
    rng = np.random.default_rng(9912)

    for ev in events:
        t0 = max(0.0, float(ev.get("timeSec", 0.0)))
        kind = str(ev.get("kind", "pop"))
        vol = float(ev.get("volume", 1.0))
        idx0 = int(t0 * sr)
        if idx0 >= n_samples - 200:
            continue

        if kind == "whoosh":
            w_len = min(int(0.28 * sr), n_samples - idx0)
            tw = np.arange(w_len, dtype=np.float32) / sr
            nz = rng.standard_normal(w_len).astype(np.float32)
            # Smooth bandpass-like air whoosh with stereo L->R pan
            kernel = np.hanning(19).astype(np.float32)
            kernel /= np.sum(kernel)
            air = np.convolve(nz, kernel, mode="same")
            sweep = np.sin(2.0 * math.pi * (140.0 + 260.0 * np.sin(math.pi * tw / 0.28)) * tw)
            env = np.sin(math.pi * np.clip(tw / 0.28, 0.0, 1.0)) ** 1.6
            sig = (0.72 * air + 0.28 * sweep) * env * 0.16 * vol
            pan = np.linspace(0.25, 0.85, w_len, dtype=np.float32)
            left[idx0 : idx0 + w_len] += sig * (1.0 - pan * 0.6)
            right[idx0 : idx0 + w_len] += sig * (0.4 + pan * 0.6)

        elif kind == "riser_hit":
            r_start = max(0, idx0 - int(0.32 * sr))
            r_len = min(int(0.56 * sr), n_samples - r_start)
            tr = np.arange(r_len, dtype=np.float32) / sr
            hit_t = min(0.32, r_len / sr * 0.58)
            swell_mask = (tr <= hit_t).astype(np.float32)
            swell = np.sin(2.0 * math.pi * (160.0 + 320.0 * (tr / max(0.05, hit_t)) ** 2) * tr) * ((tr / max(0.05, hit_t)) ** 2.2) * swell_mask * 0.08
            post_t = np.maximum(0.0, tr - hit_t)
            post_mask = (tr >= hit_t).astype(np.float32)
            boom = np.sin(2.0 * math.pi * (46.0 + 68.0 * np.exp(-post_t * 24.0)) * post_t) * np.exp(-post_t * 9.5) * post_mask * 0.24
            sig = (swell + boom) * vol
            left[r_start : r_start + r_len] += sig
            right[r_start : r_start + r_len] += sig

        elif kind == "tick":
            c_len = min(int(0.025 * sr), n_samples - idx0)
            tc = np.arange(c_len, dtype=np.float32) / sr
            tick = np.sin(2.0 * math.pi * 2150.0 * tc) * np.exp(-tc * 150.0) * 0.075 * vol
            left[idx0 : idx0 + c_len] += tick
            right[idx0 : idx0 + c_len] += tick

        else:  # "pop"
            p_len = min(int(0.075 * sr), n_samples - idx0)
            tp = np.arange(p_len, dtype=np.float32) / sr
            freq = 520.0 + 360.0 * (1.0 - np.exp(-tp * 55.0))
            pop = np.sin(2.0 * math.pi * freq * tp) * np.exp(-tp * 42.0) * 0.11 * vol
            left[idx0 : idx0 + p_len] += pop * 0.9
            right[idx0 : idx0 + p_len] += pop * 1.05

    stereo = np.empty((n_samples, 2), dtype=np.int16)
    stereo[:, 0] = np.clip(left * 32767.0, -32767, 32767).astype(np.int16)
    stereo[:, 1] = np.clip(right * 32767.0, -32767, 32767).astype(np.int16)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


def master_studio_audio(
    voice_wav: Path,
    bgm_wav: Path | None,
    sfx_wav: Path | None,
    out_wav: Path,
    total_dur: float,
    bgm_volume: float = 0.16,
) -> Path:
    """Broadcast mix with real Sidechain Compression (auto-ducking BGM under voice) + SFX + -14 LUFS loudness."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    bgm_vol = max(0.0, min(0.45, float(bgm_volume)))

    inputs = ["-i", str(voice_wav)]
    has_bgm = bool(bgm_wav and bgm_wav.is_file() and bgm_vol > 0.005)
    has_sfx = bool(sfx_wav and sfx_wav.is_file())

    if has_bgm:
        inputs.extend(["-i", str(bgm_wav)])
    if has_sfx:
        inputs.extend(["-i", str(sfx_wav)])

    if has_bgm and has_sfx:
        filter_complex = (
            f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[vo_main][vo_sc];"
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={bgm_vol:.3f}[bgm_pre];"
            f"[bgm_pre][vo_sc]sidechaincompress=threshold=0.025:ratio=6:attack=18:release=320[bgm_ducked];"
            f"[2:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.85[sfx];"
            f"[vo_main][bgm_ducked][sfx]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.2:LRA=9[out]"
        )
    elif has_bgm:
        filter_complex = (
            f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[vo_main][vo_sc];"
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={bgm_vol:.3f}[bgm_pre];"
            f"[bgm_pre][vo_sc]sidechaincompress=threshold=0.025:ratio=6:attack=18:release=320[bgm_ducked];"
            f"[vo_main][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.2:LRA=9[out]"
        )
    elif has_sfx:
        filter_complex = (
            f"[0:a]aresample=48000,aformat=channel_layouts=stereo[vo_main];"
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.85[sfx];"
            f"[vo_main][sfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-14:TP=-1.2:LRA=9[out]"
        )
    else:
        filter_complex = "[0:a]aresample=48000,aformat=channel_layouts=stereo,loudnorm=I=-14:TP=-1.2:LRA=9[out]"

    ffmpeg_bin = find_media_bin("ffmpeg")
    res = subprocess.run(
        [
            ffmpeg_bin, "-nostdin", "-hide_banner", "-v", "error", "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[out]",
            "-t", f"{total_dur:.3f}",
            "-ar", "48000", "-ac", "2",
            str(out_wav),
        ],
        capture_output=True,
        timeout=90,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0 or not out_wav.is_file():
        # Safe fallback mix if an older FFmpeg build lacks sidechaincompress
        if has_bgm:
            subprocess.run(
                [
                    ffmpeg_bin, "-nostdin", "-hide_banner", "-v", "error", "-y",
                    "-i", str(voice_wav), "-i", str(bgm_wav),
                    "-filter_complex",
                    f"[0:a]volume=1.0[v];[1:a]volume={bgm_vol * 0.7:.3f}[b];[v][b]amix=inputs=2:duration=first:normalize=0[out]",
                    "-map", "[out]", "-t", f"{total_dur:.3f}", "-ar", "48000", "-ac", "2", str(out_wav),
                ],
                check=False,
                timeout=60,
                stdin=subprocess.DEVNULL,
            )
        else:
            subprocess.run(
                [ffmpeg_bin, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(voice_wav), "-ar", "48000", "-ac", "2", str(out_wav)],
                check=False,
                timeout=45,
                stdin=subprocess.DEVNULL,
            )
    return out_wav

# -*- coding: utf-8 -*-
"""Em Trợ Lý Video Factory — fast-lane reel creator (9:16, 16:9, 1:1).

Pipeline:
1. Validate script JSON (job_id, version, title, caption, scenes[]).
2. Synthesize ONE continuous Vietnamese voiceover track (input/voice.mp3) with ONE consistent voice
   via Piper Quang Huy by default (Edge voices remain selectable) with pronunciation mapping
   and global SentenceBoundary SRT cues. Scene visual transitions align cleanly to the single track.
3. Generate scene visuals in parallel:
   - "image_prompt": AI image via the Codex image API (gpt-image-2, 1024x1536)
   - "pexels_query": HD portrait stock video via Pexels API (requires PEXELS_API_KEY in .env)
   - "image": local image file (.jpg/.jpeg/.png/.webp)
   Still images are encoded to smooth 1080x1920 30fps H.264 scene clips via ffmpeg.
4. Build clean HyperFrames HTML composition (single bottom subtitle pill, opening hook,
   BeVietnamPro typography, GSAP progress bar — never ffmpeg drawtext/subtitle burn-in).
5. Run HyperFrames lint -> validate -> render (--quality looks --fps 30 --no-browser-gpu --sdr).
6. Verify MP4 with ffprobe (1080x1920, audio present, duration match, full decode check).
7. Stage canonical MP4 into the active OpenClaw state's `media/outbound` folder for Telegram delivery.

Usage:
  python make_reel.py --script path/to/script.json
"""
import argparse
import asyncio
import base64
import concurrent.futures
import hashlib
import html
import inspect
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _configure_utf8_stdio() -> None:
    """Keep the Windows CLI usable when the active console is cp1252/oem."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            # Some embedded hosts expose a read-only or already-closed stream.
            pass


_configure_utf8_stdio()

ROOT = Path(__file__).resolve().parent
OPENCLAW_DIR = ROOT.parent
WORK_DIR = Path(os.environ.get("VIDEO_FACTORY_WORK_DIR", "") or ROOT).resolve()
OUTBOUND_DIR = Path(
    os.environ.get("VIDEO_FACTORY_OUTBOUND_DIR", "") or (OPENCLAW_DIR / "media" / "outbound")
).resolve()
CACHE_DIR = WORK_DIR / ".cache"
PRONUNCIATION_FILE = ROOT / "config" / "pronunciation.json"

IMAGE_URL = "https://codex.anhlaptrinh.vn/v1/images/generations"
IMAGE_MODEL = "gpt-image-2"
IMAGE_API_MODEL = "cx/" + IMAGE_MODEL
AI_CREDIT = "Ảnh minh họa tạo bằng AI"
PEXELS_LICENSE_URL = "https://www.pexels.com/license/"
PIXABAY_LICENSE_URL = "https://pixabay.com/service/license-summary/"

ASPECT_PRESETS = {
    "9:16": {"width": 1080, "height": 1920, "img_size": "1024x1536", "pixabay_orient": "vertical", "pexels_orient": "portrait", "comp_desc": "vertical 9:16 composition"},
    "16:9": {"width": 1920, "height": 1080, "img_size": "1536x1024", "pixabay_orient": "horizontal", "pexels_orient": "landscape", "comp_desc": "horizontal 16:9 widescreen cinematic composition"},
    "1:1":  {"width": 1080, "height": 1080, "img_size": "1024x1024", "pixabay_orient": "all", "pexels_orient": "square", "comp_desc": "square 1:1 balanced composition"},
}

DEFAULT_VOICE = "piper-quang-huy"
DEFAULT_RATE = "+5%"
SCENE_PAD_S = 0.25


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _candidate_bin_dirs() -> list:
    dirs = []
    home_openclaw = Path.home() / "openclaw"
    for base in (OPENCLAW_DIR, home_openclaw):
        dirs.append(base / "tools")
        inst = base / "installer-instance.json"
        if inst.is_file():
            try:
                data = json.loads(inst.read_text(encoding="utf-8-sig"))
                for key in ("ffmpeg", "ffprobe", "ffmpegPath", "binDir"):
                    val = str(data.get(key) or "").strip()
                    if val:
                        p = Path(val)
                        dirs.append(p.parent if p.suffix else p)
            except Exception:
                pass
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        deps = Path(local_app) / "MemberInstaller" / "dependencies"
        if deps.is_dir():
            for ff_bin in sorted(deps.glob("ffmpeg-*/bin"), reverse=True):
                dirs.append(ff_bin)
            for node_dir in sorted(deps.glob("node-v*"), reverse=True):
                dirs.append(node_dir)
        dirs.append(Path(local_app) / "Microsoft" / "WinGet" / "Links")
        wg_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if wg_pkgs.is_dir():
            for wg_ff in sorted(wg_pkgs.glob("Gyan.FFmpeg*/*/bin"), reverse=True):
                dirs.append(wg_ff)
    if os.name == "nt":
        dirs.append(Path(r"C:\Program Files\nodejs"))
        dirs.append(Path(r"C:\ffmpeg\bin"))
    else:
        unix_deps = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_deps.is_dir():
            for ff_dir in sorted(unix_deps.glob("ffmpeg*"), reverse=True):
                dirs.append(ff_dir / "bin" if (ff_dir / "bin").is_dir() else ff_dir)
            for nd_dir in sorted(unix_deps.glob("node*"), reverse=True):
                dirs.append(nd_dir / "bin" if (nd_dir / "bin").is_dir() else nd_dir)
        dirs.extend([Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")])
    return dirs


def find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    exe_names = [f"{name}.exe", f"{name}.cmd", name] if os.name == "nt" else [name]
    for d in _candidate_bin_dirs():
        if not d or not d.is_dir():
            continue
        for exe in exe_names:
            cand = d / exe
            if cand.is_file():
                return str(cand)
    raise RuntimeError(f"Required binary not found on PATH or standard EmTroLy paths: {name}")


def ffprobe_info(path: Path) -> dict:
    try:
        ffprobe = find_bin("ffprobe")
        res = subprocess.run(
            [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60, check=True, stdin=subprocess.DEVNULL,
        )
        return json.loads(res.stdout)
    except Exception:
        ffmpeg = find_bin("ffmpeg")
        probe = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
        )
        stderr = probe.stderr or ""
        dur = 0.0
        m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
        if m_dur:
            dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
        elif str(path).lower().endswith(".wav"):
            import wave
            with wave.open(str(path), "rb") as wf:
                dur = wf.getnframes() / float(wf.getframerate() or 1)
        streams = []
        m_vid = re.search(r"Stream #.*Video:\s*([^,\s]+).*?,\s*(\d+)x(\d+)", stderr)
        if m_vid:
            streams.append({"codec_type": "video", "codec_name": m_vid.group(1), "width": int(m_vid.group(2)), "height": int(m_vid.group(3))})
        if re.search(r"Stream #.*Audio:", stderr):
            streams.append({"codec_type": "audio"})
        return {"streams": streams, "format": {"duration": str(dur)}}


def media_duration(path: Path) -> float:
    return float(ffprobe_info(path)["format"]["duration"])


def _source_credit(record: dict) -> str:
    """Format the short credit shown in a composition when requested."""
    provider = str(record.get("provider") or "").strip()
    creator = str(record.get("creator") or "").strip()
    title = str(record.get("title") or "").strip()
    if provider == "Pexels":
        return f'{creator or "Pexels"}, "{title or "Stock video"}" via Pexels'
    if provider == "Pixabay":
        return f'{creator or "Pixabay"}, "{title or "Stock media"}" via Pixabay'
    if provider == "gpt-image-2":
        return AI_CREDIT
    if provider == "Self-recorded library":
        title = title or Path(str(record.get("library_path") or "")).name
        return f'Video tự quay của kênh: "{title}"'
    if provider == "Provided" and record.get("source_url"):
        return str(record["source_url"])
    return str(record.get("credit") or "").strip()


def _write_credits_file(path: Path, records: dict, *, title: str, engine: str) -> Path:
    """Persist creator, source URL and license details for every reused asset."""
    lines = ["# Credits", "", "## Visual sources", ""]
    has_sources = False
    for scene_index in sorted(records):
        record = records[scene_index] or {}
        provider = str(record.get("provider") or "").strip()
        if not provider:
            continue
        has_sources = True
        credit = _source_credit(record)
        lines.append(f"- Scene {scene_index} — {credit}")
        if record.get("source_url"):
            lines.append(f"  - Source: {record['source_url']}")
        if record.get("creator_url"):
            lines.append(f"  - Creator: {record['creator_url']}")
        if record.get("model"):
            lines.append(f"  - Model: {record['model']}")
        if record.get("license_name") and record.get("license_url"):
            lines.append(f"  - License: {record['license_name']} — {record['license_url']}")
        if record.get("query"):
            lines.append(f"  - Search query: {record['query']}")
    if not has_sources:
        lines.append("- No external visual assets were used.")

    lines.extend(
        [
            "",
            "## Production",
            "",
            f"- Rendered by EmTroLy Video Factory with {engine} engine.",
            f"- Project: {title}",
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


_WORKING_CODEX_KEY = ""


def _clean_codex_key(raw: str) -> str:
    s = str(raw or "").replace("\ufeff", "").strip().strip("\"'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip().strip("\"'").strip()
    if not s or any(ch in s for ch in ("\r", "\n", " ", "\t")):
        return ""
    low = s.lower()
    if low in ("your_key_here", "none", "null") or low.startswith(("sk-your", "${", "{", "<")):
        return ""
    return s


def load_codex_api_keys(preferred: str = "") -> list[str]:
    ordered: list[str] = []

    def _add(raw_val: str) -> None:
        cleaned = _clean_codex_key(raw_val)
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)

    discovered: list[str] = []
    home = Path.home()
    for secret_file in (
        OPENCLAW_DIR / "member-provider.secret",
        home / "openclaw" / "member-provider.secret",
        *[p / "member-provider.secret" for p in sorted(home.glob(".openclaw-member-*"))],
        home / ".openclaw" / "member-provider.secret",
    ):
        try:
            if secret_file.is_file():
                cleaned = _clean_codex_key(secret_file.read_text(encoding="utf-8-sig"))
                if cleaned:
                    discovered.append(cleaned)
        except OSError:
            continue

    auth_files = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        auth_files.append(Path(local_app) / "EmTroLy" / "Codex" / "auth.json")
    auth_files.extend([home / ".emtroly" / "Codex" / "auth.json", home / ".codex" / "auth.json"])
    for af in auth_files:
        try:
            if af.is_file():
                ad = json.loads(af.read_text(encoding="utf-8-sig"))
                if isinstance(ad, dict):
                    cleaned = _clean_codex_key(str(ad.get("OPENAI_API_KEY") or ""))
                    if cleaned:
                        discovered.append(cleaned)
        except (OSError, ValueError, TypeError):
            continue

    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() in ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY"):
                    cleaned = _clean_codex_key(v)
                    if cleaned:
                        discovered.append(cleaned)

    for env_name in ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY"):
        cleaned = _clean_codex_key(os.environ.get(env_name, ""))
        if cleaned:
            discovered.append(cleaned)

    if _WORKING_CODEX_KEY and (_WORKING_CODEX_KEY in discovered or _WORKING_CODEX_KEY == _clean_codex_key(preferred)):
        _add(_WORKING_CODEX_KEY)
    _add(preferred)
    for val in discovered:
        _add(val)
    return ordered


def load_codex_api_key() -> str:
    keys = load_codex_api_keys()
    if keys:
        return keys[0]
    raise RuntimeError("TOKEN_CODEX_API_KEY not found in env or member-provider.secret")


def load_pexels_api_key() -> str:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if key:
        return key
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("PEXELS_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def load_pixabay_api_key() -> str:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if key:
        return key
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith("PIXABAY_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def load_pronunciation_rules():
    if not PRONUNCIATION_FILE.is_file():
        return []
    data = json.loads(PRONUNCIATION_FILE.read_text(encoding="utf-8-sig"))
    rules = sorted(data.get("rules", []), key=lambda r: -len(r["written"]))
    return [(r["written"], r["spoken"]) for r in rules]


def apply_pronunciation(text: str, rules):
    if not rules:
        return text, []
    pattern = re.compile("|".join(rf"(?<![\w.]){re.escape(w)}(?!\w)" for w, _ in rules))
    lookup = dict(rules)
    out, spans, last, pos = [], [], 0, 0
    for m in pattern.finditer(text):
        out.append(text[last:m.start()])
        pos += m.start() - last
        spoken = lookup[m.group(0)]
        spans.append((m.start(), m.end(), pos, pos + len(spoken)))
        out.append(spoken)
        pos += len(spoken)
        last = m.end()
    out.append(text[last:])
    return "".join(out), spans


def restore_display_text(original: str, spoken: str, spans, fragment: str, cursor: int = 0):
    if not spans:
        return fragment, cursor
    at = spoken.find(fragment, cursor)
    if at < 0:
        restored = fragment
        for o0, o1, s0, s1 in spans:
            restored = restored.replace(spoken[s0:s1], original[o0:o1], 1)
        return restored, cursor
    end = at + len(fragment)

    def to_orig(p: int, is_end: bool) -> int:
        delta = 0
        for o0, o1, s0, s1 in spans:
            if s0 <= p < s1 or (is_end and s0 < p <= s1):
                return o1 if is_end else o0
            if p >= s1:
                delta = o1 - s1
        return p + delta

    return original[to_orig(at, False):to_orig(end, True)], end


async def _synth_edge_once(text: str, voice: str, rate: str):
    import edge_tts

    kwargs = {"text": text, "voice": voice, "rate": rate}
    try:
        if "boundary" in inspect.signature(edge_tts.Communicate.__init__).parameters:
            kwargs["boundary"] = "WordBoundary"
    except Exception:
        pass
    comm = edge_tts.Communicate(**kwargs)
    audio_chunks = bytearray()
    cues = []
    async for chunk in comm.stream():
        ctype = chunk.get("type")
        if ctype == "audio":
            audio_chunks.extend(chunk["data"])
        elif ctype in ("SentenceBoundary", "WordBoundary"):
            offset_s = chunk["offset"] / 10_000_000.0
            dur_s = chunk["duration"] / 10_000_000.0
            cue_text = (chunk.get("text") or "").strip()
            if cue_text:
                cues.append((offset_s, offset_s + dur_s, cue_text))
    if not audio_chunks:
        raise RuntimeError("edge-tts returned empty audio")
    return bytes(audio_chunks), cues


def _group_words_into_phrases(word_cues: list, fallback_dur: float, max_words: int = 8) -> list:
    if not word_cues:
        return []
    phrases = []
    cur_words = []
    p_start = word_cues[0][0]
    for idx, (a, b, w) in enumerate(word_cues):
        if cur_words:
            prev_end = cur_words[-1][1]
            pause = a - prev_end
            ends_punct = bool(re.search(r"[.!?,;:…]$", cur_words[-1][2]))
            if pause >= 0.28 or ends_punct or len(cur_words) >= max_words:
                phrases.append((round(p_start, 3), round(max(p_start + 0.08, prev_end), 3), " ".join(x[2] for x in cur_words)))
                cur_words = []
                p_start = a
        cur_words.append((a, b, w))
    if cur_words:
        p_end = max(p_start + 0.08, min(fallback_dur, cur_words[-1][1]))
        phrases.append((round(p_start, 3), round(p_end, 3), " ".join(x[2] for x in cur_words)))
    return phrases


def _derive_word_cues_from_phrases(cues: list) -> list:
    words_out = []
    for a, b, txt in cues or []:
        tokens = [t for t in str(txt or "").split() if t]
        if not tokens:
            continue
        span = max(0.08 * len(tokens), float(b) - float(a))
        weights = [max(1, len(t)) for t in tokens]
        tot_w = max(1, sum(weights))
        cur = float(a)
        for idx, (tok, w) in enumerate(zip(tokens, weights)):
            end = float(b) if idx == len(tokens) - 1 else round(cur + span * w / tot_w, 3)
            words_out.append((round(cur, 3), round(max(cur + 0.06, end), 3), tok))
            cur = end
    return words_out


def _estimate_sentence_cues(text: str, total_dur: float):
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s.strip()] or [text.strip()]
    weights = [max(1, len(s.split())) for s in sentences]
    total_w = sum(weights)
    cursor, cues = 0.0, []
    for idx, (sent, w) in enumerate(zip(sentences, weights)):
        end = total_dur if idx == len(sentences) - 1 else round(cursor + total_dur * w / total_w, 3)
        cues.append((round(cursor, 3), round(max(cursor + 0.1, end), 3), sent))
        cursor = end
    return cues


def _synth_gtts_fallback(spoken: str, dest_mp3: Path):
    from gtts import gTTS

    raw_mp3 = dest_mp3.with_suffix(".gtts_raw.mp3")
    gTTS(text=spoken, lang="vi", slow=False).save(str(raw_mp3))
    ffmpeg = find_bin("ffmpeg")
    # Speed up slightly (1.08x) and normalize to 24kHz mono 64k mp3 for crisp reel pacing
    subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(raw_mp3),
         "-af", "atempo=1.08", "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", str(dest_mp3)],
        check=True, timeout=60, stdin=subprocess.DEVNULL,
    )
    raw_mp3.unlink(missing_ok=True)


def _synth_piper(spoken: str, rate: str, dest_mp3: Path):
    helper = ROOT / "piper_voice.py"
    if not helper.is_file():
        helper = ROOT.parents[2] / "native/skills/core-audio-voice/scripts/piper_voice.py"
    state = Path(os.environ.get("OPENCLAW_STATE_DIR") or os.environ.get("OPENCLAW_ROOT") or ROOT.parent)
    with tempfile.TemporaryDirectory(dir=dest_mp3.parent) as temporary:
        folder = Path(temporary)
        wav = folder / "narration.wav"
        mp3 = folder / "narration.mp3"
        runpy.run_path(str(helper))["synthesize"](spoken, wav, state / "media/piper", rate)
        subprocess.run(
            [find_bin("ffmpeg"), "-nostdin", "-v", "error", "-i", str(wav),
             "-c:a", "libmp3lame", "-q:a", "2", str(mp3)],
            check=True, timeout=60,
        )
        mp3.replace(dest_mp3)


def _synth_voice_impl(text: str, voice: str, rate: str, rules, dest_mp3: Path, dest_srt: Path, return_words: bool = False):
    """Synthesize ONE continuous audio track + SRT + word timings using a single consistent voice."""
    spoken, spans = apply_pronunciation(text, rules)
    cache_key = sha256_bytes(json.dumps(["tts-v4-single-words", text, spoken, voice, rate], sort_keys=True).encode("utf-8"))
    c_mp3 = CACHE_DIR / "tts" / f"{cache_key}.mp3"
    c_json = CACHE_DIR / "tts" / f"{cache_key}.json"
    c_mp3.parent.mkdir(parents=True, exist_ok=True)

    if c_mp3.is_file() and c_json.is_file():
        meta = json.loads(c_json.read_text(encoding="utf-8"))
        shutil.copy2(c_mp3, dest_mp3)
        cues = [tuple(c) for c in meta["cues"]]
        word_cues = [tuple(c) for c in (meta.get("word_cues") or _derive_word_cues_from_phrases(cues))]
    elif voice == DEFAULT_VOICE:
        _synth_piper(spoken, rate, c_mp3)
        dur = media_duration(c_mp3)
        cues = _estimate_sentence_cues(text, dur)
        word_cues = _derive_word_cues_from_phrases(cues)
        meta = {"duration": dur, "cues": cues, "word_cues": word_cues, "voice": voice,
                "rate": rate, "engine": "piper"}
        c_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.copy2(c_mp3, dest_mp3)
    else:
        audio_bytes, raw_cues, engine_used = None, None, "edge-tts"
        for attempt in range(3):
            try:
                audio_bytes, raw_cues = asyncio.run(_synth_edge_once(spoken, voice, rate))
                break
            except Exception:
                if attempt < 2:
                    time.sleep(1.5)

        if audio_bytes is not None:
            c_mp3.write_bytes(audio_bytes)
            dur = media_duration(c_mp3)
            mapped_raw = []
            cursor = 0
            for a, b, frag in (raw_cues or []):
                shown, cursor = restore_display_text(text, spoken, spans, frag, cursor)
                mapped_raw.append((round(a, 3), round(min(b, dur), 3), shown))

            # Detect whether mapped_raw contains WordBoundary tokens or SentenceBoundary cues
            looks_like_words = bool(mapped_raw) and len(mapped_raw) >= 4 and max(len(t.split()) for _, _, t in mapped_raw) <= 2
            if looks_like_words:
                word_cues = mapped_raw
                cues = _group_words_into_phrases(word_cues, dur)
            else:
                cues = mapped_raw
                if not cues:
                    cues = _estimate_sentence_cues(text, dur)
                word_cues = _derive_word_cues_from_phrases(cues)

            for i in range(len(cues) - 1):
                a, b, t = cues[i]
                na = cues[i + 1][0]
                if b > na:
                    cues[i] = (a, max(a + 0.05, na), t)
        else:
            # Automatic fallback to gTTS for the whole narration at once (still 1 single uniform voiceover file)
            engine_used = "gtts"
            _synth_gtts_fallback(spoken, c_mp3)
            dur = media_duration(c_mp3)
            cues = _estimate_sentence_cues(text, dur)
            word_cues = _derive_word_cues_from_phrases(cues)

        meta = {"duration": dur, "cues": cues, "word_cues": word_cues, "voice": voice, "rate": rate, "engine": engine_used}
        c_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.copy2(c_mp3, dest_mp3)

    # Write SRT
    def fmt_srt(sec: float) -> str:
        ms = int(round(max(0.0, sec) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    srt_blocks = [
        f"{idx}\n{fmt_srt(a)} --> {fmt_srt(b)}\n{t}"
        for idx, (a, b, t) in enumerate(cues, 1)
    ]
    dest_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
    if return_words:
        return float(meta["duration"]), cues, word_cues
    return float(meta["duration"]), cues


def synth_narration_voice(text: str, voice: str, rate: str, rules, dest_mp3: Path, dest_srt: Path):
    return _synth_voice_impl(text, voice, rate, rules, dest_mp3, dest_srt, return_words=False)


def synth_narration_voice_rich(text: str, voice: str, rate: str, rules, dest_mp3: Path, dest_srt: Path):
    return _synth_voice_impl(text, voice, rate, rules, dest_mp3, dest_srt, return_words=True)


def synth_scene_voice(text: str, voice: str, rate: str, rules, dest_mp3: Path, dest_srt: Path):
    return _synth_voice_impl(text, voice, rate, rules, dest_mp3, dest_srt)


def _compose_full_narration(script: dict, scenes: list) -> tuple[str, list]:
    """Build ONE narration script string and character spans across scenes."""
    top_narration = str(script.get("voiceover") or script.get("narration") or "").strip()
    pieces = []
    spans = []
    cursor = 0
    for idx, sc in enumerate(scenes, 1):
        vtext = str(sc.get("voice") or "").strip()
        if not vtext:
            if top_narration:
                # Split narration fallback weights evenly when only top-level narration is supplied
                spans.append((0, len(top_narration), max(1, len(str(sc.get("text") or "x").split()))))
                continue
            raise ValueError(f"Scene {idx} missing 'voice'")
        piece = vtext if re.search(r"[.!?…,;:]$", vtext) else (vtext + ".")
        if pieces:
            cursor += 1  # space separator
        start = cursor
        end = start + len(piece)
        pieces.append(piece)
        spans.append((start, end, max(1, len(piece.split()))))
        cursor = end

    if pieces:
        return " ".join(pieces), spans
    return top_narration, spans


def _align_scenes_to_single_audio(full_text: str, scene_spans: list, scenes: list, audio_dur: float, cues: list, planned_total: float = 0.0) -> tuple[list, float]:
    """Compute seamless visual scene cut boundaries synchronized to ONE continuous audio track."""
    n = len(scenes)
    audio_dur = max(0.5, float(audio_dur))
    anchors: list = [None] * (n + 1)
    anchors[0] = 0.0
    anchors[n] = audio_dur

    if n > 1 and full_text and len(scene_spans) == n and all(scene_spans[i][1] <= scene_spans[i + 1][0] for i in range(n - 1)):
        search_pos = 0
        for a, _b, ctext in cues:
            clean = (ctext or "").strip()
            if not clean:
                continue
            pos = full_text.find(clean, search_pos)
            match_len = len(clean)
            if pos < 0:
                first_tok = clean.split()[0]
                pos = full_text.find(first_tok, search_pos)
                match_len = len(first_tok)
            if pos < 0:
                continue
            for idx, (s0, s1, _w) in enumerate(scene_spans):
                if s0 <= pos < s1 or (pos < s0 and idx == 0):
                    if idx > 0 and anchors[idx] is None:
                        anchors[idx] = round(max(0.0, min(audio_dur, float(a))), 3)
                    break
            search_pos = max(search_pos, pos + match_len)

    # Interpolate any missing intermediate scene boundaries using word weights
    i = 0
    while i < n:
        if anchors[i] is None:
            prev_idx = i - 1
            while prev_idx > 0 and anchors[prev_idx] is None:
                prev_idx -= 1
            next_idx = i + 1
            while next_idx < n and anchors[next_idx] is None:
                next_idx += 1
            t_start = float(anchors[prev_idx])
            t_end = max(t_start, float(anchors[next_idx]))
            weights = [scene_spans[k][2] if k < len(scene_spans) else 1 for k in range(prev_idx, next_idx)]
            total_w = max(1, sum(weights))
            acc = 0
            for offset, k in enumerate(range(prev_idx + 1, next_idx)):
                acc += weights[offset]
                anchors[k] = round(t_start + (t_end - t_start) * acc / total_w, 3)
        i += 1

    # Guarantee monotonic positive transitions while preserving total audio duration
    min_seg = min(0.4, audio_dur / max(1, n) * 0.5)
    for k in range(1, n):
        max_allowed = max(anchors[k - 1] + min_seg, audio_dur - (n - k) * min_seg)
        anchors[k] = round(min(max_allowed, max(anchors[k], anchors[k - 1] + min_seg)), 3)

    total_duration = round(max(audio_dur + SCENE_PAD_S, planned_total, 2.5), 3)
    anchors[n] = total_duration

    timeline = []
    for idx, sc in enumerate(scenes, 1):
        sc_start = round(float(anchors[idx - 1]), 3)
        sc_end = round(float(anchors[idx]), 3)
        sc_dur = round(max(0.4, sc_end - sc_start), 3)
        timeline.append({
            "index": idx,
            "scene": sc,
            "start": sc_start,
            "duration": sc_dur,
        })
    return timeline, total_duration


def generate_ai_image(prompt: str, dest_png: Path, api_key: str, preset: dict) -> Path:
    img_size = preset["img_size"]
    style_suffix = (
        f" Photorealistic, natural light, real Vietnamese people where relevant, "
        f"documentary photo style, {preset['comp_desc']}, no text, no logo, no watermark."
    )
    cache_key = sha256_bytes(json.dumps(["img-v2", IMAGE_MODEL, img_size, prompt], sort_keys=True).encode("utf-8"))
    cached = CACHE_DIR / "images" / f"{cache_key}.png"
    cached.parent.mkdir(parents=True, exist_ok=True)
    if cached.is_file() and cached.stat().st_size > 10000:
        shutil.copy2(cached, dest_png)
        return dest_png

    body = json.dumps({
        "model": IMAGE_API_MODEL,
        "prompt": prompt + style_suffix,
        "size": img_size,
        "n": 1,
    }).encode("utf-8")

    global _WORKING_CODEX_KEY
    candidate_keys = load_codex_api_keys(api_key)
    if not candidate_keys:
        raise RuntimeError("TOKEN_CODEX_API_KEY not found in env or member-provider.secret")
    last_err = None
    for key_idx, cand_key in enumerate(candidate_keys):
        has_more_keys = key_idx + 1 < len(candidate_keys)
        for attempt in range(5):
            wait_override = 0.0
            try:
                with _AI_IMAGE_SEM:
                    with _AI_IMAGE_RATE_LOCK:
                        now = time.monotonic()
                        gap = 1.25 - (now - _AI_IMAGE_LAST_REQ[0])
                        if gap > 0:
                            time.sleep(gap)
                        _AI_IMAGE_LAST_REQ[0] = time.monotonic()
                    req = urllib.request.Request(
                        IMAGE_URL,
                        data=body,
                        headers={
                            "Authorization": f"Bearer {cand_key}",
                            "Content-Type": "application/json",
                            "User-Agent": "OpenClawVideoFactory/1.0",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=300) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    item = data["data"][0]
                    if item.get("b64_json"):
                        raw = base64.b64decode(item["b64_json"])
                    else:
                        img_req = urllib.request.Request(item["url"], headers={"User-Agent": "OpenClawVideoFactory/1.0"})
                        with urllib.request.urlopen(img_req, timeout=120) as img_resp:
                            raw = img_resp.read()
                if len(raw) < 10000:
                    raise ValueError("Generated image too small")
                _WORKING_CODEX_KEY = cand_key
                cached.write_bytes(raw)
                shutil.copy2(cached, dest_png)
                return dest_png
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:400]
                except Exception:
                    pass
                last_err = RuntimeError(f"HTTP {exc.code}: {err_body or exc.reason}")
                if exc.code in (401, 403):
                    if _WORKING_CODEX_KEY == cand_key:
                        _WORKING_CODEX_KEY = ""
                    break
                if exc.code == 400:
                    has_more_keys = False
                    break
                wait_override = _parse_retry_wait_seconds(err_body, getattr(exc, "headers", None), attempt)
            except Exception as exc:
                last_err = exc
                wait_override = min(35.0, 4.0 + 4.0 * attempt)
            if attempt < 4:
                time.sleep(wait_override)
        if not has_more_keys:
            break

    # Graceful studio backdrop fallback on prolonged upstream outage (not written to cache so next run retries AI)
    if last_err is not None and not str(last_err).startswith(("HTTP 401", "HTTP 403")):
        try:
            return _synthesize_studio_fallback_png(dest_png, img_size)
        except Exception:
            pass
    raise RuntimeError(f"AI image generation failed: {last_err}")


_AI_IMAGE_SEM = threading.Semaphore(2)
_AI_IMAGE_RATE_LOCK = threading.Lock()
_AI_IMAGE_LAST_REQ = [0.0]
_RESET_AFTER_RE = re.compile(r"reset\s+after\s+(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)


def _parse_retry_wait_seconds(err_body: str, headers, attempt: int) -> float:
    parsed = 0.0
    m = _RESET_AFTER_RE.search(err_body or "")
    if m:
        try:
            parsed = float(m.group(1))
        except ValueError:
            parsed = 0.0
    if headers is not None:
        ra = headers.get("Retry-After")
        if ra:
            try:
                parsed = max(parsed, float(ra))
            except ValueError:
                pass
    base = 5.0 + 5.0 * attempt
    return min(45.0, max(base, parsed + 2.5 if parsed > 0 else base))


def _synthesize_studio_fallback_png(dest_png: Path, img_size: str) -> Path:
    parts = (img_size or "1024x1536").lower().split("x", 1)
    w = int(parts[0]) if len(parts) == 2 and parts[0].isdigit() else 1024
    h = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 1536
    ffmpeg = find_bin("ffmpeg")
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        "geq="
        f"r='clip(10 + 26*(1-Y/{h}) + 18*exp(-((X-{w}*0.78)^2+(Y-{h}*0.22)^2)/(2*({min(w,h)}*0.38)^2)),0,255)':"
        f"g='clip(24 + 48*(1-Y/{h}) + 28*exp(-((X-{w}*0.24)^2+(Y-{h}*0.30)^2)/(2*({min(w,h)}*0.42)^2)),0,255)':"
        f"b='clip(38 + 68*(1-Y/{h}) + 22*exp(-((X-{w}*0.24)^2+(Y-{h}*0.30)^2)/(2*({min(w,h)}*0.42)^2)),0,255)',"
        "noise=alls=4:allf=t"
    )
    subprocess.run(
        [
            ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=0x0b1d2a:s={w}x{h}:d=1",
            "-vf", vf, "-frames:v", "1", "-update", "1", str(dest_png),
        ],
        check=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    return dest_png


def fetch_pixabay_clip(
    query: str,
    seconds: float,
    dest_mp4: Path,
    api_key: str,
    preset: dict,
    metadata: dict | None = None,
) -> Path:
    """Fetch HD video from Pixabay Videos API; fall back to Pixabay photo -> Ken Burns clip."""
    if not api_key:
        raise RuntimeError("PIXABAY_API_KEY not set in video-factory/.env")
    w, h = preset["width"], preset["height"]
    q = urllib.parse.quote(query)
    # 1) Try Pixabay Videos API
    vid_url = f"https://pixabay.com/api/videos/?key={urllib.parse.quote(api_key)}&q={q}&per_page=10&safesearch=true"
    req = urllib.request.Request(vid_url, headers={"User-Agent": "OpenClawVideoFactory/1.0"})
    hits = []
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            hits = json.loads(resp.read().decode("utf-8")).get("hits") or []
    except Exception:
        hits = []

    chosen_url = ""
    if hits:
        long_hits = [x for x in hits if float(x.get("duration", 0)) >= seconds] or hits
        for item in long_hits:
            vids = item.get("videos") or {}
            for tier in ("large", "medium", "small"):
                u = (vids.get(tier) or {}).get("url")
                if u:
                    chosen_url = u
                    break
            if chosen_url:
                break

    if chosen_url:
        selected = {}
        for candidate in long_hits:
            candidate_videos = candidate.get("videos") or {}
            if any((candidate_videos.get(tier) or {}).get("url") == chosen_url for tier in ("large", "medium", "small")):
                selected = candidate
                break
        if metadata is not None:
            metadata.update(
                {
                    "provider": "Pixabay",
                    "media_type": "video",
                    "asset_id": str(selected.get("id") or ""),
                    "title": str(selected.get("tags") or f"Pixabay video {selected.get('id') or ''}").strip(),
                    "creator": str(selected.get("user") or "").strip(),
                    "creator_url": str(selected.get("userImageURL") or "").strip(),
                    "source_url": str(selected.get("pageURL") or "").strip(),
                    "license_name": "Pixabay Content License",
                    "license_url": PIXABAY_LICENSE_URL,
                    "query": query,
                }
            )
        raw_mp4 = dest_mp4.with_suffix(".raw.mp4")
        req_dl = urllib.request.Request(chosen_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req_dl, timeout=120) as resp, raw_mp4.open("wb") as f:
            shutil.copyfileobj(resp, f)
        ffmpeg = find_bin("ffmpeg")
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},fps=30,format=yuv420p"
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y", "-stream_loop", "-1",
             "-i", str(raw_mp4), "-t", f"{seconds + 0.65:.3f}", "-vf", vf,
             "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-an", "-movflags", "+faststart", str(dest_mp4)],
            check=True, timeout=180, stdin=subprocess.DEVNULL,
        )
        raw_mp4.unlink(missing_ok=True)
        return dest_mp4

    # 2) Fallback: Pixabay Photos API -> smooth Ken Burns clip
    orient = preset["pixabay_orient"]
    img_url = f"https://pixabay.com/api/?key={urllib.parse.quote(api_key)}&q={q}&image_type=photo&orientation={orient}&per_page=10&safesearch=true"
    req_img = urllib.request.Request(img_url, headers={"User-Agent": "OpenClawVideoFactory/1.0"})
    with urllib.request.urlopen(req_img, timeout=45) as resp:
        img_hits = json.loads(resp.read().decode("utf-8")).get("hits") or []
    if not img_hits:
        raise RuntimeError(f"No Pixabay videos or photos found for query: {query}")
    photo = img_hits[0]
    if metadata is not None:
        metadata.update(
            {
                "provider": "Pixabay",
                "media_type": "photo",
                "asset_id": str(photo.get("id") or ""),
                "title": str(photo.get("tags") or f"Pixabay photo {photo.get('id') or ''}").strip(),
                "creator": str(photo.get("user") or "").strip(),
                "creator_url": str(photo.get("userImageURL") or "").strip(),
                "source_url": str(photo.get("pageURL") or "").strip(),
                "license_name": "Pixabay Content License",
                "license_url": PIXABAY_LICENSE_URL,
                "query": query,
            }
        )
    photo_link = photo.get("largeImageURL") or photo.get("webformatURL")
    raw_img = dest_mp4.with_suffix(".jpg")
    req_p = urllib.request.Request(photo_link, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req_p, timeout=60) as resp, raw_img.open("wb") as f:
        shutil.copyfileobj(resp, f)
    image_to_clip(raw_img, seconds, dest_mp4, preset)
    raw_img.unlink(missing_ok=True)
    return dest_mp4


def fetch_pexels_clip(
    query: str,
    seconds: float,
    dest_mp4: Path,
    api_key: str,
    preset: dict,
    metadata: dict | None = None,
) -> Path:
    if not api_key:
        raise RuntimeError("PEXELS_API_KEY not set in video-factory/.env")
    w, h = preset["width"], preset["height"]
    orient = preset["pexels_orient"]
    url = f"https://api.pexels.com/videos/search?query={urllib.parse.quote(query)}&orientation={orient}&per_page=10"
    req = urllib.request.Request(url, headers={"Authorization": api_key, "User-Agent": "OpenClawVideoFactory/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    videos = [v for v in data.get("videos", []) if float(v.get("duration", 0)) >= seconds] or data.get("videos", [])
    if not videos:
        raise RuntimeError(f"No Pexels videos found for query: {query}")
    video = videos[0]
    if metadata is not None:
        user = video.get("user") or {}
        video_id = str(video.get("id") or "")
        metadata.update(
            {
                "provider": "Pexels",
                "media_type": "video",
                "asset_id": video_id,
                "title": str(video.get("title") or f"Pexels video {video_id}").strip(),
                "creator": str(user.get("name") or "").strip(),
                "creator_url": str(user.get("url") or "").strip(),
                "source_url": str(video.get("url") or f"https://www.pexels.com/video/{video_id}/").strip(),
                "license_name": "Pexels License",
                "license_url": PEXELS_LICENSE_URL,
                "query": query,
            }
        )
    files = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width")]
    if not files:
        raise RuntimeError(f"Pexels returned no downloadable MP4 for query: {query}")
    files.sort(key=lambda f: (f["width"] < w or f["height"] < h, abs(f["width"] * f["height"] - w * h)))
    chosen = files[0]
    raw_mp4 = dest_mp4.with_suffix(".raw.mp4")
    req_dl = urllib.request.Request(chosen["link"], headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req_dl, timeout=120) as resp, raw_mp4.open("wb") as f:
        shutil.copyfileobj(resp, f)
    ffmpeg = find_bin("ffmpeg")
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h},fps=30,format=yuv420p"
    subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y", "-stream_loop", "-1",
         "-i", str(raw_mp4), "-t", f"{seconds + 0.65:.3f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-an", "-movflags", "+faststart", str(dest_mp4)],
        check=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    raw_mp4.unlink(missing_ok=True)
    return dest_mp4


MOTION_STYLES = ("zoom_in", "pan_right", "zoom_out", "pan_left")


def image_to_clip(src_img: Path, seconds: float, dest_mp4: Path, preset: dict, motion_style: str = "zoom_in") -> Path:
    ffmpeg = find_bin("ffmpeg")
    w, h = preset["width"], preset["height"]
    sw, sh = int(round(w * 1.14)), int(round(h * 1.14))
    clip_sec = seconds + 0.65
    frames = max(30, int(round(clip_sec * 30)))
    if motion_style == "zoom_out":
        zp = f"zoompan=z='if(eq(on,1),1.09,max(1.0,zoom-0.00045))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30"
    elif motion_style == "pan_right":
        zp = f"zoompan=z='1.07':x='(iw-iw/zoom)*on/{max(1, frames)}':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30"
    elif motion_style == "pan_left":
        zp = f"zoompan=z='1.07':x='(iw-iw/zoom)*(1-on/{max(1, frames)})':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30"
    else:
        zp = f"zoompan=z='min(zoom+0.0005,1.09)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30"
    vf = (
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=bicubic,"
        f"crop={sw}:{sh},{zp},format=yuv420p"
    )
    cmd = [
        ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
        "-i", str(src_img), "-t", f"{clip_sec:.3f}", "-vf", vf,
        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-an", "-movflags", "+faststart",
        str(dest_mp4),
    ]
    subprocess.run(cmd, check=True, timeout=180, stdin=subprocess.DEVNULL)
    return dest_mp4


VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


def discover_recent_telegram_videos(max_age_seconds: int = 2700) -> list[str]:
    """Locate self-recorded videos recently sent into Telegram (inbound media & plugin contexts)."""
    now = time.time()
    found: dict[str, float] = {}
    inbound_dirs = [
        OPENCLAW_DIR / "media" / "inbound",
        Path.home() / "openclaw" / "media" / "inbound",
        Path.home() / ".openclaw" / "media" / "inbound",
        *[p / "media" / "inbound" for p in sorted(Path.home().glob(".openclaw-member-*"))],
    ]
    for d in inbound_dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            try:
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                    st = f.stat()
                    fresh_ts = max(st.st_mtime, getattr(st, "st_ctime", 0.0))
                    if st.st_size >= 8192 and (now - fresh_ts) <= max_age_seconds:
                        rp = str(f.resolve())
                        found[rp] = max(found.get(rp, 0.0), fresh_ts)
            except OSError:
                continue

    for state_base in (OPENCLAW_DIR, Path.home() / "openclaw", Path.home() / ".openclaw"):
        unified_file = state_base / "unified-app-context.json"
        if unified_file.is_file():
            try:
                u_doc = json.loads(unified_file.read_text(encoding="utf-8-sig"))
                for sess in (u_doc.get("sessions") or {}).values():
                    if not isinstance(sess, dict):
                        continue
                    for item in (sess.get("clips") or []):
                        p_str = item.get("path") if isinstance(item, dict) else str(item or "")
                        exp_ms = float(item.get("expires") or 0) if isinstance(item, dict) else (now + 600) * 1000
                        if p_str and exp_ms > now * 1000:
                            cand = Path(p_str).expanduser()
                            if cand.is_file() and cand.suffix.lower() in VIDEO_EXTS and cand.stat().st_size >= 8192:
                                rp = str(cand.resolve())
                                found[rp] = max(found.get(rp, 0.0), cand.stat().st_mtime)
            except Exception:
                pass
        for sub in ("openmontage-video", "phongbanai-video"):
            ctx_dir = state_base / sub
            if not ctx_dir.is_dir():
                continue
            for ctx_file in ctx_dir.glob("*.context.json"):
                try:
                    data = json.loads(ctx_file.read_text(encoding="utf-8-sig"))
                    for item in (data.get("clips") or data.get("videos") or []):
                        p_str = item.get("path") if isinstance(item, dict) else str(item or "")
                        exp_ms = float(item.get("expires") or 0) if isinstance(item, dict) else (now + 600) * 1000
                        if p_str and exp_ms > now * 1000:
                            cand = Path(p_str).expanduser()
                            if cand.is_file() and cand.suffix.lower() in VIDEO_EXTS and cand.stat().st_size >= 8192:
                                rp = str(cand.resolve())
                                found[rp] = max(found.get(rp, 0.0), cand.stat().st_mtime)
                except Exception:
                    continue

    return [p for p, _ in sorted(found.items(), key=lambda kv: kv[1])]


def _resolve_priority_user_videos(script: dict) -> list[Path]:
    """Resolve user-provided / Telegram self-recorded videos prioritized over AI stills."""
    raw_list: list[str] = []
    for key in ("source_videos", "user_videos", "telegram_videos"):
        val = script.get(key)
        if isinstance(val, list):
            raw_list.extend(str(x).strip() for x in val if str(x or "").strip())
        elif isinstance(val, str) and val.strip():
            raw_list.append(val.strip())
    for single_key in ("source_video", "user_video"):
        val = str(script.get(single_key) or "").strip()
        if val:
            raw_list.append(val)

    if not raw_list and (
        script.get("prefer_telegram_video") is True
        or os.environ.get("VIDEO_FACTORY_PREFER_TELEGRAM_VIDEO") == "1"
    ):
        raw_list.extend(discover_recent_telegram_videos())

    resolved: list[Path] = []
    seen: set[str] = set()
    for raw in raw_list:
        p = Path(raw).expanduser()
        if not p.is_file():
            continue
        rp = p.resolve()
        key_s = str(rp).lower() if os.name == "nt" else str(rp)
        if key_s not in seen:
            seen.add(key_s)
            resolved.append(rp)
    return resolved


def _apply_user_video_priority_to_scenes(script: dict, scenes: list) -> list[Path]:
    """Ensure user self-recorded videos take #1 priority across scenes unless explicitly overridden."""
    priority_videos = _resolve_priority_user_videos(script)
    if priority_videos:
        n_vids = len(priority_videos)
        n_scenes = max(1, len(scenes))
        for idx, sc in enumerate(scenes):
            if not isinstance(sc, dict):
                continue
            if sc.get("use_ai_broll") is True or str(sc.get("image") or "").strip():
                continue
            if not str(sc.get("video") or sc.get("local_video") or "").strip():
                vid_idx = min(n_vids - 1, (idx * n_vids) // n_scenes)
                sc["video"] = str(priority_videos[vid_idx])
    else:
        for sc in scenes:
            if isinstance(sc, dict):
                v = str(sc.get("video") or sc.get("local_video") or "").strip()
                if v:
                    p = Path(v).expanduser()
                    if p.is_file():
                        rp = p.resolve()
                        if rp not in priority_videos:
                            priority_videos.append(rp)
    return priority_videos


def _scene_library_query(scene: dict) -> str:
    for key in ("library_query", "search_text"):
        val = str(scene.get(key) or "").strip()
        if val:
            return val
    return str(scene.get("voice") or scene.get("text") or "").strip()


def _scene_need_seconds(scene: dict) -> float:
    try:
        explicit = float(scene.get("duration") or 0.0)
    except (TypeError, ValueError):
        explicit = 0.0
    if explicit > 0:
        return explicit
    words = len(str(scene.get("voice") or scene.get("text") or "").split())
    return max(2.0, round(words / 4.6, 2)) if words else 0.0


def _segment_start_for(record: dict, query: str, needed: float) -> float | None:
    """Return the moment inside a clip whose speech matches the scene query."""
    try:
        from video_library import _tokens
    except ImportError:
        return None
    want = set(_tokens(query))
    segments = record.get("segments") or []
    if not want or not segments:
        return None
    duration = float(record.get("duration") or 0.0)
    best: tuple[int, float] | None = None
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        hit = want & set(_tokens(str(seg.get("text") or "")))
        if not hit:
            continue
        start = max(0.0, float(seg.get("start") or 0.0))
        if duration > 0 and needed > 0 and start + needed > duration:
            continue
        if best is None or len(hit) > best[0]:
            best = (len(hit), start)
    return best[1] if best else None


def _apply_video_library_selection(script: dict, scenes: list) -> dict[int, dict]:
    """Pick matching clips from the owner's indexed self-recorded video library.

    An explicit ``video``/``image``/``image_prompt`` stays authoritative unless
    the scene sets ``prefer_library``. ``video_library.auto_select`` derives a
    search query from the scene narration; ``library_query`` overrides it.
    """
    raw_cfg = script.get("video_library")
    if raw_cfg is False:
        return {}
    cfg = dict(raw_cfg) if isinstance(raw_cfg, dict) else {}
    auto_select = bool(
        cfg.get("auto_select") is True
        or script.get("use_video_library") is True
        or os.environ.get("VIDEO_LIBRARY_AUTO") == "1"
    )
    if not auto_select and not any(
        str(sc.get("library_query") or "").strip()
        for sc in scenes
        if isinstance(sc, dict)
    ):
        return {}

    try:
        from video_library import build_index, default_library_dir, search_index
    except ImportError:
        return {}

    raw_dir = str(cfg.get("directory") or cfg.get("dir") or "").strip()
    library_dir = Path(raw_dir).expanduser().resolve() if raw_dir else default_library_dir()
    if not library_dir.is_dir():
        print(f"video_library: thư mục kho video chưa có: {library_dir}", file=sys.stderr)
        return {}

    transcribe = bool(cfg.get("transcribe")) or os.environ.get("VIDEO_LIBRARY_TRANSCRIBE") == "1"
    try:
        index = build_index(
            library_dir,
            transcribe=transcribe,
            model_size=str(cfg.get("model") or "small"),
            force=bool(cfg.get("reindex")),
        )
    except (OSError, ValueError, TypeError) as exc:
        print(f"video_library: bỏ qua kho video (lỗi index: {exc})", file=sys.stderr)
        return {}

    selected: dict[int, dict] = {}
    used: set[str] = set()
    limit = max(3, int(cfg.get("candidate_limit") or 6))
    for idx, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict):
            continue
        has_explicit_visual = bool(
            str(scene.get("video") or scene.get("local_video") or "").strip()
            or str(scene.get("image") or "").strip()
            or str(scene.get("image_prompt") or "").strip()
            or str(scene.get("pexels_query") or scene.get("pixabay_query") or "").strip()
        )
        if has_explicit_visual and not scene.get("prefer_library"):
            continue
        query = _scene_library_query(scene) if (auto_select or scene.get("library_query")) else ""
        if not query:
            continue
        needed = _scene_need_seconds(scene)
        min_dur = float(scene.get("min_clip_duration") or cfg.get("min_clip_duration") or 0.0)
        if not min_dur and needed:
            # Short b-roll is acceptable: prepare_local_video trims or loops it.
            min_dur = round(needed * 0.55, 2)
        matches = search_index(index, query, limit=limit, min_duration=min_dur)
        if not matches and min_dur:
            matches = search_index(index, query, limit=limit)
        fresh = [m for m in matches if str(m.get("path") or "").lower() not in used]
        record = (fresh or matches or [None])[0]
        if not record:
            continue
        path = Path(str(record.get("path") or "")).expanduser()
        if not path.is_file():
            continue
        scene["video"] = str(path.resolve())
        start = _segment_start_for(record, query, needed)
        if start is not None and scene.get("clip_start") is None:
            scene["clip_start"] = round(start, 3)
        used.add(str(path.resolve()).lower())
        selected[idx] = {
            "provider": "Self-recorded library",
            "title": path.name,
            "library_query": query,
            "library_path": str(path.resolve()),
            "transcript": str(record.get("transcript") or ""),
        }
    if selected:
        print(
            f"video_library: chọn {len(selected)}/{len(scenes)} cảnh từ kho tự quay ({library_dir})",
            file=sys.stderr,
        )
    return selected


def _probe_video_geometry(src_vid: Path) -> dict:
    """Return rotation-corrected width, height, duration, and audio presence."""
    out = {"width": 1080, "height": 1920, "duration": 0.0, "has_audio": False}
    try:
        info = ffprobe_info(src_vid)
        out["duration"] = max(0.0, float((info.get("format") or {}).get("duration") or 0.0))
        got_video = False
        for st in info.get("streams") or []:
            if st.get("codec_type") == "video" and not got_video:
                got_video = True
                w = int(st.get("width") or 1080)
                h = int(st.get("height") or 1920)
                rot = 0
                for sd in st.get("side_data_list") or []:
                    if isinstance(sd, dict) and "rotation" in sd:
                        rot = abs(int(float(sd["rotation"])))
                tags_rot = (st.get("tags") or {}).get("rotate")
                if tags_rot:
                    rot = abs(int(float(tags_rot)))
                if rot in (90, 270):
                    w, h = h, w
                out["width"] = w
                out["height"] = h
            elif st.get("codec_type") == "audio":
                out["has_audio"] = True
    except Exception:
        pass
    return out


def _plan_local_video_slices(timeline: list) -> dict[int, float]:
    """Assign progressive, non-repeating start offsets when scenes share a self-recorded video."""
    by_video: dict[str, list[dict]] = {}
    for item in timeline:
        sc = item["scene"]
        raw_v = str(sc.get("video") or sc.get("local_video") or "").strip()
        if not raw_v or sc.get("clip_start") is not None:
            continue
        p = Path(raw_v).expanduser()
        key = str(p.resolve()) if p.exists() else raw_v
        by_video.setdefault(key, []).append(item)

    offsets: dict[int, float] = {}
    for key, items in by_video.items():
        p = Path(key)
        meta = _probe_video_geometry(p) if p.is_file() else {"duration": 0.0}
        src_dur = float(meta.get("duration") or 0.0)
        count = len(items)
        if src_dur <= 1.2:
            for it in items:
                offsets[it["index"]] = 0.0
            continue
        if count == 1:
            need = float(items[0]["duration"]) + 0.65
            offsets[items[0]["index"]] = round(0.18 if src_dur > need + 0.6 else 0.0, 3)
            continue
        margin = 0.15 if src_dur > 4.0 else 0.0
        last_need = float(items[-1]["duration"]) + 0.5
        usable_span = max(0.0, src_dur - margin - last_need)
        if usable_span >= 0.8:
            for pos, it in enumerate(items):
                offsets[it["index"]] = round(margin + (usable_span * pos) / max(1, count - 1), 3)
        else:
            cursor = 0.0
            for it in items:
                offsets[it["index"]] = round(cursor % max(0.5, src_dur), 3)
                cursor += float(it["duration"])
    return offsets


def _proofread_word_cues_with_codex(word_cues: list, hint_text: str) -> list:
    """Fix Vietnamese ASR homophone typos 1:1 by index using Codex so karaoke captions are 100% accurate."""
    if not word_cues:
        return word_cues
    try:
        api_key = load_codex_api_key()
    except Exception:
        return word_cues
    if not api_key:
        return word_cues

    indexed = [f"{i}:{w[2]}" for i, w in enumerate(word_cues[:260])]
    sys_prompt = (
        "You are a Vietnamese broadcast subtitle proofreader fixing Whisper speech-to-text phonetic typos "
        "(e.g. 'trở lý ai'->'trợ lý AI', 'Mẹ một'->'Mẹo một', 'mặc môn từ'->'bằng ngôn từ', 'trong lận'->'trong lần'). "
        "Given indexed tokens `index:token` and reference context, output ONLY JSON `{\"fixes\": {\"index\": \"corrected_token\"}}`. "
        "Keep 1-to-1 correspondence per index, preserve trailing punctuation, never merge/split tokens, and capitalize AI, ChatGPT, API, KPI, CSKH."
    )
    body = json.dumps({
        "model": "gpt-6.2-astra",
        "temperature": 0,
        "max_tokens": 2500,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps({"reference": hint_text[:700], "tokens": " ".join(indexed)}, ensure_ascii=False)},
        ],
    }).encode("utf-8")
    candidate_keys = load_codex_api_keys(api_key)
    for cand_key in candidate_keys:
        try:
            req = urllib.request.Request(
                "https://codex.anhlaptrinh.vn/v1/chat/completions",
                data=body,
                headers={"Authorization": f"Bearer {cand_key}", "Content-Type": "application/json", "User-Agent": "OpenClawVideoFactory/2.0"},
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                res_json = json.loads(resp.read().decode("utf-8"))
            txt = str(((res_json.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I)
            bs, be = txt.find("{"), txt.rfind("}")
            if bs >= 0 and be > bs:
                fixes = ( _repair_mojibake_tree(json.loads(txt[bs : be + 1])) or {} ).get("fixes")
                if isinstance(fixes, dict) and fixes:
                    out = list(word_cues)
                    for k_idx, new_tok in fixes.items():
                        idx = int(k_idx) if str(k_idx).isdigit() else -1
                        clean_tok = _polish_vietnamese_sub_text(str(new_tok or "").strip())
                        if 0 <= idx < len(out) and clean_tok and len(clean_tok.split()) <= 2:
                            out[idx] = (out[idx][0], out[idx][1], clean_tok)
                    return out
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                continue
            break
        except Exception:
            break
    return word_cues


def _polish_vietnamese_sub_text(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"\btrở\s+lý\b", "trợ lý", text, flags=re.IGNORECASE)
    for pat, rep in (
        (r"\bai\b", "AI"),
        (r"\bchatgpt\b", "ChatGPT"),
        (r"\bapi\b", "API"),
        (r"\bkpi\b", "KPI"),
        (r"\bcskh\b", "CSKH"),
    ):
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    return s


def _transcribe_words_faster_whisper(media_path: Path, total_dur: float, hint_text: str = "") -> tuple[list, list]:
    """Attempt local faster-whisper Vietnamese word transcription (uses 'small' when cached + initial_prompt)."""
    script_code = (
        "import json, os, pathlib, sys\n"
        "from faster_whisper import WhisperModel\n"
        "from faster_whisper.utils import download_model\n"
        "audio_p, dur, hint, cache_root = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[4]\n"
        "m_path = 'base'\n"
        "if cache_root and pathlib.Path(cache_root).is_dir():\n"
        "    try:\n"
        "        m_path = download_model('small', local_files_only=True, cache_dir=cache_root)\n"
        "    except Exception:\n"
        "        m_path = 'base'\n"
        "m = WhisperModel(str(m_path), device='cpu', compute_type='int8', cpu_threads=min(8, os.cpu_count() or 2))\n"
        "segs, _ = m.transcribe(audio_p, language='vi', word_timestamps=True, vad_filter=True,\n"
        "                       initial_prompt=hint or None,\n"
        "                       vad_parameters={'min_silence_duration_ms': 380, 'speech_pad_ms': 120})\n"
        "words, phrases = [], []\n"
        "for s in segs:\n"
        "    stxt = (s.text or '').strip()\n"
        "    if stxt:\n"
        "        phrases.append([round(max(0.0, float(s.start)), 3), round(min(dur, float(s.end)), 3), stxt])\n"
        "    for w in (s.words or []):\n"
        "        wt = (w.word or '').strip()\n"
        "        if wt:\n"
        "            words.append([round(max(0.0, float(w.start)), 3), round(min(dur, float(w.end)), 3), wt])\n"
        "print(json.dumps({'cues': phrases, 'words': words}, ensure_ascii=False))\n"
    )
    py_candidates = [Path(sys.executable)]
    mc_models_dir = ""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        mc_m = Path(local_app) / "EmTroLy" / "Apps" / "mc-video" / "raw-editor" / "models"
        if mc_m.is_dir():
            mc_models_dir = str(mc_m)
        for app_sub in ("mc-video/raw-editor/.venv", "openmontage-video/.venv"):
            cand = Path(local_app) / "EmTroLy" / "Apps" / app_sub / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if cand.is_file():
                py_candidates.append(cand)
    else:
        mc_m = Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / "mc-video" / "raw-editor" / "models"
        if mc_m.is_dir():
            mc_models_dir = str(mc_m)
        for app_sub in ("mc-video/raw-editor/.venv", "openmontage-video/.venv"):
            cand = Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / app_sub / "bin" / "python"
            if cand.is_file():
                py_candidates.append(cand)

    whisper_vocab = "Trợ lý AI, Anh Lập Trình, Em Trợ Lý, tự động hóa, ChatGPT, API, KPI, chăm sóc khách hàng, tư vấn bán hàng."
    for py_bin in py_candidates:
        try:
            env = dict(os.environ, HF_HUB_DISABLE_SYMLINKS_WARNING="1", PYTHONUTF8="1")
            res = subprocess.run(
                [str(py_bin), "-X", "utf8", "-c", script_code, str(media_path), f"{total_dur:.3f}", whisper_vocab, mc_models_dir],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=180, stdin=subprocess.DEVNULL, env=env,
            )
            if res.returncode == 0 and res.stdout.strip():
                lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip().startswith("{")]
                if lines:
                    parsed = json.loads(lines[-1])
                    words = [
                        (float(w[0]), float(w[1]), _polish_vietnamese_sub_text(str(w[2])))
                        for w in (parsed.get("words") or []) if len(w) == 3
                    ]
                    cues = [
                        (float(c[0]), float(c[1]), _polish_vietnamese_sub_text(str(c[2])))
                        for c in (parsed.get("cues") or []) if len(c) == 3
                    ]
                    if words:
                        words = _proofread_word_cues_with_codex(words, hint_text or whisper_vocab)
                        cues = [(a, b, _polish_vietnamese_sub_text(t)) for a, b, t in _group_words_into_phrases(words, total_dur)]
                    if cues:
                        return cues, (words or _derive_word_cues_from_phrases(cues))
        except Exception:
            continue
    return [], []


def _prepare_synced_original_video_and_voice(
    priority_videos: list[Path],
    script: dict,
    scenes: list,
    ws: Path,
    preset: dict,
) -> tuple[Path, float, list, list]:
    """Master user's self-recorded talking video(s): silence jump-cuts, Studio voice EQ/-16 LUFS, exact sync."""
    ffmpeg = find_bin("ffmpeg")
    w, h = preset["width"], preset["height"]
    norm_clips: list[Path] = []
    work_parts = ws / "input" / "_orig_parts"
    work_parts.mkdir(parents=True, exist_ok=True)

    for idx, src_v in enumerate(priority_videos):
        meta = _probe_video_geometry(src_v)
        if meta["duration"] <= 0.15:
            continue
        part_mp4 = work_parts / f"norm_{idx}.mp4"
        crop_y = f"(ih-{h})*0.34" if meta["width"] > meta["height"] and h > w else f"(ih-{h})/2"
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}:(iw-{w})/2:{crop_y},"
            "unsharp=3:3:0.25:3:3:0.0,fps=30,format=yuv420p,setsar=1"
        )
        audio_in = [] if meta["has_audio"] else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        a_map = "0:a:0" if meta["has_audio"] else "1:a:0"
        subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-i", str(src_v), *audio_in,
                "-map", "0:v:0", "-map", a_map,
                "-vf", vf,
                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart", str(part_mp4),
            ],
            check=True, timeout=300, stdin=subprocess.DEVNULL,
        )
        norm_clips.append(part_mp4)

    if not norm_clips:
        raise ValueError("Không đọc được luồng hình/tiếng hợp lệ từ video tự quay.")

    stitched_mp4 = work_parts / "stitched_raw.mp4"
    if len(norm_clips) == 1:
        shutil.copy2(norm_clips[0], stitched_mp4)
    else:
        concat_txt = work_parts / "concat.txt"
        concat_txt.write_text(
            "".join(f"file '{p.resolve().as_posix()}'\n" for p in norm_clips),
            encoding="utf-8",
        )
        subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-c", "copy", str(stitched_mp4),
            ],
            check=True, timeout=300, stdin=subprocess.DEVNULL,
        )

    raw_dur = media_duration(stitched_mp4)
    trim_silence = script.get("trim_silence") is not False
    keep_spans: list[tuple[float, float]] = []
    if trim_silence and raw_dur >= 2.5:
        probe_sil = subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-i", str(stitched_mp4),
                "-af", "silencedetect=noise=-34dB:d=0.48", "-f", "null", "-",
            ],
            capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL,
        )
        stderr = probe_sil.stderr or ""
        s_starts = [float(m.group(1)) for m in re.finditer(r"silence_start:\s*([0-9.]+)", stderr)]
        s_ends = [float(m.group(1)) for m in re.finditer(r"silence_end:\s*([0-9.]+)", stderr)]
        cursor = 0.0
        for idx_s, ss in enumerate(s_starts):
            se = s_ends[idx_s] if idx_s < len(s_ends) else raw_dur
            cut_end = min(raw_dur, ss + 0.14)
            if cut_end - cursor >= 0.35:
                keep_spans.append((round(max(0.0, cursor - (0.08 if cursor > 0 else 0.0)), 3), round(cut_end, 3)))
            cursor = se
        if raw_dur - cursor >= 0.35:
            keep_spans.append((round(max(0.0, cursor - (0.08 if cursor > 0 else 0.0)), 3), round(raw_dur, 3)))
        merged_spans: list[tuple[float, float]] = []
        for a, b in keep_spans:
            if merged_spans and a <= merged_spans[-1][1] + 0.12:
                merged_spans[-1] = (merged_spans[-1][0], max(merged_spans[-1][1], b))
            else:
                merged_spans.append((a, b))
        keep_spans = merged_spans

    master_video = ws / "input" / "aroll_synced.mp4"
    if not keep_spans or (len(keep_spans) == 1 and (keep_spans[0][1] - keep_spans[0][0]) >= raw_dur - 0.25):
        shutil.copy2(stitched_mp4, master_video)
    else:
        fc_parts: list[str] = []
        n_sp = len(keep_spans)
        for i_sp, (sa, sb) in enumerate(keep_spans):
            seg_len = max(0.15, sb - sa)
            zoom_vf = (
                f",scale={int(round(w * 1.06))}:{int(round(h * 1.06))}:flags=lanczos,"
                f"crop={w}:{h}:(iw-{w})/2:(ih-{h})*0.42,setsar=1"
                if (i_sp % 2 == 1 and n_sp >= 2)
                else ""
            )
            afade = (",afade=t=in:d=0.015" if i_sp > 0 else "") + (
                f",afade=t=out:st={max(0.01, seg_len - 0.018):.4f}:d=0.015" if i_sp + 1 < n_sp else ""
            )
            fc_parts.append(f"[0:v]trim=start={sa:.4f}:end={sb:.4f},setpts=PTS-STARTPTS{zoom_vf}[v{i_sp}]")
            fc_parts.append(f"[0:a]atrim=start={sa:.4f}:end={sb:.4f},asetpts=PTS-STARTPTS{afade}[a{i_sp}]")
        concat_in = "".join(f"[v{i_sp}][a{i_sp}]" for i_sp in range(n_sp))
        fc_parts.append(f"{concat_in}concat=n={n_sp}:v=1:a=1[vout][aout]")
        fc_graph = ";".join(fc_parts)
        if len(fc_graph) <= 20000:
            fc_args = ["-filter_complex", fc_graph]
        else:
            fc_script = work_parts / "jumpcut.ffscript"
            fc_script.write_text(fc_graph, encoding="utf-8")
            h_res = subprocess.run([ffmpeg, "-hide_banner", "-h", "full"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
            fc_opt = "-filter_complex_script" if "-filter_complex_script" in (h_res.stdout or "") else "-/filter_complex"
            fc_args = [fc_opt, str(fc_script)]
        subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-i", str(stitched_mp4),
                *fc_args,
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-movflags", "+faststart", str(master_video),
            ],
            check=True, timeout=360, stdin=subprocess.DEVNULL,
        )

    master_dur = media_duration(master_video)
    voice_mp3 = ws / "input" / "voice.mp3"
    voice_srt = ws / "input" / "voice.srt"
    af_master = (
        "highpass=f=80,lowpass=f=14000,"
        "afftdn=nr=12:nf=-35:tn=1,"
        "equalizer=f=3100:width_type=q:width=1.1:g=2.2,"
        "acompressor=threshold=-20dB:ratio=2.4:attack=5:release=140:makeup=1.35,"
        "loudnorm=I=-16:TP=-1.5:LRA=7"
    )
    subprocess.run(
        [
            ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(master_video), "-vn", "-af", af_master,
            "-ar", "48000", "-ac", "2", "-c:a", "libmp3lame", "-q:a", "2",
            str(voice_mp3),
        ],
        check=True, timeout=180, stdin=subprocess.DEVNULL,
    )
    audio_dur = media_duration(voice_mp3)
    hint_str = " ".join(
        [str(script.get("title") or "")] + [str(sc.get("voice") or "") for sc in scenes]
    ).strip()
    cues, word_cues = _transcribe_words_faster_whisper(voice_mp3, audio_dur, hint_text=hint_str)
    if not cues:
        fallback_text = " ".join(str(sc.get("voice") or "").strip() for sc in scenes if str(sc.get("voice") or "").strip()).strip()
        if fallback_text:
            cues = _estimate_sentence_cues(fallback_text, audio_dur)
            word_cues = _derive_word_cues_from_phrases(cues)

    def _fmt_srt(sec: float) -> str:
        ms = int(round(max(0.0, sec) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    srt_blocks = [f"{idx}\n{_fmt_srt(a)} --> {_fmt_srt(b)}\n{t}" for idx, (a, b, t) in enumerate(cues, 1)]
    voice_srt.write_text(("\n\n".join(srt_blocks) + "\n") if srt_blocks else "", encoding="utf-8")
    shutil.rmtree(work_parts, ignore_errors=True)
    return master_video, min(master_dur, audio_dur), cues, word_cues


def prepare_local_video(
    src_vid: Path,
    seconds: float,
    dest_mp4: Path,
    preset: dict,
    *,
    start_offset: float = 0.0,
    fit_mode: str = "cover",
    polish: bool = True,
) -> Path:
    """Scale, subject-safe frame, color-polish, and slice/loop a customer-provided MP4/MOV clip."""
    ffmpeg = find_bin("ffmpeg")
    w, h = preset["width"], preset["height"]
    meta = _probe_video_geometry(src_vid)
    src_dur = float(meta.get("duration") or 0.0)
    target_len = max(0.5, float(seconds) + 0.65)
    seek_s = max(0.0, float(start_offset or 0.0))
    if src_dur > 0.5 and seek_s >= src_dur - 0.35:
        seek_s = max(0.0, src_dur - min(src_dur, target_len))

    grade = ",unsharp=3:3:0.25:3:3:0.0" if polish else ""
    is_landscape_to_portrait = meta["width"] > meta["height"] * 1.15 and h > w

    input_args = ["-nostdin", "-hide_banner", "-v", "error", "-y"]
    if src_dur > 0 and (seek_s + target_len) <= (src_dur + 0.08):
        if seek_s > 0.02:
            input_args.extend(["-ss", f"{seek_s:.3f}"])
        input_args.extend(["-i", str(src_vid)])
    else:
        input_args.extend(["-stream_loop", "-1"])
        if seek_s > 0.02 and src_dur > seek_s + 0.3:
            input_args.extend(["-ss", f"{seek_s:.3f}"])
        input_args.extend(["-i", str(src_vid)])

    if fit_mode == "cinema_blur" and is_landscape_to_portrait:
        fc = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},boxblur=28:4,eq=brightness=-0.16:saturation=0.88[bg_out];"
            f"[fg]scale={w}:-2:flags=lanczos{grade}[fg_out];"
            f"[bg_out][fg_out]overlay=(W-w)/2:(H-h)*0.44,fps=30,format=yuv420p,setsar=1[vout]"
        )
        cmd = [
            ffmpeg, *input_args,
            "-t", f"{target_len:.3f}",
            "-filter_complex", fc, "-map", "[vout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-an", "-movflags", "+faststart",
            str(dest_mp4),
        ]
    else:
        crop_y = f"(ih-{h})*0.34" if is_landscape_to_portrait else f"(ih-{h})/2"
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}:(iw-{w})/2:{crop_y}{grade},fps=30,format=yuv420p,setsar=1"
        )
        cmd = [
            ffmpeg, *input_args,
            "-t", f"{target_len:.3f}", "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-an", "-movflags", "+faststart",
            str(dest_mp4),
        ]
    subprocess.run(cmd, check=True, timeout=240, stdin=subprocess.DEVNULL)
    return dest_mp4


def _has_local_hyperframes() -> bool:
    return any(
        p.is_file()
        for p in (
            ROOT / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs",
            ROOT / "node_modules" / "hyperframes" / "dist" / "cli.js",
            ROOT / "node_modules" / ".bin" / ("hyperframes.cmd" if os.name == "nt" else "hyperframes"),
        )
    )


def _load_brand_logo() -> Path | None:
    brand_cfg_file = ROOT / "config" / "brand.json"
    if brand_cfg_file.is_file():
        try:
            bcfg = json.loads(brand_cfg_file.read_text(encoding="utf-8-sig"))
            if bcfg.get("enabled") and bcfg.get("logo_path") and Path(bcfg["logo_path"]).is_file():
                return Path(bcfg["logo_path"])
        except Exception:
            pass
    return None


def _resolve_bgm_track(ffmpeg: str, script: dict, total_duration: float, ws_input_dir: Path) -> Path | None:
    if script.get("bgm") is False:
        return None
    dest_wav = ws_input_dir / "bgm.wav"
    explicit = str(script.get("bgm") or os.environ.get("BGM_PATH") or "").strip()
    if not explicit:
        env_file = ROOT / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                s = line.strip()
                if s.startswith("BGM_PATH="):
                    explicit = s.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    dur = max(1.0, float(total_duration))
    try:
        if explicit and Path(explicit).expanduser().is_file():
            src_bgm = Path(explicit).expanduser().resolve()
            subprocess.run(
                [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
                 "-stream_loop", "-1", "-i", str(src_bgm), "-t", f"{dur:.3f}",
                 "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dest_wav)],
                check=True, timeout=60, stdin=subprocess.DEVNULL,
            )
            if dest_wav.is_file() and dest_wav.stat().st_size > 1000:
                return dest_wav
            return None
        # Zero-dependency warm Studio Tech Ambient 4-chord progression (Fmaj9 -> G6 -> Em7 -> Am9)
        try:
            import array as _arr
            import math as _math
            import wave as _wave

            sr = 24000
            n_frames = max(sr, int(round(dur * sr)))
            chords = (
                (87.31, 174.61, 220.00, 261.63, 329.63, 392.00),  # Fmaj9
                (98.00, 196.00, 246.94, 293.66, 329.63, 392.00),  # G6
                (82.41, 164.81, 246.94, 293.66, 392.00, 493.88),  # Em7
                (110.00, 220.00, 261.63, 329.63, 392.00, 493.88), # Am9
            )
            bar_s = 2.8
            bar_n = int(round(bar_s * sr))
            xfade_n = max(1, int(round(0.45 * sr)))
            two_pi = 2.0 * _math.pi
            buf = _arr.array("h", [0]) * (n_frames * 2)

            def _chord_sample(c_idx: int, t_sec: float) -> tuple[float, float]:
                freqs = chords[c_idx % len(chords)]
                bass = _math.sin(two_pi * freqs[0] * t_sec) * (0.26 + 0.08 * _math.sin(two_pi * (t_sec / bar_s) * 2.0))
                l_sum = bass
                r_sum = bass
                for v_i, f_hz in enumerate(freqs[1:]):
                    det = 0.0018 * (v_i - 2)
                    env = 0.13 / (1.0 + 0.16 * v_i)
                    shimmer = 1.0 + 0.12 * _math.sin(two_pi * (0.28 + 0.07 * v_i) * t_sec + v_i)
                    l_sum += env * shimmer * _math.sin(two_pi * f_hz * (1.0 - det) * t_sec + v_i * 0.6)
                    r_sum += env * shimmer * _math.sin(two_pi * f_hz * (1.0 + det) * t_sec + v_i * 0.9)
                # Gentle warm rhythmic pulse (96 BPM soft low-passed thump)
                beat_pos = (t_sec * 1.6) % 1.0
                pulse = 0.11 * _math.exp(-beat_pos * 11.0) * _math.sin(two_pi * 62.0 * beat_pos)
                return (l_sum + pulse) * 0.34, (r_sum + pulse) * 0.34

            raw_24k = ws_input_dir / "_bgm_24k.wav"
            for idx_f in range(n_frames):
                t_s = idx_f / sr
                b_idx = idx_f // bar_n
                in_bar = idx_f % bar_n
                l_v, r_v = _chord_sample(b_idx, t_s)
                if in_bar < xfade_n and b_idx > 0:
                    w_new = 0.5 - 0.5 * _math.cos(_math.pi * in_bar / xfade_n)
                    pl, pr = _chord_sample(b_idx - 1, t_s)
                    l_v = pl * (1.0 - w_new) + l_v * w_new
                    r_v = pr * (1.0 - w_new) + r_v * w_new
                buf[idx_f * 2] = max(-30000, min(30000, int(l_v * 32767.0)))
                buf[idx_f * 2 + 1] = max(-30000, min(30000, int(r_v * 32767.0)))
            with _wave.open(str(raw_24k), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(buf.tobytes())
            subprocess.run(
                [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
                 "-i", str(raw_24k), "-af", "lowpass=f=2400,highpass=f=45",
                 "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dest_wav)],
                check=True, timeout=45, stdin=subprocess.DEVNULL,
            )
            raw_24k.unlink(missing_ok=True)
            if dest_wav.is_file() and dest_wav.stat().st_size > 1000:
                return dest_wav
        except Exception:
            pass
        fc = (
            f"sine=frequency=196:sample_rate=48000:duration={dur:.3f}[s1];"
            f"sine=frequency=246.94:sample_rate=48000:duration={dur:.3f}[s2];"
            f"sine=frequency=293.66:sample_rate=48000:duration={dur:.3f}[s3];"
            f"sine=frequency=369.99:sample_rate=48000:duration={dur:.3f}[s4];"
            "[s1][s2][s3][s4]amix=inputs=4:duration=first:normalize=0,"
            "lowpass=f=520,tremolo=f=0.35:d=0.22,volume=0.16,aformat=channel_layouts=stereo[out]"
        )
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y",
             "-filter_complex", fc, "-map", "[out]", "-c:a", "pcm_s16le", str(dest_wav)],
            check=True, timeout=45, stdin=subprocess.DEVNULL,
        )
        if dest_wav.is_file() and dest_wav.stat().st_size > 1000:
            return dest_wav
    except Exception:
        return None
    return None


def _stage_sfx_assets(ws_assets_dir: Path) -> dict:
    sfx_root = ROOT / "node_modules" / "hyperframes" / "dist" / "skills" / "media-use" / "audio" / "assets" / "sfx"
    if not sfx_root.is_dir():
        return {}
    out_dir = ws_assets_dir / "sfx"
    out_dir.mkdir(parents=True, exist_ok=True)
    staged = {}
    for name in ("whoosh-short.mp3", "chime.mp3", "pop.mp3"):
        src = sfx_root / name
        if src.is_file():
            dst = out_dir / name
            shutil.copy2(src, dst)
            staged[name] = dst
    return staged


def _build_caption_groups(word_cues: list, cues: list, total_duration: float, max_words: int = 4) -> list:
    tokens = list(word_cues or []) or _derive_word_cues_from_phrases(cues or [])
    if not tokens:
        return []
    groups = []
    cur = []
    for a, b, word in tokens:
        w_clean = (word or "").strip()
        if not w_clean:
            continue
        if cur:
            prev_end = cur[-1][1]
            pause = float(a) - prev_end
            ends_punct = bool(re.search(r"[.!?,;:…]$", cur[-1][2]))
            if pause >= 0.20 or ends_punct or len(cur) >= max_words:
                groups.append(cur)
                cur = []
        cur.append((float(a), float(b), w_clean))
    if cur:
        groups.append(cur)

    result = []
    for k, grp in enumerate(groups):
        g_start = round(max(0.12 if k == 0 else grp[0][0], grp[0][0]), 3)
        raw_end = grp[-1][1] + 0.08
        next_start = groups[k + 1][0][0] if k + 1 < len(groups) else total_duration
        g_end = round(min(total_duration - 0.02, max(g_start + 0.25, min(raw_end, next_start - 0.02))), 3)
        if g_end <= g_start:
            g_end = round(min(total_duration, g_start + 0.25), 3)
        words_spec = []
        for j, (wa, wb, wt) in enumerate(grp):
            ws_t = round(max(g_start, min(g_end - 0.06, wa)), 3)
            we_t = round(max(ws_t + 0.06, min(g_end, wb)), 3)
            words_spec.append({"id": f"sub-{k}-w-{j}", "text": wt, "start": ws_t, "end": we_t})
        result.append({"id": f"sub-{k}", "start": g_start, "end": g_end, "words": words_spec})
    return result


def _build_voice_ducking_automation(cues: list, total_duration: float) -> dict:
    total = max(0.5, float(total_duration))
    points = [{"t": 0.0, "v": 0.28}]
    speech_start = float(cues[0][0]) if cues else 0.2
    speech_end = float(cues[-1][1]) if cues else max(0.4, total - 0.5)
    if speech_start > 0.25:
        points.append({"t": round(speech_start - 0.12, 3), "v": 0.26})
    points.append({"t": round(min(total, speech_start + 0.08), 3), "v": 0.11})
    # Lift slightly in noticeable silent gaps between phrases
    for idx in range(len(cues or []) - 1):
        g0 = float(cues[idx][1])
        g1 = float(cues[idx + 1][0])
        if g1 - g0 >= 0.55:
            mid = (g0 + g1) * 0.5
            points.append({"t": round(g0 + 0.05, 3), "v": 0.11})
            points.append({"t": round(mid, 3), "v": 0.21})
            points.append({"t": round(g1 - 0.05, 3), "v": 0.11})
    points.append({"t": round(max(speech_start + 0.12, speech_end), 3), "v": 0.11})
    if total - speech_end > 0.35:
        points.append({"t": round(min(total, speech_end + 0.25), 3), "v": 0.28})
    # Ensure strict ascending t <= 512 points
    clean_pts = []
    last_t = -1.0
    for pt in points:
        t = round(max(0.0, min(total, float(pt["t"]))), 3)
        if t > last_t:
            clean_pts.append({"t": t, "v": round(float(pt["v"]), 3)})
            last_t = t
    return {"version": 1, "lanes": [{"target": "volume", "points": clean_pts[:500]}]}


def _timeline_has_user_video(script: dict, timeline: list, priority_user_videos: list | None = None) -> bool:
    """Mandatory rule: detect self-recorded / real user videos so they are NEVER darkened by scrims or vignettes."""
    if isinstance(script, dict):
        if script.get("preserve_video_brightness") is True:
            return True
        if script.get("preserve_video_brightness") is False:
            return False
    if priority_user_videos:
        return True
    return any(
        bool(str((it.get("scene") or {}).get("video") or (it.get("scene") or {}).get("local_video") or "").strip())
        for it in (timeline or [])
        if isinstance(it, dict)
    )


def _build_pro_composition(
    ws: Path,
    script: dict,
    timeline: list,
    total_duration: float,
    audio_dur: float,
    cues: list,
    word_cues: list,
    credits: dict,
    aspect: str,
    w: int,
    h: int,
    title: str,
    brand_logo: Path | None,
    bgm_wav: Path | None,
    sfx_assets: dict,
) -> list:
    """Build editor-grade HyperFrames 0.9.106 pro composition and return fast-renderer SFX schedule too."""
    for src, dst_name in [
        (ROOT / "assets" / "fonts" / "BeVietnamPro-Regular.ttf", "regular.ttf"),
        (ROOT / "assets" / "fonts" / "BeVietnamPro-Bold.ttf", "bold.ttf"),
        (ROOT / "node_modules" / "gsap" / "dist" / "gsap.min.js", "gsap.min.js"),
    ]:
        if src.is_file():
            shutil.copy2(src, ws / "assets" / dst_name)
    if brand_logo and brand_logo.is_file():
        shutil.copy2(brand_logo, ws / "assets" / "brand-logo.png")
    shutil.copy2(ROOT / "package.json", ws / "package.json")

    if aspect == "16:9":
        css_vars = {
            "SCRIM_TOP": 260, "SCRIM_BOTTOM": 300, "LOGO_TOP": 34, "LOGO_LEFT": 48, "LOGO_MAX_W": 230, "LOGO_MAX_H": 56,
            "CHAPTER_TOP": 38, "CHAPTER_RIGHT": 48, "CHAPTER_FONT": 21, "HOOK_MARGIN": 220, "HOOK_TOP": 116,
            "HOOK_TAG_FONT": 21, "HOOK_FONT": 52, "LT_LEFT": 56, "LT_BOTTOM": 182, "LT_MAX_W": 680,
            "LT_TITLE_FONT": 30, "LT_SUB_FONT": 22, "STAT_RIGHT": 56, "STAT_TOP": 134, "STAT_MAX_W": 420,
            "STAT_VAL_FONT": 54, "STAT_LBL_FONT": 22, "CAP_BOTTOM": 72, "CAP_SIDE_PAD": 160, "CAP_FONT": 38,
        }
    elif aspect == "1:1":
        css_vars = {
            "SCRIM_TOP": 250, "SCRIM_BOTTOM": 290, "LOGO_TOP": 34, "LOGO_LEFT": 40, "LOGO_MAX_W": 200, "LOGO_MAX_H": 52,
            "CHAPTER_TOP": 38, "CHAPTER_RIGHT": 40, "CHAPTER_FONT": 21, "HOOK_MARGIN": 88, "HOOK_TOP": 108,
            "HOOK_TAG_FONT": 21, "HOOK_FONT": 46, "LT_LEFT": 48, "LT_BOTTOM": 200, "LT_MAX_W": 660,
            "LT_TITLE_FONT": 28, "LT_SUB_FONT": 22, "STAT_RIGHT": 48, "STAT_TOP": 126, "STAT_MAX_W": 380,
            "STAT_VAL_FONT": 48, "STAT_LBL_FONT": 22, "CAP_BOTTOM": 82, "CAP_SIDE_PAD": 76, "CAP_FONT": 36,
        }
    else:
        css_vars = {
            "SCRIM_TOP": 460, "SCRIM_BOTTOM": 540, "LOGO_TOP": 62, "LOGO_LEFT": 40, "LOGO_MAX_W": 250, "LOGO_MAX_H": 64,
            "CHAPTER_TOP": 68, "CHAPTER_RIGHT": 44, "CHAPTER_FONT": 23, "HOOK_MARGIN": 72, "HOOK_TOP": 162,
            "HOOK_TAG_FONT": 23, "HOOK_FONT": 52, "LT_LEFT": 48, "LT_BOTTOM": 438, "LT_MAX_W": 780,
            "LT_TITLE_FONT": 32, "LT_SUB_FONT": 24, "STAT_RIGHT": 48, "STAT_TOP": 196, "STAT_MAX_W": 430,
            "STAT_VAL_FONT": 58, "STAT_LBL_FONT": 24, "CAP_BOTTOM": 236, "CAP_SIDE_PAD": 64, "CAP_FONT": 42,
        }

    css_txt = (ROOT / "templates" / "pro-reel" / "styles.css").read_text(encoding="utf-8")
    css_txt = css_txt.replace("__WIDTH__", str(w)).replace("__HEIGHT__", str(h))
    for k_var, v_var in css_vars.items():
        css_txt = css_txt.replace(f"__{k_var}__", str(v_var))
    (ws / "styles.css").write_text(css_txt, encoding="utf-8")

    # Audio clips (voice clarity EQ + ducked BGM + SFX)
    voice_fx = html.escape(json.dumps({
        "version": 1,
        "nodes": [
            {"type": "highpass", "id": "hp", "label": "Clean low rumble", "params": {"frequency": 80}},
            {"type": "peaking", "id": "presence", "label": "Vocal clarity", "params": {"frequency": 3000, "gain": 2.0, "q": 1.1}},
        ],
    }), quote=True)
    media_clips = [
        f'<audio id="audio-main" class="clip" src="input/voice.mp3" data-start="0" data-duration="{round(audio_dur, 3)}" '
        f'data-track-index="2" data-fx-chain="{voice_fx}"></audio>'
    ]
    if bgm_wav and bgm_wav.is_file():
        duck_attr = html.escape(json.dumps(_build_voice_ducking_automation(cues, total_duration)), quote=True)
        media_clips.append(
            f'<audio id="audio-bgm" class="clip" src="input/bgm.wav" data-start="0" data-duration="{round(total_duration, 3)}" '
            f'data-track-index="3" data-fade-in="0.5" data-fade-out="1.1" data-automation="{duck_attr}"></audio>'
        )

    sfx_events = []
    if script.get("sfx") is not False and sfx_assets:
        hook_sfx = sfx_assets.get("pop.mp3") or sfx_assets.get("chime.mp3")
        if hook_sfx:
            media_clips.append(
                f'<audio id="sfx-hook" class="clip" src="assets/sfx/{hook_sfx.name}" data-start="0.06" data-duration="0.9" '
                f'data-track-index="4" data-volume="0.22"></audio>'
            )
            sfx_events.append({"path": hook_sfx, "start": 0.06, "volume": 0.22})
        trans_sfx = sfx_assets.get("whoosh-short.mp3")
        if trans_sfx:
            for idx, item in enumerate(timeline[1:], 2):
                s_time = round(max(0.2, float(item["start"]) - 0.15), 3)
                if s_time + 0.8 <= total_duration:
                    trk = 4 if (idx % 2 == 0) else 5
                    media_clips.append(
                        f'<audio id="sfx-cut-{idx}" class="clip" src="assets/sfx/{trans_sfx.name}" data-start="{s_time}" data-duration="0.7" '
                        f'data-track-index="{trk}" data-volume="0.16"></audio>'
                    )
                    sfx_events.append({"path": trans_sfx, "start": s_time, "volume": 0.16})

    # Scene videos staggered on alternating tracks 0 and 1 with crisp 0.24s overlap (prevents ghosting on portraits)
    overlap = 0.24
    trans_cycle = ("zoom_cut", "slide_left", "slide_up", "fade")
    scene_specs = []
    overlay_clips = []
    card_specs = []
    total_scenes = len(timeline)

    if brand_logo and brand_logo.is_file():
        overlay_clips.append(
            f'<div id="brand-logo" class="clip brand-logo-wrap" data-start="0" data-duration="{round(total_duration, 3)}" '
            f'data-track-index="8"><img src="assets/brand-logo.png" alt="Logo" /></div>'
        )

    tag_text = str(script.get("tag") or "TIÊU ĐIỂM").strip()
    hook_spec = None

    for item in timeline:
        i = item["index"]
        sc = item["scene"]
        start = float(item["start"])
        dur = float(item["duration"])
        is_last = i == total_scenes
        vid_dur = round(dur + (overlap if not is_last else 0.0), 3)
        trk = 0 if (i % 2 == 1) else 1
        cls_extra = "" if (i % 2 == 1) else " scene-even"
        vid_id = f"video{i}"
        media_clips.append(
            f'<video id="{vid_id}" class="clip scene-video{cls_extra}" muted playsinline src="input/scene-{i}.mp4" '
            f'data-start="{round(start, 3)}" data-duration="{vid_dur}" data-media-start="0" data-track-index="{trk}" data-volume="0" '
            f'style="z-index: {i};"></video>'
        )
        t_mode = str(sc.get("transition") or trans_cycle[(i - 1) % len(trans_cycle)]).strip()
        scene_specs.append({
            "id": vid_id,
            "index": i,
            "start": round(start, 3),
            "duration": vid_dur,
            "overlap": min(overlap, round(dur * 0.45, 3)),
            "transition": t_mode,
            "is_user_video": bool(str(sc.get("video") or sc.get("local_video") or "").strip()),
            "width": w,
            "height": h,
        })

        if i == 1:
            hook_text = str(sc.get("text") or title).strip()
            if hook_text:
                h_dur = round(min(2.65, max(1.8, dur * 0.72)), 3)
                hook_spec = {"id": "hook", "duration": h_dur}
                overlay_clips.append(
                    f'<div id="hook" class="clip" data-start="0" data-duration="{h_dur}" data-track-index="6">'
                    f'<div class="hook-eyebrow">{html.escape(tag_text)}</div>'
                    f'<h1 class="hook-title">{html.escape(hook_text)}</h1>'
                    f'</div>'
                )

        if script.get("show_chapters"):
            chap_label = str(sc.get("chapter") or f"{i:02d}/{total_scenes:02d}").strip()
            c_id = f"chapter-{i}"
            overlay_clips.append(
                f'<div id="{c_id}" class="clip chapter-pill" data-start="{round(start, 3)}" data-duration="{round(dur, 3)}" data-track-index="9">'
                f'{html.escape(chap_label)}</div>'
            )

        lt = sc.get("lower_third")
        # Avoid cluttering Scene 1 with both an explicit Hook banner and a Lower-Third on 4+ scene reels
        if lt and not (i == 1 and hook_spec and total_scenes >= 4 and str(sc.get("text") or "").strip()):
            lt_title = str(lt.get("title") or "").strip() if isinstance(lt, dict) else str(lt).strip()
            lt_sub = str(lt.get("subtitle") or "").strip() if isinstance(lt, dict) else ""
            if lt_title:
                lt_id = f"lt-{i}"
                lt_start = round(start + 0.2, 3)
                lt_dur = round(min(dur - 0.25, 3.6), 3)
                if lt_dur >= 0.6:
                    sub_html = f'<div class="lt-sub">{html.escape(lt_sub)}</div>' if lt_sub else ""
                    overlay_clips.append(
                        f'<div id="{lt_id}" class="clip lower-third" data-start="{lt_start}" data-duration="{lt_dur}" data-track-index="10">'
                        f'<div class="lt-title">{html.escape(lt_title)}</div>{sub_html}</div>'
                    )
                    card_specs.append({"id": lt_id, "start": lt_start, "duration": lt_dur, "dir": "left"})

        stat = sc.get("stat") or sc.get("callout")
        if stat:
            if isinstance(stat, dict):
                s_val = str(stat.get("value") or "").strip()
                s_lbl = str(stat.get("label") or "").strip()
            else:
                s_val = str(stat).strip()
                s_lbl = ""
            if s_val:
                st_id = f"stat-{i}"
                st_start = round(start + (0.6 if i > 1 else min(dur * 0.45, 2.2)), 3)
                st_dur = round(min(start + dur - st_start - 0.1, 3.0), 3)
                if st_dur >= 0.6:
                    lbl_html = f'<div class="stat-label">{html.escape(s_lbl)}</div>' if s_lbl else ""
                    overlay_clips.append(
                        f'<div id="{st_id}" class="clip stat-badge" data-start="{st_start}" data-duration="{st_dur}" data-track-index="11">'
                        f'<div class="stat-value">{html.escape(s_val)}</div>{lbl_html}</div>'
                    )
                    card_specs.append({"id": st_id, "start": st_start, "duration": st_dur, "dir": "right"})

        credit = credits.get(i, "")
        if credit and sc.get("show_image_credit", False):
            overlay_clips.append(
                f'<div id="credit{i}" class="clip image-credit" data-start="{round(start, 3)}" data-duration="{round(dur, 3)}" '
                f'data-track-index="12">{html.escape("Nguồn: " + credit)}</div>'
            )

    cap_groups = _build_caption_groups(word_cues, cues, total_duration, max_words=4)
    cap_html_parts = []
    for grp in cap_groups:
        grp_dur = round(max(0.2, grp["end"] - grp["start"]), 3)
        spans = "".join(
            f'<span id="{wd["id"]}" class="caption-word">{html.escape(wd["text"])}</span>'
            for wd in grp["words"]
        )
        cap_html_parts.append(
            f'<div id="{grp["id"]}" class="clip caption-group" data-start="{grp["start"]}" data-duration="{grp_dur}">'
            f'<div class="caption-pill">{spans}</div></div>'
        )

    preserve_brightness = _timeline_has_user_video(script, timeline)
    backdrop_scrims = (
        ""
        if preserve_brightness
        else (
            '<div class="vignette-layer"></div>\n'
            '    <div class="scrim-top"></div>\n'
            '    <div class="scrim-bottom"></div>'
        )
    )
    motion_spec = {
        "hook": hook_spec,
        "scenes": scene_specs,
        "cards": card_specs,
        "captions": cap_groups,
        "preserve_video_brightness": preserve_brightness,
    }
    tpl = (ROOT / "templates" / "pro-reel" / "index.template.html").read_text(encoding="utf-8")
    rendered = (
        tpl.replace("__WIDTH__", str(w))
        .replace("__HEIGHT__", str(h))
        .replace("__TITLE__", html.escape(title))
        .replace("__DURATION__", str(total_duration))
        .replace("__NATURAL_VIDEO_ATTR__", ' data-natural-video="1"' if preserve_brightness else "")
        .replace("__BACKDROP_SCRIMS__", backdrop_scrims)
        .replace("__MEDIA_CLIPS__", "\n    ".join(media_clips))
        .replace("__OVERLAY_CLIPS__", "\n    ".join(overlay_clips))
        .replace("__CAPTION_GROUPS__", "\n      ".join(cap_html_parts))
        .replace("__MOTION_SPEC__", json.dumps(motion_spec, ensure_ascii=False))
    )
    (ws / "index.html").write_text(rendered, encoding="utf-8")
    return sfx_events


def hyperframes_bin() -> list:
    hf_mjs = ROOT / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
    if hf_mjs.is_file():
        return [find_bin("node"), str(hf_mjs)]
    hf_js = ROOT / "node_modules" / "hyperframes" / "dist" / "cli.js"
    if hf_js.is_file():
        return [find_bin("node"), str(hf_js)]
    hf_cmd = ROOT / "node_modules" / ".bin" / ("hyperframes.cmd" if os.name == "nt" else "hyperframes")
    if hf_cmd.is_file():
        return [str(hf_cmd)]
    return [find_bin("npx"), "--yes", "hyperframes@0.9.106"]


def _hyperframes_env(ffmpeg_bin: str, hf_cmd: list | None = None) -> dict:
    """Build isolated, toolchain-complete environment for HyperFrames CLI on fresh machines."""
    env = dict(os.environ, DO_NOT_TRACK="1", HYPERFRAMES_TELEMETRY_DISABLED="1")
    # Keep HyperFrames' lock/cache files beside the selected work directory.
    # The default user cache can be read-only on managed Windows installs.
    default_cache = Path(tempfile.gettempdir()) / "EmTroLy" / "hyperframes-cache"
    env.setdefault("HYPERFRAMES_CACHE_DIR", str(default_cache))
    extra_paths: list[str] = []
    if ffmpeg_bin and Path(ffmpeg_bin).parent.is_dir():
        extra_paths.append(str(Path(ffmpeg_bin).parent))
    if hf_cmd and Path(str(hf_cmd[0])).parent.is_dir():
        extra_paths.append(str(Path(str(hf_cmd[0])).parent))
    cur_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([*extra_paths, cur_path] if cur_path else extra_paths)
    for secret_k in ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY"):
        env.pop(secret_k, None)
    return env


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


def _is_valid_healed_codepoint(cp: int) -> bool:
    if 0x0080 <= cp <= 0x02FF:
        return True
    if 0x1E00 <= cp <= 0x1EFF:
        return True
    if 0x2010 <= cp <= 0x27BF:
        return True
    if 0x1F300 <= cp <= 0x1FAFF:
        return True
    return False


def _repair_mojibake_str(text: str) -> str:
    """Heal single, double, or mixed CP1252/Latin-1 UTF-8 mojibake (including 2-byte '20 phÃºt')."""
    if not text or not isinstance(text, str):
        return text
    cur = text
    for _ in range(3):
        if not _MOJIBAKE_RE.search(cur):
            break
        out: list[str] = []
        n = len(cur)
        i = 0
        changed = False
        while i < n:
            b0 = _char_to_cp1252_byte(cur[i])
            if b0 is None or b0 < 0xC2 or b0 > 0xF4:
                out.append(cur[i])
                i += 1
                continue
            seq_len = 2 if b0 <= 0xDF else (3 if b0 <= 0xEF else 4)
            if i + seq_len <= n:
                raw_bytes = [b0]
                ok = True
                for k in range(1, seq_len):
                    bk = _char_to_cp1252_byte(cur[i + k])
                    if bk is None or not (0x80 <= bk <= 0xBF):
                        ok = False
                        break
                    raw_bytes.append(bk)
                if ok:
                    try:
                        dec = bytes(raw_bytes).decode("utf-8")
                        if len(dec) == 1 and _is_valid_healed_codepoint(ord(dec)):
                            if cur[i : i + 2] in ("\u00c3\u201d", "\u00c2\u201d") and (
                                i + 2 == n or not cur[i + 2].isalpha()
                            ):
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


def _repair_mojibake_tree(obj):
    """Automatically heal Windows PowerShell CP1252/Latin-1 UTF-8 mojibake in script JSON strings."""
    if isinstance(obj, str):
        return _repair_mojibake_str(obj)
    if isinstance(obj, list):
        return [_repair_mojibake_tree(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _repair_mojibake_tree(v) for k, v in obj.items()}
    return obj


def _find_encoding_defects(obj, prefix: str = "") -> list[str]:
    """Detect replacement chars (\ufffd), C1 control chars, or unhealed mojibake before rendering."""
    issues: list[str] = []
    if isinstance(obj, str):
        if "\ufffd" in obj or any(0x80 <= ord(c) <= 0x9F for c in obj):
            issues.append(f"{prefix or 'text'}: chứa ký tự lỗi mã hóa ({obj[:48]!r})")
        elif _MOJIBAKE_RE.search(obj) and not (
            ("\u00c3\u201d" in obj or "\u00c2\u201d" in obj)
            and not _MOJIBAKE_RE.search(obj.replace("\u00c3\u201d", "").replace("\u00c2\u201d", ""))
        ):
            issues.append(f"{prefix or 'text'}: nghi ngờ lỗi font/UTF-8 ({obj[:48]!r})")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            issues.extend(_find_encoding_defects(item, f"{prefix}[{idx}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in (
                "image_prompt", "video", "local_video", "image",
                "pixabay_query", "pexels_query", "source_videos",
                "user_videos", "telegram_videos", "source_video", "user_video",
            ):
                continue
            issues.extend(_find_encoding_defects(v, f"{prefix}.{k}" if prefix else str(k)))
    return issues


def _safe_prepare_workspace(workspaces_root: Path, slug: str) -> Path:
    """Prepare a clean workspace directory without failing on transient Windows file handles."""
    import stat as _stat

    def _on_rm_error(func, path, _exc_info):
        try:
            os.chmod(path, _stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    ws = workspaces_root / slug
    if ws.exists():
        for attempt in range(3):
            shutil.rmtree(ws, onerror=_on_rm_error)
            if not ws.exists():
                break
            if attempt < 2:
                time.sleep(0.4)
        if ws.exists():
            ws = workspaces_root / f"{slug}-{int(time.time() * 1000) % 1000000}"
    (ws / "input").mkdir(parents=True, exist_ok=True)
    (ws / "assets").mkdir(parents=True, exist_ok=True)
    return ws


def build_reel(script_path: Path, *, review_only: bool = False) -> dict:
    t0 = time.perf_counter()
    raw_loaded = json.loads(script_path.read_text(encoding="utf-8-sig"))
    script = _repair_mojibake_tree(raw_loaded)
    if script != raw_loaded:
        try:
            script_path.write_text(json.dumps(script, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
    enc_defects = _find_encoding_defects(script)
    if enc_defects and not review_only:
        raise ValueError("Phát hiện lỗi mã hóa chữ tiếng Việt trong kịch bản: " + "; ".join(enc_defects[:3]))
    script_sha = sha256_bytes(json.dumps(script, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    job_id = re.sub(r"[^a-z0-9-]+", "-", str(script.get("job_id") or f"reel-{int(time.time())}").lower()).strip("-")
    version = str(script.get("version") or "v1").strip()
    title = str(script.get("title") or job_id).strip()
    caption = str(script.get("caption") or title).strip()
    voice_name = str(script.get("voice") or "").strip() or DEFAULT_VOICE
    voice_rate = str(script.get("rate") or DEFAULT_RATE).strip()
    aspect = str(script.get("aspect_ratio") or "9:16").strip()
    if aspect not in ASPECT_PRESETS:
        aspect = "9:16"
    preset = ASPECT_PRESETS[aspect]
    w, h = preset["width"], preset["height"]
    scenes = script.get("scenes") or []
    if not scenes:
        raise ValueError("Script must contain a non-empty 'scenes' list")
    priority_user_videos = _apply_user_video_priority_to_scenes(script, scenes)
    library_selections = _apply_video_library_selection(script, scenes)
    keep_original_audio = bool(
        priority_user_videos
        and (
            script.get("keep_original_audio") is True
            or str(script.get("audio_mode") or "").strip().lower() in ("original", "keep_original", "raw_voice")
        )
    )

    slug = f"{job_id}-{version}"
    if script.get("reuse_composition"):
        if review_only:
            raise ValueError("Review mode requires the original scene script")
        from reuse_composition import render
        return render(sys.modules[__name__], script, slug)
    out_dir = WORK_DIR / "output" / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = find_bin("ffmpeg")
    brand_logo = _load_brand_logo()
    requested_engine = str(script.get("engine") or os.environ.get("VIDEO_FACTORY_ENGINE") or "auto").strip().lower()
    if requested_engine == "auto":
        effective_engine = "pro" if _has_local_hyperframes() else "fast"
    elif requested_engine in ("pro", "hyperframes"):
        effective_engine = "pro"
    else:
        effective_engine = "fast"

    # Fast reuse of verified --review-only workspace when script is unchanged (eliminates lock & 2x work)
    candidate_ws = WORK_DIR / "workspaces" / slug
    reused_review = False
    credits = {}
    source_records = {}
    if not review_only and (candidate_ws / "review.json").is_file() and (candidate_ws / "index.html").is_file():
        try:
            prev_rev = json.loads((candidate_ws / "review.json").read_text(encoding="utf-8"))
            scene_files_ok = (candidate_ws / "input" / "voice.mp3").is_file() and all(
                (candidate_ws / "input" / f"scene-{idx}.mp4").is_file() for idx in range(1, len(scenes) + 1)
            )
            if (
                prev_rev.get("script_sha256") == script_sha
                and prev_rev.get("engine") == effective_engine
                and scene_files_ok
                and isinstance(prev_rev.get("scenes"), list)
                and len(prev_rev["scenes"]) == len(scenes)
            ):
                ws = candidate_ws
                total_duration = float(prev_rev["duration"])
                audio_dur = float(prev_rev.get("audio_duration") or total_duration)
                cues = [tuple(c) for c in (prev_rev.get("cues") or [])]
                word_cues = [tuple(wc) for wc in (prev_rev.get("word_cues") or [])]
                timeline = [
                    {
                        "index": int(s_meta["index"]),
                        "start": float(s_meta["start"]),
                        "duration": float(s_meta["duration"]),
                        "scene": scenes[int(s_meta["index"]) - 1],
                    }
                    for s_meta in prev_rev["scenes"]
                ]
                source_records = {
                    int(key): value
                    for key, value in (prev_rev.get("sources") or {}).items()
                    if str(key).isdigit() and isinstance(value, dict)
                }
                bgm_wav = (ws / "input" / "bgm.wav") if (ws / "input" / "bgm.wav").is_file() else None
                sfx_events = []
                reused_review = True
        except Exception:
            reused_review = False

    if not reused_review:
        ws = _safe_prepare_workspace(WORK_DIR / "workspaces", slug)

    if not reused_review:
        rules = load_pronunciation_rules()
        synced_master_video: Path | None = None

        if keep_original_audio:
            synced_master_video, audio_dur, cues, word_cues = _prepare_synced_original_video_and_voice(
                priority_user_videos, script, scenes, ws, preset
            )
            full_text = " ".join(c[2] for c in cues).strip() or " ".join(
                str(sc.get("voice") or "").strip() for sc in scenes
            ).strip()
            scene_spans = []
            cursor_c = 0
            for sc in scenes:
                vt = str(sc.get("voice") or sc.get("text") or "x").strip()
                if cursor_c > 0:
                    cursor_c += 1
                scene_spans.append((cursor_c, cursor_c + len(vt), max(1, len(vt.split()))))
                cursor_c += len(vt)
            ai_ready = {}
            codex_key = ""
            timeline, total_duration = _align_scenes_to_single_audio(
                full_text, scene_spans, scenes, max(1.0, audio_dur - SCENE_PAD_S), cues, planned_total=0.0
            )
            total_duration = round(min(audio_dur, total_duration), 3)
            if timeline:
                timeline[-1]["duration"] = round(max(0.4, total_duration - float(timeline[-1]["start"])), 3)
        else:
            # Step 1: Launch AI image generation in parallel WITH TTS synthesis (cuts 30-40% total time!)
            needs_ai = any(
                str(s.get("image_prompt") or "").strip()
                and not str(s.get("image") or "").strip()
                and not str(s.get("video") or s.get("local_video") or "").strip()
                for s in scenes
            )
            codex_key = load_codex_api_key() if needs_ai else ""
            ai_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
            ai_futs = {}
            if needs_ai:
                for i, sc in enumerate(scenes, 1):
                    p = str(sc.get("image_prompt") or "").strip()
                    if p and not str(sc.get("image") or "").strip() and not str(sc.get("video") or sc.get("local_video") or "").strip():
                        ai_futs[i] = ai_pool.submit(generate_ai_image, p, ws / "input" / f"scene-{i}.png", codex_key, preset)

            # Synthesize ONE unified voiceover audio track while AI images generate in background
            full_text, scene_spans = _compose_full_narration(script, scenes)
            audio_dur, cues, word_cues = synth_narration_voice_rich(
                full_text, voice_name, voice_rate, rules,
                ws / "input" / "voice.mp3", ws / "input" / "voice.srt"
            )

            # Wait for any in-flight AI images
            ai_ready = {i: fut.result() for i, fut in ai_futs.items()}
            ai_pool.shutdown(wait=False)

            # Compute seamless timeline aligned to the single voiceover track
            planned_total = sum(
                max(0.0, float(sc["end"]) - float(sc["start"])) if ("start" in sc and "end" in sc) else 0.0
                for sc in scenes
            )
            timeline, total_duration = _align_scenes_to_single_audio(
                full_text, scene_spans, scenes, audio_dur, cues, planned_total=planned_total
            )

        # Step 2: Encode / fetch scene visuals in parallel (with smart non-repeating offsets for self-recorded video)
        auto_video_offsets = _plan_local_video_slices(timeline)
        fit_default = str(script.get("video_fit") or "cover").strip().lower()

        needs_stock = any(
            (str(s.get("pixabay_query") or "").strip() or str(s.get("pexels_query") or "").strip())
            and not str(s.get("image_prompt") or "").strip()
            and not str(s.get("image") or "").strip()
            and not str(s.get("video") or s.get("local_video") or "").strip()
            for s in scenes
        )
        pixabay_key = load_pixabay_api_key() if needs_stock else ""
        pexels_key = load_pexels_api_key() if needs_stock else ""

        def _call_image_to_clip(src_path: Path, dur_s: float, dest_mp4: Path, motion: str):
            try:
                if "motion_style" in inspect.signature(image_to_clip).parameters:
                    return image_to_clip(src_path, dur_s, dest_mp4, preset, motion_style=motion)
            except Exception:
                pass
            return image_to_clip(src_path, dur_s, dest_mp4, preset)

        def _call_prepare_local_video(src_v: Path, dur_s: float, dest_mp4: Path, start_s: float, fit_m: str, polish_flag: bool = True):
            try:
                sig = inspect.signature(prepare_local_video).parameters
                if "start_offset" in sig:
                    return prepare_local_video(
                        src_v, dur_s, dest_mp4, preset,
                        start_offset=start_s, fit_mode=fit_m, polish=polish_flag,
                    )
            except Exception:
                pass
            return prepare_local_video(src_v, dur_s, dest_mp4, preset)

        def prep_visual(item):
            i = item["index"]
            sc = item["scene"]
            dur = item["duration"]
            dest_mp4 = ws / "input" / f"scene-{i}.mp4"
            motion = str(sc.get("motion") or MOTION_STYLES[(i - 1) % len(MOTION_STYLES)]).strip()
            source = {"scene": i}
            if synced_master_video is not None and not sc.get("use_ai_broll") and not str(sc.get("image") or "").strip():
                _call_prepare_local_video(
                    synced_master_video, dur, dest_mp4,
                    start_s=float(item["start"]), fit_m="cover", polish_flag=False,
                )
                return {"credit": str(sc.get("image_source") or ""), "source": source}
            if str(sc.get("video") or sc.get("local_video") or "").strip():
                src_v = Path(str(sc.get("video") or sc.get("local_video"))).expanduser().resolve()
                if not src_v.is_file():
                    raise ValueError(f"Scene {i} local video not found: {src_v}")
                start_s = float(sc["clip_start"]) if sc.get("clip_start") is not None else float(auto_video_offsets.get(i, 0.0))
                sc_fit = str(sc.get("fit_mode") or fit_default or "cover").strip().lower()
                _call_prepare_local_video(src_v, dur, dest_mp4, start_s=start_s, fit_m=sc_fit, polish_flag=True)
                source_url = str(sc.get("image_source") or "").strip()
                library_record = library_selections.get(i)
                if isinstance(library_record, dict):
                    source.update(library_record)
                if source_url.startswith(("http://", "https://")):
                    source.update({"provider": "Provided", "source_url": source_url, "title": src_v.name})
                return {"credit": source_url or _source_credit(source), "source": source}
            if str(sc.get("image") or "").strip():
                src = Path(sc["image"]).expanduser().resolve()
                if not src.is_file():
                    raise ValueError(f"Scene {i} local image not found: {src}")
                _call_image_to_clip(src, dur, dest_mp4, motion)
                source_url = str(sc.get("image_source") or "").strip()
                if source_url.startswith(("http://", "https://")):
                    source.update({"provider": "Provided", "source_url": source_url, "title": src.name})
                return {"credit": source_url, "source": source}
            if str(sc.get("image_prompt") or "").strip():
                dest_png = ai_ready.get(i) or generate_ai_image(sc["image_prompt"].strip(), ws / "input" / f"scene-{i}.png", codex_key, preset)
                _call_image_to_clip(dest_png, dur, dest_mp4, motion)
                source.update(
                    {
                        "provider": "gpt-image-2",
                        "title": "Generated image",
                        "model": IMAGE_API_MODEL,
                        "credit": str(sc.get("image_source") or AI_CREDIT),
                    }
                )
                return {"credit": str(sc.get("image_source") or AI_CREDIT), "source": source}
            if str(sc.get("pixabay_query") or "").strip():
                fetch_pixabay_clip(sc["pixabay_query"].strip(), dur, dest_mp4, pixabay_key, preset, metadata=source)
                return {"credit": _source_credit(source), "source": source}
            if str(sc.get("pexels_query") or "").strip():
                q = sc["pexels_query"].strip()
                if pexels_key:
                    fetch_pexels_clip(q, dur, dest_mp4, pexels_key, preset, metadata=source)
                elif pixabay_key:
                    fetch_pixabay_clip(q, dur, dest_mp4, pixabay_key, preset, metadata=source)
                else:
                    raise RuntimeError("PIXABAY_API_KEY (or PEXELS_API_KEY) not set in video-factory/.env")
                return {"credit": _source_credit(source), "source": source}
            raise ValueError(f"Scene {i} requires one of: video, image, image_prompt, pixabay_query, or pexels_query")

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = {pool.submit(prep_visual, item): item["index"] for item in timeline}
            for fut in concurrent.futures.as_completed(futs):
                scene_index = futs[fut]
                prepared = fut.result()
                if isinstance(prepared, dict):
                    credits[scene_index] = str(prepared.get("credit") or "")
                    source = prepared.get("source")
                    if isinstance(source, dict) and source.get("provider"):
                        source_records[scene_index] = source
                else:
                    credits[scene_index] = str(prepared or "")

        # Step 3: Stage Studio audio (BGM + SFX), fonts, GSAP, and generate composition HTML
        bgm_wav = _resolve_bgm_track(ffmpeg_bin, script, total_duration, ws / "input")
        sfx_assets = _stage_sfx_assets(ws / "assets") if script.get("sfx") is not False else {}

        sfx_events = []
        if effective_engine == "pro" and (ROOT / "templates" / "pro-reel" / "index.template.html").is_file() and str(script.get("template") or "pro").strip().lower() != "fast":
            sfx_events = _build_pro_composition(
                ws=ws, script=script, timeline=timeline, total_duration=total_duration,
                audio_dur=audio_dur, cues=cues, word_cues=word_cues, credits=credits,
                aspect=aspect, w=w, h=h, title=title, brand_logo=brand_logo,
                bgm_wav=bgm_wav, sfx_assets=sfx_assets,
            )
        else:
            for src, dst_name in [
                (ROOT / "assets" / "fonts" / "BeVietnamPro-Regular.ttf", "regular.ttf"),
                (ROOT / "assets" / "fonts" / "BeVietnamPro-Bold.ttf", "bold.ttf"),
                (ROOT / "node_modules" / "gsap" / "dist" / "gsap.min.js", "gsap.min.js"),
            ]:
                if src.is_file():
                    shutil.copy2(src, ws / "assets" / dst_name)
            css_tpl = (ROOT / "templates" / "fast-reel" / "styles.css").read_text(encoding="utf-8")
            css_rendered = css_tpl.replace("1080px", f"{w}px").replace("1920px", f"{h}px")
            if aspect == "16:9":
                css_rendered += "\n#hook{top:120px;left:180px;right:180px;font-size:56px}\n.subtitle{bottom:72px;max-width:1520px;font-size:34px}\n.scrim-top{height:280px}\n.scrim-bottom{height:300px}\n"
            elif aspect == "1:1":
                css_rendered += "\n#hook{top:110px;font-size:52px}\n.subtitle{bottom:70px;max-width:940px;font-size:32px}\n.scrim-top{height:260px}\n.scrim-bottom{height:280px}\n"
            (ws / "styles.css").write_text(css_rendered, encoding="utf-8")
            shutil.copy2(ROOT / "package.json", ws / "package.json")

            parts = [
                f'<audio id="audio-main" class="clip" src="input/voice.mp3" '
                f'data-start="0" data-duration="{round(audio_dur, 3)}" data-track-index="1"></audio>'
            ]
            for item in timeline:
                i = item["index"]
                sc = item["scene"]
                start = item["start"]
                dur = item["duration"]
                parts.append(
                    f'<video id="video{i}" class="clip background" muted playsinline src="input/scene-{i}.mp4" '
                    f'data-start="{start}" data-duration="{dur}" data-media-start="0" data-track-index="0" data-volume="0"></video>'
                )
                if i == 1:
                    hook_text = str(sc.get("text") or title).strip()
                    if hook_text:
                        parts.append(
                            f'<h1 id="hook" class="clip" data-start="0" data-duration="{min(3.2, dur)}" '
                            f'data-track-index="3">{html.escape(hook_text)}</h1>'
                        )
                credit = credits.get(i, "")
                if credit and sc.get("show_image_credit", False):
                    parts.append(
                        f'<div id="credit{i}" class="clip image-credit" data-start="{start}" data-duration="{dur}" '
                        f'data-track-index="6">{html.escape("Nguồn: " + credit)}</div>'
                    )

            for k, (a, b, ctext) in enumerate(cues):
                cdur = round(max(0.15, b - a), 3)
                cstart = round(a, 3)
                parts.append(
                    f'<div id="sub-{k}" class="clip subtitle" data-start="{cstart}" data-duration="{cdur}" '
                    f'data-track-index="4">{html.escape(ctext)}</div>'
                )

            preserve_brightness = _timeline_has_user_video(script, timeline, priority_user_videos)
            tpl = (ROOT / "templates" / "fast-reel" / "index.template.html").read_text(encoding="utf-8")
            rendered_html = (
                tpl.replace('width=1080, height=1920', f'width={w}, height={h}')
                .replace('data-width="1080" data-height="1920"', f'data-width="{w}" data-height="{h}"' + (' data-natural-video="1"' if preserve_brightness else ""))
                .replace("__TITLE__", html.escape(title))
                .replace("__DURATION__", str(total_duration))
                .replace("__CLIPS__", "\n    ".join(parts))
            )
            if preserve_brightness:
                rendered_html = rendered_html.replace('    <div class="scrim-top"></div>\n', "").replace('    <div class="scrim-bottom"></div>\n', "")
            (ws / "index.html").write_text(rendered_html, encoding="utf-8")

    if review_only:
        lint_ok = not bool(enc_defects)
        lint_detail = "; ".join(enc_defects[:3]) if enc_defects else ""
        review_frames = []
        warnings = [f"Lỗi mã hóa chữ tiếng Việt: {d}" for d in enc_defects]
        word_count = len([w_tok for w_tok in full_text.split() if w_tok.strip()])
        wps = round(word_count / max(0.5, audio_dur), 2)
        target_dur = float(script.get("target_duration") or 0.0)
        if target_dur > 0 and abs(total_duration - target_dur) > 2.0:
            warnings.append(
                f"Thời lượng thực tế ({total_duration:.1f}s) lệch mục tiêu ({target_dur:.1f}s) quá ±2.0s; hãy tạo bản v2 rút gọn/mở rộng lời thoại (giữ nguyên image_prompt)."
            )
        if wps > 5.6:
            warnings.append(f"Nhịp đọc hơi nhanh ({wps} từ/giây); nên rút gọn lời thoại hoặc giảm rate.")
        for item in timeline:
            if item["duration"] < 2.2:
                warnings.append(f"Cảnh {item['index']} ngắn ({item['duration']}s < 2.2s); có thể làm chữ lướt nhanh.")
        if effective_engine == "pro" and _has_local_hyperframes():
            try:
                hf = hyperframes_bin()
                hf_env = _hyperframes_env(ffmpeg_bin, hf)
                r_lint = subprocess.run(hf + ["lint"], cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
                lint_ok = lint_ok and (r_lint.returncode == 0)
                if not lint_ok:
                    lint_detail = (r_lint.stderr or r_lint.stdout or "")[-400:].strip()
                    warnings.append(f"HyperFrames lint cảnh báo: {lint_detail}")
                snap_dir = ws / "review_frames"
                snap_dir.mkdir(parents=True, exist_ok=True)
                sample_indices = sorted({0, len(timeline) // 2, len(timeline) - 1})
                sample_times = [
                    f"{min(max(0.4, total_duration - 0.3), round(float(timeline[idx]['start']) + float(timeline[idx]['duration']) * 0.45, 2)):.2f}"
                    for idx in sample_indices
                ]
                r_snap = subprocess.run(
                    hf + ["snapshot", ".", "--at", ",".join(sample_times), "--no-end", "-o", str(snap_dir), "--json"],
                    cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
                )
                if r_snap.returncode == 0:
                    brace = (r_snap.stdout or "").find("{")
                    if brace >= 0:
                        snap_json = json.loads(r_snap.stdout[brace:])
                        review_frames = [
                            str(Path(fr["path"]))
                            for fr in (snap_json.get("frames") or [])
                            if isinstance(fr, dict) and fr.get("path") and Path(fr["path"]).is_file()
                        ]
            except Exception as snap_exc:
                warnings.append(f"Snapshot tiền kiểm bỏ qua: {str(snap_exc)[:180]}")

        credits_file = _write_credits_file(
            out_dir / "CREDITS.md", source_records, title=title, engine=effective_engine
        )
        _write_credits_file(ws / "CREDITS.md", source_records, title=title, engine=effective_engine)
        manifest = {
            "ok": lint_ok,
            "stage": "review-ready",
            "script_sha256": script_sha,
            "workspace": str(ws),
            "duration": total_duration,
            "audio_duration": round(audio_dur, 2),
            "word_count": word_count,
            "speech_rate_wps": wps,
            "lint_ok": lint_ok,
            "lint_detail": lint_detail,
            "warnings": warnings,
            "review_frames": review_frames,
            "voice": voice_name,
            "engine": effective_engine,
            "cues": [list(c) for c in (cues or [])],
            "word_cues": [list(wc) for wc in (word_cues or [])],
            "narration": str(ws / "input" / "voice.mp3"),
            "subtitles": str(ws / "input" / "voice.srt"),
            "preview": str(ws / "index.html"),
            "credits_file": str(credits_file),
            "sources": {str(key): value for key, value in sorted(source_records.items())},
            "scenes": [
                {"index": item["index"], "start": item["start"], "duration": item["duration"],
                 "visual": str(ws / "input" / f"scene-{item['index']}.mp4"),
                 "caption": item["scene"].get("voice", "")}
                for item in timeline
            ],
        }
        (ws / "review.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    # Step 4: Render via HyperFrames 0.9.106 Pro Engine or upgraded Fast Full HD Engine (with safe auto-fallback)
    final_mp4 = out_dir / "final.mp4"
    hf_quality = str(script.get("quality") or "looks").strip().lower()
    if hf_quality not in ("draft", "looks", "delivery", "standard", "high"):
        hf_quality = "looks"
    engine_used = effective_engine

    def _run_fast_fallback():
        from fast_renderer import render_fast_reel
        call_kwargs = {
            "ffmpeg": ffmpeg_bin,
            "ws": ws,
            "timeline": timeline,
            "total_duration": total_duration,
            "w": w,
            "h": h,
            "title": title,
            "font_bold": ROOT / "assets" / "fonts" / "BeVietnamPro-Bold.ttf",
            "final_mp4": final_mp4,
            "logo_path": brand_logo,
            "cues": cues,
        }
        try:
            sig_params = inspect.signature(render_fast_reel).parameters
            if "word_cues" in sig_params:
                call_kwargs["word_cues"] = word_cues
            if "bgm_path" in sig_params and bgm_wav and bgm_wav.is_file():
                call_kwargs["bgm_path"] = bgm_wav
            if "sfx_events" in sig_params and sfx_events:
                call_kwargs["sfx_events"] = sfx_events
            if "tag_text" in sig_params:
                call_kwargs["tag_text"] = str(script.get("tag") or "TIÊU ĐIỂM").strip()
            if "show_chapters" in sig_params:
                call_kwargs["show_chapters"] = bool(script.get("show_chapters"))
            if "preserve_video_brightness" in sig_params:
                call_kwargs["preserve_video_brightness"] = _timeline_has_user_video(
                    script, timeline, priority_user_videos
                )
        except Exception:
            pass
        render_fast_reel(**call_kwargs)

    if effective_engine == "pro":
        try:
            hf = hyperframes_bin()
            hf_env = _hyperframes_env(ffmpeg_bin, hf)
            workers = min(4, max(2, (os.cpu_count() or 4) // 2))
            r_val = subprocess.run(hf + ["lint"], cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
            if r_val.returncode != 0:
                raise RuntimeError(f"hyperframes lint failed: {(r_val.stderr or r_val.stdout)[-500:]}")
            prefer_hw_gpu = (os.name == "nt" or sys.platform == "darwin") and os.environ.get("VIDEO_FACTORY_NO_GPU") != "1"
            base_render_cmd = hf + ["render", ".", "--workers", str(workers), "--quality", hf_quality, "--fps", "30", "--sdr", "-o", str(final_mp4)]
            r_render = subprocess.run(
                base_render_cmd if prefer_hw_gpu else (base_render_cmd + ["--no-browser-gpu"]),
                cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL,
            )
            if (r_render.returncode != 0 or not final_mp4.is_file()) and prefer_hw_gpu:
                r_render = subprocess.run(
                    base_render_cmd + ["--no-browser-gpu"],
                    cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL,
                )
            if (r_render.returncode != 0 or not final_mp4.is_file()) and os.environ.get("VIDEO_FACTORY_SKIP_BROWSER_ENSURE") != "1":
                err_tail = ((r_render.stderr or "") + "\n" + (r_render.stdout or "")).lower()
                if any(tok in err_tail for tok in ("browser", "chromium", "chrome", "executable", "headless")):
                    subprocess.run(hf + ["browser", "ensure"], cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
                    r_render = subprocess.run(
                        base_render_cmd + ["--no-browser-gpu"],
                        cwd=str(ws), env=hf_env, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL,
                    )
            if r_render.returncode != 0 or not final_mp4.is_file():
                raise RuntimeError(f"hyperframes render failed: {(r_render.stderr or r_render.stdout)[-600:]}")
        except Exception:
            if requested_engine in ("pro", "hyperframes"):
                raise
            engine_used = "fast-fallback"
            _run_fast_fallback()
    else:
        _run_fast_fallback()

    # Step 5: Technical verification (ffprobe + full decode)
    probe = ffprobe_info(final_mp4)
    streams = probe.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    actual_dur = float(probe["format"]["duration"])
    if (vstream.get("width"), vstream.get("height")) != (w, h):
        raise RuntimeError(f"Unexpected dimensions: {vstream.get('width')}x{vstream.get('height')} (expected {w}x{h})")
    if not astream:
        raise RuntimeError("Rendered MP4 is missing audio stream")
    if abs(actual_dur - total_duration) > 1.2:
        raise RuntimeError(f"Duration mismatch: actual={actual_dur:.2f}s expected={total_duration:.2f}s")

    ffmpeg = find_bin("ffmpeg")
    dec = subprocess.run(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(final_mp4), "-f", "null", "-"],
        capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL,
    )
    if dec.returncode != 0:
        raise RuntimeError(f"Full decode check failed: {dec.stderr[-300:]}")

    # Step 6: Stage Telegram-ready copy in OpenClaw media/outbound
    # Optimize > 8 MB masters so Telegram Cloud Bot API sendVideo (30s upload window) never times out on home networks
    OUTBOUND_DIR.mkdir(parents=True, exist_ok=True)
    outbound_mp4 = OUTBOUND_DIR / f"{slug}.mp4"
    if final_mp4.stat().st_size > 8 * 1024 * 1024:
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-y", "-i", str(final_mp4),
             "-c:v", "libx264", "-preset", "fast", "-crf", "22",
             "-maxrate", "3000k", "-bufsize", "6000k", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(outbound_mp4)],
            check=True, timeout=300, stdin=subprocess.DEVNULL,
        )
    else:
        shutil.copy2(final_mp4, outbound_mp4)

    credits_file = _write_credits_file(
        out_dir / "CREDITS.md", source_records, title=title, engine=engine_used
    )
    _write_credits_file(ws / "CREDITS.md", source_records, title=title, engine=engine_used)
    result = {
        "ok": True,
        "job_id": job_id,
        "version": version,
        "title": title,
        "caption": caption,
        "duration": round(actual_dur, 2),
        "width": vstream.get("width"),
        "height": vstream.get("height"),
        "size_bytes": final_mp4.stat().st_size,
        "sha256": sha256_file(final_mp4),
        "video": str(final_mp4),
        "outbound_video": str(outbound_mp4),
        "workspace": str(ws),
        "credits_file": str(credits_file),
        "sources": {str(key): value for key, value in sorted(source_records.items())},
        "engine_used": engine_used,
        "preview_hint": f"npx hyperframes preview \"{ws}\"",
        "elapsed_seconds": round(time.perf_counter() - t0, 1),
    }
    (out_dir / "receipt.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _approval_state_bases() -> tuple[Path, ...]:
    env_state = os.environ.get("OPENCLAW_STATE_DIR", "").strip()
    if env_state:
        return (Path(env_state).resolve(),)
    return (OPENCLAW_DIR, Path.home() / "openclaw")


def _write_pending_video_approval(app_id: str, script_path: Path, title: str, draft_summary: str = "") -> None:
    now_ms = int(time.time() * 1000)
    for base in _approval_state_bases():
        try:
            if base.is_dir():
                marker = base / "pending-video-approval.json"
                marker.write_text(
                    json.dumps(
                        {
                            "app": app_id,
                            "script": str(script_path),
                            "title": title,
                            "topic": title,
                            "updatedAt": now_ms,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                unified_file = base / "unified-app-context.json"
                try:
                    u_doc = json.loads(unified_file.read_text(encoding="utf-8-sig")) if unified_file.is_file() else {"version": 1, "sessions": {}}
                except Exception:
                    u_doc = {"version": 1, "sessions": {}}
                sessions = u_doc.setdefault("sessions", {})
                target_keys = list(sessions.keys()) or ["emtroly:default"]
                for s_key in target_keys:
                    cur_s = sessions.get(s_key) if isinstance(sessions.get(s_key), dict) else {}
                    sessions[s_key] = {
                        **cur_s,
                        "activeApp": "video-factory-ai",
                        "stage": "awaiting_approval",
                        "jobId": script_path.stem,
                        "topic": title,
                        "draftSummary": draft_summary[:1400],
                        "handoff": None,
                        "updatedAt": now_ms,
                    }
                unified_file.write_text(json.dumps(u_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass


def _clear_pending_video_approval(app_id: str) -> None:
    now_ms = int(time.time() * 1000)
    for base in _approval_state_bases():
        try:
            marker = base / "pending-video-approval.json"
            if marker.is_file():
                cur = json.loads(marker.read_text(encoding="utf-8-sig"))
                if cur.get("app") == app_id:
                    marker.unlink(missing_ok=True)
            unified_file = base / "unified-app-context.json"
            if unified_file.is_file():
                u_doc = json.loads(unified_file.read_text(encoding="utf-8-sig"))
                changed = False
                for s_key, s_val in list((u_doc.get("sessions") or {}).items()):
                    if isinstance(s_val, dict) and s_val.get("activeApp") in (app_id, "video-factory-ai"):
                        s_val["stage"] = "rendering"
                        s_val["handoff"] = None
                        s_val["updatedAt"] = now_ms
                        changed = True
                if changed:
                    unified_file.write_text(json.dumps(u_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass


def preview_script_draft(script_path: Path) -> dict:
    raw_doc = json.loads(script_path.read_text(encoding="utf-8-sig"))
    doc = _repair_mojibake_tree(raw_doc)
    if doc != raw_doc:
        script_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    title = str(doc.get("title") or doc.get("job_id") or "Video mới").strip()
    aspect = str(doc.get("aspect_ratio") or "9:16").strip()
    target_dur = doc.get("target_duration")
    scenes = doc.get("scenes") or []
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Script JSON requires non-empty scenes[]")
    priority_vids = _apply_user_video_priority_to_scenes(doc, scenes)
    keep_orig = bool(
        priority_vids
        and (
            doc.get("keep_original_audio") is True
            or str(doc.get("audio_mode") or "").strip().lower() in ("original", "keep_original", "raw_voice")
        )
    )
    total_words = sum(len(str(sc.get("voice") or "").split()) for sc in scenes)
    if keep_orig and priority_vids:
        raw_total = sum(_probe_video_geometry(v)["duration"] for v in priority_vids)
        est_seconds = round(max(3.0, raw_total * 0.92), 1) if raw_total > 0 else round(total_words / 4.7 + 0.5, 1)
    else:
        est_seconds = round(total_words / 4.7 + 0.5, 1)
    lines_out = [
        "📝 KỊCH BẢN VIDEO NGẮN AI (Chờ anh duyệt 1 lần trước khi dựng):",
        f"• Tiêu đề: {title}",
        f"• Khung hình: {aspect} · Thời lượng dự kiến: ~{est_seconds}s" + (f" (mục tiêu {target_dur}s)" if target_dur else ""),
    ]
    if priority_vids:
        audio_lbl = "Giữ giọng thật lọc ồn Studio (-16 LUFS) + Nhạc nền Auto-Ducking" if keep_orig else "Lồng tiếng Piper Quang Huy + Nhạc nền Auto-Ducking & SFX"
        lines_out.append(
            f"• Nguồn hình ưu tiên #1: 📹 Video tự quay của anh ({len(priority_vids)} clip · Cắt nhịp nối tiếp, chỉnh màu & nét Studio Pro)"
        )
        lines_out.append(f"• Âm thanh: {audio_lbl}")
    if doc.get("tag"):
        lines_out.append(f"• Nhãn mở đầu: {doc['tag']}")
    lines_out.append("• Chi tiết từng cảnh:")
    for idx, sc in enumerate(scenes, 1):
        v_txt = str(sc.get("voice") or "").strip()
        extras = []
        if sc.get("text"):
            extras.append(f"Hook: \"{sc['text']}\"")
        if isinstance(sc.get("stat"), dict):
            extras.append(f"KPI: {sc['stat'].get('value', '')} — {sc['stat'].get('label', '')}")
        if isinstance(sc.get("lower_third"), dict):
            extras.append(f"Thẻ: {sc['lower_third'].get('title', '')}")
        extra_str = f" [{'; '.join(extras)}]" if extras else ""
        lines_out.append(f"  {idx}) {v_txt}{extra_str}")
    lines_out.append("")
    cta_verb = "hậu kỳ video tự quay & xuất MP4 Full HD" if priority_vids else "tạo ảnh AI & dựng video"
    lines_out.append(f"👉 Anh nhắn “Duyệt” (hoặc “OK” / “Làm đi”) để em bắt đầu {cta_verb} ngay, hoặc nhắn điểm cần sửa nhé!")
    formatted_str = "\n".join(lines_out)
    _write_pending_video_approval("video-factory", script_path, title, draft_summary=formatted_str)
    return {
        "ok": True,
        "stage": "draft-ready",
        "approved": bool(doc.get("approved") is True),
        "script": str(script_path),
        "title": title,
        "aspect_ratio": aspect,
        "scene_count": len(scenes),
        "word_count": total_words,
        "estimated_seconds": est_seconds,
        "formatted_script": formatted_str,
    }


def main():
    ap = argparse.ArgumentParser(description="Em Trợ Lý Video Factory reel creator")
    ap.add_argument("--script", type=Path, help="Path to JSON script")
    ap.add_argument("--find-recent-videos", action="store_true", help="List recent self-recorded videos staged from Telegram")
    ap.add_argument("--index-video-library", action="store_true", help="Index the configured self-recorded video library")
    ap.add_argument("--search-video-library", metavar="QUERY", help="Search the configured self-recorded video library")
    ap.add_argument("--video-library-dir", type=Path, help="Override the self-recorded video library directory")
    ap.add_argument("--transcribe-video-library", action="store_true", help="Use local faster-whisper while indexing the video library")
    ap.add_argument("--user-videos", nargs="*", default=None, help="Explicit self-recorded video path(s) to prioritize")
    ap.add_argument("--keep-original-audio", action="store_true", help="Keep & master speaker's original voice from self-recorded video")
    ap.add_argument("--draft-only", "--preview-script", dest="draft_only", action="store_true", help="Validate & format script summary for 1-time user approval before generating assets")
    ap.add_argument("--approved", action="store_true", help="Mark script as approved by user (1-time approval confirmed)")
    ap.add_argument("--review-only", action="store_true", help="Prepare scenes, audio and timing for review before final rendering")
    args = ap.parse_args()
    try:
        if args.find_recent_videos:
            vids = discover_recent_telegram_videos()
            details = [{"path": v, **_probe_video_geometry(Path(v))} for v in vids]
            print(json.dumps({"ok": True, "count": len(details), "videos": details}, ensure_ascii=False))
            return 0
        if args.index_video_library or args.search_video_library is not None:
            from video_library import build_index, default_library_dir, search_index

            library_dir = (args.video_library_dir or default_library_dir()).expanduser().resolve()
            index = build_index(library_dir, transcribe=args.transcribe_video_library)
            if args.index_video_library:
                print(json.dumps({"ok": True, "library": str(library_dir), "videos": len(index["videos"])}, ensure_ascii=False))
            else:
                print(json.dumps(search_index(index, args.search_video_library), ensure_ascii=False, indent=2))
            return 0
        if not args.script:
            ap.error("the following arguments are required: --script")
        resolved_script = args.script.resolve()
        if args.user_videos or args.keep_original_audio:
            raw_init = json.loads(resolved_script.read_text(encoding="utf-8-sig"))
            doc_init = _repair_mojibake_tree(raw_init)
            if args.user_videos:
                doc_init["source_videos"] = [str(Path(v).expanduser().resolve()) for v in args.user_videos]
            if args.keep_original_audio:
                doc_init["keep_original_audio"] = True
            resolved_script.write_text(json.dumps(doc_init, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.draft_only:
            res = preview_script_draft(resolved_script)
            print(json.dumps(res, ensure_ascii=False))
            return 0
        raw_doc = json.loads(resolved_script.read_text(encoding="utf-8-sig"))
        doc = _repair_mojibake_tree(raw_doc)
        if args.approved and doc.get("approved") is not True:
            doc["approved"] = True
            resolved_script.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        elif doc != raw_doc:
            resolved_script.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if doc.get("approved") is not True and os.environ.get("VIDEO_FACTORY_AUTO_APPROVE") != "1":
            draft_info = preview_script_draft(resolved_script)
            print(
                json.dumps(
                    {
                        "ok": False,
                        "stage": "awaiting-script-approval",
                        "error": (
                            "BẮT BUỘC DUYỆT KỊCH BẢN TRƯỚC KHI DỰNG VIDEO (duyệt 1 lần): "
                            "Hãy gửi nguyên văn kịch bản tóm tắt trong `formatted_script` cho anh chủ xem và duyệt trước. "
                            "Tuyệt đối chưa sinh ảnh hay render video lúc này. "
                            "Chỉ sau khi anh chủ nhắn đồng ý ('Duyệt' / 'OK' / 'Làm đi') ở lượt tin nhắn tiếp theo, "
                            "hãy đặt \"approved\": true (hoặc truyền --approved) rồi chạy liền mạch --review-only -> job_queue -> worker và gửi MP4."
                        ),
                        "formatted_script": draft_info["formatted_script"],
                        "estimated_seconds": draft_info["estimated_seconds"],
                        "word_count": draft_info["word_count"],
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        _clear_pending_video_approval("video-factory")
        res = build_reel(resolved_script, review_only=args.review_only)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

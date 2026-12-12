# -*- coding: utf-8 -*-
"""Searchable index for a large self-recorded video library.

The index is deliberately a small JSON document so the feature works on a
fresh Windows install without adding a database dependency. Speech text can
come from a sidecar file (``clip.txt``, ``clip.srt`` or ``clip.vtt``) or from
the optional local ``faster-whisper`` package.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Iterable

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
INDEX_NAME = ".video-library-index.json"
TOKEN_RE = re.compile(r"[\wÀ-ỹ]+", re.UNICODE)


def default_library_dir() -> Path:
    """Return the mutable library directory used by the installed runtime."""
    configured = os.environ.get("VIDEO_LIBRARY_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    work_dir = os.environ.get("VIDEO_FACTORY_WORK_DIR", "").strip()
    if work_dir:
        return (Path(work_dir).expanduser() / "video-library").resolve()
    return (Path.home() / "Videos" / "EmTroLy").resolve()


def index_path(library_dir: Path) -> Path:
    return library_dir / INDEX_NAME


def _normalise(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in value if not unicodedata.combining(ch)).lower()


def _tokens(value: str) -> list[str]:
    return [token for token in TOKEN_RE.findall(_normalise(value)) if len(token) > 1]


def _probe(path: Path) -> dict:
    """Read duration and geometry without making ffprobe a hard dependency."""
    ffprobe = os.environ.get("FFPROBE_BIN", "ffprobe")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30, check=True,
        )
        doc = json.loads(result.stdout or "{}")
        fmt = doc.get("format") or {}
        video = next((item for item in (doc.get("streams") or []) if item.get("codec_type") == "video"), {})
        return {
            "duration": round(float(fmt.get("duration") or 0.0), 3),
            "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0),
            "fps": str(video.get("r_frame_rate") or ""),
        }
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return {"duration": 0.0, "width": 0, "height": 0, "fps": ""}


def _sidecar_text(path: Path) -> str:
    """Read a manually supplied transcript/subtitle next to a video."""
    for suffix in (".txt", ".md", ".srt", ".vtt"):
        candidate = path.with_suffix(suffix)
        if not candidate.is_file():
            continue
        try:
            text = candidate.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        # Remove common SRT/VTT timing and sequence lines while retaining words.
        text = re.sub(r"^\s*\d+\s*$", " ", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*(?:WEBVTT|NOTE.*?)\s*$", " ", text, flags=re.MULTILINE | re.IGNORECASE)
        text = re.sub(r"\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->.*", " ", text)
        return re.sub(r"\s+", " ", text).strip()
    return ""


def _transcribe(path: Path, model_size: str = "small") -> tuple[str, list[dict]]:
    """Transcribe locally when faster-whisper is installed; never fail indexing."""
    script = (
        "import json, sys\n"
        "from faster_whisper import WhisperModel\n"
        "p, model_name = sys.argv[1], sys.argv[2]\n"
        "m = WhisperModel(model_name, device='auto', compute_type='auto')\n"
        "segments, _ = m.transcribe(p, language='vi', vad_filter=True, word_timestamps=False)\n"
        "out = []\n"
        "for s in segments:\n"
        "    out.append({'start': round(float(s.start), 3), 'end': round(float(s.end), 3), 'text': s.text.strip()})\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", script, str(path), model_size],
            capture_output=True, text=True, timeout=1800, check=True,
        )
        segments = json.loads(result.stdout or "[]")
        if not isinstance(segments, list):
            return "", []
        clean = [item for item in segments if isinstance(item, dict) and str(item.get("text") or "").strip()]
        return " ".join(str(item["text"]).strip() for item in clean), clean
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return "", []


def _file_key(path: Path, stat: os.stat_result) -> str:
    raw = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def _iter_videos(library_dir: Path) -> Iterable[Path]:
    for path in sorted(library_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in VIDEO_EXTS and path.name != INDEX_NAME:
            yield path


def load_index(library_dir: Path) -> dict:
    path = index_path(library_dir)
    if not path.is_file():
        return {"version": 1, "library": str(library_dir), "videos": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("videos"), list):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 1, "library": str(library_dir), "videos": []}


def build_index(
    library_dir: Path,
    *,
    transcribe: bool = False,
    model_size: str = "small",
    force: bool = False,
) -> dict:
    """Scan the library and persist searchable metadata/transcripts."""
    library_dir = library_dir.expanduser().resolve()
    library_dir.mkdir(parents=True, exist_ok=True)
    previous = load_index(library_dir)
    old_by_path = {str(item.get("path")): item for item in previous.get("videos", []) if isinstance(item, dict)}
    videos: list[dict] = []
    for path in _iter_videos(library_dir):
        try:
            stat = path.stat()
        except OSError:
            continue
        key = _file_key(path, stat)
        old = old_by_path.get(str(path.resolve()))
        if old and old.get("file_key") == key and not force and (not transcribe or old.get("transcript")):
            videos.append(old)
            continue
        metadata = _probe(path)
        transcript = _sidecar_text(path)
        segments: list[dict] = []
        if transcribe and not transcript:
            transcript, segments = _transcribe(path, model_size=model_size)
        elif old and old.get("transcript") and not transcript:
            transcript = str(old.get("transcript") or "")
            segments = old.get("segments") or []
        rel = str(path.relative_to(library_dir))
        searchable = " ".join((path.stem, rel, transcript))
        videos.append({
            "path": str(path.resolve()),
            "relative_path": rel,
            "file_key": key,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "duration": metadata["duration"],
            "width": metadata["width"],
            "height": metadata["height"],
            "fps": metadata["fps"],
            "transcript": transcript,
            "segments": segments,
            "search": _normalise(searchable),
            "indexed_at": time.time(),
        })
    result = {"version": 1, "library": str(library_dir), "updated_at": time.time(), "videos": videos}
    index_path(library_dir).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def search_index(index: dict, query: str, *, limit: int = 5, min_duration: float = 0.0) -> list[dict]:
    """Rank clips by transcript/path term overlap and usable duration."""
    wanted = _tokens(query)
    if not wanted:
        return []
    ranked: list[tuple[float, dict]] = []
    for item in index.get("videos", []):
        if not isinstance(item, dict) or not Path(str(item.get("path") or "")).is_file():
            continue
        duration = float(item.get("duration") or 0.0)
        if min_duration and duration and duration < min_duration:
            continue
        haystack = str(item.get("search") or _normalise(" ".join((item.get("relative_path"), item.get("transcript")))))
        score = sum(2.0 if token in haystack.split() else 0.0 for token in wanted)
        score += sum(0.25 for token in wanted if token in haystack)
        if score <= 0:
            continue
        # Prefer a clip long enough for the scene, then newer files as a tie-breaker.
        score += min(duration / 60.0, 1.0) * 0.05
        ranked.append((score, item))
    ranked.sort(key=lambda pair: (pair[0], float(pair[1].get("mtime") or 0.0)), reverse=True)
    return [item for _, item in ranked[: max(1, limit)]]


def select_video(
    library_dir: Path,
    query: str,
    *,
    duration: float = 0.0,
    exclude: Iterable[str] = (),
    transcribe: bool = False,
    model_size: str = "small",
) -> dict | None:
    """Index (incrementally) and return the best matching self-recorded clip."""
    library_dir = library_dir.expanduser().resolve()
    idx = build_index(library_dir, transcribe=transcribe, model_size=model_size)
    excluded = {str(Path(p).expanduser().resolve()).lower() for p in exclude}
    matches = [item for item in search_index(idx, query, limit=20, min_duration=duration) if str(item.get("path", "")).lower() not in excluded]
    return matches[0] if matches else None


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Index and search Em Tro Ly self-recorded videos")
    parser.add_argument("command", choices=("index", "search"))
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--library", type=Path, default=default_library_dir())
    parser.add_argument("--transcribe", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if args.command == "index":
        result = build_index(args.library, transcribe=args.transcribe, force=args.force)
        print(json.dumps({"ok": True, "library": result["library"], "videos": len(result["videos"])}, ensure_ascii=False))
        return 0
    result = load_index(args.library)
    if not result.get("videos"):
        result = build_index(args.library)
    print(json.dumps(search_index(result, args.query, limit=args.limit), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())

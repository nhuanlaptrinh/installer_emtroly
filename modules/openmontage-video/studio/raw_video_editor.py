"""Smart Pre-Recorded Video Editor & Multi-Clip Montage Engine ("Ghép & Dựng Video Quay Sẵn").

Capabilities:
1. Multi-clip ingestion (.mp4, .mov, .mkv, .webm) — talking-head takes + screen recordings.
2. Vietnamese Speech-to-Text (`faster-whisper` word timestamps -> OpenAI Whisper fallback -> FFmpeg `silencedetect` speech islands).
3. Automatic Jump-Cut Silence Removal (> 0.38s dead air trimmed with breath padding).
4. Automatic Retake / Stumble Deduplication (drops false starts when speaker repeats a sentence).
5. Text-Based Editing support (toggle/edit/reorder segments from Web Studio).
6. Seamless A-Roll + Screen/B-Roll assembly with 35ms audio crossfades, alternating Punch-In Zoom (1.0x <-> 1.09x),
   J/L-Cut B-Roll cutaways, Motion Callout Cards, Split-Screen, and Picture-in-Picture (PiP).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from audio_studio import chunk_caption_cues, find_media_bin, probe_duration

FOOTAGE_LAYOUTS: list[dict[str, str]] = [
    {
        "id": "cutaway",
        "label": "Toàn Màn Hình + Zoom Nhịp Cắt + Tự Chèn B-Roll & Thẻ Đồ Họa (Chuẩn Vlog / Chia Sẻ)",
    },
    {
        "id": "split_vertical",
        "label": "Chia Đôi Khung Hình: Trên Màn Hình Demo – Dưới Mặt Diễn Giả (Chuẩn Reels Hướng Dẫn)",
    },
    {
        "id": "pip",
        "label": "Màn Hình Demo Toàn Khung + Ô Diễn Giả Bo Góc Góc Dưới (Picture-in-Picture)",
    },
]


def probe_media_info(path: Path) -> dict[str, Any]:
    res = subprocess.run(
        [
            find_media_bin("ffprobe"), "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    info: dict[str, Any] = {
        "path": str(path.resolve()),
        "name": path.name,
        "duration": 0.0,
        "width": 1920,
        "height": 1080,
        "hasAudio": False,
        "fps": 30.0,
    }
    if res.returncode != 0:
        return info
    try:
        data = json.loads(res.stdout or "{}")
        fmt = data.get("format") or {}
        info["duration"] = round(float(fmt.get("duration") or 0.0), 3)
        for st in data.get("streams") or []:
            if st.get("codec_type") == "video" and info["width"] == 1920:
                w = int(st.get("width") or 1920)
                h = int(st.get("height") or 1080)
                # Respect rotation metadata on mobile phone videos
                rot = 0
                for sd in st.get("side_data_list") or []:
                    if "rotation" in sd:
                        rot = abs(int(float(sd["rotation"])))
                tags_rot = st.get("tags", {}).get("rotate")
                if tags_rot:
                    rot = abs(int(float(tags_rot)))
                if rot in (90, 270):
                    w, h = h, w
                info["width"] = w
                info["height"] = h
            elif st.get("codec_type") == "audio":
                info["hasAudio"] = True
    except Exception:
        pass
    return info


def _norm_tokens(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return [t for t in re.sub(r"[^a-z0-9\s]+", " ", stripped).split() if t]


def _detect_speech_islands_ffmpeg(audio_or_video: Path, total_dur: float) -> list[dict[str, Any]]:
    """Fallback speech-island detector via FFmpeg silencedetect when STT is unavailable or clip has non-verbal speech."""
    res = subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(audio_or_video),
            "-af", "silencedetect=noise=-33dB:d=0.40",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    stderr = res.stderr or ""
    sil_starts = [float(m.group(1)) for m in re.finditer(r"silence_start:\s*([0-9.]+)", stderr)]
    sil_ends = [float(m.group(1)) for m in re.finditer(r"silence_end:\s*([0-9.]+)", stderr)]

    silences: list[tuple[float, float]] = []
    for i, s_start in enumerate(sil_starts):
        s_end = sil_ends[i] if i < len(sil_ends) else total_dur
        if s_end > s_start:
            silences.append((s_start, s_end))

    islands: list[dict[str, Any]] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start - cursor >= 0.45:
            islands.append(
                {
                    "start": round(max(0.0, cursor - 0.08), 3),
                    "end": round(min(total_dur, s_start + 0.12), 3),
                    "text": "",
                    "words": [],
                }
            )
        cursor = s_end
    if total_dur - cursor >= 0.45:
        islands.append(
            {
                "start": round(max(0.0, cursor - 0.08), 3),
                "end": round(total_dur, 3),
                "text": "",
                "words": [],
            }
        )
    if not islands and total_dur > 0.2:
        islands.append({"start": 0.0, "end": round(total_dur, 3), "text": "", "words": []})
    return islands


_RAW_WHISPER_MODEL: Any = None


def transcribe_video_clip(clip_path: Path, work_dir: Path, total_dur: float) -> list[dict[str, Any]]:
    """Extract speech segments + exact word timestamps, splitting cleanly across silences > 0.42s."""
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_16k = work_dir / f"{clip_path.stem}_16k.wav"
    res = subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(clip_path),
            "-vn", "-af", "highpass=f=80,lowpass=f=8000,dynaudnorm",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            str(wav_16k),
        ],
        capture_output=True,
        timeout=90,
        stdin=subprocess.DEVNULL,
    )
    if res.returncode != 0 or not wav_16k.is_file():
        return [{"start": 0.0, "end": round(total_dur, 3), "text": "", "words": []}]

    global _RAW_WHISPER_MODEL
    try:
        if os.environ.get("EMTROLY_SKIP_WHISPER", "").strip() == "1":
            raise RuntimeError("whisper-disabled")
        from faster_whisper import WhisperModel

        if _RAW_WHISPER_MODEL is None:
            _RAW_WHISPER_MODEL = WhisperModel("base", device="cpu", compute_type="int8")

        raw_segs, _ = _RAW_WHISPER_MODEL.transcribe(
            str(wav_16k),
            language="vi",
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 380, "speech_pad_ms": 120},
        )

        # Collect all words and split into tight jump-cut phrases whenever silence gap > 0.42s
        all_words: list[dict[str, Any]] = []
        fallback_segs: list[dict[str, Any]] = []
        for seg in raw_segs:
            seg_txt = str(seg.text or "").strip()
            if seg.words:
                for w in seg.words:
                    wt = str(w.word or "").strip()
                    if wt:
                        all_words.append(
                            {
                                "text": wt,
                                "start": round(float(w.start), 3),
                                "end": round(float(w.end), 3),
                            }
                        )
            elif seg_txt:
                fallback_segs.append(
                    {
                        "start": round(max(0.0, float(seg.start) - 0.08), 3),
                        "end": round(min(total_dur, float(seg.end) + 0.12), 3),
                        "text": seg_txt,
                        "words": [],
                    }
                )

        wav_16k.unlink(missing_ok=True)

        if all_words:
            phrases: list[dict[str, Any]] = []
            cur_words: list[dict[str, Any]] = []
            for w in all_words:
                if cur_words:
                    gap = w["start"] - cur_words[-1]["end"]
                    prev_punct = cur_words[-1]["text"].endswith((".", "!", "?", "…"))
                    if gap > 0.44 or (prev_punct and gap > 0.22 and len(cur_words) >= 5) or len(cur_words) >= 18:
                        p_start = round(max(0.0, cur_words[0]["start"] - 0.09), 3)
                        p_end = round(min(total_dur, cur_words[-1]["end"] + 0.13), 3)
                        phrases.append(
                            {
                                "start": p_start,
                                "end": max(round(p_start + 0.25, 3), p_end),
                                "text": " ".join(x["text"] for x in cur_words).strip(),
                                "words": list(cur_words),
                            }
                        )
                        cur_words = []
                cur_words.append(w)

            if cur_words:
                p_start = round(max(0.0, cur_words[0]["start"] - 0.09), 3)
                p_end = round(min(total_dur, cur_words[-1]["end"] + 0.15), 3)
                phrases.append(
                    {
                        "start": p_start,
                        "end": max(round(p_start + 0.25, 3), p_end),
                        "text": " ".join(x["text"] for x in cur_words).strip(),
                        "words": list(cur_words),
                    }
                )
            # Merge ultra-short fragments (< 0.45s) with neighbor if adjacent
            merged: list[dict[str, Any]] = []
            for ph in phrases:
                if merged and (ph["end"] - ph["start"] < 0.45) and (ph["start"] - merged[-1]["end"] < 0.35):
                    merged[-1]["end"] = ph["end"]
                    merged[-1]["text"] = (merged[-1]["text"] + " " + ph["text"]).strip()
                    merged[-1]["words"].extend(ph["words"])
                else:
                    merged.append(ph)
            if merged:
                return merged
        if fallback_segs:
            return fallback_segs
    except Exception:
        wav_16k.unlink(missing_ok=True)

    return _detect_speech_islands_ffmpeg(clip_path, total_dur)


def _flag_retake_duplicates(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect stumbled false-starts / repeated sentences and disable the earlier inferior take."""
    n = len(segments)
    for i in range(n - 1):
        if not segments[i].get("enabled", True):
            continue
        t1 = _norm_tokens(segments[i].get("text") or "")
        if len(t1) < 3:
            continue
        for j in range(i + 1, min(n, i + 4)):
            t2 = _norm_tokens(segments[j].get("text") or "")
            if len(t2) < 3:
                continue
            # Check prefix match (false start repeated cleanly) or high Jaccard overlap
            prefix_len = min(4, len(t1), len(t2))
            same_opening = t1[:prefix_len] == t2[:prefix_len]
            overlap = len(set(t1) & set(t2)) / float(max(1, min(len(set(t1)), len(set(t2)))))
            if (same_opening and len(t2) >= len(t1)) or (overlap >= 0.74 and len(t2) >= len(t1) - 1):
                segments[i]["enabled"] = False
                segments[i]["dropReason"] = "Tự động lược bỏ câu nói nháp / lặp lại"
                break
    return segments


def analyze_raw_clips(
    clip_paths: list[Path],
    work_dir: Path,
    trim_silence: bool = True,
    remove_retakes: bool = True,
) -> dict[str, Any]:
    """Analyze 1+ raw clips, detect speaker vs screen roles, transcribe & build smart rough-cut segments."""
    work_dir.mkdir(parents=True, exist_ok=True)
    clips_meta: list[dict[str, Any]] = []
    speaker_segments: list[dict[str, Any]] = []

    for c_idx, raw_p in enumerate(clip_paths):
        p = Path(raw_p).resolve()
        if not p.is_file():
            continue
        meta = probe_media_info(p)
        dur = float(meta["duration"])
        if dur <= 0.1:
            continue

        name_low = p.stem.lower()
        looks_like_screen = (not meta["hasAudio"]) or any(
            kw in name_low for kw in ("screen", "man_hinh", "man-hinh", "manhinh", "obs", "demo", "record")
        )

        phrases: list[dict[str, Any]] = []
        if meta["hasAudio"] and trim_silence:
            phrases = transcribe_video_clip(p, work_dir, dur)
        elif meta["hasAudio"]:
            phrases = [{"start": 0.0, "end": round(dur, 3), "text": "", "words": []}]

        has_spoken_words = any(bool((ph.get("text") or "").strip()) for ph in phrases)
        # If there are >=2 clips and this clip has zero spoken words (or no audio), classify it as Screen/B-Roll!
        role = "screen" if (len(clip_paths) >= 2 and (looks_like_screen and not has_spoken_words)) else "speaker"

        clip_id = f"clip_{c_idx + 1}"
        clips_meta.append(
            {
                "clipId": clip_id,
                "index": c_idx,
                "name": p.name,
                "path": str(p),
                "duration": dur,
                "width": meta["width"],
                "height": meta["height"],
                "hasAudio": meta["hasAudio"],
                "role": role,
            }
        )

        if role == "speaker":
            if not phrases:
                phrases = [{"start": 0.0, "end": round(dur, 3), "text": f"Đoạn quay {c_idx + 1}", "words": []}]
            for s_idx, ph in enumerate(phrases, 1):
                speaker_segments.append(
                    {
                        "segmentId": f"{clip_id}_s{s_idx}",
                        "clipId": clip_id,
                        "clipIndex": c_idx,
                        "clipName": p.name,
                        "clipPath": str(p),
                        "startSec": round(float(ph["start"]), 3),
                        "endSec": round(float(ph["end"]), 3),
                        "durationSec": round(max(0.2, float(ph["end"]) - float(ph["start"])), 3),
                        "text": str(ph.get("text") or "").strip(),
                        "words": ph.get("words") or [],
                        "enabled": True,
                        "dropReason": "",
                    }
                )

    # Edge case: all clips had no speech -> treat first clip as primary visual track
    if not speaker_segments and clips_meta:
        first = clips_meta[0]
        first["role"] = "speaker"
        speaker_segments.append(
            {
                "segmentId": "clip_1_s1",
                "clipId": first["clipId"],
                "clipIndex": 0,
                "clipName": first["name"],
                "clipPath": first["path"],
                "startSec": 0.0,
                "endSec": round(float(first["duration"]), 3),
                "durationSec": round(float(first["duration"]), 3),
                "text": "",
                "words": [],
                "enabled": True,
                "dropReason": "",
            }
        )

    if remove_retakes and len(speaker_segments) > 1:
        speaker_segments = _flag_retake_duplicates(speaker_segments)
        # Ensure at least one segment stays enabled
        if not any(s.get("enabled") for s in speaker_segments):
            speaker_segments[-1]["enabled"] = True
            speaker_segments[-1]["dropReason"] = ""

    raw_total = round(sum(float(c["duration"]) for c in clips_meta if c["role"] == "speaker"), 2)
    kept_total = round(sum(float(s["durationSec"]) for s in speaker_segments if s.get("enabled")), 2)
    has_screen_clip = any(c["role"] == "screen" for c in clips_meta)
    suggested_layout = "split_vertical" if has_screen_clip else "cutaway"

    return {
        "clips": clips_meta,
        "segments": speaker_segments,
        "rawDurationSec": raw_total,
        "editedDurationSec": kept_total,
        "savedSeconds": round(max(0.0, raw_total - kept_total), 2),
        "hasScreenClip": has_screen_clip,
        "suggestedLayout": suggested_layout,
    }


def assemble_edited_footage(
    analysis: dict[str, Any],
    aspect: str,
    public_dir: Path,
    audio_dir: Path,
    segments_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Trim, level audio, stitch enabled speaker segments seamlessly, and map exact timeline captions."""
    public_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = audio_dir / "_cuts_tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    target_w, target_h = (1080, 1920) if aspect == "9:16" else ((1080, 1080) if aspect == "1:1" else (1920, 1080))
    raw_segments = segments_override if segments_override is not None else (analysis.get("segments") or [])
    enabled_segs = [s for s in raw_segments if s.get("enabled", True)]
    if not enabled_segs and raw_segments:
        enabled_segs = [raw_segments[0]]
    if not enabled_segs:
        raise RuntimeError("Không tìm thấy đoạn video hợp lệ nào để ghép nối.")

    part_videos: list[Path] = []
    part_wavs: list[Path] = []
    timeline_cuts: list[dict[str, Any]] = []
    captions: list[dict[str, Any]] = []

    cursor_sec = 0.0
    prev_clip_path = ""
    zoom_toggle = False

    vf_norm = (
        f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{target_h},setsar=1,fps=30"
    )

    for idx, seg in enumerate(enabled_segs, 1):
        c_path = Path(str(seg["clipPath"])).resolve()
        s_in = max(0.0, float(seg["startSec"]))
        s_out = max(s_in + 0.20, float(seg["endSec"]))
        dur_req = s_out - s_in

        v_part = tmp_dir / f"vpart_{idx:03d}.mp4"
        a_part = tmp_dir / f"apart_{idx:03d}.wav"

        # 1. Extract frame-accurate normalized video segment (muted, constant 30fps, keyframe every 1s)
        subprocess.run(
            [
                find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-ss", f"{s_in:.3f}", "-t", f"{dur_req:.3f}",
                "-i", str(c_path),
                "-vf", vf_norm,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                "-pix_fmt", "yuv420p", "-r", "30", "-g", "30", "-an",
                str(v_part),
            ],
            check=True,
            timeout=120,
            stdin=subprocess.DEVNULL,
        )

        # 2. Extract cleaned & speech-leveled audio segment with tiny 20ms anti-click micro-fades
        fade_out_st = max(0.02, dur_req - 0.025)
        af_clean = (
            f"highpass=f=75,lowpass=f=12500,afftdn=nf=-22,"
            f"acompressor=threshold=-18dB:ratio=2.8:attack=8:release=110,"
            f"afade=t=in:st=0:d=0.020,afade=t=out:st={fade_out_st:.3f}:d=0.025"
        )
        a_res = subprocess.run(
            [
                find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                "-ss", f"{s_in:.3f}", "-t", f"{dur_req:.3f}",
                "-i", str(c_path),
                "-vn", "-af", af_clean,
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
                str(a_part),
            ],
            capture_output=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
        )
        v_dur = probe_duration(v_part) or dur_req
        if a_res.returncode != 0 or not a_part.is_file():
            # Clip had no audio track -> synthesize matching silence
            subprocess.run(
                [
                    find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-t", f"{v_dur:.3f}", "-c:a", "pcm_s16le", str(a_part),
                ],
                check=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )

        # Alternating Punch-In Zoom when jump-cutting inside the same camera angle!
        if str(c_path) == prev_clip_path:
            zoom_toggle = not zoom_toggle
        else:
            zoom_toggle = False
        prev_clip_path = str(c_path)
        zoom_scale = 1.085 if zoom_toggle else 1.0

        seg_start_out = round(cursor_sec, 3)
        seg_end_out = round(cursor_sec + v_dur, 3)

        # Map original word timestamps onto stitched output timeline
        raw_words = seg.get("words") or []
        disp_text = str(seg.get("text") or "").strip()
        mapped_words: list[dict[str, Any]] = []
        if raw_words:
            for rw in raw_words:
                w_txt = str(rw.get("text") or rw.get("word") or "").strip()
                if not w_txt:
                    continue
                rel_s = max(0.0, float(rw.get("start", s_in)) - s_in)
                rel_e = min(v_dur, max(rel_s + 0.05, float(rw.get("end", s_in + 0.1)) - s_in))
                mapped_words.append(
                    {
                        "text": w_txt,
                        "startSec": round(seg_start_out + rel_s, 3),
                        "endSec": round(seg_start_out + rel_e, 3),
                    }
                )
        if disp_text:
            captions.extend(chunk_caption_cues(disp_text, mapped_words, seg_start_out, seg_end_out))

        timeline_cuts.append(
            {
                "index": idx,
                "segmentId": seg.get("segmentId") or f"seg_{idx}",
                "clipName": seg.get("clipName") or c_path.name,
                "startSec": seg_start_out,
                "endSec": seg_end_out,
                "durationSec": round(v_dur, 3),
                "zoomScale": zoom_scale,
                "text": disp_text,
            }
        )

        part_videos.append(v_part)
        part_wavs.append(a_part)
        cursor_sec = seg_end_out

    # Concatenate normalized video cuts cleanly
    v_list = tmp_dir / "vconcat.txt"
    v_list.write_text(
        "\n".join("file '" + vp.resolve().as_posix().replace("'", "'\\''") + "'" for vp in part_videos) + "\n",
        encoding="utf-8",
    )
    aroll_mp4 = public_dir / "aroll_master.mp4"
    subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(v_list),
            "-c:v", "copy", "-movflags", "+faststart",
            str(aroll_mp4),
        ],
        check=True,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )

    # Concatenate speech audio cuts and normalize loudness to broadcast -15 LUFS
    a_list = tmp_dir / "aconcat.txt"
    a_list.write_text(
        "\n".join("file '" + ap.resolve().as_posix().replace("'", "'\\''") + "'" for ap in part_wavs) + "\n",
        encoding="utf-8",
    )
    vo_concat = tmp_dir / "vo_concat.wav"
    vo_master = audio_dir / "footage_voice.wav"
    subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(a_list),
            "-c:a", "pcm_s16le", str(vo_concat),
        ],
        check=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
            "-i", str(vo_concat),
            "-af", "loudnorm=I=-15:TP=-1.5:LRA=8",
            "-ar", "48000", "-ac", "2", str(vo_master),
        ],
        check=False,
        timeout=90,
        stdin=subprocess.DEVNULL,
    )
    if not vo_master.is_file():
        shutil.copy2(vo_concat, vo_master)

    total_dur = probe_duration(aroll_mp4) or round(cursor_sec, 3)

    # Prepare optional secondary Screen/Demo track if user supplied a screen clip
    screen_clips = [c for c in (analysis.get("clips") or []) if c.get("role") == "screen"]
    screen_file = ""
    if screen_clips:
        sc_src = Path(str(screen_clips[0]["path"])).resolve()
        if sc_src.is_file():
            sc_dst = public_dir / "screen_master.mp4"
            sc_vf = (
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=0x080D1A,setsar=1,fps=30"
            )
            subprocess.run(
                [
                    find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                    "-stream_loop", "-1", "-i", str(sc_src),
                    "-t", f"{total_dur:.3f}",
                    "-vf", sc_vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p", "-r", "30", "-g", "30", "-an",
                    str(sc_dst),
                ],
                check=False,
                timeout=180,
                stdin=subprocess.DEVNULL,
            )
            if sc_dst.is_file():
                screen_file = "screen_master.mp4"

    shutil.rmtree(tmp_dir, ignore_errors=True)
    full_transcript = " ".join(c["text"] for c in timeline_cuts if c.get("text")).strip()

    return {
        "arollFile": "aroll_master.mp4",
        "screenFile": screen_file,
        "voiceWav": vo_master,
        "durationSeconds": round(total_dur, 3),
        "timelineCuts": timeline_cuts,
        "captions": captions,
        "fullTranscript": full_transcript,
    }

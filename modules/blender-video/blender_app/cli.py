#!/usr/bin/env python3
"""Blender 3D Broadcast Studio CLI — AI Storyboard, Piper Quang Huy TTS, 3D EEVEE Stage & Broadcast Glass HUD."""
from __future__ import annotations

import argparse
from array import array
import base64
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "Pillow"],
        check=False,
        stdin=subprocess.DEVNULL,
    )
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
CODEX_BASE_URL = "https://codex.anhlaptrinh.vn/v1"
CHAT_MODELS = ("cx/gpt-6.3-astra", "gpt-6.2-astra", "cx/gpt-5.4")
IMAGE_MODEL = "cx/gpt-image-2"

ASPECT_MAP = {
    "9:16": (1080, 1920, "1024x1536"),
    "16:9": (1920, 1080, "1536x1024"),
    "1:1": (1080, 1080, "1024x1024"),
}


def _cache_root() -> Path:
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = (Path(local) / "EmTroLy" / "Apps" / "blender-video") if (os.name == "nt" and local) else ROOT.parent
    c = base / ".cache"
    c.mkdir(parents=True, exist_ok=True)
    return c


def blender_exe() -> str:
    explicit = os.environ.get("BLENDER_EXE", "").strip()
    candidates: list[str | None] = [explicit, shutil.which("blender"), shutil.which("blender.exe")]
    if os.name == "nt":
        for prog_env in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
            p_base = os.environ.get(prog_env, "").strip()
            if not p_base:
                continue
            bf = Path(p_base) / "Blender Foundation"
            if bf.is_dir():
                for exe in sorted(bf.glob("Blender*/blender.exe"), reverse=True):
                    candidates.append(str(exe))
        bf_default = Path(r"C:\Program Files\Blender Foundation")
        if bf_default.is_dir():
            for exe in sorted(bf_default.glob("Blender*/blender.exe"), reverse=True):
                candidates.append(str(exe))
    elif sys.platform == "darwin":
        candidates.append("/Applications/Blender.app/Contents/MacOS/Blender")
    else:
        candidates.extend(["/snap/bin/blender", "/usr/bin/blender", "/usr/local/bin/blender"])

    for value in candidates:
        if value and Path(value).is_file():
            return str(Path(value))
    raise RuntimeError("Không tìm thấy Blender. Cài Blender (4.x/5.x) hoặc đặt biến BLENDER_EXE.")


def find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    dirs: list[Path] = []
    for oc in (home / "openclaw", home / ".openclaw"):
        if (oc / "tools").is_dir():
            dirs.append(oc / "tools")
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        la = Path(local_app)
        deps = la / "MemberInstaller" / "dependencies"
        if deps.is_dir():
            dirs.extend(sorted(deps.glob("ffmpeg-*/bin"), reverse=True))
        dirs.append(la / "Microsoft" / "WinGet" / "Links")
        wg = la / "Microsoft" / "WinGet" / "Packages"
        if wg.is_dir():
            dirs.extend(sorted(wg.glob("Gyan.FFmpeg*/*/bin"), reverse=True))
    dirs.extend([Path(r"C:\ffmpeg\bin"), Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")])
    exts = (f"{name}.exe", name) if os.name == "nt" else (name,)
    for d in dirs:
        if d.is_dir():
            for ex in exts:
                cand = d / ex
                if cand.is_file():
                    return str(cand)
    raise RuntimeError(f"Không tìm thấy công cụ media bắt buộc: {name}")


def _clean_key(raw: str) -> str:
    s = str(raw or "").replace("\ufeff", "").strip().strip("\"'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip().strip("\"'").strip()
    if not s or any(ch in s for ch in ("\r", "\n", " ", "\t")):
        return ""
    if s.lower() in ("your_key_here", "none", "null") or s.lower().startswith(("sk-your", "${", "{", "<")):
        return ""
    return s


def load_codex_keys() -> list[str]:
    ordered: list[str] = []

    def _add(v: str) -> None:
        c = _clean_key(v)
        if c and c not in ordered:
            ordered.append(c)

    for k_env in ("TOKEN_CODEX_API_KEY", "PBAI_CODEX_API_KEY", "OPENAI_API_KEY"):
        _add(os.environ.get(k_env, ""))
    home = Path.home()
    for sf in (
        home / "openclaw" / "member-provider.secret",
        *sorted(home.glob(".openclaw-member-*/member-provider.secret")),
        home / ".openclaw" / "member-provider.secret",
    ):
        try:
            if sf.is_file():
                _add(sf.read_text(encoding="utf-8-sig"))
        except OSError:
            pass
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
                    _add(str(ad.get("OPENAI_API_KEY") or ""))
        except Exception:
            pass
    return ordered


def probe_media(path: Path) -> dict:
    ffprobe = find_bin("ffprobe")
    res = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries", "format=duration",
            "-show_entries", "stream=codec_type,width,height",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    info = {"duration": 0.0, "has_audio": False, "width": 1080, "height": 1920}
    try:
        doc = json.loads(res.stdout or "{}")
        info["duration"] = max(0.0, float((doc.get("format") or {}).get("duration") or 0.0))
        for st in (doc.get("streams") or []):
            if st.get("codec_type") == "video":
                info["width"] = int(st.get("width") or 1080)
                info["height"] = int(st.get("height") or 1920)
            elif st.get("codec_type") == "audio":
                info["has_audio"] = True
    except Exception:
        pass
    return info


def plan_3d_storyboard(prompt: str, target_seconds: float, aspect: str) -> dict:
    clean_topic = re.sub(r"^/?(?:blendervideo|vdblender|blender)\b[\s:,-]*", "", (prompt or "").strip(), flags=re.I).strip()
    if not clean_topic:
        clean_topic = "Tự động hóa quy trình làm việc thông minh với AI"

    sys_prompt = (
        "Bạn là Đạo diễn 3D Broadcast Studio của Em Trợ Lý. Hãy lên kịch bản video 3D Blender 3 cảnh ngắn gọn, "
        "súc tích, tiếng Việt chuẩn xác, không sáo rỗng, tổng lời thoại khớp thời lượng mục tiêu (~3.6 từ/giây). "
        "Mọi image_prompt BẮT BUỘC dùng tông nền tối sang trọng đồng bộ (deep midnight sapphire & obsidian glass studio palette, "
        "glowing electric cyan & warm gold rim lighting, TUYỆT ĐỐI KHÔNG dùng nền trắng sáng 'white background', không chứa chữ/text, không watermark). "
        "Trả về DUY NHẤT JSON hợp lệ theo mẫu:\n"
        '{"title": "Tiêu đề ngắn 5-8 từ", "tag": "NHÃN 2-3 TỪ IN HOA", "scenes": ['
        '{"eyebrow": "BƯỚC 01 · MỞ ĐẦU", "headline": "Tiêu đề cảnh 1 (4-7 từ)", "kpi_value": "3D", "kpi_label": "Mô phỏng trực quan", '
        '"voice": "Câu thoại cảnh 1 tự nhiên...", "image_prompt": "Detailed English prompt in deep midnight sapphire glass studio with cyan and warm gold lighting, no white background, no text, no watermark"},'
        '{"eyebrow": "BƯỚC 02 · TỐI ƯU", "headline": "Tiêu đề cảnh 2 (4-7 từ)", "kpi_value": "10x", "kpi_label": "Tốc độ xử lý", '
        '"voice": "Câu thoại cảnh 2...", "image_prompt": "Detailed English prompt for scene 2 in cohesive dark sapphire studio palette with cyan/gold accents, no text, no watermark"},'
        '{"eyebrow": "BƯỚC 03 · KẾT QUẢ", "headline": "Tiêu đề cảnh 3 (4-7 từ)", "kpi_value": "95%", "kpi_label": "Độ chính xác", '
        '"voice": "Câu thoại kết thúc cảnh 3...", "image_prompt": "Detailed English prompt for scene 3 in cohesive dark sapphire studio palette with emerald/cyan/gold glow, no text, no watermark"}]}'
    )
    target_words = max(24, min(68, int(round(target_seconds * 3.5))))
    user_msg = f"Chủ đề: {clean_topic}\nThời lượng mục tiêu: {target_seconds:.0f} giây (~{target_words} từ tiếng Việt). Khung hình: {aspect}."

    for key in load_codex_keys():
        for model in CHAT_MODELS:
            body = json.dumps({
                "model": model,
                "temperature": 0.45,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ],
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                f"{CODEX_BASE_URL}/chat/completions",
                data=body,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "EmTroLy-Blender3D/2.0"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                txt = (((raw.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
                s_idx, e_idx = txt.find("{"), txt.rfind("}")
                if s_idx >= 0 and e_idx > s_idx:
                    parsed = json.loads(txt[s_idx : e_idx + 1])
                    if isinstance(parsed.get("scenes"), list) and len(parsed["scenes"]) >= 2:
                        parsed["topic"] = clean_topic
                        parsed["aspect_ratio"] = aspect
                        parsed["target_duration"] = target_seconds
                        return parsed
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    break
            except Exception:
                continue

    # Deterministic high-craft offline fallback storyboard
    short = clean_topic[:46]
    return {
        "title": short[0].upper() + short[1:],
        "tag": "BLENDER 3D AI",
        "topic": clean_topic,
        "aspect_ratio": aspect,
        "target_duration": target_seconds,
        "scenes": [
            {
                "eyebrow": "CẢNH 01 · TẦM NHÌN 3D",
                "headline": short[0].upper() + short[1:36],
                "kpi_value": "3D",
                "kpi_label": "Không gian Studio",
                "voice": f"Khám phá {short.lower()} trực quan sống động ngay trong không gian ba chiều chuẩn Studio.",
                "image_prompt": f"Futuristic sleek 3D holographic tech studio showcase illustrating {short}, cyan and warm gold studio rim lighting, ultra sharp editorial photography, no text, no watermark",
            },
            {
                "eyebrow": "CẢNH 02 · HỆ THỐNG HÓA",
                "headline": "Quy Trình Rõ Ràng Từng Bước",
                "kpi_value": "10x",
                "kpi_label": "Hiệu suất thực thi",
                "voice": "Mọi dữ liệu và quy trình phức tạp đều được chuẩn hóa thành từng khối trực quan, chính xác.",
                "image_prompt": "Sleek dark glass analytics command interface with glowing cyan data waves and golden nodes in a modern sunlit architectural studio, shallow depth of field, no text, no watermark",
            },
            {
                "eyebrow": "CẢNH 03 · BỨT PHÁ",
                "headline": "Áp Dụng Ngay Hôm Nay",
                "kpi_value": "95%",
                "kpi_label": "Tiết kiệm thời gian",
                "voice": "Bắt đầu áp dụng ngay hôm nay để bứt phá tốc độ và nâng tầm chất lượng công việc của bạn!",
                "image_prompt": "Confident Vietnamese tech professional smiling in a futuristic dark sapphire glass studio with warm golden rim light and cyan ambient glow, portrait photography, no text, no watermark",
            },
        ],
    }


def format_draft_for_approval(plan: dict) -> str:
    title = plan.get("title") or "Video 3D Blender Studio"
    aspect = plan.get("aspect_ratio") or "9:16"
    dur = plan.get("target_duration") or 12
    lines = [
        "🎬 KỊCH BẢN VIDEO 3D BLENDER STUDIO PRO (Chờ anh duyệt 1 lần trước khi dựng 3D):",
        f"• Tiêu đề: {title} (~{dur:.0f}s · Khung {aspect} Full HD 30fps · Engine Blender EEVEE 3D)",
        "• Bối cảnh 3D: Sàn kính Obsidian phản chiếu Raytracing · Màn hình Monolith Titanium · Cột dữ liệu 3D chuyển động · Camera dolly 3 góc",
        "• Phân cảnh & Lời thoại (Giọng Piper Quang Huy):",
    ]
    for idx, sc in enumerate(plan.get("scenes") or [], 1):
        lines.append(f"  {idx}) [{sc.get('eyebrow', f'CẢNH 0{idx}')}] {sc.get('headline', '')} (KPI: {sc.get('kpi_value', '')} {sc.get('kpi_label', '')})")
        lines.append(f"     🎙️ Thoại: “{sc.get('voice', '')}”")
    lines.append("\n👉 Anh nhắn “Duyệt” (hoặc “OK” / “Làm đi”) để em dựng cảnh 3D Blender, thu giọng đọc, hòa âm BGM & xuất MP4 ngay nhé!")
    return "\n".join(lines)


def _generate_or_fallback_scene_image(prompt: str, dest_png: Path, img_size: str) -> Path:
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    cache_dir = _cache_root() / "images"
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{IMAGE_MODEL}|{img_size}|{prompt}".encode("utf-8")).hexdigest()
    cached = cache_dir / f"{digest}.png"
    if cached.is_file() and cached.stat().st_size > 4096:
        shutil.copy2(cached, dest_png)
        return dest_png

    for key in load_codex_keys():
        for attempt in range(3):
            body = json.dumps({"model": IMAGE_MODEL, "prompt": prompt, "n": 1, "size": img_size}).encode("utf-8")
            req = urllib.request.Request(
                f"{CODEX_BASE_URL}/images/generations",
                data=body,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "EmTroLy-Blender3D/2.0"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=150) as resp:
                    doc = json.loads(resp.read().decode("utf-8"))
                item = (doc.get("data") or [{}])[0]
                if item.get("b64_json"):
                    raw_bytes = base64.b64decode(item["b64_json"])
                    cached.write_bytes(raw_bytes)
                    shutil.copy2(cached, dest_png)
                    return dest_png
                if item.get("url"):
                    with urllib.request.urlopen(item["url"], timeout=75) as r_img:
                        raw_bytes = r_img.read()
                    cached.write_bytes(raw_bytes)
                    shutil.copy2(cached, dest_png)
                    return dest_png
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    break
                if attempt < 2:
                    time.sleep(2.0 * (attempt + 1) + random.uniform(0.1, 0.8))
                    continue
            except Exception:
                if attempt < 2:
                    time.sleep(2.0 * (attempt + 1) + random.uniform(0.1, 0.8))
                    continue

    # High-craft procedural gradient dashboard visual if offline
    w_s, h_s = (1024, 1536) if "1536" in img_size and img_size.startswith("1024") else ((1536, 1024) if img_size.startswith("1536") else (1024, 1024))
    img = Image.new("RGB", (w_s, h_s), (8, 18, 36))
    dr = ImageDraw.Draw(img, "RGBA")
    for y in range(0, h_s, 4):
        t = y / max(1, h_s)
        dr.rectangle([0, y, w_s, y + 4], fill=(int(8 + 14 * (1 - t)), int(22 + 38 * (1 - t)), int(44 + 62 * (1 - t)), 255))
    for gx in range(0, w_s, 64):
        dr.line([(gx, 0), (gx, h_s)], fill=(125, 231, 255, 22), width=1)
    for gy in range(0, h_s, 64):
        dr.line([(0, gy), (w_s, gy)], fill=(125, 231, 255, 22), width=1)
    bar_vals = (0.35, 0.52, 0.46, 0.74, 0.68, 0.92)
    bw = int(w_s * 0.09)
    gap = int(w_s * 0.035)
    x0 = int((w_s - (len(bar_vals) * bw + (len(bar_vals) - 1) * gap)) * 0.5)
    base_y = int(h_s * 0.72)
    max_bh = int(h_s * 0.38)
    for idx, bv in enumerate(bar_vals):
        bh = int(max_bh * bv)
        bx = x0 + idx * (bw + gap)
        col = (255, 216, 77, 230) if idx >= 4 else (34, 211, 238, 210)
        dr.rounded_rectangle([bx, base_y - bh, bx + bw, base_y], radius=16, fill=col)
    img.save(dest_png, "PNG")
    return dest_png


def _normalize_vi_tts(text: str) -> str:
    s = (text or "").strip()
    for pat, rep in [
        (r"\bAI\b", "ây ai"),
        (r"\b3D\b", "ba đê"),
        (r"\bBlender\b", "Bờ len đơ"),
        (r"\bKPI\b", "ca pi ai"),
        (r"\bCRM\b", "xi a em"),
        (r"\b24/7\b", "hai mươi tư trên bảy"),
    ]:
        s = re.sub(pat, rep, s, flags=re.I if pat != r"\bAI\b" else 0)
    return s


def _synthesize_piper_voice(text: str, dest_wav: Path) -> float:
    spoken = _normalize_vi_tts(text)
    home = Path.home()
    helpers = [
        home / "openclaw" / "video-factory" / "piper_voice.py",
        home / ".openclaw" / "video-factory" / "piper_voice.py",
        ROOT.parents[2] / "native" / "skills" / "core-audio-voice" / "scripts" / "piper_voice.py",
    ]
    model_dirs = [
        home / "openclaw" / "media" / "piper",
        home / ".openclaw" / "media" / "piper",
    ]
    helper = next((h for h in helpers if h.is_file()), None)
    model_dir = next((m for m in model_dirs if m.is_dir()), home / "openclaw" / "media" / "piper")

    if helper is not None:
        try:
            mod = runpy.run_path(str(helper))
            mod["synthesize"](spoken, dest_wav, model_dir, "+2%")
            dur = probe_media(dest_wav)["duration"]
            if dur >= 0.5:
                return dur
        except Exception:
            pass

    # Fallback: synthesize silent or edge-tts track if piper helper absent in isolated CI test
    ffmpeg = find_bin("ffmpeg")
    est_dur = max(4.0, round(len(text.split()) / 3.5, 2))
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={est_dur:.3f}",
            "-c:a", "pcm_s16le", str(dest_wav),
        ],
        check=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    return est_dur


def _synthesize_warm_bgm_and_sfx(dest_bgm: Path, dest_sfx: Path, duration: float, cut_times: list[float]) -> None:
    rate = 48000
    dur_s = max(2.0, float(duration))
    total_samples = max(1, int(round(dur_s * rate)))
    chords = (
        (174.61, 220.00, 261.63, 329.63, 392.00),
        (196.00, 246.94, 293.66, 329.63, 392.00),
        (164.81, 196.00, 246.94, 293.66, 392.00),
        (220.00, 261.63, 329.63, 392.00, 493.88),
    )
    bar_s = 2.6
    two_pi = 2.0 * math.pi
    fade_in = 0.45
    fade_out = min(0.95, dur_s * 0.24)
    bgm_buf = array("h", [0]) * (total_samples * 2)
    for n in range(total_samples):
        t = n / rate
        pos = t / bar_s
        i0 = int(pos) % len(chords)
        i1 = (i0 + 1) % len(chords)
        frac = pos - int(pos)
        xf = 0.5 - 0.5 * math.cos(math.pi * max(0.0, (frac - 0.72) / 0.28)) if frac > 0.72 else 0.0
        c0, c1 = chords[i0], chords[i1]
        pulse = 0.86 + 0.14 * math.sin(two_pi * (t / (bar_s * 0.5)))
        lv, rv = 0.0, 0.0
        for vi, (f0, f1) in enumerate(zip(c0, c1)):
            wv = 0.30 if vi == 0 else (0.20 if vi < 3 else 0.14)
            det = 1.0 + (vi - 2) * 0.0012
            s0l = math.sin(two_pi * f0 * t)
            s0r = math.sin(two_pi * f0 * det * t + 0.35 * vi)
            if xf > 0.0:
                s1l = math.sin(two_pi * f1 * t)
                s1r = math.sin(two_pi * f1 * det * t + 0.35 * vi)
                lv += wv * ((1.0 - xf) * s0l + xf * s1l)
                rv += wv * ((1.0 - xf) * s0r + xf * s1r)
            else:
                lv += wv * s0l
                rv += wv * s0r
        env = pulse * 0.072
        if t < fade_in:
            env *= t / fade_in
        if dur_s - t < fade_out:
            env *= max(0.0, (dur_s - t) / fade_out)
        bgm_buf[2 * n] = max(-32767, min(32767, int(round(lv * env * 32767))))
        bgm_buf[2 * n + 1] = max(-32767, min(32767, int(round(rv * env * 32767))))
    with wave.open(str(dest_bgm), "wb") as wf:
        wf.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(bgm_buf.tobytes())

    sfx_buf = array("h", [0]) * total_samples
    rng = random.Random(42)
    hits = [(0.08, "pop"), *[(ct, "whoosh") for ct in cut_times if 0.5 < ct < dur_s - 0.35]]
    for at, kind in hits:
        sec = 0.24 if kind == "whoosh" else 0.12
        off = max(0, int(round((at - (0.06 if kind == "whoosh" else 0.0)) * rate)))
        cnt = min(int(round(sec * rate)), total_samples - off)
        low = 0.0
        for k in range(cnt):
            x = k / max(1, cnt)
            if kind == "whoosh":
                low += 0.16 * (rng.uniform(-1.0, 1.0) - low)
                val = low * (math.sin(math.pi * x) ** 2) * 0.45
            else:
                val = math.sin(two_pi * sec * (700 * x - 160 * x * x)) * (math.sin(math.pi * x) ** 2) * 0.32
            sfx_buf[off + k] = max(-32767, min(32767, sfx_buf[off + k] + int(round(val * 32767))))
    with wave.open(str(dest_sfx), "wb") as wf:
        wf.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(sfx_buf.tobytes())


def _load_font(bold: bool, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fname = "BeVietnamPro-Bold.ttf" if bold else "BeVietnamPro-Regular.ttf"
    candidates = [
        ASSETS_DIR / fname,
        Path.home() / "openclaw" / "video-factory" / "assets" / "fonts" / fname,
        Path(r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf"),
    ]
    for cand in candidates:
        if cand.is_file():
            try:
                return ImageFont.truetype(str(cand), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_balanced_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    words = [w for w in (text or "").split() if w]
    if not words:
        return []
    full_w = draw.textbbox((0, 0), " ".join(words), font=font)[2]
    if full_w <= max_w:
        return [" ".join(words)]
    if len(words) >= 4:
        best_split = len(words) // 2
        best_diff = 10**9
        for i in range(2, len(words) - 1):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            w1 = draw.textbbox((0, 0), l1, font=font)[2]
            w2 = draw.textbbox((0, 0), l2, font=font)[2]
            if w1 <= max_w and w2 <= max_w and abs(w1 - w2) < best_diff:
                best_diff = abs(w1 - w2)
                best_split = i
        l1 = " ".join(words[:best_split])
        l2 = " ".join(words[best_split:])
        if draw.textbbox((0, 0), l1, font=font)[2] <= max_w and draw.textbbox((0, 0), l2, font=font)[2] <= max_w:
            return [l1, l2]

    lines, cur = [], []
    for w in words:
        cand = " ".join([*cur, w])
        if cur and draw.textbbox((0, 0), cand, font=font)[2] > max_w:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines[:3]


def _render_scene_hud_png(
    dest_png: Path,
    width: int,
    height: int,
    *,
    scene_idx: int,
    total_scenes: int,
    eyebrow: str,
    headline: str,
    kpi_val: str,
    kpi_lbl: str,
    logo_path: Path | None,
) -> Path:
    """Render 2x-supersampled Broadcast Frosted-Glass Top Bar, Headline Card & KPI Badge."""
    ss = 2
    W, H = width * ss, height * ss
    portrait = height >= width
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas, "RGBA")

    edge_x = (44 if portrait else 60) * ss
    top_y = (54 if portrait else 38) * ss

    # 1. Top-left Brand Logo with soft alpha drop-shadow
    if logo_path and logo_path.is_file():
        try:
            logo = Image.open(logo_path).convert("RGBA")
            target_h = (62 if portrait else 54) * ss
            target_w = max(1, int(round(logo.width * (target_h / max(1, logo.height)))))
            logo = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
            shadow = Image.new("RGBA", (target_w + 32, target_h + 32), (0, 0, 0, 0))
            alpha_ch = logo.split()[3]
            black_sil = Image.new("RGBA", logo.size, (0, 0, 0, 145))
            shadow.paste(black_sil, (16, 20), alpha_ch)
            shadow = shadow.filter(ImageFilter.GaussianBlur(radius=10))
            canvas.alpha_composite(shadow, (edge_x - 16, top_y - 12))
            canvas.alpha_composite(logo, (edge_x, top_y))
        except Exception:
            pass

    # 2. Top-right `• BLENDER 3D · 01/03` badge
    f_badge = _load_font(True, (20 if portrait else 18) * ss)
    badge_txt = f"BLENDER 3D · {scene_idx:02d}/{total_scenes:02d}"
    tb = draw.textbbox((0, 0), badge_txt, font=f_badge)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pad_x, pad_y = 20 * ss, 10 * ss
    dot_r = 4 * ss
    pill_w = tw + pad_x * 2 + dot_r * 2 + 10 * ss
    pill_h = th + pad_y * 2
    px0 = W - edge_x - pill_w
    py0 = top_y + 4 * ss
    draw.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=pill_h // 2, fill=(8, 16, 34, 210), outline=(103, 232, 249, 135), width=max(2, int(1.5 * ss)))
    dcx = px0 + pad_x + dot_r
    dcy = py0 + pill_h // 2
    draw.ellipse([dcx - dot_r, dcy - dot_r, dcx + dot_r, dcy + dot_r], fill=(255, 216, 77, 255))
    draw.text((dcx + dot_r + 10 * ss, py0 + pad_y - tb[1]), badge_txt, font=f_badge, fill=(240, 249, 255, 255))

    # 3. Upper Frosted-Glass Headline Card
    card_margin = (54 if portrait else 260) * ss
    card_top = (142 if portrait else 112) * ss
    card_w = W - card_margin * 2
    f_eye = _load_font(True, (19 if portrait else 17) * ss)
    f_head = _load_font(True, (42 if portrait else 38) * ss)
    head_lines = _wrap_balanced_lines(draw, headline, f_head, card_w - 76 * ss)

    eye_txt = (eyebrow or f"CẢNH 0{scene_idx}").upper()
    eb = draw.textbbox((0, 0), eye_txt, font=f_eye)
    ew, eh = eb[2] - eb[0], eb[3] - eb[1]
    eye_pill_h = eh + 12 * ss
    eye_pill_w = ew + 34 * ss

    line_h = int((52 if portrait else 46) * ss)
    card_h = 26 * ss + eye_pill_h + 14 * ss + max(1, len(head_lines)) * line_h + 22 * ss
    cx0, cy0 = card_margin, card_top
    cx1, cy1 = cx0 + card_w, cy0 + card_h

    # Soft card shadow
    sh_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh_dr = ImageDraw.Draw(sh_img, "RGBA")
    sh_dr.rounded_rectangle([cx0, cy0 + 10 * ss, cx1, cy1 + 14 * ss], radius=26 * ss, fill=(0, 0, 0, 130))
    sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=16))
    canvas.alpha_composite(sh_img)
    draw = ImageDraw.Draw(canvas, "RGBA")

    draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=26 * ss, fill=(7, 16, 36, 218), outline=(125, 211, 252, 118), width=max(2, int(1.5 * ss)))
    # Top cyan-gold specular highlight bar
    bar_pad = int(card_w * 0.16)
    draw.rounded_rectangle([cx0 + bar_pad, cy0, cx0 + card_w // 2, cy0 + 4 * ss], radius=2 * ss, fill=(34, 211, 238, 240))
    draw.rounded_rectangle([cx0 + card_w // 2, cy0, cx1 - bar_pad, cy0 + 4 * ss], radius=2 * ss, fill=(255, 216, 77, 240))

    ex0 = cx0 + (card_w - eye_pill_w) // 2
    ey0 = cy0 + 22 * ss
    draw.rounded_rectangle([ex0, ey0, ex0 + eye_pill_w, ey0 + eye_pill_h], radius=eye_pill_h // 2, fill=(14, 116, 184, 225), outline=(255, 255, 255, 76), width=ss)
    draw.text((ex0 + (eye_pill_w - ew) // 2, ey0 + 6 * ss - eb[1]), eye_txt, font=f_eye, fill=(255, 255, 255, 255))

    ty = ey0 + eye_pill_h + 14 * ss
    for hl in head_lines:
        hb = draw.textbbox((0, 0), hl, font=f_head)
        hw = hb[2] - hb[0]
        draw.text((cx0 + (card_w - hw) // 2, ty - hb[1]), hl, font=f_head, fill=(255, 255, 255, 255))
        ty += line_h

    # 4. Floating KPI Stat Badge (bottom-right above captions)
    if kpi_val:
        f_kval = _load_font(True, (44 if portrait else 38) * ss)
        f_klbl = _load_font(True, (20 if portrait else 18) * ss)
        vb = draw.textbbox((0, 0), kpi_val, font=f_kval)
        lb = draw.textbbox((0, 0), kpi_lbl or "", font=f_klbl) if kpi_lbl else (0, 0, 0, 0)
        vw, vh = vb[2] - vb[0], vb[3] - vb[1]
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        kw = max(vw, lw, 130 * ss) + 44 * ss
        kh = vh + (lh + 10 * ss if kpi_lbl else 0) + 32 * ss
        kx1 = W - edge_x
        kx0 = kx1 - kw
        ky1 = H - ((286 if portrait else 148) * ss)
        ky0 = ky1 - kh
        draw.rounded_rectangle([kx0, ky0, kx1, ky1], radius=22 * ss, fill=(8, 36, 62, 222), outline=(103, 232, 249, 148), width=max(2, int(1.5 * ss)))
        draw.rounded_rectangle([kx0 + 18 * ss, ky0, kx1 - 18 * ss, ky0 + 3 * ss], radius=ss, fill=(255, 216, 77, 235))
        draw.text((kx1 - 22 * ss - vw, ky0 + 14 * ss - vb[1]), kpi_val, font=f_kval, fill=(255, 216, 77, 255))
        if kpi_lbl:
            draw.text((kx1 - 22 * ss - lw, ky0 + 14 * ss + vh + 10 * ss - lb[1]), kpi_lbl, font=f_klbl, fill=(241, 245, 249, 255))

    out_img = canvas.resize((width, height), Image.Resampling.LANCZOS)
    out_img.save(dest_png, "PNG")
    return dest_png


def _render_karaoke_word_png(
    dest_png: Path,
    width: int,
    height: int,
    words: list[str],
    active_idx: int,
) -> tuple[Path, int, int]:
    """Render tight 2x-supersampled Bottom Karaoke Pill with single-word active gold pill slot."""
    ss = 2
    W, H = width * ss, height * ss
    portrait = height >= width
    dummy_draw = ImageDraw.Draw(Image.new("RGBA", (16, 16), (0, 0, 0, 0)), "RGBA")
    font = _load_font(True, (38 if portrait else 32) * ss)

    slot_pad_x = 9 * ss
    slot_pad_y = 5 * ss
    gap_x = 6 * ss
    word_boxes = []
    max_height = 0
    for w in words:
        bb = dummy_draw.textbbox((0, 0), w, font=font)
        ww, wh = bb[2] - bb[0], bb[3] - bb[1]
        word_boxes.append((w, bb, ww, wh))
        max_height = max(max_height, wh)

    total_inner_w = sum(ww + slot_pad_x * 2 for _, _, ww, _ in word_boxes) + gap_x * max(0, len(word_boxes) - 1)
    outer_pad_x = 22 * ss
    outer_pad_y = 14 * ss
    pill_w = ((total_inner_w + outer_pad_x * 2 + 3) // 4) * 4
    pill_h = ((max_height + slot_pad_y * 2 + outer_pad_y * 2 + 3) // 4) * 4
    px0 = max(0, (W - pill_w) // 2)
    py0 = max(0, H - ((186 if portrait else 96) * ss) - pill_h // 2)

    pad = 4 * ss
    cw = pill_w + pad * 2
    ch = pill_h + pad * 2
    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas, "RGBA")

    draw.rounded_rectangle(
        [pad, pad, pad + pill_w, pad + pill_h],
        radius=22 * ss,
        fill=(4, 9, 20, 218),
        outline=(255, 255, 255, 48),
        width=max(2, int(1.5 * ss)),
    )

    cur_x = pad + (pill_w - total_inner_w) // 2
    slot_y0 = pad + outer_pad_y
    slot_h = max_height + slot_pad_y * 2
    for idx, (w, bb, ww, wh) in enumerate(word_boxes):
        sw = ww + slot_pad_x * 2
        if idx == active_idx:
            draw.rounded_rectangle(
                [cur_x, slot_y0, cur_x + sw, slot_y0 + slot_h],
                radius=11 * ss,
                fill=(255, 216, 77, 54),
                outline=(255, 216, 77, 130),
                width=max(2, ss),
            )
            txt_col = (255, 216, 77, 255)
        else:
            txt_col = (255, 255, 255, 255)
        draw.text((cur_x + slot_pad_x - bb[0], slot_y0 + slot_pad_y - bb[1]), w, font=font, fill=txt_col)
        cur_x += sw + gap_x

    out_img = canvas.resize((cw // ss, ch // ss), Image.Resampling.LANCZOS)
    out_img.save(dest_png, "PNG")
    return dest_png, max(0, px0 // ss - pad // ss), max(0, py0 // ss - pad // ss)


def _build_word_karaoke_events(scene_entries: list[dict]) -> list[tuple[float, float, list[str], int]]:
    """Produce non-overlapping (start, end, group_words, active_idx) tuples across all spoken scenes."""
    events: list[tuple[float, float, list[str], int]] = []
    for sc in scene_entries:
        t0 = float(sc["start"])
        t1 = float(sc["end"])
        words = [w for w in str(sc.get("voice") or "").split() if w]
        if not words or t1 - t0 < 0.2:
            continue
        # Chunk into 4-word rhythmic groups
        groups: list[list[str]] = []
        cur: list[str] = []
        for w in words:
            cur.append(w)
            if len(cur) >= 4 or (len(cur) >= 3 and w.endswith((",", ".", "!", "?", ";", ":"))):
                groups.append(cur)
                cur = []
        if cur:
            if groups and len(cur) == 1 and len(groups[-1]) < 5:
                groups[-1].extend(cur)
            else:
                groups.append(cur)

        total_weight = sum(max(1.0, len(w.strip(".,!?;:")) ** 0.7) for g in groups for w in g)
        span = max(0.2, t1 - t0 - 0.08)
        cursor = t0 + 0.03
        for grp in groups:
            grp_weights = [max(1.0, len(w.strip(".,!?;:")) ** 0.7) for w in grp]
            for w_idx, w_wt in enumerate(grp_weights):
                w_dur = span * (w_wt / max(1.0, total_weight))
                w_end = round(min(t1, cursor + max(0.06, w_dur)), 3)
                if w_end - cursor >= 0.04:
                    events.append((round(cursor, 3), w_end, grp, w_idx))
                cursor = w_end
    return events


def render_studio_pipeline(
    *,
    output: Path,
    duration: float = 12.0,
    input_video: Path | None = None,
    input_image: Path | None = None,
    prompt: str = "",
    plan_override: dict | None = None,
    aspect: str = "9:16",
) -> dict:
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if aspect not in ASPECT_MAP:
        aspect = "9:16"
    width, height, img_size = ASPECT_MAP[aspect]
    fps = 30
    ffmpeg = find_bin("ffmpeg")
    logo_path = ASSETS_DIR / "brand-logo.png" if (ASSETS_DIR / "brand-logo.png").is_file() else None

    if input_video is not None and not input_video.is_file():
        raise FileNotFoundError(input_video)
    if input_image is not None and not input_image.is_file():
        raise FileNotFoundError(input_image)

    plan = plan_override or plan_3d_storyboard(prompt or "Mô phỏng Studio 3D chuyên nghiệp", duration, aspect)
    scenes = list(plan.get("scenes") or [])[:4]
    if not scenes:
        plan = plan_3d_storyboard("Mô phỏng Studio 3D chuyên nghiệp", duration, aspect)
        scenes = list(plan["scenes"])

    with tempfile.TemporaryDirectory(prefix="emtroly-blender3d-") as td:
        work = Path(td)
        scene_entries: list[dict] = []

        # Preserve natural real-video audio if input_video has spoken audio and no explicit new AI prompt narration requested
        use_original_video_audio = False
        if input_video is not None:
            v_meta = probe_media(input_video)
            if v_meta["has_audio"] and not prompt.strip():
                use_original_video_audio = True

        if use_original_video_audio and input_video is not None:
            v_meta = probe_media(input_video)
            eff_dur = round(min(max(2.0, duration), max(2.0, v_meta["duration"] or duration)), 2)
            voice_master = work / "voice_master.wav"
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
                    "-i", str(input_video), "-t", f"{eff_dur:.3f}", "-vn",
                    "-af", "highpass=f=80,lowpass=f=14000,afftdn=nr=10:nf=-35:tn=1,loudnorm=I=-16:TP=-1.5:LRA=7",
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_master),
                ],
                check=True, timeout=120, stdin=subprocess.DEVNULL,
            )
            per_sc = round(eff_dur / len(scenes), 3)
            for idx, sc in enumerate(scenes):
                s_st = round(idx * per_sc, 3)
                s_en = eff_dur if idx == len(scenes) - 1 else round((idx + 1) * per_sc, 3)
                scene_entries.append({**sc, "start": s_st, "end": s_en, "voice": ""})
        else:
            # Synthesize Piper Quang Huy voice per scene + parallel AI visual generation
            need_ai_imgs = input_video is None and input_image is None
            img_futs = {}
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
            if need_ai_imgs:
                for idx, sc in enumerate(scenes):
                    ip = str(sc.get("image_prompt") or f"Futuristic 3D studio showcase scene {idx + 1}, no text").strip()
                    img_futs[idx] = pool.submit(_generate_or_fallback_scene_image, ip, work / f"scene_vis_{idx}.png", img_size)

            wav_parts: list[Path] = []
            cursor_t = 0.0
            for idx, sc in enumerate(scenes):
                v_txt = str(sc.get("voice") or sc.get("headline") or "").strip()
                sc_wav = work / f"voice_{idx}.wav"
                w_dur = _synthesize_piper_voice(v_txt, sc_wav)
                pad_s = 0.22
                seg_dur = round(w_dur + pad_s, 3)
                padded_wav = work / f"voice_pad_{idx}.wav"
                subprocess.run(
                    [
                        ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
                        "-i", str(sc_wav),
                        "-af", f"aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={seg_dur:.3f}",
                        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(padded_wav),
                    ],
                    check=True, timeout=60, stdin=subprocess.DEVNULL,
                )
                wav_parts.append(padded_wav)
                scene_entries.append({
                    **sc,
                    "start": round(cursor_t, 3),
                    "end": round(cursor_t + seg_dur, 3),
                    "voice": v_txt,
                })
                cursor_t += seg_dur

            eff_dur = round(max(3.0, cursor_t), 2)
            scene_entries[-1]["end"] = eff_dur
            concat_txt = work / "voices.txt"
            concat_txt.write_text(
                "\n".join(f"file '{p.as_posix()}'" for p in wav_parts) + "\n",
                encoding="utf-8",
            )
            voice_master = work / "voice_master.wav"
            subprocess.run(
                [
                    ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
                    "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=7",
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(voice_master),
                ],
                check=True, timeout=90, stdin=subprocess.DEVNULL,
            )
            for fut in img_futs.values():
                fut.result()
            pool.shutdown(wait=False)

        # Mix Studio Audio: -16 LUFS Voice + Warm 4-Chord BGM + Transition SFX
        cut_times = [float(sc["start"]) for sc in scene_entries[1:]]
        bgm_wav = work / "bgm.wav"
        sfx_wav = work / "sfx.wav"
        _synthesize_warm_bgm_and_sfx(bgm_wav, sfx_wav, eff_dur, cut_times)
        audio_final = work / "master_audio.wav"
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
                "-i", str(voice_master), "-i", str(sfx_wav), "-i", str(bgm_wav),
                "-filter_complex",
                "[0:a]volume=1.24[v0];"
                "[1:a]aformat=channel_layouts=stereo,volume=0.22[sfx];"
                "[2:a]lowpass=f=680,aformat=channel_layouts=stereo[bgm];"
                "[v0][sfx][bgm]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.88:latency=true[aout]",
                "-map", "[aout]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(audio_final),
            ],
            check=True, timeout=90, stdin=subprocess.DEVNULL,
        )

        # Prepare media textures for the 3D Cinema Monolith Screen inside Blender
        if input_video is not None:
            media_paths = [str(input_video.resolve())]
            is_movie = True
            switch_frames: list[int] = []
        elif input_image is not None:
            media_paths = [str(input_image.resolve())]
            is_movie = False
            switch_frames = []
        else:
            media_paths = [str((work / f"scene_vis_{i}.png").resolve()) for i in range(len(scene_entries))]
            is_movie = False
            switch_frames = [max(2, int(round(float(sc["start"]) * fps))) for sc in scene_entries[1:]]

        stage_3d_mp4 = work / "stage_3d.mp4"
        blend_out = work / "studio_3d.blend"
        spec = {
            "output": str(stage_3d_mp4),
            "blend_file": str(blend_out),
            "duration": eff_dur,
            "width": width,
            "height": height,
            "fps": fps,
            "media_paths": media_paths,
            "switch_frames": switch_frames,
            "is_movie": is_movie,
        }
        renderer_hash = hashlib.sha256((ROOT / "renderer.py").read_bytes()).hexdigest()[:16]
        media_sig = "|".join(
            hashlib.sha256(Path(mp).read_bytes()).hexdigest()[:16] if Path(mp).is_file() else mp
            for mp in media_paths
        )
        stage_key = hashlib.sha256(
            f"{renderer_hash}|{width}x{height}@{fps}|{eff_dur:.2f}|{switch_frames}|{is_movie}|{media_sig}".encode("utf-8")
        ).hexdigest()
        stage_cache_dir = _cache_root() / "stages"
        stage_cache_dir.mkdir(parents=True, exist_ok=True)
        cached_stage = stage_cache_dir / f"{stage_key}.mp4"

        if cached_stage.is_file() and cached_stage.stat().st_size > 4096:
            shutil.copy2(cached_stage, stage_3d_mp4)
        else:
            spec_json = work / "render_spec.json"
            spec_json.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
            cmd = [
                blender_exe(), "--background", "--python-exit-code", "1",
                "--python", str(ROOT / "renderer.py"), "--",
                "--spec", str(spec_json), "--output", str(stage_3d_mp4),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, stdin=subprocess.DEVNULL)
            if proc.returncode != 0:
                raise RuntimeError((proc.stdout + "\n" + proc.stderr)[-4000:])
            if not stage_3d_mp4.is_file() or stage_3d_mp4.stat().st_size < 1024:
                raise RuntimeError("Blender 3D EEVEE không xuất được tệp stage_3d.mp4.")
            shutil.copy2(stage_3d_mp4, cached_stage)

        # Render 2x-supersampled Broadcast HUD PNGs & Tight Karaoke Word PNGs
        hud_pngs: list[tuple[float, float, Path]] = []
        for idx, sc in enumerate(scene_entries, 1):
            hp = _render_scene_hud_png(
                work / f"hud_{idx}.png",
                width,
                height,
                scene_idx=idx,
                total_scenes=len(scene_entries),
                eyebrow=str(sc.get("eyebrow") or f"CẢNH 0{idx}"),
                headline=str(sc.get("headline") or plan.get("title") or ""),
                kpi_val=str(sc.get("kpi_value") or ""),
                kpi_lbl=str(sc.get("kpi_label") or ""),
                logo_path=logo_path,
            )
            hud_pngs.append((float(sc["start"]), float(sc["end"]), hp))

        karaoke_events = _build_word_karaoke_events(scene_entries)
        kar_pngs: list[tuple[float, float, Path, int, int]] = []
        for k_idx, (ks, ke, k_words, k_active) in enumerate(karaoke_events):
            kp, kx, ky = _render_karaoke_word_png(work / f"kar_{k_idx}.png", width, height, k_words, k_active)
            kar_pngs.append((ks, ke, kp, kx, ky))

        # Composite HUD + Karaoke + Bottom Progress Bar + Master Audio onto 3D Stage MP4
        ff_inputs = ["-i", str(stage_3d_mp4), "-i", str(audio_final)]
        fc_chains: list[str] = []
        cur_v = "0:v"
        in_idx = 2

        for h_i, (hs, he, hp) in enumerate(hud_pngs):
            ff_inputs.extend(["-i", str(hp)])
            nxt_v = f"vh{h_i}"
            en_expr = f"between(t,{hs:.3f},{he:.3f})" if h_i < len(hud_pngs) - 1 else f"gte(t,{hs:.3f})"
            fc_chains.append(f"[{cur_v}][{in_idx}:v]overlay=0:0:enable='{en_expr}'[{nxt_v}]")
            cur_v = nxt_v
            in_idx += 1

        for k_i, (ks, ke, kp, kx, ky) in enumerate(kar_pngs):
            ff_inputs.extend(["-i", str(kp)])
            nxt_v = f"vk{k_i}"
            fc_chains.append(f"[{cur_v}][{in_idx}:v]overlay={kx}:{ky}:enable='between(t,{ks:.3f},{ke:.3f})'[{nxt_v}]")
            cur_v = nxt_v
            in_idx += 1

        # Sleek 8px cyan-gold progress bar along bottom edge
        fc_chains.append(
            f"[{cur_v}]drawbox=x=0:y=ih-8:w='iw*min(1,t/{max(0.5, eff_dur):.3f})':h=8:color=0x22D3EE@0.92:t=fill,format=yuv420p[vfinal]"
        )
        fc_expr = ";".join(fc_chains)

        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-v", "error", "-nostdin",
                *ff_inputs,
                "-filter_complex", fc_expr,
                "-map", "[vfinal]", "-map", "1:a:0",
                "-t", f"{eff_dur:.3f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps),
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-movflags", "+faststart",
                str(output),
            ],
            check=True, timeout=360, stdin=subprocess.DEVNULL,
        )

    if not output.is_file() or output.stat().st_size < 1024:
        raise RuntimeError("Blender 3D Studio không xuất được file MP4 cuối cùng.")

    return {
        "ok": True,
        "engine": "blender-eevee-3d-studio",
        "title": plan.get("title") or "Blender 3D Studio",
        "aspect_ratio": aspect,
        "resolution": f"{width}x{height}",
        "fps": fps,
        "duration": eff_dur,
        "scene_count": len(scenes),
        "output": str(output),
    }


def render(input_video: Path, output: Path, duration: float) -> None:
    """Backward-compatible entrypoint for direct input-video rendering."""
    render_studio_pipeline(output=output, duration=duration, input_video=input_video, aspect="9:16")


def _write_pending_approval(plan_file: Path, title: str) -> None:
    for base in (Path.home() / "openclaw", Path.home() / ".openclaw"):
        try:
            if base.is_dir():
                (base / "pending-video-approval.json").write_text(
                    json.dumps({"app": "blender-video", "plan_file": str(plan_file), "title": title, "updatedAt": int(time.time() * 1000)}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except OSError:
            pass


def main() -> int:
    p = argparse.ArgumentParser(description="Blender 3D Broadcast Studio Pro (EmTroLy)")
    p.add_argument("--prompt", "--brief", dest="prompt", default="", help="Chủ đề / yêu cầu tạo video 3D tiếng Việt")
    p.add_argument("--input-video", default="", help="Video người thật / B-roll tùy chọn đưa lên màn hình 3D Monolith")
    p.add_argument("--input-image", default="", help="Ảnh minh họa / chân dung tùy chọn đưa lên màn hình 3D Monolith")
    p.add_argument("--aspect-ratio", default="9:16", choices=("9:16", "16:9", "1:1"), help="Tỷ lệ khung hình Full HD")
    p.add_argument("--duration", type=float, default=12.0, help="Thời lượng mục tiêu (giây)")
    p.add_argument("--draft", "--plan-only", dest="draft", action="store_true", help="Lên kịch bản nháp 3D để duyệt 1 lần")
    p.add_argument("--plan-file", default="", help="Đường dẫn lưu/đọc file JSON kịch bản 3D đã duyệt")
    p.add_argument("--approved", action="store_true", help="Xác nhận đã duyệt kịch bản để render MP4 3D hoàn chỉnh")
    p.add_argument("--output", default="blender-video-output.mp4", help="Đường dẫn file MP4 đầu ra")
    args = p.parse_args()

    in_vid = Path(args.input_video).expanduser().resolve() if args.input_video.strip() else None
    in_img = Path(args.input_image).expanduser().resolve() if args.input_image.strip() else None
    dur = max(2.0, min(float(args.duration or 12.0), 120.0))

    if not args.prompt.strip() and in_vid is None and in_img is None:
        p.error("Cần truyền --prompt '<chủ đề>' hoặc --input-video / --input-image.")

    if args.draft:
        plan = plan_3d_storyboard(args.prompt or "Mô phỏng 3D Studio chuyên nghiệp", dur, args.aspect_ratio)
        plan_path = Path(args.plan_file).expanduser().resolve() if args.plan_file.strip() else (_cache_root() / "drafts" / f"blender3d-{int(time.time())}.json")
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        _write_pending_approval(plan_path, str(plan.get("title") or "Blender 3D"))
        print(json.dumps({
            "ok": True,
            "stage": "draft-ready",
            "approved": False,
            "title": plan.get("title"),
            "aspect_ratio": args.aspect_ratio,
            "target_duration": dur,
            "plan_file": str(plan_path),
            "plan": plan,
            "formatted_script": format_draft_for_approval(plan),
        }, ensure_ascii=False, indent=2), flush=True)
        return 0

    loaded_plan = None
    if args.plan_file.strip() and Path(args.plan_file).expanduser().is_file():
        loaded_plan = json.loads(Path(args.plan_file).expanduser().read_text(encoding="utf-8-sig"))

    res = render_studio_pipeline(
        output=Path(args.output),
        duration=dur,
        input_video=in_vid,
        input_image=in_img,
        prompt=args.prompt,
        plan_override=loaded_plan,
        aspect=args.aspect_ratio,
    )
    print(json.dumps(res, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

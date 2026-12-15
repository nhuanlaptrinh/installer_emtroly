"""Brand Kit & Studio preferences store for Video Đồ Họa Studio Pro.

Persists user branding (logo with preserved aspect ratio, colors, channel name,
default CTA, preferred voice, BGM mood, caption style) in `.studio_config/`
so re-installing or updating OpenMontage never overwrites user branding.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

THEME_PRESETS: dict[str, dict[str, Any]] = {
    "cyber_tech": {
        "id": "cyber_tech",
        "label": "Công Nghệ Hiện Đại (Cyber Obsidian)",
        "bg": "#060B16",
        "bgSecondary": "#0D172A",
        "surface": "rgba(15, 25, 45, 0.82)",
        "surfaceSolid": "#111D35",
        "primary": "#38BDF8",
        "accent": "#FACC15",
        "secondary": "#10B981",
        "danger": "#FB7185",
        "text": "#F8FAFC",
        "muted": "#94A3B8",
        "isLight": False,
    },
    "editorial_vox": {
        "id": "editorial_vox",
        "label": "Báo Chí & Giải Thích (Editorial Vox)",
        "bg": "#121316",
        "bgSecondary": "#1D1F24",
        "surface": "rgba(29, 31, 36, 0.86)",
        "surfaceSolid": "#22252B",
        "primary": "#FACC15",
        "accent": "#FB7185",
        "secondary": "#38BDF8",
        "danger": "#F43F5E",
        "text": "#FAF8F5",
        "muted": "#A8A29E",
        "isLight": False,
    },
    "crimson_promo": {
        "id": "crimson_promo",
        "label": "Quảng Cáo & Khóa Học (Dynamic Promo)",
        "bg": "#0D0914",
        "bgSecondary": "#1B1128",
        "surface": "rgba(28, 18, 43, 0.84)",
        "surfaceSolid": "#221535",
        "primary": "#FB923C",
        "accent": "#F43F5E",
        "secondary": "#34D399",
        "danger": "#EF4444",
        "text": "#FFFBEB",
        "muted": "#CBD5E1",
        "isLight": False,
    },
    "executive_gold": {
        "id": "executive_gold",
        "label": "Doanh Nghiệp & Tài Chính (Executive Gold)",
        "bg": "#070E1A",
        "bgSecondary": "#101D33",
        "surface": "rgba(16, 29, 51, 0.85)",
        "surfaceSolid": "#152540",
        "primary": "#F59E0B",
        "accent": "#38BDF8",
        "secondary": "#10B981",
        "danger": "#F87171",
        "text": "#F8FAFC",
        "muted": "#94A3B8",
        "isLight": False,
    },
    "clean_light": {
        "id": "clean_light",
        "label": "Tối Giản Sáng Tinh Tế (Keynote Light)",
        "bg": "#F8FAFC",
        "bgSecondary": "#E2E8F0",
        "surface": "rgba(255, 255, 255, 0.90)",
        "surfaceSolid": "#FFFFFF",
        "primary": "#2563EB",
        "accent": "#EA580C",
        "secondary": "#059669",
        "danger": "#DC2626",
        "text": "#0F172A",
        "muted": "#475569",
        "isLight": True,
    },
}

STUDIO_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "auto": {
        "id": "auto",
        "label": "AI Đạo Diễn Tự Chọn Theo Chủ Đề",
        "default_theme": "cyber_tech",
        "default_bgm": "tech_pulse",
        "pacing": "balanced",
    },
    "tech_explainer": {
        "id": "tech_explainer",
        "label": "Giải Thích Công Nghệ & Tự Động Hóa AI",
        "default_theme": "cyber_tech",
        "default_bgm": "tech_pulse",
        "pacing": "dynamic",
    },
    "cinematic_broll": {
        "id": "cinematic_broll",
        "label": "Điện Ảnh B-Roll & Chữ Chuyển Động (Vox / Reels)",
        "default_theme": "editorial_vox",
        "default_bgm": "cinematic_deep",
        "pacing": "cinematic",
    },
    "course_promo": {
        "id": "course_promo",
        "label": "Quảng Cáo Khóa Học & Giải Pháp Chuyển Đổi Cao",
        "default_theme": "crimson_promo",
        "default_bgm": "inspiring_corporate",
        "pacing": "fast",
    },
    "data_infographic": {
        "id": "data_infographic",
        "label": "Phân Tích Số Liệu & Biểu Đồ Động (Infographic)",
        "default_theme": "executive_gold",
        "default_bgm": "clean_minimal",
        "pacing": "balanced",
    },
    "fast_news": {
        "id": "fast_news",
        "label": "Bản Tin Nhanh & Xu Hướng 30s",
        "default_theme": "editorial_vox",
        "default_bgm": "fast_reels",
        "pacing": "fast",
    },
}

DEFAULT_BRAND_KIT: dict[str, Any] = {
    "brandName": "",
    "channelHandle": "",
    "defaultCta": "Áp dụng ngay hôm nay để bứt phá hiệu suất",
    "logoFile": "",
    "logoPosition": "top_left",  # top_left | top_right | outro_only | hidden
    "logoHeight": 58,
    "logoCornerRadius": 14,
    "themeId": "cyber_tech",
    "customPrimaryColor": "",
    "customAccentColor": "",
    "stylePreset": "auto",
    "voiceProvider": "piper_quang_huy",  # piper_quang_huy (default) | elevenlabs | edge_namminh | edge_hoaimy | openai
    "elevenlabsVoiceId": "I17U3AyPj7ZvX0kSQB9n",
    "bgmMood": "auto",  # auto | tech_pulse | inspiring_corporate | cinematic_deep | fast_reels | clean_minimal | custom | none
    "customBgmFile": "",
    "bgmVolume": 0.16,
    "enableSfx": True,
    "captionStyle": "karaoke_glow",  # karaoke_glow | pop_hormozi | editorial_clean | none
}


def studio_config_dir(om_root: Path) -> Path:
    d = om_root / ".studio_config"
    d.mkdir(parents=True, exist_ok=True)
    return d


def brand_kit_path(om_root: Path) -> Path:
    return studio_config_dir(om_root) / "brand_kit.json"


def load_brand_kit(om_root: Path) -> dict[str, Any]:
    data = dict(DEFAULT_BRAND_KIT)
    path = brand_kit_path(om_root)
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in data and v is not None:
                        data[k] = v
        except (OSError, ValueError):
            pass
    logo_rel = str(data.get("logoFile") or "").strip()
    if logo_rel:
        cand = studio_config_dir(om_root) / logo_rel
        if not cand.is_file():
            data["logoFile"] = ""
    bgm_rel = str(data.get("customBgmFile") or "").strip()
    if bgm_rel:
        cand = studio_config_dir(om_root) / bgm_rel
        if not cand.is_file():
            data["customBgmFile"] = ""
    return data


def save_brand_kit(om_root: Path, updates: dict[str, Any]) -> dict[str, Any]:
    current = load_brand_kit(om_root)
    for k, v in updates.items():
        if k in DEFAULT_BRAND_KIT and v is not None:
            current[k] = v
    path = brand_kit_path(om_root)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return current


def save_brand_asset(om_root: Path, filename: str, raw_bytes: bytes, kind: str = "logo") -> str:
    cfg_dir = studio_config_dir(om_root)
    ext = Path(filename).suffix.lower()
    if kind == "logo":
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".svg"}:
            ext = ".png"
        target_name = f"brand_logo{ext}"
    else:
        if ext not in {".mp3", ".wav", ".m4a", ".ogg"}:
            ext = ".mp3"
        target_name = f"custom_bgm{ext}"
    dest = cfg_dir / target_name
    dest.write_bytes(raw_bytes)
    if kind == "logo":
        save_brand_kit(om_root, {"logoFile": target_name})
    else:
        save_brand_kit(om_root, {"customBgmFile": target_name, "bgmMood": "custom"})
    return target_name


def resolve_theme_palette(brand_kit: dict[str, Any], override_theme_id: str = "") -> dict[str, Any]:
    tid = (override_theme_id or brand_kit.get("themeId") or "cyber_tech").strip()
    base = dict(THEME_PRESETS.get(tid) or THEME_PRESETS["cyber_tech"])
    custom_pri = str(brand_kit.get("customPrimaryColor") or "").strip()
    custom_acc = str(brand_kit.get("customAccentColor") or "").strip()
    if custom_pri.startswith("#") and len(custom_pri) in (4, 7):
        base["primary"] = custom_pri
    if custom_acc.startswith("#") and len(custom_acc) in (4, 7):
        base["accent"] = custom_acc
    return base


def stage_brand_logo_to_public(om_root: Path, brand_kit: dict[str, Any], public_dir: Path) -> str:
    """Copy configured brand logo (or default EmTroLy horizontal brand logo) into Remotion `public/` dir."""
    if str(brand_kit.get("logoPosition") or "top_left").strip() == "hidden":
        return ""
    src: Path | None = None
    logo_rel = str(brand_kit.get("logoFile") or "").strip()
    if logo_rel:
        cand = studio_config_dir(om_root) / logo_rel
        if cand.is_file():
            src = cand
    if src is None:
        fallbacks = [
            Path(__file__).resolve().parent / "assets" / "brand-logo.png",
            om_root / "studio" / "assets" / "brand-logo.png",
            Path.home() / "openclaw" / "video-factory" / "assets" / "brand" / "logo.png",
            Path.home() / ".openclaw" / "video-factory" / "assets" / "brand" / "logo.png",
        ]
        for fb in fallbacks:
            try:
                if fb.is_file():
                    src = fb
                    break
            except OSError:
                continue
    if src is None or not src.is_file():
        return ""
    public_dir.mkdir(parents=True, exist_ok=True)
    dst_name = f"brand_logo{src.suffix.lower()}"
    shutil.copy2(src, public_dir / dst_name)
    return dst_name

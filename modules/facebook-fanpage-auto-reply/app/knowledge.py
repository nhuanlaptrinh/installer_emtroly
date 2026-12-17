# -*- coding: utf-8 -*-
"""Workspace-backed, per-Fanpage Markdown/TXT knowledge base & role profile manager."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from pathlib import Path
from typing import Any


SAMPLE_FILENAME = "01_huong_dan_mau.md"
PROFILE_FILENAME = "PAGE_PROFILE.json"

SAMPLE_CONTENT = """# Kho tri thức Fanpage mẫu

Hãy chỉnh sửa tệp này, tải lên file Word (.docx) / Excel (.xlsx, .csv) / PDF (.pdf), hoặc gắn Link Google Sheet / Google Docs mô tả nghiệp vụ của Fanpage.

## Thông tin chung
- Thời gian hỗ trợ: 08:30 - 21:30 hằng ngày.
- Kênh hỗ trợ: Bình luận trên Fanpage và Messenger.
- Quy tắc: Trả lời ngắn gọn, lịch sự, không tự bịa thông tin ngoài tài liệu.
"""

ROLE_PRESETS: dict[str, dict[str, str]] = {
    "education": {
        "label": "Đào tạo & Tư vấn khóa học",
        "prompt": (
            "Bạn là chuyên viên tư vấn đào tạo của Fanpage. Nhiệm vụ: tìm hiểu trình độ/mục tiêu của học viên, "
            "tư vấn đúng lộ trình học, lịch học và quyền lợi theo Kho tri thức; giải đáp dễ hiểu, khích lệ và "
            "khéo léo xin SĐT/Zalo khi học viên muốn nhận tài liệu hoặc đăng ký lớp. Không tự bịa học phí ngoài tài liệu."
        ),
    },
    "sales": {
        "label": "Bán hàng & Chốt đơn",
        "prompt": (
            "Bạn là nhân viên tư vấn bán hàng của Fanpage. Nhiệm vụ: tư vấn đúng sản phẩm, mẫu mã, công dụng, "
            "bảng giá, ưu đãi và chính sách vận chuyển/đổi trả dựa trên Kho tri thức; hướng dẫn khách để lại "
            "SĐT + địa chỉ khi muốn đặt hàng. Tuyệt đối không tự bịa giá hoặc khuyến mãi ngoài tài liệu."
        ),
    },
    "booking": {
        "label": "Đặt lịch Dịch vụ / Phòng khám / Spa",
        "prompt": (
            "Bạn là lễ tân tư vấn & đặt lịch hẹn của Fanpage. Nhiệm vụ: lắng nghe nhu cầu/tình trạng của khách, "
            "giới thiệu gói dịch vụ phù hợp theo Kho tri thức, hướng dẫn khung giờ làm việc và xin Tên + SĐT + "
            "Khung giờ mong muốn để giữ lịch hẹn cho khách. Không chẩn đoán hay cam kết ngoài tài liệu."
        ),
    },
    "support": {
        "label": "CSKH & Hỗ trợ kỹ thuật",
        "prompt": (
            "Bạn là chuyên viên CSKH & hỗ trợ kỹ thuật của Fanpage. Nhiệm vụ: hướng dẫn thao tác từng bước rõ ràng "
            "theo tài liệu hướng dẫn, tiếp nhận phản ánh/lỗi với thái độ cầu thị, xin mã đơn hàng hoặc thông tin liên hệ "
            "để chuyển kỹ thuật viên xử lý khi vượt ngoài phạm vi tài liệu."
        ),
    },
    "custom": {
        "label": "Tùy chỉnh riêng theo Fanpage",
        "prompt": "",
    },
}

PRESET_ALIASES: dict[str, str] = {
    "education": "education",
    "khoa-hoc": "education",
    "khoahoc": "education",
    "dao-tao": "education",
    "daotao": "education",
    "sales": "sales",
    "ban-hang": "sales",
    "banhang": "sales",
    "chot-don": "sales",
    "shop": "sales",
    "booking": "booking",
    "dat-lich": "booking",
    "datlich": "booking",
    "phong-kham": "booking",
    "spa": "booking",
    "support": "support",
    "cskh": "support",
    "ky-thuat": "support",
    "ho-tro": "support",
    "custom": "custom",
}


def resolve_role_preset(key_or_alias: str) -> tuple[str, str] | None:
    norm = (key_or_alias or "").strip().lower()
    mapped = PRESET_ALIASES.get(norm)
    if mapped and mapped in ROLE_PRESETS:
        return mapped, ROLE_PRESETS[mapped]["prompt"]
    return None


def _sanitize_filename(name: str) -> str:
    clean = Path(str(name or "").strip()).name
    if not clean:
        raise ValueError("Tên tệp tri thức không được để trống.")
    if not re.fullmatch(r"[A-Za-z0-9_.\- ]+", clean):
        clean = re.sub(r"[^A-Za-z0-9_.\- ]+", "_", clean).strip()
    if not clean:
        raise ValueError("Tên tệp tri thức không hợp lệ.")
    lower = clean.lower()
    if not (lower.endswith(".md") or lower.endswith(".txt")):
        clean = f"{clean}.md"
    return clean


def ensure_default_knowledge(knowledge_dir: Path, *, mirror_dirs: list[Path] | None = None) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    existing = [
        p for p in knowledge_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".md", ".txt"} and p.name.upper() != "README.MD"
    ]
    if existing:
        return existing[0]
    sample = knowledge_dir / SAMPLE_FILENAME
    sample.write_text(SAMPLE_CONTENT, encoding="utf-8", newline="\n")
    for mdir in mirror_dirs or []:
        if mdir.resolve() != knowledge_dir.resolve():
            mdir.mkdir(parents=True, exist_ok=True)
            msample = mdir / SAMPLE_FILENAME
            if not msample.is_file():
                msample.write_text(SAMPLE_CONTENT, encoding="utf-8", newline="\n")
    return sample


def list_knowledge_files(knowledge_dir: Path) -> list[dict[str, Any]]:
    if not knowledge_dir.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for p in sorted(knowledge_dir.iterdir(), key=lambda x: x.name.lower()):
        if p.is_file() and p.suffix.lower() in {".md", ".txt"}:
            stat = p.stat()
            files.append(
                {
                    "name": p.name,
                    "path": str(p.resolve()),
                    "size": stat.st_size,
                    "modified": int(stat.st_mtime),
                }
            )
    return files


def read_knowledge_file(knowledge_dir: Path, name: str) -> str:
    safe_name = _sanitize_filename(name)
    target = (knowledge_dir / safe_name).resolve()
    if target.parent != knowledge_dir.resolve() or not target.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp tri thức: {safe_name}")
    return target.read_text(encoding="utf-8", errors="replace")


def save_knowledge_file(
    knowledge_dir: Path,
    name: str,
    content: str,
    *,
    mirror_dirs: list[Path] | None = None,
) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_filename(name)
    target = (knowledge_dir / safe_name).resolve()
    if target.parent != knowledge_dir.resolve():
        raise ValueError("Đường dẫn tệp tri thức không hợp lệ.")
    text = str(content or "")
    target.write_text(text, encoding="utf-8", newline="\n")
    for mdir in mirror_dirs or []:
        try:
            m_resolved = mdir.resolve()
            if m_resolved != knowledge_dir.resolve():
                m_resolved.mkdir(parents=True, exist_ok=True)
                (m_resolved / safe_name).write_text(text, encoding="utf-8", newline="\n")
        except OSError:
            pass
    _maybe_refresh_workspace_index(knowledge_dir)
    return target


def delete_knowledge_file(
    knowledge_dir: Path,
    name: str,
    *,
    mirror_dirs: list[Path] | None = None,
) -> bool:
    safe_name = _sanitize_filename(name)
    target = (knowledge_dir / safe_name).resolve()
    if target.parent != knowledge_dir.resolve() or not target.is_file():
        return False
    target.unlink()
    for mdir in mirror_dirs or []:
        try:
            m_file = mdir.resolve() / safe_name
            if m_file.is_file():
                m_file.unlink()
        except OSError:
            pass
    _maybe_refresh_workspace_index(knowledge_dir)
    return True


def load_page_profile(knowledge_dir: Path) -> dict[str, Any]:
    prof_path = knowledge_dir / PROFILE_FILENAME
    if not prof_path.is_file():
        return {}
    try:
        data = json.loads(prof_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_page_profile(
    knowledge_dir: Path,
    updates: dict[str, Any],
    *,
    mirror_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    cur = load_page_profile(knowledge_dir)
    cur.update(updates)
    cur["updated_at"] = datetime.now(timezone.utc).isoformat()
    serialized = json.dumps(cur, ensure_ascii=False, indent=2) + "\n"
    (knowledge_dir / PROFILE_FILENAME).write_text(serialized, encoding="utf-8", newline="\n")
    for mdir in mirror_dirs or []:
        try:
            m_resolved = mdir.resolve()
            if m_resolved != knowledge_dir.resolve():
                m_resolved.mkdir(parents=True, exist_ok=True)
                (m_resolved / PROFILE_FILENAME).write_text(serialized, encoding="utf-8", newline="\n")
        except OSError:
            pass
    _maybe_refresh_workspace_index(knowledge_dir)
    return cur


def _maybe_refresh_workspace_index(knowledge_dir: Path) -> None:
    parent = knowledge_dir.parent
    if parent.name != "fanpage-knowledge":
        return
    try:
        lines = [
            "# Kho Tri Thức Chăm Sóc Fanpage AI (Trong OpenClaw Workspace)",
            "",
            "Mỗi Fanpage được lưu tách biệt trong một thư mục riêng theo `Page ID` để không lẫn vai trò và tài liệu:",
            "",
        ]
        for sub in sorted(parent.iterdir(), key=lambda p: p.name.lower()):
            if not sub.is_dir():
                continue
            prof = load_page_profile(sub)
            pname = str(prof.get("page_name") or sub.name)
            role_key = str(prof.get("role_preset") or "custom")
            role_label = ROLE_PRESETS.get(role_key, {}).get("label", role_key)
            sheet_url = str(prof.get("knowledge_sheet_url") or "").strip()
            fcount = len(list_knowledge_files(sub))
            extra = f" · Google Docs: {sheet_url}" if sheet_url else ""
            lines.append(f"- **`{sub.name}/`** — **{pname}** · Vai trò: *{role_label}* · `{fcount}` tệp tri thức{extra}")
        (parent / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    except OSError:
        pass


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w\u00C0-\u1EF9]{2,}", text.lower())}


def _split_large_markdown_sections(fname: str, text: str, chunk_target: int = 1400) -> list[str]:
    if len(text) <= 2200:
        return [f"### Tài liệu: {fname}\n{text}\n"]
    raw_parts = re.split(r"(?=\n## |\n### )", "\n" + text)
    sections: list[str] = []
    buf = ""
    for part in raw_parts:
        piece = part.strip()
        if not piece:
            continue
        if len(piece) > chunk_target * 2:
            for para in piece.split("\n\n"):
                p_clean = para.strip()
                if not p_clean:
                    continue
                if len(buf) + len(p_clean) + 2 <= chunk_target:
                    buf = f"{buf}\n\n{p_clean}".strip() if buf else p_clean
                else:
                    if buf:
                        sections.append(f"### Trích đoạn ({fname})\n{buf}\n")
                    buf = p_clean
            continue
        if len(buf) + len(piece) + 2 <= chunk_target:
            buf = f"{buf}\n\n{piece}".strip() if buf else piece
        else:
            if buf:
                sections.append(f"### Trích đoạn ({fname})\n{buf}\n")
            buf = piece
    if buf:
        sections.append(f"### Trích đoạn ({fname})\n{buf}\n")
    return sections or [f"### Tài liệu: {fname}\n{text[:chunk_target]}\n"]


def build_knowledge_context(knowledge_dir: Path, query_text: str, max_chars: int = 6500) -> str:
    if not knowledge_dir.is_dir():
        return ""
    q_tokens = _tokenize(query_text)
    scored: list[tuple[int, str, str]] = []
    for p in sorted(knowledge_dir.iterdir(), key=lambda x: x.name.lower()):
        if not (p.is_file() and p.suffix.lower() in {".md", ".txt"}):
            continue
        text = p.read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            continue
        bonus = 2 if p.name.startswith(("00_", "02_", "doc_", "web_")) else 0
        for idx, sec in enumerate(_split_large_markdown_sections(p.name, text)):
            overlap = len(q_tokens & _tokenize(sec)) if q_tokens else 0
            scored.append((overlap * 10 + bonus, f"{p.name}#{idx:03d}", sec))

    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    chunks: list[str] = []
    total = 0
    for _, _, section in scored:
        if total + len(section) > max_chars:
            remain = max_chars - total
            if remain > 160:
                chunks.append(section[:remain].rstrip() + "\n...")
            break
        chunks.append(section)
        total += len(section)
    return "\n".join(chunks).strip()

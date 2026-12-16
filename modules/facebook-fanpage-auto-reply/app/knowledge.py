# -*- coding: utf-8 -*-
"""Local Markdown/TXT knowledge base manager for Fanpage AI."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


SAMPLE_FILENAME = "01_huong_dan_mau.md"
SAMPLE_CONTENT = """# Kho tri thức Fanpage mẫu

Hãy chỉnh sửa tệp này hoặc thêm các tệp `.md` / `.txt` mô tả sản phẩm, bảng giá, chính sách giao hàng và giờ làm việc.

## Thông tin chung
- Thời gian hỗ trợ: 08:30 - 21:30 hằng ngày.
- Kênh hỗ trợ: Bình luận trên Fanpage và Messenger.
- Quy tắc: Trả lời ngắn gọn, lịch sự, không tự bịa giá hoặc khuyến mãi ngoài tài liệu.
"""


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


def ensure_default_knowledge(knowledge_dir: Path) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    existing = [
        p for p in knowledge_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".md", ".txt"}
    ]
    if existing:
        return existing[0]
    sample = knowledge_dir / SAMPLE_FILENAME
    sample.write_text(SAMPLE_CONTENT, encoding="utf-8", newline="\n")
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


def save_knowledge_file(knowledge_dir: Path, name: str, content: str) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_filename(name)
    target = (knowledge_dir / safe_name).resolve()
    if target.parent != knowledge_dir.resolve():
        raise ValueError("Đường dẫn tệp tri thức không hợp lệ.")
    target.write_text(str(content or ""), encoding="utf-8", newline="\n")
    return target


def delete_knowledge_file(knowledge_dir: Path, name: str) -> bool:
    safe_name = _sanitize_filename(name)
    target = (knowledge_dir / safe_name).resolve()
    if target.parent != knowledge_dir.resolve() or not target.is_file():
        return False
    target.unlink()
    return True


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w\u00C0-\u1EF9]{2,}", text.lower())}


def build_knowledge_context(knowledge_dir: Path, query_text: str, max_chars: int = 5500) -> str:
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
        overlap = len(q_tokens & _tokenize(text)) if q_tokens else 0
        scored.append((overlap, p.name, text))

    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    chunks: list[str] = []
    total = 0
    for _, fname, body in scored:
        section = f"### Tài liệu: {fname}\n{body}\n"
        if total + len(section) > max_chars:
            remain = max_chars - total
            if remain > 120:
                chunks.append(section[:remain].rstrip() + "\n...")
            break
        chunks.append(section)
        total += len(section)
    return "\n".join(chunks).strip()

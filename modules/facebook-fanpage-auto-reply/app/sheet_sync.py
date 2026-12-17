# -*- coding: utf-8 -*-
"""Zero-OAuth Google Sheet & Google Docs knowledge sync for Fanpage AI."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


SHEET_SYNC_FILENAME = "00_google_sheet_tri_thuc.md"
DOCS_SYNC_FILENAME = "00_google_docs_tri_thuc.md"


def parse_google_doc_or_sheet_url(raw_url: str) -> dict[str, str]:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Đường dẫn Google Sheet / Google Docs không được để trống.")

    m_sheet = re.search(r"docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{15,})", url)
    if m_sheet:
        doc_id = m_sheet.group(1)
        m_gid = re.search(r"[?&#]gid=([0-9]+)", url)
        gid = m_gid.group(1) if m_gid else ""
        export_url = f"https://docs.google.com/spreadsheets/d/{doc_id}/export?format=csv"
        if gid:
            export_url += f"&gid={gid}"
        return {"kind": "sheet", "id": doc_id, "gid": gid, "export_url": export_url, "source_url": url}

    m_doc = re.search(r"docs\.google\.com/document/d/([A-Za-z0-9_-]{15,})", url)
    if m_doc:
        doc_id = m_doc.group(1)
        export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=txt"
        return {"kind": "doc", "id": doc_id, "gid": "", "export_url": export_url, "source_url": url}

    if url.startswith(("https://", "http://")):
        return {"kind": "raw_url", "id": "", "gid": "", "export_url": url, "source_url": url}

    raise ValueError("Link không đúng định dạng Google Sheet hoặc Google Docs.")


def fetch_remote_knowledge(raw_url: str, *, timeout: int = 20, tz_offset_hours: float = 7.0) -> dict[str, Any]:
    """Fetch public-link Google Sheet (CSV) or Google Docs (TXT) and format into structured Markdown + optional role prompt."""
    info = parse_google_doc_or_sheet_url(raw_url)
    req = urllib.request.Request(
        info["export_url"],
        headers={
            "User-Agent": "EmTroLy-FanpageAI-SheetSync/2.0",
            "Accept": "text/csv,text/plain,*/*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            final_url = resp.geturl()
            raw = resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(
                "Google Sheet/Docs đang để riêng tư. Anh bấm nút 'Chia sẻ' (Share) trên file Google -> chuyển sang 'Bất kỳ ai có đường liên kết đều có thể xem' (Anyone with the link -> Viewer) nhé!"
            ) from exc
        raise RuntimeError(f"Không tải được link Google ({exc.code}).") from exc
    except Exception as exc:
        raise RuntimeError(f"Lỗi kết nối khi đồng bộ Google Sheet/Docs: {exc}") from exc

    if "accounts.google.com" in final_url or ("text/html" in ctype and info["kind"] in {"sheet", "doc"}):
        raise RuntimeError(
            "File Google Sheet/Docs chưa mở quyền xem qua link. Anh bấm 'Chia sẻ' -> chọn 'Bất kỳ ai có đường liên kết đều có thể xem' rồi bấm đồng bộ lại nhé!"
        )

    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise RuntimeError("File Google Sheet / Google Docs hiện đang trống.")

    stamp = datetime.now(timezone(timedelta(hours=tz_offset_hours))).strftime("%Y-%m-%d %H:%M")
    extracted_role = ""

    if info["kind"] == "sheet" or "text/csv" in ctype:
        reader = csv.reader(io.StringIO(text))
        rows = [[str(c or "").strip() for c in r] for r in reader if any(str(x or "").strip() for x in r)]
        if not rows:
            raise RuntimeError("Bảng Google Sheet chưa có dòng dữ liệu nào.")

        md_lines = [
            f"# Kho Tri Thức Đồng Bộ Từ Google Sheet ({stamp})",
            f"- Nguồn: {info['source_url']}",
            "",
        ]
        headers = rows[0]
        # Detect structured Q&A / Role rows
        for r in rows[1:] if len(rows) > 1 else rows:
            first_col = r[0].lower() if r else ""
            if len(r) >= 2 and first_col in {"vai trò", "vai tro", "chức năng", "chuc nang", "system_prompt", "prompt"}:
                if r[1].strip():
                    extracted_role = r[1].strip()
                continue
            # Check active status column if present (skip rows explicitly marked TẮT / OFF / FALSE / KHÔNG)
            if len(r) >= 4 and r[-1].strip().upper() in {"TẮT", "TAT", "OFF", "FALSE", "0", "NHÁP", "KHÔNG", "KHONG", "NO"}:
                continue
            pairs = []
            for idx, val in enumerate(r):
                if not val:
                    continue
                col_name = headers[idx] if idx < len(headers) and headers[idx] else f"Cột {idx + 1}"
                pairs.append(f"- **{col_name}**: {val}")
            if pairs:
                title = r[1] if len(r) >= 2 and r[1] else r[0]
                md_lines.append(f"### {title[:120]}")
                md_lines.extend(pairs)
                md_lines.append("")

        markdown = "\n".join(md_lines).strip() + "\n"
        return {
            "ok": True,
            "kind": "sheet",
            "filename": SHEET_SYNC_FILENAME,
            "rows_count": max(0, len(rows) - 1) if len(rows) > 1 else len(rows),
            "extracted_role": extracted_role,
            "markdown": markdown,
        }

    doc_role = ""
    for ln in text.splitlines()[:15]:
        m_role = re.match(r"(?i)^\s*(?:vai\s*trò|vai\s*tro|chức\s*năng\s*fanpage|system_prompt)\s*:\s*(.+)$", ln.strip())
        if m_role and m_role.group(1).strip():
            doc_role = m_role.group(1).strip()
            break

    target_fname = DOCS_SYNC_FILENAME if info["kind"] == "doc" else SHEET_SYNC_FILENAME
    markdown = (
        f"# Kho Tri Thức Đồng Bộ Từ Google Docs ({stamp})\n"
        f"- Nguồn: {info['source_url']}\n\n"
        f"{text}\n"
    )
    return {
        "ok": True,
        "kind": info["kind"],
        "filename": target_fname,
        "rows_count": len([ln for ln in text.splitlines() if ln.strip()]),
        "extracted_role": doc_role,
        "markdown": markdown,
    }

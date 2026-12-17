# -*- coding: utf-8 -*-
"""Stdlib-only multi-format document importer (.docx, .xlsx, .csv, .pdf, .html, .json, .txt, .md) for Fanpage Knowledge Base."""

from __future__ import annotations

import csv
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib


SUPPORTED_UPLOAD_EXTENSIONS = {
    ".md",
    ".txt",
    ".docx",
    ".xlsx",
    ".csv",
    ".tsv",
    ".pdf",
    ".json",
    ".html",
    ".htm",
}


def decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1258", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_docx_bytes(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("File .docx không hợp lệ (thiếu word/document.xml).")
        xml_bytes = zf.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = root.find(f"{ns_w}body")
    container = body if body is not None else root

    def _para_text(p_elem: ET.Element) -> str:
        parts: list[str] = []
        for node in p_elem.iter():
            if node.tag == f"{ns_w}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{ns_w}tab":
                parts.append("\t")
            elif node.tag in (f"{ns_w}br", f"{ns_w}cr"):
                parts.append("\n")
        return "".join(parts).strip()

    blocks: list[str] = []
    for child in list(container):
        if child.tag == f"{ns_w}p":
            txt = _para_text(child)
            if txt:
                p_style = child.find(f"./{ns_w}pPr/{ns_w}pStyle")
                style_val = (p_style.attrib.get(f"{ns_w}val", "") if p_style is not None else "").lower()
                if "heading1" in style_val or style_val == "1":
                    blocks.append(f"## {txt}")
                elif "heading2" in style_val or style_val == "2":
                    blocks.append(f"### {txt}")
                else:
                    blocks.append(txt)
        elif child.tag == f"{ns_w}tbl":
            rows_md: list[list[str]] = []
            for tr in child.findall(f"./{ns_w}tr"):
                cells: list[str] = []
                for tc in tr.findall(f"./{ns_w}tc"):
                    cell_paras = [_para_text(p) for p in tc.findall(f".//{ns_w}p")]
                    cell_txt = " / ".join(x for x in cell_paras if x).replace("|", "\\|").replace("\n", " ")
                    cells.append(cell_txt)
                if any(cells):
                    rows_md.append(cells)
            if rows_md:
                blocks.append(_rows_to_markdown_table(rows_md))

    return "\n\n".join(blocks).strip()


def _col_letters_to_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _extract_xlsx_bytes(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    texts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                    shared_strings.append("".join(texts))

        sheet_titles: dict[str, str] = {}
        if "xl/workbook.xml" in names:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            sheet_idx = 1
            for elem in wb_root.iter():
                if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                    sname = elem.attrib.get("name") or f"Sheet {sheet_idx}"
                    sheet_titles[f"xl/worksheets/sheet{sheet_idx}.xml"] = sname
                    sheet_idx += 1

        sheet_files = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        sections: list[str] = []
        for sf in sheet_files:
            ws_root = ET.fromstring(zf.read(sf))
            rows_data: list[list[str]] = []
            for row_el in ws_root.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                row_cells: dict[int, str] = {}
                next_col = 0
                for c_el in list(row_el):
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    col_idx = _col_letters_to_index(ref) if ref else next_col
                    next_col = col_idx + 1
                    c_type = c_el.attrib.get("t", "")
                    val = ""
                    if c_type == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in list(c_el) if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        raw_v = (v_el.text or "").strip() if v_el is not None else ""
                        if c_type == "s" and raw_v.isdigit():
                            s_idx = int(raw_v)
                            val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else raw_v
                        else:
                            val = raw_v
                    if val.strip():
                        row_cells[col_idx] = val.strip()
                if row_cells:
                    max_c = min(max(row_cells.keys()), 30)
                    rows_data.append([row_cells.get(i, "") for i in range(max_c + 1)])
            if rows_data:
                title = sheet_titles.get(sf) or Path(sf).stem
                sections.append(f"## Bảng: {title}\n\n{_rows_to_markdown_table(rows_data)}")
        return "\n\n".join(sections).strip()


def _rows_to_markdown_table(rows: list[list[str]]) -> str:
    cleaned = [[str(c or "").strip().replace("|", "\\|").replace("\r", " ").replace("\n", " ") for c in r] for r in rows if any(str(x or "").strip() for x in r)]
    if not cleaned:
        return ""
    width = max(len(r) for r in cleaned)
    padded = [r + [""] * (width - len(r)) for r in cleaned]
    header = padded[0]
    if not any(header):
        header = [f"Cột {i + 1}" for i in range(width)]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for r in padded[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _extract_csv_bytes(raw: bytes, delimiter: str | None = None) -> str:
    text = decode_text_bytes(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    sep = delimiter
    if sep is None:
        sample = "\n".join(lines[:10])
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            sep = dialect.delimiter
        except csv.Error:
            sep = ","
    reader = csv.reader(io.StringIO(text), delimiter=sep)
    rows = [row for row in reader if any(str(c or "").strip() for c in row)]
    return _rows_to_markdown_table(rows)


class _SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self._skip += 1
        elif t in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data.strip():
            self.parts.append(data.strip() + " ")


def _decode_pdf_literal(token: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(token)
    while i < n:
        ch = token[i]
        if ch == 0x5C and i + 1 < n:
            nxt = token[i + 1]
            if nxt in (ord("n"), ord("r")):
                out.append(0x0A)
                i += 2
                continue
            if nxt == ord("t"):
                out.append(0x09)
                i += 2
                continue
            if 48 <= nxt <= 55:
                oct_digits = bytes([nxt])
                j = i + 2
                while j < n and len(oct_digits) < 3 and 48 <= token[j] <= 55:
                    oct_digits += bytes([token[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    raw_b = bytes(out)
    if raw_b.startswith(b"\xfe\xff"):
        return raw_b[2:].decode("utf-16-be", errors="ignore")
    return decode_text_bytes(raw_b)


def _extract_pdf_bytes(raw: bytes) -> str:
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(raw))
            pages = [p.extract_text() or "" for p in reader.pages]
            joined = "\n\n".join(x.strip() for x in pages if x.strip())
            if joined:
                return joined
        except Exception:
            pass

    # Pure-stdlib PDF stream text fallback (FlateDecode + BT..ET Tj/TJ)
    chunks: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        stream_data = m.group(1)
        for cand in (stream_data,):
            decomp = None
            try:
                decomp = zlib.decompress(cand)
            except zlib.error:
                if b"BT" in cand and b"ET" in cand:
                    decomp = cand
            if not decomp or b"BT" not in decomp:
                continue
            for bt in re.findall(rb"BT(.*?)ET", decomp, flags=re.DOTALL):
                pieces: list[str] = []
                for lit in re.findall(rb"\((?:\\.|[^\\()])*\)", bt):
                    txt = _decode_pdf_literal(lit[1:-1]).strip()
                    if txt:
                        pieces.append(txt)
                for hex_m in re.findall(rb"<([0-9A-Fa-f]{4,})>", bt):
                    try:
                        hb = bytes.fromhex(hex_m.decode("ascii"))
                        txt = (hb.decode("utf-16-be", errors="ignore") if len(hb) % 2 == 0 else decode_text_bytes(hb)).strip()
                        if txt and any(ch.isalnum() for ch in txt):
                            pieces.append(txt)
                    except ValueError:
                        pass
                if pieces:
                    chunks.append(" ".join(pieces))
    text = "\n".join(chunks).strip()
    if not text:
        raise ValueError("Không bóc tách được chữ từ PDF này (có thể là PDF ảnh scan). Anh hãy tải lên bản Word (.docx), Excel (.xlsx/.csv) hoặc .txt/.md.")
    return text


def extract_document_to_markdown(filename: str, raw: bytes) -> tuple[str, str]:
    """Convert uploaded document bytes into (target_md_filename, markdown_content)."""
    orig = Path(str(filename or "tai_lieu.md").strip()).name
    ext = Path(orig).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9_.\-\u00C0-\u1EF9 ]+", "_", Path(orig).stem).strip() or "tai_lieu"
    # Keep ASCII-safe filename for cross-tool safety while preserving full Vietnamese title inside Markdown
    ascii_stem = re.sub(r"[^A-Za-z0-9_.\-]+", "_", stem.encode("ascii", "ignore").decode("ascii")).strip("_") or "tai_lieu"

    if ext in {".md", ".txt"}:
        body = decode_text_bytes(raw).strip()
        target_name = f"{ascii_stem}{ext}"
        return target_name, body

    if ext == ".docx":
        body = _extract_docx_bytes(raw)
    elif ext == ".xlsx":
        body = _extract_xlsx_bytes(raw)
    elif ext in {".csv", ".tsv"}:
        body = _extract_csv_bytes(raw, delimiter="\t" if ext == ".tsv" else None)
    elif ext == ".pdf":
        body = _extract_pdf_bytes(raw)
    elif ext in {".html", ".htm"}:
        parser = _SimpleHTMLTextExtractor()
        parser.feed(decode_text_bytes(raw))
        body = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    elif ext == ".json":
        obj = json.loads(decode_text_bytes(raw))
        body = "```json\n" + json.dumps(obj, ensure_ascii=False, indent=2) + "\n```"
    else:
        raise ValueError(
            f"Định dạng '{ext or orig}' chưa hỗ trợ. Hỗ trợ: Word (.docx), Excel (.xlsx, .csv), PDF (.pdf), Markdown (.md), Text (.txt), JSON (.json)."
        )

    if not body.strip():
        raise ValueError(f"Tệp '{orig}' rỗng hoặc không có nội dung văn bản.")

    md = f"# Tài liệu: {orig}\n\n{body.strip()}\n"
    return f"doc_{ascii_stem}.md", md

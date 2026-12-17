# -*- coding: utf-8 -*-
"""Smart Website & Landing Page crawler that extracts products, courses, pricing & policies into Workspace Markdown."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import socket
import ssl
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


SKIP_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp",
    ".pdf", ".zip", ".rar", ".7z", ".gz", ".mp4", ".mp3", ".avi", ".mov",
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".eot", ".xml", ".json",
)

SKIP_PATH_TOKENS = (
    "/wp-admin", "/wp-login", "/wp-json", "/xmlrpc", "/cart", "/gio-hang",
    "/checkout", "/thanh-toan", "/login", "/dang-nhap", "/register", "/dang-ky-tai-khoan",
    "/my-account", "/feed/", "/author/", "/tag/", "?add-to-cart=", "?replytocom=",
)

HIGH_PRIORITY_KEYWORDS = (
    "bang-gia", "bảng giá", "hoc-phi", "học phí", "pricing", "price", "gia-",
    "khoa-hoc", "khóa học", "course", "chuong-trinh", "chương trình", "lo-trinh", "lộ trình",
    "san-pham", "sản phẩm", "product", "dich-vu", "dịch vụ", "service", "goi-", "combo",
)

MEDIUM_PRIORITY_KEYWORDS = (
    "uu-dai", "ưu đãi", "khuyen-mai", "khuyến mãi", "chinh-sach", "chính sách",
    "bao-hanh", "bảo hành", "hoan-tien", "hoàn tiền", "cam-ket", "cam kết",
    "faq", "hoi-dap", "hỏi đáp", "cau-hoi", "câu hỏi", "gioi-thieu", "giới thiệu",
    "about", "lien-he", "liên hệ", "contact", "lich-hoc", "lịch học", "khai-giang",
)


def _normalize_host(netloc: str) -> str:
    host = (netloc or "").split("@")[-1].split(":")[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def validate_public_web_url(raw_url: str, *, allow_local: bool = False) -> str:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Đường dẫn Website không được để trống.")
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        url = "https://" + url

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Đường dẫn Website không hợp lệ (cần dạng https://tenmien.com).")

    eff_allow_local = allow_local or os.environ.get("EMTROLY_ALLOW_LOCAL_WEB_CRAWL", "").strip() == "1"
    if not eff_allow_local:
        host = parsed.hostname.strip().lower()
        if host in {"localhost", "0.0.0.0"} or host.endswith(".local"):
            raise ValueError("Không hỗ trợ quét địa chỉ nội bộ (localhost).")
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        except socket.gaierror as exc:
            raise RuntimeError(f"Không phân giải được tên miền '{host}': {exc}") from exc
        for info in infos:
            ip_str = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
                if ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_link_local or ip_obj.is_reserved:
                    raise ValueError("Vì lý do bảo mật, chỉ hỗ trợ quét Website công khai trên Internet.")
            except ValueError as ve:
                if "bảo mật" in str(ve):
                    raise
    return urllib.parse.urlunparse((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", "", parsed.query, ""))


class _CleanWebsiteParser(HTMLParser):
    IGNORE_TAGS = {"script", "style", "noscript", "svg", "iframe", "canvas", "template"}
    CHROME_TAGS = {"nav", "footer", "aside"}
    BLOCK_TAGS = {"p", "div", "section", "article", "main", "header", "blockquote", " br", "br", "hr"}
    HEADING_TAGS = {"h1", "h2", "h3", "h4"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title = ""
        self.meta_desc = ""
        self.links: list[tuple[str, str]] = []
        self.jsonld_facts: list[str] = []

        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._ignore_depth = 0
        self._chrome_depth = 0
        self._active_href = ""
        self._anchor_buf: list[str] = []

        self._in_cell = False
        self._cell_buf: list[str] = []
        self._row_cells: list[str] = []

        self._cur_prefix = ""
        self._cur_buf: list[str] = []
        self.blocks: list[str] = []

    def _flush_block(self) -> None:
        if not self._cur_buf:
            self._cur_prefix = ""
            return
        txt = re.sub(r"\s+", " ", "".join(self._cur_buf)).strip()
        self._cur_buf = []
        prefix = self._cur_prefix
        self._cur_prefix = ""
        if len(txt) < 2:
            return
        self.blocks.append(f"{prefix}{txt}" if prefix else txt)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "meta":
            name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            content = attr_map.get("content", "").strip()
            if content and name in {"description", "og:description"} and not self.meta_desc:
                self.meta_desc = content
            elif content and name == "og:title" and not self.title:
                self.title = content
            return

        if t == "script" and "ld+json" in attr_map.get("type", "").lower():
            self._in_jsonld = True
            self._jsonld_buf = []
            return

        if t in self.IGNORE_TAGS:
            self._ignore_depth += 1
            return

        if self._ignore_depth > 0:
            return

        if t == "title":
            self._in_title = True
            return

        if t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.lower().startswith(("javascript:", "mailto:", "tel:", "#")):
                self._active_href = urllib.parse.urljoin(self.base_url, href)
                self._anchor_buf = []

        if t in self.CHROME_TAGS:
            self._flush_block()
            self._chrome_depth += 1
            return

        if self._chrome_depth > 0:
            return

        if t in self.HEADING_TAGS:
            self._flush_block()
            self._cur_prefix = "### " if t in {"h1", "h2"} else "#### "
        elif t == "li":
            self._flush_block()
            self._cur_prefix = "- "
        elif t == "tr":
            self._flush_block()
            self._row_cells = []
        elif t in {"td", "th"}:
            self._in_cell = True
            self._cell_buf = []
        elif t in self.BLOCK_TAGS:
            self._flush_block()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script" and self._in_jsonld:
            self._in_jsonld = False
            raw_j = "".join(self._jsonld_buf).strip()
            if raw_j:
                self._extract_jsonld(raw_j)
            return

        if t in self.IGNORE_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
            return

        if self._ignore_depth > 0:
            return

        if t == "title":
            self._in_title = False
            return

        if t == "a" and self._active_href:
            anchor_txt = re.sub(r"\s+", " ", "".join(self._anchor_buf)).strip()
            self.links.append((self._active_href, anchor_txt))
            self._active_href = ""
            self._anchor_buf = []

        if t in self.CHROME_TAGS and self._chrome_depth > 0:
            self._chrome_depth -= 1
            return

        if self._chrome_depth > 0:
            return

        if t in {"td", "th"} and self._in_cell:
            self._in_cell = False
            cell_txt = re.sub(r"\s+", " ", "".join(self._cell_buf)).strip()
            if cell_txt:
                self._row_cells.append(cell_txt)
        elif t == "tr":
            if self._row_cells:
                self.blocks.append("- " + " | ".join(self._row_cells))
            self._row_cells = []
        elif t in self.HEADING_TAGS or t == "li" or t in self.BLOCK_TAGS:
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._ignore_depth > 0:
            return
        if self._in_title:
            t_piece = re.sub(r"\s+", " ", data).strip()
            if t_piece:
                self.title = (f"{self.title} {t_piece}").strip() if self.title else t_piece
            return
        if self._active_href:
            self._anchor_buf.append(data)
        if self._chrome_depth > 0:
            return
        if self._in_cell:
            self._cell_buf.append(data)
        else:
            self._cur_buf.append(data)

    def _extract_jsonld(self, raw_json: str) -> None:
        try:
            parsed = json.loads(raw_json)
        except ValueError:
            return
        stack = [parsed]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
                continue
            if not isinstance(cur, dict):
                continue
            if "@graph" in cur and isinstance(cur["@graph"], list):
                stack.extend(cur["@graph"])
            kind = str(cur.get("@type") or "").lower()
            name = str(cur.get("name") or "").strip()
            desc = str(cur.get("description") or "").strip()
            if kind in {"product", "course", "service"} and name:
                price_txt = ""
                offers = cur.get("offers")
                if isinstance(offers, list) and offers:
                    offers = offers[0]
                if isinstance(offers, dict):
                    pr = str(offers.get("price") or offers.get("lowPrice") or "").strip()
                    cur_code = str(offers.get("priceCurrency") or "").strip()
                    if pr:
                        price_txt = f" — Giá: {pr} {cur_code}".rstrip()
                fact = f"- **{name}**{price_txt}"
                if desc:
                    fact += f": {re.sub(r'<[^>]+>', ' ', desc)[:260].strip()}"
                if fact not in self.jsonld_facts:
                    self.jsonld_facts.append(fact)
            elif kind == "question" and name:
                ans_obj = cur.get("acceptedAnswer")
                ans_txt = str(ans_obj.get("text") or "").strip() if isinstance(ans_obj, dict) else ""
                if ans_txt:
                    clean_ans = re.sub(r"<[^>]+>", " ", ans_txt)
                    clean_ans = re.sub(r"\s+", " ", clean_ans).strip()
                    fact = f"- **Hỏi: {name}** -> Đáp: {clean_ans[:320]}"
                    if fact not in self.jsonld_facts:
                        self.jsonld_facts.append(fact)


def _fetch_html_page(url: str, *, timeout: int = 15) -> tuple[str, str]:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if ctype and not any(t in ctype for t in ("text/html", "application/xhtml", "text/plain")):
            return "", resp.geturl()
        final_url = resp.geturl()
        raw = resp.read(2 * 1024 * 1024)

    charset = "utf-8"
    m_cs = re.search(r"charset=([A-Za-z0-9_\-]+)", ctype)
    if m_cs:
        charset = m_cs.group(1)
    try:
        decoded = raw.decode(charset, errors="replace")
    except LookupError:
        decoded = raw.decode("utf-8", errors="replace")
    return html.unescape(decoded), final_url


def _rank_candidate_subpages(seed_url: str, links: list[tuple[str, str]], *, limit: int = 5) -> list[str]:
    seed_parsed = urllib.parse.urlparse(seed_url)
    seed_host = _normalize_host(seed_parsed.netloc)
    seed_norm = seed_url.rstrip("/")

    scored: dict[str, int] = {}
    for raw_href, anchor in links:
        parsed = urllib.parse.urlparse(raw_href)
        if parsed.scheme.lower() not in {"http", "https"}:
            continue
        if _normalize_host(parsed.netloc) != seed_host:
            continue
        path_low = (parsed.path or "/").lower()
        if any(path_low.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue
        full_no_frag = urllib.parse.urlunparse((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", "", parsed.query, ""))
        if full_no_frag.rstrip("/") == seed_norm:
            continue
        if any(tok in full_no_frag.lower() for tok in SKIP_PATH_TOKENS):
            continue

        hay = f"{urllib.parse.unquote(path_low)} {(anchor or '').lower()}"
        score = 10
        for kw in HIGH_PRIORITY_KEYWORDS:
            if kw in hay:
                score += 50
        for kw in MEDIUM_PRIORITY_KEYWORDS:
            if kw in hay:
                score += 25
        depth = len([seg for seg in path_low.split("/") if seg])
        score -= min(depth, 5) * 2

        if full_no_frag not in scored or score > scored[full_no_frag]:
            scored[full_no_frag] = score

    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], len(kv[0])))
    return [u for u, _ in ranked[:max(0, limit)]]


def crawl_website_knowledge(
    raw_url: str,
    *,
    max_pages: int = 6,
    timeout: int = 15,
    tz_offset_hours: float = 7.0,
    allow_local: bool = False,
) -> dict[str, Any]:
    """Crawl a website + its top product/pricing/course/policy subpages into structured Workspace Markdown."""
    seed_url = validate_public_web_url(raw_url, allow_local=allow_local)
    max_p = max(1, min(12, int(max_pages)))

    try:
        seed_html, final_seed = _fetch_html_page(seed_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Website trả về mã lỗi HTTP {exc.code} khi truy cập {seed_url}.") from exc
    except Exception as exc:
        raise RuntimeError(f"Không thể kết nối tới Website {seed_url}: {exc}") from exc

    if not seed_html.strip():
        raise RuntimeError("Trang web không trả về nội dung văn bản HTML có thể đọc được.")

    seed_parser = _CleanWebsiteParser(final_seed)
    seed_parser.feed(seed_html)
    seed_parser._flush_block()

    subpages = _rank_candidate_subpages(final_seed, seed_parser.links, limit=max_p - 1)
    crawled_pages: list[dict[str, Any]] = [
        {
            "url": final_seed,
            "title": seed_parser.title or final_seed,
            "meta_desc": seed_parser.meta_desc,
            "jsonld": seed_parser.jsonld_facts,
            "blocks": seed_parser.blocks,
        }
    ]

    for sub_url in subpages:
        try:
            validate_public_web_url(sub_url, allow_local=allow_local)
            sub_html, sub_final = _fetch_html_page(sub_url, timeout=timeout)
            if not sub_html.strip():
                continue
            p = _CleanWebsiteParser(sub_final)
            p.feed(sub_html)
            p._flush_block()
            if p.blocks or p.jsonld_facts:
                crawled_pages.append(
                    {
                        "url": sub_final,
                        "title": p.title or sub_final,
                        "meta_desc": p.meta_desc,
                        "jsonld": p.jsonld_facts,
                        "blocks": p.blocks,
                    }
                )
        except Exception:
            continue

    host_slug = re.sub(r"[^a-zA-Z0-9]+", "_", _normalize_host(urllib.parse.urlparse(final_seed).netloc)).strip("_").lower() or "website"
    filename = f"web_{host_slug}.md"
    stamp = datetime.now(timezone(timedelta(hours=tz_offset_hours))).strftime("%Y-%m-%d %H:%M")

    seen_lines: set[str] = set()
    md_out: list[str] = [
        f"# Tri Thức Tự Động Hút Từ Website: {crawled_pages[0]['title']} ({stamp})",
        f"- Trang gốc: {final_seed}",
        f"- Số trang đã quét tự động: {len(crawled_pages)} trang",
        "",
    ]

    for idx, pg in enumerate(crawled_pages, 1):
        md_out.append(f"## Trang {idx}: {pg['title']}")
        md_out.append(f"- Nguồn: {pg['url']}")
        if pg["meta_desc"]:
            md_out.append(f"- Mô tả: {pg['meta_desc']}")
        if pg["jsonld"]:
            md_out.append("### Dữ liệu Sản phẩm / Khóa học / Hỏi đáp chuẩn (Schema)")
            for fact in pg["jsonld"][:30]:
                if fact not in seen_lines:
                    seen_lines.add(fact)
                    md_out.append(fact)

        kept_blocks = 0
        for blk in pg["blocks"]:
            norm_key = blk.lower().strip()
            if len(norm_key) < 4:
                continue
            # Deduplicate repeated menu/boilerplate lines across subpages while keeping headings
            if not blk.startswith("#") and norm_key in seen_lines:
                continue
            seen_lines.add(norm_key)
            md_out.append(blk)
            kept_blocks += 1
            if kept_blocks >= 160:
                break
        md_out.append("")

    markdown = "\n".join(md_out).strip() + "\n"
    if len(markdown) > 60000:
        markdown = markdown[:60000].rstrip() + "\n"

    return {
        "ok": True,
        "seed_url": final_seed,
        "filename": filename,
        "pages_crawled": len(crawled_pages),
        "urls": [p["url"] for p in crawled_pages],
        "chars": len(markdown),
        "markdown": markdown,
    }

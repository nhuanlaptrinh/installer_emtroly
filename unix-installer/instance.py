"""Create a fresh per-user installation without changing existing instances."""

import json
import os
from pathlib import Path

from configuration import create_config
from settings import validate


def _write_private(path, content):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)


def initialize(settings, home, port):
    values = validate(settings)
    home = Path(home)
    if not home.is_absolute() or home.resolve() != home or home != Path.home().resolve() or not home.is_dir():
        raise ValueError("Current user's resolved home directory is required")
    root = home / (".openclaw-member-" + values["member"])
    if root.exists() or root.is_symlink():
        raise FileExistsError("Instance already exists; it was not changed")
    document = create_config(values, root, port)
    root.mkdir(mode=0o700)
    from uninstaller import write_installing_marker
    write_installing_marker(root, values["member"])
    workspace = root / "workspace"
    workspace.mkdir(mode=0o700)
    if values["telegram_token"]:
        _write_private(root / "telegram.token", values["telegram_token"] + "\n")
    _write_private(root / "member-provider.secret", values["ai_api_key"] + "\n")
    _write_private(root / "openclaw.json", json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    assistant_name = values.get("assistant_name", "Em Trợ Lý")
    audience = values.get("audience", "")
    addressing = values.get("addressing", "")
    style = values.get("style", "")
    profile_md = (
        f"# Ho so tro ly\n\n"
        f"Ten tro ly: {assistant_name}\n\n"
        f"Doi tuong phuc vu: {audience}\n\n"
        f"Cach xung ho: {addressing}\n\n"
        f"Phong cach tra loi: {style}\n"
    )
    _write_private(workspace / "CUSTOMER_PROFILE.md", profile_md)
    agents_md = (
        "Read CUSTOMER_PROFILE.md and follow the assistant name, audience, addressing and response style.\n\n"
        "<!-- emtroly-video-script-approval:start -->\n"
        "## Quy tắc vận hành ứng dụng bằng AI Ngữ Cảnh (Duyệt đúng 1 lần — Không bắt từ khóa cứng)\n"
        "- **Áp dụng AI hiểu ngữ cảnh tự nhiên cho TẤT CẢ ứng dụng trong Em Trợ Lý** (Video Ngắn AI, Video Người Dẫn AI, Video Đồ Họa Studio, Đăng Bài Đa Kênh, Kết Nối Zalo Cá Nhân, Tạo Ảnh AI, Giọng Đọc TTS, Tài Liệu DOCX/PDF):\n"
        "  1. Tự hiểu mọi cách diễn đạt tự nhiên tiếng Việt, viết tắt (`a`, `e`, `ko`, `dc`, `triển`, `chốt`, `quất luôn`...), tin nhắn gửi rời nhiều câu (gửi ảnh/tệp trước, gõ yêu cầu sau) và Reply trích dẫn.\n"
        "  2. Lượt 1 khi tạo video mới chỉ lên kịch bản nháp (`--draft-only` / `--draft` / `--plan-only`) gửi duyệt đúng 1 lần trước.\n"
        "  3. Lượt 2 khi người dùng chốt tự nhiên (*“A duyệt nhé”*, *“Ổn đó làm thôi”*), truyền `--approved` chạy trọn gói đến khi giao xong MP4. Nếu người dùng **vừa dặn chỉnh sửa nhẹ vừa bảo làm luôn trong 1 câu** (*“Sửa câu 2 ngắn lại rồi xuất luôn nhé”*), tự cập nhật bản nháp và chạy thẳng ra kết quả luôn, không hỏi duyệt lần 2.\n"
        "  4. Đọc `unified-app-context.json` trong thư mục state OpenClaw để kế thừa chủ đề & tệp đính kèm khi người dùng hỏi ngắn (*“Xong chưa?”*) hoặc đổi giữa các ứng dụng.\n"
        "  5. Tuyệt đối không trả về `NO_REPLY` trống không trừ khi đã gửi thành công phản hồi/tệp qua công cụ `message` (có `messageId`).\n"
        "  6. **Mặc định dùng `cau-hinh-alt-codex` khi cài đặt/cấu hình Codex Extension & chống tràn context**: Mọi thao tác cài đặt, đổi model, tạo isolated `CODEX_HOME` hoặc xử lý lỗi tràn ngữ cảnh Codex (`[400] input_too_large` / `context_length_exceeded`) bắt buộc đọc `skills/cau-hinh-alt-codex/SKILL.md` và chạy `scripts/apply_codex_context_guard.py --preset universal` (khóa `272000 / 180000 / 10000 / 65536` ở đầu `config.toml`).\n"
        "  7. **Tạo ảnh AI bằng Codex**: Luôn dùng công cụ `image_generate` với model `openai/cx/gpt-image-2` qua `https://codex.anhlaptrinh.vn/v1` và credential `customer`. Không yêu cầu OpenAI OAuth/đăng nhập Settings → Models → OpenAI; khi lỗi xác thực, kiểm tra mapping endpoint/credential Codex và báo lỗi cụ thể.\n"
        "  8. **Bảng Tên Viết Tắt Ứng Dụng (gõ thẳng đầu câu hoặc thêm `/` đều hiểu ngay)**: `musevideo`/`beatapi` → Muse Video 2 BeatAPI MCP (`skills/beatapi-video-mcp/SKILL.md`); `higgsfield`/`hfvideo` → Higgsfield Video MCP (`skills/higgsfield-video-mcp/SKILL.md`); `mcvideo`/`vdmc`/`nguoidan` → Video Người Dẫn AI (`skills/mc-video/SKILL.md`); `videodohoa`/`vdh`/`dohoa`/`omvideo` → Video Đồ Họa Studio (`skills/openmontage-video/SKILL.md`); `videongan`/`vdn`/`vnai`/`xuongvideo` → Video Ngắn AI (`skills/tao-video-reel/SKILL.md`); `blendervideo`/`vdblender`/`blender` → Blender Video (`skills/blender-video/SKILL.md`); `dangbai`/`dbdk` → Đăng Bài Đa Kênh (`skills/core-social-publishing/SKILL.md`); `zaloqr`/`zalostatus` → Kết Nối Zalo; `fanpage`/`cskh` → Fanpage & CSKH; `tudong`/`lichchay` → Lịch tự động; `codex`/`codeai` → Codex CLI & Chống Tràn Context (`skills/cau-hinh-alt-codex/SKILL.md`); `updateskills`/`khoskill` → Cập nhật Skill GitHub; `taoanh`/`anhai` → Tạo Ảnh AI (`openai/cx/gpt-image-2`); `giongdoc`/`tts` → Giọng Đọc MP3; `bocsub`/`cloneytb` → Bóc phụ đề/Clone video; `taoword`/`ebook`/`gdrive` → Word/Ebook PDF/Google Drive; `ungdung`/`lenhtat` → Bảng tên viết tắt.\n"
        "<!-- emtroly-video-script-approval:end -->\n"
    )
    _write_private(workspace / "AGENTS.md", agents_md)
    return root

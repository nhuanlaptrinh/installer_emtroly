---
name: blender-video
description: Tạo video 3D Broadcast Studio Full HD (1080×1920 dọc 9:16 hoặc 1920×1080 ngang 16:9, 30fps) bằng Blender EEVEE 3D (sàn kính phản chiếu Raytracing, màn hình 3D Monolith, cột dữ liệu 3D chuyển động, camera dolly 3 góc, thẻ kính mờ, giọng Piper Quang Huy, BGM & phụ đề Karaoke) từ chủ đề văn bản hoặc video/ảnh người thật.
---

# Blender 3D Studio Pro (OpenClaw & Telegram)

Kích hoạt khi người dùng đang nhắn trên tài khoản `@Blender_Alt_bot` (`trolyblendervideo` / agent `blender-video-creator`) hoặc gõ `blendervideo`, `vdblender`, `/blendervideo`. Tuyệt đối **không** chuyển yêu cầu sang Video Ngắn AI (`video-creator`), Video Người Dẫn AI (`mc-video`) hay Video Đồ Họa Studio (`openmontage-video`).

## 1. Hai chế độ dựng 3D chuyên nghiệp

1. **Tạo mới hoàn toàn từ chủ đề văn bản (`--prompt "<chủ đề>"`)**:
   - Không bắt người dùng phải gửi video nguồn nếu họ chỉ nhắn chủ đề văn bản!
   - `cli.py` tự động lên kịch bản 3 cảnh 3D Studio, sinh bộ ảnh minh họa AI (`cx/gpt-image-2`), thu giọng đọc **Piper Quang Huy**, dựng sân khấu 3D Blender EEVEE (sàn Obsidian phản chiếu Raytracing, vòng sáng Neon, cột KPI 3D trồi lên, vòng Halo xoay 3D, camera dolly 3 góc), ghép thẻ tiêu đề kính mờ, logo thương hiệu, nhạc nền BGM 4 hợp âm, SFX và phụ đề Karaoke từng từ.
2. **Đưa Video người thật / Ảnh có sẵn lên Sân khấu 3D Monolith (`--input-video` / `--input-image`)**:
   - Nếu người dùng có đính kèm video tự quay hoặc ảnh chân dung/sản phẩm, truyền `--input-video "<duong_dan>"` (hoặc `--input-image "<duong_dan>"`), giữ nguyên 100% độ sáng tự nhiên trên màn hình 3D Emission (`Strength = 1.0`) và lọc ồn giọng thật chuẩn `-16 LUFS`.

## 2. Quy trình chuẩn 2 lượt trên Telegram (Duyệt kịch bản đúng 1 lần)

1. **Lượt 1 — Lên kịch bản 3D nháp (`--draft`) & Xin duyệt đúng 1 lần**:
   ```powershell
   $blDir = "$env:LOCALAPPDATA\EmTroLy\Apps\blender-video\blender_app"
   $planFile = "$env:LOCALAPPDATA\EmTroLy\Apps\blender-video\drafts\plan-<slug>.json"
   python -X utf8 "$blDir\cli.py" --draft --prompt "<yeu_cau>" --duration 12 --aspect-ratio 9:16 --plan-file "$planFile"
   ```
   - Gửi nội dung `formatted_script` cho người dùng xem và mời nhắn **“Duyệt”** (hoặc điểm cần sửa). Dừng Lượt 1 chờ phản hồi.

2. **Lượt 2 — Duyệt 1 lần là kết xuất trọn gói MP4 3D Full HD (`--approved`)**:
   - Khi người dùng xác nhận tự nhiên (*“Duyệt”*, *“OK triển đi em”*...):
   ```powershell
   $blDir = "$env:LOCALAPPDATA\EmTroLy\Apps\blender-video\blender_app"
   $planFile = "$env:LOCALAPPDATA\EmTroLy\Apps\blender-video\drafts\plan-<slug>.json"
   $outbound = "$env:USERPROFILE\openclaw\media\outbound\blender-3d-<slug>.mp4"
   python -X utf8 "$blDir\cli.py" --approved --prompt "<yeu_cau>" --plan-file "$planFile" --aspect-ratio 9:16 --output "$outbound"
   ```
   - Khi gọi `exec`, luôn đặt **`background: false, awaitResults: true, yieldMs: 600000, timeoutSeconds: 1800`** để chờ Blender 3D EEVEE kết xuất đồng bộ 100% (không đặt `background: true`, không gọi `sessions_yield`).
   - Xác nhận file `$outbound` tồn tại, độ phân giải `1080×1920` 30fps có tiếng, gửi qua Telegram bằng công cụ `message` (`channel: "telegram"`, `target` là ID số thực của người nhận), nhận `messageId` rồi kết thúc bằng `NO_REPLY`.

## 3. Lưu ý tạo ảnh AI trên OpenClaw
- Khi gọi trực tiếp công cụ `image_generate` của OpenClaw, model chuẩn là `openai/cx/gpt-image-2` qua endpoint `https://codex.anhlaptrinh.vn/v1` (dùng credential `customer` hiện có, không yêu cầu đăng nhập OpenAI OAuth).

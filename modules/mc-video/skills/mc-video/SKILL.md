---
name: mc-video
description: Tạo video dọc 1080×1920 Full HD ưu tiên số 1 hậu kỳ chuyên nghiệp video tự quay từ Telegram (lọc ồn Studio -16 LUFS, cắt khoảng lặng, thẻ đồ họa kính mờ, nhạc nền Auto-Ducking & phụ đề Karaoke) hoặc người dẫn AI khẩu hình Ditto + giọng Piper Quang Huy qua ứng dụng Video Người Dẫn AI.
---

# Video Người Dẫn AI — Ưu Tiên Hậu Kỳ Video Tự Quay Studio Pro & MC Khẩu Hình (OpenClaw & Telegram)

Dùng skill này khi người dùng yêu cầu tạo video có **người dẫn AI / MC ảo / avatar nói chuyện khẩu hình**, yêu cầu hậu kỳ **video tự quay / clip thô**, yêu cầu đích danh ứng dụng **Video Người Dẫn AI** (tên cũ: *MC Video*), hoặc gõ từ viết tắt **`mcvideo`**, **`vdmc`**, **`mc`**, **`nguoidan`** (có hoặc không có dấu `/`).

- Nếu người dùng muốn tạo video reel đa cảnh ảnh AI B-roll hoặc gõ **`videongan`** / **`vdn`** / **`vnai`**: dùng skill `tao-video-reel` (**Video Ngắn AI**).
- Nếu người dùng muốn tạo video đồ họa chuyển động chuẩn Studio hoặc gõ **`videodohoa`** / **`vdh`** / **`dohoa`**: dùng skill `openmontage-video` (**Video Đồ Họa Studio**).

## 1. Quy tắc ƯU TIÊN SỐ 1 — Video tự quay gửi qua Telegram

- Trước khi lên kịch bản, luôn kiểm tra xem người dùng có đính kèm hoặc vừa gửi video tự quay (`.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv`) trên Telegram không (kiểm tra `{{OPENCLAW_STATE_DIR}}/unified-app-context.json` hoặc chạy `& "$rawDir\.venv\Scripts\python.exe" -X utf8 "$rawDir\generate_video.py" --find-recent-videos`).
- **Nếu người dùng gửi video tự quay vào Telegram**: **BẮT BUỘC ưu tiên số 1 sử dụng video tự quay đó** (truyền `--source-videos "<clip1.mp4>" ...`), **giữ nguyên 100% độ sáng tự nhiên của video thật (tuyệt đối KHÔNG làm tối màu, không phủ scrim đen / vignette tối lên video tự quay)**, giữ người thật & giọng gốc đã lọc ồn Studio EQ (`-16 LUFS`), tự cắt khoảng lặng/từ thừa, xoay góc máy gần/xa mượt mà, chèn **Thẻ Đồ Họa Kính Mờ Broadcast**, **Nhạc nền Ambient Auto-Ducking**, **SFX** & **Phụ đề Karaoke Highlight từng từ** (chỉ thay bằng MC ảo khi khách yêu cầu rõ *"thay bằng MC ảo"* / *"tạo người dẫn ảo mới"*).
- Plugin `phongbanai-video` trên Telegram cũng tự động bắt mọi video/ảnh người dùng gửi: chỉ cần gửi video tự quay rồi nhắn `/mcvideo` (hoặc `/taovideo ...`).

## 2. Quy trình chuẩn của Agent (Bắt buộc Duyệt Kịch Bản Đúng 1 Lần Trước Khi Làm Video)

Mọi video tạo qua Video Người Dẫn AI đều bắt buộc qua 2 lượt rõ ràng:

1. **Lượt 1 — Lên kịch bản / Kế hoạch hậu kỳ nháp (`--draft`) & Xin duyệt đúng 1 lần**:
   ```powershell
   $rawDir = "$env:LOCALAPPDATA\EmTroLy\Apps\mc-video\raw-editor"
   # Nếu có video tự quay từ Telegram, BẮT BUỘC truyền thêm: --source-videos "<clip1.mp4>"
   & "$rawDir\.venv\Scripts\python.exe" -X utf8 "$rawDir\generate_video.py" --draft --brief "<mo_ta_video_20s>" --out-dir "$rawDir\working\precheck-<slug>"
   ```
   - Gửi nội dung `formatted_script` cho người dùng xem và mời nhắn **“Duyệt”** (hoặc góp ý chỉnh sửa). Dừng lượt 1 tại đây để chờ phản hồi.

2. **Lượt 2 — AI Hiểu Ngữ Cảnh Tự Nhiên (Chạy trọn gói Tiền kiểm → Render → Giao MP4, không hỏi lần 2)**:
   - Tự hiểu mọi câu đồng ý tự nhiên (*“A duyệt nhé”*, *“Ổn áp đó làm thôi”*...), và nếu người dùng **vừa dặn chỉnh sửa nhẹ vừa bảo làm luôn trong 1 câu** (*“Sửa câu 2 ngắn lại rồi xuất luôn nhé”*), tự cập nhật nội dung và chạy thẳng `--precheck --approved` → `--render --approved` mà không bắt duyệt lại!
   - Nếu người dùng chuyển chủ đề/ảnh/video từ ứng dụng khác sang, đọc `{{OPENCLAW_STATE_DIR}}/unified-app-context.json` để kế thừa đầy đủ chủ đề và ảnh/video tự quay vừa gửi.
   - Chạy tiền kiểm nội bộ với `--approved`:
     ```powershell
     $rawDir = "$env:LOCALAPPDATA\EmTroLy\Apps\mc-video\raw-editor"
     & "$rawDir\.venv\Scripts\python.exe" -X utf8 "$rawDir\generate_video.py" --precheck --approved --brief "<mo_ta_video_20s>" --storyboard-file "$rawDir\working\precheck-<slug>\storyboard.json" --out-dir "$rawDir\working\precheck-<slug>"
     ```
   - Kiểm tra `warnings` trống, sau đó kết xuất MP4 Full HD `1080×1920` ngay:
     ```powershell
     $rawDir = "$env:LOCALAPPDATA\EmTroLy\Apps\mc-video\raw-editor"
     $outbound = "$env:USERPROFILE\openclaw\media\outbound\mc-video-<slug>.mp4"
     & "$rawDir\.venv\Scripts\python.exe" -X utf8 "$rawDir\generate_video.py" --render --approved --brief "<mo_ta_video_20s>" --storyboard-file "$rawDir\working\precheck-<slug>\storyboard.json" --output-mp4 "$outbound"
     ```

3. **Đảm bảo 100% Khẩu Hình Ditto & Giao file Telegram**:
   - Bộ máy khẩu hình **Ditto** (`ditto-env`, `ditto/inference.py` và 12 file `checkpoints`) đã được cài đặt tự động khi cài ứng dụng Video Người Dẫn AI từ Kho ứng dụng. Nếu chạy trên máy cũ chưa có đủ Ditto, lệnh `--render` sẽ tự động gọi `install_ditto_runtime.py` để cài và kiểm định hoàn chỉnh trước khi dựng (hoặc Agent có thể chạy trực tiếp `& "$rawDir\.venv\Scripts\python.exe" -X utf8 "$rawDir\install_ditto_runtime.py"`). **Tuyệt đối không báo khách tự cài Ditto hay giao MC tĩnh không nhấp môi.**
   - Đảm bảo file `$outbound` tồn tại, kích thước `< 49 MB`, độ phân giải `1080x1920` 30fps có tiếng và khẩu hình đồng bộ rõ ràng.
   - Khi chạy `exec`, luôn đặt **`background: false, awaitResults: true, yieldMs: 600000, timeoutSeconds: 1800`** để chờ lệnh hoàn tất đồng bộ (tuyệt đối không đặt `background: true` và không gọi `sessions_yield`).
   - Gửi file `$outbound` bằng công cụ `message` (truyền tường minh `channel: "telegram"` và `target` là ID số thực của người nhận, tuyệt đối không dùng `target: "current"`), xác nhận có `messageId` rồi kết thúc bằng đúng `NO_REPLY` (không viết thêm text trùng lặp).

---
name: openmontage-video
description: Điều phối hệ thống Video Đồ Họa Studio Pro (Remotion đa phong cách 4-9 cảnh động + B-Roll Pexels HD + Ảnh AI đa cảnh + Giọng đọc Studio khớp từng từ + Nhạc nền & SFX Sidechain Ducking + Biên tập ghép nối nhiều video quay sẵn) qua OpenClaw Telegram và Web Studio.
---

# Video Đồ Họa Studio Pro (OpenMontage & Telegram)

Skill này kết nối Em Trợ Lý với ứng dụng **Video Đồ Họa Studio** (`openmontage-video`) trong Kho ứng dụng để sản xuất video Motion Graphics, Explainer, Promo & Hậu kỳ Video Quay Sẵn Full HD (`1920×1080` ngang `16:9`, `1080×1920` dọc `9:16`, hoặc `1080×1080` vuông `1:1`). Kích hoạt ngay khi người dùng gõ **`videodohoa`**, **`vdh`**, **`dohoa`**, **`omvideo`**, **`openmontage`** (có hoặc không có dấu `/`).

- Nếu người dùng yêu cầu **Video Ngắn AI** (*Xưởng Video AI*) hoặc gõ **`videongan`** / **`vdn`** / **`vnai`**: dùng skill `tao-video-reel`.
- Nếu người dùng yêu cầu **Video Người Dẫn AI** (*MC Video*) hoặc gõ **`mcvideo`** / **`vdmc`** / **`nguoidan`**: dùng skill `mc-video`.

## 1. Hai chế độ sản xuất chuyên nghiệp

### Chế độ A — Tạo Mới Từ Ý Tưởng / Kịch Bản (`StudioProReel`)
- **5 Phong cách Studio**: Giải thích Công nghệ & AI (`tech_explainer`), Điện ảnh B-Roll Vox (`cinematic_broll`), Quảng cáo Khóa học/Sản phẩm (`course_promo`), Số liệu Infographic (`data_infographic`), Bản tin nhanh (`fast_news`).
- **8 Loại cảnh Remotion chuyển động** kèm `@remotion/transitions` (Slide, Wipe, Fade): `hero_cinematic`, `split_showcase`, `workflow_steps`, `metric_chart` (nhảy số live counter + biểu đồ cột động), `terminal_ui` (gõ lệnh trực tiếp), `before_after`, `broll_quote_focus`, `cta_outro` gắn **Brand Kit** (Logo bo góc giữ nguyên tỷ lệ).
- **Ưu tiên lồng ghép Video B-Roll / Ảnh đính kèm của người dùng (Giữ nguyên 100% độ sáng tự nhiên)**: Nếu người dùng gửi kèm video tự quay / cảnh quay (B-Roll không lời thoại như cảnh quán cafe, văn phòng, sản phẩm) hoặc yêu cầu lồng tiếng AI trên video đính kèm, truyền `--clips "<clip1.mp4>"` để hệ thống tự cắt các phân đoạn video thật của người dùng làm nền chuyển động Full HD xuyên suốt các cảnh đồ họa. **BẮT BUỘC giữ nguyên độ sáng tự nhiên của video thật, tuyệt đối không làm tối màu video tự quay (không phủ scrim đen / vignette tối / giảm brightness).**
- **Giọng đọc & Âm thanh Studio**: Mặc định luôn sử dụng **Giọng Piper Quang Huy** (`vi_VN-csa-voice-piper-v3-medium.onnx`, `speaker_id = 2`, căn chỉnh mốc từng chữ qua `faster-whisper`, kèm tùy chọn ElevenLabs / Neural khi người dùng yêu cầu riêng); hòa âm nhạc nền đa nhạc cụ + hiệu ứng âm thanh SFX (`whoosh`, `pop`, `riser_hit`, `tick`) + `sidechaincompress` tự dìm nhạc dưới giọng đọc chuẩn `-14 LUFS`.

### Chế độ B — Biên Tập & Ghép Nối Nhiều Video Quay Sẵn (`StudioFootageReel`)
- Nhận 1 hoặc nhiều video quay sẵn (`.mp4`, `.mov`, `.mkv`, `.webm` — nhiều lần bấm máy điện thoại/camera hoặc 1 video quay mặt + 1 video quay màn hình).
- Tự động lọc tạp âm, bóc băng `faster-whisper` tiếng Việt, **cắt bỏ khoảng nghỉ im lặng (`> 0.4s`)**, **lược bỏ câu nói vấp lặp lại**, ghép mượt với **Punch-In Zoom (`1.0x <-> 1.09x`)**, tự chèn B-Roll xen kẽ (`cutaway`) hoặc chia đôi màn hình (`split_vertical`) / ô góc dưới (`pip`), bắn thẻ đồ họa Callout, phụ đề khớp giọng thật & nhạc nền Auto-Ducking. **Luôn giữ video tự quay sáng rõ tự nhiên như bình thường (tuyệt đối không phủ màn tối / scrim đen lên video thật).**

## 2. Cách gọi nhanh qua Telegram Plugin hoặc Dòng Lệnh

- Tên viết tắt hỗ trợ (gõ thẳng đầu câu hoặc thêm `/`): **`videodohoa`**, **`vdh`**, **`dohoa`**, **`omvideo`**, **`openmontage`**
- Tạo mới: `vdh 24s dọc về 5 cách tự động hóa báo cáo Excel với AI` (hoặc `/videodohoa ...`)
- Ghép video quay sẵn: `vdh Ghép video "D:\Videos\quay1.mp4" "D:\Videos\quay2.mp4" dọc`

## 3. Quy trình chuẩn của Agent (Duyệt Kịch Bản / Bản Dựng Đúng 1 Lần Trước Khi Xuất MP4)

1. **Lượt 1 — Lên kịch bản phân cảnh hoặc phân tích điểm cắt video quay sẵn (`--plan-only`)**:
   ```powershell
   $omDir = "$env:LOCALAPPDATA\EmTroLy\Apps\openmontage-video"
   & "$omDir\.venv\Scripts\python.exe" -X utf8 "$omDir\studio\telegram_studio_render.py" --job-id "om-<slug>" --prompt "<yeu_cau>" --plan-only
   ```
   *(Luôn kiểm tra file ngữ cảnh đúng đường dẫn `$env:USERPROFILE\openclaw\unified-app-context.json` — tuyệt đối KHÔNG tìm ở `$env:LOCALAPPDATA\OpenClaw` — cùng thư mục `$env:USERPROFILE\openclaw\media\inbound`. Nếu người dùng gửi 1 hoặc nhiều video/ảnh đính kèm, BẮT BUỘC truyền đầy đủ danh sách `--clips "<clip1.mp4>" "<clip2.mp4>" ...` theo đúng thứ tự của đợt mới (`consumed != true`), tuyệt đối KHÔNG lấy nhầm clip cũ đã dựng của phiên trước; hỗ trợ tự động cả đường dẫn ổ đĩa thật lẫn URI `media://inbound/...`)*
   - Gửi nội dung `formatted_script` cho người dùng xem và mời nhắn **“Duyệt”**.

2. **Lượt 2 — AI Hiểu Ngữ Cảnh Tự Nhiên (Duyệt 1 lần hoặc Vừa sửa nhẹ vừa chốt xuất luôn)**:
   - Tự hiểu mọi câu chốt tự nhiên (*“A duyệt nhé”*, *“Ổn đó triển thôi”*...). Nếu người dùng vừa góp ý chỉnh nhẹ vừa bảo xuất luôn trong 1 câu (*“Đổi câu 2 ngắn gọn hơn rồi làm luôn cho anh”*), truyền câu yêu cầu đã gộp chỉnh sửa kèm `--approved` để dựng thẳng MP4 luôn mà không bắt duyệt lại lần 2:
   ```powershell
   $omDir = "$env:LOCALAPPDATA\EmTroLy\Apps\openmontage-video"
   $outbound = "$env:USERPROFILE\openclaw\media\outbound\om-<slug>.mp4"
   & "$omDir\.venv\Scripts\python.exe" -X utf8 "$omDir\studio\telegram_studio_render.py" --job-id "om-<slug>" --prompt "<yeu_cau>" --approved --outbound-mp4 "$outbound"
   ```
   *(Nếu Lượt 1 có `--clips` hoặc `--images`, truyền giữ nguyên danh sách `--clips` / `--images` ở Lượt 2; đọc thêm `$env:USERPROFILE\openclaw\unified-app-context.json` nếu người dùng chuyển chủ đề/ảnh từ app khác sang)*

3. **Giao video qua Telegram**:
   - Khi chạy `exec`, luôn đặt **`background: false, awaitResults: true, yieldMs: 600000, timeoutSeconds: 900`**.
   - Xác nhận `review_status == "pass"` và file `$outbound` `< 49 MB`, gửi bằng công cụ `message` (`channel: "telegram"`, `target` là ID số thực của người nhận), nhận `messageId` rồi kết thúc bằng `NO_REPLY`.

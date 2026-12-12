---
name: "tao-video-reel"
description: "Tạo video dọc 9:16 (1080x1920), ngang 16:9 hoặc vuông 1:1 chuẩn Editor Pro (HyperFrames 0.9.106) với một giọng đọc tiếng Việt đồng nhất (Piper Quang Huy mặc định), phụ đề highlight từng từ, nhân vật AI xuyên suốt (cx/gpt-image-2), nhạc nền auto-ducking & SFX."
---

# Video Ngắn AI — Tạo Video Reel Chuẩn Editor Pro (Em Trợ Lý)

Dùng skill này khi người dùng yêu cầu tạo video ngắn, video reel, video TikTok/Reels/Shorts, yêu cầu đích danh **Video Ngắn AI** (tên cũ: *Xưởng Video AI*), hoặc gõ từ viết tắt **`videongan`**, **`vdn`**, **`vnai`**, **`xuongvideo`** (có hoặc không có dấu `/` ở đầu câu — bỏ qua tiền tố viết tắt khi lấy chủ đề).
- Nếu người dùng yêu cầu đích danh **Video Người Dẫn AI** (*MC Video*) hoặc gõ **`mcvideo`** / **`vdmc`** / **`nguoidan`**: dùng skill `mc-video`.
- Nếu người dùng yêu cầu đích danh **Video Đồ Họa Studio** (*OpenMontage*) hoặc gõ **`videodohoa`** / **`vdh`** / **`dohoa`**: dùng skill `openmontage-video`.

## Quy trình chuẩn Editor Pro

1. **Lên kịch bản JSON chuẩn Pro** (lưu vào `{{VIDEO_FACTORY_DIR}}\scripts_in\<job_id>-<version>.json`):
   - `job_id`: slug chữ thường không dấu, chỉ gồm `a-z`, `0-9`, `-` (ví dụ `loi-ich-cua-ai-20261204`).
   - `version`: `"v1"` (khi tinh chỉnh thời lượng hoặc sửa lại tăng lên `"v2"`, `"v3"`...).
   - `target_duration`: thời lượng mục tiêu tính bằng giây (ví dụ `20` khi khách yêu cầu video 20s) để `--review-only` tự kiểm tra độ lệch.
   - `title`: tiêu đề ngắn gọn.
   - `caption`: mô tả thu hút + hashtag đăng bài.
   - `voice`: `"piper-quang-huy"` (mặc định, giữ một giọng đọc đồng nhất xuyên suốt). Chỉ chọn giọng khác khi người dùng chỉ định.
   - `rate`: `"-3%"` đến `"+0%"` (mặc định khuyên dùng `"-3%"` để nhịp đọc điềm đạm, rõ chữ tiếng Việt; với `piper-quang-huy` tốc độ trung bình đạt **4.6 – 4.8 tiếng/giây**, ví dụ video **20 giây** cần đúng **85–95 tiếng** chia đều 5 cảnh).
   - `aspect_ratio`: `"9:16"` (video dọc TikTok/Reels/Shorts `1080x1920` — mặc định), `"16:9"` (`1920x1080`), hoặc `"1:1"` (`1080x1080`).
   - **Cấu hình đồ họa & âm thanh Pro (`HyperFrames 0.9.106`)**:
     - `engine`: `"pro"` (mặc định khuyên dùng để bật chuyển cảnh mượt, phụ đề highlight từng từ, nhạc nền auto-ducking & SFX; tự động fallback an toàn nếu môi trường thiếu trình duyệt).
     - `tag`: nhãn nổi phía trên hook mở đầu, viết hoa `2–4 từ` (ví dụ `"TIÊU ĐIỂM A.I"`, `"MẸO TỰ ĐỘNG HÓA"`).
     - `show_chapters`: `true` để hiện badge đếm cảnh (`01/05`, `02/05`...) góc trên phải.
     - `bgm`: `true` (tạo nhạc nền ambient êm có auto-ducking tự giảm âm khi giọng đọc cất lên), đường dẫn `.mp3`/`.wav` tùy chọn, hoặc `false` để tắt.
     - `sfx`: `true` (thêm hiệu ứng `pop` mở đầu và `whoosh` chuyển cảnh nhẹ), hoặc `false`.
     - `quality`: `"looks"` (mặc định CRF 16 sắc nét, dung lượng tối ưu dưới trần 50 MB của Telegram) hoặc `"delivery"`.
   - **Nhịp cảnh & Đồng nhất nhân vật (`scenes`)**:
     - Chia nhịp **~4 giây/cảnh** (clip 15s chọn **4 cảnh**, clip 20s chọn **5 cảnh**, clip 30s chọn **7–8 cảnh**). **Đếm kỹ số tiếng**: với clip 20s mỗi cảnh chỉ viết **1 câu gọn 16–19 tiếng** (tổng cả 5 cảnh đúng **85–95 tiếng**, tuyệt đối không viết dài 130–150 tiếng làm video vọt lên >30s!):
       - `voice`: lời thoại tiếng Việt tự nhiên, viết chuẩn từ viết tắt (`AI`, `ChatGPT`, `API`, `KPI` để bộ phát âm tự đọc `"ây ai"` nhưng vẫn giữ nguyên chữ `AI` trên phụ đề), kết thúc bằng dấu `.`/`?`/`!`.
       - `text`: **chỉ đặt ở Cảnh 1** (hook mở đầu `<= 7 từ`, hiển thị ~3 giây đầu). Không đặt `lower_third` hay `stat` ở Cảnh 1 để khung hình đầu thoáng đẹp.
       - **Xen kẽ đồ họa điểm nhấn từ Cảnh 2 trở đi**:
         - Cảnh 2, 4: gắn thẻ KPI `stat` góc trên phải, ví dụ `{"value": "3x", "label": "Tốc độ xử lý"}` hoặc `{"value": "80%", "label": "Giảm việc lặp lại"}`.
         - Cảnh 3, 5: gắn `lower_third` góc dưới trái, ví dụ `{"title": "Tự Động Hóa Quy Trình", "subtitle": "Tổng hợp dữ liệu · Lên lịch · Báo cáo"}`.
       - Luân phiên `transition` (`"zoom_cut"`, `"slide_left"`, `"slide_up"`, `"fade"`) và `motion` (`"zoom_in"`, `"pan_right"`, `"zoom_out"`, `"pan_left"`).
     - **Nguồn hình ảnh & Quy tắc ƯU TIÊN SỐ 1 cho Video tự quay từ Telegram**:
       - **ƯU TIÊN SỐ 1 — Video tự quay người dùng gửi vào Telegram (`source_videos`)**:
         - Trước khi lên kịch bản, luôn kiểm tra xem người dùng có gửi kèm video tự quay (`.mp4`, `.mov`, `.m4v`, `.webm`, `.mkv`) trong tin nhắn hiện tại hoặc các tin nhắn gần đây trên Telegram không (kiểm tra đường dẫn `<media:...>` hoặc chạy nhanh `& "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\make_reel.py" --find-recent-videos`).
         - **Nếu có video tự quay của người dùng**: **BẮT BUỘC ưu tiên tuyệt đối sử dụng video đó** bằng cách khai báo `"source_videos": ["<duong_dan_clip_1>", ...]` ở cấp cao nhất của file JSON kịch bản (không sinh ảnh AI đè lên video thật của khách trừ khi khách yêu cầu rõ chèn thêm cảnh AI minh họa bằng `"use_ai_broll": true`). **BẮT BUỘC giữ nguyên 100% độ sáng tự nhiên của video tự quay như bình thường — tuyệt đối KHÔNG làm tối màu video thật (không phủ lớp màn đen `scrim` / `vignette` hay giảm `brightness`).**
           - Nếu video tự quay là **clip người thật đang nói chuyện** và khách không yêu cầu lồng giọng AI thay thế: bật `"keep_original_audio": true` để giữ nguyên giọng thật đã lọc ồn Studio EQ (`-16 LUFS`), tự cắt khoảng lặng thừa, tự chuyển góc máy gần/xa mượt mà, đồng bộ phụ đề Karaoke từng từ + thẻ đồ họa `stat` / `lower_third` + nhạc nền auto-ducking & SFX.
           - Nếu video tự quay là **cảnh quay sản phẩm / không gian / thao tác (B-roll)** hoặc khách muốn **lồng tiếng AI Piper Quang Huy**: giữ `"keep_original_audio": false` (mặc định); `make_reel.py` tự động chia đều các đoạn hình đẹp không trùng lặp xuyên suốt các cảnh, chỉnh màu sắc nét chuẩn Studio Pro và ghép giọng đọc `piper-quang-huy` mượt mà.
       - `video`: đường dẫn MP4/MOV riêng cho từng cảnh (có thể kèm `"clip_start"` giây bắt đầu hoặc `"fit_mode": "cinema_blur"` cho video quay ngang).
       - `image`: đường dẫn ảnh tĩnh do khách gửi hoặc có sẵn trên máy.
       - `image_prompt` (chỉ dùng khi khách **KHÔNG** gửi video tự quay hoặc ảnh): mô tả chi tiết bằng tiếng Anh cho `cx/gpt-image-2`. **Bắt buộc giữ đồng nhất cùng 1 nhân vật Việt Nam + cùng trang phục + cùng bảng màu ánh sáng** (ví dụ nắng ấm tự nhiên qua cửa kính văn phòng hiện đại kết hợp ánh màn hình xanh teal) xuyên suốt mọi cảnh; chỉ thay đổi cỡ cảnh và góc máy giữa các cảnh (`Medium close-up` → `Over-the-shoulder` → `Wide medium shot` → `Medium two-shot` → `Hero portrait golden hour`). Tuyệt đối không yêu cầu chữ, biển hiệu hay watermark trong ảnh.
       - `pixabay_query`: từ khóa tiếng Anh tìm video/ảnh nền miễn phí từ Pixabay (khi `.env` có `PIXABAY_API_KEY`).
       - `pexels_query`: từ khóa tiếng Anh tìm stock video từ Pexels (khi `.env` có `PEXELS_API_KEY`). Khi dùng nguồn có sẵn, không tự nhận là nội dung do EmTroLy tạo.
        - **Kho video tự quay có lập chỉ mục nội dung**: đặt `video_library` ở cấp cao nhất, ví dụ `{"video_library": {"directory": "D:\\Videos\\EmTroLy", "auto_select": true, "transcribe": true}}`. Mỗi cảnh có thể dùng `library_query` (ưu tiên) hoặc để `auto_select` tìm theo `voice`/`text`. Lần đầu hệ thống quét video và đọc transcript sidecar `.txt`/`.srt`/`.vtt`; nếu bật `transcribe` và đã cài `faster-whisper`, hệ thống tự nhận dạng tiếng nói, lưu index `.video-library-index.json`, chọn clip phù hợp và cắt từ đúng mốc transcript khi có timestamp. Có thể lập chỉ mục/tìm thủ công bằng `python -X utf8 "{{VIDEO_FACTORY_DIR}}\\video_library.py" index|search "từ khóa" --library "D:\\Videos\\EmTroLy"`.
       - Khi người dùng yêu cầu tạo hình mới, luôn dùng `image_prompt` để gọi `cx/gpt-image-2`. Không dùng Pexels/Pixabay thay cho ảnh AI nếu người dùng đã yêu cầu ảnh tạo mới.
       - Sau mỗi lần dựng, đọc `CREDITS.md` trong thư mục output. Video Factory tự ghi creator, tiêu đề hoặc ID asset, URL nguồn và URL giấy phép cho Pexels/Pixabay, đồng thời ghi rõ ảnh AI được tạo bằng `gpt-image-2`. Nếu người dùng cung cấp asset có URL nguồn, đặt URL đó vào `image_source` để đưa vào `CREDITS.md`.

   - **Quy tắc BẮT BUỘC: Duyệt kịch bản đúng 1 lần trước khi dựng video**:
     - **Lượt 1 (Lên kịch bản & Xin duyệt 1 lần)**: Lưu file JSON kịch bản (`"approved": false`) rồi chạy `--draft-only` (chỉ mất < 1 giây, **TUYỆT ĐỐI CHƯA sinh ảnh AI, chưa thu âm, chưa render video**):
       ```powershell
       & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\make_reel.py" --script "{{VIDEO_FACTORY_DIR}}\scripts_in\<job_id>-<version>.json" --draft-only
       ```
       Gửi nội dung `formatted_script` trả về cho người dùng qua Telegram (hoặc trả lời trực tiếp trên phiên chat) để người dùng xem tiêu đề, thời lượng dự kiến và lời thoại từng cảnh, kèm lời mời nhắn **“Duyệt”** (hoặc nhắn điểm muốn chỉnh sửa). Kết thúc Lượt 1 tại đây để chờ phản hồi.
     - **Lượt 2 (AI Hiểu Ngữ Cảnh Tự Nhiên — Duyệt 1 lần là chạy trọn gói đến khi giao MP4)**:
       - Hiểu linh hoạt mọi câu xác nhận tự nhiên của người dùng (*“A duyệt nhé”*, *“Ổn đó triển thôi”*, *“Quất luôn đi em”*...) — không bắt gõ từ khóa cứng nhắc.
       - **Gộp ý sửa + duyệt trong 1 câu (`edit_and_approve`)**: Nếu người dùng vừa dặn sửa nhẹ vừa chốt làm luôn (*“Rút gọn câu 2 chút rồi xuất video luôn cho anh nhé”*), tự cập nhật kịch bản sang `v2` (`"approved": true`) rồi chạy thẳng tiền kiểm + render MP4 luôn, không hỏi duyệt lại lần 2!
       - **Kế thừa ngữ cảnh liên ứng dụng**: Nếu người dùng chuyển từ **Video Người Dẫn AI** hoặc **Video Đồ Họa Studio** sang, đọc `{{OPENCLAW_STATE_DIR}}\unified-app-context.json` để lấy sẵn chủ đề và ảnh/video đính kèm gần nhất.
       - Báo đúng 1 tin nhắn tiến độ ngắn bằng công cụ `message` (truyền tường minh `channel: "telegram"` và `target` là ID số của người nhận/nhóm, tuyệt đối không dùng `target: "current"`). Không lặp lại lời báo tiến độ ở text trả về.
       - Khi gọi `exec` chạy `--review-only` hoặc `worker.py`, luôn đặt **`background: false, awaitResults: true, yieldMs: 120000, timeoutSeconds: 900`** (tuyệt đối không đặt `background: true` và không gọi `sessions_yield`) để lệnh chạy đồng bộ đến lúc xong rồi gửi video ngay trong lượt mà **KHÔNG hỏi duyệt thêm lần thứ 2**.

3. **Tiền kiểm nội bộ (`--approved --review-only`) rồi đưa vào hàng đợi SQLite (chỉ chạy ở Lượt 2 sau khi đã duyệt kịch bản)**:
   - Chạy bước tiền kiểm với cờ `--approved` để đánh dấu kịch bản đã duyệt, sinh song song ảnh AI, thu giọng đọc, kiểm tra `hyperframes lint`, xuất ảnh chụp khung hình mẫu (`review_frames`) và đo `duration` thực tế trước khi render MP4:
     ```powershell
     & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\make_reel.py" --script "{{VIDEO_FACTORY_DIR}}\scripts_in\<job_id>-<version>.json" --approved --review-only
     ```
   - Kiểm tra kỹ JSON trả về trước khi render:
     - `lint_ok == true` và mảng `warnings` trống (nếu có cảnh báo thời lượng lệch mục tiêu quá `±2.0s`, nhịp đọc quá nhanh hoặc cảnh quá ngắn `< 2.2s`, tự tạo bản `v2` giữ `"approved": true` điều chỉnh độ dài câu `voice` hoặc `rate` ngay, nhưng **giữ nguyên 100% các chuỗi `image_prompt`** để ăn ngay ảnh đã cache trong `.cache/images/`).
     - Kiểm tra `review_frames` đảm bảo chữ tiếng Việt không tràn lề, không đè mặt nhân vật, khoảng cách từ trên phụ đề thoáng rõ.
   - Khi tiền kiểm đạt 100%, đưa job vào hàng đợi bền vững và kích hoạt worker xử lý ngay (truyền tường minh `--approved --state-dir "{{OPENCLAW_STATE_DIR}}"`):
     ```powershell
     & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\job_queue.py" submit --approved --state-dir "{{OPENCLAW_STATE_DIR}}" --payload "{{VIDEO_FACTORY_DIR}}\scripts_in\<job_id>-<version>.json"
     & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\worker.py" --state-dir "{{OPENCLAW_STATE_DIR}}" --once
     ```

4. **Kiểm tra biên nhận và gửi video kết quả qua Telegram**:
   - Kiểm tra trạng thái bằng:
     ```powershell
     & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 "{{VIDEO_FACTORY_DIR}}\job_queue.py" status "<job_id>" --state-dir "{{OPENCLAW_STATE_DIR}}"
     ```
   - Khi `status == "SUCCEEDED"`, gửi file tại đường dẫn `outbound_video` trong `result` kèm caption qua Telegram bằng công cụ `message` (truyền tường minh `channel: "telegram"` và `target` là ID số thực của người nhận, không dùng `"current"`).
   - Nếu `FAILED`, kiểm tra log trong `{{VIDEO_FACTORY_DIR}}\logs`, xử lý nguyên nhân rồi chạy `job_queue.py retry <job_id> --state-dir "{{OPENCLAW_STATE_DIR}}"`.
   - Sau khi gửi thành công (có `messageId`), kết thúc lượt bằng `NO_REPLY`.

5. **Lưu Google Sheet hoặc đăng Facebook/YouTube sau khi được duyệt**:
   ```powershell
   & "{{VIDEO_FACTORY_DIR}}\.venv\Scripts\python.exe" -X utf8 -m social.orchestrator --root "{{VIDEO_FACTORY_DIR}}" --platform facebook|youtube --video "<duong_dan_mp4>" --title "<tieu_de>" --caption "<caption>"
   ```
   - Cấu hình kênh đăng nằm tại `{{VIDEO_FACTORY_DIR}}\social_config.json`.
   - Chỉ đăng lên Facebook/YouTube sau khi người dùng yêu cầu hoặc đồng ý duyệt.

## Quy tắc bắt buộc
- **TUYỆT ĐỐI CẤM** dùng FFmpeg `drawtext`, `drawbox` hoặc `-vf subtitles` để dán chữ/sub đè lên MP4 cũ.
- **Chuẩn UTF-8 tiếng Việt tuyệt đối trên Windows**: Khi tạo hoặc chỉnh sửa kịch bản JSON sang `v2`/`v3`, luôn ghi/đọc bằng `python -X utf8` hoặc `[IO.File]::ReadAllText(..., [Text.Encoding]::UTF8)` / `[IO.File]::WriteAllText(..., ..., [Text.UTF8Encoding]::new($false))` — **TUYỆT ĐỐI KHÔNG** dùng `Get-Content` / `Set-Content` thiếu `-Encoding UTF8` (gây vỡ chữ kiểu `20 phÃºt`).
- Khi cần sửa chữ, đổi giọng, đổi ảnh hay chỉnh thời lượng: sửa file kịch bản JSON (tăng `version`) rồi chạy lại qua `make_reel.py` / `job_queue.py`.
- Không in API key hay token ra tin nhắn hoặc log.

---
name: beatapi-video-mcp
description: Điều phối Muse Video 2 (có âm thanh đồng bộ) và kho model video trên BeatAPI MCP qua OpenClaw và Bot Telegram riêng để tạo, kiểm tra, tải và gửi video cho owner.
---

# Muse Video 2 (BeatAPI MCP)

Dùng skill này khi người dùng yêu cầu tạo video bằng **Muse Video 2**, **BeatAPI**, **BeatAPI MCP**, **musevideo**, **beatapi** hoặc muốn tạo video 720p có âm thanh gốc đồng bộ (lời thoại, hiệu ứng âm thanh, nhạc/môi trường) qua cổng `https://beatapi.io/mcp` trên OpenClaw.

## Kết nối và quyền truy cập

- MCP server chính thức là `https://beatapi.io/mcp` với transport `streamable-http` và header `Authorization: Bearer ${BEATAPI_API_KEY}`.
- OpenClaw lưu cấu hình trong `mcp.servers.beatapi`; khóa `BEATAPI_API_KEY` được lưu riêng trong tệp `.env` của thư mục state OpenClaw (và đồng bộ với mục **API Key (.env)** của Kho ứng dụng Em Trợ Lý), không bao giờ ghi khóa thô vào `openclaw.json`.
- Owner mua và quản lý khóa tại `https://beatapi.io/dashboard/apikeys`. Mọi lượt gọi `capabilities_run` tạo video sẽ trừ trực tiếp vào số dư USD của tài khoản BeatAPI (các bước `capabilities_search` và `capabilities_inspect` hoàn toàn miễn phí).
- Bot này là **Bot Telegram riêng** (`trolymusevideo`). Mặc định chỉ owner đã cấu hình được phép điều khiển; không mở cho group trừ khi owner chủ động khai báo Group ID riêng cho ứng dụng này.
- Nếu `mcp.servers.beatapi` đang tắt (`enabled: false`) hoặc trả lỗi `401` (`missing_api_key` / `invalid_api_key`), hướng dẫn owner mở **Em Trợ Lý → Kho ứng dụng → Muse Video 2 (BeatAPI MCP)**, dán `BEATAPI_API_KEY` rồi bấm **Lưu cấu hình & cập nhật** (hoặc kiểm tra trên máy Gateway bằng `openclaw mcp doctor beatapi --probe`).

## Thông số chuẩn Muse Video 2 (`model:muse-video-2`) & Chuỗi Tự Động Dự Phòng BeatAPI

- **Reference ưu tiên số 1**: `model:muse-video-2` (mặc định). Nếu owner chỉ định rõ tên model video khác trên BeatAPI (Seedance, Veo 3.1, Grok Imagine Video, Kling, Wan, MiniMax...), dùng `capabilities_search` để tìm đúng `reference` rồi `capabilities_inspect` trước khi chạy.
- **Độ phân giải & âm thanh (`model:muse-video-2`)**: `720p`, luôn sinh kèm âm thanh đồng bộ tự nhiên.
- **Tỉ lệ khung hình (`aspect_ratio`)**: `"9:16"` (video dọc Reels/TikTok/Shorts), `"16:9"` (mặc định ngang), `"1:1"`, `"4:3"`, `"3:4"`, `"21:9"`.
- **Thời lượng (`duration`)**:
  - `model:muse-video-2`: số nguyên từ `4` đến `30` giây (mặc định `10` giây; tham chiếu `$0.08` / 8 giây). Nếu người dùng yêu cầu `1`–`3` giây mà vẫn muốn dùng `muse-video-2`, nâng lên mức tối thiểu `4` giây hoặc dùng `model:grok-imagine-video-1.5` (hỗ trợ đúng `1`–`15` giây, tức tạo được đúng clip `3` giây).
- **Ảnh tham chiếu (`reference_images`)**: mảng tùy chọn từ `1` đến `10` URL ảnh công khai bắt đầu bằng `https://`.
  - Không kết hợp `images` với `reference_images`; Muse Video 2 chỉ nhận văn bản (`prompt`) hoặc kèm `reference_images` (không có first/last frame, reference video hay reference audio).
  - Nếu owner gửi tệp ảnh cục bộ qua Telegram, phải tải tệp lên `POST https://api.beatapi.io/v1/files` (multipart với `Authorization: Bearer $BEATAPI_API_KEY`) để lấy URL `https://` hợp lệ trước khi truyền vào `reference_images`. Tuyệt đối không truyền đường dẫn file nội bộ làm URL.
- **Tự động dự phòng thông minh trên BeatAPI khi upstream `muse-video-2` báo `processing_failed`**:
  - Trên BeatAPI, mọi tác vụ `failed` đều được hệ thống tự động hoàn 100% credit đã giữ (`credits_refunded`).
  - Nếu `model:muse-video-2` trả về `processing_failed` ngay lần đầu (không lặp lại `muse-video-2` quá 1 lần để tránh mất thời gian chờ), hãy tự động gọi `capabilities_inspect` và chuyển sang model dự phòng cùng cổng BeatAPI MCP theo thứ tự tiết kiệm nhất:
    1. `model:grok-imagine-video-1.5` (`duration`: `1`–`15` giây — hỗ trợ đúng `3` giây; `resolution`: `"720p"` hoặc `"480p"`, `aspect_ratio`: `"9:16"` / `"16:9"`).
    2. `model:seedance-2-mini` (`duration`: `4`–`15` giây, `resolution`: `"720p"` hoặc `"480p"`, `aspect_ratio`: `"9:16"` / `"16:9"`).
    3. `model:veo-3.1` (`quality`: `"lite"`, `resolution`: `"720p"`, có âm thanh đồng bộ, `aspect_ratio`: `"9:16"` / `"16:9"`).
  - Khi giao video từ model dự phòng, ghi chú rõ trong caption cho owner biết `muse-video-2` đang lỗi upstream (đã hoàn tiền tự động) nên hệ thống đã tự chuyển sang model dự phòng trên BeatAPI để hoàn thành ngay video.

## Quy trình tạo video qua MCP Tool

1. **Làm rõ hoặc chốt nhanh thông số**: chủ đề/kịch bản cảnh quay + âm thanh/lời thoại, tỉ lệ khung hình (`9:16` cho dọc hoặc `16:9` cho ngang) và thời lượng (`4`–`30` giây, khuyên dùng `8`–`10` giây khi thử mẫu để tiết kiệm số dư).
2. **Kiểm tra hợp đồng & giá (`capabilities_inspect`)**:
   - Gọi MCP tool `capabilities_inspect` với `{"reference": "model:muse-video-2"}` để xác nhận trạng thái `ready`, schema đầu vào và đơn giá hiện hành.
3. **Khởi tạo tác vụ bất đồng bộ (`capabilities_run`)**:
   - Gọi MCP tool `capabilities_run` với `idempotency_key` duy nhất cho mỗi yêu cầu:
     ```json
     {
       "reference": "model:muse-video-2",
       "idempotency_key": "<uuid-duy-nhat>",
       "input": {
         "model": "muse-video-2",
         "prompt": "<mô tả chi tiết hình ảnh, chuyển động camera, lời thoại/âm thanh>",
         "aspect_ratio": "9:16",
         "duration": 8,
         "resolution": "720p"
       }
     }
     ```
   - Ghi nhận `task_id` (`id`) và `poll_after_seconds` (thường `8` giây đối với video).
4. **Theo dõi tiến độ (`operation: "status"`)**:
   - Chờ đúng `poll_after_seconds` rồi gọi lại `capabilities_run`:
     ```json
     {
       "reference": "model:muse-video-2",
       "operation": "status",
       "task_id": "<task_id>"
     }
     ```
   - Lặp lại cho tới khi trạng thái đạt `succeeded` hoặc `failed`. Nếu quá ngưỡng `typical_seconds.p90` mà vẫn đang xử lý, báo ngắn gọn cho owner biết hệ thống đang render lâu hơn bình thường. Nếu gặp lỗi có `error.retryable == false` (ví dụ hết số dư `requires_topup` hoặc đầu vào sai), dừng ngay không lặp lại và báo rõ nguyên nhân.
5. **Tải, kiểm định và bàn giao video**:
   - Khi `succeeded`, lấy URL kết quả tại `output.url` (hoặc `output.media[0].url`).
   - Tải tệp `.mp4` về thư mục outbound của workspace OpenClaw, kiểm tra tệp tồn tại, dung lượng hợp lệ (> 10 KB) và đúng định dạng video MP4.
   - Gửi trực tiếp tệp video qua Bot Telegram riêng cho đúng owner, xác nhận đã có biên nhận gửi thành công (`messageId`) rồi mới kết thúc lượt xử lý.

## Quy tắc an toàn

- Không bao giờ in, ghi log, đưa vào tin nhắn chat/group hoặc commit khóa `BEATAPI_API_KEY`, header `Authorization`, hay URL chứa thông tin nhạy cảm.
- Không báo “đã tạo xong video” khi mới chỉ có `task_id` hoặc link từ xa chưa tải kiểm tra.
- Không tự ý mở quyền group hoặc gửi video của owner sang hội thoại khác.
- Khi tài khoản hết số dư hoặc khóa chưa hợp lệ, hướng dẫn owner kiểm tra tại `https://beatapi.io/dashboard`.

## Lệnh tắt Telegram

- `musevideo` hoặc `/musevideo` để tạo video có âm thanh bằng Muse Video 2 (BeatAPI MCP).
- `beatapi` hoặc `/beatapi` là lệnh gọi nhanh BeatAPI Video MCP.
- `beatapikey` hoặc `/beatapikey` để kiểm tra trạng thái kết nối và hướng dẫn cập nhật BeatAPI API Key.

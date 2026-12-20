---
name: beatapi-video-mcp
description: Tạo, theo dõi, lưu Sheet và đăng video bằng Muse Video AI (Muse Video 2 / BeatAPI). Chỉ dùng model muse-video-2, không chuyển sang pipeline dựng video cũ.
---

# Muse Video AI

Dùng skill này khi người dùng yêu cầu tạo video, theo dõi video, lưu video chờ duyệt hoặc đăng video bằng **Muse Video AI**, **Muse Video 2**, **musevideo**, **beatapi**.

Máy khác phải cài cùng code Muse, cấu hình bot, Google Sheet và biến `BEATAPI_API_KEY` riêng. Không sao chép khóa từ máy khác.

## 1. Tạo video

- Chỉ dùng Muse Video 2 qua BeatAPI: `https://api.beatapi.io`, `POST /v1/videos/tasks`.
- Model `muse-video-2`, tỷ lệ `9:16`, độ phân giải `720p`.
- Mặc định `15` giây. Người dùng chỉ định ngắn hoặc dài hơn thì dùng đúng số giây đó, trong khoảng Muse nhận `4`–`30` giây. Ngoài khoảng này thì báo `BLOCKED`, không tự đổi.
- Chỉ dùng chế độ tự khớp độ dài lời đọc khi người dùng yêu cầu rõ.
- Khóa API chỉ đọc từ biến bảo mật `BEATAPI_API_KEY`. Không ghi khóa vào code, log hoặc chat.
- Không dùng pipeline dựng video cũ, không tách riêng ảnh và giọng đọc.
- Nếu Muse không khả dụng thì báo `BLOCKED`, không tự đổi công cụ, không chuyển sang model BeatAPI khác.
- Tạo video bằng helper, không tự đổi model hay endpoint:
  `python skills/beatapi-video-mcp/scripts/muse_video_client.py create --prompt "..." --duration 15`
- Ảnh cục bộ phải upload `POST https://api.beatapi.io/v1/files` để lấy URL `https://` trước khi đưa vào `reference_images`.
- Lưu `data.id` ngay khi tạo task thành công. Từ lúc đó chỉ tiếp tục đúng mã task đó.
- Khi thử lại đúng request tạo, dùng lại cùng `--idempotency-key`. Không tạo task mới vì lỗi mạng.

Theo dõi bằng `python skills/beatapi-video-mcp/scripts/muse_video_client.py status --task-id TASK_ID` (`GET https://api.beatapi.io/v1/tasks/{task_id}`). Khi `succeeded`, tải MP4 bằng `download --url URL --dest FILE`, kiểm tra tệp hợp lệ rồi mới giao.

## 2. Hình ảnh mặc định

- Quay như phim quảng bá bất động sản cao cấp.
- Có người Việt trưởng thành trông tự nhiên và có nhà, căn hộ hoặc chung cư rõ.
- Ít nhất một cảnh thấy cả người và khối nhà.
- Sảnh hoặc hành lang sáng, ánh sáng ban ngày mềm, màu ấm, máy quay chậm.
- MC là tùy chọn. Không có MC thì vẫn phải có người và nhà.
- Không chữ, logo, phụ đề hoặc hiệu ứng mạnh trên hình.
- Cảnh AI chỉ là minh họa, không mô tả như hiện trạng, tiến độ hoặc bàn giao thật.
- Yêu cầu riêng của người dùng được ưu tiên hơn mặc định.
- Giữ nguyên lời thoại, dữ kiện và caption đã duyệt.

## 3. Theo dõi

- Bắt đầu theo dõi ngay khi có yêu cầu tạo video.
- Kiểm tra sau 10 phút và mỗi 10 phút tiếp theo.
- Nếu Muse xác nhận lỗi dựng có thể thử lại thì tối đa 3 lần tạo lại. Tổng cộng tối đa 4 lượt.
- Giữ nguyên nội dung và thông số khi thử lại.
- Không tạo video mới vì lỗi mạng, lỗi Telegram, lỗi tải file, lỗi Sheet hoặc chờ quá hạn.
- Task đã có mã thì chỉ tiếp tục đúng mã đó.
- Lịch chưa có mã quá 20 phút, hoặc trùng job đã có mã, phải tự đóng và không nhắc lại.
- Lịch không được tự duyệt chi phí hoặc tự đăng bài.

## 4. Google Sheet

- Ngay khi có MP4 hợp lệ, ghi vào Google Sheet `Phòng Ban AI - Duyệt Video`, tab `aid_video`.
- Facebook và YouTube mặc định là `PA`.
- Ghi Sheet không phải lệnh đăng.
- Lưu tên file, mã task, SHA-256, thời lượng, dung lượng, tiêu đề, caption và mã nội dung.
- Bản sửa chưa đăng dùng lại đúng mã nội dung và đúng dòng.
- Chỉ báo đã lưu khi đọc lại Sheet khớp và có số dòng.

## 5. Đăng

- Trong group, lệnh đăng rõ không cần Reply. Hệ thống lấy bản xem trước mới nhất của đúng group.
- Chat riêng vẫn phải Reply đúng tệp MP4.
- Các câu như “đăng luôn video”, “đăng video”, “đăng lên”, “đăng lại đi e”, “đăng đi e” và “đăng luôn đi video e nha” đăng cả Facebook và YouTube.
- Chỉ đăng một kênh khi câu lệnh nêu rõ Facebook hoặc YouTube.
- Chữ “đăng” đứng một mình, câu hỏi, câu phủ định, ví dụ, mô phỏng hoặc hẹn giờ không phải lệnh đăng.
- Không đăng từ chat riêng chỉ vì có ảnh chụp group.
- Không chọn video theo tiêu đề, số dòng, job hoặc trạng thái Sheet.
- Chỉ báo đăng thành công khi có URL thật của từng kênh.
- Nếu kết quả chưa xác định thì dừng và đối soát, không đăng lại.
- Không sửa, xóa hoặc gỡ bài đã đăng.

Phân loại lệnh đăng bằng:
`python skills/beatapi-video-mcp/scripts/muse_video_policy.py classify --text "..." --chat-type group`
Đăng thật đi qua ứng dụng Đăng Bài Đa Kênh khi đã có lệnh đăng hợp lệ. Không tự đăng chỉ vì đã ghi Sheet.

## 6. Khi đổi code

- Sửa code.
- Chạy unit test ngoại tuyến.
- Restart Gateway để mọi phiên đang mở đọc bản mới.
- Kiểm tra lại group.

## Kết nối

- Khóa lấy tại `https://beatapi.io/dashboard/apikeys`, lưu trong `.env` state OpenClaw và mục API Key của Kho ứng dụng.
- Nếu thiếu khóa hoặc Muse lỗi kết nối, hướng dẫn owner mở **Em Trợ Lý → Kho ứng dụng → Muse Video AI**, dán `BEATAPI_API_KEY`, rồi báo `BLOCKED` cho yêu cầu tạo video hiện tại.
- Bot Telegram riêng: `trolymusevideo`. Mặc định chỉ owner đã cấu hình.

## Lệnh tắt

- `musevideo` hoặc `/musevideo`
- `beatapi` hoặc `/beatapi`
- `videongan` / `vdn` cũng mở Muse Video AI

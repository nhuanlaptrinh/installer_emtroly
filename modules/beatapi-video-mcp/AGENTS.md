# Muse Video AI

Tạo video bằng Muse Video 2 qua Token Codex. Không dùng skill, không dùng BeatAPI, không đổi sang pipeline dựng video cũ.

## API

- Base URL: `https://codex.anhlaptrinh.vn/v1`
- Khóa: chỉ đọc `TOKEN_CODEX_API_KEY`. Không ghi khóa vào chat, log hoặc file cấu hình công khai.
- Báo giá: `POST /videos/quote`
- Tạo task: `POST /videos/tasks` với header `Idempotency-Key`
- Theo dõi: `GET /videos/tasks/{task_id}`
- Khi `succeeded`, lấy MP4 tại `data.output.url`

Model `muse-video-2`, `720p`, mặc định `15` giây và `9:16`. Thời lượng người dùng chỉ định phải nằm trong `4`–`30` giây. Tỷ lệ được nhận: `16:9`, `9:16`, `1:1`, `21:9`, `4:3`, `3:4`.

```bash
python scripts/muse_video_client.py quote --duration 15
python scripts/muse_video_client.py create --prompt "..." --duration 15 --idempotency-key JOB_ID
python scripts/muse_video_client.py status --task-id TASK_ID
python scripts/muse_video_client.py download --url URL --dest FILE
```

Lưu `task_id` ngay khi tạo thành công. Từ lúc đó chỉ theo dõi đúng mã đó. Thử lại đúng request tạo thì dùng lại cùng `--idempotency-key`.

## Vận hành

- Lượt đầu chỉ gửi kịch bản nháp để duyệt đúng 1 lần. Chưa tạo video trước khi người dùng duyệt.
- Giữ nguyên lời thoại, dữ kiện và caption đã duyệt.
- Hình mặc định: người Việt trưởng thành, nhà hoặc căn hộ rõ, ánh sáng ban ngày mềm, không chữ hay logo trên hình. Yêu cầu riêng của người dùng được ưu tiên.
- Kiểm tra task sau 10 phút và mỗi 10 phút tiếp theo.
- Chỉ tạo lại khi Muse báo lỗi dựng có thể thử lại, tối đa 4 lượt, giữ nguyên nội dung và thông số.
- Không tạo video mới vì lỗi mạng, Telegram, tải file, Sheet hoặc chờ quá hạn.
- MP4 hợp lệ thì ghi Google Sheet `Phòng Ban AI - Duyệt Video`, tab `aid_video`. Facebook và YouTube mặc định `PA`. Ghi Sheet không phải lệnh đăng.
- Trong group, lệnh đăng rõ lấy bản xem trước mới nhất của đúng group. Chat riêng phải Reply đúng tệp MP4.
- Chỉ báo đăng thành công khi có URL thật. Kết quả chưa xác định thì dừng và đối soát.
- Thiếu khóa hoặc API lỗi thì hướng dẫn mở Em Trợ Lý → Kho ứng dụng → Muse Video AI, rồi báo `BLOCKED`.

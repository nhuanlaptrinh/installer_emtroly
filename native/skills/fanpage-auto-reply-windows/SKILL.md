---
name: fanpage-auto-reply-windows
description: Điều phối, kiểm tra, bật/tắt, cập nhật tri thức và xuất báo cáo cho ứng dụng Chăm Sóc Fanpage AI chạy cục bộ trên Windows (`%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`). Dùng khi người dùng nhắn `fanpage`, `/fanpage`, hỏi báo cáo Fanpage hôm nay, bật/tắt tự trả lời bình luận/inbox hoặc gỡ tạm dừng cho khách hàng.
---

# Chăm Sóc Fanpage AI (Windows)

## Thư mục & Tệp cấu hình

- Thư mục dữ liệu Windows: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`
- Cấu hình `.env`: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\.env`
- Cơ sở dữ liệu SQLite: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\state.sqlite3`
- Kho tri thức AI: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\knowledge\*.md`
- Báo cáo ngày: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\reports\report-YYYY-MM-DD.{md,csv}`

## Lệnh CLI vận hành nhanh

Chạy bằng `manage.ps1` trong thư mục ứng dụng:

- Kiểm tra trạng thái & cấu hình: `.\manage.ps1 status`
- Xác thực Page Token với Meta Graph API: `.\manage.ps1 check`
- Quét thử 1 lượt (chế độ xem trước): `.\manage.ps1 run-once --dry-run`
- Bật trả lời thật & kích hoạt worker: `.\manage.ps1 live` rồi `.\manage.ps1 resume`
- Tạm dừng toàn bộ bot: `.\manage.ps1 pause`
- Gỡ tạm dừng cho một hội thoại đang nhường nhân viên: `.\manage.ps1 unpause-thread <thread_id>`
- Tạo báo cáo ngày và gửi Telegram Owner: `.\manage.ps1 report --telegram`
- Mở Bảng điều khiển Web (`http://127.0.0.1:8825`): chạy `.\launch-dashboard.ps1`

## Quy tắc an toàn bắt buộc

1. Không bao giờ tự chuyển từ `DRY_RUN=true` sang `live` khi người dùng chưa xác nhận muốn trả lời thật.
2. Luôn giữ nguyên cơ chế tự tạm dừng `HUMAN_PAUSE_MINUTES=60` khi nhân viên trực Page trả lời tay.
3. Không bao giờ in hoặc gửi công khai `META_ACCESS_TOKEN`, `AI_REPLY_API_KEY`, `META_APP_SECRET` hoặc PSID thật của khách hàng.

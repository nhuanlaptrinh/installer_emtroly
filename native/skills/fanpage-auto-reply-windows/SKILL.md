---
name: fanpage-auto-reply-windows
description: Điều phối, kết nối 1 ô Token, kiểm tra, bật/tắt, dạy thêm tri thức và xuất báo cáo cho ứng dụng Chăm Sóc Fanpage AI chạy cục bộ trên Windows (`%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`). Dùng khi người dùng nhắn `fanpage`, `/fanpage`, `cskh`, gửi mã `META_ACCESS_TOKEN` (`EAA...`), hỏi báo cáo Fanpage hôm nay, dạy thêm bảng giá/FAQ, bật/tắt tự trả lời bình luận/inbox hoặc gỡ tạm dừng cho khách hàng.
---

# Chăm Sóc Fanpage AI (Windows & OpenClaw Bot)

## Thư mục & Tệp dữ liệu cục bộ

- Thư mục ứng dụng: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`
- Cấu hình `.env`: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\.env` (chỉ bắt buộc 1 mã `META_ACCESS_TOKEN` duy nhất — hệ thống tự nhận diện `META_PAGE_ID` và `META_PAGE_NAME`, đồng thời tự kế thừa khóa AI của Em Trợ Lý nếu `AI_REPLY_API_KEY` để trống)
- Cơ sở dữ liệu SQLite: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\state.sqlite3`
- Kho tri thức AI: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\knowledge\*.md`
- Báo cáo ngày: `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\reports\report-YYYY-MM-DD.{md,csv}`
- Bảng điều khiển Web cục bộ: `http://127.0.0.1:8825`

## Lệnh Python CLI chuẩn (chạy trong thư mục `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`)

1. **Xem trạng thái & số liệu hôm nay**:
   `python -X utf8 -m app.cli status`
2. **Kết nối Fanpage bằng 1 mã Token duy nhất** (hỗ trợ cả Page Token lẫn User Token từ Graph API Explorer):
   Truyền qua biến môi trường `FANPAGE_CONNECT_TOKEN` (không in mã Token ra màn hình):
   `$env:FANPAGE_CONNECT_TOKEN='<token>'; python -X utf8 -m app.cli connect-token`
   Nếu Token quản lý nhiều Fanpage (`mode: "choose_page"`), hỏi người dùng chọn số thứ tự hoặc Page ID rồi chạy:
   `python -X utf8 -m app.cli connect-token --page-id <so_thu_tu_hoac_page_id>`
3. **Kiểm tra Token trực tiếp với Meta Graph API**:
   `python -X utf8 -m app.cli check`
4. **Quét thử 1 lượt ở chế độ Xem trước (Dry-Run — an toàn, chưa đăng công khai)**:
   `python -X utf8 -m app.cli run-once --dry-run`
5. **Bật tự động trả lời thật (LIVE) & kích hoạt worker chạy nền**:
   (Chỉ chạy khi người dùng xác nhận bật trả lời thật!)
   `python -X utf8 -m app.cli activate`
6. **Tạm dừng toàn bộ tự trả lời**:
   `python -X utf8 -m app.cli pause`
7. **Gỡ tạm dừng 60 phút cho một hội thoại khách hàng**:
   `python -X utf8 -m app.cli unpause-thread <thread_id>`
8. **Dạy thêm kiến thức / bảng giá / FAQ mới cho AI Fanpage**:
   `python -X utf8 -m app.cli add-knowledge --title "<Chủ đề>" --content "<Nội dung chi tiết>"`
9. **Xuất báo cáo ngày (Markdown + CSV) & gửi Telegram Owner**:
   `python -X utf8 -m app.cli report --telegram`
10. **Mở Bảng điều khiển Web `http://127.0.0.1:8825`**:
    `powershell -NoProfile -ExecutionPolicy Bypass -File .\launch-dashboard.ps1`

## Lệnh tắt tức thì trên Telegram / Zalo (Plugin `fanpage-auto-reply`)

Người dùng có thể gõ trực tiếp:
- `/fanpage` (hoặc `/cskh`) — Xem trạng thái tổng quan & thống kê hôm nay
- `/fanpage token <mã_EAA...>` — Kết nối Fanpage bằng 1 mã Token duy nhất
- `/fanpage chon <số_thứ_tự>` — Chọn Fanpage nếu tài khoản có nhiều Page
- `/fanpage check` — Kiểm tra kết nối Facebook
- `/fanpage dryrun` — Quét thử 1 lượt xem nháp
- `/fanpage live` — Bật tự động trả lời thật 24/7
- `/fanpage pause` — Tạm dừng tự trả lời
- `/fanpage day <tiêu đề>: <nội dung>` — Bổ sung kiến thức/bảng giá mới cho AI
- `/fanpage report` — Xuất báo cáo hôm nay
- `/fanpage open` — Mở Bảng điều khiển Web `http://127.0.0.1:8825`

## Quy tắc an toàn bắt buộc

1. Không bao giờ tự chuyển từ `DRY_RUN=true` sang `activate` / `live` khi người dùng chưa xác nhận muốn trả lời thật.
2. Luôn giữ nguyên cơ chế tự tạm dừng `HUMAN_PAUSE_MINUTES=60` khi nhân viên trực Page trả lời tay (`human takeover`).
3. Tuyệt đối không in lại hoặc gửi lộ `META_ACCESS_TOKEN`, `AI_REPLY_API_KEY`, `META_APP_SECRET` hay PSID thật của khách hàng trong tin nhắn trả lời.

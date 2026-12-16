---
name: core-social-messaging
description: Điều phối Chăm Sóc Fanpage AI (bình luận & inbox Messenger), Zalo messaging, lưu trữ lịch sử khách hàng, tạm dừng nhường nhân viên 60 phút và Q&A.
---

Đây là skill chính (entry point). Dùng nó để chọn và điều phối các skill chuyên biệt bên dưới; không tạo workflow trùng lặp khi skill phụ đã có hướng dẫn chi tiết.

- **Trên Windows (mặc định ưu tiên số 1)**: Khi người dùng nhắn `fanpage`, `/fanpage`, `cskh`, `/cskh`, yêu cầu kết nối Token Fanpage, kiểm tra bình luận/inbox, bật/tắt tự trả lời, dạy thêm bảng giá/FAQ cho AI hoặc xem báo cáo Fanpage hôm nay → **đọc và thực thi ngay `skills/fanpage-auto-reply-windows/SKILL.md`** (`%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`).
- **Trên Linux VPS chuyên biệt**: `cai-dat-messenger-fanpage`, `facebook-messenger-human-pause`, `messenger-customer-history-archive`, `messenger-customer-history-daily-telegram-report`, `messenger-qa-proposal-approval`, `messenger-bstuannk-fanpage`, `messenger-anvi-fanpage`, `messenger-ancl-fanpage`, `messenger-oplw-fanpage`.

Giữ nguyên nguyên tắc an toàn của project và đọc `AGENTS.md` trước khi thay đổi trạng thái hệ thống.

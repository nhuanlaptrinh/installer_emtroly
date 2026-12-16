# Chăm Sóc Fanpage AI (Windows)

Ứng dụng tự động trả lời **bình luận Facebook**, **tin nhắn Messenger Inbox** và **tổng hợp báo cáo hằng ngày** chạy cục bộ ngay trên Windows trong bộ **Em Trợ Lý**, không cần thuê VPS riêng.

## Kiến trúc Hybrid trên Windows

1. **Polling Graph API mặc định**: Tự động quét bình luận mới và hội thoại Messenger định kỳ (`POLL_INTERVAL_SECONDS=30`) ngay trên máy Windows sau khi có Page Access Token.
2. **Local Webhook Server tùy chọn (`WEBHOOK_ENABLED=true`)**: Lắng nghe tại `http://127.0.0.1:8820/webhook/facebook` với xác thực `X-Hub-Signature-256` để nhận sự kiện real-time khi kết hợp Cloudflare Tunnel hoặc ngrok.
3. **Bảng điều khiển Web cục bộ (`http://127.0.0.1:8825`)**: Bật/tắt chế độ `DRY_RUN` / `LIVE`, quản lý kho tri thức (`knowledge/*.md`), xem hội thoại đang nhường nhân viên, tải báo cáo CSV/Markdown và gửi báo cáo Telegram.

## Kết nối Fanpage

- **Cách 1 (Khuyên dùng - 1 chạm)**: Điền `META_APP_ID` và `META_APP_SECRET` trong Kho ứng dụng → bấm **Lưu & Kết nối Fanpage** → đăng nhập Facebook và chọn Fanpage.
  - Redirect URI cần khai báo trong Meta App: `https://workanhlaptrinh123.github.io/openclaw-video-factory/oauth-callback.html`
- **Cách 2 (Dán Token có sẵn)**: Điền trực tiếp `META_ACCESS_TOKEN` vào ô API Key 1 hoặc dán vào Wizard kết nối Fanpage để tự kiểm tra & lưu `META_PAGE_ID`, `META_PAGE_NAME`.

## Cơ chế an toàn mặc định

- Sau khi cài đặt, mặc định bật `DRY_RUN=true` (chỉ thử nghiệm, chưa gửi tin thật) và `PAUSED=true`.
- **Human Takeover Auto-Pause (60 phút)**: Khi nhân viên trực Page trả lời tay qua Facebook Business Suite hoặc Meta Echo, AI tự tạm dừng trả lời khách đó trong `HUMAN_PAUSE_MINUTES` phút để tránh nói xen ngang.
- **Lịch sử ẩn danh**: Toàn bộ PSID khách hàng được băm SHA-256 (`psid_...`) trước khi ghi vào `history/YYYY-MM-DD.md` hoặc báo cáo.
- **Fallback AI an toàn**: Nếu không điền `AI_REPLY_API_KEY`, ứng dụng tự kế thừa cấu hình AI từ Em Trợ Lý/Codex; nếu API lỗi, trả về `FALLBACK_REPLY` và không lặp vô hạn.

## Lệnh quản lý nhanh (PowerShell)

```powershell
.\manage.ps1 status
.\manage.ps1 check
.\manage.ps1 run-once --dry-run
.\manage.ps1 live
.\manage.ps1 resume
.\manage.ps1 report --telegram
```

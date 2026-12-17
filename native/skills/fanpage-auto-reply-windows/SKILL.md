---
name: fanpage-auto-reply-windows
description: Điều phối, lưu tri thức trực tiếp vào OpenClaw Workspace theo từng Fanpage, nạp file Word/Excel/CSV/PDF, đồng bộ 1 link Google Sheet/Docs (không cần Google API Key), đặt vai trò riêng cho từng Fanpage và bật/tắt tự trả lời Bình luận & Inbox Messenger (`%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`). Dùng khi người dùng nhắn `fanpage`, `/fanpage`, `cskh`, gửi tri thức/tài liệu/link Sheet cho Fanpage, đổi vai trò Fanpage hoặc xem báo cáo.
---

# Chăm Sóc Fanpage AI (Lưu Tri Thức Trong OpenClaw Workspace & Đa Nghiệp Vụ Theo Từng Fanpage)

## 1. Kiến trúc lưu trữ Tri thức & Vai trò trong OpenClaw Workspace

- **Thư mục Kho tri thức chính thức (lưu trực tiếp trong OpenClaw Workspace, tách riêng từng `Page ID`)**:
  `<openclaw_root>/workspace/fanpage-knowledge/<page_id>/`
  *(Ví dụ: `C:\Users\Giang\.openclaw\workspace\fanpage-knowledge\116602626738676\` và tự động sao lưu song song sang `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply\knowledge\<page_id>\`)*.
- **Mỗi Fanpage có chức năng / vai trò độc lập (`PAGE_PROFILE.json`)**:
  Lưu ngay trong `workspace/fanpage-knowledge/<page_id>/PAGE_PROFILE.json` gồm `role_preset` (`education` Đào tạo/Khóa học · `sales` Bán hàng/Chốt đơn · `booking` Đặt lịch Phòng khám/Spa · `support` CSKH Kỹ thuật · `custom`), `system_prompt` riêng, và `knowledge_sheet_url` riêng của Fanpage đó.

## 2. QUY TẮC BẮT BUỘC KHI NGƯỜI DÙNG GỬI TRI THỨC / FILE / LINK GOOGLE SHEET

Khi người dùng nhắn bất kỳ nội dung tri thức mới nào cho Fanpage (kể cả nhắn tự nhiên không có `/fanpage`, gửi file đính kèm `.docx`/`.xlsx`/`.csv`/`.pdf`/`.txt`/`.md`, hoặc gửi link Google Sheet / Google Docs):
1. **TUYỆT ĐỐI KHÔNG** chỉ trả lời "Em đã ghi nhớ" bằng miệng trong phiên hội thoại!
2. **BẮT BUỘC** thực thi ngay lệnh CLI tương ứng trong thư mục `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply` để **ghi vật lý vào `workspace/fanpage-knowledge/<page_id>/`**:
   - **Ghi văn bản / quy trình / FAQ / bảng giá vào Workspace**:
     `python -X utf8 -m app.cli add-knowledge --title "<Chủ đề>" --content "<Nội dung đầy đủ>"`
   - **Bóc chữ từ file đính kèm (`.docx`, `.xlsx`, `.csv`, `.pdf`, `.txt`, `.md`, `.json`) lưu vào Workspace**:
     `python -X utf8 -m app.cli import-file --path "<Đường_dẫn_file_vừa_nhận>" --name "<Tên_file_gốc>"`
   - **Đồng bộ từ 1 Link Google Sheet hoặc Google Docs (chế độ "Ai có link đều xem được", không cần API Key) vào Workspace**:
     `python -X utf8 -m app.cli sync-sheet --url "<Link_Google_Sheet_hoặc_Docs>"`
   - **Đặt vai trò / chức năng riêng cho Fanpage hiện tại vào Workspace**:
     `python -X utf8 -m app.cli set-role --role "<khoa-hoc | ban-hang | dat-lich | cskh | mô tả vai trò chi tiết>"`
   - **Kiểm tra danh sách tệp tri thức đã nằm trong Workspace**:
     `python -X utf8 -m app.cli list-knowledge`
3. Sau khi lệnh trả về `"ok": true`, **báo rõ cho người dùng đường dẫn `saved_path` trong `workspace`** để người dùng yên tâm tri thức đã được lưu thật vào OpenClaw Workspace.

## 3. Các lệnh vận hành Fanpage khác (chạy tại `%LOCALAPPDATA%\EmTroLy\Apps\fanpage-auto-reply`)

- Xem trạng thái & số liệu hôm nay: `python -X utf8 -m app.cli status`
- Kết nối Fanpage bằng 1 mã `META_ACCESS_TOKEN`: `$env:FANPAGE_CONNECT_TOKEN='<token>'; python -X utf8 -m app.cli connect-token`
- Chọn Fanpage theo số thứ tự / Page ID: `python -X utf8 -m app.cli connect-token --page-id <id>`
- Quét thử 1 lượt nháp (Dry-Run): `python -X utf8 -m app.cli run-once --dry-run`
- Bật tự động trả lời thật 24/7 (chỉ khi người dùng xác nhận): `python -X utf8 -m app.cli activate`
- Tạm dừng tự trả lời: `python -X utf8 -m app.cli pause`
- Gỡ tạm dừng 60 phút cho khách: `python -X utf8 -m app.cli unpause-thread <thread_id>`
- Xuất báo cáo ngày & gửi Telegram: `python -X utf8 -m app.cli report --telegram`

## 4. Quy tắc an toàn bắt buộc

1. Không tự ý bật `activate` (`LIVE`) khi người dùng chưa yêu cầu bật trả lời thật.
2. Luôn giữ cơ chế tự nhường 60 phút (`HUMAN_PAUSE_MINUTES=60`) khi nhân viên trực Page trả lời tay.
3. Không bao giờ in lộ `META_ACCESS_TOKEN`, `AI_REPLY_API_KEY` hay PSID thật của khách hàng.

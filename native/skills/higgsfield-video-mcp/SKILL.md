---
name: higgsfield-video-mcp
description: Điều phối Higgsfield MCP chính thức qua OpenClaw và Bot Telegram riêng để tạo, kiểm tra, tải và gửi video cho owner.
---

# Higgsfield Video MCP

Dùng skill này khi người dùng yêu cầu tạo video bằng **Higgsfield**, **Higgsfield MCP**, **hfvideo**, **higgsfield** hoặc muốn dùng nhiều model video trong một tài khoản Higgsfield qua OpenClaw.

## Kết nối và quyền truy cập

- MCP server chính thức là `https://mcp.higgsfield.ai/mcp` với transport `streamable-http`.
- OpenClaw lưu cấu hình trong `mcp.servers.higgsfield` và dùng OAuth shared của tài khoản Higgsfield đã kết nối.
- Owner phải có gói Higgsfield đang hoạt động. MCP sử dụng credit của tài khoản Higgsfield, không dùng API key của provider OpenClaw.
- Bot này là Bot Telegram riêng. Chỉ owner đã cấu hình được phép điều khiển. Không mở Higgsfield cho group trừ khi owner yêu cầu rõ ràng và đã thêm Group ID vào cấu hình.
- Nếu MCP chưa được ủy quyền, hướng dẫn owner chạy `openclaw mcp login higgsfield` trên đúng máy chạy Gateway, sau đó kiểm tra bằng `openclaw mcp doctor higgsfield --probe`.

## Quy trình tạo video

1. Làm rõ mục tiêu video, tỉ lệ khung hình, thời lượng, phong cách, model mong muốn và tài liệu tham chiếu.
2. Nếu MCP có tool ước tính chi phí như `get_cost`, dùng nó trước khi tạo. Báo owner biết thao tác sẽ tiêu credit Higgsfield.
3. Gọi tool tạo video được MCP quảng bá động. Không tự đoán tên model hoặc schema khi chưa gọi `tools/list`.
4. Ghi lại job ID và dùng tool chờ trạng thái như `jobs_wait` hoặc tool tương đương mà MCP trả về.
5. Chỉ coi là hoàn tất sau khi nhận được URL kết quả, tải file về workspace outbound và kiểm tra file tồn tại, dung lượng và định dạng.
6. Gửi video qua Bot Telegram riêng cho đúng owner, nhận biên nhận gửi thành công rồi mới kết thúc lượt.

## Quy tắc an toàn

- Không đưa OAuth token, cookie, credit balance hoặc URL có thông tin nhạy cảm vào log, skill, GitHub hay tin nhắn group.
- Không báo “đã tạo xong” khi mới có job ID hoặc URL chưa tải được.
- Không tự bật group access, không gửi video sang người khác và không dùng account Higgsfield của member khác.
- Khi tool trả lỗi hoặc hết credit, giữ job ở trạng thái lỗi có mã và hướng dẫn owner kiểm tra Dashboard Higgsfield.

## Lệnh tắt Telegram

- `higgsfield` hoặc `/higgsfield` để tạo video bằng Higgsfield.
- `hfvideo` hoặc `/hfvideo` là lệnh viết tắt.
- `hflogin` hoặc `/hflogin` để nhận hướng dẫn kết nối OAuth.

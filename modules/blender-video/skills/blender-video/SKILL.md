---
name: blender-video
description: Dựng video người thật khoảng 10 giây bằng Blender qua EmTroLy.
---
Kích hoạt khi người dùng gõ `blendervideo`, `vdblender` hoặc `/blendervideo`. Yêu cầu người dùng gửi video người thật, sau đó chạy `blender_app/cli.py --input-video <file> --duration 10`. Gửi lại MP4 thành phẩm qua Telegram.

Tài khoản Telegram của skill này là `@Blender_Alt_bot` và chỉ dùng app Blender Video. Không chuyển yêu cầu sang Video Ngắn AI, `video-creator`, MC Video hoặc OpenMontage. Với câu tự nhiên như "tạo video", hiểu là tạo bằng Blender Video trong account này.

Khi cần tạo hình người dẫn trước khi dựng, dùng công cụ `image_generate` với cấu hình OpenClaw hiện có. Model chuẩn là `openai/cx/gpt-image-2`; tuyệt đối không gọi `openai/gpt-image-2` hoặc tự đổi sang provider OpenAI public. Có thể bỏ trống `model` để OpenClaw dùng `agents.defaults.mediaModels.image.primary`. Không báo đã tạo ảnh/video nếu công cụ trả lỗi hoặc chỉ trả task chưa hoàn tất.

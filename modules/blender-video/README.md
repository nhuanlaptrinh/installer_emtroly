# Blender Video — 3D Broadcast Virtual Studio

Ứng dụng dựng video 3D chuyên nghiệp bằng **Blender EEVEE Raytracing** (`1080×1920`, `1920×1080`, `1080×1080` @ `30fps`) cho EmTroLy. Lệnh Telegram: `/blendervideo`, `blendervideo` hoặc `vdblender`.

- Tự động phát hiện Blender `4.x` / `5.x` trong `PATH`, `C:\Program Files\Blender Foundation\Blender *\blender.exe` và biến `BLENDER_EXE`.
- Hỗ trợ dựng phim trường 3D hoàn chỉnh trực tiếp từ chủ đề văn bản (`--draft --prompt "..."` → `--approved`) với AI Storyboard (`cx/gpt-6.3-astra`), hình minh họa 3 cảnh (`cx/gpt-image-2`), sàn đá Obsidian phản chiếu Raytracing, bục phát sóng Neon Cyan/Gold, cột KPI 3D chuyển động, âm thanh Studio `-16 LUFS` + nhạc nền 4 hợp âm và HUD kính mờ Karaoke từng từ tiếng Việt.
- Ưu tiên giữ sáng tự nhiên 100% khi người dùng đính kèm video người thật (`--input-video`) hoặc ảnh gốc (`--input-image`). Module không chứa token, media khách hàng hay footage bản quyền.

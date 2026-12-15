---
name: set-openclaw-windows-full-owner-zalo-qr
description: Thiết lập và kiểm thử trọn gói OpenClaw trên Windows (hỗ trợ đến core 2026.12.x) với Bot Telegram riêng, cấp toàn quyền 5 lớp điều khiển máy tính (Full Exec không hỏi duyệt, mở toàn bộ ổ cứng ngoài workspace) cho mọi ID Chủ sở hữu / Đồng sở hữu (cả Telegram và Zalo Personal), đồng thời tích hợp plugin native tạo & gửi mã QR đăng nhập Zalo Personal (/zaloqr) và bổ sung đồng sở hữu trực tiếp qua chat (/addowner, emtroly_owner_grant) trên mọi định dạng sessionKey.
---

# Thiết Lập OpenClaw Windows: Toàn Quyền Telegram Owner & Đăng Nhập QR Zalo User

Skill này đóng gói quy trình chuẩn để triển khai, nâng cấp hoặc sửa lỗi trợ lý **OpenClaw trên Windows** sao cho:
1. **Telegram Owner** có **toàn quyền điều khiển máy tính** tương đương gõ trực tiếp trên IDE/Antigravity (chạy PowerShell/CMD không hỏi xác nhận, đọc/ghi file trên toàn bộ ổ đĩa ngoài `workspace`, đầy đủ 69+ tools).
2. **Tạo và gửi ảnh mã QR đăng nhập Zalo Personal (`zalouser`) ngay từ tin nhắn Telegram của Chủ sở hữu** (bằng câu tự nhiên như *"Tạo mã QR đăng nhập Zalo gửi cho anh"* hoặc lệnh `/zaloqr`), khắc phục triệt để lỗi *"không được quyền / phải mở dashboard"* trên OpenClaw `2026.9.9` – `2026.12.x`.
3. **Kiểm thử mô phỏng 2 chiều (Simulation Loop)**: Gỡ sạch phiên Zalo cũ để test khách quan từ số 0, chạy mô phỏng điều khiển máy tính và mô phỏng yêu cầu tạo QR Zalo, xác minh biên nhận `messageId` thực trên Telegram cùng cấu trúc ảnh PNG hợp lệ trước khi bàn giao.

---

## 1. Bốn Nguyên Nhân Gốc Khiến Telegram Owner Hay Bị Báo "Không Được Quyền" Trên Windows

Khi cài OpenClaw trên Windows, dù đã điền ID Owner vào `allowFrom`, người dùng nhắn qua Telegram yêu cầu tạo QR Zalo hoặc điều khiển máy vẫn thường gặp lỗi thiếu quyền vì **4 rào cản kỹ thuật sau**:

1. **Core Guard của công cụ `exec`**: OpenClaw chặn cứng lệnh tương tác `openclaw channels login` bên trong công cụ `exec` thông thường (dù `mode = "full"` và `ask = "off"`). Nếu gọi từ ngoài OpenClaw (như terminal Antigravity) thì chạy được, nhưng gọi từ bên trong luồng chat Telegram qua `exec` sẽ bị từ chối. **Giải pháp**: Phải cài plugin chuyên biệt `telegram-zalo-owner-login` gọi thẳng In-Gateway RPC (`web.login.start` + `web.login.wait`) và gửi ảnh qua Telegram API.
2. **Lỗi `EPERM: operation not permitted, symlink` trên Windows**: Lệnh `openclaw plugins install --link` tạo directory symlink trong bước chuẩn bị sandbox nên bị lỗi `EPERM` trên máy Windows chưa bật Developer Mode hoặc không chạy quyền Admin. **Giải pháp**: Đặt plugin tại `<OPENCLAW_ROOT>/tools/telegram-zalo-owner-login` và nạp trực tiếp qua `plugins.load.paths` + `plugins.entries["telegram-zalo-owner-login"].enabled = true` rồi khởi động lại sạch Gateway.
3. **Thiếu `tools.profile = "full"` và `tools.fs.workspaceOnly = false`**: Nếu chỉ cấu hình `tools.exec.mode = "full"` mà thiếu `profile = "full"` ở cả cấp toàn cục và `agents.entries.main.tools`, hoặc để mặc định `workspaceOnly = true`, bot sẽ không thấy các plugin tools hoặc bị khóa chỉ đọc được trong thư mục `workspace`.
4. **Đa định dạng `sessionKey` (`agent:main:main` & `:telegram:<accountId>:direct:<OWNER_ID>`) trên OpenClaw `2026.12.x`**: OpenClaw gộp tin nhắn DM của chủ sở hữu đầu tiên vào `agent:main:main`, còn các đồng sở hữu (co-owners) có thể đi qua khóa phiên có `accountId` như `agent:main:telegram:emtroly:direct:<OWNER_ID>`. Plugin `telegram-zalo-owner-login` (`v1.3.0`) nhận diện đầy đủ mọi định dạng `sessionKey` trực tiếp cho tất cả Chủ sở hữu / Đồng sở hữu, đồng thời cung cấp công cụ `emtroly_owner_grant` và lệnh `/addowner` để khi bổ sung thêm Owner ngay trên Telegram hoặc Zalo đều tự động đồng bộ đủ **5 lớp quyền** (`ownerAllowFrom` + `allowFrom` + `toolsBySender` + `elevated` + `approvals`).

---

## 2. Cấu Trúc Thư Mục & Cấu Hình (`.env`)

Skill tuân thủ chuẩn đường dẫn động, không ghi cứng đường dẫn máy cá nhân hay thông tin nhạy cảm vào code:

```text
set-openclaw-windows-full-owner-zalo-qr/
├── .gitignore
├── config.example.ini
├── SKILL.md
├── agents/
│   └── openai.yaml
├── assets/
│   └── owner-zalo-qr-plugin.mjs
└── scripts/
    └── setup_windows_full_owner.py
```

### Thiết lập thông số trước khi chạy
Sao chép `config.example.ini` thành `.env` (file `.env` đã được chặn bởi `.gitignore`) hoặc truyền qua tham số dòng lệnh:

```ini
TELEGRAM_BOT_TOKEN=Nhap_API_Cua_Ban
TELEGRAM_OWNER_ID=Nhap_Gia_Tri_Cua_Ban
TELEGRAM_ACCOUNT_ID=emtroly
ZALO_ACCOUNT_ID=default
OPENCLAW_AGENT_ID=main
OPENCLAW_ROOT=
```

> **Điều kiện tiên quyết trên Telegram**: Chủ sở hữu (`TELEGRAM_OWNER_ID`) cần mở cuộc trò chuyện riêng với Bot Telegram mới và bấm **START (`/start`)** ít nhất 1 lần để Telegram cho phép Bot gửi ảnh QR vào DM.

---

## 3. Cách Triển Khai Nhanh Bằng Script Tự Động

Nếu dự án có dùng môi trường ảo `venv`, kích hoạt hoặc gọi qua `.\venv\Scripts\python.exe` (hoặc `python` trên máy chỉ dùng thư viện chuẩn Python 3.10+ vì script không phụ thuộc package ngoài):

```powershell
# 1. Kiểm tra trước không ghi file (Dry-run & Preflight getMe/getChat)
python scripts/setup_windows_full_owner.py --dry-run

# 2. Áp dụng cấu hình, cài @openclaw/zalouser khớp version, gắn plugin QR và khởi động lại Gateway
python scripts/setup_windows_full_owner.py --apply

# 3. Kiểm tra độc lập trạng thái cấu hình, phê duyệt SQLite và kết nối kênh
python scripts/setup_windows_full_owner.py --check

# 4. Gỡ sạch phiên Zalo cũ + Chạy mô phỏng E2E (Full PC Control & Gửi mã QR Zalo thật về Telegram)
python scripts/setup_windows_full_owner.py --simulate
```

---

## 4. Chi Tiết 5 Bước Thiết Lập & Phân Quyền (Áp Dụng Thủ Công Hoặc Kiểm Tra)

### Bước 1: Sao lưu an toàn & Cập nhật Bot Token
- Sao lưu `openclaw.json`, `telegram.token`, `workspace/AGENTS.md` và SQLite `state/openclaw.sqlite` vào `<OPENCLAW_ROOT>/backups/` trước khi sửa.
- Lưu Bot Token vào file riêng `<OPENCLAW_ROOT>/telegram.token` và tham chiếu qua `channels.telegram.accounts.<account>.tokenFile` (không lưu token thô trong `openclaw.json`).

### Bước 2: Cấp 5 Lớp Toàn Quyền Cho Telegram Owner Trong `openclaw.json` & SQLite
1. **Định danh Owner gốc**:
   - `commands.ownerAllowFrom`: `["telegram:<TELEGRAM_OWNER_ID>"]`
2. **Allowlist Kênh & Duyệt Lệnh Telegram**:
   - `channels.telegram.dmPolicy`: `"allowlist"`, `allowFrom`: `["<TELEGRAM_OWNER_ID>"]`
   - `channels.telegram.execApprovals`: `{"enabled": "auto", "approvers": ["<TELEGRAM_OWNER_ID>"], "target": "dm"}` (đồng bộ cả cấp `channels.telegram` và `channels.telegram.accounts.<account>`)
   - `approvals.exec` & `approvals.plugin`: trỏ `targets` về `{"channel": "telegram", "to": "<TELEGRAM_OWNER_ID>", "accountId": "<account>"}`
3. **Mở toàn bộ công cụ & ổ đĩa máy tính (`tools`)**:
   - `tools.profile`: `"full"`
   - `tools.fs.workspaceOnly`: `false` *(cho phép đọc/sửa file toàn máy ngoài thư mục workspace)*
   - `tools.exec`: `{"host": "gateway", "mode": "full", "strictInlineEval": false}`
   - `tools.elevated`: `{"enabled": true, "allowFrom": {"telegram": ["<TELEGRAM_OWNER_ID>"]}}`
4. **Phân quyền theo người gửi trên Agent `main` (`toolsBySender`)**:
   - `agents.entries.main.tools.profile`: `"full"`
   - `toolsBySender["channel:telegram:<TELEGRAM_OWNER_ID>"]`: `{}` *(kế thừa trọn vẹn `profile: "full"`)*
   - `toolsBySender["id:<TELEGRAM_OWNER_ID>"]`: `{}`
   - `toolsBySender["*"]`: `{"deny": ["group:runtime", "group:fs", "group:memory", "group:ui", "group:automation", "group:messaging", "group:nodes", "group:agents", "group:plugins", ...]}` *(khóa chặt mọi người lạ)*
5. **Tắt hỏi duyệt tự động trong SQLite (`state/openclaw.sqlite#exec_approvals_config`)**:
   - Đặt `agents.main`: `{"security": "full", "ask": "off", "askFallback": "full", "autoAllowSkills": true, "allowlist": []}` (bảo toàn khóa `socket` gốc của SQLite).

### Bước 3: Cài `@openclaw/zalouser` & Plugin Native `telegram-zalo-owner-login`
1. Kiểm tra phiên bản OpenClaw đang chạy (`<ver>`, ví dụ `2026.12.12`) và cài đúng phiên bản:
   ```powershell
   & "<OPENCLAW_ROOT>\openclaw-instance.ps1" plugins install "npm:@openclaw/zalouser@<ver>" --pin --force --accept-capabilities --acknowledge-install-policy-warning
   ```
2. Khai báo `channels.zalouser` với:
   - `enabled: true`
   - `dmPolicy: "pairing"` *(chat riêng với Zalo bot bắt buộc xác thực ID / duyệt mã pairing qua `/zalopair <MÃ>` hoặc `openclaw pairing approve --notify zalouser <MÃ>`)*
   - `groupPolicy: "open"` kèm `groups: {"*": {"enabled": true, "requireMention": true}}` *(mở cho bất kỳ group Zalo nào, ai tag `@tên` bot thì bot trả lời; tin nhắn thường không tag sẽ không trả lời tràn lan)*
   - Thêm cả 2 binding (`telegram/<account>` và `zalouser/default`) trỏ về `agentId: "main"`.
3. Triển khai file plugin từ `assets/owner-zalo-qr-plugin.mjs` vào `<OPENCLAW_ROOT>/tools/telegram-zalo-owner-login/index.mjs` kèm `settings.json`, `package.json`, `openclaw.plugin.json`.
4. Thêm đường dẫn `<OPENCLAW_ROOT>/tools/telegram-zalo-owner-login` vào `plugins.load.paths` và bật `plugins.entries["telegram-zalo-owner-login"] = {"enabled": true}` (tránh lỗi symlink `EPERM` trên Windows).
5. Bổ sung hướng dẫn sử dụng `telegram_zalo_login_qr` vào `<OPENCLAW_ROOT>/workspace/AGENTS.md` và `<OPENCLAW_ROOT>/workspace/skills/telegram-zalo-owner-login/SKILL.md`.
6. Dừng và khởi động lại sạch Gateway để nạp toàn bộ plugin.

### Bước 4: Gỡ Sạch Kết Nối Zalo Cũ & Chạy Mô Phỏng Kiểm Thử 2 Chiều
Trước khi nghiệm thu, luôn gỡ sạch mọi phiên Zalo cũ để đảm bảo bài test phản ánh đúng thực tế kết nối mới từ đầu:
1. Gọi RPC `channels.logout` cho `zalouser` và xóa sạch `<OPENCLAW_ROOT>/credentials/zalouser`, `locks/telegram-zalo-owner-login`, `state/emtroly-zalo-status.json`, `%TEMP%\openclaw`.
2. **Test mô phỏng 1 (Full quyền máy tính)**:
   Chạy `openclaw agent` với `--session-key agent:main:telegram:direct:<OWNER_ID>:sim-pc-check --channel telegram --to <OWNER_ID>` yêu cầu đọc thông số hệ thống và thư mục ngoài workspace -> phải thực thi `exec` thành công ngay mà không hỏi duyệt.
3. **Test mô phỏng 2 (Tạo & gửi QR Zalo về Telegram)**:
   Chạy `openclaw agent` với `--session-key agent:main:telegram:direct:<OWNER_ID>:sim-zalo-qr --channel telegram --to <OWNER_ID>` yêu cầu *"Tạo mã QR đăng nhập Zalo cá nhân và gửi qua Telegram"* -> xác minh:
   - Agent gọi đúng tool `telegram_zalo_login_qr` (`failures: 0`).
   - Gateway sinh ảnh PNG hợp lệ (đúng header `\x89PNG`, CRC chuẩn, kích thước `399x399`).
   - Ảnh QR được gửi thật vào Telegram của Owner và trả về `telegramMessageId` hợp lệ.

---

## 5. Nguyên Tắc Bảo Mật & Khử Secret
- Tuyệt đối không ghi Bot Token thật, API Key hay Telegram ID cá nhân vào `SKILL.md`, code mẫu hoặc commit Git.
- Trước khi chia sẻ hoặc đẩy lên GitHub, luôn quét lại thư mục skill bằng `khu-token-api-secret` để đảm bảo chỉ chứa placeholder `Nhap_API_Cua_Ban` và `Nhap_Gia_Tri_Cua_Ban`.

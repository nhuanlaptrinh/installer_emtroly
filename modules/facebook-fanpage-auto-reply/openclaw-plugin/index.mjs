import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

function resolveAppDir(config) {
  const entryDir = config?.plugins?.entries?.["fanpage-auto-reply"]?.config?.fanpageAppDir;
  if (entryDir && fs.existsSync(path.join(entryDir, "app", "cli.py"))) {
    return entryDir;
  }
  if (process.platform === "win32") {
    const local = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || "", "AppData", "Local");
    return path.join(local, "EmTroLy", "Apps", "fanpage-auto-reply");
  }
  const home = process.env.HOME || "";
  return path.join(home, ".local", "share", "installer_emtroly", "apps", "fanpage-auto-reply");
}

function resolvePythonBin() {
  if (
    process.env.PYTHON &&
    !process.env.PYTHON.toLowerCase().includes("windowsapps") &&
    fs.existsSync(process.env.PYTHON)
  ) {
    return process.env.PYTHON;
  }
  if (process.platform === "win32") {
    const local = process.env.LOCALAPPDATA || "";
    const progFiles = process.env.ProgramFiles || "C:\\Program Files";
    const candidates = [];
    if (local) {
      const depBase = path.join(local, "MemberInstaller", "dependencies");
      candidates.push(
        path.join(depBase, "python313", "python.exe"),
        path.join(depBase, "python312", "python.exe"),
        path.join(depBase, "python", "python.exe")
      );
      const userPyRoot = path.join(local, "Programs", "Python");
      if (fs.existsSync(userPyRoot)) {
        for (const name of fs.readdirSync(userPyRoot).sort().reverse()) {
          if (/^python3/i.test(name)) {
            candidates.push(path.join(userPyRoot, name, "python.exe"));
          }
        }
      }
    }
    if (progFiles && fs.existsSync(progFiles)) {
      for (const name of fs.readdirSync(progFiles).sort().reverse()) {
        if (/^python3/i.test(name)) {
          candidates.push(path.join(progFiles, name, "python.exe"));
        }
      }
    }
    for (const cand of candidates) {
      if (cand && !cand.toLowerCase().includes("windowsapps") && fs.existsSync(cand)) {
        return cand;
      }
    }
    const pathEntries = (process.env.PATH || process.env.Path || "").split(path.delimiter);
    for (const dir of pathEntries) {
      if (!dir || dir.toLowerCase().includes("windowsapps")) continue;
      const cand = path.join(dir.trim().replace(/^"|"$/g, ""), "python.exe");
      if (fs.existsSync(cand)) return cand;
    }
    return "python";
  }

  const home = process.env.HOME || "";
  const unixDepRoot = path.join(home, ".local", "share", "installer_emtroly", "dependencies");
  if (home && fs.existsSync(unixDepRoot)) {
    for (const d of fs.readdirSync(unixDepRoot).sort().reverse()) {
      if (!d.startsWith("python")) continue;
      for (const binName of ["python3.13", "python3.12", "python3"]) {
        const cand = path.join(unixDepRoot, d, "bin", binName);
        if (fs.existsSync(cand)) return cand;
      }
    }
  }
  for (const cand of ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]) {
    if (fs.existsSync(cand)) return cand;
  }
  return "python3";
}

async function runFanpageCli(appDir, args, extraEnv = {}) {
  const py = resolvePythonBin();
  const { stdout, stderr } = await execFileAsync(
    py,
    ["-X", "utf8", "-m", "app.cli", "--app-root", appDir, ...args],
    {
      cwd: appDir,
      timeout: 35000,
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUTF8: "1",
        PYTHONIOENCODING: "utf-8",
        ...extraEnv,
      },
    }
  );
  return { stdout: String(stdout || "").trim(), stderr: String(stderr || "").trim() };
}

function formatStatusMessage(st) {
  const hasToken = Boolean(st?.has_meta_token);
  const pageLabel = st?.page_id
    ? `${st.page_name || "Fanpage"} (ID: ${st.page_id})`
    : hasToken
      ? "Đã lưu Token (sẽ tự nhận diện Page ở lượt kiểm tra đầu tiên)"
      : "⚠️ Chưa kết nối Token Fanpage";

  let modeLabel = "⏸️ Đang tạm dừng (An toàn)";
  if (!st?.paused && st?.dry_run) {
    modeLabel = "🟡 Chế độ Xem trước (Dry-Run — AI soạn nháp, chưa gửi thật)";
  } else if (!st?.paused && !st?.dry_run) {
    modeLabel = "🟢 ĐANG TRẢ LỜI TỰ ĐỘNG THẬT (LIVE)";
  }

  const workerAlive = Boolean(st?.worker?.running || st?.worker?.alive);
  const today = st?.today || {};
  const kbLoc = st?.knowledge_dir || "";
  const docInfo = st?.knowledge_sheet_url ? `Đã gắn (${st.knowledge_sheet_url})` : "Chưa gắn (gõ /fanpagedoc <link_google_docs>)";
  const onOff = (v) => (v === false ? "TẮT" : "BẬT");

  const lines = [
    "💬 CHĂM SÓC FANPAGE AI — TRẠNG THÁI HIỆN TẠI",
    `• Fanpage: ${pageLabel}`,
    `• Vai trò / Chức năng Page: ${st?.role_label || "Tùy chỉnh riêng"}`,
    `• Chế độ: ${modeLabel}`,
    `• Tự trả lời: Bình luận ${st?.auto_reply_comments ? "BẬT" : "TẮT"} · Inbox Messenger ${st?.auto_reply_inbox ? "BẬT" : "TẮT"}`,
    `• Chăm sóc thông minh: Thả Like ${onOff(st?.auto_like_comments)} · Ẩn SĐT ${onOff(st?.hide_phone_comments)} · Nhớ khách quen ${onOff(st?.returning_customer_memory)} · Phanh cảm xúc ${onOff(st?.mood_guard_enabled)} · Báo nóng SĐT ${onOff(st?.hot_lead_telegram_alert)}`,
    `• Worker chạy nền: ${workerAlive ? `Đang chạy (PID ${st.worker.pid})` : "Đang nghỉ"}`,
    `• Kho tri thức (lưu trong Workspace): ${st?.knowledge_files ?? 1} tệp tại ${kbLoc}`,
    `• Đồng bộ Google Docs: ${docInfo}`,
    `• Hôm nay (${today.date || "hiện tại"}): ${today.comments ?? 0} bình luận · ${today.messages ?? 0} inbox · Đã phản hồi ${today.replied ?? 0}`,
    "",
    "⚡ Điều khiển 100% ngay trên Telegram (không cần mở Web):",
    "• `/fanpage web <link_website>` (hoặc `/fanpageweb <link>`) — Tự hút sản phẩm, bảng giá & chính sách từ Website + trang con!",
    "• `/fanpagedoc <link_google_docs>` (hoặc `/fanpage doc <link>`) — Đồng bộ nguyên cuốn tài liệu Google Docs (tự cập nhật mỗi 5 phút)",
    "• Đính kèm file `.docx`, `.xlsx`, `.csv`, `.pdf`, `.txt`, `.md` + gõ `/fanpage` → tự bóc chữ lưu vào Workspace!",
    "• `/fanpage day <chủ đề>: <nội dung>` — Dạy thêm nghiệp vụ / FAQ / bảng giá",
    "• `/fanpage vaitro <khoa-hoc | ban-hang | dat-lich | cskh | mô tả>` — Đặt chức năng riêng cho Fanpage này",
    "• `/fanpage cauhinh` — Xem / bật tắt Nhớ khách quen, Phanh cảm xúc, Thả Like, Câu xin lỗi `{name}`",
    "• `/fanpage kienthuc` · `/fanpage dryrun` · `/fanpage live` · `/fanpage pause` · `/fanpage report`",
  ];
  return lines.join("\n");
}

function extractRawArgs(ctx, cmdName) {
  const direct = String(ctx?.args ?? "").trim();
  if (direct) return direct;
  const body = String(ctx?.commandBody ?? ctx?.message?.text ?? ctx?.text ?? "").trim();
  const re = new RegExp(`^\\/?${cmdName}\\b\\s*`, "i");
  return body.replace(re, "").trim();
}

function extractAttachedFiles(ctx) {
  const candidates = [
    ...(Array.isArray(ctx?.media) ? ctx.media : []),
    ...(Array.isArray(ctx?.attachments) ? ctx.attachments : []),
    ...(Array.isArray(ctx?.message?.attachments) ? ctx.message.attachments : []),
  ];
  const files = [];
  for (const item of candidates) {
    const p = String(item?.path || item?.filePath || item?.localPath || "").trim();
    if (p && fs.existsSync(p)) {
      files.push({
        path: p,
        name: String(item?.filename || item?.originalName || item?.name || path.basename(p)).trim(),
      });
    }
  }
  return files;
}

export default function register(api) {
  if (typeof api?.registerTool === "function") {
    api.registerTool(
      {
        contextVersion: 2,
        create(context) {
          if (context?.isAuthorizedSender === false) return null;
          return {
            name: "fanpage_ai_manager",
            label: "Quản lý Chăm Sóc Fanpage AI & Lưu Tri Thức vào OpenClaw Workspace",
            description:
              "Công cụ chính thức để điều khiển Chăm Sóc Fanpage AI bằng ngôn ngữ tự nhiên (không cần gõ lệnh /fanpage). " +
              "Dùng ngay khi người dùng nhắn tự nhiên yêu cầu: lưu/dạy thêm tri thức hoặc bảng giá cho Fanpage (add_knowledge — ghi vật lý vào OpenClaw Workspace), " +
              "nạp file tài liệu đính kèm .docx/.xlsx/.csv/.pdf/.txt/.md vào tri thức Fanpage (import_file), " +
              "tự động hút toàn bộ sản phẩm, khóa học, bảng giá, chính sách từ 1 đường link Website / Landing Page + các trang con vào Workspace (crawl_website), " +
              "đồng bộ link Google Docs làm kho tri thức tự cập nhật (sync_doc), " +
              "đặt/đổi vai trò chức năng của Fanpage (set_role: khoa-hoc, ban-hang, dat-lich, cskh, hoặc mô tả tự do), " +
              "xem danh sách tài liệu tri thức trong Workspace (list_knowledge), kiểm tra trạng thái Fanpage hôm nay (status), " +
              "quét thử nháp (dry_run), bật trả lời thật 24/7 (activate_live), tạm dừng (pause), gỡ tạm dừng khách (unpause_thread), cấu hình (configure), hoặc xuất báo cáo (report).",
            parameters: {
              type: "object",
              properties: {
                action: {
                  type: "string",
                  enum: [
                    "status",
                    "add_knowledge",
                    "import_file",
                    "crawl_website",
                    "sync_doc",
                    "sync_sheet",
                    "set_role",
                    "list_knowledge",
                    "connect_token",
                    "check_token",
                    "dry_run",
                    "activate_live",
                    "pause",
                    "unpause_thread",
                    "report",
                    "configure",
                  ],
                },
                title: { type: "string", description: "Tiêu đề mục tri thức khi action='add_knowledge'" },
                content: { type: "string", description: "Nội dung chi tiết tri thức cần lưu vào Workspace khi action='add_knowledge'" },
                file_path: { type: "string", description: "Đường dẫn tệp .docx/.xlsx/.csv/.pdf/.txt/.md trên máy khi action='import_file'" },
                original_name: { type: "string", description: "Tên tệp gốc khi action='import_file'" },
                website_url: { type: "string", description: "Link Website / Landing Page (https://...) cần tự động đọc sản phẩm, bảng giá & trang con khi action='crawl_website'" },
                max_pages: { type: "integer", description: "Số trang tối đa cần quét trên Website (mặc định 6) khi action='crawl_website'" },
                doc_url: { type: "string", description: "Link Google Docs chia sẻ xem khi action='sync_doc'" },
                sheet_url: { type: "string", description: "Link Google Docs (hoặc Sheet) khi action='sync_doc'" },
                role: { type: "string", description: "Mẫu vai trò (khoa-hoc, ban-hang, dat-lich, cskh) hoặc mô tả vai trò tự do khi action='set_role'" },
                token: { type: "string", description: "Mã META_ACCESS_TOKEN (EAA...) khi action='connect_token'" },
                page_id: { type: "string", description: "Số thứ tự hoặc Page ID khi chọn Fanpage" },
                thread_id: { type: "string", description: "Mã hội thoại khách hàng khi action='unpause_thread'" },
                returning_memory: { type: "boolean", description: "Bật/tắt Trí nhớ Khách quen khi action='configure'" },
                mood_guard: { type: "boolean", description: "Bật/tắt Phanh cảm xúc khi khách bức xúc khi action='configure'" },
                mood_apology_reply: { type: "string", description: "Câu xin lỗi khéo (dùng {name}) khi khách bức xúc khi action='configure'" },
                auto_like: { type: "boolean", description: "Bật/tắt tự thả Like bình luận khi action='configure'" },
                hot_lead_alert: { type: "boolean", description: "Bật/tắt báo nóng SĐT về Telegram khi action='configure'" },
                hide_phone: { type: "boolean", description: "Bật/tắt tự ẩn bình luận chứa SĐT khi action='configure'" },
              },
              required: ["action"],
              additionalProperties: false,
            },
            async execute(_toolCallId, params) {
              context?.assertInvocationCurrent?.();
              const appDir = resolveAppDir(context?.config);
              const act = String(params?.action || "status").trim();
              let cliArgs = ["status"];
              let extraEnv = {};

              if (act === "status") {
                cliArgs = ["status"];
              } else if (act === "add_knowledge") {
                const title = String(params?.title || "Cập nhật qua hội thoại tự nhiên").trim();
                const content = String(params?.content || "").trim();
                if (!content) throw new Error("Thiếu nội dung tri thức (content) cần lưu vào Workspace.");
                cliArgs = ["add-knowledge", "--title", title, "--content", content];
              } else if (act === "import_file") {
                const fp = String(params?.file_path || "").trim();
                if (!fp) throw new Error("Thiếu đường dẫn tệp (file_path) để nạp vào Workspace.");
                cliArgs = ["import-file", "--path", fp];
                if (params?.original_name) cliArgs.push("--name", String(params.original_name).trim());
              } else if (act === "crawl_website") {
                const wUrl = String(params?.website_url || params?.doc_url || params?.sheet_url || "").trim();
                if (!wUrl) throw new Error("Thiếu đường dẫn Website (website_url) cần quét tri thức.");
                cliArgs = ["crawl-web", "--url", wUrl];
                if (params?.max_pages) cliArgs.push("--max-pages", String(params.max_pages));
              } else if (act === "sync_doc" || act === "sync_sheet") {
                cliArgs = ["sync-doc"];
                const dUrl = String(params?.doc_url || params?.sheet_url || "").trim();
                if (dUrl) cliArgs.push("--url", dUrl);
              } else if (act === "set_role") {
                const role = String(params?.role || "").trim();
                if (!role) throw new Error("Thiếu mô tả vai trò Fanpage (role).");
                cliArgs = ["set-role", "--role", role];
              } else if (act === "list_knowledge") {
                cliArgs = ["list-knowledge"];
              } else if (act === "connect_token") {
                cliArgs = ["connect-token"];
                if (params?.page_id) cliArgs.push("--page-id", String(params.page_id).trim());
                if (params?.token) extraEnv = { FANPAGE_CONNECT_TOKEN: String(params.token).trim() };
              } else if (act === "check_token") {
                cliArgs = ["check"];
              } else if (act === "dry_run") {
                cliArgs = ["run-once", "--dry-run"];
              } else if (act === "activate_live") {
                cliArgs = ["activate"];
              } else if (act === "pause") {
                cliArgs = ["pause"];
              } else if (act === "unpause_thread") {
                const tid = String(params?.thread_id || "").trim();
                if (!tid) throw new Error("Thiếu thread_id.");
                cliArgs = ["unpause-thread", tid];
              } else if (act === "report") {
                cliArgs = ["report"];
              } else if (act === "configure") {
                cliArgs = ["configure"];
                if (typeof params?.returning_memory === "boolean") cliArgs.push("--memory", params.returning_memory ? "on" : "off");
                if (typeof params?.mood_guard === "boolean") cliArgs.push("--mood-guard", params.mood_guard ? "on" : "off");
                if (params?.mood_apology_reply) cliArgs.push("--apology", String(params.mood_apology_reply).trim());
                if (typeof params?.auto_like === "boolean") cliArgs.push("--auto-like", params.auto_like ? "on" : "off");
                if (typeof params?.hot_lead_alert === "boolean") cliArgs.push("--hot-lead", params.hot_lead_alert ? "on" : "off");
                if (typeof params?.hide_phone === "boolean") cliArgs.push("--hide-phone", params.hide_phone ? "on" : "off");
              }

              const { stdout } = await runFanpageCli(appDir, cliArgs, extraEnv);
              let details = { raw: stdout };
              try {
                details = JSON.parse(stdout);
              } catch {
                details = { ok: true, message: stdout };
              }
              return { content: [{ type: "text", text: typeof details === "string" ? details : JSON.stringify(details) }], details };
            },
          };
        },
      },
      { name: "fanpage_ai_manager" }
    );
  }

  // Dedicated shortcut commands /fanpagedoc and /fanpageweb
  api.registerCommand({
    name: "fanpagedoc",
    description: "Đồng bộ kho tri thức Fanpage từ link Google Docs vào OpenClaw Workspace",
    channels: ["telegram", "zalouser"],
    requireAuth: true,
    acceptsArgs: true,
    async handler(ctx) {
      if (ctx?.isAuthorizedSender === false) {
        return { text: "Lệnh này chỉ dành cho Chủ sở hữu hoặc thành viên được cấp quyền." };
      }
      const appDir = resolveAppDir(ctx?.config);
      const rawUrl = extractRawArgs(ctx, "fanpagedoc").split(/\s+/)[0] || "";
      try {
        const { stdout } = await runFanpageCli(appDir, rawUrl ? ["sync-doc", "--url", rawUrl] : ["sync-doc"]);
        const res = JSON.parse(stdout);
        return {
          text:
            `📄 ĐÃ ĐỒNG BỘ GOOGLE DOCS VÀO OPENCLAW WORKSPACE!\n` +
            `• Số dòng nội dung đã nạp: ${res.rows_count}${res.extracted_role ? " (đã cập nhật luôn Vai trò Fanpage từ tài liệu)" : ""}\n` +
            `• Tệp lưu trong Workspace: \`${res.saved_path}\`\n` +
            "• Tự động làm mới nền mỗi 5 phút khi anh/nhân viên sửa trên Google Docs.",
        };
      } catch (err) {
        const msg = String(err?.stderr || err?.stdout || err?.message || err).trim().slice(0, 340);
        return {
          text: rawUrl
            ? `❌ Không đồng bộ được Google Docs: ${msg}`
            : "📄 Cú pháp đồng bộ Google Docs:\n`/fanpagedoc https://docs.google.com/document/d/...`\n*(Nhớ bật Chia sẻ: Bất kỳ ai có liên kết đều có thể xem)*",
        };
      }
    },
  });

  api.registerCommand({
    name: "fanpageweb",
    description: "Tự động hút toàn bộ sản phẩm, bảng giá & chính sách từ Website vào OpenClaw Workspace",
    channels: ["telegram", "zalouser"],
    requireAuth: true,
    acceptsArgs: true,
    async handler(ctx) {
      if (ctx?.isAuthorizedSender === false) {
        return { text: "Lệnh này chỉ dành cho Chủ sở hữu hoặc thành viên được cấp quyền." };
      }
      const appDir = resolveAppDir(ctx?.config);
      const rawUrl = extractRawArgs(ctx, "fanpageweb").split(/\s+/)[0] || "";
      if (!rawUrl) {
        return {
          text: "🌐 Dán link Website hoặc Landing Page để bot tự đọc trang chính + các trang con (Bảng giá, Khóa học, Sản phẩm, Chính sách):\n`/fanpageweb https://tenmien.com`",
        };
      }
      try {
        const { stdout } = await runFanpageCli(appDir, ["crawl-web", "--url", rawUrl]);
        const res = JSON.parse(stdout);
        const pageList = (res.urls || []).map((u, i) => `  ${i + 1}. ${u}`).join("\n");
        return {
          text:
            `🌐 ĐÃ TỰ ĐỘNG HÚT TRI THỨC TỪ WEBSITE VÀO OPENCLAW WORKSPACE!\n` +
            `• Số trang đã đọc & lọc sạch rác: ${res.pages_crawled} trang (${res.chars} ký tự)\n` +
            `${pageList}\n` +
            `• Tệp lưu trong Workspace: \`${res.saved_path}\`\n` +
            "✅ AI của Fanpage đã sẵn sàng tư vấn theo sản phẩm & bảng giá trên Website!",
        };
      } catch (err) {
        const msg = String(err?.stderr || err?.stdout || err?.message || err).trim().slice(0, 340);
        return { text: `❌ Lỗi quét Website: ${msg}` };
      }
    },
  });

  for (const cmdName of ["fanpage", "cskh"]) {
    api.registerCommand({
      name: cmdName,
      description: "Chăm Sóc Fanpage AI (tự trả lời bình luận, inbox, hút tri thức Web & đồng bộ Google Docs)",
      channels: ["telegram", "zalouser"],
      requireAuth: true,
      acceptsArgs: true,
      async handler(ctx) {
        if (ctx?.isAuthorizedSender === false) {
          return { text: "Lệnh này chỉ dành cho Chủ sở hữu hoặc thành viên được cấp quyền." };
        }
        const appDir = resolveAppDir(ctx?.config);
        if (!fs.existsSync(path.join(appDir, "app", "cli.py"))) {
          return {
            text:
              "⚠️ Ứng dụng Chăm Sóc Fanpage AI chưa được cài trên máy.\n" +
              "Anh mở Em Trợ Lý → Kho ứng dụng → Chăm Sóc Fanpage AI → bấm Cài đặt nhé!",
          };
        }

        const raw = extractRawArgs(ctx, cmdName);
        const attached = extractAttachedFiles(ctx);

        try {
          // 1. Direct file attachment import into OpenClaw Workspace!
          if (attached.length > 0 && (!raw || /^(?:file|upload|tailieu|nap|luu|day|teach)\b/i.test(raw))) {
            const results = [];
            for (const f of attached) {
              const { stdout } = await runFanpageCli(appDir, ["import-file", "--path", f.path, "--name", f.name]);
              const r = JSON.parse(stdout);
              results.push(`• \`${r.file}\` (${r.chars} ký tự) → \`${r.saved_path}\``);
            }
            return {
              text:
                `📥 ĐÃ BÓC TÁCH & LƯU ${results.length} TỆP VÀO OPENCLAW WORKSPACE!\n` +
                results.join("\n") +
                "\n✅ AI của Fanpage sẽ áp dụng ngay từ câu hỏi tiếp theo.",
            };
          }

          const match = /^([a-zA-Z0-9_-]+)(?:\s+([\s\S]*))?$/.exec(raw);
          const sub = (match?.[1] || "status").toLowerCase();
          const rest = (match?.[2] || "").trim();

          // Auto-detect bare Google Docs/Sheets URL pasted right after /fanpage
          if (/^https?:\/\/docs\.google\.com\/(?:document|spreadsheets)\/d\//i.test(raw)) {
            const { stdout } = await runFanpageCli(appDir, ["sync-doc", "--url", raw.split(/\s+/)[0]]);
            const res = JSON.parse(stdout);
            return {
              text:
                `📄 ĐÃ ĐỒNG BỘ GOOGLE ${res.kind === "sheet" ? "SHEET" : "DOCS"} VÀO OPENCLAW WORKSPACE!\n` +
                `• Số dòng nội dung đã nạp: ${res.rows_count}\n` +
                `• Lưu tại Workspace: \`${res.saved_path}\`\n` +
                "• Tự động làm mới nền mỗi 5 phút khi anh/nhân viên sửa trên Google Docs.",
            };
          }

          // Auto-detect bare Website / Landing Page URL pasted right after /fanpage
          if (/^https?:\/\/[^\s/$.?#].[^\s]*$/i.test(raw)) {
            const { stdout } = await runFanpageCli(appDir, ["crawl-web", "--url", raw.split(/\s+/)[0]]);
            const res = JSON.parse(stdout);
            const pageList = (res.urls || []).map((u, i) => `  ${i + 1}. ${u}`).join("\n");
            return {
              text:
                `🌐 ĐÃ TỰ ĐỘNG HÚT TRI THỨC TỪ WEBSITE VÀO OPENCLAW WORKSPACE!\n` +
                `• Số trang đã đọc & lọc sạch rác: ${res.pages_crawled} trang (${res.chars} ký tự)\n` +
                `${pageList}\n` +
                `• Lưu tại Workspace: \`${res.saved_path}\``,
            };
          }

          if (!raw || sub === "status" || sub === "trangthai") {
            const { stdout } = await runFanpageCli(appDir, ["status"]);
            return { text: formatStatusMessage(JSON.parse(stdout)) };
          }

          if (sub === "web" || sub === "website" || sub === "url" || sub === "crawl") {
            if (!rest) {
              return {
                text:
                  "🌐 Hút tự động toàn bộ sản phẩm, khóa học, bảng giá & chính sách từ Website / Landing Page:\n" +
                  "`/fanpage web https://tenmien.com` (hoặc `/fanpageweb https://tenmien.com`)",
              };
            }
            const { stdout } = await runFanpageCli(appDir, ["crawl-web", "--url", rest.split(/\s+/)[0]]);
            const res = JSON.parse(stdout);
            const pageList = (res.urls || []).map((u, i) => `  ${i + 1}. ${u}`).join("\n");
            return {
              text:
                `🌐 ĐÃ TỰ ĐỘNG HÚT TRI THỨC TỪ WEBSITE VÀO OPENCLAW WORKSPACE!\n` +
                `• Số trang đã đọc & lọc sạch rác: ${res.pages_crawled} trang (${res.chars} ký tự)\n` +
                `${pageList}\n` +
                `• Tệp lưu trong Workspace: \`${res.saved_path}\`\n` +
                "✅ AI của Fanpage sẽ áp dụng ngay từ câu hỏi tiếp theo!",
            };
          }

          if (sub === "doc" || sub === "docs" || sub === "gdoc" || sub === "sheet" || sub === "gsheet") {
            const { stdout } = await runFanpageCli(appDir, rest ? ["sync-doc", "--url", rest.split(/\s+/)[0]] : ["sync-doc"]);
            const res = JSON.parse(stdout);
            return {
              text:
                `📄 ĐÃ ĐỒNG BỘ GOOGLE ${res.kind === "sheet" ? "SHEET" : "DOCS"} VÀO OPENCLAW WORKSPACE!\n` +
                `• Số dòng nội dung đã nạp: ${res.rows_count}${res.extracted_role ? " (đã cập nhật cả Vai trò Fanpage từ tài liệu)" : ""}\n` +
                `• Tệp lưu trong Workspace: \`${res.saved_path}\`\n` +
                "• Hệ thống tự động cập nhật nền mỗi 5 phút khi Google Docs thay đổi.",
            };
          }

          if (sub === "file" || sub === "upload" || sub === "import") {
            if (!rest) {
              return {
                text:
                  "📤 Cách nạp file tài liệu vào OpenClaw Workspace:\n" +
                  "• Cách 1: Đính kèm thẳng file `.docx`, `.xlsx`, `.csv`, `.pdf`, `.txt`, `.md` trên Telegram kèm chú thích `/fanpage`\n" +
                  "• Cách 2: `/fanpage file <đường_dẫn_file_trên_máy>`",
              };
            }
            const cleanPath = rest.replace(/^["']|["']$/g, "");
            const { stdout } = await runFanpageCli(appDir, ["import-file", "--path", cleanPath]);
            const res = JSON.parse(stdout);
            return {
              text:
                `📥 Đã nạp tệp "${res.source_file}" vào OpenClaw Workspace!\n` +
                `• Tệp tri thức: \`${res.file}\` (${res.chars} ký tự)\n` +
                `• Đường dẫn Workspace: \`${res.saved_path}\``,
            };
          }

          if (sub === "vaitro" || sub === "role" || sub === "chucnang") {
            if (!rest) {
              return {
                text:
                  "🎯 Đặt chức năng / vai trò riêng cho Fanpage hiện tại:\n" +
                  "• `/fanpage vaitro khoa-hoc` — Tư vấn đào tạo & lộ trình khóa học\n" +
                  "• `/fanpage vaitro ban-hang` — Tư vấn sản phẩm & chốt đơn\n" +
                  "• `/fanpage vaitro dat-lich` — Đặt lịch hẹn Phòng khám / Spa / Dịch vụ\n" +
                  "• `/fanpage vaitro cskh` — CSKH & Hỗ trợ kỹ thuật\n" +
                  "• Hoặc mô tả tự do: `/fanpage vaitro Bạn là cố vấn tuyển sinh của trung tâm...`",
              };
            }
            const { stdout } = await runFanpageCli(appDir, ["set-role", "--role", rest]);
            const res = JSON.parse(stdout);
            return {
              text:
                `🎯 Đã cập nhật vai trò riêng cho Fanpage **${res.page_name}**!\n` +
                `• Chế độ vai trò: ${res.role_label}\n` +
                `• Đã lưu hồ sơ vào Workspace: \`${res.knowledge_dir}\``,
            };
          }

          if (sub === "kienthuc" || sub === "list" || sub === "kb" || sub === "workspace") {
            if (rest && sub === "kienthuc") {
              // Backward-compatible: `/fanpage kienthuc Tiêu đề: Nội dung` still teaches knowledge!
              const sepIdx = rest.indexOf(":");
              const title = sepIdx > 0 ? rest.slice(0, sepIdx).trim() : "Cập nhật từ Telegram";
              const content = sepIdx > 0 ? rest.slice(sepIdx + 1).trim() : rest;
              const { stdout } = await runFanpageCli(appDir, ["add-knowledge", "--title", title, "--content", content]);
              const res = JSON.parse(stdout);
              return {
                text:
                  `📚 Đã lưu vào OpenClaw Workspace (\`${res.file}\`): "${res.title}"!\n` +
                  `• Đường dẫn Workspace: \`${res.saved_path}\``,
              };
            }
            const { stdout } = await runFanpageCli(appDir, ["list-knowledge"]);
            const res = JSON.parse(stdout);
            const flist = (res.files || [])
              .map((f, idx) => `  ${idx + 1}. \`${f.name}\` (${f.size} bytes)`)
              .join("\n");
            return {
              text:
                `📂 KHO TRI THỨC FANPAGE TRONG OPENCLAW WORKSPACE\n` +
                `• Fanpage: ${res.page_name} (${res.page_id || "default"})\n` +
                `• Vai trò: ${res.role_label}\n` +
                `• Thư mục Workspace: \`${res.knowledge_dir}\`\n` +
                (res.knowledge_sheet_url ? `• Google Sheet/Docs: ${res.knowledge_sheet_url}\n` : "") +
                `• Tệp đang có (${(res.files || []).length}):\n${flist || "  (chưa có tệp)"}`,
            };
          }

          if (sub === "token" || sub === "connect" || sub === "ketnoi") {
            if (!rest) {
              return {
                text: "👉 Cú pháp: `/fanpage token <mã_EAA...>`\n(Chỉ cần dán đúng 1 mã Access Token từ Meta Graph API Explorer, hệ thống sẽ tự nhận diện Page ID và tạo thư mục tri thức riêng trong Workspace).",
              };
            }
            const parts = rest.split(/\s+/);
            const tok = parts[0].trim();
            const pageId = parts[1] ? parts[1].trim() : "";
            const cliArgs = ["connect-token"];
            if (pageId) cliArgs.push("--page-id", pageId);
            const { stdout } = await runFanpageCli(appDir, cliArgs, { FANPAGE_CONNECT_TOKEN: tok });
            const res = JSON.parse(stdout);
            if (res.mode === "connected") {
              return {
                text:
                  `✅ Đã kết nối thành công Fanpage: ${res.page_name} (ID: ${res.page_id})!\n` +
                  "• Kho tri thức riêng của Fanpage này đã sẵn sàng trong OpenClaw Workspace.\n" +
                  "• Gõ `/fanpage dryrun` để quét thử, `/fanpage sheet <link>` để gắn Google Sheet, hoặc `/fanpage live` để bật trả lời thật!",
              };
            }
            const listTxt = (res.pages || [])
              .map((p) => `  ${p.index}. ${p.page_name} (ID: ${p.page_id})`)
              .join("\n");
            return {
              text:
                `🔎 Token của anh quản lý ${(res.pages || []).length} Fanpage:\n${listTxt}\n\n` +
                "👉 Gõ `/fanpage chon <số thứ tự hoặc Page ID>` (ví dụ: `/fanpage chon 1`) để chọn Fanpage cần chăm sóc nhé!",
            };
          }

          if (sub === "chon" || sub === "page" || sub === "select") {
            if (!rest) {
              return { text: "👉 Vui lòng nhập số thứ tự hoặc Page ID, ví dụ: `/fanpage chon 1`" };
            }
            const { stdout } = await runFanpageCli(appDir, ["connect-token", "--page-id", rest.split(/\s+/)[0]]);
            const res = JSON.parse(stdout);
            if (res.mode === "connected") {
              return {
                text:
                  `✅ Đã chuyển sang Fanpage: ${res.page_name} (ID: ${res.page_id})!\n` +
                  "• Hệ thống đã tự động nạp Vai trò & Kho tri thức riêng của Fanpage này trong OpenClaw Workspace.",
              };
            }
            return { text: "⚠️ Không tìm thấy Fanpage khớp với lựa chọn. Anh kiểm tra lại số thứ tự hoặc Page ID nhé." };
          }

          if (sub === "check" || sub === "kiemtra") {
            const { stdout } = await runFanpageCli(appDir, ["check"]);
            const res = JSON.parse(stdout);
            return { text: `✅ Kết nối Meta Graph API hợp lệ!\n• Fanpage: ${res.page_name} (ID: ${res.page_id})` };
          }

          if (sub === "dryrun" || sub === "dry-run" || sub === "test" || sub === "quet") {
            const { stdout } = await runFanpageCli(appDir, ["run-once", "--dry-run"]);
            const res = JSON.parse(stdout);
            return {
              text:
                "🧪 KẾT QUẢ QUÉT THỬ (DRY-RUN — Chưa gửi công khai lên Facebook):\n" +
                `• Bình luận nháp: ${res.comments_dry_run ?? 0} · Inbox nháp: ${res.inbox_dry_run ?? 0}\n` +
                `• Đang nhường nhân viên: ${res.inbox_paused ?? 0} · Lỗi: ${res.errors ?? 0}\n` +
                "👉 Gõ `/fanpage live` khi anh muốn bật tự động trả lời thật lên Fanpage!",
            };
          }

          if (sub === "live" || sub === "bat" || sub === "start" || sub === "activate") {
            const { stdout } = await runFanpageCli(appDir, ["activate"]);
            const res = JSON.parse(stdout);
            return {
              text:
                `🟢 ĐÃ BẬT CHẾ ĐỘ TRẢ LỜI TỰ ĐỘNG THẬT (LIVE)!\n` +
                `• Fanpage: ${res.page_name || "Đã kích hoạt"}${res.page_id ? ` (ID: ${res.page_id})` : ""}\n` +
                `• Worker chạy nền: ${res.worker?.running || res.worker?.alive ? `Đang chạy (PID ${res.worker.pid})` : "Đã kích hoạt"}\n` +
                "• Khi anh hoặc nhân viên trực tiếp nhắn trả lời khách trên Page, AI sẽ tự động nhường 60 phút.",
            };
          }

          if (sub === "pause" || sub === "tat" || sub === "dung" || sub === "stop") {
            await runFanpageCli(appDir, ["pause"]);
            return { text: "⏸️ Đã tạm dừng tự động trả lời Fanpage. Khi cần bật lại, anh gõ `/fanpage live` nhé!" };
          }

          if (sub === "unpause" || sub === "go" || sub === "resume-thread") {
            if (!rest) return { text: "👉 Cú pháp: `/fanpage unpause <mã_hội_thoại>`" };
            await runFanpageCli(appDir, ["unpause-thread", rest.split(/\s+/)[0]]);
            return { text: `✅ Đã gỡ tạm dừng cho hội thoại \`${rest.split(/\s+/)[0]}\`, AI sẽ tiếp tục hỗ trợ khách này.` };
          }

          if (sub === "report" || sub === "baocao") {
            const { stdout } = await runFanpageCli(appDir, ["report"]);
            const res = JSON.parse(stdout);
            const s = res.summary || {};
            const custLines = (res.customers || [])
              .slice(0, 10)
              .map(
                (c, i) =>
                  `  ${i + 1}. ${c.customer_name} (${(c.channels || []).join("+")}, ${c.turns} câu${
                    c.phones && c.phones.length ? ` · 📞 ${c.phones.join(", ")}` : ""
                  }): "${c.last_question}"`
              )
              .join("\n");
            const gapLines = (s.knowledge_gaps || [])
              .slice(0, 5)
              .map((g) => `  • [${g.channel}] "${g.question}"`)
              .join("\n");
            const mediaList = res.csv_path && fs.existsSync(res.csv_path) ? [res.csv_path] : undefined;
            return {
              text:
                `📊 BÁO CÁO FANPAGE THEO KHÁCH HÀNG (${res.report_date || s.report_date || ""}):\n` +
                `• Tổng khách độc lập: ${s.unique_customers ?? 0} khách (Để lại SĐT: ${s.hot_leads_count ?? 0})\n` +
                `• Bình luận đã trả lời: ${s.comments_replied ?? 0} · Inbox đã trả lời: ${s.inbox_replied ?? 0} · Nhường nhân viên: ${s.human_takeovers ?? 0}\n\n` +
                `👥 Chi tiết từng khách hàng:\n${custLines || "  (Chưa có khách tương tác hôm nay)"}\n` +
                (gapLines ? `\n❓ Câu hỏi mới cần bổ sung tri thức (${s.knowledge_gaps_count ?? 0}):\n${gapLines}\n` : "") +
                `\n📎 Đã xuất file Excel chi tiết tại: \`${res.csv_path || ""}\``,
              ...(mediaList ? { media: mediaList } : {}),
            };
          }

          if (sub === "day" || sub === "teach" || sub === "faq" || sub === "luu") {
            if (!rest) {
              return {
                text: "👉 Cú pháp dạy & lưu tri thức trực tiếp vào OpenClaw Workspace:\n`/fanpage day Lộ trình học: Khóa Python cơ bản 4 tuần, kèm 1-1 thực chiến`",
              };
            }
            const sepIdx = rest.indexOf(":");
            const title = sepIdx > 0 ? rest.slice(0, sepIdx).trim() : "Cập nhật từ Telegram";
            const content = sepIdx > 0 ? rest.slice(sepIdx + 1).trim() : rest;
            const { stdout } = await runFanpageCli(appDir, ["add-knowledge", "--title", title, "--content", content]);
            const res = JSON.parse(stdout);
            return {
              text:
                `📚 ĐÃ LƯU TRI THỨC VÀO OPENCLAW WORKSPACE!\n` +
                `• Tiêu đề: "${res.title}"\n` +
                `• Đường dẫn Workspace: \`${res.saved_path}\`\n` +
                "• AI của Fanpage sẽ áp dụng ngay từ bình luận / tin nhắn tiếp theo.",
            };
          }

          if (sub === "cauhinh" || sub === "config" || sub === "setting" || sub === "settings") {
            if (!rest) {
              const { stdout } = await runFanpageCli(appDir, ["status"]);
              const st = JSON.parse(stdout);
              const b = (v) => (v === false ? "TẮT" : "BẬT");
              return {
                text:
                  "⚙️ CẤU HÌNH CHĂM SÓC FANPAGE AI (Đổi trực tiếp trên Telegram, không cần mở Web):\n" +
                  `• Trí nhớ Khách quen: ${b(st.returning_customer_memory)} (\`/fanpage cauhinh nho-khach on|off\`)\n` +
                  `• Phanh cảm xúc khi khách bức xúc: ${b(st.mood_guard_enabled)} (\`/fanpage cauhinh cam-xuc on|off\`)\n` +
                  `• Tự thả Like bình luận: ${b(st.auto_like_comments)} (\`/fanpage cauhinh like on|off\`)\n` +
                  `• Báo nóng SĐT về Telegram: ${b(st.hot_lead_telegram_alert)} (\`/fanpage cauhinh bao-sdt on|off\`)\n` +
                  `• Tự ẩn bình luận chứa SĐT: ${st.hide_phone_comments ? "BẬT" : "TẮT"} (\`/fanpage cauhinh an-sdt on|off\`)\n` +
                  `• Câu xin lỗi khéo: "${st.mood_apology_reply || ""}"\n` +
                  "  👉 Đổi câu xin lỗi: `/fanpage cauhinh xin-loi Dạ bên em xin lỗi {name}...` (hoặc nhắn tự nhiên cho bot!)",
              };
            }
            const mCfg = /^([a-zA-Z0-9_-]+)\s+([\s\S]+)$/.exec(rest);
            if (!mCfg) {
              return { text: "👉 Gõ `/fanpage cauhinh` để xem cú pháp bật/tắt hoặc nhắn tự nhiên cho bot (VD: *Tắt thả like bình luận giúp anh*)." };
            }
            const k = mCfg[1].toLowerCase();
            const val = mCfg[2].trim();
            const flagMap = {
              "nho-khach": "--memory",
              "memory": "--memory",
              "cam-xuc": "--mood-guard",
              "mood": "--mood-guard",
              "like": "--auto-like",
              "bao-sdt": "--hot-lead",
              "an-sdt": "--hide-phone",
              "xin-loi": "--apology",
              "apology": "--apology",
            };
            if (!flagMap[k]) {
              return { text: "❓ Tùy chọn chưa đúng. Dùng: `nho-khach`, `cam-xuc`, `like`, `bao-sdt`, `an-sdt`, hoặc `xin-loi`." };
            }
            const { stdout } = await runFanpageCli(appDir, ["configure", flagMap[k], val]);
            const res = JSON.parse(stdout);
            return {
              text:
                "✅ ĐÃ CẬP NHẬT CẤU HÌNH FANPAGE TRÊN TELEGRAM!\n" +
                `• Trí nhớ Khách quen: ${res.returning_customer_memory ? "BẬT" : "TẮT"}\n` +
                `• Phanh cảm xúc: ${res.mood_guard_enabled ? "BẬT" : "TẮT"}\n` +
                `• Tự thả Like: ${res.auto_like_comments ? "BẬT" : "TẮT"}\n` +
                `• Báo nóng SĐT: ${res.hot_lead_telegram_alert ? "BẬT" : "TẮT"}\n` +
                `• Tự ẩn SĐT bình luận: ${res.hide_phone_comments ? "BẬT" : "TẮT"}`,
            };
          }

          return {
            text:
              `❓ Không nhận ra lệnh phụ \`${sub}\`.\n` +
              "Gõ `/fanpage` để xem trạng thái & bảng lệnh (`web`, `doc`, `day`, `file`, `vaitro`, `cauhinh`, `kienthuc`, `dryrun`, `live`, `pause`, `report`).",
          };
        } catch (err) {
          const msg = String(err?.stderr || err?.stdout || err?.message || err)
            .replace(/EAA[A-Za-z0-9]+/g, "EAA***")
            .trim()
            .slice(0, 340);
          return { text: `❌ Lỗi thực thi Chăm Sóc Fanpage AI: ${msg}` };
        }
      },
    });
  }
}

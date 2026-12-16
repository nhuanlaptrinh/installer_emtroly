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
  const local = process.env.LOCALAPPDATA || process.env.HOME || "";
  return path.join(local, "EmTroLy", "Apps", "fanpage-auto-reply");
}

function resolvePythonBin() {
  if (process.env.PYTHON && fs.existsSync(process.env.PYTHON)) return process.env.PYTHON;
  const local = process.env.LOCALAPPDATA || "";
  const candidates = [
    path.join(local, "Programs", "Python", "Python312", "python.exe"),
    path.join(local, "Programs", "Python", "Python311", "python.exe"),
    path.join(local, "MemberInstaller", "dependencies", "python", "python.exe"),
  ];
  for (const cand of candidates) {
    if (cand && fs.existsSync(cand)) return cand;
  }
  return process.platform === "win32" ? "python" : "python3";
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

  const workerAlive = Boolean(st?.worker?.alive);
  const today = st?.today || {};
  const dashUrl = st?.dashboard_url || "http://127.0.0.1:8825";

  const lines = [
    "💬 CHĂM SÓC FANPAGE AI — TRẠNG THÁI HIỆN TẠI",
    `• Fanpage: ${pageLabel}`,
    `• Chế độ: ${modeLabel}`,
    `• Tự trả lời: Bình luận ${st?.auto_reply_comments ? "BẬT" : "TẮT"} · Inbox Messenger ${st?.auto_reply_inbox ? "BẬT" : "TẮT"}`,
    `• Worker chạy nền: ${workerAlive ? `Đang chạy (PID ${st.worker.pid})` : "Đang nghỉ"}`,
    `• Kho tri thức AI: ${st?.knowledge_files ?? 1} tài liệu · Nhường nhân viên 60p: ${st?.active_pauses ?? 0} hội thoại`,
    `• Hôm nay (${today.date || "hiện tại"}): ${today.comments ?? 0} bình luận · ${today.messages ?? 0} inbox · Đã phản hồi ${today.replied ?? 0} (${today.dry_run_drafts ?? 0} bản nháp)`,
    `• Bảng điều khiển trên máy: ${dashUrl}`,
    "",
    "⚡ Lệnh điều khiển nhanh ngay trên Telegram:",
    "• `/fanpage token <mã_EAA...>` — Dán 1 mã Token duy nhất để tự kết nối Fanpage",
    "• `/fanpage check` — Kiểm tra kết nối Token với Facebook",
    "• `/fanpage dryrun` — Quét thử 1 lượt xem nháp câu trả lời AI",
    "• `/fanpage live` — Bật tự động trả lời thật + chạy nền 24/7",
    "• `/fanpage pause` — Tạm dừng tự trả lời",
    "• `/fanpage day <chủ đề>: <nội dung>` — Dạy thêm bảng giá / FAQ mới cho AI",
    "• `/fanpage report` — Xuất báo cáo chi tiết hôm nay",
    "• `/fanpage open` — Mở Bảng điều khiển Web trên máy tính",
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

export default function register(api) {
  for (const cmdName of ["fanpage", "cskh"]) {
    api.registerCommand({
      name: cmdName,
      description: "Chăm Sóc Fanpage AI (tự trả lời bình luận, inbox & báo cáo hằng ngày)",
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
        const match = /^([a-zA-Z0-9_-]+)(?:\s+([\s\S]*))?$/.exec(raw);
        const sub = (match?.[1] || "status").toLowerCase();
        const rest = (match?.[2] || "").trim();

        try {
          if (!raw || sub === "status" || sub === "trangthai") {
            const { stdout } = await runFanpageCli(appDir, ["status"]);
            return { text: formatStatusMessage(JSON.parse(stdout)) };
          }

          if (sub === "token" || sub === "connect" || sub === "ketnoi") {
            if (!rest) {
              return {
                text: "👉 Cú pháp: `/fanpage token <mã_EAA...>`\n(Chỉ cần dán đúng 1 mã Access Token từ Meta Graph API Explorer, hệ thống sẽ tự nhận diện Page ID và tên Fanpage).",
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
                  "• Hiện đang ở chế độ an toàn (Xem trước / Tạm dừng).\n" +
                  "• Gõ `/fanpage dryrun` để quét thử 1 lượt, hoặc `/fanpage live` để bật tự động trả lời thật ngay!",
              };
            }
            const listTxt = (res.pages || [])
              .map((p) => `  ${p.index}. ${p.page_name} (ID: ${p.page_id})`)
              .join("\n");
            return {
              text:
                `🔎 Token của anh quản lý ${(res.pages || []).length} Fanpage:\n${listTxt}\n\n` +
                "👉 Gõ `/fanpage chon <số thứ tự hoặc Page ID>` (ví dụ: `/fanpage chon 1`) để chốt Fanpage cần chăm sóc nhé!",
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
                  `✅ Đã chọn & kết nối Fanpage: ${res.page_name} (ID: ${res.page_id})!\n` +
                  "• Gõ `/fanpage dryrun` để quét thử hoặc `/fanpage live` để bật tự động trả lời thật.",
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
                `• Bình luận mới phát hiện: ${res.comments_processed ?? 0}\n` +
                `• Tin nhắn Inbox mới phát hiện: ${res.messages_processed ?? 0}\n` +
                `• Bản nháp AI đã soạn: ${res.replied ?? 0} · Đang nhường nhân viên: ${res.skipped_paused ?? 0}\n` +
                (res.auto_discovered_page ? `• Tự nhận diện Page: ${res.auto_discovered_page}\n` : "") +
                "👉 Xem chi tiết câu nháp tại http://127.0.0.1:8825 hoặc gõ `/fanpage live` để bật trả lời thật!",
            };
          }

          if (sub === "live" || sub === "bat" || sub === "start" || sub === "activate") {
            const { stdout } = await runFanpageCli(appDir, ["activate"]);
            const res = JSON.parse(stdout);
            return {
              text:
                `🟢 ĐÃ BẬT CHẾ ĐỘ TRẢ LỜI TỰ ĐỘNG THẬT (LIVE)!\n` +
                `• Fanpage: ${res.page_name || "Đã kích hoạt"}${res.page_id ? ` (ID: ${res.page_id})` : ""}\n` +
                `• Worker chạy nền: ${res.worker?.alive ? `Đang chạy (PID ${res.worker.pid})` : "Đã kích hoạt"}\n` +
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
            return {
              text:
                `📊 BÁO CÁO FANPAGE NGÀY ${res.report_date || ""}:\n` +
                `• Tổng tương tác xử lý: ${s.total_events ?? 0} (Bình luận: ${s.comments ?? 0} · Inbox: ${s.inbox_messages ?? 0})\n` +
                `• AI đã trả lời: ${s.replied ?? 0} · Bản nháp Dry-Run: ${s.dry_run ?? 0} · Nhường nhân viên: ${s.paused_skips ?? 0}\n` +
                `• File báo cáo Markdown: ${res.markdown_path || ""}\n` +
                `• File báo cáo CSV (Excel): ${res.csv_path || ""}`,
            };
          }

          if (sub === "day" || sub === "teach" || sub === "faq" || sub === "kienthuc") {
            if (!rest) {
              return {
                text: "👉 Cú pháp dạy thêm kiến thức cho AI Fanpage:\n`/fanpage day Bảng giá dịch vụ: Gói Cơ bản 299k, Gói Pro 599k, hỗ trợ 8h-22h`",
              };
            }
            const sepIdx = rest.indexOf(":");
            const title = sepIdx > 0 ? rest.slice(0, sepIdx).trim() : "Cập nhật từ Telegram";
            const content = sepIdx > 0 ? rest.slice(sepIdx + 1).trim() : rest;
            const { stdout } = await runFanpageCli(appDir, ["add-knowledge", "--title", title, "--content", content]);
            const res = JSON.parse(stdout);
            return {
              text: `📚 Đã lưu vào kho tri thức Fanpage (${res.file}): "${res.title}"!\nAI sẽ áp dụng ngay từ bình luận / tin nhắn tiếp theo.`,
            };
          }

          if (sub === "open" || sub === "mo" || sub === "dashboard" || sub === "web") {
            const py = resolvePythonBin();
            const instScript = path.join(appDir, "..", "..", "..", "EmTroLyUI", "modules", "facebook-fanpage-auto-reply", "installer", "install_fanpage_auto_reply.py");
            if (fs.existsSync(instScript)) {
              spawn(py, ["-X", "utf8", instScript, "--open-only"], { detached: true, stdio: "ignore", windowsHide: true }).unref();
            } else if (process.platform === "win32") {
              const ps1 = path.join(appDir, "launch-dashboard.ps1");
              spawn("powershell.exe", ["-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ps1], {
                detached: true,
                stdio: "ignore",
                windowsHide: true,
              }).unref();
            }
            return { text: "🌐 Đang mở Bảng điều khiển Chăm Sóc Fanpage AI trên máy tính tại: http://127.0.0.1:8825" };
          }

          return {
            text:
              `❓ Không nhận ra lệnh phụ \`${sub}\`.\n` +
              "Gõ `/fanpage` để xem trạng thái & bảng lệnh (`token`, `check`, `dryrun`, `live`, `pause`, `day`, `report`, `open`).",
          };
        } catch (err) {
          const msg = String(err?.stderr || err?.stdout || err?.message || err)
            .replace(/EAA[A-Za-z0-9]+/g, "EAA***")
            .trim()
            .slice(0, 320);
          return { text: `❌ Lỗi thực thi Chăm Sóc Fanpage AI: ${msg}` };
        }
      },
    });
  }
}

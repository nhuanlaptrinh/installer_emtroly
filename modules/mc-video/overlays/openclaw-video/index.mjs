import { execFile, spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { access, mkdir, open, readFile, readdir, realpath, rename, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { setTimeout as wait } from "node:timers/promises";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { MAX_BRIEF, MAX_SCRIPT, plain, splitGenerationRequest } from "./generation-request.mjs";
import {
  classifyContextualIntent,
  getInstantTurnMedia,
  isBotRenderedMediaPath,
  markMediaEntriesConsumed,
  noteInstantTurnMedia,
  parseMediaDownloadFailure,
  readUnifiedSession,
  recordInboundTurn,
  resolveMediaPath,
  shouldConsultAiRouter,
  stripReplyAndMediaTags,
  updateUnifiedSession,
} from "./ai-context-router.mjs";

const execFileAsync = promisify(execFile);

const MIB = 1024 ** 2;
const FILE_LIMIT = 49 * MIB;
const ATTACH_TTL = 45 * 60 * 1000;
const DELIVERY_TTL = 2 * 60 * 60 * 1000;
const APPROVAL_TTL = 2 * 60 * 60 * 1000;
const ID = /^[0-9a-f]{32}$/;
const PENDING = /^([0-9a-f]{64})\.([0-9a-f]{32})(\.storyboard)?\.pending$/;
const tgId = (v) => /^(?:telegram:)?(?:user:|direct:)?([1-9]\d*)$/.exec(String(v ?? "").trim())?.[1];
const tgGroupId = (v) => /^(?:telegram:)?(?:group:|channel:)?(-[1-9]\d*)(?:$|:)/i.exec(String(v ?? "").trim())?.[1];
const KEEP_ORIGINAL = /\b(?:giu (?:nguyen )?(?:giong|tieng)(?: noi)? goc|giu (?:nguyen )?nguoi (?:that|dan) trong clip)\b/;
const REUSE_PREV_CLIP = /\b(?:dung\s+lai|lay\s+lai|giu\s+lai|su\s+dung\s+lai)\s+(?:video|clip)\b/;
const FORCE_AI_PRESENTER =
  /\b(?:(?:mc|nguoi\s+dan)\s+(?:ao|ai)|avatar(?:\s+ai)?|khau\s+hinh|nhep\s+moi|thay\s+bang\s+(?:mc|nguoi\s+dan)|dung\s+(?:mc|nguoi\s+dan)\s+(?:ao|ai)|tao\s+(?:mot\s+)?(?:nguoi\s+dan|mc)(?:\s+(?:ao|ai))?\s+moi|khong\s+(?:giu|dung|lay)\s+(?:nguoi\s+that|giong\s+goc)|viet\s+lai\s+(?:day\s+du\s+)?loi\s+thoai|soan\s+(?:va\s+gui\s+lai\s+)?loi\s+thoai)\b/;

const help =
  "🎙️ Video Người Dẫn AI — Viết tắt: mcvideo · vdmc · videomc · mc · nguoidan (gõ thẳng hoặc thêm / đều được)\n" +
  "• Hậu kỳ Video tự quay (Ưu tiên #1 khi vừa gửi clip mới): Gửi video tự quay vào Telegram rồi nhắn: mcvideo → tự lọc ồn Studio -16 LUFS, cắt khoảng lặng, chèn thẻ kính mờ & phụ đề Karaoke!\n" +
  "• Tạo MC khẩu hình AI (Ditto + Giọng Quang Huy): mcvideo 20s chia sẻ 3 mẹo làm việc hiệu quả với AI\n" +
  "• Duyệt tự nhiên: “A duyệt nhé”, “Rút gọn câu 2 rồi làm luôn”, “Xong chưa em?”, hoặc gõ vdh / videongan để đổi ứng dụng.";

function configuredOwnerIds(config, accountId, entryCfg) {
  const explicit = Array.isArray(entryCfg?.ownerIds) ? entryCfg.ownerIds.map(tgId).filter(Boolean) : [];
  if (explicit.length > 0) return [...new Set(explicit)];
  const telegram = config?.channels?.telegram;
  const account = telegram?.accounts?.[accountId];
  const allow = account?.allowFrom ?? telegram?.allowFrom ?? [];
  const allowIds = allow.map(tgId).filter(Boolean);
  if (allowIds.length > 0) return [...new Set(allowIds)];
  const allowlist = (account?.dmPolicy ?? telegram?.dmPolicy) === "allowlist";
  return [
    ...new Set(
      (config?.commands?.ownerAllowFrom ?? [])
        .map(tgId)
        .filter((id) => id && (!allowlist || !allow.length || allow.some((value) => value === "*" || tgId(value) === id)))
    ),
  ];
}

function configuredGroupIds(config, accountId, entryCfg) {
  if (Array.isArray(entryCfg?.groupIds) && (entryCfg.groupIds.length > 0 || entryCfg?.customAccess === true)) {
    return [...new Set(entryCfg.groupIds.map(tgGroupId).filter(Boolean))];
  }
  const telegram = config?.channels?.telegram;
  const account = telegram?.accounts?.[accountId];
  const groupsObj = account?.groups ?? telegram?.groups ?? {};
  return [...new Set(Object.keys(groupsObj).map(tgGroupId).filter(Boolean))];
}

function resolveAuthorizedTarget(ctx, event, config, accountId, entryCfg) {
  const ch = ctx?.channelId ?? ctx?.channel ?? event?.channel;
  const acc = ctx?.accountId ?? event?.accountId;
  if (ch !== "telegram" || (acc && acc !== accountId)) return;
  const sessionKey = String(ctx?.sessionKey ?? event?.sessionKey ?? "");
  const routeCandidates = [
    ctx?.conversationId,
    event?.conversationId,
    event?.metadata?.groupId,
    ctx?.to,
    event?.metadata?.to,
    ctx?.from,
    event?.from,
  ]
    .filter(Boolean)
    .map(String);

  let groupChatId = /:telegram:(?:group|channel):(-[1-9]\d*)(?:$|:)/i.exec(sessionKey)?.[1] || "";
  if (!groupChatId) {
    for (const r of routeCandidates) {
      const m = tgGroupId(r);
      if (m) {
        groupChatId = m;
        break;
      }
    }
  }
  if (groupChatId || event?.isGroup === true) {
    if (!groupChatId) return;
    const allowedGroups = configuredGroupIds(config, accountId, entryCfg);
    if (allowedGroups.includes(groupChatId)) {
      return groupChatId;
    }
    return;
  }

  const sender = tgId(ctx?.senderId ?? event?.senderId ?? ctx?.from ?? event?.from);
  if (!sender) return;
  const allowedOwners = configuredOwnerIds(config, accountId, entryCfg);
  if (!allowedOwners.includes(sender)) return;
  if (/:telegram:(?:group|channel):/i.test(sessionKey)) return;
  const directSession = /:telegram:direct:([1-9]\d*)(?:$|:)/i.exec(sessionKey)?.[1];
  if (routeCandidates.some((route) => tgId(route) === sender) || directSession === sender || !routeCandidates.length) {
    return sender;
  }
}

function editorRequest(port, route, init = {}) {
  const { timeout = 10000, ...options } = init;
  return fetch(`http://127.0.0.1:${port}${route}`, { redirect: "error", ...options, signal: AbortSignal.timeout(timeout) });
}

async function jsonRequest(port, route, init) {
  const r = await editorRequest(port, route, init);
  const data = await r.json();
  if (!r.ok) {
    throw Object.assign(
      new Error(typeof data.error === "string" ? data.error.slice(0, 280) : "Trình dựng Video Người Dẫn AI không xử lý được yêu cầu."),
      { status: r.status }
    );
  }
  return data;
}

function post(port, route, body, format = "application/json") {
  return jsonRequest(port, route, {
    method: "POST",
    headers: { "Content-Type": format, "X-PBAI-Editor": "1" },
    body: format === "application/json" ? JSON.stringify(body) : body,
    timeout: format === "application/json" ? 18000 : 180000,
  });
}

function editorStarter(dir, port, logger) {
  async function resolveEditorRuntime() {
    const candidates = [dir, path.join(dir, "raw-editor")];
    for (const candidate of candidates) {
      const python = path.join(candidate, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
      const entry = path.join(candidate, "server.py");
      try {
        await Promise.all([access(python), access(entry)]);
        return { candidate, python, entry };
      } catch {
        // Try the app-root/raw-editor layout used by older installations.
      }
    }
    throw new Error("Chưa tìm thấy bản cài Video Người Dẫn AI trong Kho ứng dụng.");
  }

  let pending;
  async function probe() {
    let res;
    try {
      res = await editorRequest(port, "/api/health", { timeout: 700 });
    } catch {
      return false;
    }
    const data = await res.json().catch(() => null);
    if (!res.ok || data?.service !== "phongbanai-raw-editor" || data?.generation !== true) {
      throw new Error(`Cổng ${port} đang dùng bởi phiên bản khác.`);
    }
    return true;
  }
  return async () => {
    if (await probe()) return;
    if (!pending) {
      pending = (async () => {
        const runtime = await resolveEditorRuntime();
        const childEnv = { ...process.env };
        delete childEnv.TOKEN_CODEX_API_KEY;
        const proc = spawn(runtime.python, [runtime.entry, "serve", "--port", String(port)], {
          cwd: runtime.candidate,
          env: childEnv,
          stdio: "ignore",
          windowsHide: true,
          detached: true,
        });
        proc.once("error", () => logger.warn("MC Video: could not start the local video service"));
        proc.unref();
        for (let n = 0; n < 25; n++) {
          await wait(200);
          if (await probe()) return;
          if (proc.exitCode !== null) break;
        }
        throw new Error("Không khởi động được trình dựng Video Người Dẫn AI cục bộ.");
      })().finally(() => {
        pending = undefined;
      });
    }
    await pending;
  };
}

async function readAttachment(root, file, limit) {
  const stateDir = path.dirname(path.dirname(root));
  const resolvedInput = resolveMediaPath(stateDir, file);
  const [base, target] = await Promise.all([realpath(root), realpath(resolvedInput)]).catch(() => []);
  if (!base || !target) throw new Error("Tệp đính kèm đã hết hạn. Anh gửi lại tệp qua Telegram nhé.");
  const relative = path.relative(base, target);
  if (!relative || relative === ".." || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
    throw new Error("Tệp không đến từ kho đính kèm Telegram.");
  }
  const handle = await open(target, "r");
  try {
    const meta = await handle.stat();
    if (!meta.isFile() || !meta.size || meta.size > limit) throw new Error(`Tệp phải nhỏ hơn ${Math.floor(limit / MIB)} MB.`);
    const buffer = Buffer.alloc(meta.size);
    const read = await handle.read(buffer, 0, buffer.length, 0);
    if (read.bytesRead !== buffer.length) throw new Error("Tệp đã thay đổi. Anh gửi lại tệp qua Telegram nhé.");
    return buffer;
  } finally {
    await handle.close();
  }
}

async function latest(location) {
  const data = await readFile(location, "utf8").catch((e) => {
    if (e.code !== "ENOENT") throw e;
    return "";
  });
  return ID.test(data) ? data : null;
}

async function remember(location, job) {
  await mkdir(path.dirname(location), { recursive: true });
  const temp = `${location}.${randomUUID()}.tmp`;
  const file = await open(temp, "wx");
  try {
    try {
      await file.writeFile(job);
    } finally {
      await file.close();
    }
    await rename(temp, location);
  } finally {
    await rm(temp, { force: true });
  }
}

async function exportBuffer(port, job) {
  const r = await editorRequest(port, `/api/projects/${job}/media/export.mp4`, { timeout: 45000 });
  if (!r.ok || !r.headers.get("content-type")?.startsWith("video/mp4")) {
    throw new Error("Chưa đọc được MP4. Anh nhắn “Gửi lại MC Video” để thử lại.");
  }
  const size = Number(r.headers.get("content-length"));
  if (!Number.isSafeInteger(size) || size < 1) throw new Error("Không đọc được kích thước MP4.");
  if (size > FILE_LIMIT) {
    await r.body?.cancel();
    throw Object.assign(new Error("Video Người Dẫn AI đã xong nhưng vượt giới hạn 49 MB của Telegram."), { status: 413 });
  }
  const chunks = [];
  let length = 0;
  for await (const chunk of r.body) {
    length += chunk.length;
    if (length > size) throw new Error("MP4 trả về không đúng kích thước.");
    chunks.push(chunk);
  }
  if (length !== size) throw new Error("Chưa tải đủ MP4. Anh nhắn “Gửi lại MC Video” để thử lại.");
  return Buffer.concat(chunks, length);
}

const progress = {
  script: "đang thiết kế kịch bản & thẻ đồ họa minh họa",
  image: "đang chuẩn bị hình người dẫn",
  voice: "đang tổng hợp giọng đọc Quang Huy",
  animate: "đang dựng khẩu hình MC ảo",
  transcribe: "đang nhận diện lời nói & cắt khoảng lặng từ video tự quay",
  render: "đang kết xuất MP4 Studio Pro Full HD",
};

export default {
  id: "phongbanai-video",
  name: "Video Người Dẫn AI",
  register(api) {
    const accountId = api.pluginConfig?.accountId ?? "emtroly";
    const port = api.pluginConfig?.editorPort ?? 8183;
    const state = api.runtime.state.resolveStateDir();
    const inbound = path.join(state, "media", "inbound");
    const configuredDir = api.pluginConfig?.rawEditorDir ?? api.pluginConfig?.editorDir;
    const dir = configuredDir ?? fileURLToPath(new URL("../raw-editor/", import.meta.url));
    const ensureEditor = editorStarter(dir, port, api.logger);
    const get = (route) => jsonRequest(port, route);
    const submit = (route, body, format) => post(port, route, body, format);
    const attached = new Map();
    const active = new Set();
    const key = (sender) => createHash("sha256").update(`${accountId}:${sender}`).digest("hex");
    const deliveryDir = path.join(state, "phongbanai-video");
    const omDeliveryDir = path.join(state, "openmontage-video");
    const awaitingFile = (sender) => path.join(deliveryDir, `${key(sender)}.awaiting.json`);
    const pendingFile = (sender, job, storyboard = false) =>
      path.join(deliveryDir, `${key(sender)}.${job}${storyboard ? ".storyboard" : ""}.pending`);

    async function readJsonSafe(file) {
      try {
        return JSON.parse((await readFile(file, "utf8")).replace(/^\uFEFF/, ""));
      } catch {
        return null;
      }
    }

    async function getLocalMcApproval(sender) {
      const local = await readJsonSafe(awaitingFile(sender));
      if (!local || Date.now() - Number(local.createdAt ?? 0) > APPROVAL_TTL) return null;
      return local;
    }

    async function setMcApproval(sender, info, draftSummary = "") {
      await mkdir(deliveryDir, { recursive: true });
      const now = Date.now();
      await writeFile(awaitingFile(sender), JSON.stringify({ ...info, createdAt: now }, null, 2), { mode: 0o600 });
      await updateUnifiedSession(state, accountId, sender, (cur) => ({
        activeApp: "mc-video",
        stage: "awaiting_approval",
        storyboardId: info.storyboardId || "",
        topic: info.brief || "",
        draftSummary: String(draftSummary || info.brief || "").slice(0, 1400),
        clips: markMediaEntriesConsumed(cur.clips),
        images: markMediaEntriesConsumed(cur.images),
        lastMediaConsumedAt: now,
        holdForMoreMedia: false,
        handoff: null,
      }));
    }

    async function clearMcApproval(sender) {
      await rm(awaitingFile(sender), { force: true }).catch(() => {});
    }

    function activeAccountId(config) {
      return config?.plugins?.entries?.["phongbanai-video"]?.config?.accountId ?? api.pluginConfig?.accountId ?? accountId;
    }

    function activeEntryConfig(config) {
      return config?.plugins?.entries?.["phongbanai-video"]?.config ?? api.pluginConfig ?? {};
    }

    function currentConfig() {
      const config = api.runtime.config.current();
      const telegram = config.channels?.telegram;
      const entry = config.plugins?.entries?.["phongbanai-video"];
      const effAccount = activeAccountId(config);
      const account = telegram?.accounts?.[effAccount];
      if (
        !telegram ||
        (telegram.accounts && !account) ||
        config.plugins?.enabled === false ||
        entry?.enabled === false ||
        telegram.enabled === false ||
        account?.enabled === false
      ) {
        return;
      }
      return config;
    }

    function ownerIds(config) {
      if (!config) return [];
      const effAcc = activeAccountId(config);
      const entryCfg = activeEntryConfig(config);
      return [...new Set([...configuredOwnerIds(config, effAcc, entryCfg), ...configuredGroupIds(config, effAcc, entryCfg)])];
    }

    async function queueDelivery(sender, job, storyboard = false) {
      await mkdir(deliveryDir, { recursive: true });
      await writeFile(pendingFile(sender, job, storyboard), "", { flag: "wx", mode: 0o600 }).catch((e) => {
        if (e.code !== "EEXIST") throw e;
      });
    }

    function failure(current) {
      return "Không tạo được Video Người Dẫn AI. " + String(current.error ?? "").split("\n", 1)[0].slice(0, 200);
    }

    async function uploadStagedVideos(videoPaths, guard) {
      const projectIds = [];
      for (const vp of videoPaths) {
        const vidBuf = await readAttachment(inbound, vp, FILE_LIMIT).catch(() => null);
        if (!vidBuf) continue;
        const suffix = path.extname(vp).toLowerCase();
        const name = "Video-tu-quay-Telegram" + ([".mp4", ".mov", ".mkv", ".webm", ".m4v"].includes(suffix) ? suffix : ".mp4");
        guard();
        const raw = await submit("/api/projects?name=" + encodeURIComponent(name), vidBuf, "application/octet-stream");
        if (ID.test(raw.id)) projectIds.push(raw.id);
      }
      return projectIds;
    }

    function collectPrioritizedClips(staged, unified, briefNorm) {
      if (FORCE_AI_PRESENTER.test(briefNorm)) return [];
      const lastConsumedAt = Number(unified?.lastMediaConsumedAt || 0);
      const unifiedUnconsumed = (unified?.clips ?? [])
        .filter((c) => !c.consumed && Number(c.addedAt || 0) >= lastConsumedAt)
        .map((c) => resolveMediaPath(state, c.path))
        .filter((p) => p && !isBotRenderedMediaPath(p));
      if (unifiedUnconsumed.length > 0) {
        return [...new Set(unifiedUnconsumed)].slice(0, 12);
      }
      if (REUSE_PREV_CLIP.test(briefNorm)) {
        const unifiedAll = (unified?.clips ?? [])
          .map((c) => resolveMediaPath(state, c.path))
          .filter((p) => p && !isBotRenderedMediaPath(p));
        if (unifiedAll.length > 0) {
          return [...new Set(unifiedAll)].slice(0, 12);
        }
      }
      const now = Date.now();
      const rawPaths = [
        ...(Array.isArray(staged.videos)
          ? staged.videos.filter((x) => x.expires > now && Number(x.addedAt || 0) > lastConsumedAt).map((x) => x.path)
          : []),
        ...(staged.video?.expires > now && Number(staged.video?.addedAt || 0) > lastConsumedAt ? [staged.video.path] : []),
      ]
        .map((p) => resolveMediaPath(state, p))
        .filter((p) => p && !isBotRenderedMediaPath(p));
      return [...new Set(rawPaths)].slice(0, 12);
    }

    async function resolveUnixOpenClawCommand() {
      for (const metaName of ["unix-cli.json", "installer-instance.json"]) {
        const meta = await readJsonSafe(path.join(state, metaName));
        if (!meta || typeof meta !== "object") continue;
        for (const cmdKey of ["command_path", "commandPath", "shim_path"]) {
          const cand = typeof meta[cmdKey] === "string" ? meta[cmdKey].trim() : "";
          if (cand && (await stat(cand).then((s) => s.isFile(), () => false))) {
            return { bin: cand, prefixArgs: [] };
          }
        }
        const nodeBin = typeof meta.node === "string" ? meta.node.trim() : "";
        const cliEntry = typeof (meta.cli_entry ?? meta.cliEntry) === "string" ? String(meta.cli_entry ?? meta.cliEntry).trim() : "";
        if (
          nodeBin &&
          cliEntry &&
          (await stat(nodeBin).then((s) => s.isFile(), () => false)) &&
          (await stat(cliEntry).then((s) => s.isFile(), () => false))
        ) {
          return { bin: nodeBin, prefixArgs: [cliEntry] };
        }
      }
      if (typeof process.argv[1] === "string" && /openclaw\.mjs$/i.test(process.argv[1])) {
        if (await stat(process.argv[1]).then((s) => s.isFile(), () => false)) {
          return { bin: process.execPath, prefixArgs: [process.argv[1]] };
        }
      }
      for (const cand of [
        path.join(process.env.HOME || "", ".local/bin/openclaw"),
        "/usr/local/bin/openclaw",
        "/usr/bin/openclaw",
      ]) {
        if (cand && (await stat(cand).then((s) => s.isFile(), () => false))) {
          return { bin: cand, prefixArgs: [] };
        }
      }
      return { bin: "openclaw", prefixArgs: [] };
    }

    async function sendViaCliFallback(sender, text, mediaBuffer = null, fileTag = "mc") {
      const outDir = path.join(state, "media", "outbound");
      await mkdir(outDir, { recursive: true });
      let stagedMedia = "";
      if (mediaBuffer) {
        stagedMedia = path.join(outDir, `MC-Video-${fileTag}.mp4`);
        await writeFile(stagedMedia, mediaBuffer);
      }
      const effOutAccount = activeAccountId(currentConfig());
      const cliArgs = ["message", "send", "--channel", "telegram", "--account", effOutAccount, "--target", `telegram:${sender}`, "--message", text, "--json"];
      if (stagedMedia) cliArgs.push("--media", stagedMedia);
      let stdout = "";
      if (process.platform === "win32") {
        const psExe = path.join(process.env.SystemRoot || "C:\\Windows", "System32\\WindowsPowerShell\\v1.0\\powershell.exe");
        ({ stdout } = await execFileAsync(
          psExe,
          ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path.join(state, "openclaw-instance.ps1"), ...cliArgs],
          { cwd: state, timeout: 90_000, windowsHide: true, maxBuffer: 4 * MIB }
        ));
      } else {
        const ocRunner = await resolveUnixOpenClawCommand();
        ({ stdout } = await execFileAsync(
          ocRunner.bin,
          [...ocRunner.prefixArgs, ...cliArgs],
          {
            cwd: state,
            env: { ...process.env, OPENCLAW_STATE_DIR: state, OPENCLAW_CONFIG_PATH: path.join(state, "openclaw.json") },
            timeout: 90_000,
            maxBuffer: 4 * MIB,
          }
        ));
      }
      const startIdx = stdout.indexOf("{");
      const parsed = startIdx >= 0 ? JSON.parse(stdout.slice(startIdx)) : {};
      if (!(parsed?.messageId || parsed?.payload?.messageId)) {
        throw new Error("CLI Telegram fallback not confirmed");
      }
      return true;
    }

    async function deliverFinished(sender, job, serviceSignal, storyboard = false) {
      const signal = AbortSignal.any([serviceSignal, AbortSignal.timeout(120_000)]);
      const guard = () => {
        signal.throwIfAborted();
        const config = currentConfig();
        if (!ownerIds(config).includes(sender)) throw new Error("Telegram video delivery is no longer authorized");
        return config;
      };
      guard();
      await ensureEditor();
      const current = await get(`/api/${storyboard ? "storyboards" : "generations"}/${job}`).catch((e) => {
        if (e.status === 404) return { state: "missing" };
        throw e;
      });
      let text;
      let asset;
      let rawVideoBuf = null;
      if (current.state === "failed") {
        text = storyboard
          ? "Chưa viết được kịch bản Video Người Dẫn AI. " + String(current.error ?? "").split("\n", 1)[0].slice(0, 200)
          : failure(current);
      } else if (current.state === "missing") {
        text = "Trình dựng Video Người Dẫn AI đã khởi động lại giữa chừng. Anh gửi lại yêu cầu nhé.";
      } else if (current.state !== "done") {
        return false;
      } else if (storyboard) {
        const isSelfRec = current.mode === "self_recorded_speaker" || current.mode === "self_recorded_broll";
        const header = isSelfRec
          ? "📝 KẾ HOẠCH HẬU KỲ VIDEO TỰ QUAY PRO — VIDEO NGƯỜI DẪN AI (Chờ anh duyệt 1 lần):"
          : "📝 KỊCH BẢN VIDEO NGƯỜI DẪN AI (Chờ anh duyệt 1 lần trước khi dựng):";
        const cta = isSelfRec
          ? "👉 Anh có thể nhắn duyệt tự nhiên (VD: “A duyệt nhé”, “OK làm đi”, hoặc “Sửa tiêu đề ngắn lại rồi xuất luôn”) để em hậu kỳ chuẩn Studio Pro & gửi MP4 ngay nhé!"
          : "👉 Anh có thể nhắn duyệt tự nhiên (VD: “A duyệt nhé”, “OK làm đi”, hoặc “Sửa câu 2 ngắn lại rồi xuất luôn”) nhé!";
        text = `${header}\n\n${current.text}\n\n${cta}`;
        await updateUnifiedSession(state, accountId, sender, {
          activeApp: "mc-video",
          stage: "awaiting_approval",
          storyboardId: job,
          draftSummary: String(current.text || "").slice(0, 1400),
        }).catch(() => {});
      } else {
        text =
          current.mode === "self_recorded_speaker"
            ? "✅ Video tự quay của anh đã hậu kỳ chuẩn Studio Pro (1080×1920 Full HD · Giọng thật lọc ồn -16 LUFS · Thẻ đồ họa kính mờ · Nhạc nền Auto-Ducking & Phụ đề Karaoke)!"
            : current.mode === "self_recorded_broll"
            ? "✅ Video Người Dẫn AI kết hợp cảnh tự quay của anh (1080×1920 Full HD · Giọng Piper Quang Huy) đã hoàn tất!"
            : "✅ Video Người Dẫn AI (1080×1920 Full HD · Giọng Piper Quang Huy) của anh đã xong.";
        try {
          rawVideoBuf = await exportBuffer(port, job);
          guard();
          asset = await api.runtime.channel.media.saveMediaBuffer(
            rawVideoBuf,
            "video/mp4",
            "outbound",
            FILE_LIMIT,
            `MC-Video-${job.slice(0, 8)}.mp4`,
            undefined,
            { assertCommitAllowed: guard }
          );
        } catch (e) {
          if (e.status === 413) {
            text = e.message;
            rawVideoBuf = null;
          } else if (!rawVideoBuf) {
            throw e;
          }
        }
      }

      try {
        const adapter = await api.runtime.channel.outbound.loadAdapter("telegram");
        const send = asset ? adapter?.sendMedia : adapter?.sendText;
        if (!send) throw new Error("Telegram outbound adapter unavailable");
        const cfg = guard();
        const confirmed = await send({
          cfg,
          to: `telegram:${sender}`,
          accountId: activeAccountId(cfg),
          text,
          signal,
          assertDirectAdapterHandoff: guard,
          ...(asset ? { mediaUrl: asset.path, mediaLocalRoots: [path.dirname(asset.path)] } : {}),
        });
        if (!confirmed?.messageId) throw new Error("Telegram video delivery not confirmed");
      } catch (adapterErr) {
        guard();
        await sendViaCliFallback(sender, text, rawVideoBuf, job.slice(0, 8)).catch(() => {
          throw adapterErr;
        });
      }

      if (!storyboard && current.state === "done") {
        await updateUnifiedSession(state, accountId, sender, (cur) =>
          !cur.activeApp || cur.activeApp === "mc-video"
            ? { activeApp: "mc-video", stage: "done", jobId: job }
            : {}
        ).catch(() => {});
      }
      return true;
    }

    api.registerService({
      id: "phongbanai-video-delivery",
      apiVersion: 2,
      start({ scheduler }) {
        const retryAfter = new Map();
        scheduler.schedule({
          id: "video-ready",
          delayMs: 5000,
          everyMs: 5000,
          async run() {
            const files = await readdir(deliveryDir, { withFileTypes: true }).catch((e) => {
              if (e.code === "ENOENT") return [];
              throw e;
            });
            const owners = new Map(ownerIds(currentConfig()).map((id) => [key(id), id]));
            for (const file of files) {
              if (scheduler.signal.aborted) return;
              const match = file.isFile() && PENDING.exec(file.name);
              if (!match || Date.now() < (retryAfter.get(file.name) ?? 0)) continue;
              const [name, hash, job, storyboard] = match;
              const sender = owners.get(hash);
              const location = path.join(deliveryDir, name);
              try {
                const meta = await stat(location);
                if (Date.now() - meta.mtimeMs > DELIVERY_TTL || (sender && (await deliverFinished(sender, job, scheduler.signal, !!storyboard)))) {
                  await rm(location, { force: true });
                  retryAfter.delete(name);
                }
              } catch (error) {
                if (error.code === "ENOENT" || scheduler.signal.aborted) continue;
                retryAfter.set(name, Date.now() + 30_000);
                api.logger.warn(`MC Video: automatic video delivery will retry (${error.name})`);
              }
            }
          },
        });
      },
    });

    api.on("message_received", (event, ctx) => {
      if (event.mediaStagingPending) return;
      const cfg = currentConfig() ?? api.config;
      const effAcc = activeAccountId(cfg);
      const sender = resolveAuthorizedTarget(
        { ...ctx, senderId: event.senderId ?? ctx.senderId, from: event.from ?? ctx.from, sessionKey: event.sessionKey ?? ctx.sessionKey },
        event,
        cfg,
        effAcc,
        activeEntryConfig(cfg)
      );
      if (!sender) return;

      const now = Date.now();
      const videos = (event.media ?? [])
        .map((m) => ({ m, p: resolveMediaPath(state, typeof m?.path === "string" ? m.path : m?.url) }))
        .filter(
          ({ m, p }) =>
            p &&
            !isBotRenderedMediaPath(p) &&
            (m.kind === "video" || m.contentType?.startsWith("video/") || /\.(?:mp4|mov|mkv|webm|m4v|avi)$/i.test(p))
        )
        .map(({ p }) => p);
      const images = (event.media ?? [])
        .map((m) => ({ m, p: resolveMediaPath(state, typeof m?.path === "string" ? m.path : m?.url) }))
        .filter(
          ({ m, p }) =>
            p && (m.kind === "image" || m.contentType?.startsWith("image/") || /\.(?:jpe?g|png|webp)$/i.test(p))
        )
        .map(({ p }) => p);

      noteInstantTurnMedia(state, accountId, sender, event.messageId ?? ctx?.messageId, {
        images,
        clips: videos,
      });

      recordInboundTurn(state, accountId, sender, {
        text: event.content ?? "",
        images,
        clips: videos,
      }).catch(() => {});

      const k = key(sender);
      const prev = attached.get(k) ?? {};
      const next = { ...prev };
      if (videos.length) {
        const prevVids = Array.isArray(prev.videos) ? prev.videos.filter((x) => x.expires > now) : [];
        const mergedVids = [...prevVids, ...videos.map((p) => ({ path: p, addedAt: now, expires: now + ATTACH_TTL }))].slice(-6);
        next.videos = mergedVids;
        next.video = mergedVids[mergedVids.length - 1];
      }
      if (images.length) {
        next.image = { path: images[images.length - 1], addedAt: now, expires: now + ATTACH_TTL };
      }
      if (videos.length || images.length) {
        attached.set(k, next);
      }
    });

    async function createStoryboardDraft(sender, briefText, guard, existingApproval = null) {
      const k = key(sender);
      const draftLocation = path.join(deliveryDir, `${k}.storyboard`);
      const staged = attached.get(k) ?? {};
      const unified = await readUnifiedSession(state, accountId, sender);
      const rawBrief = String(briefText ?? "").trim().slice(0, MAX_BRIEF);
      const forceAi = FORCE_AI_PRESENTER.test(plain(rawBrief));
      const clipPaths = forceAi ? [] : collectPrioritizedClips(staged, unified, plain(rawBrief));
      const hasFreshClips = (unified?.clips ?? []).some((c) => !c.consumed);
      let sourceProject = forceAi || hasFreshClips ? null : (existingApproval?.sourceProject ?? null);
      let extraProjects = forceAi || hasFreshClips ? [] : (Array.isArray(existingApproval?.extraProjects) ? existingApproval.extraProjects : []);

      if (!rawBrief && !clipPaths.length && !sourceProject) {
        return { text: help };
      }

      await ensureEditor();
      if (!sourceProject && clipPaths.length > 0 && !FORCE_AI_PRESENTER.test(plain(rawBrief))) {
        const uploaded = await uploadStagedVideos(clipPaths, guard);
        sourceProject = uploaded[0] ?? null;
        extraProjects = uploaded.slice(1);
      }

      const trimmedBrief = rawBrief || "Hậu kỳ chuyên nghiệp video tự quay";
      const sbPayload = { brief: trimmedBrief };
      if (sourceProject && !FORCE_AI_PRESENTER.test(plain(trimmedBrief))) {
        sbPayload.sourceProject = sourceProject;
        if (extraProjects.length) sbPayload.extraProjects = extraProjects;
      }

      guard();
      const draft = await submit("/api/storyboards", sbPayload);
      if (!ID.test(draft.storyboardId)) throw new Error("Không nhận được mã kịch bản.");
      await remember(draftLocation, draft.storyboardId);
      await setMcApproval(sender, {
        storyboardId: draft.storyboardId,
        brief: trimmedBrief,
        script: "",
        sourceProject: sbPayload.sourceProject ?? null,
        extraProjects: sbPayload.extraProjects ?? [],
      });
      guard();
      await queueDelivery(sender, draft.storyboardId, true);
      return {
        text: sbPayload.sourceProject
          ? `📹 Đã nhận video tự quay của anh (Ưu tiên #1)! Em đang nhận diện lời nói & lên kế hoạch hậu kỳ Studio Pro (lọc ồn EQ -16 LUFS, cắt khoảng lặng, thẻ đồ họa kính mờ & phụ đề Karaoke) để anh duyệt 1 lần trước khi xuất MP4...`
          : "📝 Em đang soạn kịch bản Video Người Dẫn AI và chọn thẻ minh họa để anh duyệt 1 lần trước khi dựng...",
      };
    }

    async function launchGeneration(sender, { briefText, scriptText = "", storyboardId = null, editNote = "" }, guard) {
      const k = key(sender);
      const location = path.join(deliveryDir, `${k}.job`);
      const last = await latest(location);
      if (last) {
        const current = await get(`/api/generations/${last}`).catch(() => null);
        if (["queued", "running"].includes(current?.state)) {
          return { text: "⏳ Bản dựng Video Người Dẫn AI trước vẫn đang chạy. Xong em gửi MP4 thẳng vào đây nhé!" };
        }
      }

      await ensureEditor();
      guard();
      if (storyboardId && !editNote) {
        let draft = await get(`/api/storyboards/${storyboardId}`).catch((e) => {
          if (e.status === 404) return null;
          throw e;
        });
        for (let w = 0; w < 15 && draft?.state === "running"; w++) {
          await wait(1000);
          draft = await get(`/api/storyboards/${storyboardId}`).catch(() => null);
        }
        if (draft && draft.state === "failed") {
          return { text: "Kịch bản chưa tạo được. Anh gửi lại yêu cầu để em xử lý lại nhé." };
        }
        if (draft && draft.state !== "done") {
          return { text: "⏳ Em vẫn đang hoàn tất bản nháp kịch bản. Ngay khi kịch bản hiện ra trên chat, anh chốt duyệt nhé!" };
        }
      }

      const finalBrief = editNote
        ? `${briefText}\nChỉnh sửa bắt buộc theo yêu cầu của anh trước khi dựng: ${editNote}`.slice(0, MAX_BRIEF)
        : String(briefText ?? "").slice(0, MAX_BRIEF);

      const payload = { brief: finalBrief || "Hậu kỳ chuyên nghiệp video tự quay", script: String(scriptText ?? "").slice(0, MAX_SCRIPT) };
      if (storyboardId && !editNote) {
        payload.storyboardId = storyboardId;
      }

      const localAwaiting = await getLocalMcApproval(sender);
      const staged = attached.get(k) ?? {};
      const unified = await readUnifiedSession(state, accountId, sender);
      const lastConsumedAt = Number(unified?.lastMediaConsumedAt || 0);
      const useTagged = (kind) =>
        staged[kind]?.expires > Date.now() && Number(staged[kind]?.addedAt || 0) > lastConsumedAt
          ? staged[kind].path
          : undefined;

      const forceAiGen = FORCE_AI_PRESENTER.test(plain(finalBrief));
      const hasFreshClips = (unified?.clips ?? []).some((c) => !c.consumed);
      let sourceProject = forceAiGen || hasFreshClips ? null : (localAwaiting?.sourceProject ?? null);
      let extraProjects = forceAiGen || hasFreshClips ? [] : (Array.isArray(localAwaiting?.extraProjects) ? localAwaiting.extraProjects : []);
      if (!sourceProject && !FORCE_AI_PRESENTER.test(plain(finalBrief))) {
        const clipPaths = collectPrioritizedClips(staged, unified, plain(finalBrief));
        if (clipPaths.length > 0) {
          const uploaded = await uploadStagedVideos(clipPaths, guard);
          sourceProject = uploaded[0] ?? null;
          extraProjects = uploaded.slice(1);
        }
      }

      if (sourceProject && !FORCE_AI_PRESENTER.test(plain(finalBrief))) {
        payload.sourceProject = sourceProject;
        if (extraProjects.length) payload.extraProjects = extraProjects;
      } else {
        const freshImages = (unified.images ?? []).filter((img) => !img.consumed && Number(img.addedAt || 0) >= lastConsumedAt);
        const photoPath = useTagged("image") || freshImages[0]?.path;
        if (photoPath) {
          const imgBuf = await readAttachment(inbound, photoPath, 8 * MIB).catch(() => null);
          if (imgBuf) payload.image = imgBuf.toString("base64");
        }
      }

      await clearMcApproval(sender);
      attached.delete(k);
      guard();
      const result = await submit("/api/generations", payload);
      if (!ID.test(result.generationId)) throw new Error("Không nhận được mã bản dựng.");
      await remember(location, result.generationId);
      await updateUnifiedSession(state, accountId, sender, (cur, now) => ({
        activeApp: "mc-video",
        stage: "rendering",
        jobId: result.generationId,
        topic: payload.brief,
        clips: markMediaEntriesConsumed(cur.clips),
        images: markMediaEntriesConsumed(cur.images),
        lastMediaConsumedAt: now,
        holdForMoreMedia: false,
        recentMessages: [],
        handoff: null,
      }));
      guard();
      await queueDelivery(sender, result.generationId);

      const usingSelfRec = Boolean(payload.sourceProject);
      if (editNote) {
        return {
          text: usingSelfRec
            ? "🎬 Đã ghi nhận chỉnh sửa và chốt duyệt luôn! Em bắt đầu hậu kỳ Video Tự Quay chuẩn Studio Pro (1080×1920 Full HD · Lọc ồn EQ -16 LUFS · Thẻ đồ họa kính mờ & Phụ đề Karaoke), xong em gửi MP4 thẳng vào đây nhé."
            : "🎙️ Đã ghi nhận chỉnh sửa và chốt duyệt luôn! Em bắt đầu cập nhật lời thoại & dựng ngay Video Người Dẫn AI (Giọng Quang Huy · 1080×1920), xong em gửi MP4 thẳng vào đây nhé.",
        };
      }
      return {
        text: usingSelfRec
          ? "🎬 Đã nhận lệnh duyệt! Em bắt đầu hậu kỳ Video Tự Quay chuẩn Studio Pro (1080×1920 Full HD · Giọng thật lọc ồn -16 LUFS · Thẻ đồ họa kính mờ · Nhạc nền Auto-Ducking & Phụ đề Karaoke), xong em gửi MP4 thẳng vào đây nhé."
          : KEEP_ORIGINAL.test(plain(finalBrief))
          ? "🎙️ Em đang dựng clip với người nói và giọng gốc qua Video Người Dẫn AI, xong em gửi MP4 ngay nhé."
          : "🎙️ Đã nhận lệnh duyệt! Em bắt đầu dựng Video Người Dẫn AI (MC Video · Giọng Quang Huy · 1080×1920), xong em gửi MP4 thẳng vào đây nhé.",
      };
    }

    async function handleStatusOrResend(sender, mode, guard) {
      const k = key(sender);
      const location = path.join(deliveryDir, `${k}.job`);
      const job = await latest(location);
      if (!job) return { text: "Chưa có bản dựng Video Người Dẫn AI nào. Anh gửi video tự quay hoặc nhắn: /mcvideo [chủ đề] nhé!" };
      await ensureEditor();
      const current = await get(`/api/generations/${job}`);
      if (current.state === "failed") return { text: failure(current) };
      const scheduled = await access(pendingFile(sender, job)).then(() => true, () => false);
      if (current.state !== "done") {
        if (mode === "resend" && !scheduled) {
          guard();
          await queueDelivery(sender, job);
        }
        return {
          text: `⏳ Video Người Dẫn AI ${progress[current.stage] ?? "đang xử lý"} — hoàn tất em tự động gửi MP4 thẳng vào đây cho anh nhé!`,
        };
      }
      if (mode === "status") {
        return {
          text: scheduled
            ? "✅ Video Người Dẫn AI đã dựng xong, em đang tải MP4 lên khung chat cho anh!"
            : "✅ Video Người Dẫn AI đã hoàn tất rồi anh! Nhắn “Gửi lại video” nếu anh muốn em gửi lại file MP4 nhé.",
        };
      }
      guard();
      await queueDelivery(sender, job);
      return { text: "Em đang gửi lại MP4 Video Người Dẫn AI vào đây cho anh nhé!" };
    }

    async function handleSlashCommand(sender, rawInput, guard) {
      const k = key(sender);
      if (active.has(k)) return { text: "Đang xử lý yêu cầu trước của anh, anh đợi vài giây nhé." };
      active.add(k);
      try {
        const staged = attached.get(k) ?? {};
        const unified = await readUnifiedSession(state, accountId, sender);
        let cleaned = stripReplyAndMediaTags(rawInput);
        const normClean = plain(cleaned);
        if (/^(?:xoa|bo)\s+(?:tep|anh|hinh|video|clip)\b/.test(normClean)) {
          attached.delete(k);
          await updateUnifiedSession(state, accountId, sender, { images: [], clips: [], recentMessages: [] });
          return { text: "🗑️ Đã bỏ ảnh và video tự quay đính kèm." };
        }
        const localAwaiting = await getLocalMcApproval(sender);
        if (localAwaiting && /^(?:duyet|ok|oke|okay|oki|dong y|chot)[!.?\s]*$/.test(normClean)) {
          return await launchGeneration(
            sender,
            {
              briefText: localAwaiting.brief || unified.topic || "Hậu kỳ chuyên nghiệp video tự quay",
              scriptText: localAwaiting.script ?? "",
              storyboardId: localAwaiting.storyboardId ?? null,
            },
            guard
          );
        }
        if (!cleaned && unified.activeApp === "mc-video" && unified.stage !== "done") {
          const combinedRecent = unified.recentMessages.map((m) => m.text).join(". ").trim();
          cleaned = combinedRecent || unified.topic || "";
        }
        const hasClips = collectPrioritizedClips(staged, unified, plain(cleaned)).length > 0;
        if (!cleaned && !hasClips) {
          return { text: help };
        }
        await rm(path.join(omDeliveryDir, `${k}.awaiting.json`), { force: true }).catch(() => {});
        const { brief, script } = splitGenerationRequest(cleaned || "Hậu kỳ chuyên nghiệp video tự quay");
        if (script) {
          return await createStoryboardDraft(sender, `${brief}\nLời thoại: ${script}`.trim(), guard);
        }
        return await createStoryboardDraft(sender, brief || cleaned || "Hậu kỳ chuyên nghiệp video tự quay", guard);
      } catch (error) {
        const message = error instanceof Error ? error.message.split("\n", 1)[0].slice(0, 260) : "";
        return { text: message || "Không xử lý được yêu cầu Video Người Dẫn AI." };
      } finally {
        active.delete(k);
      }
    }

    for (const cmdName of ["mcvideo", "vdmc", "videomc", "mc", "nguoidan", "videonguoidan", "taovideo"]) {
      api.registerCommand({
        name: cmdName,
        description: "Ưu tiên hậu kỳ video tự quay Studio Pro hoặc tạo người dẫn AI khẩu hình (1080×1920)",
        channels: ["telegram"],
        requireAuth: true,
        acceptsArgs: true,
        async handler(ctx) {
          const cfg = ctx.config ?? currentConfig();
          const effAcc = activeAccountId(cfg);
          const sender = resolveAuthorizedTarget(ctx, null, cfg, effAcc, activeEntryConfig(cfg));
          if (!sender || ctx.isAuthorizedSender === false) {
            return { text: "Lệnh này chỉ dùng cho Chủ sở hữu hoặc thành viên trong Nhóm Telegram đã được cấp quyền." };
          }
          return handleSlashCommand(sender, ctx.args ?? "", () => {});
        },
      });
    }

    api.on("before_dispatch", async (event, ctx) => {
      const cfgNow = currentConfig();
      if (!cfgNow || ctx.channelId !== "telegram" || typeof event.content !== "string") return;
      const effAcc = activeAccountId(cfgNow);
      if (ctx.accountId && ctx.accountId !== effAcc) return;
      const currentOwner = () => {
        const config = currentConfig();
        if (!config) return;
        const accId = activeAccountId(config);
        const s = resolveAuthorizedTarget(ctx, event, config, accId, activeEntryConfig(config));
        return s && ownerIds(config).includes(s) ? s : undefined;
      };
      const sender = currentOwner();
      if (!sender) return;
      const guard = () => {
        if (currentOwner() !== sender) throw new Error("Không có quyền sử dụng Video Người Dẫn AI trong cuộc trò chuyện này.");
      };

      const k = key(sender);
      try {
        const unified = await readUnifiedSession(state, accountId, sender);
        if (parseMediaDownloadFailure(event.content) || parseMediaDownloadFailure(event.body)) {
          attached.delete(k);
          return;
        }
        const turnMedia = getInstantTurnMedia(accountId, sender, event.messageId ?? ctx?.messageId);
        const cleanMcText = stripReplyAndMediaTags(event.content);
        if (
          !cleanMcText &&
          unified.activeApp === "mc-video" &&
          unified.stage === "awaiting_approval" &&
          (turnMedia.clips.length > 0 || turnMedia.images.length > 0)
        ) {
          return {
            handled: true,
            text:
              turnMedia.clips.length > 0
                ? "📹 Đã nhận và gắn video mới của anh vào kịch bản Video Người Dẫn AI hiện tại! Anh nhắn “Duyệt” để em bắt đầu dựng ngay nhé."
                : "🖼️ Đã nhận và gắn ảnh người dẫn mới của anh vào kịch bản Video Người Dẫn AI hiện tại! Anh nhắn “Duyệt” để em bắt đầu dựng ngay nhé.",
          };
        }
        if (turnMedia.clips.length === 0 && !shouldConsultAiRouter(event.content, unified)) return;

        const decision = await classifyContextualIntent({
          stateRoot: state,
          appEnvDir: dir,
          accountId,
          sender,
          userMessage: event.content,
          unifiedSession: unified,
        });

        if (decision.from_shortcut) {
          if (decision.target_app === "mc-video") {
            const reply = await handleSlashCommand(sender, decision.merged_topic ?? "", guard);
            return { handled: true, text: reply.text };
          }
          if (unified.activeApp === "mc-video") {
            await clearMcApproval(sender);
            await updateUnifiedSession(state, accountId, sender, {
              activeApp: decision.target_app === "video-factory-ai" ? "video-factory-ai" : null,
              stage: "idle",
              ...(decision.merged_topic ? { topic: decision.merged_topic } : {}),
              handoff: null,
            });
          }
          return;
        }

        if (decision.intent === "switch_app") {
          const carryTopic = decision.merged_topic || unified.topic || stripReplyAndMediaTags(event.content);
          if (decision.target_app === "mc-video") {
            if (active.has(k)) return { handled: true, text: "Đang xử lý yêu cầu trước của anh, anh đợi vài giây nhé." };
            active.add(k);
            try {
              await rm(path.join(omDeliveryDir, `${k}.awaiting.json`), { force: true }).catch(() => {});
              const reply = await createStoryboardDraft(sender, carryTopic, guard);
              return { handled: true, text: reply.text };
            } finally {
              active.delete(k);
            }
          }
          if (unified.activeApp === "mc-video") {
            await clearMcApproval(sender);
            await updateUnifiedSession(state, accountId, sender, {
              activeApp: decision.target_app === "video-factory-ai" ? "video-factory-ai" : null,
              stage: "idle",
              topic: carryTopic,
              handoff: decision.target_app
                ? { targetApp: decision.target_app, prompt: carryTopic, ts: Date.now() }
                : null,
            });
          }
          return;
        }

        if (decision.intent === "general_chat" || (decision.target_app && decision.target_app !== "mc-video")) {
          return;
        }
        if (!decision.target_app && unified.activeApp !== "mc-video") {
          return;
        }

        if (active.has(k)) return { handled: true, text: "Đang xử lý yêu cầu Video Người Dẫn AI trước của anh, anh đợi vài giây nhé." };
        active.add(k);
        try {
          const localAwaiting = await getLocalMcApproval(sender);
          const draftLocation = path.join(deliveryDir, `${k}.storyboard`);

          switch (decision.intent) {
            case "clear_attachments": {
              attached.delete(k);
              await updateUnifiedSession(state, accountId, sender, { images: [], clips: [], recentMessages: [] });
              return { handled: true, text: "🗑️ Đã bỏ ảnh và video tự quay đính kèm." };
            }
            case "hold_for_media": {
              await updateUnifiedSession(state, accountId, sender, { holdForMoreMedia: true });
              return {
                handled: true,
                text: decision.reply_text || "Dạ vâng anh, anh cứ gửi thêm ảnh hoặc nhiều video tự quay vào đây nhé, em vẫn giữ sẵn kịch bản chờ anh ạ!",
              };
            }
            case "cancel": {
              await clearMcApproval(sender);
              await updateUnifiedSession(state, accountId, sender, {
                activeApp: null,
                stage: "idle",
                draftSummary: "",
                handoff: null,
              });
              return {
                handled: true,
                text: decision.reply_text || "Dạ em đã hủy bản nháp Video Người Dẫn AI hiện tại. Khi nào cần làm video mới anh cứ nhắn em nhé!",
              };
            }
            case "check_status": {
              const reply = await handleStatusOrResend(sender, "status", guard);
              return { handled: true, text: reply.text };
            }
            case "resend_video": {
              const reply = await handleStatusOrResend(sender, "resend", guard);
              return { handled: true, text: reply.text };
            }
            case "approve": {
              const sbId = localAwaiting?.storyboardId ?? (await latest(draftLocation));
              const briefText = localAwaiting?.brief || unified.topic || stripReplyAndMediaTags(event.content);
              if (!sbId && !briefText && !unified.clips.length) {
                return { handled: true, text: "Chưa có kịch bản Video Người Dẫn AI chờ duyệt. Anh gửi video tự quay hoặc chủ đề trước để em lên kịch bản nhé!" };
              }
              const reply = await launchGeneration(
                sender,
                { briefText: briefText || "Hậu kỳ chuyên nghiệp video tự quay", scriptText: localAwaiting?.script ?? "", storyboardId: sbId },
                guard
              );
              return { handled: true, text: reply.text };
            }
            case "edit_and_approve": {
              const editNote = decision.edit_instructions || stripReplyAndMediaTags(event.content);
              const baseBrief = localAwaiting?.brief || unified.topic || "";
              if (!baseBrief && !localAwaiting?.sourceProject && !unified.clips.length) {
                const reply = await createStoryboardDraft(sender, editNote, guard);
                return { handled: true, text: reply.text };
              }
              const reply = await launchGeneration(
                sender,
                { briefText: baseBrief || "Hậu kỳ chuyên nghiệp video tự quay", scriptText: "", storyboardId: localAwaiting?.storyboardId ?? null, editNote },
                guard
              );
              return { handled: true, text: reply.text };
            }
            case "edit_draft": {
              const editNote = decision.edit_instructions || stripReplyAndMediaTags(event.content);
              const baseBrief = localAwaiting?.brief || unified.topic || "";
              const updatedBrief = baseBrief
                ? `${baseBrief}\nChỉnh sửa theo yêu cầu của anh: ${editNote}`
                : editNote;
              const reply = await createStoryboardDraft(sender, updatedBrief, guard, localAwaiting);
              return { handled: true, text: reply.text };
            }
            case "create_new": {
              const canMergeRecent =
                unified.activeApp === "mc-video" && unified.stage !== "done" && unified.stage !== "idle";
              const combinedRecent = canMergeRecent
                ? unified.recentMessages
                    .slice(0, -1)
                    .map((m) => m.text)
                    .join(". ")
                : "";
              const rawClean = stripReplyAndMediaTags(event.content);
              const fullBrief = decision.merged_topic || (combinedRecent ? `${combinedRecent}. ${rawClean}` : rawClean);
              await rm(path.join(omDeliveryDir, `${k}.awaiting.json`), { force: true }).catch(() => {});
              const reply = await createStoryboardDraft(sender, fullBrief, guard);
              return { handled: true, text: reply.text };
            }
            default:
              return;
          }
        } finally {
          active.delete(k);
        }
      } catch (error) {
        api.logger.warn(`MC Video AI router error: ${error?.message || error}`);
        const message = error instanceof Error ? error.message.split("\n", 1)[0].slice(0, 260) : "";
        return {
          handled: true,
          text: /^([A-Z][A-Z0-9_]+:|fetch failed|The operation)/.test(message)
            ? "Không kết nối được trình dựng Video Người Dẫn AI cục bộ. Anh thử lại sau nhé."
            : message || "Không xử lý được yêu cầu Video Người Dẫn AI.",
        };
      }
    });
  },
};

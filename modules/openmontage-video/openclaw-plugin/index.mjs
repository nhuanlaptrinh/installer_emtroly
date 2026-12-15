import { execFile, spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { access, mkdir, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import {
  INPUT_CLIP_VERIFY_RE,
  classifyContextualIntent,
  getInstantTurnMedia,
  hasMediaDownloadFailure,
  isBotRenderedMediaPath,
  markMediaEntriesConsumed,
  noteInstantTurnMedia,
  parseMediaDownloadFailure,
  plainVi,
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
const STALE_RUNNING_TTL = 20 * 60 * 1000;
const DELIVERY_TTL = 2 * 60 * 60 * 1000;
const APPROVAL_TTL = 2 * 60 * 60 * 1000;
const PENDING_RE = /^([0-9a-f]{64})\.(om-[a-z0-9_-]{4,36})\.pending$/i;
const tgId = (v) => /^(?:telegram:)?(?:user:|direct:)?([1-9]\d*)$/.exec(String(v ?? "").trim())?.[1];
const tgGroupId = (v) => /^(?:telegram:)?(?:group:|channel:)?(-[1-9]\d*)(?:$|:)/i.exec(String(v ?? "").trim())?.[1];

const HELP_TEXT =
  "🎬 Video Đồ Họa Studio Pro — Viết tắt: videodohoa · vdh · dohoa · omvideo (gõ thẳng hoặc thêm / đều được)\n" +
  "• Tạo mới từ ý tưởng: vdh 24s dọc về 5 cách tự động hóa công việc với AI\n" +
  "• Hậu kỳ / Ghép clip quay sẵn: Gửi ảnh hoặc clip vào đây rồi nhắn vdh [yêu cầu] — AI tự gom ngữ cảnh & lên kịch bản duyệt 1 lần\n" +
  "• Duyệt tự nhiên: “A duyệt nhé”, “Rút gọn câu 2 rồi xuất luôn”, hoặc gõ mcvideo / videongan để đổi ứng dụng\n" +
  "• Giao diện bàn dựng trên máy: bấm nút “Mở” trong Kho ứng dụng (http://127.0.0.1:4750).";

const APP_SHORTCUTS_GUIDE =
  "⚡ BẢNG TÊN VIẾT TẮT CÁC ỨNG DỤNG EM TRỢ LÝ\n" +
  "(Anh gõ thẳng từ viết tắt đầu câu hoặc thêm dấu / đều hiểu ngay)\n\n" +
  "🎬 1. NHÓM 3 ỨNG DỤNG TẠO VIDEO:\n" +
  "• mcvideo (hoặc vdmc, mc, nguoidan) → Video Người Dẫn AI (MC ảo nhép môi Ditto / hậu kỳ clip người thật giữ giọng gốc)\n" +
  "  VD: mcvideo 20s 3 mẹo làm việc với AI\n" +
  "• videodohoa (hoặc vdh, dohoa, omvideo) → Video Đồ Họa Studio (Motion Graphics đa cảnh, B-Roll HD, ghép & cắt khoảng lặng nhiều clip)\n" +
  "  VD: vdh 24s dọc 5 cách tự động hóa Excel\n" +
  "• videongan (hoặc vdn, vnai, xuongvideo) → Video Ngắn AI (Reels/TikTok/Shorts đa cảnh nhân vật AI đồng nhất & tự đăng kênh)\n" +
  "  VD: vdn 20s lợi ích của AI cho dân văn phòng\n\n" +
  "🚀 2. NHÓM ỨNG DỤNG TỰ ĐỘNG HÓA & KẾT NỐI:\n" +
  "• dangbai (hoặc dbdk) → Đăng Bài Đa Kênh (Google Sheet → Fanpage, YouTube, TikTok)\n" +
  "• zaloqr / zalostatus / zalopair → Kết Nối Zalo Cá Nhân (lấy QR, xem trạng thái, duyệt pairing)\n" +
  "• fanpage (hoặc cskh) → Chăm Sóc Fanpage AI & Hộp thư CSKH\n" +
  "• tudong (hoặc lichchay, n8n) → Đặt lịch chạy tự động & Watchdog\n" +
  "• codex (hoặc codeai) → Giao việc lập trình / kiểm tra code với Codex CLI\n" +
  "• updateskills (hoặc khoskill) → Cập nhật Kho Skill mới nhất từ GitHub\n\n" +
  "🛠️ 3. TIỆN ÍCH NHANH HẰNG NGÀY:\n" +
  "• taoanh (hoặc anhai) → Tạo ảnh AI chuẩn nét\n" +
  "• giongdoc (hoặc tts) → Đọc văn bản / chuyển file chữ sang MP3\n" +
  "• bocsub (hoặc cloneytb) → Bóc phụ đề / lấy kịch bản video FB, YouTube\n" +
  "• taoword / ebook / gdrive → Xuất báo cáo Word, Ebook PDF, đồng bộ Google Drive\n" +
  "• ungdung (hoặc lenhtat) → Xem lại bảng tên viết tắt này bất cứ lúc nào.";

function configuredOwnerIds(config, accountId, entryCfg) {
  const explicit = Array.isArray(entryCfg?.ownerIds) ? entryCfg.ownerIds.map(tgId).filter(Boolean) : [];
  if (explicit.length > 0) return [...new Set(explicit)];
  const tg = config?.channels?.telegram;
  const acc = tg?.accounts?.[accountId];
  const allow = acc?.allowFrom ?? tg?.allowFrom ?? [];
  const allowIds = allow.map(tgId).filter(Boolean);
  if (allowIds.length > 0) return [...new Set(allowIds)];
  const isAllowlist = (acc?.dmPolicy ?? tg?.dmPolicy) === "allowlist";
  return [
    ...new Set(
      (config?.commands?.ownerAllowFrom ?? [])
        .map(tgId)
        .filter((id) => id && (!isAllowlist || !allow.length || allow.some((v) => v === "*" || tgId(v) === id)))
    ),
  ];
}

function configuredGroupIds(config, accountId, entryCfg) {
  if (Array.isArray(entryCfg?.groupIds) && (entryCfg.groupIds.length > 0 || entryCfg?.customAccess === true)) {
    return [...new Set(entryCfg.groupIds.map(tgGroupId).filter(Boolean))];
  }
  const tg = config?.channels?.telegram;
  const acc = tg?.accounts?.[accountId];
  const groupsObj = acc?.groups ?? tg?.groups ?? {};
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
  const direct = /:telegram:direct:([1-9]\d*)(?:$|:)/i.exec(sessionKey)?.[1];
  if (routeCandidates.some((r) => tgId(r) === sender) || direct === sender || !routeCandidates.length) return sender;
}

export default {
  id: "openmontage-video",
  name: "Video Đồ Họa Studio",
  register(api) {
    const accountId = api.pluginConfig?.accountId ?? "emtroly";
    const omDir = api.pluginConfig?.openmontageDir ?? fileURLToPath(new URL("..", import.meta.url));
    const stateRoot = api.runtime.state.resolveStateDir();
    const deliveryDir = path.join(stateRoot, "openmontage-video");
    const mcDeliveryDir = path.join(stateRoot, "phongbanai-video");
    const senderKey = (sender) => createHash("sha256").update(`${accountId}:${sender}`).digest("hex");
    const statusPath = (jobId) => path.join(deliveryDir, `${jobId}.status.json`);
    const latestPath = (sender) => path.join(deliveryDir, `${senderKey(sender)}.latest`);
    const pendingPath = (sender, jobId) => path.join(deliveryDir, `${senderKey(sender)}.${jobId}.pending`);
    const awaitingPath = (sender) => path.join(deliveryDir, `${senderKey(sender)}.awaiting.json`);

    function activeEntryConfig(cfg) {
      return cfg?.plugins?.entries?.["openmontage-video"]?.config ?? api.pluginConfig ?? {};
    }

    function activeAccountId(cfg) {
      return activeEntryConfig(cfg)?.accountId ?? accountId;
    }

    function activeConfig() {
      const cfg = api.runtime.config.current();
      const tg = cfg?.channels?.telegram;
      const entry = cfg?.plugins?.entries?.["openmontage-video"];
      const effAcc = activeAccountId(cfg);
      const acc = tg?.accounts?.[effAcc];
      if (!tg || (tg.accounts && !acc) || cfg?.plugins?.enabled === false || entry?.enabled === false || tg.enabled === false || acc?.enabled === false) return;
      return cfg;
    }

    function authorizedTargets(cfg) {
      if (!cfg) return [];
      const effAcc = activeAccountId(cfg);
      const entryCfg = activeEntryConfig(cfg);
      return [...new Set([...configuredOwnerIds(cfg, effAcc, entryCfg), ...configuredGroupIds(cfg, effAcc, entryCfg)])];
    }

    async function readJsonSafe(file) {
      try {
        return JSON.parse((await readFile(file, "utf8")).replace(/^\uFEFF/, ""));
      } catch {
        return null;
      }
    }

    async function getLocalAwaiting(sender, unified = null) {
      const local = await readJsonSafe(awaitingPath(sender));
      if (!local || Date.now() - Number(local.createdAt ?? 0) > APPROVAL_TTL) return null;
      if (
        unified &&
        unified.stage !== "awaiting_approval" &&
        Number(local.createdAt ?? 0) <= Number(unified.updatedAt ?? 0)
      ) {
        await rm(awaitingPath(sender), { force: true }).catch(() => {});
        return null;
      }
      return local;
    }

    async function setOmApproval(sender, info, draftSummary = "", { consumeMedia = true } = {}) {
      await mkdir(deliveryDir, { recursive: true });
      const now = Date.now();
      await writeFile(awaitingPath(sender), JSON.stringify({ ...info, createdAt: now }, null, 2), { mode: 0o600 });
      await updateUnifiedSession(stateRoot, accountId, sender, (cur) => ({
        activeApp: "openmontage-video",
        stage: "awaiting_approval",
        jobId: info.jobId || "",
        topic: info.prompt || "",
        draftSummary: String(draftSummary || "").slice(0, 1400),
        handoff: null,
        holdForMoreMedia: false,
        ...(consumeMedia
          ? {
              clips: markMediaEntriesConsumed(cur.clips),
              images: markMediaEntriesConsumed(cur.images),
              lastMediaConsumedAt: now,
            }
          : {}),
      }));
    }

    async function clearOmApproval(sender) {
      await rm(awaitingPath(sender), { force: true }).catch(() => {});
    }

    async function resolveUnixOpenClawCommand() {
      for (const metaName of ["unix-cli.json", "installer-instance.json"]) {
        const meta = await readJsonSafe(path.join(stateRoot, metaName));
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
      const candidates = [
        path.join(process.env.HOME || "", ".local/bin/openclaw"),
        "/usr/local/bin/openclaw",
        "/usr/bin/openclaw",
      ];
      for (const cand of candidates) {
        if (cand && (await stat(cand).then((s) => s.isFile(), () => false))) {
          return { bin: cand, prefixArgs: [] };
        }
      }
      return { bin: "openclaw", prefixArgs: [] };
    }

    async function deliverJob(sender, jobId, serviceSignal, { forceResend = false } = {}) {
      const signal = AbortSignal.any([serviceSignal, AbortSignal.timeout(120_000)]);
      const guard = () => {
        signal.throwIfAborted();
        const cfg = activeConfig();
        if (!authorizedTargets(cfg).includes(sender)) throw new Error("Telegram OpenMontage delivery unauthorized");
        return cfg;
      };
      guard();
      const stPath = statusPath(jobId);
      const st = await readJsonSafe(stPath);
      if (!st || st.state === "running") return false;
      if (!forceResend && st.direct_delivery === "sent") return true;
      if (!forceResend && st.direct_delivery === "sending") {
        const stMeta = await stat(stPath).catch(() => null);
        if (stMeta && Date.now() - stMeta.mtimeMs < 150_000) return false;
      }

      let text;
      let asset;
      let buf;
      if (st.state === "failed") {
        const cleanErr = String(st.error ?? "Lỗi không xác định").replace(/\\/g, "/").slice(0, 240);
        text = `❌ Không dựng được video Studio Pro: ${cleanErr}`;
      } else if (st.state === "done" && st.mp4_path) {
        const rawBuf = await readFile(st.mp4_path);
        if (rawBuf.length > FILE_LIMIT) {
          text = `Video Đồ Họa Studio đã xong nhưng vượt giới hạn 49 MB của Telegram (${st.mp4_path}).`;
        } else {
          buf = rawBuf;
          const usedClipsCount = Number(st.used_user_clips || 0);
          const modeLabel =
            st.mode === "footage_montage"
              ? "Hậu kỳ Video Quay Sẵn"
              : usedClipsCount > 1
              ? `${st.scene_count ?? 5} cảnh Studio Pro · Đã lồng ghép ${usedClipsCount} video của anh`
              : usedClipsCount === 1
              ? `${st.scene_count ?? 5} cảnh Studio Pro · Đã lồng ghép video của anh`
              : `${st.scene_count ?? 5} cảnh Studio Pro`;
          const voiceInfo = st.voice ? ` · ${st.voice}` : "";
          text = `✅ Video Đồ Họa Studio (${modeLabel} · ${st.resolution ?? "1080p"} · ${st.duration_seconds ?? 18}s${voiceInfo}) của anh đã xong.`;
        }
      } else {
        return false;
      }

      const markDeliveredSession = () =>
        updateUnifiedSession(stateRoot, accountId, sender, (cur, now) => {
          const keepOtherApp = Boolean(cur.activeApp && cur.activeApp !== "openmontage-video");
          return {
            ...(keepOtherApp
              ? {}
              : {
                  activeApp: "openmontage-video",
                  stage: st.state === "done" ? "done" : "idle",
                  jobId,
                }),
            clips: markMediaEntriesConsumed(cur.clips),
            images: markMediaEntriesConsumed(cur.images),
            lastMediaConsumedAt: now,
            holdForMoreMedia: false,
          };
        }).catch(() => {});

      try {
        if (st.state === "done" && buf) {
          guard();
          asset = await api.runtime.channel.media.saveMediaBuffer(
            buf,
            "video/mp4",
            "outbound",
            FILE_LIMIT,
            `${jobId}.mp4`,
            undefined,
            { assertCommitAllowed: guard }
          );
        }
        const adapter = await api.runtime.channel.outbound.loadAdapter("telegram");
        const send = asset ? adapter?.sendMedia : adapter?.sendText;
        if (!send) throw new Error("Telegram outbound adapter unavailable");
        const cfg = guard();
        const effOutAccount = activeAccountId(cfg);
        const confirmed = await send({
          cfg,
          to: `telegram:${sender}`,
          accountId: effOutAccount,
          text,
          signal,
          assertDirectAdapterHandoff: guard,
          ...(asset ? { mediaUrl: asset.path, mediaLocalRoots: [path.dirname(asset.path)] } : {}),
        });
        if (!confirmed?.messageId) throw new Error("Telegram OpenMontage delivery not confirmed");
        await markDeliveredSession();
        return true;
      } catch (adapterErr) {
        const cfg = guard();
        const effOutAccount = activeAccountId(cfg);
        const outDir = path.join(stateRoot, "media", "outbound");
        await mkdir(outDir, { recursive: true });
        let stagedMedia = "";
        if (st.state === "done" && buf) {
          stagedMedia = path.join(outDir, `${jobId}.mp4`);
          await writeFile(stagedMedia, buf);
        }
        const cliArgs = ["message", "send", "--channel", "telegram", "--account", effOutAccount, "--target", `telegram:${sender}`, "--message", text, "--json"];
        if (stagedMedia) cliArgs.push("--media", stagedMedia);

        const winLauncher = path.join(stateRoot, "openclaw-instance.ps1");
        let stdout = "";
        if (process.platform === "win32") {
          const psExe = path.join(process.env.SystemRoot || "C:\\Windows", "System32\\WindowsPowerShell\\v1.0\\powershell.exe");
          ({ stdout } = await execFileAsync(
            psExe,
            ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", winLauncher, ...cliArgs],
            { cwd: stateRoot, timeout: 90_000, windowsHide: true, maxBuffer: 4 * MIB }
          ));
        } else {
          const ocRunner = await resolveUnixOpenClawCommand();
          ({ stdout } = await execFileAsync(
            ocRunner.bin,
            [...ocRunner.prefixArgs, ...cliArgs],
            {
              cwd: stateRoot,
              env: { ...process.env, OPENCLAW_STATE_DIR: stateRoot, OPENCLAW_CONFIG_PATH: path.join(stateRoot, "openclaw.json") },
              timeout: 90_000,
              maxBuffer: 4 * MIB,
            }
          ));
        }
        const startIdx = stdout.indexOf("{");
        const parsed = startIdx >= 0 ? JSON.parse(stdout.slice(startIdx)) : {};
        if (!(parsed?.messageId || parsed?.payload?.messageId)) {
          throw adapterErr;
        }
        await markDeliveredSession();
        return true;
      }
    }

    api.registerService({
      id: "openmontage-video-delivery",
      apiVersion: 2,
      start({ scheduler }) {
        const retryAfter = new Map();
        scheduler.schedule({
          id: "openmontage-ready",
          delayMs: 4000,
          everyMs: 5000,
          async run() {
            const entries = await readdir(deliveryDir, { withFileTypes: true }).catch(() => []);
            const ownersMap = new Map(authorizedTargets(activeConfig()).map((id) => [senderKey(id), id]));
            for (const entry of entries) {
              if (scheduler.signal.aborted) return;
              const m = entry.isFile() && PENDING_RE.exec(entry.name);
              if (!m || Date.now() < (retryAfter.get(entry.name) ?? 0)) continue;
              const [fname, hash, jobId] = m;
              const sender = ownersMap.get(hash);
              const fullPath = path.join(deliveryDir, fname);
              try {
                const meta = await stat(fullPath);
                if (Date.now() - meta.mtimeMs > DELIVERY_TTL || (sender && (await deliverJob(sender, jobId, scheduler.signal)))) {
                  await rm(fullPath, { force: true });
                  retryAfter.delete(fname);
                }
              } catch (err) {
                retryAfter.set(fname, Date.now() + 30_000);
                api.logger?.warn?.(`OpenMontage delivery retry (${err?.message || err})`);
              }
            }
          },
        });
      },
    });

    function extractInboundMediaPaths(event) {
      const items = [
        ...(Array.isArray(event?.media) ? event.media : []),
        ...(Array.isArray(event?.originalMedia) ? event.originalMedia : []),
      ];
      const metaPaths = [
        ...(Array.isArray(event?.metadata?.mediaPaths) ? event.metadata.mediaPaths : []),
        ...(Array.isArray(event?.metadata?.originalMediaPaths) ? event.metadata.originalMediaPaths : []),
        ...(event?.metadata?.mediaPath ? [event.metadata.mediaPath] : []),
        ...(event?.metadata?.originalMediaPath ? [event.metadata.originalMediaPath] : []),
      ];
      for (const mp of metaPaths) {
        if (typeof mp === "string" && mp.trim()) items.push({ path: mp });
      }
      const videos = [];
      const images = [];
      for (const m of items) {
        const raw =
          typeof m?.path === "string"
            ? m.path
            : typeof m?.url === "string" && /^(?:media|file):/i.test(m.url)
            ? m.url
            : "";
        const p = resolveMediaPath(stateRoot, raw);
        if (!p) continue;
        const ct = String(m?.contentType ?? "").toLowerCase();
        if (m?.kind === "video" || ct.startsWith("video/") || /\.(?:mp4|mov|mkv|webm|m4v|avi)$/i.test(p)) {
          if (!isBotRenderedMediaPath(p)) videos.push(p);
        } else if (m?.kind === "image" || ct.startsWith("image/") || /\.(?:jpe?g|png|webp|bmp)$/i.test(p)) {
          images.push(p);
        }
      }
      return {
        videos: [...new Set(videos)],
        images: [...new Set(images)],
      };
    }

    async function recoverRecentInboundMediaFallback(rawSignalText, unified = null) {
      const combined = String(rawSignalText ?? "");
      const videoTagMatches = combined.match(/<media:(?:video|document)\b|\[video\s+attachment\b/gi) || [];
      const imageTagMatches = combined.match(/<media:(?:image|photo)\b|\[(?:image|photo)\s+attachment\b/gi) || [];
      const wantsVideo = videoTagMatches.length > 0;
      const wantsImage = imageTagMatches.length > 0;
      if (!wantsVideo && !wantsImage) return { clips: [], images: [] };

      const inboundDir = path.join(stateRoot, "media", "inbound");
      const entries = await readdir(inboundDir, { withFileTypes: true }).catch(() => []);
      const now = Date.now();
      const RECENT_WINDOW_MS = 3 * 60 * 1000;
      const ALBUM_CLUSTER_MS = 45 * 1000;
      const minFreshMtime = Number(unified?.lastMediaConsumedAt || 0);
      const foundVideos = [];
      const foundImages = [];

      for (const ent of entries) {
        if (!ent.isFile()) continue;
        const full = path.join(inboundDir, ent.name);
        const st = await stat(full).catch(() => null);
        if (!st || !st.size || now - st.mtimeMs > RECENT_WINDOW_MS || st.mtimeMs <= minFreshMtime) continue;
        if (wantsVideo && /\.(?:mp4|mov|mkv|webm|m4v|avi)$/i.test(ent.name)) {
          if (!isBotRenderedMediaPath(full)) foundVideos.push({ path: full, mtimeMs: st.mtimeMs });
        } else if (wantsImage && /\.(?:jpe?g|png|webp|bmp)$/i.test(ent.name)) {
          foundImages.push({ path: full, mtimeMs: st.mtimeMs });
        }
      }
      foundVideos.sort((a, b) => a.mtimeMs - b.mtimeMs);
      foundImages.sort((a, b) => a.mtimeMs - b.mtimeMs);

      const pickRecentCluster = (sortedItems, expectedCount) => {
        if (!sortedItems.length) return [];
        const newestMtime = sortedItems[sortedItems.length - 1].mtimeMs;
        const clustered = sortedItems.filter((x) => newestMtime - x.mtimeMs <= ALBUM_CLUSTER_MS);
        const takeCount = Math.max(expectedCount, clustered.length, 1);
        return sortedItems.slice(-Math.min(12, takeCount)).map((x) => x.path);
      };

      return {
        clips: pickRecentCluster(foundVideos, videoTagMatches.length),
        images: pickRecentCluster(foundImages, imageTagMatches.length),
      };
    }

    api.on("message_received", (event, ctx) => {
      const cfg = activeConfig();
      if (!cfg) return;
      const effAcc = activeAccountId(cfg);
      const sender = resolveAuthorizedTarget(ctx, event, cfg, effAcc, activeEntryConfig(cfg));
      if (!sender) return;
      const { videos, images } = extractInboundMediaPaths(event);
      if (event.mediaStagingPending && !videos.length && !images.length) return;

      noteInstantTurnMedia(stateRoot, accountId, sender, event.messageId ?? ctx?.messageId, {
        images,
        clips: videos,
      });

      recordInboundTurn(stateRoot, accountId, sender, {
        text: event.content ?? "",
        images,
        clips: videos,
      }).catch(() => {});
    });

    async function ensureRunnerPaths() {
      const pyBin = path.join(omDir, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
      const runnerScript = path.join(omDir, "studio", "telegram_studio_render.py");
      await Promise.all([access(pyBin), access(runnerScript)]).catch(() => {
        throw new Error("Chưa cài đặt đầy đủ Video Đồ Họa Studio trong Kho ứng dụng.");
      });
      return { pyBin, runnerScript };
    }

    async function checkNotBusy(sender) {
      const lastJob = await readFile(latestPath(sender), "utf8").then((v) => v.trim()).catch(() => "");
      if (!lastJob) return null;
      const prevStPath = statusPath(lastJob);
      const prev = await readJsonSafe(prevStPath);
      if (prev?.state === "running") {
        const stMeta = await stat(prevStPath).catch(() => null);
        if (stMeta && Date.now() - stMeta.mtimeMs < STALE_RUNNING_TTL) {
          return `⏳ Bản dựng Video Đồ Họa Studio (${prev.stage ?? "kết xuất"}) vẫn đang chạy. Xong em gửi MP4 thẳng vào đây nhé!`;
        }
      }
      return null;
    }

    async function buildDraftResponse(sender, promptText, clipsToUse, imagesToUse, existingJobId = "") {
      const busyMsg = await checkNotBusy(sender);
      if (busyMsg) return { text: busyMsg };
      const { pyBin, runnerScript } = await ensureRunnerPaths();
      const draftJobId = existingJobId || `om-${randomUUID().replace(/-/g, "").slice(0, 12)}`;
      const effAcc = activeAccountId(activeConfig());
      const args = [
        "-X", "utf8", runnerScript,
        "--om-root", omDir,
        "--job-id", draftJobId,
        "--prompt", promptText,
        `--telegram-target=${sender}`,
        "--telegram-account", effAcc,
        "--openclaw-root", stateRoot,
        "--plan-only",
      ];
      if (clipsToUse.length) args.push("--clips", ...clipsToUse);
      if (imagesToUse.length) args.push("--images", ...imagesToUse);
      const { stdout } = await execFileAsync(
        pyBin,
        args,
        { cwd: omDir, timeout: 120_000, windowsHide: true, maxBuffer: 6 * MIB }
      );
      const firstBrace = stdout.indexOf("{");
      const lastBrace = stdout.lastIndexOf("}");
      const jsonSlice = firstBrace >= 0 && lastBrace > firstBrace ? stdout.slice(firstBrace, lastBrace + 1) : stdout;
      const parsed = JSON.parse(jsonSlice);
      const formatted = parsed.formatted_script || "📝 Đã soạn kịch bản Studio Pro. Anh nhắn duyệt tự nhiên để em bắt đầu dựng video nhé!";
      await setOmApproval(
        sender,
        { jobId: draftJobId, prompt: promptText, clips: clipsToUse, images: imagesToUse },
        formatted
      );
      return { text: formatted };
    }

    async function launchApprovedRender(sender, awaitingInfo, editNote = "") {
      const busyMsg = await checkNotBusy(sender);
      if (busyMsg) return { text: busyMsg };
      const { pyBin, runnerScript } = await ensureRunnerPaths();
      const jobId = awaitingInfo?.jobId || `om-${randomUUID().replace(/-/g, "").slice(0, 12)}`;
      const basePrompt = awaitingInfo?.prompt || "Tạo video đồ họa Studio Pro";
      const approvedPrompt = editNote
        ? `${basePrompt}. Chỉnh sửa bắt buộc theo yêu cầu của anh trước khi kết xuất: ${editNote}`
        : basePrompt;
      const approvedClips = Array.isArray(awaitingInfo?.clips)
        ? awaitingInfo.clips.map((p) => resolveMediaPath(stateRoot, p)).filter(Boolean)
        : [];
      const approvedImages = Array.isArray(awaitingInfo?.images)
        ? awaitingInfo.images.map((p) => resolveMediaPath(stateRoot, p)).filter(Boolean)
        : [];

      await clearOmApproval(sender);
      await mkdir(deliveryDir, { recursive: true });
      const stFile = statusPath(jobId);
      await writeFile(stFile, JSON.stringify({ job_id: jobId, state: "running", stage: "starting" }), { mode: 0o600 });
      await writeFile(latestPath(sender), jobId, { mode: 0o600 });
      await writeFile(pendingPath(sender, jobId), "", { mode: 0o600 });
      await updateUnifiedSession(stateRoot, accountId, sender, (cur, now) => ({
        activeApp: "openmontage-video",
        stage: "rendering",
        jobId,
        topic: approvedPrompt,
        clips: markMediaEntriesConsumed(cur.clips),
        images: markMediaEntriesConsumed(cur.images),
        lastMediaConsumedAt: now,
        holdForMoreMedia: false,
        recentMessages: [],
        handoff: null,
      }));

      const effAcc = activeAccountId(activeConfig());
      const spawnArgs = [
        "-X", "utf8", runnerScript,
        "--om-root", omDir,
        "--job-id", jobId,
        "--prompt", approvedPrompt,
        "--status-file", stFile,
        `--telegram-target=${sender}`,
        "--telegram-account", effAcc,
        "--openclaw-root", stateRoot,
        "--approved",
      ];
      if (approvedClips.length) spawnArgs.push("--clips", ...approvedClips);
      if (approvedImages.length) spawnArgs.push("--images", ...approvedImages);
      const proc = spawn(pyBin, spawnArgs, {
        cwd: omDir,
        stdio: "ignore",
        windowsHide: true,
        detached: true,
      });
      const markSpawnFailure = async (rawErr, fallbackStage = "starting") => {
        const detail = String(rawErr || "Không thể khởi động tiến trình dựng")
          .replace(/\r?\n/g, " ")
          .slice(0, 300);
        api.logger?.error?.(`OpenMontage render process failed: ${detail}`);
        const cur = await readJsonSafe(stFile);
        if (cur && cur.state && cur.state !== "running") return;
        await writeFile(
          stFile,
          JSON.stringify({ job_id: jobId, state: "failed", stage: cur?.stage || fallbackStage, error: detail }, null, 2),
          { mode: 0o600 }
        ).catch(() => {});
      };
      proc.once("error", (err) => {
        void markSpawnFailure(err?.message || err, "starting");
      });
      proc.once("exit", (code, sig) => {
        if ((code !== 0 && code !== null) || sig) {
          const reason = sig
            ? `Tiến trình dựng dừng đột ngột (tín hiệu ${sig})`
            : `Tiến trình dựng thoát sớm (mã lỗi ${code})`;
          void markSpawnFailure(reason, "starting");
        }
      });
      proc.unref();

      if (editNote) {
        return {
          text: "🎬 Đã ghi nhận chỉnh sửa và chốt duyệt luôn! Em đang cập nhật kịch bản & sản xuất ngay Video Đồ Họa Studio Pro (Giọng Piper Quang Huy · Ảnh & B-Roll · Nhạc nền & SFX Full HD), xong em gửi MP4 thẳng vào đây nhé.",
        };
      }
      return {
        text: "🎬 Đã nhận lệnh duyệt! Em bắt đầu sản xuất Video Đồ Họa Studio Pro (Đa cảnh chuyển động · Giọng Piper Quang Huy · Ảnh & B-Roll · Nhạc nền & SFX Full HD). Hoàn tất em gửi MP4 thẳng vào đây nhé.",
      };
    }

    async function buildStatusReply(sender) {
      const lastJob = await readFile(latestPath(sender), "utf8").then((v) => v.trim()).catch(() => "");
      if (!lastJob) return { text: "Chưa có bản dựng Video Đồ Họa Studio nào đang chạy. Anh gửi chủ đề hoặc /videodohoa nhé!" };
      const st = await readJsonSafe(statusPath(lastJob));
      if (!st) return { text: "⏳ Em đang khởi tạo bản dựng Video Đồ Họa Studio..." };
      if (st.state === "running") {
        const stageMap = {
          starting: "khởi tạo dự án",
          planning: "biên tập phân cảnh",
          "analyzing-footage": "phân tích & cắt khoảng lặng clip",
          "stitching-footage": "ghép mượt các clip",
          "enhancing-overlays": "chèn B-Roll & thẻ đồ họa",
          "voice-and-visuals": "thu giọng Quang Huy & chuẩn bị hình ảnh/B-Roll",
          "sound-design": "hòa âm nhạc nền & hiệu ứng SFX",
          render: "kết xuất MP4 Full HD",
        };
        return { text: `⏳ Video Đồ Họa Studio đang xử lý bước: ${stageMap[st.stage] || st.stage || "kết xuất"} — hoàn tất em gửi MP4 ngay cho anh nhé!` };
      }
      if (st.state === "failed") return { text: `❌ Bản dựng gặp lỗi: ${st.error ?? ""}` };
      await updateUnifiedSession(stateRoot, accountId, sender, (cur) =>
        cur.activeApp && cur.activeApp !== "openmontage-video"
          ? {}
          : { activeApp: "openmontage-video", stage: "done", jobId: lastJob }
      ).catch(() => {});
      return { text: "✅ Video Đồ Họa Studio đã hoàn tất rồi anh! Anh nhắn “Gửi lại video” nếu muốn em gửi lại file MP4 nhé." };
    }

    async function buildResendReply(sender) {
      const lastJob = await readFile(latestPath(sender), "utf8").then((v) => v.trim()).catch(() => "");
      if (!lastJob) return { text: "Chưa có video nào để gửi lại anh ạ." };
      const st = await readJsonSafe(statusPath(lastJob));
      if (st?.state === "done" && st.mp4_path) {
        const sentNow = await deliverJob(sender, lastJob, AbortSignal.timeout(120_000), { forceResend: true }).catch(() => false);
        if (!sentNow) {
          const cur = await readJsonSafe(statusPath(lastJob));
          if (cur && cur.direct_delivery === "sent") {
            delete cur.direct_delivery;
            await writeFile(statusPath(lastJob), JSON.stringify(cur, null, 2), { mode: 0o600 }).catch(() => {});
          }
          await writeFile(pendingPath(sender, lastJob), "", { mode: 0o600 }).catch(() => {});
        }
        return { text: "Em đang gửi lại MP4 Video Đồ Họa Studio vào đây cho anh nhé!" };
      }
      await writeFile(pendingPath(sender, lastJob), "", { mode: 0o600 });
      return { text: "Em đang gửi lại MP4 Video Đồ Họa Studio vào đây cho anh nhé!" };
    }

    async function handleSlashCommand(sender, rawArgs, { extraClips = [], extraImages = [] } = {}) {
      try {
        await mkdir(deliveryDir, { recursive: true });
        const unified = await readUnifiedSession(stateRoot, accountId, sender);
        const clips = [
          ...new Set(
            [...extraClips, ...unified.clips.filter((x) => !x.consumed).map((x) => x.path)].filter(
              (p) => p && !isBotRenderedMediaPath(p)
            )
          ),
        ];
        const images = [...new Set([...extraImages, ...unified.images.filter((x) => !x.consumed).map((x) => x.path)].filter(Boolean))];
        let prompt = stripReplyAndMediaTags(rawArgs);

        if (!prompt) {
          const combinedRecent = unified.recentMessages.map((m) => m.text).join(". ").trim();
          if (combinedRecent) {
            prompt = combinedRecent;
          } else if (unified.topic) {
            prompt = unified.topic;
          } else if (clips.length > 0) {
            prompt = "Biên tập và ghép nối video quay sẵn chuyên nghiệp";
          } else if (images.length > 0) {
            prompt = "Tạo video kỷ niệm ấn tượng từ hình ảnh đính kèm";
          } else {
            return { text: HELP_TEXT };
          }
        }

        const norm = plainVi(prompt);
        if (/^(?:xoa|bo)\s+(?:video|clip|anh|hinh|tep)/.test(norm)) {
          await updateUnifiedSession(stateRoot, accountId, sender, { images: [], clips: [], recentMessages: [] });
          return { text: "🗑️ Đã xóa danh sách ảnh và clip đính kèm trước đó." };
        }

        const localAwaiting = await getLocalAwaiting(sender, unified);
        if (localAwaiting && /^(?:duyet|ok|oke|okay|dong y|chot)[!.?\s]*$/.test(norm)) {
          return launchApprovedRender(sender, localAwaiting);
        }

        // Clear MC Video awaiting if user explicitly switched via /videodohoa
        await rm(path.join(mcDeliveryDir, `${senderKey(sender)}.awaiting.json`), { force: true }).catch(() => {});
        return await buildDraftResponse(sender, prompt, clips, images);
      } catch (err) {
        api.logger?.error?.(`Video Do Hoa Studio slash error: ${err?.stack || err}`);
        return { text: `❌ Không xử lý được yêu cầu Video Đồ Họa Studio: ${String(err?.stderr || err?.message || err).trim().slice(0, 240)}` };
      }
    }

    for (const cmdName of ["openmontage", "videodohoa", "vdh", "dohoa", "omvideo"]) {
      api.registerCommand({
        name: cmdName,
        description: "Tạo video đồ họa Studio Pro đa cảnh hoặc biên tập ghép nối video quay sẵn Full HD",
        channels: ["telegram"],
        requireAuth: false,
        acceptsArgs: true,
        async handler(ctx) {
          const cfg = ctx.config ?? activeConfig();
          const effAcc = activeAccountId(cfg);
          const sender = resolveAuthorizedTarget(ctx, null, cfg, effAcc, activeEntryConfig(cfg));
          if (!sender || !authorizedTargets(cfg).includes(sender)) {
            return { text: `Lệnh /${cmdName} chỉ dùng trong chat riêng của chủ sở hữu hoặc nhóm Telegram được cấp quyền.` };
          }
          return handleSlashCommand(sender, ctx.args ?? "");
        },
      });
    }

    for (const helpCmd of ["ungdung", "lenhtat"]) {
      api.registerCommand({
        name: helpCmd,
        description: "Xem danh sách ứng dụng và bảng tên viết tắt ra lệnh nhanh qua Telegram",
        channels: ["telegram"],
        requireAuth: false,
        acceptsArgs: true,
        async handler(ctx) {
          const cfg = ctx.config ?? activeConfig();
          const effAcc = activeAccountId(cfg);
          const sender = resolveAuthorizedTarget(ctx, null, cfg, effAcc, activeEntryConfig(cfg));
          if (!sender || !authorizedTargets(cfg).includes(sender)) {
            return { text: `Lệnh /${helpCmd} chỉ dùng trong chat riêng của chủ sở hữu hoặc nhóm Telegram được cấp quyền.` };
          }
          return { text: APP_SHORTCUTS_GUIDE };
        },
      });
    }

    function cleanClipDisplayName(clipPath) {
      return path.basename(String(clipPath || "")).replace(/---[0-9a-f-]{20,}(?=\.[^.]+$)/i, "");
    }

    async function formatStagedClipsBadge(clipPaths) {
      const visible = clipPaths.slice(0, 6);
      const labels = [];
      for (const cp of visible) {
        const base = cleanClipDisplayName(cp);
        const st = await stat(cp).catch(() => null);
        const mb = st?.size ? `${(st.size / MIB).toFixed(1)} MB` : "";
        labels.push(mb ? `${base} (${mb})` : base);
      }
      if (clipPaths.length > visible.length) {
        labels.push(`+${clipPaths.length - visible.length} video khác`);
      }
      return labels.join(", ");
    }

    api.on("before_dispatch", async (event, ctx) => {
      if (ctx.channelId !== "telegram" || typeof event.content !== "string") return;
      const cfg = activeConfig();
      if (!cfg) return;
      const effAcc = activeAccountId(cfg);
      if (ctx.accountId && ctx.accountId !== effAcc) return;
      const sender = resolveAuthorizedTarget(ctx, event, cfg, effAcc, activeEntryConfig(cfg));
      if (!sender || !authorizedTargets(cfg).includes(sender)) return;

      try {
        let unified = await readUnifiedSession(stateRoot, accountId, sender);
        let turnMedia = getInstantTurnMedia(accountId, sender, event.messageId ?? ctx?.messageId);
        const rawCombinedSignal = `${event.content || ""}\n${event.body || ""}`;
        const cleanUserText = stripReplyAndMediaTags(
          typeof event.body === "string" && event.body.trim() && !event.content.trim() ? event.body : event.content
        );
        const normUserText = plainVi(cleanUserText);

        if (/^\/?(?:ungdung|lenhtat|dsungdung|danh\s+sach\s+(?:ung\s+dung|lenh\s+tat|viet\s+tat))[!.?\s]*$/i.test(normUserText)) {
          return { handled: true, text: APP_SHORTCUTS_GUIDE };
        }

        // Guard 1: Intercept ALL Telegram media download failures (oversize >20MB, partial multi-video batch, or network timeout)
        // Clear consumed stale clips from older jobs while preserving any unconsumed clips already gathered in the current multi-video batch!
        const mediaFail = parseMediaDownloadFailure(event.content) || parseMediaDownloadFailure(event.body);
        if (mediaFail || hasMediaDownloadFailure(event.content) || hasMediaDownloadFailure(event.body)) {
          const reason = mediaFail?.reason || "timeout";
          if (unified.stage !== "awaiting_approval") {
            await clearOmApproval(sender);
          }
          const updatedAfterFail = await updateUnifiedSession(stateRoot, accountId, sender, (cur, now) => {
            const unconsumedPrev = cur.clips.filter((c) => !c.consumed);
            const newestUnconsumedAt = unconsumedPrev.reduce((mx, x) => Math.max(mx, Number(x.addedAt || 0)), 0);
            const preserveActiveMultiUpload =
              reason === "partial_batch" ||
              Boolean(cur.holdForMoreMedia) ||
              (!cleanUserText && unconsumedPrev.length > 0 && newestUnconsumedAt > 0 && now - newestUnconsumedAt <= 60_000);
            const baseUnconsumed = preserveActiveMultiUpload ? unconsumedPrev : [];
            const byPath = new Map(baseUnconsumed.map((x) => [x.path, x]));
            for (const p of turnMedia.clips) {
              const rp = resolveMediaPath(stateRoot, p);
              if (rp) {
                byPath.set(rp, { path: rp, addedAt: now, expires: now + 2 * 60 * 60 * 1000, consumed: false });
              }
            }
            const keptClips = [...byPath.values()].slice(-12);
            return {
              activeApp: cur.activeApp || "openmontage-video",
              stage: cur.stage === "awaiting_approval" ? "awaiting_approval" : "awaiting_media",
              clips: keptClips,
              holdForMoreMedia: keptClips.length > 0,
              ...(cleanUserText ? { topic: cleanUserText } : {}),
            };
          });
          const keptPaths = updatedAfterFail.clips.map((c) => c.path);
          const keptBadge = keptPaths.length ? await formatStagedClipsBadge(keptPaths) : "";
          const savedPromptLine = cleanUserText
            ? `\n• Em vẫn giữ sẵn yêu cầu *“${cleanUserText.slice(0, 120)}”* của anh.`
            : "";

          if (reason === "partial_batch") {
            const okCount = Math.max(turnMedia.clips.length, Math.max(0, (mediaFail?.totalCount || 0) - (mediaFail?.failedCount || 0)));
            return {
              handled: true,
              text:
                `⚠️ Anh vừa gửi gộp **${mediaFail.totalCount} tệp** cùng lúc nhưng Telegram mới tải kịp **${okCount}/${mediaFail.totalCount} tệp**` +
                (keptBadge ? ` (**${keptBadge}**)` : "") +
                `, còn **${mediaFail.failedCount} tệp** chưa tải được (do quá hạn 120 giây tải chùm hoặc tệp nặng trên 20 MB).` +
                savedPromptLine +
                `\n👉 Em đã lưu sẵn ${keptPaths.length} video vừa nhận (và xóa hẳn video cũ trước đó). Anh gửi bổ sung **${mediaFail.failedCount} video còn thiếu** (gửi từng tệp dưới 20 MB sẽ nhanh hơn) để em ghép đủ trọn bộ nhé!`,
            };
          }

          if (reason === "oversize") {
            const limitLbl = mediaFail?.limitLabel || "20 MB";
            return {
              handled: true,
              text:
                `⚠️ Video anh vừa gửi vượt giới hạn tải xuống **${limitLbl}/tệp** của Telegram Bot API (thường gặp với file \`.MOV\` 4K gốc trên điện thoại).` +
                (keptBadge
                  ? `\n• Em vẫn đang giữ **${keptPaths.length} video** hợp lệ anh vừa tải lên trong đợt này (**${keptBadge}**).`
                  : "\n• Em đã xóa bộ nhớ đệm video cũ để tránh dựng nhầm sang video trước.") +
                savedPromptLine +
                "\n👉 Anh nén nhẹ video về HD 720p/1080p dưới 20 MB (hoặc cắt thành 2–3 đoạn ngắn gửi cùng lúc, hoặc mở bàn dựng `http://127.0.0.1:4750` trên máy để kéo thả file dung lượng lớn) rồi gửi lại giúp em nhé!",
            };
          }

          return {
            handled: true,
            text:
              "⚠️ Tệp video anh vừa gửi bị nghẽn mạng từ máy chủ Telegram nên chưa kịp tải xuống máy" +
              (keptBadge
                ? ` (em vẫn giữ sẵn **${keptPaths.length} video** đã nhận trong đợt này: **${keptBadge}**).`
                : " (em đã xóa bộ nhớ đệm cũ để tránh dựng nhầm sang video trước).") +
              savedPromptLine +
              "\n👉 Anh bấm gửi lại tệp video đó (nếu gửi nhiều file `.MOV` nặng, gửi từng file dưới 20 MB sẽ ổn định hơn) giúp em nhé!",
          };
        }

        // Layer-2 Fallback: If `message_received` was delayed/skipped or messageId differed, scan `media/inbound` directly
        // whenever OpenClaw's dispatch payload indicates an attached video/image (`<media:video>` or `[Video attachment...]`)!
        if (turnMedia.clips.length === 0 && turnMedia.images.length === 0) {
          const recovered = await recoverRecentInboundMediaFallback(rawCombinedSignal, unified);
          if (recovered.clips.length > 0 || recovered.images.length > 0) {
            turnMedia = recovered;
            noteInstantTurnMedia(stateRoot, accountId, sender, event.messageId ?? ctx?.messageId, recovered);
            unified = await recordInboundTurn(stateRoot, accountId, sender, {
              text: cleanUserText,
              images: recovered.images,
              clips: recovered.clips,
            });
          }
        }

        // Preserve ALL clips in the current batch in exact chronological upload order (`1 -> 2 -> 3...`).
        // Stale clips from finished/older jobs are already pruned by `recordInboundTurn` via `consumed` tracking!
        const sessionClips = unified.clips
          .filter((x) => !x.consumed)
          .map((x) => resolveMediaPath(stateRoot, x.path))
          .filter((p) => p && !isBotRenderedMediaPath(p));
        const chronologicalClips = [...new Set([...sessionClips, ...turnMedia.clips].filter((p) => p && !isBotRenderedMediaPath(p)))];
        const wantsOnlyLatestClip =
          chronologicalClips.length > 1 &&
          /\bchi\s+(?:lay|dung|chon|giu)\s+(?:1\s+|mot\s+)?(?:video|clip)\s+(?:cuoi(?:\s+cung)?|moi\s+nhat)\b/.test(
            normUserText
          );
        const allClips = wantsOnlyLatestClip ? [chronologicalClips[chronologicalClips.length - 1]] : chronologicalClips;
        const allImages = [
          ...new Set(
            [...unified.images.filter((x) => !x.consumed).map((x) => resolveMediaPath(stateRoot, x.path)), ...turnMedia.images].filter(
              Boolean
            )
          ),
        ];

        // Guard 2: Intercept captionless single OR multi-video uploads cleanly without hijacking other active apps
        if (!cleanUserText && (turnMedia.clips.length > 0 || turnMedia.images.length > 0)) {
          const localAwaitingPending = await getLocalAwaiting(sender, unified);
          if (localAwaitingPending && unified.activeApp === "openmontage-video" && unified.stage === "awaiting_approval") {
            const mergedClips = allClips.length > 0 ? allClips : turnMedia.clips;
            const mergedImages = allImages.length > 0 ? allImages : turnMedia.images;
            await setOmApproval(
              sender,
              { ...localAwaitingPending, clips: mergedClips, images: mergedImages },
              unified.draftSummary,
              { consumeMedia: false }
            );
            const clipInfo = mergedClips.length ? await formatStagedClipsBadge(mergedClips) : "";
            return {
              handled: true,
              text:
                turnMedia.clips.length > 0
                  ? mergedClips.length > 1
                    ? `📹 Đã nhận và gom đủ **${mergedClips.length} video** của anh (**${clipInfo}**) vào kịch bản Video Đồ Họa Studio hiện tại! Anh có thể gửi thêm clip nữa hoặc nhắn **“Duyệt”** để em dựng ngay trọn bộ nhé.`
                    : `📹 Đã nhận và thay thế bằng video mới của anh (**${clipInfo}**) vào kịch bản Video Đồ Họa Studio hiện tại! Anh có thể gửi tiếp clip thứ 2 hoặc nhắn **“Duyệt”** để em dựng ngay nhé.`
                  : `🖼️ Đã nhận và gắn ảnh mới của anh (${mergedImages.length} ảnh) vào kịch bản hiện tại! Anh nhắn “Duyệt” để em xuất video ngay nhé.`,
            };
          }
          // Yield to MC Video or other active apps ONLY when they are actively mid-workflow (awaiting_approval / rendering)
          if (
            unified.activeApp &&
            unified.activeApp !== "openmontage-video" &&
            (unified.stage === "awaiting_approval" || unified.stage === "rendering")
          ) {
            const mcPluginActive =
              unified.activeApp === "mc-video" &&
              cfg?.plugins?.enabled !== false &&
              cfg?.plugins?.entries?.["phongbanai-video"]?.enabled === true;
            if (mcPluginActive || turnMedia.clips.length === 0) {
              return;
            }
            const clipInfoOther = await formatStagedClipsBadge(allClips.length ? allClips : turnMedia.clips);
            return {
              handled: true,
              text: `📹 Em đã nhận và lưu sẵn **${(allClips.length ? allClips : turnMedia.clips).length} video** (${clipInfoOther}) vào phiên hiện tại rồi ạ! Anh nhắn tiếp yêu cầu hoặc “Duyệt” để tiếp tục nhé.`,
            };
          }
          if (turnMedia.clips.length > 0) {
            const stagedBatch = allClips.length ? allClips : turnMedia.clips;
            const clipInfo = await formatStagedClipsBadge(stagedBatch);
            const pendingTopicHint =
              unified.stage === "awaiting_media" && unified.topic
                ? `\n💡 Em vẫn nhớ yêu cầu vừa rồi của anh (*“${unified.topic.slice(0, 110)}”*) — nếu đã gửi đủ tất cả clip, anh nhắn **“Lên kịch bản”** để em soạn ngay nhé!`
                : "";
            if (stagedBatch.length > 1) {
              return {
                handled: true,
                text:
                  `📹 Em đã nhận và gom sẵn **${stagedBatch.length} video** cho bản dựng mới của anh: **${clipInfo}**!\n` +
                  "• Nếu còn clip muốn ghép chung, anh cứ gửi tiếp ngay bên dưới.\n" +
                  `• Khi đã gửi đủ, anh nhắn yêu cầu dựng (VD: *“vdh ghép ${stagedBatch.length} video này nói về cuộc sống”* hoặc *“Hậu kỳ cắt khoảng lặng ghép các clip này”*) nhé!` +
                  pendingTopicHint,
              };
            }
            return {
              handled: true,
              text:
                `📹 Em đã nhận và lưu sẵn video mới của anh rồi ạ: **${clipInfo}**!\n` +
                "• **Nếu dùng nhiều video**: anh cứ gửi tiếp các clip tiếp theo vào đây, em sẽ tự gom chung theo đúng thứ tự.\n" +
                "• **Lên kịch bản ngay**: nhắn chủ đề bên dưới (VD: *“Dùng video đồ họa nói về cuộc sống thoải mái”* hoặc *“Hậu kỳ cắt khoảng lặng video này”*)." +
                pendingTopicHint,
            };
          }
          // When idle (no active video app), pass captionless images through so general OCR/assistant workflows work normally
          if (unified.activeApp !== "openmontage-video") {
            return;
          }
          return {
            handled: true,
            text:
              "🖼️ Em đã nhận và lưu sẵn ảnh đính kèm của anh rồi ạ! Anh nhắn tiếp chủ đề hoặc yêu cầu tạo video ở tin nhắn tiếp theo để em lên kịch bản ngay nhé.",
          };
        }

        // Guard 3: Direct verification / receipt / filename questions ("video này e nhận đc ko?", "gửi lại video này xem IMG_4063.mp4 xem đúng ko", "nhận được mấy video?")
        // Must NEVER misroute input-clip checks into `resend_video` (old rendered MP4) or OpenClaw embedded LLM!
        const isReceiptQuestion =
          /\b(?:nhan\s+(?:dc|duoc|du)\b|(?:ko|khong|chua)\s+nhan\s+(?:dc|duoc|du)|xem\s+dung\s*(?:video|clip|tep|file|ko|khong|chua)?|(?:video|clip)\s+vua\s+gui|may\s+(?:video|clip)|bao\s+nhieu\s+(?:video|clip)|dang\s+(?:giu|dung|chon)\s+(?:nhung\s+|may\s+)?(?:video|clip)|su\s+dung\s+lai\s+(?:video|clip)\s+cu|toan\s+nhan\s+(?:video|clip)\s+cu|gui\s+lai\s+(?:video|clip)[\s\S]*xem)\b/.test(
            normUserText
          );
        if (isReceiptQuestion) {
          if (allClips.length === 0) {
            return {
              handled: true,
              text:
                "⚠️ Hiện tại trong phiên làm việc mới **chưa có tệp video nào** lưu thành công trên máy (tệp anh gửi trước đó có thể nặng trên 20 MB hoặc bị nghẽn mạng khi tải từ Telegram).\n" +
                "👉 Anh gửi lại tệp video (dưới 20 MB/tệp) vào đây để em kiểm tra và báo tên file ngay khi nhận được nhé!",
            };
          }
          const fullBadge = await formatStagedClipsBadge(allClips);
          const askedFileMatch = /\b((?:img|vid|dsc|dji|pxl|mvi)_[a-z0-9_-]+(?:\.[a-z0-9]{2,4})?|[a-z0-9_-]+\.(?:mp4|mov|mkv|webm|m4v|avi))\b/i.exec(
            cleanUserText
          );
          if (askedFileMatch) {
            const askedRaw = askedFileMatch[1];
            const askedStem = askedRaw.replace(/\.[a-z0-9]{2,4}$/i, "").toLowerCase();
            const matchedClip = allClips.find((cp) => cleanClipDisplayName(cp).toLowerCase().includes(askedStem));
            if (!matchedClip) {
              return {
                handled: true,
                text:
                  `⚠️ Em kiểm tra thì trong bộ nhớ hiện tại **chưa có tệp ${askedRaw}** (hiện chỉ đang lưu **${allClips.length} video**: **${fullBadge}**).\n` +
                  `• Có thể tệp **${askedRaw}** vượt quá 20 MB hoặc bị nghẽn mạng lúc tải từ Telegram — anh gửi lại riêng tệp **${askedRaw}** giúp em nhé!`,
              };
            }
            const matchedBadge = await formatStagedClipsBadge([matchedClip]);
            return {
              handled: true,
              text:
                `✅ Chuẩn xác 100% ạ — em **đã nhận đúng tệp ${matchedBadge}** của anh!\n` +
                `• Danh sách video đang chọn cho bản dựng mới (**${allClips.length} video**): **${fullBadge}**\n` +
                "• Anh nhắn chủ đề hoặc yêu cầu dựng (hoặc nhắn *“Lên kịch bản”* nếu đã nói chủ đề ở trên) để em lên kịch bản ngay trên đúng bộ video này nhé!",
            };
          }
          return {
            handled: true,
            text:
              `✅ Dạ em **đã nhận đầy đủ ${allClips.length} video** làm tư liệu chính: **${fullBadge}**!\n` +
              "• Nếu muốn ghép thêm clip khác, anh cứ gửi tiếp vào đây.\n" +
              "• Hoặc nhắn chủ đề muốn dựng (VD: *“Dùng video đồ họa nói về cuộc sống thoải mái”*) để em lên kịch bản ngay trên đúng các tệp này nhé!",
          };
        }

        // Guard 3b: When waiting for media retry (`stage === "awaiting_media"`) and user sends follow-up topic details without media yet
        if (
          unified.stage === "awaiting_media" &&
          turnMedia.clips.length === 0 &&
          turnMedia.images.length === 0 &&
          cleanUserText &&
          !/^\/?(?:huy|thoi|bo|xoa)\b/i.test(normUserText)
        ) {
          if (allClips.length > 0 && /\b(?:len\s+kich\s+ban|lam\s+luon|dung\s+luon|tao\s+luon|ok\s+lam)\b/.test(normUserText)) {
            const topicToUse = unified.topic || cleanUserText;
            const reply = await buildDraftResponse(sender, topicToUse, allClips, allImages);
            return { handled: true, text: reply.text };
          }
          if (allClips.length === 0) {
            const mergedPendingTopic =
              unified.topic && !unified.topic.toLowerCase().includes(cleanUserText.toLowerCase())
                ? `${unified.topic}. ${cleanUserText}`
                : cleanUserText;
            await updateUnifiedSession(stateRoot, accountId, sender, {
              activeApp: unified.activeApp || "openmontage-video",
              stage: "awaiting_media",
              topic: mergedPendingTopic,
            });
            return {
              handled: true,
              text:
                `📝 Em đã ghi nhận yêu cầu: *“${mergedPendingTopic.slice(0, 140)}”*!\n` +
                "👉 Hiện em vẫn đang chờ anh gửi lại tệp video (dưới 20 MB/tệp) vào đây để gắn vào kịch bản ngay nhé.",
            };
          }
        }

        if (turnMedia.clips.length === 0 && !shouldConsultAiRouter(event.content, unified)) return;

        const decision = await classifyContextualIntent({
          stateRoot,
          appEnvDir: omDir,
          accountId,
          sender,
          userMessage: event.content,
          unifiedSession: unified,
        });

        if (decision.from_shortcut) {
          if (decision.target_app === "openmontage-video") {
            const reply = await handleSlashCommand(sender, decision.merged_topic ?? "", {
              extraClips: allClips,
              extraImages: allImages,
            });
            return { handled: true, text: reply.text };
          }
          if (unified.activeApp === "openmontage-video") {
            await clearOmApproval(sender);
            await updateUnifiedSession(stateRoot, accountId, sender, {
              activeApp: decision.target_app === "video-factory-ai" ? "video-factory-ai" : null,
              stage: "idle",
              ...(decision.merged_topic ? { topic: decision.merged_topic } : {}),
              handoff: null,
            });
          }
          return;
        }

        // If THIS message attached a video clip and AI router classified caption as general_chat:
        // - Allow explicit non-editing requests (transcription/STT, summary, translation, Q&A) or active MC-Video sessions to pass through!
        // - Otherwise guard casual remarks on unanalyzed video attachments from OpenClaw 2026.12.1 embedded-agent retry conflicts.
        const hasUnanalyzedVideoTag = /\[video\s+attachment\s+not\s+analyzed:/i.test(rawCombinedSignal);
        const isNonEditingVideoTask =
          /\b(?:chep\s+loi|transcript|subtitles?|boc\s+bang|chuyen\s+(?:am\s+thanh|giong(?:\s+noi)?|tieng|video|clip)\s+(?:thanh|sang|ra)\s+(?:chu|van\s+ban|text)|tom\s+tat|phan\s+tich\s+noi\s+dung|dich\s+(?:video|clip|loi|phu\s+de)|google\s+drive|luu\s+(?:tep|file|video))\b/.test(
            normUserText
          );
        if (
          turnMedia.clips.length > 0 &&
          decision.intent === "general_chat" &&
          hasUnanalyzedVideoTag &&
          !isNonEditingVideoTask &&
          unified.activeApp !== "mc-video"
        ) {
          const stagedBatch = allClips.length ? allClips : turnMedia.clips;
          const clipInfo = await formatStagedClipsBadge(stagedBatch);
          return {
            handled: true,
            text:
              `✅ Dạ em **đã nhận được ${stagedBatch.length > 1 ? `${stagedBatch.length} video` : "video"}** của anh rồi ạ (**${clipInfo}** — đã lưu làm tư liệu chính)!\n` +
              "Anh nhắn yêu cầu dựng video (VD: *“Dùng video đồ họa nói về cuộc sống thoải mái”*) để em lên kịch bản duyệt 1 lần ngay nhé!",
          };
        }

        // 1. Handle cross-app switching cleanly
        if (decision.intent === "switch_app") {
          const carryTopic =
            decision.merged_topic ||
            (unified.stage === "awaiting_approval" ? unified.topic : "") ||
            cleanUserText;
          if (decision.target_app === "openmontage-video") {
            await rm(path.join(mcDeliveryDir, `${senderKey(sender)}.awaiting.json`), { force: true }).catch(() => {});
            const reply = await buildDraftResponse(
              sender,
              carryTopic,
              allClips,
              allImages
            );
            return { handled: true, text: reply.text };
          }
          if (unified.activeApp === "openmontage-video") {
            await clearOmApproval(sender);
            await updateUnifiedSession(stateRoot, accountId, sender, {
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

        // 2. Pass through if this intent targets another app or unrelated general chat
        if (decision.intent === "general_chat" || (decision.target_app && decision.target_app !== "openmontage-video")) {
          return;
        }
        if (!decision.target_app && unified.activeApp !== "openmontage-video") {
          return;
        }

        const localAwaiting = await getLocalAwaiting(sender, unified);
        const hasFreshUnconsumedClips =
          turnMedia.clips.length > 0 ||
          unified.clips.some((c) => !c.consumed || Number(c.addedAt || 0) > Number(localAwaiting?.createdAt || 0));
        const hasFreshUnconsumedImages =
          turnMedia.images.length > 0 ||
          unified.images.some((img) => !img.consumed || Number(img.addedAt || 0) > Number(localAwaiting?.createdAt || 0));

        const resolveEffectiveClips = () =>
          hasFreshUnconsumedClips && allClips.length > 0
            ? allClips
            : localAwaiting?.clips?.length
            ? localAwaiting.clips
            : allClips;
        const resolveEffectiveImages = () =>
          hasFreshUnconsumedImages && allImages.length > 0
            ? allImages
            : localAwaiting?.images?.length
            ? localAwaiting.images
            : allImages;

        switch (decision.intent) {
          case "clear_attachments": {
            await clearOmApproval(sender);
            await updateUnifiedSession(stateRoot, accountId, sender, {
              images: [],
              clips: [],
              recentMessages: [],
              holdForMoreMedia: false,
            });
            return { handled: true, text: "🗑️ Đã xóa danh sách ảnh và clip đính kèm trước đó." };
          }
          case "hold_for_media": {
            await updateUnifiedSession(stateRoot, accountId, sender, { holdForMoreMedia: true });
            return {
              handled: true,
              text:
                decision.reply_text ||
                "Dạ vâng anh, anh cứ gửi tiếp các ảnh hoặc video vào đây nhé, em sẽ tự gom chung vào kịch bản hiện tại chờ anh ạ!",
            };
          }
          case "cancel": {
            await clearOmApproval(sender);
            await updateUnifiedSession(stateRoot, accountId, sender, {
              activeApp: null,
              stage: "idle",
              draftSummary: "",
              handoff: null,
              holdForMoreMedia: false,
            });
            return {
              handled: true,
              text: decision.reply_text || "Dạ em đã hủy bản nháp Video Đồ Họa Studio hiện tại. Khi nào cần làm video mới anh cứ nhắn em nhé!",
            };
          }
          case "check_status": {
            const reply = await buildStatusReply(sender);
            return { handled: true, text: reply.text };
          }
          case "resend_video": {
            if (INPUT_CLIP_VERIFY_RE.test(normUserText) && allClips.length > 0) {
              const fullBadge = await formatStagedClipsBadge(allClips);
              return {
                handled: true,
                text: `✅ Hiện em đang giữ **${allClips.length} video** đầu vào của anh (**${fullBadge}**). Anh nhắn chủ đề hoặc **“Duyệt”** để em xuất bản dựng mới nhé!`,
              };
            }
            const reply = await buildResendReply(sender);
            return { handled: true, text: reply.text };
          }
          case "approve": {
            if (!localAwaiting) {
              const fallbackTopic = unified.topic || cleanUserText;
              const reply = await buildDraftResponse(
                sender,
                fallbackTopic,
                allClips,
                allImages
              );
              return { handled: true, text: reply.text };
            }
            const mergedAwaiting = {
              ...localAwaiting,
              clips: resolveEffectiveClips(),
              images: resolveEffectiveImages(),
            };
            const reply = await launchApprovedRender(sender, mergedAwaiting);
            return { handled: true, text: reply.text };
          }
          case "edit_and_approve": {
            const editNote = decision.edit_instructions || cleanUserText;
            if (!localAwaiting) {
              const reply = await buildDraftResponse(
                sender,
                editNote,
                allClips,
                allImages
              );
              return { handled: true, text: reply.text };
            }
            const mergedAwaiting = {
              ...localAwaiting,
              clips: resolveEffectiveClips(),
              images: resolveEffectiveImages(),
            };
            const reply = await launchApprovedRender(sender, mergedAwaiting, editNote);
            return { handled: true, text: reply.text };
          }
          case "edit_draft": {
            const editNote = decision.edit_instructions || cleanUserText;
            const basePrompt = localAwaiting?.prompt || unified.topic || "";
            const nextPrompt = basePrompt ? `${basePrompt}. Chỉnh sửa kịch bản theo yêu cầu của anh: ${editNote}` : editNote;
            const reply = await buildDraftResponse(
              sender,
              nextPrompt,
              resolveEffectiveClips(),
              resolveEffectiveImages(),
              localAwaiting?.jobId
            );
            return { handled: true, text: reply.text };
          }
          case "create_new": {
            const combinedRecent =
              unified.activeApp === "openmontage-video" || unified.stage === "awaiting_media"
                ? unified.recentMessages
                    .slice(0, -1)
                    .map((m) => m.text)
                    .filter((t) => !t.endsWith("?"))
                    .join(". ")
                : "";
            const fullTopic =
              decision.merged_topic ||
              (cleanUserText.length >= 12 ? cleanUserText : combinedRecent ? `${combinedRecent}. ${cleanUserText}` : cleanUserText);
            const reply = await buildDraftResponse(
              sender,
              fullTopic,
              allClips,
              allImages
            );
            return { handled: true, text: reply.text };
          }
          default:
            return;
        }
      } catch (err) {
        api.logger?.error?.(`Video Do Hoa Studio AI router error: ${err?.stack || err}`);
        return {
          handled: true,
          text: `❌ Không xử lý được yêu cầu Video Đồ Họa Studio: ${String(err?.stderr || err?.message || err).trim().slice(0, 240)}`,
        };
      }
    });
  },
};

#!/usr/bin/env node
/**
 * Live Zalo QR Login Bridge for Em Tro Ly (WPF GUI + Telegram Owner Delivery)
 * - Primary fast path: calls in-process Gateway RPC `web.login.start` + `web.login.wait`
 *   (generates QR in ~3-5s with zero SQLite plugin-lifecycle lease contention!)
 * - Fallback path: spawns `openclaw channels login --channel zalouser --account default --verbose`
 *   for compatibility with isolated unit-test mocks or legacy runtimes
 * - Simultaneously renders QR PNG in WPF GUI and delivers it to Telegram Owner via Bot API
 */

import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

function parseArgs(argv) {
  const opts = {
    root: "",
    stateFile: "",
    qrOut: "",
    ownerId: "",
    accountId: "default",
    timeoutSeconds: 160,
    syncStatus: false,
    force: false,
    telegramApiBase: process.env.EMTROLY_TELEGRAM_API_BASE || "https://api.telegram.org",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === "--root") opts.root = argv[++i] || "";
    else if (a === "--state-file") opts.stateFile = argv[++i] || "";
    else if (a === "--qr-out") opts.qrOut = argv[++i] || "";
    else if (a === "--owner-id") opts.ownerId = argv[++i] || "";
    else if (a === "--account") opts.accountId = argv[++i] || "default";
    else if (a === "--timeout-seconds") opts.timeoutSeconds = Number(argv[++i] || "160");
    else if (a === "--sync-status") opts.syncStatus = true;
    else if (a === "--force") opts.force = true;
  }
  if (!opts.root) {
    throw new Error("Missing required --root");
  }
  if (!opts.syncStatus && (!opts.stateFile || !opts.qrOut)) {
    throw new Error("Missing required --state-file or --qr-out");
  }
  return opts;
}

function writePersistentZaloStatus(root, payload) {
  try {
    const stateDir = path.join(root, "state");
    fs.mkdirSync(stateDir, { recursive: true, mode: 0o700 });
    const dst = path.join(stateDir, "emtroly-zalo-status.json");
    const tmp = `${dst}.tmp-${process.pid}`;
    fs.writeFileSync(
      tmp,
      JSON.stringify({ updatedAt: Date.now(), ...payload }),
      { encoding: "utf8", mode: 0o600 },
    );
    fs.renameSync(tmp, dst);
  } catch {}
}

function stripAnsi(text) {
  return String(text || "").replace(/\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])/g, "");
}

function writeState(stateFile, payload) {
  const tmp = `${stateFile}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify({ updatedAt: Date.now(), ...payload }), { encoding: "utf8", mode: 0o600 });
  fs.renameSync(tmp, stateFile);
}

function isValidPngBuffer(bytes) {
  return Boolean(
    bytes &&
      bytes.length >= 24 &&
      bytes[0] === 0x89 &&
      bytes[1] === 0x50 &&
      bytes[2] === 0x4e &&
      bytes[3] === 0x47,
  );
}

function decodeQrDataUrlToPngBuffer(qrDataUrl) {
  if (typeof qrDataUrl !== "string" || !qrDataUrl.trim()) return null;
  const raw = qrDataUrl.trim().replace(/^data:image\/[a-zA-Z0-9.+-]+;base64,/i, "");
  try {
    const buf = Buffer.from(raw, "base64");
    return isValidPngBuffer(buf) ? buf : null;
  } catch {
    return null;
  }
}

function resolveCliEntry(root) {
  const instPath = path.join(root, "installer-instance.json");
  if (fs.existsSync(instPath)) {
    try {
      const inst = JSON.parse(fs.readFileSync(instPath, "utf8"));
      if (inst.cli_entry && fs.existsSync(inst.cli_entry)) return inst.cli_entry;
    } catch {}
  }
  const rtRoot = path.join(root, "runtime");
  if (fs.existsSync(rtRoot)) {
    try {
      const dirs = fs
        .readdirSync(rtRoot, { withFileTypes: true })
        .filter((d) => d.isDirectory())
        .map((d) => d.name)
        .sort()
        .reverse();
      for (const dirName of dirs) {
        const cand = path.join(rtRoot, dirName, "node_modules", "openclaw", "openclaw.mjs");
        if (fs.existsSync(cand)) return cand;
      }
    } catch {}
  }
  const fallback = path.join(root, "runtime", "2026.12.12", "node_modules", "openclaw", "openclaw.mjs");
  if (fs.existsSync(fallback)) return fallback;
  throw new Error("Không tìm thấy tệp thực thi OpenClaw CLI.");
}

function ensureZalouserPairingAndOpenGroupTagPolicy(root, accountId = "default") {
  const cfgPath = path.join(root, "openclaw.json");
  if (!fs.existsSync(cfgPath)) return false;
  try {
    const raw = fs.readFileSync(cfgPath, "utf8").replace(/^\uFEFF/, "");
    const cfg = JSON.parse(raw);
    const channels = (cfg.channels && typeof cfg.channels === "object") ? cfg.channels : (cfg.channels = {});
    const zChan = (channels.zalouser && typeof channels.zalouser === "object")
      ? channels.zalouser
      : (channels.zalouser = { enabled: true });
    zChan.enabled = true;
    const zAccounts = (zChan.accounts && typeof zChan.accounts === "object")
      ? zChan.accounts
      : (zChan.accounts = {});
    const zAcc = (zAccounts[accountId] && typeof zAccounts[accountId] === "object")
      ? zAccounts[accountId]
      : (zAccounts[accountId] = { enabled: true });
    zAcc.enabled = true;

    for (const policy of [zChan, zAcc]) {
      policy.dmPolicy = "pairing";
      if (Array.isArray(policy.allowFrom)) {
        const cleaned = policy.allowFrom.filter((x) => String(x) !== "*");
        if (cleaned.length > 0) policy.allowFrom = cleaned;
        else delete policy.allowFrom;
      }
      policy.groupPolicy = "open";
      if (Array.isArray(policy.groupAllowFrom)) {
        const cleanedGrp = policy.groupAllowFrom.filter((x) => String(x) !== "*");
        if (cleanedGrp.length > 0) policy.groupAllowFrom = cleanedGrp;
        else delete policy.groupAllowFrom;
      }
      const prevGroups = (policy.groups && typeof policy.groups === "object" && !Array.isArray(policy.groups))
        ? { ...policy.groups }
        : {};
      prevGroups["*"] = {
        ...(prevGroups["*"] && typeof prevGroups["*"] === "object" ? prevGroups["*"] : {}),
        enabled: true,
        requireMention: true,
      };
      policy.groups = prevGroups;
    }

    const nextRaw = JSON.stringify(cfg, null, 2) + "\n";
    if (nextRaw !== raw) {
      const tmp = `${cfgPath}.zalo-policy-${process.pid}.tmp`;
      fs.writeFileSync(tmp, nextRaw, { encoding: "utf8", mode: 0o600 });
      fs.renameSync(tmp, cfgPath);
      return true;
    }
  } catch {}
  return false;
}

function resolveAllOwnerIds(root, explicitOwner) {
  const out = [];
  const push = (v) => {
    const s = String(v || "").trim();
    if (/^[1-9]\d*$/.test(s) && !out.includes(s)) out.push(s);
  };
  if (explicitOwner) {
    for (const tok of String(explicitOwner).split(/[,;\s]+/)) {
      const m = tok.trim().match(/^(?:telegram:)?([1-9]\d*)$/);
      if (m) push(m[1]);
    }
  }
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(root, "openclaw.json"), "utf8").replace(/^\uFEFF/, ""));
    for (const item of cfg?.commands?.ownerAllowFrom ?? []) {
      const m = String(item).match(/^(?:telegram:)?([1-9]\d*)$/);
      if (m) push(m[1]);
    }
    for (const item of cfg?.channels?.telegram?.allowFrom ?? []) {
      push(item);
    }
  } catch {}
  return out;
}

function resolveOwnerId(root, explicitOwner) {
  return resolveAllOwnerIds(root, explicitOwner)[0] || "";
}

function readTelegramToken(root) {
  const tokPath = path.join(root, "telegram.token");
  if (fs.existsSync(tokPath)) {
    try {
      const tok = fs.readFileSync(tokPath, "utf8").trim();
      if (tok) return tok;
    } catch {}
  }
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(root, "openclaw.json"), "utf8").replace(/^\uFEFF/, ""));
    const tg = cfg?.channels?.telegram ?? {};
    const defAcc = tg.defaultAccount && tg.accounts?.[tg.defaultAccount]
      ? tg.accounts[tg.defaultAccount]
      : Object.values(tg.accounts ?? {})[0] ?? tg;
    const directTok = defAcc?.botToken ?? tg?.botToken;
    if (typeof directTok === "string" && directTok.trim() && !directTok.includes("${")) {
      return directTok.trim();
    }
    const tfRaw = defAcc?.tokenFile ?? tg?.tokenFile;
    if (typeof tfRaw === "string" && tfRaw.trim()) {
      const cand = path.isAbsolute(tfRaw.trim()) ? tfRaw.trim() : path.join(root, tfRaw.trim());
      if (fs.existsSync(cand)) {
        return fs.readFileSync(cand, "utf8").trim();
      }
    }
  } catch {}
  return "";
}

async function sendTelegramQrPhoto(apiBase, token, ownerId, pngPath, caption) {
  if (!token || !ownerId || !fs.existsSync(pngPath)) {
    return { sent: false, note: "Chưa cấu hình Telegram Owner hoặc Token để gửi kèm qua Telegram." };
  }
  try {
    const bytes = fs.readFileSync(pngPath);
    const form = new FormData();
    form.append("chat_id", ownerId);
    form.append("caption", caption);
    form.append("photo", new Blob([bytes], { type: "image/png" }), "zalo-login-qr.png");
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 18_000);
    try {
      const resp = await fetch(`${apiBase.replace(/\/+$/, "")}/bot${token}/sendPhoto`, {
        method: "POST",
        body: form,
        signal: ctrl.signal,
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data?.ok) {
        const suffix = ownerId.length > 4 ? `...${ownerId.slice(-4)}` : ownerId;
        return { sent: true, note: `✓ Đã gửi đồng thời mã QR vào Telegram Chủ sở hữu (ID ${suffix}).` };
      }
      const desc = String(data?.description || "");
      if (/chat not found|peer_id_invalid|bot can't initiate|bot was blocked|user is deactivated|forbidden/i.test(desc)) {
        const suffix = ownerId.length > 4 ? `...${ownerId.slice(-4)}` : ownerId;
        return {
          sent: false,
          errorCode: "owner_not_started_bot",
          note: `Chủ sở hữu (ID ${suffix}) chưa bấm /start với Bot trên Telegram (hoặc đã chặn Bot). Hãy mở Bot trên Telegram bấm START (/start), hoặc quét trực tiếp mã QR ngay trên màn hình này!`,
        };
      }
      return { sent: false, note: "Tạm chưa gửi được ảnh qua Telegram — bạn hãy quét trực tiếp mã QR trên màn hình này." };
    } finally {
      clearTimeout(timer);
    }
  } catch {
    return { sent: false, note: "Mạng Telegram phản hồi chậm — bạn có thể quét trực tiếp mã QR ngay trên màn hình này." };
  }
}

async function sendTelegramText(apiBase, token, ownerId, text) {
  if (!token || !ownerId) return;
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 12_000);
    try {
      await fetch(`${apiBase.replace(/\/+$/, "")}/bot${token}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({ chat_id: ownerId, text }),
        signal: ctrl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
  } catch {}
}

function extractLastJsonObject(text) {
  if (!text) return null;
  const trimmed = text.trim();
  try {
    return JSON.parse(trimmed);
  } catch {}
  for (let i = trimmed.lastIndexOf("{"); i >= 0; i = trimmed.lastIndexOf("{", i - 1)) {
    try {
      return JSON.parse(trimmed.slice(i));
    } catch {}
  }
  return null;
}

function runGatewayCall(cliEntry, env, method, params, timeoutMs = 20_000) {
  try {
    const res = spawnSync(
      process.execPath,
      [cliEntry, "gateway", "call", method, "--params", JSON.stringify(params), "--timeout", String(timeoutMs), "--json"],
      { env, encoding: "utf8", timeout: timeoutMs + 8_000, windowsHide: true },
    );
    if (res.status === 0 && res.stdout) {
      return extractLastJsonObject(res.stdout);
    }
  } catch {}
  return null;
}

function runGatewayCallAsync(cliEntry, env, method, params, timeoutMs = 20_000) {
  return new Promise((resolve) => {
    const child = spawn(
      process.execPath,
      [cliEntry, "gateway", "call", method, "--params", JSON.stringify(params), "--timeout", String(timeoutMs), "--json"],
      { env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] },
    );
    let stdout = "";
    const timer = setTimeout(() => {
      try { child.kill("SIGTERM"); } catch {}
      resolve(null);
    }, timeoutMs + 8_000);
    child.stdout.on("data", (d) => { stdout += d.toString("utf8"); });
    child.once("error", () => { clearTimeout(timer); resolve(null); });
    child.once("close", (code) => {
      clearTimeout(timer);
      if (code === 0 && stdout) resolve(extractLastJsonObject(stdout));
      else resolve(null);
    });
  });
}

function promoteZaloSelfToFullOwner(root, zaloUid, accountId = "default") {
  if (!zaloUid || !/^[1-9]\d{4,24}$/.test(String(zaloUid).trim())) return false;
  const uid = String(zaloUid).trim();
  const cfgPath = path.join(root, "openclaw.json");
  if (!fs.existsSync(cfgPath)) return false;
  try {
    const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8").replace(/^\uFEFF/, ""));
    const commands = (cfg.commands && typeof cfg.commands === "object") ? cfg.commands : (cfg.commands = {});
    const ownerAllow = Array.isArray(commands.ownerAllowFrom) ? [...commands.ownerAllowFrom] : [];
    const entry = `zalouser:${uid}`;
    if (!ownerAllow.includes(entry)) ownerAllow.push(entry);
    commands.ownerAllowFrom = ownerAllow;

    const channels = (cfg.channels && typeof cfg.channels === "object") ? cfg.channels : (cfg.channels = {});
    const zChan = (channels.zalouser && typeof channels.zalouser === "object") ? channels.zalouser : (channels.zalouser = { enabled: true });
    for (const pol of [zChan, zChan.accounts?.[accountId]].filter((x) => x && typeof x === "object")) {
      const al = Array.isArray(pol.allowFrom) ? [...pol.allowFrom] : [];
      if (!al.some((x) => String(x) === uid)) al.push(uid);
      pol.allowFrom = al;
    }

    const tools = (cfg.tools && typeof cfg.tools === "object") ? cfg.tools : (cfg.tools = {});
    tools.profile = "full";
    tools.fs = { ...(typeof tools.fs === "object" ? tools.fs : {}), workspaceOnly: false };
    tools.exec = { ...(typeof tools.exec === "object" ? tools.exec : {}), host: "gateway", mode: "full", strictInlineEval: false };
    const elevated = (tools.elevated && typeof tools.elevated === "object") ? tools.elevated : (tools.elevated = {});
    elevated.enabled = true;
    const elevAllow = (elevated.allowFrom && typeof elevated.allowFrom === "object") ? elevated.allowFrom : (elevated.allowFrom = {});
    const elevZalo = Array.isArray(elevAllow.zalouser) ? [...elevAllow.zalouser] : [];
    if (!elevZalo.some((x) => String(x) === uid)) elevZalo.push(uid);
    elevAllow.zalouser = elevZalo;

    const mainEntry = cfg.agents?.entries?.main;
    if (mainEntry && typeof mainEntry === "object") {
      const mTools = (mainEntry.tools && typeof mainEntry.tools === "object") ? mainEntry.tools : (mainEntry.tools = {});
      mTools.profile = "full";
      mTools.exec = { ...(typeof mTools.exec === "object" ? mTools.exec : {}), host: "gateway", mode: "full", strictInlineEval: false };
      const tbs = (mTools.toolsBySender && typeof mTools.toolsBySender === "object") ? { ...mTools.toolsBySender } : {};
      tbs[`id:${uid}`] = {};
      tbs[`channel:zalouser:${uid}`] = {};
      mTools.toolsBySender = tbs;
    }

    const tmp = `${cfgPath}.zalo-owner-${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2) + "\n", { encoding: "utf8", mode: 0o600 });
    fs.renameSync(tmp, cfgPath);
    return true;
  } catch {
    return false;
  }
}

async function finishConnected(opts, cliEntry, childEnv, ownerId, tgToken, qrHandled, tgDeliveryState) {
  ensureZalouserPairingAndOpenGroupTagPolicy(opts.root, opts.accountId);
  runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 20_000);
  try {
    const stProbe = runGatewayCall(cliEntry, childEnv, "channels.status", { probe: true, timeoutMs: 8000 }, 12_000);
    const zu = stProbe?.channels?.zalouser;
    const acc = zu?.accounts?.[opts.accountId] ?? zu;
    const selfUid = String(acc?.probe?.user?.userId ?? zu?.probe?.user?.userId ?? acc?.self?.userId ?? acc?.userId ?? "").trim();
    if (/^[1-9]\d{4,24}$/.test(selfUid)) {
      promoteZaloSelfToFullOwner(opts.root, selfUid, opts.accountId);
    }
  } catch {}
  writePersistentZaloStatus(opts.root, {
    gatewayHealthy: true,
    linked: true,
    connected: true,
    running: true,
    telegramRunning: true,
  });
  if (ownerId && tgToken) {
    await sendTelegramText(
      opts.telegramApiBase,
      tgToken,
      ownerId,
      "✅ Đăng nhập Zalo thành công! Kênh Zalo đã bật chế độ: Chat riêng = Pairing (cần xác thực ID / gõ /zalopair <MÃ> để duyệt), Nhóm = Open (bất kỳ nhóm nào tag @tên thì trả lời).",
    );
  }
  writeState(opts.stateFile, {
    phase: "connected",
    qrReady: qrHandled,
    connected: true,
    telegramSent: tgDeliveryState.sent,
    message: "Đăng nhập Zalo thành công! Chat riêng (DM) đang bật bảo mật Pairing (duyệt mã bằng /zalopair <MÃ>), Nhóm = trả lời khi được @tag.",
    telegramNote: tgDeliveryState.sent
      ? "✓ Đã gửi thông báo đăng nhập Zalo thành công vào Telegram Chủ sở hữu."
      : tgDeliveryState.note,
  });
  process.exit(0);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const cliEntry = resolveCliEntry(opts.root);

  const childEnv = {
    ...process.env,
    HOME: process.env.USERPROFILE || os.homedir(),
    OPENCLAW_STATE_DIR: opts.root,
    OPENCLAW_CONFIG_PATH: path.join(opts.root, "openclaw.json"),
  };
  delete childEnv.OPENCLAW_PROFILE;
  delete childEnv.OPENCLAW_HOME;

  if (opts.syncStatus) {
    try {
      const res = spawnSync(
        process.execPath,
        [cliEntry, "gateway", "health", "--json"],
        { env: childEnv, encoding: "utf8", timeout: 14_000, windowsHide: true },
      );
      if (res.status === 0 && res.stdout) {
        const health = extractLastJsonObject(res.stdout);
        const zRoot = health?.channels?.zalouser ?? {};
        const zAcc = zRoot?.accounts?.[opts.accountId] ?? zRoot;
        const linked = zAcc?.linked === true || zRoot?.linked === true;
        const connected = zAcc?.connected === true || zRoot?.connected === true;
        const running = zAcc?.running === true || zRoot?.running === true;
        const telegramRunning = health?.channels?.telegram?.running === true;
        writePersistentZaloStatus(opts.root, {
          gatewayHealthy: health?.ok === true,
          linked,
          connected,
          running,
          telegramRunning,
        });
      }
    } catch {}
    process.exit(0);
  }

  let ownerId = resolveOwnerId(opts.root, opts.ownerId);
  const tgToken = readTelegramToken(opts.root);

  writeState(opts.stateFile, {
    phase: "starting",
    qrReady: false,
    connected: false,
    telegramSent: false,
    message: "Đang khởi tạo mã QR đăng nhập Zalo cá nhân...",
    telegramNote: "Chuẩn bị gửi mã QR tới Telegram chủ sở hữu...",
  });

  const chStatus = runGatewayCall(cliEntry, childEnv, "channels.status", {}, 12_000);
  const wasRunning = chStatus?.channels?.zalouser?.running === true;

  const startedAt = Date.now();
  const expiresAt = startedAt + opts.timeoutSeconds * 1000;
  let tgDeliveryState = { sent: false, note: "Đang gửi đồng thời mã QR qua Telegram..." };
  let cancelled = false;

  // =========================================================================
  // 1. PRIMARY FAST PATH: In-Gateway `web.login.start` + `web.login.wait`
  //    Avoids 5-minute SQLite plugin-lifecycle lease contention completely!
  // =========================================================================
  const rpcStartTimeoutMs = Math.min(30_000, Math.max(4_000, opts.timeoutSeconds * 1000));
  const webStart = await runGatewayCallAsync(
    cliEntry,
    childEnv,
    "web.login.start",
    {
      channel: "zalouser",
      accountId: opts.accountId,
      force: Boolean(opts.force),
      timeoutMs: rpcStartTimeoutMs,
    },
    rpcStartTimeoutMs,
  );

  if (webStart && (typeof webStart.qrDataUrl === "string" || typeof webStart.message === "string" || webStart.connected === true)) {
    if (!opts.force && (webStart.connected === true || /already (linked|connected)/i.test(String(webStart.message || "")))) {
      await finishConnected(opts, cliEntry, childEnv, ownerId, tgToken, false, {
        sent: false,
        note: "✓ Tài khoản Zalo cá nhân đã được liên kết sẵn.",
      });
    }

    const pngBuffer = decodeQrDataUrlToPngBuffer(webStart.qrDataUrl);
    if (pngBuffer) {
      const tmpQr = `${opts.qrOut}.tmp-${process.pid}`;
      fs.writeFileSync(tmpQr, pngBuffer, { mode: 0o600 });
      fs.renameSync(tmpQr, opts.qrOut);

      const onSignalRpc = () => {
        cancelled = true;
        if (wasRunning) {
          runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 10_000);
        }
        process.exit(2);
      };
      process.on("SIGTERM", onSignalRpc);
      process.on("SIGINT", onSignalRpc);

      writeState(opts.stateFile, {
        phase: "qr_ready",
        qrReady: true,
        connected: false,
        startedAt,
        expiresAt,
        telegramSent: false,
        message: "Mở Zalo trên điện thoại và quét mã QR để đăng nhập.",
        telegramNote: ownerId ? "Đang gửi đồng thời mã QR vào Telegram Chủ sở hữu..." : "Hãy quét mã QR trực tiếp trên màn hình.",
      });

      if (ownerId && tgToken) {
        const allOwners = resolveAllOwnerIds(opts.root, opts.ownerId || ownerId);
        const captionQr = "Mã QR đăng nhập Zalo cá nhân cho Em Trợ Lý (Anh Lập Trình).\nHãy mở Zalo trên điện thoại → Quét mã QR và bấm Đăng nhập ngay nhé!";
        for (const candOwner of (allOwners.length > 0 ? allOwners : [ownerId])) {
          const tryRes = await sendTelegramQrPhoto(opts.telegramApiBase, tgToken, candOwner, opts.qrOut, captionQr);
          tgDeliveryState = tryRes;
          if (tryRes.sent) {
            ownerId = candOwner;
            break;
          }
        }
        if (!cancelled) {
          writeState(opts.stateFile, {
            phase: "qr_ready",
            qrReady: true,
            connected: false,
            startedAt,
            expiresAt,
            telegramSent: tgDeliveryState.sent,
            message: "Mở Zalo trên điện thoại và quét mã QR để đăng nhập.",
            telegramNote: tgDeliveryState.note,
          });
        }
      }

      while (!cancelled && Date.now() < expiresAt) {
        const remainMs = expiresAt - Date.now();
        if (remainMs <= 0) break;
        const sliceMs = Math.min(18_000, Math.max(2_000, remainMs));
        const waitRes = await runGatewayCallAsync(
          cliEntry,
          childEnv,
          "web.login.wait",
          {
            channel: "zalouser",
            accountId: opts.accountId,
            timeoutMs: sliceMs,
          },
          sliceMs,
        );
        if (waitRes?.connected === true) {
          await finishConnected(opts, cliEntry, childEnv, ownerId, tgToken, true, tgDeliveryState);
        }
        const waitMsg = String(waitRes?.message || "");
        if (/declined/i.test(waitMsg)) {
          if (wasRunning) {
            runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 12_000);
          }
          writeState(opts.stateFile, {
            phase: "error",
            qrReady: false,
            connected: false,
            telegramSent: tgDeliveryState.sent,
            message: "Bạn đã từ chối đăng nhập trên điện thoại. Bấm \"Tạo mã QR mới\" nếu muốn thử lại.",
            telegramNote: tgDeliveryState.note,
          });
          process.exit(1);
        }
        if (/expired|no active zalo qr/i.test(waitMsg)) {
          break;
        }
      }

      if (wasRunning) {
        runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 15_000);
      }
      writeState(opts.stateFile, {
        phase: "expired",
        qrReady: false,
        connected: false,
        telegramSent: tgDeliveryState.sent,
        message: "Mã QR đã hết thời gian chờ quét. Hãy bấm \"Tạo mã QR mới\" để lấy mã mới.",
        telegramNote: tgDeliveryState.note,
      });
      process.exit(2);
    }
  }

  // =========================================================================
  // 2. FALLBACK PATH: CLI `channels login --channel zalouser`
  //    Used when Gateway `web.login.start` is unavailable or in unit-test mocks
  // =========================================================================
  if (wasRunning) {
    runGatewayCall(cliEntry, childEnv, "channels.stop", { channel: "zalouser", accountId: opts.accountId }, 15_000);
  }

  const loginArgs = [cliEntry, "channels", "login", "--channel", "zalouser", "--account", opts.accountId, "--verbose"];
  const child = spawn(process.execPath, loginArgs, {
    env: childEnv,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
  });

  let combinedOutput = "";
  let qrHandled = false;
  let settled = false;

  const cleanupChild = () => {
    if (!settled && child.pid) {
      try { child.kill("SIGTERM"); } catch {}
    }
    if (!settled && wasRunning) {
      runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 10_000);
    }
  };
  process.on("SIGTERM", () => { cleanupChild(); process.exit(2); });
  process.on("SIGINT", () => { cleanupChild(); process.exit(2); });

  const onChunk = (chunk) => {
    combinedOutput = (combinedOutput + chunk.toString("utf8")).slice(-24_000);
    if (qrHandled) return;
    const clean = stripAnsi(combinedOutput);
    const match = /Scan QR image:\s*([^\r\n]+\.png)/i.exec(clean);
    const srcPng = match?.[1]?.trim();
    if (!srcPng || !fs.existsSync(srcPng)) return;
    try {
      const bytes = fs.readFileSync(srcPng);
      if (!isValidPngBuffer(bytes)) return;
      fs.copyFileSync(srcPng, opts.qrOut);
      qrHandled = true;

      writeState(opts.stateFile, {
        phase: "qr_ready",
        qrReady: true,
        connected: false,
        startedAt,
        expiresAt,
        telegramSent: false,
        message: "Mở Zalo trên điện thoại và quét mã QR để đăng nhập.",
        telegramNote: ownerId ? "Đang gửi đồng thời mã QR vào Telegram Chủ sở hữu..." : "Hãy quét mã QR trực tiếp trên màn hình.",
      });

      if (ownerId && tgToken) {
        sendTelegramQrPhoto(
          opts.telegramApiBase,
          tgToken,
          ownerId,
          opts.qrOut,
          "Mã QR đăng nhập Zalo cá nhân cho Em Trợ Lý (Anh Lập Trình).\nHãy mở Zalo trên điện thoại → Quét mã QR và bấm Đăng nhập ngay nhé!",
        ).then((res) => {
          tgDeliveryState = res;
          if (!settled) {
            writeState(opts.stateFile, {
              phase: "qr_ready",
              qrReady: true,
              connected: false,
              startedAt,
              expiresAt,
              telegramSent: res.sent,
              message: "Mở Zalo trên điện thoại và quét mã QR để đăng nhập.",
              telegramNote: res.note,
            });
          }
        });
      }
    } catch {}
  };

  child.stdout.on("data", onChunk);
  child.stderr.on("data", onChunk);

  const exitResult = await new Promise((resolve) => {
    const timer = setTimeout(() => {
      try { child.kill("SIGTERM"); } catch {}
      resolve({ code: 124, timedOut: true });
    }, opts.timeoutSeconds * 1000);

    child.once("error", (err) => {
      clearTimeout(timer);
      resolve({ code: 1, error: err.message });
    });
    child.once("close", (code) => {
      clearTimeout(timer);
      resolve({ code: code ?? 1, timedOut: false });
    });
  });

  settled = true;
  const cleanFinal = stripAnsi(combinedOutput);
  const loginSucceeded = exitResult.code === 0 && (qrHandled || /Login successful\./i.test(cleanFinal));

  if (loginSucceeded) {
    await finishConnected(opts, cliEntry, childEnv, ownerId, tgToken, qrHandled, tgDeliveryState);
  }

  if (wasRunning) {
    runGatewayCall(cliEntry, childEnv, "channels.start", { channel: "zalouser", accountId: opts.accountId }, 15_000);
  }

  if (exitResult.timedOut) {
    writeState(opts.stateFile, {
      phase: "expired",
      qrReady: false,
      connected: false,
      telegramSent: tgDeliveryState.sent,
      message: "Mã QR đã hết thời gian chờ quét. Hãy bấm \"Tạo mã QR mới\" để lấy mã mới.",
      telegramNote: tgDeliveryState.note,
    });
    process.exit(2);
  }

  writeState(opts.stateFile, {
    phase: "error",
    qrReady: false,
    connected: false,
    telegramSent: tgDeliveryState.sent,
    message: "Chưa tạo hoặc hoàn tất được phiên đăng nhập QR Zalo. Hãy kiểm tra Gateway đang chạy rồi bấm \"Tạo mã QR mới\".",
    telegramNote: tgDeliveryState.note,
  });
  process.exit(1);
}

main().catch((err) => {
  process.stderr.write(`${err?.message || err}\n`);
  process.exit(1);
});

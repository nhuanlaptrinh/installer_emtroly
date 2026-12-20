const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const {spawn} = require('node:child_process');

const root = __dirname;
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'installer-instance.json'), 'utf8'));
const pidFile = path.join(root, 'user-gateway.pid.json');
const stopFile = path.join(root, 'user-gateway.stop');
const manualStopFile = path.join(root, 'user-gateway.manual-stop');
const logPath = path.join(root, 'user-gateway.log');
const prevLogPath = path.join(root, 'user-gateway.prev.log');
const MAX_LOG_BYTES = 5 * 1024 * 1024;
const action = process.argv[2];

if (action !== 'start' && action !== 'supervise' && action !== 'ensure') {
  throw new Error('Only the validated instance helper may manage the gateway.');
}

function rotateGatewayLogIfNeeded() {
  try {
    if (fs.existsSync(logPath)) {
      const stat = fs.statSync(logPath);
      if (stat.size > MAX_LOG_BYTES) {
        try {
          if (fs.existsSync(prevLogPath)) fs.unlinkSync(prevLogPath);
        } catch {}
        fs.renameSync(logPath, prevLogPath);
      }
    }
  } catch {}
}

function supportsNodeSystemCa() {
  try {
    const parts = String(process.versions.node || '').split('.').map((n) => Number(n) || 0);
    return parts[0] > 22 || (parts[0] === 22 && parts[1] >= 15);
  } catch {
    return false;
  }
}

function buildAugmentedPath(basePath) {
  const sep = path.delimiter;
  const extra = [];
  const localApp = process.env.LOCALAPPDATA || '';
  if (process.platform === 'win32' && localApp) {
    const depRoot = path.join(localApp, 'MemberInstaller', 'dependencies');
    try {
      if (fs.existsSync(depRoot)) {
        const entries = fs.readdirSync(depRoot, {withFileTypes: true}).filter((d) => d.isDirectory()).map((d) => d.name).sort().reverse();
        for (const name of entries) {
          if (name.startsWith('node-v') || name.startsWith('python')) {
            extra.push(path.join(depRoot, name));
          } else if (name.startsWith('ffmpeg-')) {
            const ffBin = path.join(depRoot, name, 'bin');
            if (fs.existsSync(ffBin)) extra.push(ffBin);
          }
        }
      }
    } catch {}
  }
  const existing = String(basePath || process.env.PATH || '').split(sep).filter(Boolean);
  const seen = new Set();
  const merged = [];
  for (const item of [...extra, ...existing]) {
    const key = process.platform === 'win32' ? item.toLowerCase() : item;
    if (!seen.has(key)) {
      seen.add(key);
      merged.push(item);
    }
  }
  return merged.join(sep);
}

function buildGatewayEnvironment() {
  const environment = {
    ...process.env,
    HOME: manifest.home,
    OPENCLAW_PROFILE: manifest.profile,
    OPENCLAW_STATE_DIR: root,
    OPENCLAW_CONFIG_PATH: path.join(root, 'openclaw.json'),
    OPENCLAW_WORKSPACE_DIR: path.join(root, 'workspace'),
    PATH: buildAugmentedPath(manifest.path),
  };
  if (process.env.EMTROLY_DISABLE_SYSTEM_CA !== '1' && supportsNodeSystemCa()) {
    const curNodeOpts = String(environment.NODE_OPTIONS || '').trim();
    if (!curNodeOpts.includes('--use-system-ca')) {
      environment.NODE_OPTIONS = curNodeOpts ? `${curNodeOpts} --use-system-ca` : '--use-system-ca';
    }
  }
  for (const name of [
    'OPENCLAW_HOME',
    'OPENCLAW_GATEWAY_TOKEN',
    'OPENCLAW_GATEWAY_PASSWORD',
    'OPENCLAW_GATEWAY_PORT',
    'OPENCLAW_SYSTEMD_UNIT',
    'OPENCLAW_LAUNCHD_LABEL',
    'OPENCLAW_WINDOWS_TASK_NAME',
    'OPENCLAW_SERVICE_KIND',
    'OPENCLAW_SERVICE_MARKER',
  ]) {
    delete environment[name];
  }
  return environment;
}

function isProcessAlive(pid) {
  const n = Number(pid);
  if (!Number.isInteger(n) || n <= 0) return false;
  try {
    process.kill(n, 0);
    return true;
  } catch (err) {
    return Boolean(err && err.code === 'EPERM');
  }
}

function isTcpPortListening(port, host = '127.0.0.1', timeoutMs = 1500) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      try { sock.destroy(); } catch {}
      resolve(ok);
    };
    const sock = net.createConnection({port: Number(port), host});
    sock.setTimeout(timeoutMs);
    sock.once('connect', () => finish(true));
    sock.once('timeout', () => finish(false));
    sock.once('error', () => finish(false));
  });
}

function clearStalePidFile() {
  if (!fs.existsSync(pidFile)) return false;
  try {
    const rec = JSON.parse(fs.readFileSync(pidFile, 'utf8'));
    if (isProcessAlive(rec && rec.pid) || isProcessAlive(rec && rec.supervisorPid)) {
      return true;
    }
  } catch {}
  try { fs.unlinkSync(pidFile); } catch {}
  return fs.existsSync(pidFile);
}

function spawnDetachedSupervisor() {
  try {
    if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile);
  } catch {}
  if (clearStalePidFile()) {
    return;
  }
  rotateGatewayLogIfNeeded();
  try {
    fs.writeFileSync(
      pidFile,
      JSON.stringify({pid: null, supervisorPid: null, startedAt: Date.now(), cli_entry: manifest.cli_entry}),
      {mode: 0o600, flag: 'wx'},
    );
  } catch (err) {
    if (err && err.code === 'EEXIST' && clearStalePidFile()) {
      return;
    }
    throw err;
  }
  const environment = buildGatewayEnvironment();
  const log = fs.openSync(logPath, 'a', 0o600);
  const supervisor = spawn(process.execPath, [__filename, 'supervise'], {
    cwd: root,
    env: environment,
    detached: true,
    windowsHide: true,
    stdio: ['ignore', log, log],
  });
  supervisor.once('error', () => {
    try { fs.unlinkSync(pidFile); } catch {}
    process.stderr.write('User gateway could not start.\n');
    process.exitCode = 1;
  });
  supervisor.once('spawn', () => {
    supervisor.unref();
    const deadline = Date.now() + 3000;
    const poll = () => {
      try {
        const rec = JSON.parse(fs.readFileSync(pidFile, 'utf8'));
        if (rec && rec.pid) return;
      } catch {}
      if (Date.now() < deadline) {
        setTimeout(poll, 60);
      }
    };
    poll();
  });
  fs.closeSync(log);
}

if (action === 'start') {
  try {
    if (fs.existsSync(manualStopFile)) fs.unlinkSync(manualStopFile);
  } catch {}
  spawnDetachedSupervisor();
} else if (action === 'ensure') {
  (async () => {
    if (fs.existsSync(manualStopFile)) return;
    if (await isTcpPortListening(manifest.port)) return;
    if (fs.existsSync(pidFile)) {
      try {
        const rec = JSON.parse(fs.readFileSync(pidFile, 'utf8'));
        const ageMs = Date.now() - Number(rec?.startedAt || 0);
        if (ageMs >= 0 && ageMs < 45000 && (isProcessAlive(rec?.pid) || isProcessAlive(rec?.supervisorPid))) {
          return;
        }
        if (isProcessAlive(rec?.supervisorPid)) {
          return;
        }
      } catch {}
      try { fs.unlinkSync(pidFile); } catch {}
    }
    try {
      fs.appendFileSync(
        logPath,
        `[emtroly-watchdog] gateway port ${manifest.port} unreachable; reviving supervisor...\n`,
        {mode: 0o600},
      );
    } catch {}
    spawnDetachedSupervisor();
  })();
} else if (action === 'supervise') {
  const environment = buildGatewayEnvironment();
  const customBackoff = Number(process.env.EMTROLY_SUPERVISOR_BACKOFF_MS || '0');
  const maxCrashes = Number(process.env.EMTROLY_SUPERVISOR_MAX_CRASHES || '5');
  const exitOnMaxCrashes = process.env.EMTROLY_SUPERVISOR_EXIT_ON_MAX_CRASHES === '1';
  const backoffs = [3000, 8000, 15000, 30000, 60000];
  let activeChild = null;
  let activeChildStartedAt = 0;
  let crashCount = 0;
  let stopping = false;
  let wakeProbeRunning = false;

  const shouldStop = () => stopping || fs.existsSync(stopFile) || !fs.existsSync(pidFile);

  const shutdown = () => {
    stopping = true;
    if (activeChild && activeChild.pid) {
      try { activeChild.kill('SIGTERM'); } catch {}
    }
    try { if (fs.existsSync(pidFile)) fs.unlinkSync(pidFile); } catch {}
    try { if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile); } catch {}
    process.exit(0);
  };
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);

  const stopWatcher = setInterval(() => {
    if (fs.existsSync(stopFile) || fs.existsSync(manualStopFile)) {
      shutdown();
    }
  }, 400);
  if (typeof stopWatcher.unref === 'function') stopWatcher.unref();

  const probeHealthAsync = () =>
    new Promise((resolve) => {
      try {
        const probe = spawn(manifest.node, [manifest.cli_entry, 'gateway', 'health', '--json'], {
          cwd: root,
          env: environment,
          windowsHide: true,
          stdio: ['ignore', 'pipe', 'ignore'],
        });
        const timer = setTimeout(() => {
          try { probe.kill('SIGTERM'); } catch {}
          resolve(false);
        }, 12000);
        probe.once('error', () => {
          clearTimeout(timer);
          resolve(false);
        });
        probe.once('close', (code) => {
          clearTimeout(timer);
          resolve(code === 0);
        });
      } catch {
        resolve(false);
      }
    });

  // Detect OS Sleep / Hibernate / Modern Standby wake-ups and heal zombie TCP sockets
  let lastWallTick = Date.now();
  const wakeMonitor = setInterval(async () => {
    const now = Date.now();
    const elapsed = now - lastWallTick;
    lastWallTick = now;
    if (shouldStop() || wakeProbeRunning || !activeChild || !activeChild.pid) return;
    if (elapsed > 50000 && now - activeChildStartedAt > 30000) {
      wakeProbeRunning = true;
      try {
        await new Promise((r) => setTimeout(r, 4000));
        if (shouldStop() || !activeChild) return;
        const ok1 = await probeHealthAsync();
        if (!ok1) {
          await new Promise((r) => setTimeout(r, 3000));
          const ok2 = await probeHealthAsync();
          if (!ok2 && activeChild && activeChild.pid && !shouldStop()) {
            try {
              fs.appendFileSync(
                logPath,
                '[emtroly-supervisor] system wake detected with unresponsive gateway; cycling gateway connection...\n',
                {mode: 0o600},
              );
              activeChild.kill('SIGTERM');
            } catch {}
          }
        }
      } finally {
        wakeProbeRunning = false;
      }
    }
  }, 15000);
  if (typeof wakeMonitor.unref === 'function') wakeMonitor.unref();

  const launchOnce = () => {
    if (shouldStop()) {
      try { if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile); } catch {}
      process.exit(0);
      return;
    }
    rotateGatewayLogIfNeeded();
    const log = fs.openSync(logPath, 'a', 0o600);
    const childStartedAt = Date.now();
    activeChildStartedAt = childStartedAt;
    const child = spawn(
      manifest.node,
      [manifest.cli_entry, 'gateway', 'run', '--port', String(manifest.port)],
      {cwd: root, env: environment, windowsHide: true, stdio: ['ignore', log, log]},
    );
    fs.closeSync(log);
    activeChild = child;

    child.once('spawn', () => {
      try {
        if (!fs.existsSync(stopFile)) {
          fs.writeFileSync(
            pidFile,
            JSON.stringify({
              pid: child.pid,
              supervisorPid: process.pid,
              startedAt: childStartedAt,
              cli_entry: manifest.cli_entry,
            }),
            {mode: 0o600},
          );
        }
      } catch {}
    });

    child.once('error', (err) => {
      try {
        fs.appendFileSync(logPath, `[emtroly-supervisor] gateway spawn error: ${err.message}\n`, {mode: 0o600});
      } catch {}
    });

    child.once('exit', (code, sig) => {
      activeChild = null;
      if (shouldStop()) {
        try { if (fs.existsSync(stopFile)) fs.unlinkSync(stopFile); } catch {}
        process.exit(0);
        return;
      }
      if (Date.now() - childStartedAt >= 45000) {
        crashCount = 0;
      }
      crashCount += 1;
      if (crashCount > maxCrashes && exitOnMaxCrashes) {
        try {
          fs.appendFileSync(logPath, `[emtroly-supervisor] exceeded max rapid restarts (${maxCrashes}); stopping.\n`, {mode: 0o600});
          if (fs.existsSync(pidFile)) fs.unlinkSync(pidFile);
        } catch {}
        process.exit(1);
        return;
      }
      const cooldownMs = crashCount > maxCrashes ? 60000 : backoffs[Math.min(crashCount - 1, backoffs.length - 1)];
      const delayMs = customBackoff > 0 ? customBackoff : cooldownMs;
      try {
        fs.appendFileSync(
          logPath,
          `[emtroly-supervisor] gateway exited (code=${code}, signal=${sig}); restarting in ${delayMs}ms (attempt ${crashCount})...\n`,
          {mode: 0o600},
        );
      } catch {}
      setTimeout(launchOnce, delayMs);
    });
  };

  launchOnce();
}

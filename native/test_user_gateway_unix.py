import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

import user_gateway_unix


NODE = shutil.which("node") or "/exec-daemon/node"


@unittest.skipUnless(Path(NODE).is_file(), "node is required")
class UserGatewayUnixTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="user-gw-")
        self.home = Path(self.temporary.name).resolve()
        self.root = self.home / ".openclaw-member-test"
        self.root.mkdir()
        (self.root / "workspace").mkdir()
        (self.root / "openclaw.json").write_text("{}", encoding="utf-8")
        self.entry = self.root / "openclaw.mjs"
        self.entry.write_text(
            """
import net from 'node:net';
const args = process.argv.slice(2);
if (args[0] === 'gateway' && args[1] === 'run') {
  const port = Number(args[args.indexOf('--port') + 1]);
  net.createServer().listen(port, '127.0.0.1');
  setInterval(() => {}, 1000);
} else if (args[0] === 'gateway' && args[1] === 'health') {
  const port = Number(process.env.TEST_GATEWAY_PORT);
  const sock = net.createConnection({port, host: '127.0.0.1'});
  sock.once('connect', () => { console.log(JSON.stringify({ok: true})); sock.end(); });
  sock.once('error', () => { console.log(JSON.stringify({ok: false})); process.exitCode = 1; });
} else {
  process.exit(2);
}
""".strip()
            + "\n",
            encoding="utf-8",
        )
        self.port = self._free_port()
        self.addCleanup(self._cleanup)

    def _free_port(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            return listener.getsockname()[1]

    def _cleanup(self):
        try:
            if user_gateway_unix.uses_user_gateway(self.root):
                user_gateway_unix.stop(self.root)
        except Exception:
            pass
        self.temporary.cleanup()

    def test_start_health_and_stop_without_systemd(self):
        source = Path(__file__).resolve().parent
        user_gateway_unix.write_manifest(
            self.root, self.home, NODE, self.entry, "member-test", self.port, os.environ.get("PATH", "")
        )
        user_gateway_unix.install_files(self.root, source)
        env_port = str(self.port)
        os.environ["TEST_GATEWAY_PORT"] = env_port
        self.addCleanup(lambda: os.environ.pop("TEST_GATEWAY_PORT", None))
        user_gateway_unix.start(self.root, wait_seconds=20)
        status = user_gateway_unix.status(self.root)
        self.assertTrue(status["ok"])
        self.assertEqual(status["mode"], "user")
        user_gateway_unix.stop(self.root)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with socket.socket() as probe:
                probe.settimeout(0.2)
                if probe.connect_ex(("127.0.0.1", self.port)) != 0:
                    break
            time.sleep(0.1)
        else:
            self.fail("gateway port stayed open after stop")
        self.assertTrue((self.root / "user-gateway.manual-stop").is_file())
        self.assertFalse((self.root / "user-gateway.pid.json").exists())


if __name__ == "__main__":
    unittest.main()

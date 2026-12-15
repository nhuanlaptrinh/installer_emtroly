import http.server
import hashlib
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class OpenClawNpmInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.real_node = shutil.which("node")
        if not cls.real_node or not Path(cls.real_node).is_file():
            raise unittest.SkipTest("System node.exe not found for PE binary fixture")

    def _run_ps(self, script_body: str, env_overrides: dict | None = None, timeout: int = 90) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["EMTROLY_NPM_RETRY_DELAY_MS"] = "1"
        env["EMTROLY_IGNORE_SYSTEM_NODE"] = "1"
        env.setdefault("EMTROLY_PREBUILT_RUNTIME_URL", "http://127.0.0.1:9/disabled-prebuilt.tar.gz")
        if env_overrides:
            for k, v in env_overrides.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = str(v)

        with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as tf:
            tf.write(script_body)
            script_path = Path(tf.name)
        try:
            return subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        finally:
            script_path.unlink(missing_ok=True)

    def _create_mock_toolchain(
        self,
        dep_root: Path,
        folder_name: str,
        use_real_node: bool,
        behavior_py: str,
        state_file: Path,
    ) -> tuple[Path, Path, Path]:
        tc_dir = dep_root / folder_name
        tc_dir.mkdir(parents=True, exist_ok=True)
        node_exe = tc_dir / "node.exe"
        if use_real_node:
            shutil.copy2(self.real_node, node_exe)
        else:
            node_exe.write_text("mock-node-lts\n", encoding="utf-8")

        worker_py = tc_dir / "mock_npm.py"
        worker_py.write_text(textwrap.dedent(behavior_py), encoding="utf-8")

        npm_cmd = tc_dir / "npm.cmd"
        npm_cmd.write_text(
            f'@echo off\r\n"{sys.executable}" "{worker_py}" %*\r\nexit /b %ERRORLEVEL%\r\n',
            encoding="utf-8",
        )
        return tc_dir, node_exe, npm_cmd

    def _mock_npm_script(self, state_file: Path, attempts_jsonl: Path, scenario: str) -> str:
        return f"""
import json, os, pathlib, sys, time

state_path = pathlib.Path(r"{state_file}")
log_path = pathlib.Path(r"{attempts_jsonl}")
args = sys.argv[1:]

count = 1
if state_path.exists():
    count = int(state_path.read_text(encoding="utf-8").strip()) + 1
state_path.write_text(str(count), encoding="utf-8")

prefix = ""
for i, a in enumerate(args):
    if a == "--prefix" and i + 1 < len(args):
        prefix = args[i + 1]
        break
prefix_dir = pathlib.Path(prefix) if prefix else pathlib.Path.cwd()

broken_sentinel = prefix_dir / "node_modules" / "openclaw" / "broken.tmp"
record = {{
    "attempt": count,
    "cwd": str(pathlib.Path.cwd()),
    "script_dir": str(pathlib.Path(__file__).resolve().parent),
    "args": args,
    "prefix": prefix,
    "registry": os.environ.get("NPM_CONFIG_REGISTRY", ""),
    "cache": os.environ.get("NPM_CONFIG_CACHE", ""),
    "userconfig": os.environ.get("NPM_CONFIG_USERCONFIG", ""),
    "maxsockets": os.environ.get("NPM_CONFIG_MAXSOCKETS", ""),
    "ia32cap": os.environ.get("OPENSSL_ia32cap", ""),
    "node_options": os.environ.get("NODE_OPTIONS", ""),
    "path_head": os.environ.get("PATH", "").split(";")[0],
    "broken_tmp_existed_before": broken_sentinel.exists(),
}}
with log_path.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(record) + "\\n")

userconfig_reg = ""
uc_path = os.environ.get("NPM_CONFIG_USERCONFIG", "")
if uc_path and pathlib.Path(uc_path).exists():
    for line in pathlib.Path(uc_path).read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("registry="):
            userconfig_reg = line.split("=", 1)[1].strip()
record["userconfig_registry"] = userconfig_reg
# Re-write with userconfig_registry appended
lines = log_path.read_text(encoding="utf-8").splitlines()
lines[-1] = json.dumps(record)
log_path.write_text("\\n".join(lines) + "\\n", encoding="utf-8")

def write_full_artifacts():
    oc_dir = prefix_dir / "node_modules" / "openclaw"
    bin_dir = prefix_dir / "node_modules" / ".bin"
    oc_dir.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    (oc_dir / "package.json").write_text('{{"name":"openclaw","version":"2026.12.12"}}', encoding="utf-8")
    (oc_dir / "openclaw.mjs").write_text('console.log("ok");\\n', encoding="utf-8")
    (bin_dir / "openclaw.cmd").write_text('@echo off\\r\\necho ok\\r\\n', encoding="ascii")

scenario = {scenario!r}

if scenario == "tls_fail_once_then_succeed":
    if count == 1:
        broken_sentinel.parent.mkdir(parents=True, exist_ok=True)
        broken_sentinel.write_text("partial", encoding="utf-8")
        sys.stderr.write("npm error code ERR_SSL_CIPHER_OPERATION_FAILED\\n")
        sys.stderr.write("npm error ossl_gcm_stream_update: cipher operation failed\\n")
        sys.stderr.write("leaked-token=tok_secret_value_123456\\n")
        sys.exit(1)
    else:
        write_full_artifacts()
        sys.stdout.write("added 42 packages on single retry\\n")
        sys.exit(0)

elif scenario == "lts_succeeds_after_v24_tls_fail":
    script_folder = pathlib.Path(__file__).resolve().parent.name
    if "node-v22." in script_folder:
        write_full_artifacts()
        sys.stdout.write("added 42 packages with Node 22 LTS\\n")
        sys.exit(0)
    sys.stderr.write("npm error ERR_SSL_CIPHER_OPERATION_FAILED\\n")
    sys.stderr.write("npm error ossl_gcm_stream_update: cipher operation failed\\n")
    sys.exit(1)

elif scenario == "always_fail_tls":
    broken_sentinel.parent.mkdir(parents=True, exist_ok=True)
    broken_sentinel.write_text("partial", encoding="utf-8")
    sys.stderr.write("npm error ERR_SSL_CIPHER_OPERATION_FAILED\\n")
    sys.stderr.write("npm error ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC\\n")
    sys.stderr.write("npm error ossl_gcm_stream_update: cipher operation failed\\n")
    sys.exit(1)

elif scenario == "exit_zero_missing_package_json":
    bin_dir = prefix_dir / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "openclaw.cmd").write_text('@echo off\\r\\necho ok\\r\\n', encoding="ascii")
    sys.exit(0)

elif scenario == "exit_zero_missing_openclaw_cmd":
    oc_dir = prefix_dir / "node_modules" / "openclaw"
    oc_dir.mkdir(parents=True, exist_ok=True)
    (oc_dir / "package.json").write_text('{{"name":"openclaw","version":"2026.12.12"}}', encoding="utf-8")
    sys.exit(0)

elif scenario == "openssl_fails_all_then_schannel_bridge_succeeds":
    reg_env = os.environ.get("NPM_CONFIG_REGISTRY", "")
    if reg_env.startswith("http://127.0.0.1:") and count == 2:
        import urllib.request
        pkg_meta = json.loads(urllib.request.urlopen(reg_env.rstrip("/") + "/openclaw", timeout=10).read().decode("utf-8"))
        dist = pkg_meta["versions"]["2026.12.12"]["dist"]
        tb_url = dist["tarball"]
        if not tb_url.startswith(reg_env.rstrip("/") + "/__tarball__/"):
            sys.stderr.write(f"Tarball URL was not rewritten: {{tb_url}}\\n")
            sys.exit(2)
        if dist.get("integrity") != "sha512-TEST_INTEGRITY_KEEP_123==":
            sys.stderr.write("Integrity field was altered!\\n")
            sys.exit(3)
        tb_bytes = urllib.request.urlopen(tb_url, timeout=10).read()
        if tb_bytes != b"FAKE-TGZ-PAYLOAD-BYTES-OK":
            sys.stderr.write(f"Unexpected tarball payload: {{tb_bytes!r}}\\n")
            sys.exit(4)
        write_full_artifacts()
        sys.stdout.write("added 42 packages via schannel bridge\\n")
        sys.exit(0)
    else:
        sys.stderr.write("npm error code ERR_SSL_CIPHER_OPERATION_FAILED\\n")
        sys.stderr.write("npm error ossl_gcm_stream_update: cipher operation failed\\n")
        sys.exit(1)

sys.exit(99)
"""

    def _create_prebuilt_runtime_archive(self, base: Path) -> tuple[Path, str]:
        stage = base / "prebuilt-stage"
        (stage / "node_modules" / "openclaw" / "scripts").mkdir(parents=True)
        (stage / "node_modules" / ".bin").mkdir(parents=True)
        (stage / "package.json").write_text(
            '{"name":"member-openclaw-runtime","version":"1.0.0","private":true}', encoding="utf-8"
        )
        (stage / "node_modules" / "openclaw" / "package.json").write_text(
            '{"name":"openclaw","version":"2026.12.12"}', encoding="utf-8"
        )
        (stage / "node_modules" / "openclaw" / "openclaw.mjs").write_text(
            'console.log("openclaw 2026.12.12");\n', encoding="utf-8"
        )
        (stage / "node_modules" / "openclaw" / "scripts" / "postinstall-bundled-plugins.mjs").write_text(
            'console.log("plugins ok");\n', encoding="utf-8"
        )
        (stage / "node_modules" / ".bin" / "openclaw.cmd").write_text(
            '@echo off\r\necho openclaw\r\n', encoding="ascii"
        )
        archive = base / "openclaw-runtime-2026.12.12-win-x64.tar.gz"
        tar = shutil.which("tar.exe") or str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe")
        subprocess.run(
            [tar, "-czf", str(archive), "-C", str(stage), "node_modules", "package.json"],
            check=True,
            capture_output=True,
        )
        return archive, hashlib.sha256(archive.read_bytes()).hexdigest()

    def _prebuilt_ps(self, runtime_dir: Path, root: Path, logs: Path) -> str:
        return textwrap.dedent(
            f"""
            $ErrorActionPreference = 'Stop'
            . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
            $result = Invoke-OpenClawNpmInstall -RuntimeDir {_ps_quote(str(runtime_dir))} -OpenClawRoot {_ps_quote(str(root))} -OpenClawVersion '2026.12.12' -LogsDir {_ps_quote(str(logs))}
            [pscustomobject]@{{
              Success = [bool]$result.Success
              Prebuilt = [bool]$result.Prebuilt
              UsedNpm = [bool]$result.UsedNpmCmd
              Reason = [string]$result.Reason
              PrebuiltFallbackReason = [string]$result.PrebuiltFallbackReason
              OpenClawMjs = Test-Path -LiteralPath {_ps_quote(str(runtime_dir / 'node_modules/openclaw/openclaw.mjs'))}
            }} | ConvertTo-Json -Depth 3
            """
        )

    def test_prebuilt_runtime_resumes_interrupted_download_and_skips_npm(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"
            archive_bytes = b""
            sha256 = ""
            archive_hits = 0
            sha_hits = 0

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/runtime.tar.gz.sha256":
                    type(self).sha_hits += 1
                    body = f"{type(self).sha256}  runtime.tar.gz\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path != "/runtime.tar.gz":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                type(self).archive_hits += 1
                start = 0
                range_header = self.headers.get("Range", "")
                if range_header.startswith("bytes="):
                    start = int(range_header.split("=", 1)[1].split("-", 1)[0])
                body = type(self).archive_bytes[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(type(self).archive_bytes)-1}/{len(type(self).archive_bytes)}")
                self.end_headers()
                if start == 0:
                    cut = max(1, len(body) // 3)
                    self.wfile.write(body[:cut])
                    self.wfile.flush()
                    self.close_connection = True
                else:
                    self.wfile.write(body)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, digest = self._create_prebuilt_runtime_archive(base)
            Handler.archive_bytes = archive.read_bytes()
            Handler.sha256 = digest
            Handler.archive_hits = 0
            Handler.sha_hits = 0
            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                local_app = base / "LocalAppData"
                root = base / "openclaw"
                runtime = root / "runtime" / "2026.12.12"
                logs = root / "logs"
                dep_root = local_app / "MemberInstaller" / "dependencies"
                self._create_mock_toolchain(
                    dep_root,
                    "node-v24.21.0-win-x64",
                    True,
                    self._mock_npm_script(base / "npm_count.txt", base / "attempts.jsonl", "unused").replace(
                        "sys.exit(99)", "write_full_artifacts(); sys.exit(0)"
                    ),
                    base / "npm_count.txt",
                )
                env = {
                    "LOCALAPPDATA": str(local_app),
                    "EMTROLY_PREBUILT_RUNTIME_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz",
                    "EMTROLY_PREBUILT_RUNTIME_SHA256_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz.sha256",
                    "EMTROLY_PREBUILT_RUNTIME_ALLOW_LOOPBACK": "1",
                    "EMTROLY_PREBUILT_READ_TIMEOUT_MS": "1000",
                    "EMTROLY_PREBUILT_CONNECT_TIMEOUT_MS": "1000",
                    "EMTROLY_SKIP_PROCESS_SWEEP": "1",
                }
                proc = self._run_ps(self._prebuilt_ps(runtime, root, logs), env_overrides=env)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                result = json.loads(proc.stdout)
                self.assertTrue(result["Success"])
                self.assertTrue(result["Prebuilt"], result)
                self.assertFalse(result["UsedNpm"])
                self.assertTrue(result["OpenClawMjs"])
                self.assertGreaterEqual(Handler.archive_hits, 2)
                self.assertEqual(Handler.sha_hits, 1)
            finally:
                server.shutdown()
                server.server_close()

    def test_prebuilt_runtime_cache_hit_does_not_download_archive(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            archive_hits = 0
            sha_hits = 0

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path.endswith(".sha256"):
                    type(self).sha_hits += 1
                else:
                    type(self).archive_hits += 1
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, digest = self._create_prebuilt_runtime_archive(base)
            local_app = base / "LocalAppData"
            cache = local_app / "MemberInstaller" / "dependencies"
            cache.mkdir(parents=True)
            cached = cache / archive.name
            shutil.copy2(archive, cached)
            (cache / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="ascii")
            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                root = base / "openclaw"
                proc = self._run_ps(
                    self._prebuilt_ps(root / "runtime" / "2026.12.12", root, root / "logs"),
                    env_overrides={
                        "LOCALAPPDATA": str(local_app),
                        "EMTROLY_PREBUILT_RUNTIME_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz",
                        "EMTROLY_PREBUILT_RUNTIME_ALLOW_LOOPBACK": "1",
                    "EMTROLY_PREBUILT_READ_TIMEOUT_MS": "1000",
                        "EMTROLY_SKIP_PROCESS_SWEEP": "1",
                    },
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                result = json.loads(proc.stdout)
                self.assertTrue(result["Success"])
                self.assertTrue(result["Prebuilt"])
                self.assertEqual(Handler.archive_hits, 0)
                self.assertEqual(Handler.sha_hits, 0)
            finally:
                server.shutdown()
                server.server_close()

    def test_prebuilt_runtime_bad_checksum_or_404_falls_back_to_npm(self) -> None:
        for mode in ("bad-sha", "404"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                archive, digest = self._create_prebuilt_runtime_archive(base)

                class Handler(http.server.BaseHTTPRequestHandler):
                    protocol_version = "HTTP/1.1"

                    def log_message(self, format, *args):
                        pass

                    def do_GET(self):
                        if self.path.endswith(".sha256"):
                            body = (("0" * 64 if mode == "bad-sha" else digest) + "  runtime.tar.gz\n").encode()
                            self.send_response(200 if mode == "bad-sha" else 404)
                            self.send_header("Content-Length", str(len(body) if mode == "bad-sha" else 0))
                            self.end_headers()
                            if mode == "bad-sha":
                                self.wfile.write(body)
                            return
                        if mode == "404":
                            self.send_response(404)
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        body = archive.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    local_app = base / "LocalAppData"
                    dep_root = local_app / "MemberInstaller" / "dependencies"
                    root = base / "openclaw"
                    runtime = root / "runtime" / "2026.12.12"
                    logs = root / "logs"
                    state_file = base / "npm_count.txt"
                    attempts = base / "attempts.jsonl"
                    self._create_mock_toolchain(
                        dep_root,
                        "node-v24.21.0-win-x64",
                        True,
                        self._mock_npm_script(state_file, attempts, "tls_fail_once_then_succeed").replace(
                            "if count == 1:", "if count == 1 and False:"
                        ).replace(
                            "else:\n        write_full_artifacts()", "else:\n        write_full_artifacts()"
                        ),
                        state_file,
                    )
                    proc = self._run_ps(
                        self._prebuilt_ps(runtime, root, logs),
                        env_overrides={
                            "LOCALAPPDATA": str(local_app),
                            "EMTROLY_PREBUILT_RUNTIME_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz",
                            "EMTROLY_PREBUILT_RUNTIME_SHA256_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz.sha256",
                            "EMTROLY_PREBUILT_RUNTIME_ALLOW_LOOPBACK": "1",
                            "EMTROLY_SKIP_PROCESS_SWEEP": "1",
                        },
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    result = json.loads(proc.stdout)
                    self.assertTrue(result["Success"])
                    self.assertFalse(result["Prebuilt"])
                    self.assertTrue(result["UsedNpm"])
                    self.assertTrue((runtime / "node_modules" / "openclaw" / "openclaw.mjs").is_file())
                finally:
                    server.shutdown()
                    server.server_close()

    def test_all_powershell_scripts_parse_without_syntax_errors(self) -> None:
        ps_files = sorted(
            str(p) for p in ROOT.rglob("*.ps1") if ".git" not in p.parts
        )
        self.assertGreater(len(ps_files), 15)
        missing_bom = [
            path
            for path in ps_files
            if any(byte >= 0x80 for byte in Path(path).read_bytes())
            and not Path(path).read_bytes().startswith(b"\xef\xbb\xbf")
        ]
        self.assertEqual(
            missing_bom,
            [],
            "Windows PowerShell 5.1 requires UTF-8 BOM for scripts containing non-ASCII text: "
            + ", ".join(missing_bom),
        )
        file_list_json = json.dumps(ps_files)
        ps = textwrap.dedent(
            f"""
            $ErrorActionPreference = 'Stop'
            $files = {self._ps_literal_json(file_list_json)} | ConvertFrom-Json
            $bad = @()
            foreach ($f in $files) {{
              $tokens = $null
              $errors = $null
              [void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errors)
              if ($errors -and $errors.Count -gt 0) {{
                $errs = ($errors | ForEach-Object {{ "$($_.Extent.StartLineNumber): $($_.Message)" }}) -join '; '
                $bad += "$f => $errs"
              }}
            }}
            if ($bad.Count -gt 0) {{
              Write-Error ($bad -join "`n")
              exit 1
            }}
            Write-Output ("PARSED_OK:" + $files.Count)
            """
        )
        res = self._run_ps(ps, timeout=120)
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn(f"PARSED_OK:{len(ps_files)}", res.stdout)

    def _ps_literal_json(self, json_str: str) -> str:
        return _ps_quote(json_str)

    def test_no_insecure_tls_bypass_or_unverified_download(self) -> None:
        targets = [
            ROOT / "native" / "openclaw-npm.ps1",
            ROOT / "install-native-windows.ps1",
            ROOT / "windows-installer" / "run-native-install.ps1",
            ROOT / "windows-installer" / "auto-heal-codex.ps1",
            ROOT / "windows-installer" / "manage-instance.ps1",
            ROOT / "native" / "upgrade-windows.ps1",
            ROOT / "zalo" / "onboard-zalouser-windows.ps1",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8-sig")
            active_lines = [
                ln for ln in text.splitlines() if not ln.lstrip().startswith("#")
            ]
            low = "\n".join(active_lines).lower()
            self.assertNotIn("strict-ssl=false", low, msg=f"Forbidden strict-ssl=false in {path}")
            self.assertNotIn("node_tls_reject_unauthorized=0", low, msg=f"Forbidden NODE_TLS_REJECT_UNAUTHORIZED=0 in {path}")
            self.assertNotIn("servercertificatevalidationcallback", low, msg=f"Forbidden cert callback bypass in {path}")

        npm_helper = (ROOT / "native" / "openclaw-npm.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("function Invoke-OpenClawNpmInstall", npm_helper)
        self.assertIn("node_modules\\openclaw\\package.json", npm_helper)
        self.assertIn("node_modules\\.bin\\openclaw.cmd", npm_helper)
        self.assertNotIn("--prefer-offline", npm_helper)

    def test_retry_fails_once_with_tls_then_succeeds_via_single_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local_app = base / "LocalAppData"
            dep_root = local_app / "MemberInstaller" / "dependencies"
            shared_cache_keep = local_app / "MemberInstaller" / "npm-cache" / "keep.txt"
            shared_cache_keep.parent.mkdir(parents=True, exist_ok=True)
            shared_cache_keep.write_text("do-not-delete-shared-cache", encoding="utf-8")

            oc_root = base / "UserProfile" / "openclaw"
            oc_root.mkdir(parents=True, exist_ok=True)
            user_cfg = oc_root / "openclaw.json"
            user_cfg.write_text('{"preserve":true}', encoding="utf-8")
            rt_dir = oc_root / "runtime" / "2026.12.12"
            logs_dir = oc_root / "logs"

            state_file = base / "npm_count.txt"
            attempts_jsonl = base / "attempts.jsonl"
            _, node24, npm24 = self._create_mock_toolchain(
                dep_root,
                "node-v24.21.0-win-x64",
                use_real_node=True,
                behavior_py=self._mock_npm_script(state_file, attempts_jsonl, "tls_fail_once_then_succeed"),
                state_file=state_file,
            )

            ps = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                $statuses = New-Object System.Collections.Generic.List[string]
                $res = Invoke-OpenClawNpmInstall `
                  -RuntimeDir {_ps_quote(str(rt_dir))} `
                  -OpenClawRoot {_ps_quote(str(oc_root))} `
                  -OpenClawVersion '2026.12.12' `
                  -LogsDir {_ps_quote(str(logs_dir))} `
                  -SecretsToRedact @('tok_secret_value_123456') `
                  -StatusCallback {{ param($m) $statuses.Add($m) }}
                [pscustomobject]@{{
                  Success = $res.Success
                  AttemptCount = $res.Attempts.Count
                  UsedNodeExe = $res.UsedNodeExe
                  UsedNpmCmd = $res.UsedNpmCmd
                  Registry = $res.Registry
                  CacheDir = $res.CacheDir
                  LogFiles = $res.LogFiles
                  Statuses = @($statuses)
                }} | ConvertTo-Json -Depth 5
                """
            )
            env_ovr = {
                "LOCALAPPDATA": str(local_app),
                "PATH": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
                "EMTROLY_SKIP_PROCESS_SWEEP": "1",
            }
            proc = self._run_ps(ps, env_overrides=env_ovr)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["Success"])
            self.assertEqual(out["AttemptCount"], 2)
            self.assertEqual(Path(out["UsedNodeExe"]).resolve(), node24.resolve())
            self.assertEqual(Path(out["UsedNpmCmd"]).resolve(), npm24.resolve())

            records = [json.loads(line) for line in attempts_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(records), 2)

            r1, r2 = records
            # Attempt 1: bundled Node, primary registry, maxsockets=2, attempt-1 cache
            self.assertEqual(Path(r1["script_dir"]).resolve(), (dep_root / "node-v24.21.0-win-x64").resolve())
            self.assertEqual(r1["userconfig_registry"], "https://registry.npmjs.org/")
            self.assertEqual(r1["maxsockets"], "2")
            self.assertEqual(r1["ia32cap"], "")
            self.assertEqual(r1["node_options"], "")
            self.assertTrue(r1["cache"].endswith(r"openclaw\npm-cache\attempt-1"))
            self.assertIn("--no-audit", r1["args"])
            self.assertIn("--no-fund", r1["args"])
            self.assertNotIn("--prefer-offline", r1["args"])

            # Attempt 2 (the single retry): broken.tmp cleaned, ia32cap + TLS 1.2 + ChaCha20 + SChannel bridge + attempt-2 cache
            self.assertFalse(r2["broken_tmp_existed_before"])
            self.assertTrue(r2["userconfig_registry"].startswith("http://127.0.0.1:"))
            self.assertEqual(r2["maxsockets"], "1")
            self.assertEqual(r2["ia32cap"], "~0x200000200000000")
            self.assertIn("--tls-max-v1.2", r2["node_options"])
            self.assertIn("!AESGCM:!GCM", r2["node_options"])
            self.assertTrue(r2["cache"].endswith(r"openclaw\npm-cache\attempt-2"))

            # Separate per-attempt logs exist and secrets are scrubbed
            for idx in (1, 2):
                lf = logs_dir / f"npm-install-attempt-{idx}.log"
                self.assertTrue(lf.is_file(), msg=f"Missing {lf}")
            log1_txt = (logs_dir / "npm-install-attempt-1.log").read_text(encoding="utf-8")
            self.assertIn("ERR_SSL_CIPHER_OPERATION_FAILED", log1_txt)
            self.assertNotIn("tok_secret_value_123456", log1_txt)
            self.assertIn("[REDACTED_SECRET]", log1_txt)

            # Failed cache cleaned up, winning cache intact, user data & shared cache untouched
            self.assertFalse((oc_root / "npm-cache" / "attempt-1").exists())
            self.assertTrue((oc_root / "npm-cache" / "attempt-2").exists())
            self.assertEqual(shared_cache_keep.read_text(encoding="utf-8"), "do-not-delete-shared-cache")
            self.assertEqual(user_cfg.read_text(encoding="utf-8"), '{"preserve":true}')
            self.assertTrue((rt_dir / "node_modules" / "openclaw" / "package.json").is_file())
            self.assertTrue((rt_dir / "node_modules" / ".bin" / "openclaw.cmd").is_file())

    def test_node_lts_preferred_after_v24_tls_error_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local_app = base / "LocalAppData"
            dep_root = local_app / "MemberInstaller" / "dependencies"
            oc_root = base / "UserProfile" / "openclaw"
            rt_dir = oc_root / "runtime" / "2026.12.12"
            logs_dir = oc_root / "logs"

            state_file = base / "npm_count.txt"
            attempts_jsonl = base / "attempts.jsonl"
            behavior = self._mock_npm_script(state_file, attempts_jsonl, "lts_succeeds_after_v24_tls_fail")
            _, node24, _ = self._create_mock_toolchain(dep_root, "node-v24.21.0-win-x64", True, behavior, state_file)
            _, node22, npm22 = self._create_mock_toolchain(dep_root, "node-v22.14.0-win-x64", False, behavior, state_file)

            ps = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                $res = Invoke-OpenClawNpmInstall -RuntimeDir {_ps_quote(str(rt_dir))} -OpenClawRoot {_ps_quote(str(oc_root))} -OpenClawVersion '2026.12.12' -LogsDir {_ps_quote(str(logs_dir))}
                [pscustomobject]@{{
                  Success = $res.Success
                  AttemptCount = $res.Attempts.Count
                  PrimaryNodeExe = $res.PrimaryNodeExe
                  UsedNodeExe = $res.UsedNodeExe
                  UsedNpmCmd = $res.UsedNpmCmd
                }} | ConvertTo-Json -Depth 4
                """
            )
            proc = self._run_ps(ps, env_overrides={"LOCALAPPDATA": str(local_app), "EMTROLY_SKIP_PROCESS_SWEEP": "1"})
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["Success"])
            self.assertEqual(out["AttemptCount"], 2)
            self.assertEqual(Path(out["PrimaryNodeExe"]).resolve(), node24.resolve())
            self.assertEqual(Path(out["UsedNodeExe"]).resolve(), node22.resolve())
            self.assertEqual(Path(out["UsedNpmCmd"]).resolve(), npm22.resolve())

    def test_total_npm_failure_exhausts_ladder_with_chacha20_and_fallback_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local_app = base / "LocalAppData"
            dep_root = local_app / "MemberInstaller" / "dependencies"
            oc_root = base / "UserProfile" / "openclaw"
            rt_dir = oc_root / "runtime" / "2026.12.12"
            logs_dir = oc_root / "logs"

            state_file = base / "npm_count.txt"
            attempts_jsonl = base / "attempts.jsonl"
            self._create_mock_toolchain(
                dep_root,
                "node-v24.21.0-win-x64",
                True,
                self._mock_npm_script(state_file, attempts_jsonl, "always_fail_tls"),
                state_file,
            )

            ps = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                $errMsg = ''
                try {{
                  [void](Invoke-OpenClawNpmInstall -RuntimeDir {_ps_quote(str(rt_dir))} -OpenClawRoot {_ps_quote(str(oc_root))} -OpenClawVersion '2026.12.12' -LogsDir {_ps_quote(str(logs_dir))})
                }} catch {{
                  $errMsg = $_.Exception.Message
                }}
                [pscustomobject]@{{
                  Threw = $errMsg
                  LastIsTls = $script:LastOpenClawNpmResult.IsTlsError
                  Labels = @($script:LastOpenClawNpmResult.Attempts | ForEach-Object {{ $_.Label }})
                  Success = $script:LastOpenClawNpmResult.Success
                }} | ConvertTo-Json -Depth 4
                """
            )
            proc = self._run_ps(ps, env_overrides={"LOCALAPPDATA": str(local_app), "EMTROLY_SKIP_PROCESS_SWEEP": "1"})
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["Threw"], "Private OpenClaw installation failed.")
            self.assertFalse(out["Success"])
            self.assertTrue(out["LastIsTls"])
            self.assertEqual(
                out["Labels"],
                [
                    "primary-default",
                    "tls-single-retry-schannel",
                ],
            )
            records = [json.loads(line) for line in attempts_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(records), 2)
            # Single retry uses maxsockets=1, ia32cap, ChaCha20 !AESGCM:!GCM, and SChannel bridge
            self.assertEqual(records[0]["userconfig_registry"], "https://registry.npmjs.org/")
            self.assertIn("CHACHA20", records[1]["node_options"])
            self.assertIn("!AESGCM:!GCM", records[1]["node_options"])
            self.assertEqual(records[1]["ia32cap"], "~0x200000200000000")
            self.assertEqual(records[1]["maxsockets"], "1")
            self.assertTrue(records[1]["userconfig_registry"].startswith("http://127.0.0.1:"))
            self.assertFalse((rt_dir / "node_modules").exists())
            self.assertTrue((logs_dir / "npm-install-attempt-2.log").is_file())
            self.assertFalse((logs_dir / "npm-install-attempt-3.log").exists())

    def test_npm_exit_zero_missing_package_json_or_openclaw_cmd_fails_verification(self) -> None:
        for scenario, expected_missing in (
            ("exit_zero_missing_package_json", "package.json"),
            ("exit_zero_missing_openclaw_cmd", "openclaw.cmd"),
        ):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                local_app = base / "LocalAppData"
                dep_root = local_app / "MemberInstaller" / "dependencies"
                oc_root = base / "UserProfile" / "openclaw"
                rt_dir = oc_root / "runtime" / "2026.12.12"
                logs_dir = oc_root / "logs"

                state_file = base / "npm_count.txt"
                attempts_jsonl = base / "attempts.jsonl"
                self._create_mock_toolchain(
                    dep_root,
                    "node-v24.21.0-win-x64",
                    True,
                    self._mock_npm_script(state_file, attempts_jsonl, scenario),
                    state_file,
                )

                ps = textwrap.dedent(
                    f"""
                    $ErrorActionPreference = 'Stop'
                    . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                    $errMsg = ''
                    try {{
                      [void](Invoke-OpenClawNpmInstall -RuntimeDir {_ps_quote(str(rt_dir))} -OpenClawRoot {_ps_quote(str(oc_root))} -OpenClawVersion '2026.12.12' -LogsDir {_ps_quote(str(logs_dir))})
                    }} catch {{
                      $errMsg = $_.Exception.Message
                    }}
                    [pscustomobject]@{{
                      Threw = $errMsg
                      VerificationFailed = $script:LastOpenClawNpmResult.VerificationFailed
                      MissingArtifacts = @($script:LastOpenClawNpmResult.MissingArtifacts)
                      ErrorMessage = $script:LastOpenClawNpmResult.ErrorMessage
                    }} | ConvertTo-Json -Depth 4
                    """
                )
                proc = self._run_ps(ps, env_overrides={"LOCALAPPDATA": str(local_app), "EMTROLY_SKIP_PROCESS_SWEEP": "1"})
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
                out = json.loads(proc.stdout)
                self.assertEqual(out["Threw"], "openclaw-npm-verification-failed")
                self.assertTrue(out["VerificationFailed"])
                self.assertTrue(any(expected_missing in m for m in out["MissingArtifacts"]), msg=out)

    def test_wait_runtime_process_exit_waits_for_active_node_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            rt_dir = base / "openclaw" / "runtime" / "2026.12.12"
            rt_dir.mkdir(parents=True, exist_ok=True)
            marker_js = rt_dir / "hold.js"
            marker_js.write_text("setTimeout(() => {}, 700);", encoding="utf-8")

            ps = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                $child = Start-Process -FilePath {_ps_quote(self.real_node)} -ArgumentList @({_ps_quote(str(marker_js))}) -PassThru -WindowStyle Hidden
                $sw = [Diagnostics.Stopwatch]::StartNew()
                Wait-EmTroLyRuntimeProcessesExit -TargetDir {_ps_quote(str(rt_dir))} -WaitMs 5000
                $sw.Stop()
                $stillRunning = $false
                try {{
                  $pCheck = Get-Process -Id $child.Id -ErrorAction SilentlyContinue
                  if ($pCheck -and -not $pCheck.HasExited) {{ $stillRunning = $true }}
                }} catch {{}}
                [pscustomobject]@{{
                  ElapsedMs = [int]$sw.ElapsedMilliseconds
                  StillRunning = $stillRunning
                }} | ConvertTo-Json
                """
            )
            proc = self._run_ps(ps, env_overrides={"EMTROLY_SKIP_PROCESS_SWEEP": "0"})
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertFalse(out["StillRunning"])
            self.assertGreaterEqual(out["ElapsedMs"], 350)

    def test_run_native_install_separates_primary_and_autoheal_errors(self) -> None:
        for case_name, autoheal_mode in (
            ("autoheal_returns_path_missing", "path_missing"),
            ("autoheal_returns_other_error", "other_error"),
        ):
            with self.subTest(case=case_name), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                user_home = base / "UserProfile"
                local_app = base / "LocalAppData"
                payload = base / "Payload"
                (user_home).mkdir(parents=True, exist_ok=True)
                (local_app / "OpenClaw" / "bin").mkdir(parents=True, exist_ok=True)
                (local_app / "MemberInstaller" / "dependencies").mkdir(parents=True, exist_ok=True)
                (payload / "windows-installer").mkdir(parents=True, exist_ok=True)
                (payload / "native").mkdir(parents=True, exist_ok=True)

                for src_dir_rel in ("native", "windows-installer"):
                    for src_file in (ROOT / src_dir_rel).glob("*.ps1"):
                        dst = payload / src_dir_rel / src_file.name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_file, dst)

                # Avoid real network downloads during codex-cli step in this runner error-separation test
                (payload / "windows-installer" / "codex-cli.ps1").write_text(
                    "function Install-EmTroLyCodexCliFirst { param([Parameter(ValueFromRemainingArguments=$true)]$ArgsList) return [pscustomobject]@{ Installed=$true; Skipped=$true } }\n",
                    encoding="utf-8-sig",
                )

                # Stub installer producing genuine OpenSSL/npm TLS failure (logged via EMTROLY_INSTALL_LOG_FILE as real installer does)
                (payload / "install-native-windows.ps1").write_text(
                    textwrap.dedent(
                        """
                        param([Parameter(ValueFromRemainingArguments=$true)]$Ignored)
                        $lines = @(
                          "npm error code ERR_SSL_CIPHER_OPERATION_FAILED",
                          "npm error ERR_SSL_DECRYPTION_FAILED_OR_BAD_RECORD_MAC",
                          "npm error ossl_gcm_stream_update: cipher operation failed"
                        )
                        if ($env:EMTROLY_INSTALL_LOG_FILE) {
                          [IO.File]::AppendAllLines($env:EMTROLY_INSTALL_LOG_FILE, [string[]]$lines, [Text.UTF8Encoding]::new($false))
                        }
                        $lines | ForEach-Object { Write-Output $_ }
                        throw "Private OpenClaw installation failed."
                        """
                    ),
                    encoding="utf-8-sig",
                )

                # Put mock codex.cmd on isolated PATH so Ensure-AutoHealCodexBinary uses it cleanly in <1s
                ah_bin = base / "AutoHealBin"
                ah_bin.mkdir(parents=True, exist_ok=True)
                ah_worker = ah_bin / "codex_mock.py"
                if autoheal_mode == "path_missing":
                    ah_worker.write_text(
                        "import sys\nif '--version' in sys.argv:\n  print('codex 0.1.0'); sys.exit(0)\nsys.stderr.write('The system cannot find the path specified.\\n')\nsys.exit(1)\n",
                        encoding="utf-8",
                    )
                else:
                    ah_worker.write_text(
                        "import sys\nif '--version' in sys.argv:\n  print('codex 0.1.0'); sys.exit(0)\nsys.stderr.write('simulated-codex-network-error\\n')\nsys.exit(1)\n",
                        encoding="utf-8",
                    )
                (ah_bin / "codex.cmd").write_text(
                    f'@echo off\r\n"{sys.executable}" "{ah_worker}" %*\r\nexit /b %ERRORLEVEL%\r\n',
                    encoding="ascii",
                )

                settings_path = base / "settings.json"
                settings_obj = {
                    "member": "emtrolytest",
                    "telegram_token": "123456:FAKE_TEST_TOKEN_DO_NOT_USE_99999",
                    "owner_ids": "99999",
                    "group_id": "-100123456",
                    "assistant_name": "EmTroLyTest",
                    "style": "friendly",
                    "addressing": "em",
                    "audience": "general",
                    "base_url": "https://codex.anhlaptrinh.vn/v1",
                    "model": "gpt-6.2-sol",
                    "ai_api_key": "sk-test-fake-key-value-12345",
                    "gateway_port": 0,
                    "accept_full_access": True,
                    "skip_editor": True,
                    "configure_zalo": False,
                    "force_reinstall": False,
                }
                settings_path.write_text(json.dumps(settings_obj), encoding="utf-8")
                log_file = base / "runner.log"

                wrapper_ps = textwrap.dedent(
                    f"""
                    $ErrorActionPreference = 'Stop'
                    function Invoke-RestMethod {{
                      param($Uri, $Method, $Body, $Headers, $TimeoutSec, $MaximumRedirection, [switch]$UseBasicParsing)
                      if ([string]$Uri -like '*/models*') {{
                        return [pscustomobject]@{{ data = @([pscustomobject]@{{ id = 'gpt-6.2-sol' }}) }}
                      }}
                      return [pscustomobject]@{{ ok = $true; result = [pscustomobject]@{{ id = 1; is_bot = $true; username = 'testbot' }} }}
                    }}
                    & {_ps_quote(str(payload / 'windows-installer' / 'run-native-install.ps1'))} `
                      -SettingsFile {_ps_quote(str(settings_path))} `
                      -PayloadRoot {_ps_quote(str(payload))} `
                      -LogFile {_ps_quote(str(log_file))}
                    exit $LASTEXITCODE
                    """
                )
                (user_home).mkdir(parents=True, exist_ok=True)
                app_data = base / "AppData"
                app_data.mkdir(parents=True, exist_ok=True)
                sys_root = os.environ.get("SystemRoot", r"C:\Windows")
                iso_path = f"{ah_bin};{sys_root}\\System32;{sys_root};{sys_root}\\System32\\WindowsPowerShell\\v1.0"
                proc = self._run_ps(
                    wrapper_ps,
                    env_overrides={
                        "USERPROFILE": str(user_home),
                        "LOCALAPPDATA": str(local_app),
                        "APPDATA": str(app_data),
                        "HOME": str(user_home),
                        "PATH": iso_path,
                    },
                    timeout=45,
                )
                self.assertNotEqual(proc.returncode, 0)
                diag_path = Path(str(log_file) + ".diag.json")
                self.assertTrue(diag_path.is_file(), msg=proc.stdout + "\n" + proc.stderr)
                diag = json.loads(diag_path.read_text(encoding="utf-8-sig"))

                self.assertEqual(diag["code"], "Private OpenClaw installation failed.", msg=diag)
                self.assertIn("npm/OpenSSL", diag["friendlyMessage"])
                self.assertIn("HTTPS", diag["friendlyMessage"])
                self.assertNotIn("antivirus", diag["friendlyMessage"].lower())
                self.assertNotIn("diệt virus", diag["friendlyMessage"].lower())
                self.assertIn("Private OpenClaw installation failed.", diag["primaryInstallerError"])
                self.assertIn("npm/OpenSSL failed to decrypt HTTPS data", diag["primaryInstallerError"])
                self.assertIn("Primary installer error", diag["technicalDetail"])
                self.assertIn("Auto-Heal diagnostic error", diag["technicalDetail"])

                if autoheal_mode == "path_missing":
                    self.assertIn("The system cannot find the path specified.", diag["autoHealError"])
                    self.assertNotIn("The system cannot find the path specified.", diag["primaryInstallerError"])
                else:
                    self.assertIn("simulated-codex-network-error", diag["autoHealError"])
                    all_text = "\n".join(
                        str(diag.get(k, ""))
                        for k in ("friendlyMessage", "primaryInstallerError", "autoHealSummary", "autoHealError", "technicalDetail")
                    )
                    self.assertNotIn("The system cannot find the path specified.", all_text)

    def test_retry_escalates_from_openssl_failures_to_schannel_bridge_and_succeeds(self) -> None:
        class _MockRegistryHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_ref = None

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                port = self.server.server_address[1]
                if self.path == "/openclaw":
                    payload = json.dumps(
                        {
                            "name": "openclaw",
                            "versions": {
                                "2026.12.12": {
                                    "name": "openclaw",
                                    "version": "2026.12.12",
                                    "dist": {
                                        "tarball": f"http://127.0.0.1:{port}/openclaw/-/openclaw-2026.12.12.tgz",
                                        "integrity": "sha512-TEST_INTEGRITY_KEEP_123==",
                                    },
                                }
                            },
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path == "/openclaw/-/openclaw-2026.12.12.tgz":
                    body = b"FAKE-TGZ-PAYLOAD-BYTES-OK"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        class _ThreadServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        httpd = _ThreadServer(("127.0.0.1", 0), _MockRegistryHandler)
        mock_port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                local_app = base / "LocalAppData"
                dep_root = local_app / "MemberInstaller" / "dependencies"
                oc_root = base / "UserProfile" / "openclaw"
                rt_dir = oc_root / "runtime" / "2026.12.12"
                logs_dir = oc_root / "logs"

                state_file = base / "npm_count.txt"
                attempts_jsonl = base / "attempts.jsonl"
                self._create_mock_toolchain(
                    dep_root,
                    "node-v24.21.0-win-x64",
                    True,
                    self._mock_npm_script(state_file, attempts_jsonl, "openssl_fails_all_then_schannel_bridge_succeeds"),
                    state_file,
                )

                ps = textwrap.dedent(
                    f"""
                    $ErrorActionPreference = 'Stop'
                    . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                    $res = Invoke-OpenClawNpmInstall `
                      -RuntimeDir {_ps_quote(str(rt_dir))} `
                      -OpenClawRoot {_ps_quote(str(oc_root))} `
                      -OpenClawVersion '2026.12.12' `
                      -LogsDir {_ps_quote(str(logs_dir))} `
                      -PrimaryRegistry {_ps_quote(f'http://127.0.0.1:{mock_port}/')}
                    [pscustomobject]@{{
                      Success = $res.Success
                      Labels = @($res.Attempts | ForEach-Object {{ $_.Label }})
                      UsedBridgeLast = $res.Attempts[-1].UsedBridge
                    }} | ConvertTo-Json -Depth 4
                    """
                )
                proc = self._run_ps(ps, env_overrides={"LOCALAPPDATA": str(local_app), "EMTROLY_SKIP_PROCESS_SWEEP": "1"})
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
                out = json.loads(proc.stdout)
                self.assertTrue(out["Success"])
                self.assertTrue(out["UsedBridgeLast"])
                self.assertEqual(
                    out["Labels"],
                    [
                        "primary-default",
                        "tls-single-retry-schannel",
                    ],
                )
                log2 = (logs_dir / "npm-install-attempt-2.log").read_text(encoding="utf-8")
                self.assertIn("schannel_bridge=true", log2)
                self.assertTrue((rt_dir / "node_modules" / "openclaw" / "package.json").is_file())
                self.assertTrue((rt_dir / "node_modules" / ".bin" / "openclaw.cmd").is_file())
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_schannel_bridge_blocks_disallowed_hosts_and_retries_via_curl_on_truncation(self) -> None:
        trunc_hits = {"n": 0}
        trunc_lock = threading.Lock()

        class _TruncHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/pkg/-/trunc.tgz":
                    with trunc_lock:
                        trunc_hits["n"] += 1
                        cur = trunc_hits["n"]
                    full = b"Z" * 100
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    if cur <= 2:
                        # Simulate abrupt TCP truncation after 10 bytes on first two .NET reads
                        self.wfile.write(full[:10])
                        self.wfile.flush()
                        self.close_connection = True
                    else:
                        self.wfile.write(full)
                elif self.path == "/evil-meta":
                    port = self.server.server_address[1]
                    payload = json.dumps(
                        {
                            "ok": f"http://127.0.0.1:{port}/pkg/-/trunc.tgz",
                            "versions": {
                                "1": {
                                    "dist": {
                                        "tarball": "https://evil.example.com/bad.tgz",
                                        "integrity": "sha512-KEEP",
                                    }
                                },
                                "2": {
                                    "dist": {
                                        "tarball": f"http://127.0.0.1:{port}/pkg/-/trunc.tgz",
                                        "integrity": "sha512-KEEP2",
                                    }
                                },
                            },
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        class _ThreadServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        httpd = _ThreadServer(("127.0.0.1", 0), _TruncHandler)
        mock_port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            ps = textwrap.dedent(
                f"""
                $ErrorActionPreference = 'Stop'
                . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                $b = Start-EmTroLyNpmSChannelBridge -UpstreamRegistryUrl {_ps_quote(f'http://127.0.0.1:{mock_port}/')}
                if (-not $b) {{ throw 'bridge-init-failed' }}
                try {{
                  $metaResp = Invoke-WebRequest -UseBasicParsing -Uri ($b.ProxyUrl + 'evil-meta') -TimeoutSec 15
                  $meta = $metaResp.Content | ConvertFrom-Json
                  $forbiddenStatus = 0
                  try {{
                    [void](Invoke-WebRequest -UseBasicParsing -Uri ($b.ProxyUrl + '__tarball__/https/evil.example.com/bad.tgz') -TimeoutSec 15)
                  }} catch {{
                    if ($_.Exception.Response) {{ $forbiddenStatus = [int]$_.Exception.Response.StatusCode }}
                  }}
                  $tgzResp = Invoke-WebRequest -UseBasicParsing -Uri $meta.versions.'2'.dist.tarball -TimeoutSec 20
                  [pscustomobject]@{{
                    EvilTarball = [string]$meta.versions.'1'.dist.tarball
                    GoodTarball = [string]$meta.versions.'2'.dist.tarball
                    ForbiddenStatus = $forbiddenStatus
                    TarballLen = $tgzResp.RawContentLength
                    CurlFallbackCount = $b.CurlFallbackCount
                  }} | ConvertTo-Json
                }} finally {{
                  $b.Dispose()
                }}
                """
            )
            proc = self._run_ps(ps)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["EvilTarball"], "https://evil.example.com/bad.tgz")
            self.assertTrue(out["GoodTarball"].startswith("http://127.0.0.1:"))
            self.assertIn("/__tarball__/http/", out["GoodTarball"])
            self.assertEqual(out["ForbiddenStatus"], 403)
            self.assertEqual(out["TarballLen"], 100)
            self.assertGreaterEqual(out["CurlFallbackCount"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_schannel_bridge_resumes_truncated_tarball_via_http_range_and_rejects_broken_dp0_cmd_and_locked_ico(self) -> None:
        import hashlib

        full_payload = b"EMTROLY_STREAMED_TARBALL_CHUNK_" * 8192  # ~253 KB
        expected_sha256 = hashlib.sha256(full_payload).hexdigest().lower()
        range_state = {"calls": 0, "saw_range": False}
        range_lock = threading.Lock()

        class _RangeHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/pkg/-/large.tgz":
                    rng = self.headers.get("Range", "")
                    with range_lock:
                        range_state["calls"] += 1
                        call_num = range_state["calls"]
                        if rng.startswith("bytes="):
                            range_state["saw_range"] = True
                    if call_num == 1:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(len(full_payload)))
                        self.end_headers()
                        self.wfile.write(full_payload[:90000])
                        self.wfile.flush()
                        self.close_connection = True
                        return
                    if rng.startswith("bytes="):
                        start_offset = int(rng.split("=", 1)[1].split("-", 1)[0])
                        rem = full_payload[start_offset:]
                        self.send_response(206)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Range", f"bytes {start_offset}-{len(full_payload)-1}/{len(full_payload)}")
                        self.send_header("Content-Length", str(len(rem)))
                        self.end_headers()
                        self.wfile.write(rem)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(full_payload)))
                    self.end_headers()
                    self.wfile.write(full_payload)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        class _ThreadServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        httpd = _ThreadServer(("127.0.0.1", 0), _RangeHandler)
        mock_port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                broken_bin = base / "broken-npm"
                broken_bin.mkdir(parents=True, exist_ok=True)
                broken_cmd = broken_bin / "codex.cmd"
                broken_cmd.write_text(
                    '@echo off\r\n"%~dp0\\missing-subdir\\node.exe" "%~dp0\\node_modules\\@openai\\codex\\bin\\codex.js" %*\r\n',
                    encoding="ascii",
                )
                ui_dir = base / "EmTroLyUI"

                ps = textwrap.dedent(
                    f"""
                    $ErrorActionPreference = 'Stop'
                    . {_ps_quote(str(ROOT / 'native' / 'openclaw-npm.ps1'))}
                    . {_ps_quote(str(ROOT / 'windows-installer' / 'auto-heal-codex.ps1'))}
                    . {_ps_quote(str(ROOT / 'windows-installer' / 'codex-cli.ps1'))}

                    # 1. Broken %~dp0 codex.cmd must be rejected cleanly (no 'cannot find the path specified' leak)
                    $runnable = Test-EmTroLyCodexBinaryRunnable -Executable {_ps_quote(str(broken_cmd))}
                    if ($runnable) {{ throw 'broken-dp0-cmd-accepted' }}

                    # 2. SChannel bridge must resume truncated tarball via HTTP 206 Range and deliver exact SHA-256
                    $b = Start-EmTroLyNpmSChannelBridge -UpstreamRegistryUrl {_ps_quote(f'http://127.0.0.1:{mock_port}/')}
                    if (-not $b) {{ throw 'bridge-init-failed' }}
                    $dlOut = Join-Path {_ps_quote(str(base))} 'downloaded.tgz'
                    try {{
                      Invoke-WebRequest -UseBasicParsing -Uri ($b.ProxyUrl + '__tarball__/http/127.0.0.1:' + {mock_port} + '/pkg/-/large.tgz') -OutFile $dlOut -TimeoutSec 25
                    }} finally {{
                      $b.Dispose()
                    }}
                    $actualSha = (Get-FileHash -LiteralPath $dlOut -Algorithm SHA256).Hash.ToLowerInvariant()

                    # 3. Sync-EmTroLyUiPayload must not throw IOException when alt.ico is already open with Read share
                    $icoTarget = Join-Path {_ps_quote(str(ui_dir))} 'windows-installer\\alt.ico'
                    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $icoTarget))
                    Copy-Item -LiteralPath {_ps_quote(str(ROOT / 'windows-installer' / 'alt.ico'))} -Destination $icoTarget -Force
                    $lockFs = [IO.File]::Open($icoTarget, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
                    try {{
                      Copy-EmTroLyFileIfChanged -SourcePath {_ps_quote(str(ROOT / 'windows-installer' / 'alt.ico'))} -DestinationPath $icoTarget
                    }} finally {{
                      $lockFs.Dispose()
                    }}

                    [pscustomobject]@{{
                      Runnable = $runnable
                      Sha256 = $actualSha
                      Size = (Get-Item -LiteralPath $dlOut).Length
                    }} | ConvertTo-Json
                    """
                )
                proc = self._run_ps(ps)
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
                out = json.loads(proc.stdout)
                self.assertFalse(out["Runnable"])
                self.assertEqual(out["Size"], len(full_payload))
                self.assertEqual(out["Sha256"], expected_sha256)
                self.assertTrue(range_state["saw_range"], "Expected SChannel bridge to send HTTP Range header on retry")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_prebuilt_runtime_extracts_cleanly_under_vietnamese_unicode_user_profile(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            archive_bytes = b""
            sha256 = ""

            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/runtime.tar.gz.sha256":
                    body = f"{type(self).sha256}  runtime.tar.gz\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/runtime.tar.gz":
                    body = type(self).archive_bytes
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        with tempfile.TemporaryDirectory() as tmp:
            archive, expected_sha = self._create_prebuilt_runtime_archive(Path(tmp))
            Handler.archive_bytes = archive.read_bytes()
            Handler.sha256 = expected_sha
            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = Path(tmp) / "Người Dùng Nguyễn Văn Ánh — Đức"
                local_app = base / "LocalAppData"
                oc_root = base / "openclaw"
                runtime_dir = oc_root / "runtime" / "2026.12.12"
                logs_dir = oc_root / "logs"
                dep_root = local_app / "MemberInstaller" / "dependencies"
                self._create_mock_toolchain(
                    dep_root,
                    "node-v24.21.0-win-x64",
                    True,
                    self._mock_npm_script(Path(tmp) / "npm_count.txt", Path(tmp) / "attempts.jsonl", "always_fail_tls"),
                    Path(tmp) / "npm_count.txt",
                )
                env = {
                    "LOCALAPPDATA": str(local_app),
                    "EMTROLY_PREBUILT_RUNTIME_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz",
                    "EMTROLY_PREBUILT_RUNTIME_SHA256_URL": f"http://127.0.0.1:{server.server_address[1]}/runtime.tar.gz.sha256",
                    "EMTROLY_PREBUILT_RUNTIME_ALLOW_LOOPBACK": "1",
                    "EMTROLY_SKIP_PROCESS_SWEEP": "1",
                }
                proc = self._run_ps(self._prebuilt_ps(runtime_dir, oc_root, logs_dir), env_overrides=env)
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
                out = json.loads(proc.stdout)
                self.assertTrue(out["Success"], out)
                self.assertTrue(out["Prebuilt"], "Prebuilt runtime must extract under Vietnamese Unicode user profile path")
                self.assertFalse(out["UsedNpm"])
                self.assertTrue(out["OpenClawMjs"])
                self.assertTrue((runtime_dir / "node_modules" / ".bin" / "openclaw.cmd").is_file())
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()

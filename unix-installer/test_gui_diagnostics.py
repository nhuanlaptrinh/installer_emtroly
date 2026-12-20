"""Unit tests for Windows-matched Unix GUI diagnostics, secret scrubbing & payload retry."""

from pathlib import Path
import sys
import unittest

UNIX_DIR = Path(__file__).resolve().parent
if str(UNIX_DIR) not in sys.path:
    sys.path.insert(0, str(UNIX_DIR))

import gui  # noqa: E402


class GuiDiagnosticsTests(unittest.TestCase):
    def test_gui_source_has_no_label_key_bug_and_has_codex_copy_controls(self):
        src = (UNIX_DIR / "gui.py").read_text(encoding="utf-8")
        compile(src, str(UNIX_DIR / "gui.py"), "exec")
        self.assertNotIn("label_key", src)
        self.assertIn("Sao chép lỗi cho Codex CLI", src)
        self.assertIn("Mở Công cụ Codex CLI →", src)
        self.assertIn("Tự sửa lỗi bằng Codex", src)
        self.assertIn("CHI TIẾT SỰ CỐ & CHẨN ĐOÁN", src)
        self.assertIn("Tiến trình tự động từ A–Z", src)
        self.assertIn("TRIỂN KHAI & QUẢN LÝ", src)
        self.assertIn("CÔNG CỤ & HỆ THỐNG", src)
        self.assertNotIn("Trợ lý OpenClaw", src)
        self.assertNotIn("trợ lý OpenClaw", src)
        self.assertNotIn('res["owner_ids"]', src)
        self.assertNotIn('res["group_ids"]', src)
        self.assertIn('res.get("owners")', src)
        self.assertIn('res.get("groups")', src)

    def test_scrub_all_secrets_masks_api_keys_and_bot_tokens(self):
        raw = (
            "Failed with key sk-proj-abc1234567890xyz and bot "
            "123456789:AAHabcdefghijklmnopqrstuvwx and Bearer mysecrettoken123456 "
            "plus custom-secret-999"
        )
        cleaned = gui.scrub_all_secrets(raw, secrets=("custom-secret-999",))
        self.assertNotIn("sk-proj-abc1234567890xyz", cleaned)
        self.assertNotIn("123456789:AAHabcdefghijklmnopqrstuvwx", cleaned)
        self.assertNotIn("mysecrettoken123456", cleaned)
        self.assertNotIn("custom-secret-999", cleaned)

    def test_infer_install_stage_maps_steps_and_autoheal(self):
        s1, _, p1, h1 = gui.infer_install_stage("Đang kiểm tra Telegram và nhà cung cấp AI...", 1)
        self.assertEqual((s1, h1), (1, False))
        self.assertGreaterEqual(p1, 10)

        s_sys, stage_sys, _, _ = gui.infer_install_stage(
            "Không kết nối được dịch vụ systemd của người dùng (systemd --user).",
            1,
        )
        self.assertEqual(s_sys, 1)
        self.assertIn("Kiểm tra máy", stage_sys)

        s2, _, _, h2 = gui.infer_install_stage("Đang cài đặt Codex CLI...", 1)
        self.assertEqual((s2, h2), (2, False))

        s3, _, _, h3 = gui.infer_install_stage("Đang chuẩn bị Python...", 2)
        self.assertEqual((s3, h3), (3, False))

        s4, _, _, h4 = gui.infer_install_stage("Đang cài OpenClaw và các skill...", 3)
        self.assertEqual((s4, h4), (4, False))

        sh, _, _, hh = gui.infer_install_stage("Codex CLI đang tự sửa lỗi bước cài skill...", 4)
        self.assertEqual((sh, hh), (4, True))

        s5, _, _, h5 = gui.infer_install_stage("Đang cài đặt Zalo cá nhân (/zaloqr)...", 4)
        self.assertEqual((s5, h5), (5, False))

    def test_gui_module_attributes_all_exist(self):
        import ast
        import codex_setup
        import license_gate
        import provider
        import python_runtime
        import runner
        import service
        import settings
        import store_env
        import telegram
        import uninstaller
        import updater

        mods = {
            m.__name__: m
            for m in (
                codex_setup,
                license_gate,
                provider,
                python_runtime,
                runner,
                service,
                settings,
                store_env,
                telegram,
                uninstaller,
                updater,
            )
        }
        tree = ast.parse((UNIX_DIR / "gui.py").read_text(encoding="utf-8"))
        missing = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mods:
                if not hasattr(mods[node.value.id], node.attr):
                    missing.append(f"L{node.lineno}:{node.value.id}.{node.attr}")
        self.assertEqual(missing, [])

    def test_build_codex_error_report_structure_and_scrubbing(self):
        report = gui.build_codex_error_report(
            "Bước 4 · Cài OpenClaw",
            "Module install failed with sk-secret1234567890",
            error_code="RuntimeError",
            technical_lines=["[12:00:01] Running module-manager.py", "[12:00:02] exit 1"],
            secrets=("my-private-secret",),
        )
        self.assertIn("Thời điểm ghi nhận :", report)
        self.assertIn("Hạng mục thực hiện : Bước 4 · Cài OpenClaw", report)
        self.assertIn("Mã chẩn đoán       : RuntimeError", report)
        self.assertIn("--- Nhật ký kỹ thuật chi tiết (đã ẩn mã bí mật) ---", report)
        self.assertIn("--- Yêu cầu gợi ý gửi cho Codex CLI ---", report)
        self.assertNotIn("sk-secret1234567890", report)

    def test_antigravity_download_urls_and_vsix_unpack(self):
        import json
        import tempfile
        import zipfile
        import codex_setup

        for key in (("Linux", "x64"), ("Linux", "arm64"), ("Darwin", "x64"), ("Darwin", "arm64")):
            url = codex_setup.ANTIGRAVITY_IDE_DOWNLOAD_URLS.get(key, "")
            self.assertTrue(url.startswith("https://edgedl.me.gvt1.com/"), msg=f"Missing URL for {key}")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            vsix = base / "openai.chatgpt.vsix"
            with zipfile.ZipFile(vsix, "w") as zf:
                zf.writestr("extension/package.json", json.dumps({"publisher": "openai", "name": "chatgpt", "version": "26.1201.41126"}))
                zf.writestr("extension/bin/linux-x86_64/codex", "#!/bin/sh\nexit 0\n")
            ext_dir = base / ".antigravity-ide/extensions"
            unpacked = codex_setup._unpack_vsix_to_extensions_dir(vsix, ext_dir, "26.1201.41126", "linux-x64")
            self.assertTrue((unpacked / "package.json").is_file())
            self.assertTrue((ext_dir / "extensions.json").is_file())
            info = codex_setup.get_installed_codex_extension_info(base)
            self.assertTrue(info["installed"])
            self.assertEqual(info["version"], "26.1201.41126")

    def test_license_key_sync_updates_member_secret_and_video_envs_without_clobbering_custom(self):
        import tempfile
        import license_gate

        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            oc_root = home / ".openclaw-member-emtroly"
            oc_root.mkdir(parents=True)
            sec = oc_root / "member-provider.secret"
            sec.write_text("sk-old-emtroly-key-111111\n", encoding="utf-8")

            mc_env = home / ".local/share/installer_emtroly/apps/mc-video/raw-editor/.env"
            mc_env.parent.mkdir(parents=True)
            mc_env.write_text("PBAI_CODEX_API_KEY=sk-old-emtroly-key-111111\nOTHER=1\n", encoding="utf-8")

            vf_env = oc_root / "video-factory/.env"
            vf_env.parent.mkdir(parents=True)
            vf_env.write_text("TOKEN_CODEX_API_KEY=sk-custom-unrelated-key-999\n", encoding="utf-8")

            res = license_gate.sync_api_key_to_local_apps(
                "sk-new-emtroly-key-222222",
                previous_api_key="sk-old-emtroly-key-111111",
                home=home,
            )
            self.assertEqual(res["synced_secrets"], 1)
            self.assertEqual(res["synced_envs"], 1)
            self.assertEqual(sec.read_text(encoding="utf-8").strip(), "sk-new-emtroly-key-222222")
            self.assertIn("PBAI_CODEX_API_KEY=sk-new-emtroly-key-222222", mc_env.read_text(encoding="utf-8"))
            self.assertIn("TOKEN_CODEX_API_KEY=sk-custom-unrelated-key-999", vf_env.read_text(encoding="utf-8"))

    def test_save_license_key_in_isolated_test_env_never_touches_unmocked_host_home(self):
        import os
        import tempfile
        from unittest.mock import patch
        import license_gate

        with tempfile.TemporaryDirectory() as td_cfg, tempfile.TemporaryDirectory() as td_host:
            host_home = Path(td_host).resolve()
            host_secret = host_home / "openclaw" / "member-provider.secret"
            host_secret.parent.mkdir(parents=True)
            host_secret.write_text("sk-real-host-secret-must-stay\n", encoding="utf-8")
            cfg_path = Path(td_cfg).resolve()

            def fake_is_under_temp(p: Path) -> bool:
                rp = Path(p).resolve()
                return rp == cfg_path or cfg_path in rp.parents

            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg_path), "EMTROLY_TEST_MACHINE_ID": "iso-guard-1"}), \
                    patch.object(license_gate.Path, "home", return_value=host_home), \
                    patch.object(license_gate, "_is_under_temp", side_effect=fake_is_under_temp):
                res = license_gate.sync_api_key_to_local_apps("sk-test-should-not-leak-999")
                self.assertEqual(res, {"synced_secrets": 0, "synced_envs": 0})
                saved = license_gate.save_license_key("sk-test-should-not-leak-999")
                self.assertTrue(saved.is_file())
                self.assertEqual(license_gate.get_saved_license_key(), "sk-test-should-not-leak-999")
                self.assertEqual(host_secret.read_text(encoding="utf-8").strip(), "sk-real-host-secret-must-stay")

    def test_zalo_addons_frozen_python_guard(self):
        import importlib.util
        from unittest.mock import patch

        repo_root = UNIX_DIR.parent
        spec = importlib.util.spec_from_file_location("run_zalo_addons_test", repo_root / "zalo/run_zalo_addons.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with patch.object(mod.sys, "frozen", True, create=True), \
                patch.object(mod.sys, "executable", "/usr/lib/emtroly/emtroly"):
            resolved = mod._resolve_real_python_exe(Path("/nonexistent-home"))
            self.assertNotEqual(resolved, "/usr/lib/emtroly/emtroly")

    def test_build_script_includes_venv_hidden_import(self):
        build_sh = (UNIX_DIR.parent / "build-unix-installer.sh").read_text(encoding="utf-8")
        self.assertIn("--hidden-import venv", build_sh)

    def test_gui_uses_real_zalo_qr_flags_and_versioned_runtime(self):
        src = (UNIX_DIR / "gui.py").read_text(encoding="utf-8")
        self.assertIn("--root", src)
        self.assertIn("--qr-out", src)
        self.assertNotIn("--qr-file", src)
        self.assertNotIn('runtime/node_modules/openclaw/openclaw.mjs', src)
        self.assertIn("find_openclaw_cli_entry", src)


if __name__ == "__main__":
    unittest.main()

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_install():
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(
            [sys.executable, str(ROOT / "installer" / "install_blender_video.py"), "--target", td],
            check=True,
        )
        target = Path(td)
        assert (target / "blender_app" / "cli.py").is_file()
        assert (target / "blender_app" / "renderer.py").is_file()
        assert (target / "blender_app" / "assets" / "brand-logo.png").is_file()
        assert (target / "skills" / "blender-video" / "SKILL.md").is_file()
        runtime = json.loads((target / "blender-video.runtime.json").read_text(encoding="utf-8"))
        assert runtime["product"] == "blender-video"


class BlenderVideoInstallerTests(unittest.TestCase):
    def test_install_bundle_and_assets(self):
        test_install()

    def test_cli_help_and_draft_fallback(self):
        from unittest import mock

        sys.path.insert(0, str(ROOT / "blender_app"))
        import cli as blender_cli

        with mock.patch.object(blender_cli, "load_codex_keys", return_value=[]):
            plan = blender_cli.plan_3d_storyboard(
                "3 bước xây dựng hệ thống tự động hóa bằng AI",
                target_seconds=11.0,
                aspect="9:16",
            )
        self.assertEqual(len(plan["scenes"]), 3)
        self.assertTrue(plan["title"])
        self.assertTrue(plan["scenes"][0]["voice"])

    def test_sync_openclaw_workspaces_windows_backslash_path(self):
        import install_blender_video as inst

        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "openclaw"
            ws_ded = state / "workspace-blender-video"
            ws_ded.mkdir(parents=True)
            (ws_ded / "AGENTS.md").write_text(
                "## Blender Video account routing\n\nOld text\n\n## Codex image generation\nKeep me\n",
                encoding="utf-8",
            )
            inst._sync_openclaw_workspaces(
                state_dir=state,
                src_dir=ROOT,
                app_root=Path(r"C:\Users\TestUser\AppData\Local\EmTroLy\Apps\blender-video"),
            )
            txt = (ws_ded / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(r"C:\Users\TestUser\AppData\Local\EmTroLy\Apps\blender-video", txt)
            self.assertIn("## Codex image generation", txt)
            self.assertTrue((ws_ded / "skills" / "blender-video" / "SKILL.md").is_file())

    def test_cross_platform_default_root_openclaw_discovery_and_cli_flags(self):
        from unittest import mock
        import install_blender_video as inst

        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "unix_home"
            member_dir = fake_home / ".openclaw-member-emtroly"
            (member_dir / "workspace").mkdir(parents=True)
            with mock.patch.object(inst.Path, "home", return_value=fake_home), mock.patch.dict(
                inst.os.environ, {"HOME": str(fake_home), "OPENCLAW_CONFIG_PATH": ""}, clear=False
            ):
                unix_root = inst.default_app_root(is_windows=False)
                self.assertEqual(
                    unix_root,
                    fake_home / ".local" / "share" / "installer_emtroly" / "apps" / "blender-video",
                )
                states = inst.discover_openclaw_states(is_windows=False)
                self.assertIn(member_dir.resolve(), states)

            # Verify --update / --open-only / --no-open CLI flags run cleanly
            target_dir = Path(td) / "installed_app"
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "installer" / "install_blender_video.py"),
                    "--target",
                    str(target_dir),
                    "--update",
                    "--no-open",
                ],
                check=True,
            )
            res_open = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "installer" / "install_blender_video.py"),
                    "--target",
                    str(target_dir),
                    "--open-only",
                ],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertIn("Blender Video ready", res_open.stdout)


if __name__ == "__main__":
    unittest.main()

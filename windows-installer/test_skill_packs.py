import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
APPLIER = ROOT / "native/apply_skill_pack.py"
PACKS_JSON = ROOT / "profiles/customer-skill-packs.json"
HELPERS_PS1 = ROOT / "windows-installer/wizard-helpers.ps1"
WIN_PS = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


class CustomerSkillPacksTests(unittest.TestCase):
    def test_customer_skill_packs_exclude_all_internal_alt_skills(self):
        data = json.loads(PACKS_JSON.read_text(encoding="utf-8-sig"))
        excluded = set(data.get("internal_exclude") or [])
        self.assertIn("finance-nhuan-nhi-report-bot", excluded)
        self.assertIn("quan-ly-cong-viec-team-alt", excluded)
        self.assertIn("quan-ly-tai-khoan-cong-nghe", excluded)
        self.assertIn("partner-token-billing", excluded)
        self.assertIn("member-vps-manager-telegram", excluded)
        self.assertIn("cau-hinh-alt-codex_new", excluded)
        self.assertNotIn("cau-hinh-alt-codex", excluded)

        essential = next(p for p in data.get("packs") or [] if p.get("id") == "customer-essential")
        self.assertIn("cau-hinh-alt-codex", essential.get("skills") or [])
        module_skills = json.loads((ROOT / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertIn("cau-hinh-alt-codex", module_skills.get("basic-assistant") or [])
        private_business_skills = {
            "finance-nhuan-nhi-report-bot",
            "quan-ly-cong-viec-team-alt",
            "quan-ly-tai-khoan-cong-nghe",
            "partner-token-billing",
            "partner-token-storefront-tonia",
            "cdx-reseller-token-dashboard",
            "member-vps-manager-telegram",
            "messenger-bstuannk-fanpage",
            "messenger-customer-history-daily-telegram-report",
            "9router-usage-dashboard",
            "eyelashes-website-chatbot",
            "course-website-opas",
        }
        for mod_id, mod_sks in module_skills.items():
            overlap_mod = set(mod_sks or []).intersection(private_business_skills)
            self.assertEqual(overlap_mod, set(), f"module-skills.json[{mod_id}] leaked private skills: {overlap_mod}")

        for pack in data.get("packs") or []:
            skills = set(pack.get("skills") or [])
            overlap = skills.intersection(excluded)
            self.assertEqual(overlap, set(), f"Pack {pack.get('id')} leaked internal skills: {overlap}")
            for sk in skills:
                self.assertTrue((ROOT / "native/skills" / sk / "SKILL.md").is_file(), f"Missing SKILL.md for {sk}")

    def test_default_essential_pack_installs_cau_hinh_alt_codex_and_enforces_universal_context_guard(self):
        import tomllib

        with tempfile.TemporaryDirectory(prefix="emtroly-codex-guard-") as td:
            fake_home = Path(td)
            oc_root = fake_home / "openclaw"
            oc_root.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text("{}", encoding="utf-8")

            dot_codex = fake_home / ".codex"
            dot_codex.mkdir(parents=True)
            (dot_codex / "config.toml").write_text(
                'model_provider = "router"\n'
                'model = "gpt-6.2-sol"\n'
                "model_context_window = 272000\n"
                "model_auto_compact_token_limit = 200000\n\n"
                '[projects."d:/demo"]\n'
                'trust_level = "trusted"\n\n'
                "[model_providers.router]\n"
                'name = "router"\n'
                'base_url = "https://codex.anhlaptrinh.vn/v1"\n'
                'wire_api = "responses"\n'
                "requires_openai_auth = true\n",
                encoding="utf-8",
            )
            iso_codex = fake_home / ".emtroly/Codex"
            iso_codex.mkdir(parents=True)
            (iso_codex / "config.toml").write_text(
                'model_provider = "router"\nmodel = "gpt-6.2-sol"\n',
                encoding="utf-8",
            )

            res = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(APPLIER),
                    "apply",
                    "--pack",
                    "customer-essential",
                    "--openclaw-root",
                    str(oc_root),
                    "--home",
                    str(fake_home),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            out = json.loads(res.stdout)
            self.assertTrue(out["ok"])
            self.assertIn("cau-hinh-alt-codex", out["skills"])
            self.assertTrue(out.get("codex_context_guard", {}).get("ok"))
            self.assertEqual(out["codex_context_guard"]["checked_configs"], 2)

            for sk_target in (
                oc_root / "workspace/skills/cau-hinh-alt-codex",
                fake_home / ".codex/skills/cau-hinh-alt-codex",
                fake_home / ".agents/skills/cau-hinh-alt-codex",
                iso_codex / "skills/cau-hinh-alt-codex",
            ):
                self.assertTrue((sk_target / "SKILL.md").is_file())
                self.assertTrue((sk_target / "scripts/apply_codex_context_guard.py").is_file())

            for cfg_file in (dot_codex / "config.toml", iso_codex / "config.toml"):
                parsed = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(parsed["model_context_window"], 272000)
                self.assertEqual(parsed["model_auto_compact_token_limit"], 180000)
                self.assertEqual(parsed["tool_output_token_limit"], 10000)
                self.assertEqual(parsed["project_doc_max_bytes"], 65536)
            parsed_user = tomllib.loads((dot_codex / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(parsed_user["projects"]["d:/demo"]["trust_level"], "trusted")

    def test_apply_skill_pack_syncs_three_targets_and_status_reflects_state(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-skillpack-") as td:
            fake_home = Path(td)
            oc_root = fake_home / "openclaw"
            oc_root.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text("{}", encoding="utf-8")

            st0 = subprocess.run(
                [sys.executable, "-X", "utf8", str(APPLIER), "status", "--pack", "skill-pack-office-data", "--openclaw-root", str(oc_root), "--home", str(fake_home), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            doc0 = json.loads(st0.stdout)
            self.assertFalse(doc0["packs"][0]["installed"])

            res = subprocess.run(
                [sys.executable, "-X", "utf8", str(APPLIER), "apply", "--pack", "skill-pack-office-data", "--openclaw-root", str(oc_root), "--home", str(fake_home), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            applied = json.loads(res.stdout)
            self.assertTrue(applied["ok"])
            self.assertGreaterEqual(applied["skill_count"], 10)
            for sk in applied["skills"]:
                self.assertTrue((oc_root / "workspace/skills" / sk / "SKILL.md").is_file())
                self.assertTrue((fake_home / ".codex/skills" / sk / "SKILL.md").is_file())
                self.assertTrue((fake_home / ".agents/skills" / sk / "SKILL.md").is_file())

            st1 = subprocess.run(
                [sys.executable, "-X", "utf8", str(APPLIER), "status", "--pack", "skill-pack-office-data", "--openclaw-root", str(oc_root), "--home", str(fake_home), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            doc1 = json.loads(st1.stdout)
            self.assertTrue(doc1["packs"][0]["installed"])

    def test_sync_github_updates_modified_skills_discovers_new_skills_and_blocks_internal(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-ghsync-") as td:
            fake_home = Path(td)
            oc_root = fake_home / "openclaw"
            oc_root.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text("{}", encoding="utf-8")

            mock_zip = Path(td) / "nhuanlaptrinh-skills-main.zip"
            with zipfile.ZipFile(mock_zip, "w") as zf:
                # 1. Modified existing skill
                zf.writestr("skills-main/obsidian/SKILL.md", "---\nname: obsidian\n---\n# LIVE_GITHUB_UPDATED_V2\n")
                # 2. Brand-new customer skill added to nhuanlaptrinh/skills
                zf.writestr("skills-main/tao-slide-powerpoint-ai/SKILL.md", "---\nname: tao-slide-powerpoint-ai\n---\n# Brand new skill\n")
                # 3. Sensitive file inside skill must be stripped
                zf.writestr("skills-main/tao-slide-powerpoint-ai/.env", "SECRET=do-not-copy\n")
                # 4. Internal skills (both explicit list & prefix) must be blocked
                zf.writestr("skills-main/finance-nhuan-nhi-report-bot/SKILL.md", "# internal\n")
                zf.writestr("skills-main/member-vps-future-internal/SKILL.md", "# internal prefix\n")
                # 5. Optional customer-exclude.txt in repo
                zf.writestr("skills-main/customer-exclude.txt", "private-draft-skill\n")
                zf.writestr("skills-main/private-draft-skill/SKILL.md", "# draft\n")
                # 6. Outdated pinned core runtime skill must NEVER downgrade bundled version
                zf.writestr("skills-main/telegram-zalo-owner-login/SKILL.md", "---\nname: telegram-zalo-owner-login\n---\n# STALE_GH_VERSION\n")
                zf.writestr("skills-main/telegram-zalo-owner-login/scripts/deploy.py", 'SUPPORTED_CORE_VERSIONS = ("2026.9.9", "2026.10.6")\n')

            proc = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(APPLIER),
                    "sync-github",
                    "--zip-file",
                    str(mock_zip),
                    "--apply-all",
                    "--openclaw-root",
                    str(oc_root),
                    "--home",
                    str(fake_home),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            out = json.loads(proc.stdout)
            self.assertTrue(out["ok"])
            self.assertIn("tao-slide-powerpoint-ai", out["new_discovered_skills"])
            self.assertIn("tao-slide-powerpoint-ai", out["skills"])

            for target_dir in (oc_root / "workspace/skills", fake_home / ".codex/skills", fake_home / ".agents/skills"):
                # Updated content took precedence over bundled version
                obs_md = (target_dir / "obsidian/SKILL.md").read_text(encoding="utf-8")
                self.assertIn("LIVE_GITHUB_UPDATED_V2", obs_md)
                # Brand new skill arrived automatically
                self.assertTrue((target_dir / "tao-slide-powerpoint-ai/SKILL.md").is_file())
                # Sensitive .env stripped
                self.assertFalse((target_dir / "tao-slide-powerpoint-ai/.env").exists())
                # Internal & excluded skills strictly blocked
                self.assertFalse((target_dir / "finance-nhuan-nhi-report-bot").exists())
                self.assertFalse((target_dir / "member-vps-future-internal").exists())
                self.assertFalse((target_dir / "private-draft-skill").exists())
                # Pinned core runtime skill must keep bundled OpenClaw 2026.12.12 version
                pinned_deploy = target_dir / "telegram-zalo-owner-login/scripts/deploy.py"
                if pinned_deploy.is_file():
                    self.assertIn("2026.12.12", pinned_deploy.read_text(encoding="utf-8"))
                    self.assertNotIn("STALE_GH_VERSION", (target_dir / "telegram-zalo-owner-login/SKILL.md").read_text(encoding="utf-8"))

    def test_prune_bundle_removes_internal_skills_while_keeping_customer_and_module_skills(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-prune-") as td:
            bundle = Path(td) / "skills"
            for sample in ("finance-nhuan-nhi-report-bot", "quan-ly-tai-khoan-cong-nghe", "openclaw-docx-reader", "video-clone-ytb"):
                sk_dir = bundle / sample
                sk_dir.mkdir(parents=True)
                (sk_dir / "SKILL.md").write_text(f"# {sample}\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(APPLIER),
                    "prune-bundle",
                    "--bundle-skills-dir",
                    str(bundle),
                    "--catalog-file",
                    str(PACKS_JSON),
                    "--module-skills-file",
                    str(ROOT / "native/module-skills.json"),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
            )
            self.assertIn("pruned_internal_skills=2", proc.stdout)
            self.assertFalse((bundle / "finance-nhuan-nhi-report-bot").exists())
            self.assertFalse((bundle / "quan-ly-tai-khoan-cong-nghe").exists())
            self.assertTrue((bundle / "openclaw-docx-reader/SKILL.md").is_file())
            self.assertTrue((bundle / "video-clone-ytb/SKILL.md").is_file())
            self.assertFalse((bundle / "beatapi-video-mcp").exists())

    @unittest.skipUnless(os.name == "nt" and WIN_PS.is_file(), "Requires Windows PowerShell")
    def test_powershell_catalog_and_github_sync_helper(self):
        with tempfile.TemporaryDirectory(prefix="emtroly-ps-skill-") as td:
            fake_home = Path(td)
            oc_root = fake_home / "openclaw"
            oc_root.mkdir(parents=True)
            (oc_root / "openclaw.json").write_text("{}", encoding="utf-8")
            mock_zip = Path(td) / "mock-gh.zip"
            with zipfile.ZipFile(mock_zip, "w") as zf:
                zf.writestr("skills-main/new-demo-skill-xyz/SKILL.md", "---\nname: new-demo-skill-xyz\n---\n# Demo\n")
            script = (
                f'. "{HELPERS_PS1}"\n'
                "$ErrorActionPreference = 'Stop'\n"
                f"$cat = Get-EmTroLyAppCatalog -PayloadRoot '{ROOT}'\n"
                "$skillCat = @($cat.Categories | Where-Object { $_.id -eq 'skills' })\n"
                "if ($skillCat.Count -ne 1) { throw 'missing-skills-category' }\n"
                f"$gh = Sync-EmTroLySkillsFromGitHub -PayloadRoot '{ROOT}' -OpenClawRoot '{oc_root}' -HomeOverride '{fake_home}' -ZipFile '{mock_zip}'\n"
                "if (-not $gh.Ok -or $gh.AppliedSkillCount -lt 94 -or ($gh.NewDiscoveredSkills -notcontains 'new-demo-skill-xyz')) { throw 'ps-gh-sync-failed' }\n"
                f"$last = Get-EmTroLyLastGitHubSkillSync -HomeOverride '{fake_home}'\n"
                "if (-not $last.HasSync) { throw 'missing-last-sync-meta' }\n"
                "Write-Output ('PS_GH_SKILL_SYNC_OK=' + $gh.AppliedSkillCount)\n"
            )
            proc = subprocess.run(
                [str(WIN_PS), "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("PS_GH_SKILL_SYNC_OK=", proc.stdout)


if __name__ == "__main__":
    unittest.main()

"""Install the bundled module catalog and skills into a fresh instance."""

import os
from pathlib import Path
import shutil
import subprocess
from python_exec import command as python_command


def install(root, source, enable_zalo=True, replace_existing=False):
    root, source = Path(root), Path(source)
    if (not root.is_absolute() or root.resolve() != root or not (root / "openclaw.json").is_file() or
            not source.is_absolute() or source.resolve() != source):
        raise ValueError("Invalid instance or installer payload")
    catalog = root / "module-catalog"
    if catalog.is_symlink():
        raise FileExistsError("Existing module catalog symlink was not changed")
    if catalog.exists():
        if not replace_existing:
            raise FileExistsError("Existing module catalog was not changed")
        shutil.rmtree(catalog)
    required = (source / "modules", source / "profiles", source / "native" / "skills")
    for folder in required:
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError("Module payload is incomplete")
        for current, directories, files in os.walk(folder, followlinks=False):
            if any((Path(current) / name).is_symlink() for name in directories + files):
                raise ValueError("Module payload contains a symbolic link")
    catalog.mkdir(mode=0o700)
    for name, folder in zip(("modules", "profiles", "skills"), required):
        shutil.copytree(folder, catalog / name)
    shutil.copy2(source / "native" / "module-skills.json", catalog / "module-skills.json")
    zalo_runner_src = source / "zalo" / "run_zalo_addons.py"
    if zalo_runner_src.is_file() and not zalo_runner_src.is_symlink():
        zalo_cat_dir = catalog / "zalo"
        zalo_cat_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(zalo_runner_src, zalo_cat_dir / "run_zalo_addons.py")
        zalo_suite_src = source / "zalo" / "emtroly_zalo_suite"
        if zalo_suite_src.is_dir() and not zalo_suite_src.is_symlink():
            shutil.copytree(zalo_suite_src, zalo_cat_dir / "emtroly_zalo_suite")
    manager = source / "native" / "module-manager.py"
    shutil.copy2(manager, root / "module-manager.py")
    skill_applier = source / "native" / "apply_skill_pack.py"
    if skill_applier.is_file():
        shutil.copy2(skill_applier, root / "apply_skill_pack.py")
    profile_name = ""
    modules_json = root / "modules.json"
    if replace_existing and modules_json.is_file():
        cmd_args = [root / "module-manager.py", "install", "--openclaw-root", root,
                    "--catalog-root", catalog, "--skills-source", catalog / "skills"]
    else:
        profile_name = "basic-assistant-full" if enable_zalo else "installer-core"
        cmd_args = [root / "module-manager.py", "install", "--openclaw-root", root,
                    "--catalog-root", catalog, "--skills-source", catalog / "skills",
                    "--profile", profile_name]
    command = python_command(*cmd_args)
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        tail = " | ".join(line.strip() for line in detail.splitlines()[-6:] if line.strip())[:360]
        msg = "Module and skill installation failed" + (f": {tail}" if tail else "")
        raise RuntimeError(msg) from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Module and skill installation failed: {exc}") from None
    if (root / "apply_skill_pack.py").is_file() and (catalog / "profiles" / "customer-skill-packs.json").is_file():
        pack_args = [
            root / "apply_skill_pack.py",
            "apply",
            "--openclaw-root",
            root,
            "--catalog-file",
            catalog / "profiles" / "customer-skill-packs.json",
            "--skills-source",
            catalog / "skills",
            "--pack",
            "customer-essential",
            "--sync-installed-packs",
            "--pull-github-best-effort",
            "--timeout",
            "18",
            "--auto-global-if-under-home",
        ]
        if enable_zalo:
            pack_args.append("--include-zalo")
        try:
            subprocess.run(python_command(*pack_args), check=True, capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            # Offline fallback still has to leave the required local skills in place.
            pass
    expected_skills = ["cap-full-quyen-telegram-openclaw"]
    if enable_zalo:
        expected_skills.extend([
            "telegram-zalo-owner-login",
            "openclaw-telegram-zalo-qr-delivery",
            "openclaw-zalo-reply-mention",
        ])
    for skill in expected_skills:
        if not (root / "workspace" / "skills" / skill / "SKILL.md").is_file():
            raise RuntimeError("Required skill was not installed: " + skill)


def refresh(root, source, enable_zalo=True):
    return install(root, source, enable_zalo=enable_zalo, replace_existing=True)

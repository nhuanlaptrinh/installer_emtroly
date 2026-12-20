"""Stage only tracked installer payload files, excluding local runtime data."""

import argparse
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys


def stage(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination)
    if not destination.is_absolute() or destination.resolve() != destination or destination.exists():
        raise ValueError("Destination must be a new, absolute, non-symlink path")
    output = subprocess.check_output(["git", "-C", str(source), "ls-files", "-z", "--",
                                      "native/skills", "native/module-manager.py", "native/module-skills.json",
                                      "native/finalize_permissions.py", "modules", "profiles",
                                      "zalo/configure-zalo.py", "zalo/install-windows-reply-mention.py",
                                      "zalo/run_zalo_addons.py", "zalo/emtroly_zalo_suite"])
    names = [item.decode("utf-8") for item in output.split(b"\0") if item]
    retired_module_prefixes = (
        "modules/video-factory-member/",
        "modules/mc-video/",
        "modules/openmontage-video/",
        "modules/blender-video/",
        "modules/higgsfield-video-mcp/",
    )
    names = [name for name in names if not name.startswith(retired_module_prefixes)]
    for extra in (
        "native/install_unix_cli.py",
        "native/user-gateway.cjs",
        "native/user_gateway_unix.py",
        "native/apply_skill_pack.py",
        "profiles/customer-skill-packs.json",
        "profiles/zalo-addons.json",
        "zalo/run_zalo_addons.py",
        "zalo/emtroly_zalo_suite/patch_zalouser_bridge.py",
        "zalo/emtroly_zalo_suite/plugin/openclaw.plugin.json",
        "zalo/emtroly_zalo_suite/plugin/package.json",
        "zalo/emtroly_zalo_suite/plugin/index.mjs",
        "zalo/emtroly_zalo_suite/plugin/transcribe_zalo_voice.py",
    ):
        if extra not in names and (source / extra).is_file():
            names.append(extra)
    if len(names) < 100:
        raise ValueError("Tracked installer payload is incomplete")
    for name in names:
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid payload path")
        filename = relative.name.lower()
        if (filename in {".env", "auth.json"} or "cookie" in filename or "credential" in filename or
                filename.endswith((".token", ".secret", ".sqlite", ".sqlite3", ".db"))):
            raise ValueError("Sensitive-looking payload file is not allowed")
        src = source.joinpath(*relative.parts)
        if src.resolve() != src or not src.is_file():
            raise ValueError("Missing or symlinked payload file")
    destination.mkdir(parents=True, mode=0o700)
    for name in names:
        src = source.joinpath(*PurePosixPath(name).parts)
        target = destination.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    applier = destination / "native/apply_skill_pack.py"
    catalog = destination / "profiles/customer-skill-packs.json"
    module_skills = destination / "native/module-skills.json"
    bundle_skills = destination / "native/skills"
    if applier.is_file() and catalog.is_file() and bundle_skills.is_dir():
        cmd = [
            sys.executable,
            "-X",
            "utf8",
            str(applier),
            "prune-bundle",
            "--bundle-skills-dir",
            str(bundle_skills),
            "--catalog-file",
            str(catalog),
        ]
        if module_skills.is_file():
            cmd.extend(["--module-skills-file", str(module_skills)])
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return sum(1 for item in destination.rglob("*") if item.is_file())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print("staged_files=" + str(stage(args.source, args.destination)))

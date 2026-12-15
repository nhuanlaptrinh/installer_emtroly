#!/usr/bin/env python3
"""Install, update, or launch OpenMontageInc Video for EmTroLy."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile


EXCLUDED_TOP_DIRS = {
    ".git",
    ".github",
    ".venv",
    ".studio_config",
    "__pycache__",
    "node_modules",
    "projects",
}
PRESERVED_ROOT_FILES = {
    ".env",
    ".env.local",
    "openmontage-video.runtime.json",
}
GITHUB_REPO_SLUG = "OpenMontageInc/OpenMontage"
GITHUB_RELEASES_URL = f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/releases?per_page=20"
GITHUB_COMMIT_URL_TMPL = f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/commits/{{branch}}"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def _prepend_emtroly_toolchain_path() -> None:
    extra_dirs: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
        if dep_base.is_dir():
            for d in sorted(dep_base.iterdir(), reverse=True):
                if not d.is_dir():
                    continue
                if d.name.startswith(("node-v", "python")):
                    extra_dirs.append(d)
                elif d.name.startswith("ffmpeg-") and (d / "bin").is_dir():
                    extra_dirs.append(d / "bin")
        wg_links = Path(local_app) / "Microsoft" / "WinGet" / "Links"
        if wg_links.is_dir():
            extra_dirs.append(wg_links)
        wg_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if wg_pkgs.is_dir():
            for ff_bin in sorted(wg_pkgs.glob("Gyan.FFmpeg*/*/bin"), reverse=True):
                if ff_bin.is_dir():
                    extra_dirs.append(ff_bin)
        for win_sys in (Path(r"C:\Program Files\nodejs"), Path(r"C:\ffmpeg\bin")):
            if win_sys.is_dir():
                extra_dirs.append(win_sys)
    else:
        unix_dep = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_dep.is_dir():
            for d in sorted(unix_dep.iterdir(), reverse=True):
                if not d.is_dir():
                    continue
                extra_dirs.append(d / "bin" if (d / "bin").is_dir() else d)
        for sys_dir in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
            if sys_dir.is_dir():
                extra_dirs.append(sys_dir)

    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    normal = [p for p in cur_parts if "windowsapps" not in p.lower()]
    winapps = [p for p in cur_parts if "windowsapps" in p.lower()]
    merged: list[str] = []
    seen: set[str] = set()
    for item in [str(p) for p in extra_dirs] + normal + winapps:
        key = item.lower() if os.name == "nt" else item
        if item and key not in seen:
            seen.add(key)
            merged.append(item)
    os.environ["PATH"] = os.pathsep.join(merged)


def app_root() -> Path:
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        return Path(local_app) / "EmTroLy" / "Apps" / "openmontage-video"
    return Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / "openmontage-video"


def module_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _win_fs_path(path: Path) -> str:
    resolved = str(path.resolve())
    if os.name != "nt" or resolved.startswith("\\\\?\\"):
        return resolved
    if resolved.startswith("\\\\"):
        return "\\\\?\\UNC\\" + resolved[2:]
    return "\\\\?\\" + resolved


def read_lock() -> dict:
    path = module_root() / "openmontage-video.lock.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        data.get("product") != "openmontage-video"
        or not data.get("archive_url")
        or not re.fullmatch(r"[a-f0-9]{64}", str(data.get("archive_sha256") or ""))
    ):
        raise RuntimeError(f"Manifest OpenMontageInc Video không hợp lệ: {path}")
    return data


def _http_json(url: str) -> object:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "EmTroLy-OpenMontageVideo/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_latest_upstream(lock: dict) -> dict:
    """Resolve the newest release or main-branch commit from OpenMontageInc/OpenMontage."""
    try:
        releases = _http_json(GITHUB_RELEASES_URL)
    except Exception:
        releases = []
    if isinstance(releases, list):
        for rel in releases:
            if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
                continue
            tag = str(rel.get("tag_name") or "").strip()
            zipball = str(rel.get("zipball_url") or "").strip()
            if tag and zipball.startswith(f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/zipball/"):
                target_sha = str(rel.get("target_commitish") or "").strip().lower()
                return {
                    **lock,
                    "version": tag.lstrip("vV") or lock.get("version", "0.1.0"),
                    "source_tag": tag,
                    "source_ref": target_sha if re.fullmatch(r"[a-f0-9]{40}", target_sha) else tag,
                    "archive_url": zipball,
                    "archive_sha256": "",
                }

    branch = str(lock.get("source_branch") or "main").strip() or "main"
    try:
        commit_data = _http_json(GITHUB_COMMIT_URL_TMPL.format(branch=branch))
    except Exception:
        return dict(lock)
    if not isinstance(commit_data, dict):
        raise RuntimeError("Không đọc được thông tin commit mới nhất từ GitHub OpenMontage.")
    sha = str(commit_data.get("sha") or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise RuntimeError("Commit SHA từ GitHub OpenMontage không hợp lệ.")
    return {
        **lock,
        "source_ref": sha,
        "archive_url": f"https://github.com/{GITHUB_REPO_SLUG}/archive/{sha}.zip",
        "archive_sha256": lock["archive_sha256"] if sha == lock.get("source_ref") else "",
    }


def run(command: list[str], cwd: Path | None = None, timeout: int = 1200) -> None:
    print("$ " + " ".join(command), flush=True)
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Lệnh cài OpenMontageInc Video thất bại ({result.returncode}): {detail[-1500:]}")
    if result.stdout.strip():
        print(result.stdout.strip()[-1200:], flush=True)


def _should_skip_rel_parts(parts: tuple[str, ...]) -> bool:
    if not parts:
        return True
    if parts[0] in EXCLUDED_TOP_DIRS:
        return True
    if len(parts) == 1 and parts[0] in PRESERVED_ROOT_FILES:
        return True
    if any(part in {"__pycache__", "node_modules"} for part in parts):
        return True
    return False


def extract_zip_to_target(archive_path: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    target_resolved = target.resolve()
    with zipfile.ZipFile(archive_path) as bundle:
        infos = bundle.infolist()
        if not infos:
            raise RuntimeError("Gói nén OpenMontage rỗng.")
        first_parts = PurePosixPath(infos[0].filename).parts
        strip_prefix = first_parts[0] if len(first_parts) >= 1 else ""
        found_marker = False

        for item in infos:
            rel_posix = PurePosixPath(item.filename)
            parts = rel_posix.parts
            if not parts:
                continue
            if strip_prefix and parts[0] == strip_prefix:
                parts = parts[1:]
            if not parts:
                continue
            if any(p in ("..", ".") or ":" in p for p in parts):
                raise RuntimeError("Archive OpenMontage chứa đường dẫn không an toàn.")
            if parts == ("render_demo.py",):
                found_marker = True
            if _should_skip_rel_parts(parts):
                continue

            dest = target_resolved.joinpath(*parts)
            if not dest.resolve().is_relative_to(target_resolved):
                raise RuntimeError("Archive OpenMontage vượt ngoài thư mục đích.")

            if item.is_dir() or item.filename.endswith("/"):
                os.makedirs(_win_fs_path(dest), exist_ok=True)
                continue

            os.makedirs(_win_fs_path(dest.parent), exist_ok=True)
            vta_zip = _load_video_telegram_access()
            if vta_zip is not None:
                vta_zip.unlink_reparse_or_clear_readonly(dest)
            with bundle.open(item, "r") as src_fp, open(_win_fs_path(dest), "wb") as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp)

        if not found_marker and not (target_resolved / "render_demo.py").is_file():
            raise RuntimeError("Không tìm thấy render_demo.py trong gói nguồn OpenMontage.")


def copy_directory_to_target(source_dir: Path, target: Path) -> None:
    if not (source_dir / "render_demo.py").is_file():
        raise RuntimeError("OPENMONTAGE_SOURCE_DIR phải trỏ tới thư mục gốc hoặc file .zip của OpenMontage.")
    target.mkdir(parents=True, exist_ok=True)
    source_resolved = source_dir.resolve()
    target_resolved = target.resolve()
    for src_root, dir_names, file_names in os.walk(_win_fs_path(source_resolved)):
        clean_root = src_root[4:] if src_root.startswith("\\\\?\\") and not src_root.startswith("\\\\?\\UNC\\") else src_root
        rel_root = Path(clean_root).resolve().relative_to(source_resolved)
        rel_parts = rel_root.parts

        dir_names[:] = [
            d for d in dir_names
            if not _should_skip_rel_parts(rel_parts + (d,))
        ]
        for fname in file_names:
            parts = rel_parts + (fname,)
            if _should_skip_rel_parts(parts):
                continue
            src_file = Path(clean_root) / fname
            dst_file = target_resolved.joinpath(*parts)
            os.makedirs(_win_fs_path(dst_file.parent), exist_ok=True)
            vta_cp = _load_video_telegram_access()
            if vta_cp is not None:
                vta_cp.unlink_reparse_or_clear_readonly(dst_file)
            shutil.copy2(_win_fs_path(src_file), _win_fs_path(dst_file))


def stage_source_into_target(lock: dict, target: Path, allow_local_override: bool = True) -> None:
    raw_override = os.environ.get("OPENMONTAGE_SOURCE_DIR", "").strip() if allow_local_override else ""
    if raw_override:
        override_path = Path(raw_override).expanduser().resolve()
        if override_path.is_file() and override_path.suffix.lower() == ".zip":
            print(f"Đang giải nén OpenMontageInc Video từ gói cục bộ {override_path}...", flush=True)
            extract_zip_to_target(override_path, target)
            return
        if override_path.is_dir():
            print(f"Đang sao chép OpenMontageInc Video từ thư mục cục bộ {override_path}...", flush=True)
            copy_directory_to_target(override_path, target)
            return
        raise RuntimeError(f"OPENMONTAGE_SOURCE_DIR không tồn tại: {override_path}")

    with tempfile.TemporaryDirectory(prefix="openmontage-dl-") as temp_dir:
        archive = Path(temp_dir) / "openmontage.zip"
        print(f"Đang tải OpenMontageInc Video ({lock.get('version', '0.1.0')}) từ GitHub...", flush=True)
        request = urllib.request.Request(
            lock["archive_url"],
            headers={"User-Agent": "EmTroLy-OpenMontageVideo/1.0"},
        )
        with urllib.request.urlopen(request, timeout=300) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        expected = str(lock.get("archive_sha256") or "").strip().lower()
        actual = hashlib.sha256(archive.read_bytes()).hexdigest().lower()
        if expected and actual != expected:
            raise RuntimeError(f"Checksum OpenMontageInc Video không khớp: {actual} != {expected}")
        extract_zip_to_target(archive, target)


def find_compatible_python() -> str:
    _prepend_emtroly_toolchain_path()
    direct_paths: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
        direct_paths.extend([
            dep_base / "python312" / "python.exe",
            dep_base / "python313" / "python.exe",
            Path(local_app) / "Programs" / "Python" / "Python312" / "python.exe",
            Path(local_app) / "Programs" / "Python" / "Python313" / "python.exe",
        ])
    else:
        unix_dep = Path.home() / ".local" / "share" / "installer_emtroly" / "dependencies"
        if unix_dep.is_dir():
            for d in sorted(unix_dep.glob("python*"), reverse=True):
                direct_paths.extend([d / "bin" / "python3.12", d / "bin" / "python3"])

    for cand in direct_paths:
        if cand.is_file() and "windowsapps" not in str(cand).lower():
            try:
                res = subprocess.run([str(cand), "-c", "import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"], capture_output=True, timeout=15)
                if res.returncode == 0:
                    return str(cand)
            except (OSError, subprocess.SubprocessError):
                continue

    candidates: list[list[str]] = []
    if os.name == "nt":
        candidates.extend([
            ["py", "-3.12", "-c", "import sys; print(sys.executable)"],
            ["py", "-3", "-c", "import sys; assert sys.version_info >= (3, 10); print(sys.executable)"],
        ])
    candidates.extend([
        ["python3.12", "-c", "import sys; print(sys.executable)"],
        ["python3", "-c", "import sys; assert sys.version_info >= (3, 10); print(sys.executable)"],
    ])
    for command in candidates:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        path = result.stdout.strip()
        if result.returncode == 0 and path and "windowsapps" not in path.lower() and Path(path).is_file():
            return path
    if not getattr(sys, "frozen", False) and sys.version_info >= (3, 10) and Path(sys.executable).is_file():
        if "windowsapps" not in sys.executable.lower():
            return str(Path(sys.executable))
    raise RuntimeError("OpenMontageInc Video cần Python 3.10 trở lên.")


def venv_python_path(target: Path) -> Path:
    return target / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _ensure_host_media_prereqs() -> None:
    """Ensure FFmpeg and Windows VC++ Runtime exist on a fresh PC for Remotion, Piper ONNX & Whisper."""
    _prepend_emtroly_toolchain_path()
    if os.name == "nt":
        sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        vc_dlls = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
        if not all((sys_root / d).is_file() for d in vc_dlls) and shutil.which("winget"):
            print("Đang kiểm tra & cài bổ sung Microsoft VC++ Redistributable x64...", flush=True)
            subprocess.run(
                [
                    "winget", "install", "-e", "--id", "Microsoft.VCRedist.2015+.x64",
                    "--accept-package-agreements", "--accept-source-agreements", "--silent",
                ],
                capture_output=True,
                timeout=300,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        if not all((sys_root / d).is_file() for d in vc_dlls) and os.environ.get("OPENMONTAGE_SKIP_VC_DOWNLOAD") != "1":
            ps_exe = sys_root / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if ps_exe.is_file():
                try:
                    with tempfile.TemporaryDirectory(prefix="om-vcredist-") as vctd:
                        vc_exe = Path(vctd) / "vc_redist.x64.exe"
                        req = urllib.request.Request(
                            "https://aka.ms/vs/17/release/vc_redist.x64.exe",
                            headers={"User-Agent": "EmTroLy-OpenMontageVideo/1.0"},
                        )
                        with urllib.request.urlopen(req, timeout=120) as resp, vc_exe.open("wb") as out:
                            shutil.copyfileobj(resp, out)
                        sig_res = subprocess.run(
                            [
                                str(ps_exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                                "$s = Get-AuthenticodeSignature -LiteralPath $args[0]; "
                                "if ($s.SignerCertificate -and $s.SignerCertificate.Subject -match 'Microsoft Corporation') { exit 0 } else { exit 1 }",
                                str(vc_exe),
                            ],
                            capture_output=True,
                            timeout=30,
                            stdin=subprocess.DEVNULL,
                            check=False,
                        )
                        if sig_res.returncode == 0:
                            subprocess.run(
                                [str(vc_exe), "/install", "/quiet", "/norestart"],
                                capture_output=True,
                                timeout=300,
                                stdin=subprocess.DEVNULL,
                                check=False,
                            )
                except Exception as exc:
                    print(f"[Lưu ý] Tự tải VC++ Redistributable không hoàn tất ({exc}).", flush=True)
            if not all((sys_root / d).is_file() for d in vc_dlls):
                print(
                    "[Cảnh báo] Máy chưa có đủ Microsoft Visual C++ Redistributable x64 (vcruntime140_1.dll). "
                    "Hãy cài tại https://aka.ms/vs/17/release/vc_redist.x64.exe để giọng đọc Piper ONNX hoạt động ổn định.",
                    flush=True,
                )
        if not shutil.which("ffmpeg") and shutil.which("winget"):
            print("Đang cài đặt FFmpeg chuẩn Studio qua winget...", flush=True)
            subprocess.run(
                [
                    "winget", "install", "-e", "--id", "Gyan.FFmpeg",
                    "--accept-package-agreements", "--accept-source-agreements",
                ],
                capture_output=True,
                timeout=300,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            _prepend_emtroly_toolchain_path()


def _composer_dependencies_ready(target: Path) -> bool:
    composer_dir = target / "remotion-composer"
    if not composer_dir.is_dir():
        return True
    remotion_cli = composer_dir / "node_modules" / "@remotion" / "cli"
    if not remotion_cli.exists():
        return False
    pkg_json = composer_dir / "package.json"
    pkg_hash_marker = composer_dir / "node_modules" / ".emtroly-pkg.sha256"
    prev_pkg_hash = pkg_hash_marker.read_text(encoding="utf-8", errors="ignore").strip() if pkg_hash_marker.is_file() else ""
    if not prev_pkg_hash:
        return False
    if pkg_json.is_file():
        pkg_hash = hashlib.sha256(pkg_json.read_bytes()).hexdigest()
        if pkg_hash != prev_pkg_hash:
            return False
    return True


def install_dependencies(target: Path) -> None:
    _prepend_emtroly_toolchain_path()
    if os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() == "1":
        print("Bỏ qua cài dependency vì OPENMONTAGE_SKIP_DEPENDENCIES=1.", flush=True)
        return
    _ensure_host_media_prereqs()

    py_bin = venv_python_path(target)
    if not py_bin.is_file():
        base_python = find_compatible_python()
        run([base_python, "-m", "venv", str(target / ".venv")], cwd=target, timeout=180)
        if not py_bin.is_file():
            raise RuntimeError(f"Không tạo được môi trường Python tại {py_bin}")

    run([str(py_bin), "-m", "pip", "install", "--upgrade", "pip>=26.2.2"], cwd=target, timeout=300)
    requirements = target / "requirements.txt"
    if requirements.is_file():
        run([str(py_bin), "-m", "pip", "install", "-r", str(requirements)], cwd=target, timeout=900)

    for extra_pkg in ("piper-tts", "edge-tts", "python-multipart", "faster-whisper"):
        try:
            run([str(py_bin), "-m", "pip", "install", extra_pkg], cwd=target, timeout=600)
        except Exception as exc:
            print(f"[Tùy chọn] Bỏ qua gói mở rộng {extra_pkg} ({exc}).", flush=True)

    composer_dir = target / "remotion-composer"
    remotion_cli = composer_dir / "node_modules" / "@remotion" / "cli"
    pkg_json = composer_dir / "package.json"
    pkg_hash_marker = composer_dir / "node_modules" / ".emtroly-pkg.sha256"
    pkg_hash = hashlib.sha256(pkg_json.read_bytes()).hexdigest() if pkg_json.is_file() else ""
    # Reinstall when the dependency tree is missing or the package hash marker
    # was not written yet. Without the marker check a partially copied
    # composer directory could be treated as ready on a new machine.
    need_npm_install = composer_dir.is_dir() and not _composer_dependencies_ready(target)
    npm_cmd = shutil.which("npm.cmd" if os.name == "nt" else "npm") or shutil.which("npm")
    npx_cmd = shutil.which("npx.cmd" if os.name == "nt" else "npx") or shutil.which("npx")
    if need_npm_install:
        if not npm_cmd:
            raise RuntimeError("Cần cài Node.js (npm) để kết xuất video Remotion trong OpenMontageInc Video.")
        run([npm_cmd, "install", "--no-audit", "--no-fund"], cwd=composer_dir, timeout=900)
    if composer_dir.is_dir() and remotion_cli.exists() and pkg_hash:
        try:
            pkg_hash_marker.write_text(pkg_hash + "\n", encoding="utf-8")
        except OSError:
            pass
    if composer_dir.is_dir() and remotion_cli.exists() and npx_cmd and os.environ.get("OPENMONTAGE_SKIP_BROWSER_ENSURE") != "1":
        try:
            print("Đang chuẩn bị trình duyệt kết xuất Headless cho Remotion Studio...", flush=True)
            run([npx_cmd, "remotion", "browser", "ensure"], cwd=composer_dir, timeout=600)
        except Exception as exc:
            print(f"[Lưu ý] Chưa tải trước được trình duyệt Remotion ({exc}); sẽ tự tải khi xuất video.", flush=True)

    studio_audio = target / "studio" / "audio_studio.py"
    if studio_audio.is_file() and os.environ.get("OPENMONTAGE_SKIP_MODEL_PREWARM") != "1":
        try:
            print("Đang tải & kiểm tra model giọng chuẩn Studio (Piper Quang Huy)...", flush=True)
            run(
                [
                    str(py_bin), "-X", "utf8", "-c",
                    "import pathlib, sys; sys.path.insert(0, sys.argv[1]); "
                    "import audio_studio; print(audio_studio.ensure_piper_quang_huy(pathlib.Path(sys.argv[2])))",
                    str(target / "studio"),
                    str(target),
                ],
                cwd=target,
                timeout=300,
            )
        except Exception as exc:
            print(f"[Lưu ý] Sẽ tải model giọng Piper Quang Huy ở lần xuất đầu tiên ({exc}).", flush=True)


def sync_emtroly_addons(target: Path) -> None:
    """Copy EmTroLy's Telegram studio renderer and OpenClaw plugin into the runtime directory."""
    mod_dir = module_root()
    for folder_name in ("studio", "openclaw-plugin"):
        src_folder = mod_dir / folder_name
        if not src_folder.is_dir():
            continue
        dst_folder = target / folder_name
        for src_file in src_folder.rglob("*"):
            if not src_file.is_file() or "__pycache__" in src_file.parts or src_file.suffix == ".pyc":
                continue
            rel = src_file.relative_to(src_folder)
            dst_file = dst_folder / rel
            vta_add = _load_video_telegram_access()
            if vta_add is not None and vta_add.copy_file_resilient(src_file, dst_file):
                continue
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)


def _resolve_telegram_account(config: dict, existing: str | None) -> str:
    telegram = config.get("channels", {}).get("telegram", {})
    accounts = telegram.get("accounts", {})
    if not accounts:
        return telegram.get("defaultAccount") or ("default" if telegram else existing or "emtroly")
    enabled = [name for name, acc in accounts.items() if isinstance(acc, dict) and acc.get("enabled") is not False]
    for cand in (existing, telegram.get("defaultAccount"), "emtroly", "default"):
        if cand in enabled:
            return cand
    return enabled[0] if len(enabled) == 1 else (existing or "emtroly")


def _load_video_telegram_access():
    import importlib.util

    mod_name = "_emtroly_video_telegram_access"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    cand = module_root().parent / "video_telegram_access.py"
    if cand.is_file():
        spec = importlib.util.spec_from_file_location(mod_name, str(cand))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
            return mod
    return None


def register_openclaw_plugin(target: Path, tg_opts: dict | None = None) -> dict | None:
    """Register openmontage-video Telegram plugin (and optional dedicated bot/owner/group) in openclaw.json."""
    plugin_dir = (target / "openclaw-plugin").resolve()
    if not (plugin_dir / "openclaw.plugin.json").is_file():
        return None

    candidates: list[Path] = []
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())
    else:
        raw_home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
        home = Path(raw_home) if raw_home else Path.home()
        ordered_roots = [
            home / "openclaw" / "openclaw.json",
            home / ".openclaw-member-emtroly" / "openclaw.json",
            home / ".openclaw" / "openclaw.json",
            *sorted(home.glob(".openclaw-member-*/openclaw.json")),
        ]
        for cand in ordered_roots:
            if cand.is_file():
                candidates.append(cand)
                # Only bind a dedicated separate_bot token to the primary OpenClaw instance to prevent HTTP 409 duplicate polling
                if str((tg_opts or {}).get("mode") or "").strip().lower() == "separate_bot" or str((tg_opts or {}).get("bot_token") or "").strip():
                    break

    vta = _load_video_telegram_access()
    opts = tg_opts or {"explicit": False}
    last_res: dict | None = None
    seen: set[Path] = set()
    for cfg_path in candidates:
        if not cfg_path.is_file():
            continue
        resolved_cfg = cfg_path.resolve()
        if resolved_cfg in seen:
            continue
        seen.add(resolved_cfg)

        if vta is not None:
            res = vta.apply_video_app_telegram_config(
                state_dir=resolved_cfg.parent,
                app_id="openmontage-video",
                requested_mode=str(opts.get("mode") or ""),
                bot_token=str(opts.get("bot_token") or ""),
                owner_ids=opts.get("owner_ids"),
                group_ids=opts.get("group_ids"),
                api_key=str(opts.get("api_key") or ""),
                plugin_dir=plugin_dir,
                plugin_extra_config={"openmontageDir": target.resolve().as_posix()},
                prepend_plugin_path=True,
                preserve_saved_when_unspecified=not bool(opts.get("explicit")),
            )
            last_res = res
            if res.get("mode") == "separate_bot":
                om_skill_src = module_root() / "skills" / "openmontage-video" / "SKILL.md"
                if om_skill_src.is_file():
                    ded_om_skill = (
                        resolved_cfg.parent
                        / str(res.get("workspace_subdir") or "workspace-openmontage")
                        / "skills"
                        / "openmontage-video"
                        / "SKILL.md"
                    )
                    vta.copy_file_resilient(om_skill_src, ded_om_skill)
            skipped_notice = vta.format_skipped_skills_notice(res.get("skipped_workspace_skills") or [])
            if skipped_notice:
                print(skipped_notice, flush=True)
            print(
                f"Đã đăng ký plugin Telegram openmontage-video (account={res['account_id']}, mode={res['mode']}) trong {resolved_cfg} (backup: {res['backup_path'].name})",
                flush=True,
            )
            if res.get("active_bot_token") and os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() != "1":
                vta.sync_telegram_menu_for_token(res["active_bot_token"])
            _restart_openclaw_gateway_soft(resolved_cfg.parent)
            continue

        original = json.loads(resolved_cfg.read_text(encoding="utf-8-sig"))
        if not isinstance(original, dict):
            continue
        config = json.loads(json.dumps(original))
        plugins = config.setdefault("plugins", {})
        load = plugins.setdefault("load", {})
        raw_paths = [str(p) for p in (load.get("paths") or []) if str(p).strip()]
        plugin_posix = plugin_dir.as_posix()
        raw_paths = [plugin_posix] + [p for p in raw_paths if p != plugin_posix]
        load["paths"] = raw_paths

        allowed = plugins.get("allow")
        if isinstance(allowed, list) and allowed and "openmontage-video" not in allowed:
            allowed.append("openmontage-video")

        entries = plugins.setdefault("entries", {})
        entry = entries.setdefault("openmontage-video", {})
        entry["enabled"] = True
        hooks = entry.setdefault("hooks", {})
        hooks.pop("allowPromptInjection", None)
        hooks["allowPromptModification"] = False
        p_cfg = entry.setdefault("config", {})
        p_cfg["accountId"] = _resolve_telegram_account(config, p_cfg.get("accountId"))
        p_cfg["openmontageDir"] = target.resolve().as_posix()

        if config != original:
            stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = resolved_cfg.with_name(f"{resolved_cfg.name}.bak-openmontage-video-{stamp}")
            shutil.copy2(resolved_cfg, backup)
            tmp = resolved_cfg.with_name(f".{resolved_cfg.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, resolved_cfg)
            print(f"Đã đăng ký plugin Telegram openmontage-video trong {resolved_cfg} (backup: {backup.name})", flush=True)
            _restart_openclaw_gateway_soft(resolved_cfg.parent)
    return last_res


def _sync_telegram_app_shortcuts(oc_root: Path) -> None:
    if os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() == "1":
        return
    tok_file = oc_root / "telegram.token"
    if not tok_file.is_file():
        return
    try:
        tok = tok_file.read_text(encoding="utf-8", errors="ignore").strip()
        if not re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", tok):
            return
        get_req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/getMyCommands",
            headers={"User-Agent": "EmTroLy-OpenMontageVideo/1.0"},
        )
        with urllib.request.urlopen(get_req, timeout=12) as resp:
            cur = (json.loads(resp.read().decode("utf-8")) or {}).get("result") or []
        desired = [
            {"command": "mcvideo", "description": "Video Người Dẫn AI (MC ảo / hậu kỳ clip)"},
            {"command": "vdmc", "description": "Viết tắt nhanh Video Người Dẫn AI"},
            {"command": "videodohoa", "description": "Video Đồ Họa Studio (Motion / ghép clip)"},
            {"command": "vdh", "description": "Viết tắt nhanh Video Đồ Họa Studio"},
            {"command": "videongan", "description": "Video Ngắn AI (Reels / TikTok nhân vật AI)"},
            {"command": "vdn", "description": "Viết tắt nhanh Video Ngắn AI"},
            {"command": "dangbai", "description": "Đăng Bài Đa Kênh (Sheet -> FB/YT/TikTok)"},
            {"command": "ungdung", "description": "Bảng tên viết tắt tất cả ứng dụng"},
            {"command": "zaloqr", "description": "Tạo mã QR đăng nhập Zalo"},
            {"command": "zalostatus", "description": "Kiểm tra trạng thái Zalo"},
        ]
        seen = {c["command"] for c in desired}
        for item in cur:
            if isinstance(item, dict) and item.get("command") and item["command"] not in seen and len(desired) < 100:
                desired.append({"command": str(item["command"]), "description": str(item.get("description") or "")})
                seen.add(str(item["command"]))
        body = json.dumps({"commands": desired}, ensure_ascii=False).encode("utf-8")
        set_req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/setMyCommands",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "EmTroLy-OpenMontageVideo/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(set_req, timeout=12):
            pass
    except Exception:
        pass


def _restart_openclaw_gateway_soft(oc_root: Path) -> None:
    _sync_telegram_app_shortcuts(oc_root)
    if os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() == "1":
        return
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if os.name == "nt":
            inst_ps1 = oc_root / "openclaw-instance.ps1"
            ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            if inst_ps1.is_file() and ps_exe.is_file():
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | no_win
                subprocess.Popen(
                    [str(ps_exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(inst_ps1), "gateway", "restart"],
                    cwd=str(oc_root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
                )
                return
        oc_bin = shutil.which("openclaw") or str(Path.home() / ".local/bin/openclaw")
        if oc_bin and Path(oc_bin).is_file():
            env = dict(os.environ, OPENCLAW_STATE_DIR=str(oc_root), OPENCLAW_CONFIG_PATH=str(oc_root / "openclaw.json"))
            subprocess.run([oc_bin, "gateway", "restart"], cwd=str(oc_root), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=90, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def sync_openclaw_skill() -> None:
    skill_src = module_root() / "skills" / "openmontage-video" / "SKILL.md"
    if not skill_src.is_file():
        return
    candidates: list[Path] = []
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    if configured:
        cfg = Path(configured).expanduser()
        if cfg.is_file():
            candidates.append(cfg.parent)
    else:
        raw_home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME", "").strip()
        home = Path(raw_home) if raw_home else Path.home()
        for root in [home / "openclaw", home / ".openclaw", *sorted(home.glob(".openclaw-member-*"))]:
            if (root / "openclaw.json").is_file() or (root / "workspace").is_dir():
                candidates.append(root)

    vta = _load_video_telegram_access()
    seen: set[Path] = set()
    for inst_root in candidates:
        try:
            resolved = inst_root.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        dest = resolved / "workspace" / "skills" / "openmontage-video" / "SKILL.md"
        copied_ok = False
        if vta is not None:
            copied_ok = vta.copy_file_resilient(skill_src, dest)
        else:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(skill_src, dest)
                copied_ok = True
            except OSError:
                copied_ok = False
        if not copied_ok:
            print(f"[Lưu ý] Bỏ qua ghi đè {dest} do thư mục cũ bị khóa quyền đọc/ghi.", flush=True)
            continue
        agents_md = resolved / "workspace" / "AGENTS.md"
        approval_block = (
            "\n<!-- emtroly-video-script-approval:start -->\n"
            "## Quy tắc vận hành ứng dụng bằng AI Ngữ Cảnh (Duyệt đúng 1 lần — Không bắt từ khóa cứng)\n"
            "- **Áp dụng AI hiểu ngữ cảnh tự nhiên cho TẤT CẢ ứng dụng trong Em Trợ Lý** (Video Ngắn AI, Video Người Dẫn AI, Video Đồ Họa Studio, Đăng Bài Đa Kênh, Kết Nối Zalo Cá Nhân, Tạo Ảnh AI, Giọng Đọc TTS, Tài Liệu DOCX/PDF):\n"
            "  1. Tự hiểu mọi cách diễn đạt tự nhiên tiếng Việt, viết tắt (`a`, `e`, `ko`, `dc`, `triển`, `chốt`, `quất luôn`...), tin nhắn gửi rời nhiều câu (gửi ảnh/tệp trước, gõ yêu cầu sau) và Reply trích dẫn.\n"
            "  2. Lượt 1 khi tạo video mới chỉ lên kịch bản nháp (`--draft-only` / `--draft` / `--plan-only`) gửi duyệt đúng 1 lần trước.\n"
            "  3. Lượt 2 khi người dùng chốt tự nhiên (*“A duyệt nhé”*, *“Ổn đó làm thôi”*), truyền `--approved` chạy trọn gói đến khi giao xong MP4. Nếu người dùng **vừa dặn chỉnh sửa nhẹ vừa bảo làm luôn trong 1 câu** (*“Sửa câu 2 ngắn lại rồi xuất luôn nhé”*), tự cập nhật bản nháp và chạy thẳng ra kết quả luôn, không hỏi duyệt lần 2.\n"
            "  4. Đọc `unified-app-context.json` trong thư mục state OpenClaw để kế thừa chủ đề & tệp đính kèm khi người dùng hỏi ngắn (*“Xong chưa?”*) hoặc đổi giữa các ứng dụng.\n"
            "  5. **Ưu tiên số 1 Video tự quay trong Telegram (Giữ nguyên 100% độ sáng tự nhiên)**: Nếu người dùng gửi kèm hoặc vừa gửi video tự quay vào Telegram (`unified-app-context.json` / `--find-recent-videos`), BẮT BUỘC ưu tiên sử dụng video tự quay đó (`source_videos` / `--source-videos` / `--clips`), **giữ nguyên độ sáng tự nhiên của video thật như bình thường (tuyệt đối KHÔNG làm tối màu video tự quay)**, lọc ồn `-16 LUFS`, nhạc nền auto-ducking, thẻ đồ họa kính mờ & phụ đề Karaoke thật đẹp và chuyên nghiệp.\n"
            "  6. Tuyệt đối không trả về `NO_REPLY` trống không trừ khi đã gửi thành công phản hồi/tệp qua công cụ `message` (có `messageId`).\n"
            "  7. **Mặc định dùng `cau-hinh-alt-codex` khi cài đặt/cấu hình Codex Extension & chống tràn context**: Mọi thao tác cài đặt, đổi model, tạo isolated `CODEX_HOME` hoặc xử lý lỗi tràn ngữ cảnh Codex (`[400] input_too_large` / `context_length_exceeded`) bắt buộc đọc `skills/cau-hinh-alt-codex/SKILL.md` và chạy `scripts/apply_codex_context_guard.py --preset universal` (khóa `272000 / 180000 / 10000 / 65536` ở đầu `config.toml`).\n"
            "  8. **Tạo ảnh AI bằng Codex**: Luôn dùng công cụ `image_generate` với model `openai/cx/gpt-image-2` qua `https://codex.anhlaptrinh.vn/v1` và credential `customer`. Không yêu cầu OpenAI OAuth/đăng nhập Settings → Models → OpenAI; khi lỗi xác thực, kiểm tra mapping endpoint/credential Codex và báo lỗi cụ thể.\n"
            "  9. **Bảng Tên Viết Tắt Ứng Dụng (gõ thẳng đầu câu hoặc thêm `/` đều hiểu ngay)**: `mcvideo`/`vdmc`/`nguoidan` → Video Người Dẫn AI (`skills/mc-video/SKILL.md`); `videodohoa`/`vdh`/`dohoa`/`omvideo` → Video Đồ Họa Studio (`skills/openmontage-video/SKILL.md`); `videongan`/`vdn`/`vnai`/`xuongvideo` → Video Ngắn AI (`skills/tao-video-reel/SKILL.md`); `blendervideo`/`vdblender`/`blender` → Blender Video (`skills/blender-video/SKILL.md`); `dangbai`/`dbdk` → Đăng Bài Đa Kênh (`skills/core-social-publishing/SKILL.md`); `zaloqr`/`zalostatus` → Kết Nối Zalo; `fanpage`/`cskh` → Fanpage & CSKH; `tudong`/`lichchay` → Lịch tự động; `codex`/`codeai` → Codex CLI & Chống Tràn Context (`skills/cau-hinh-alt-codex/SKILL.md`); `updateskills`/`khoskill` → Cập nhật Skill GitHub; `taoanh`/`anhai` → Tạo Ảnh AI (`openai/cx/gpt-image-2`); `giongdoc`/`tts` → Giọng Đọc MP3; `bocsub`/`cloneytb` → Bóc phụ đề/Clone video; `taoword`/`ebook`/`gdrive` → Word/Ebook PDF/Google Drive; `ungdung`/`lenhtat` → Bảng tên viết tắt.\n"
            "<!-- emtroly-video-script-approval:end -->\n"
        )
        try:
            import re as _re
            cur_ag = agents_md.read_text(encoding="utf-8") if agents_md.is_file() else ""
            if "emtroly-video-script-approval:start" in cur_ag:
                updated_ag = _re.sub(
                    r"\n?<!-- emtroly-video-script-approval:start -->.*?<!-- emtroly-video-script-approval:end -->\n?",
                    approval_block,
                    cur_ag,
                    flags=_re.DOTALL,
                )
                new_ag = updated_ag.rstrip() + "\n"
            else:
                new_ag = cur_ag.rstrip() + "\n" + approval_block
            if vta is not None:
                vta.write_text_resilient(agents_md, new_ag)
            else:
                agents_md.write_text(new_ag, encoding="utf-8")
        except OSError:
            pass
        print(f"Đã đồng bộ skill openmontage-video vào {dest}", flush=True)


def ensure_studio_pro_packages(target: Path) -> None:
    if os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() == "1":
        return
    py_bin = venv_python_path(target)
    if not py_bin.is_file():
        return
    probe = subprocess.run(
        [str(py_bin), "-c", "import edge_tts, multipart, faster_whisper"],
        capture_output=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
    )
    if probe.returncode == 0:
        return
    for pkg in ("edge-tts", "python-multipart", "faster-whisper"):
        subprocess.run(
            [str(py_bin), "-m", "pip", "install", "--quiet", pkg],
            cwd=str(target),
            capture_output=True,
            timeout=300,
            stdin=subprocess.DEVNULL,
            check=False,
        )


def open_backlot(target: Path, port: int = 4750) -> None:
    ensure_studio_pro_packages(target)
    py_bin = venv_python_path(target)
    runner = str(py_bin) if py_bin.is_file() else sys.executable
    env = os.environ.copy()
    env["BACKLOT_PORT"] = str(port)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    log_dir = target / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "backlot.log"
    kwargs = {
        "cwd": str(target),
        "env": env,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    try:
        studio_srv = target / "studio" / "studio_server.py"
        command = [runner, str(studio_srv), "open", "--port", str(port)] if studio_srv.is_file() else [runner, "-m", "backlot", "open"]
        with log_path.open("a", encoding="utf-8", errors="replace") as log:
            log.write(f"\n--- Backlot start {time.strftime('%Y-%m-%d %H:%M:%S')} port={port} ---\n")
            log.flush()
            kwargs["stdout"] = log
            kwargs["stderr"] = subprocess.STDOUT
            subprocess.Popen(command, **kwargs)
        print(f"Đã mở Backlot tại http://127.0.0.1:{port}/ · log: {log_path}", flush=True)
    except Exception as exc:
        print(
            f"Không thể mở tự động Video Đồ Họa Studio ({exc}). Xem log {log_path} hoặc mở thủ công tại http://127.0.0.1:{port}/",
            flush=True,
        )


def is_already_installed(target: Path, *, require_composer: bool = True) -> bool:
    if not (target / "render_demo.py").is_file():
        return False
    if os.environ.get("OPENMONTAGE_SKIP_DEPENDENCIES", "").strip() == "1":
        return True
    if not venv_python_path(target).is_file():
        return False
    if require_composer and not _composer_dependencies_ready(target):
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", default=True)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--open-only", action="store_true", help="Mở nhanh Backlot nếu ứng dụng đã cài")
    parser.add_argument("--configure-only", action="store_true", help="Chỉ cập nhật cấu hình Bot/Owner/Group Telegram & plugin")
    parser.add_argument("--update", action="store_true", help="Cập nhật bản mới nhất từ GitHub OpenMontageInc/OpenMontage")
    parser.add_argument("--reinstall", action="store_true", help="Cài đặt lại toàn bộ mã nguồn và gói phụ thuộc")
    parser.add_argument("--telegram-config", default="", help="Đường dẫn file JSON cấu hình Telegram riêng")
    parser.add_argument("--telegram-mode", default="", help="separate_bot hoặc existing_bot")
    parser.add_argument("--bot-token", default="", help="Telegram Bot Token riêng (tùy chọn)")
    parser.add_argument("--owner-ids", default="", help="Danh sách Telegram Owner ID riêng (tùy chọn)")
    parser.add_argument("--group-ids", default="", help="Danh sách Telegram Group ID riêng (tùy chọn)")
    args = parser.parse_args()

    lock = read_lock()
    target = app_root()
    port = int(lock.get("backlot_port") or 4750)
    vta = _load_video_telegram_access()
    tg_opts = (
        vta.load_cli_telegram_options(
            args.telegram_config,
            telegram_mode=args.telegram_mode,
            bot_token=args.bot_token,
            owner_ids=args.owner_ids,
            group_ids=args.group_ids,
        )
        if vta is not None
        else {"explicit": False}
    )

    if args.open_only and is_already_installed(target, require_composer=False):
        sync_emtroly_addons(target)
        open_backlot(target, port=port)
        return 0

    if args.configure_only and is_already_installed(target, require_composer=False):
        sync_emtroly_addons(target)
        sync_openclaw_skill()
        tg_res = register_openclaw_plugin(target, tg_opts=tg_opts)
        _maybe_notify_telegram_owners(is_update=True, tg_res=tg_res)
        return 0

    if not args.update and not args.reinstall and is_already_installed(target):
        sync_emtroly_addons(target)
        sync_openclaw_skill()
        tg_res = register_openclaw_plugin(target, tg_opts=tg_opts)
        _maybe_notify_telegram_owners(is_update=False, tg_res=tg_res)
        if args.open and not args.no_open:
            open_backlot(target, port=port)
        return 0

    if args.update:
        allow_unpinned = os.environ.get("OPENMONTAGE_ALLOW_UNPINNED_UPSTREAM", "").strip() == "1"
        latest = fetch_latest_upstream(lock) if allow_unpinned else dict(lock)
        runtime_meta_path = target / "openmontage-video.runtime.json"
        current_ref = ""
        if runtime_meta_path.is_file():
            try:
                current_ref = str(json.loads(runtime_meta_path.read_text(encoding="utf-8")).get("source_ref") or "")
            except (OSError, ValueError):
                current_ref = ""
        if current_ref and latest.get("source_ref") == current_ref and is_already_installed(target):
            sync_emtroly_addons(target)
            sync_openclaw_skill()
            tg_res = register_openclaw_plugin(target, tg_opts=tg_opts)
            print(f"OpenMontageInc Video đang ở bản đã xác minh mới nhất ({current_ref[:10]}).", flush=True)
            _maybe_notify_telegram_owners(is_update=True, tg_res=tg_res)
            if args.open and not args.no_open:
                open_backlot(target, port=port)
            return 0
        lock = latest
        print(f"Đang cập nhật OpenMontageInc Video từ {lock['source_repo']} ({lock.get('source_ref', '')[:10]})...", flush=True)

    studio_backup: Path | None = None
    if args.update and (target / "studio").is_dir():
        studio_backup = target / ".studio_backup_prev"
        if vta is not None:
            vta.rmtree_resilient(studio_backup)
            vta.copy_tree_resilient(target / "studio", studio_backup)
        else:
            shutil.rmtree(_win_fs_path(studio_backup), ignore_errors=True)
            shutil.copytree(_win_fs_path(target / "studio"), _win_fs_path(studio_backup), dirs_exist_ok=True)
    try:
        stage_source_into_target(lock, target, allow_local_override=not args.update)
        sync_emtroly_addons(target)
    except Exception:
        if studio_backup and studio_backup.is_dir():
            if vta is not None:
                vta.copy_tree_resilient(studio_backup, target / "studio")
            else:
                shutil.copytree(_win_fs_path(studio_backup), _win_fs_path(target / "studio"), dirs_exist_ok=True)
        raise
    finally:
        if studio_backup and studio_backup.is_dir():
            if vta is not None:
                vta.rmtree_resilient(studio_backup)
            else:
                shutil.rmtree(_win_fs_path(studio_backup), ignore_errors=True)
    install_dependencies(target)
    sync_openclaw_skill()
    tg_res = register_openclaw_plugin(target, tg_opts=tg_opts)

    (target / "openmontage-video.runtime.json").write_text(
        json.dumps(
            {
                "product": "openmontage-video",
                "version": lock.get("version", "0.1.0"),
                "source_ref": lock.get("source_ref", ""),
                "source_branch": lock.get("source_branch", "main"),
                "source_repo": lock.get("source_repo", f"https://github.com/{GITHUB_REPO_SLUG}"),
                "backlot_url": f"http://127.0.0.1:{port}/",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"OpenMontageInc Video đã cài đặt hoàn tất tại {target}", flush=True)
    _maybe_notify_telegram_owners(is_update=bool(args.update), tg_res=tg_res)
    if args.open and not args.no_open:
        open_backlot(target, port=port)
    return 0


def _maybe_notify_telegram_owners(*, is_update: bool = False, tg_res: dict | None = None) -> None:
    if (
        os.environ.get("EMTROLY_CALLER_SENDS_TG_NOTICE", "").strip() == "1"
        or os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1"
    ):
        return
    import re
    import urllib.request

    token = str((tg_res or {}).get("active_bot_token") or "").strip()
    owners: list[str] = list((tg_res or {}).get("owner_ids") or [])
    groups: list[str] = list((tg_res or {}).get("group_ids") or [])
    if not token or (not owners and not groups):
        raw_home = os.environ.get("USERPROFILE") if os.name == "nt" else os.environ.get("HOME")
        home = Path(raw_home) if raw_home else Path.home()
        roots = [r for r in [home / "openclaw", home / ".openclaw-member-emtroly", home / ".openclaw"] if (r / "openclaw.json").is_file()]
        for oc_root in roots:
            tf = oc_root / "telegram.token"
            if not token and tf.is_file():
                try:
                    raw = re.sub(r"\s+", "", tf.read_text(encoding="utf-8", errors="ignore").strip())
                    m = re.fullmatch(r"(?i)(?:bot)?([0-9]{5,}:[A-Za-z0-9_-]{20,})", raw)
                    if m:
                        token = m.group(1)
                except OSError:
                    pass
            try:
                cfg = json.loads((oc_root / "openclaw.json").read_text(encoding="utf-8-sig"))
                if not owners:
                    for item in (cfg.get("commands") or {}).get("ownerAllowFrom") or []:
                        m_o = re.fullmatch(r"(?i)telegram:([1-9][0-9]*)", str(item).strip())
                        if m_o and m_o.group(1) not in owners:
                            owners.append(m_o.group(1))
                if not owners:
                    tg = (cfg.get("channels") or {}).get("telegram") or {}
                    for item in tg.get("allowFrom") or []:
                        m_a = re.fullmatch(r"(?i)(?:telegram:)?([1-9][0-9]*)", str(item).strip())
                        if m_a and m_a.group(1) not in owners:
                            owners.append(m_a.group(1))
            except (OSError, ValueError):
                pass
    targets = list(dict.fromkeys([*owners, *groups]))
    if not token or not targets:
        return
    verb = "cập nhật xong" if is_update else "cài xong"
    msg = (
        f'✅ Ứng dụng "Video Đồ Họa Studio" trong Kho ứng dụng đã {verb}, xin mời sử dụng!\n\n'
        "👉 Anh/chị có thể nhắn vdh [chủ đề] để dựng video đồ họa chuyển động đa cảnh ngay tại đây hoặc sử dụng trực tiếp trên giao diện Studio."
    )
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat_id in targets:
        try:
            body = json.dumps({"chat_id": chat_id, "text": msg, "disable_web_page_preview": True}).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                resp.read(65536)
        except Exception:
            pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"OpenMontageInc Video lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)

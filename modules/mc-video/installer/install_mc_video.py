#!/usr/bin/env python3
"""Install the independent MC Video runtime from its pinned source archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile


RUNTIME_DIR_NAMES = {
    ".git",
    ".github",
    ".venv",
    "__pycache__",
    "node_modules",
    "jobs",
    "models",
    "storyboards",
    "working",
    "media",
}
GITHUB_RELEASES_URL = "https://api.github.com/repos/workanhlaptrinh123/videoai/releases?per_page=100"
MC_VIDEO_RELEASE_PREFIX = "mc-video-v"
GITHUB_REPO_PREFIX = "https://api.github.com/repos/workanhlaptrinh123/videoai/"
GITHUB_DOWNLOAD_PREFIX = "https://github.com/workanhlaptrinh123/videoai/releases/download/"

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


def _win_fs_path(path: Path) -> str:
    resolved = str(path.resolve())
    if os.name != "nt" or resolved.startswith("\\\\?\\"):
        return resolved
    if resolved.startswith("\\\\"):
        return "\\\\?\\UNC\\" + resolved[2:]
    return "\\\\?\\" + resolved


def app_root() -> Path:
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        return Path(local_app) / "EmTroLy" / "Apps" / "mc-video"
    return Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / "mc-video"


def module_root() -> Path:
    return Path(__file__).resolve().parents[1]


def read_lock() -> dict:
    path = module_root() / "mc-video.lock.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if (data.get("product") != "mc-video" or not data.get("archive_url")
            or not re.fullmatch(r"[a-f0-9]{64}", data.get("archive_sha256", ""))):
        raise RuntimeError(f"Manifest MC Video không hợp lệ: {path}")
    return data


def _version_key(raw: str) -> tuple[int, ...]:
    clean = str(raw or "").strip().lstrip("vV")
    parts = []
    for item in clean.split("."):
        match = re.match(r"\d+", item)
        parts.append(int(match.group(0)) if match else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def fetch_latest_release(lock: dict) -> dict:
    """Find the newest MC Video release or source snapshot in VideoAI (gracefully falls back to lock on rate-limit)."""
    request = urllib.request.Request(
        GITHUB_RELEASES_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "EmTroLy-MCVideo/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            releases = json.load(response)
    except Exception:
        return dict(lock)
    candidates = []
    for release in releases if isinstance(releases, list) else []:
        tag = str(release.get("tag_name") or "").strip()
        if release.get("draft") or release.get("prerelease"):
            continue
        if tag.startswith(MC_VIDEO_RELEASE_PREFIX):
            version = tag[len(MC_VIDEO_RELEASE_PREFIX):].strip()
        elif re.fullmatch(r"v\d+(?:\.\d+){1,3}", tag):
            version = tag[1:]
        else:
            continue
        if not re.fullmatch(r"\d+(?:\.\d+){0,3}", version):
            continue
        assets = release.get("assets") if isinstance(release.get("assets"), list) else []
        archive = next(
            (
                a
                for a in assets
                if str(a.get("name") or "").startswith("mc-video-")
                and str(a.get("name") or "").endswith(".zip")
            ),
            None,
        )
        if archive:
            archive_url = str(archive.get("browser_download_url") or "").strip()
            digest = str(archive.get("digest") or "").strip().removeprefix("sha256:").lower()
            if not archive_url.startswith(GITHUB_DOWNLOAD_PREFIX):
                continue
            if not digest:
                sha_asset = next(
                    (a for a in assets if str(a.get("name") or "") == f"{archive.get('name')}.sha256"),
                    None,
                )
                if sha_asset:
                    sha_url = str(sha_asset.get("browser_download_url") or "").strip()
                    if not sha_url.startswith(GITHUB_DOWNLOAD_PREFIX):
                        continue
                    sha_request = urllib.request.Request(
                        sha_url,
                        headers={"User-Agent": "EmTroLy-MCVideo/1.0"},
                    )
                    with urllib.request.urlopen(sha_request, timeout=30) as sha_response:
                        digest_match = re.search(
                            r"\b([a-fA-F0-9]{64})\b",
                            sha_response.read().decode("utf-8", "replace"),
                        )
                        digest = digest_match.group(1).lower() if digest_match else ""
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                continue
        else:
            archive_url = str(release.get("zipball_url") or "").strip()
            digest = ""
            if not archive_url.startswith(GITHUB_REPO_PREFIX + "zipball/"):
                continue
        if digest and not re.fullmatch(r"[a-f0-9]{64}", digest):
            continue
        target_commit = str(release.get("target_commitish") or "").strip().lower()
        source_ref = target_commit if re.fullmatch(r"[a-f0-9]{40}", target_commit) else ""
        candidates.append(
            {
                "version": version,
                "source_tag": tag,
                "source_ref": source_ref,
                "archive_url": archive_url,
                "archive_sha256": digest,
            }
        )
    if not candidates:
        raise RuntimeError("Không tìm thấy release MC Video hợp lệ trong repo VideoAI.")
    candidates.sort(key=lambda item: _version_key(item["version"]), reverse=True)
    return {**lock, **candidates[0]}


def run(command: list[str], cwd: Path | None = None, timeout: int = 900) -> None:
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
        raise RuntimeError(f"Lệnh cài MC Video thất bại ({result.returncode}): {detail[-1200:]}")
    if result.stdout.strip():
        print(result.stdout.strip()[-1200:], flush=True)


def run_streaming(command: list[str], cwd: Path | None = None, timeout: int = 3600) -> str:
    print("$ " + " ".join(command), flush=True)
    proc = subprocess.Popen(
        command,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    tail: list[str] = []
    deadline = __import__("time").monotonic() + timeout
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            clean = line.rstrip("\r\n")
            if clean:
                print(clean, flush=True)
                tail.append(clean)
                if len(tail) > 60:
                    tail.pop(0)
            if __import__("time").monotonic() > deadline:
                proc.kill()
                raise RuntimeError(f"Quá thời gian chờ ({timeout}s) khi cài đặt bộ khẩu hình Ditto.")
        rc = proc.wait(timeout=max(5, int(deadline - __import__("time").monotonic())))
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    joined = "\n".join(tail)
    if rc != 0:
        raise RuntimeError(f"Cài đặt bộ khẩu hình Ditto thất bại (mã {rc}): {joined[-1200:]}")
    return joined


def source_dir_from_local_override() -> Path | None:
    raw = os.environ.get("MC_VIDEO_SOURCE_DIR", "").strip()
    if not raw:
        return None
    source = Path(raw).expanduser().resolve()
    if not (source / "raw-editor" / "server.py").is_file():
        raise RuntimeError("MC_VIDEO_SOURCE_DIR phải trỏ tới thư mục gốc của repo videoai.")
    return source


def download_source(lock: dict, temp_root: Path) -> Path:
    archive = temp_root / "mc-video-source.zip"
    print(f"Đang tải MC Video {lock['version']} từ GitHub...", flush=True)
    request = urllib.request.Request(lock["archive_url"], headers={"User-Agent": "EmTroLy-MCVideo/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as output:
        shutil.copyfileobj(response, output)
    expected = str(lock.get("archive_sha256") or "").strip().lower()
    actual = hashlib.sha256(archive.read_bytes()).hexdigest().lower()
    if expected and actual != expected:
        raise RuntimeError(f"Checksum MC Video không khớp: {actual} != {expected}")
    extract_root = temp_root / "source"
    extract_root.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            target = (extract_root / item.filename).resolve()
            if not target.is_relative_to(extract_root.resolve()):
                raise RuntimeError("Archive MC Video chứa đường dẫn không an toàn.")
            if item.is_dir() or item.filename.endswith("/"):
                os.makedirs(_win_fs_path(target), exist_ok=True)
            else:
                os.makedirs(_win_fs_path(target.parent), exist_ok=True)
                vta_zip = _load_video_telegram_access()
                if vta_zip is not None:
                    vta_zip.unlink_reparse_or_clear_readonly(target)
                with bundle.open(item, "r") as src_fp, open(_win_fs_path(target), "wb") as dst_fp:
                    shutil.copyfileobj(src_fp, dst_fp)
    candidates = [p for p in extract_root.iterdir() if p.is_dir()]
    for candidate in candidates:
        if (candidate / "raw-editor" / "server.py").is_file():
            manifest_path = candidate / "MC-VIDEO-MANIFEST.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
            expected_ref = str(lock.get("source_ref") or "").strip()
            if manifest:
                valid_manifest = (
                    manifest.get("product") == "mc-video"
                    and manifest.get("version") == lock["version"]
                    and (not expected_ref or manifest.get("source_commit") == expected_ref)
                )
            else:
                valid_manifest = bool(lock.get("source_tag"))
            if not valid_manifest:
                raise RuntimeError("Manifest MC Video không khớp phiên bản đã ghim.")
            return candidate
    raise RuntimeError("Không tìm thấy raw-editor trong archive MC Video.")


def resolve_source(lock: dict, temp_root: Path, allow_local_override: bool = True) -> Path:
    local = source_dir_from_local_override() if allow_local_override else None
    return local if local else download_source(lock, temp_root)


def copy_source(source: Path, target: Path) -> None:
    os.makedirs(_win_fs_path(target), exist_ok=True)
    source_resolved = source.resolve()
    target_resolved = target.resolve()
    for src_root, dir_names, file_names in os.walk(_win_fs_path(source_resolved)):
        clean_root = src_root[4:] if src_root.startswith("\\\\?\\") and not src_root.startswith("\\\\?\\UNC\\") else src_root
        rel_root = Path(clean_root).resolve().relative_to(source_resolved)
        excluded_dirs = ignore_runtime(clean_root, dir_names)
        dir_names[:] = [d for d in dir_names if d not in excluded_dirs]
        excluded_files = ignore_runtime(clean_root, file_names)
        for fname in file_names:
            if fname in excluded_files:
                continue
            src_file = Path(clean_root) / fname
            dst_file = target_resolved / rel_root / fname
            os.makedirs(_win_fs_path(dst_file.parent), exist_ok=True)
            vta_cp = _load_video_telegram_access()
            if vta_cp is not None:
                vta_cp.unlink_reparse_or_clear_readonly(dst_file)
            shutil.copy2(_win_fs_path(src_file), _win_fs_path(dst_file))


def _local_installer_version_key() -> tuple[int, ...]:
    for cand in (module_root().parents[1] / "MANIFEST.txt", module_root().parent / "MANIFEST.txt"):
        if cand.is_file():
            try:
                for line in cand.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("installer_version="):
                        return _version_key(line.split("=", 1)[1].strip())
            except OSError:
                pass
    return (0, 0, 0)


def _remote_has_synced_overlays(version: str) -> bool:
    ver_key = _version_key(version)
    if ver_key < (2026, 12, 5):
        return False
    local_ver = _local_installer_version_key()
    return ver_key >= local_ver


def apply_module_overlays(target: Path, version: str, *, prefer_remote: bool = False) -> None:
    overlay_root = module_root() / "overlays"
    if not overlay_root.is_dir():
        return
    only_missing = prefer_remote and _remote_has_synced_overlays(version)
    for src in overlay_root.rglob("*"):
        if not src.is_file() or "__pycache__" in src.parts or src.suffix == ".pyc":
            continue
        rel = src.relative_to(overlay_root)
        dst = target / rel
        if only_missing and dst.exists():
            continue
        vta_ov = _load_video_telegram_access()
        if vta_ov is not None and vta_ov.copy_file_resilient(src, dst):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def ignore_runtime(_path: str, names: list[str]) -> set[str]:
    return {name for name in names if name in RUNTIME_DIR_NAMES or name in {".env", ".env.local"}}


def find_python312() -> str:
    _prepend_emtroly_toolchain_path()
    direct_paths: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local_app:
        dep_base = Path(local_app) / "MemberInstaller" / "dependencies"
        direct_paths.extend([
            dep_base / "python312" / "python.exe",
            Path(local_app) / "Programs" / "Python" / "Python312" / "python.exe",
            Path(r"C:\Program Files\Python312\python.exe"),
            dep_base / "python313" / "python.exe",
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
                res = subprocess.run([str(cand), "-c", "import sqlite3,sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"], capture_output=True, timeout=15)
                if res.returncode == 0:
                    return str(cand)
            except (OSError, subprocess.SubprocessError):
                continue

    candidates: list[list[str]] = []
    if os.name == "nt":
        candidates.extend([
            ["py", "-3.12", "-c", "import sys; print(sys.executable)"],
            ["py", "-3", "-c", "import sys; assert sys.version_info >= (3, 11); print(sys.executable)"],
        ])
    candidates.extend([
        ["python3.12", "-c", "import sys; print(sys.executable)"],
        ["python3", "-c", "import sys; assert sys.version_info >= (3, 11); print(sys.executable)"],
    ])
    for command in candidates:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        path = result.stdout.strip()
        if result.returncode == 0 and path and "windowsapps" not in path.lower() and Path(path).is_file():
            return path
    current = Path(sys.executable)
    if not getattr(sys, "frozen", False) and sys.version_info >= (3, 11) and "windowsapps" not in str(current).lower():
        return str(current)
    raise RuntimeError("MC Video cần Python 3.11 trở lên. Hãy cài Em Trợ Lý hoặc Python 3.12 rồi thử lại.")


def _ensure_host_media_prereqs() -> None:
    """Ensure Windows VC++ Redistributable and FFmpeg exist on a fresh PC for Piper ONNX, Whisper & HyperFrames."""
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
        if not all((sys_root / d).is_file() for d in vc_dlls) and os.environ.get("MC_VIDEO_SKIP_VC_DOWNLOAD") != "1":
            ps_exe = sys_root / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if ps_exe.is_file():
                try:
                    with tempfile.TemporaryDirectory(prefix="mc-vcredist-") as vctd:
                        vc_exe = Path(vctd) / "vc_redist.x64.exe"
                        req = urllib.request.Request(
                            "https://aka.ms/vs/17/release/vc_redist.x64.exe",
                            headers={"User-Agent": "EmTroLy-MCVideo/1.0"},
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
                    "Hãy cài tại https://aka.ms/vs/17/release/vc_redist.x64.exe để giọng đọc Piper & ONNX hoạt động ổn định.",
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


def install_dependencies(raw_editor: Path) -> None:
    _prepend_emtroly_toolchain_path()
    if os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() == "1":
        print("Bỏ qua cài dependency vì MC_VIDEO_SKIP_DEPENDENCIES=1.", flush=True)
        return
    _ensure_host_media_prereqs()
    python = raw_editor / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        base_python = find_python312()
        run([base_python, "-m", "venv", str(raw_editor / ".venv")], cwd=raw_editor, timeout=180)
        if not python.is_file():
            raise RuntimeError(f"Không tạo được môi trường Python tại {python}")
    requirements = raw_editor / "requirements.txt"
    if requirements.is_file():
        run([str(python), "-m", "pip", "install", "-r", str(requirements)], cwd=raw_editor)
    try:
        run([str(python), "-m", "pip", "install", "--quiet", "edge-tts"], cwd=raw_editor, timeout=300)
    except Exception:
        pass
    node_modules = raw_editor / "node_modules" / "hyperframes" / "dist" / "cli.js"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm") or shutil.which("npm") or ("npm.cmd" if os.name == "nt" else "npm")
    node = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node") or ("node.exe" if os.name == "nt" else "node")
    if not node_modules.is_file():
        run([npm, "ci", "--no-audit", "--no-fund"], cwd=raw_editor)
    browser_cli = raw_editor / "node_modules" / "hyperframes" / "dist" / "cli.js"
    if browser_cli.is_file() and os.environ.get("MC_VIDEO_SKIP_BROWSER_ENSURE") != "1":
        run([node, str(browser_cli), "browser", "ensure"], cwd=raw_editor, timeout=600)
    if (raw_editor / "generate_voice.py").is_file() and os.environ.get("MC_VIDEO_SKIP_MODEL_PREWARM") != "1":
        try:
            print("Đang tải & kiểm tra model giọng chuẩn Studio (Piper Quang Huy)...", flush=True)
            run(
                [
                    str(python), "-X", "utf8", "-c",
                    "import generate_voice as gv; rt = gv.presenter_runtime(); print(gv.require_model(rt, 'male'))",
                ],
                cwd=raw_editor,
                timeout=300,
            )
        except Exception as exc:
            print(f"[Lưu ý] Sẽ tải model giọng Piper Quang Huy ở lần dựng đầu tiên ({exc}).", flush=True)
    if os.environ.get("MC_VIDEO_SKIP_DITTO", "").strip() != "1":
        ditto_installer = raw_editor / "install_ditto_runtime.py"
        if not ditto_installer.is_file():
            raise RuntimeError(f"Không tìm thấy bộ cài khẩu hình Ditto tại {ditto_installer}")
        print("Đang cài đặt & kiểm định bắt buộc bộ máy khẩu hình Ditto (ditto-env + inference.py + checkpoints)...", flush=True)
        run_streaming(
            [str(python), "-X", "utf8", str(ditto_installer), "--raw-editor", str(raw_editor)],
            cwd=raw_editor,
            timeout=3600,
        )


def _is_ditto_ready_on_target(target: Path, *, allow_runtime_marker: bool = False) -> bool:
    marker_ready = (target / "ditto-ready.json").is_file() or (
        allow_runtime_marker and (target / "raw-editor" / "models" / "presenter-runtime" / "ditto-ready.json").is_file()
    )
    if os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() == "1" or os.environ.get("MC_VIDEO_SKIP_DITTO", "").strip() == "1":
        return marker_ready
    if not marker_ready:
        return False
    raw_editor = target / "raw-editor"
    py = raw_editor / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    checker = raw_editor / "install_ditto_runtime.py"
    if not py.is_file() or not checker.is_file():
        return False
    try:
        res = subprocess.run(
            [str(py), "-X", "utf8", str(checker), "--raw-editor", str(raw_editor), "--check-only"],
            cwd=str(raw_editor),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _write_app_ditto_ready_marker(target: Path) -> None:
    raw_editor = target / "raw-editor"
    payload: dict = {
        "product": "mc-video",
        "ditto_ready": True,
    }
    candidates = [raw_editor / "models" / "presenter-runtime" / "ditto-ready.json"]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "PhongBanAI" / "presenter-runtime" / "ditto-ready.json")
    for cand in candidates:
        if cand.is_file():
            try:
                payload.update(json.loads(cand.read_text(encoding="utf-8")))
                break
            except Exception:
                pass
    (target / "ditto-ready.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def find_openclaw_config_optional() -> Path | None:
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    candidates = [Path(configured)] if configured else []
    home = Path.home()
    candidates.extend([home / "openclaw" / "openclaw.json", home / ".openclaw" / "openclaw.json"])
    candidates.extend(sorted(home.glob(".openclaw-member-*/openclaw.json")))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def find_openclaw_config() -> Path:
    found = find_openclaw_config_optional()
    if found:
        return found
    raise RuntimeError("Không tìm thấy openclaw.json để đăng ký plugin MC Video.")


def telegram_account(config: dict, existing: str | None, fallback: str) -> str:
    telegram = config.get("channels", {}).get("telegram", {})
    accounts = telegram.get("accounts", {})
    if not accounts:
        return telegram.get("defaultAccount") or ("default" if telegram else existing or fallback)
    enabled = [name for name, account in accounts.items() if account.get("enabled") is not False]
    for name in (existing, telegram.get("defaultAccount"), fallback, "default"):
        if name in enabled:
            return name
    return enabled[0] if len(enabled) == 1 else (existing or fallback)


def _render_mc_video_skill_text(state_dir: Path, version: str = "") -> str | None:
    remote_skill = app_root() / "skills" / "mc-video" / "SKILL.md"
    local_skill = module_root() / "skills" / "mc-video" / "SKILL.md"
    if remote_skill.is_file() and _remote_has_synced_overlays(version):
        skill_src = remote_skill
    else:
        skill_src = local_skill
    if not skill_src.is_file():
        return None
    raw = skill_src.read_text(encoding="utf-8")
    return (
        raw.replace("{{MC_VIDEO_RAW_EDITOR}}", (app_root() / "raw-editor").resolve().as_posix())
        .replace("{{OPENCLAW_STATE_DIR}}", state_dir.resolve().as_posix())
    )


def sync_openclaw_skill(config_path: Path, version: str = "", *, allow_skip_locked: bool = False) -> None:
    rendered = _render_mc_video_skill_text(config_path.parent, version)
    if rendered is None:
        return
    vta = _load_video_telegram_access()
    ws_skill = config_path.parent / "workspace" / "skills" / "mc-video" / "SKILL.md"
    wrote_ok = False
    if vta is not None:
        wrote_ok = vta.write_text_resilient(ws_skill, rendered)
    else:
        try:
            ws_skill.parent.mkdir(parents=True, exist_ok=True)
            ws_skill.write_text(rendered, encoding="utf-8")
            wrote_ok = True
        except OSError:
            wrote_ok = False
    if not wrote_ok:
        if allow_skip_locked:
            print(f"[Lưu ý] Bỏ qua ghi đè {ws_skill} do thư mục cũ bị khóa quyền đọc/ghi.", flush=True)
        else:
            ws_skill.parent.mkdir(parents=True, exist_ok=True)
            ws_skill.write_text(rendered, encoding="utf-8")
            wrote_ok = True
    agents_md = config_path.parent / "workspace" / "AGENTS.md"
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
    if wrote_ok:
        print(f"Đã đồng bộ skill mc-video vào {ws_skill}", flush=True)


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


def merge_plugin_config(config_path: Path, target: Path, lock: dict, tg_opts: dict | None = None) -> dict | None:
    opts = tg_opts or {"explicit": False}
    req_sep = str(opts.get("mode") or "").strip().lower() == "separate_bot" or bool(str(opts.get("bot_token") or "").strip())
    ver_str = str(lock.get("version") or "")
    sync_openclaw_skill(config_path, ver_str, allow_skip_locked=req_sep)
    vta = _load_video_telegram_access()
    if vta is not None:
        res = vta.apply_video_app_telegram_config(
            state_dir=config_path.parent,
            app_id="mc-video",
            requested_mode=str(opts.get("mode") or ""),
            bot_token=str(opts.get("bot_token") or ""),
            owner_ids=opts.get("owner_ids"),
            group_ids=opts.get("group_ids"),
            api_key=str(opts.get("api_key") or ""),
            plugin_dir=target / "openclaw-video",
            plugin_extra_config={"rawEditorDir": (target / "raw-editor").resolve().as_posix()},
            preserve_saved_when_unspecified=not bool(opts.get("explicit")),
        )
        if res.get("mode") == "separate_bot":
            rendered_ded = _render_mc_video_skill_text(config_path.parent, ver_str)
            if rendered_ded is not None:
                ded_skill = (
                    config_path.parent
                    / str(res.get("workspace_subdir") or "workspace-mc-video")
                    / "skills"
                    / "mc-video"
                    / "SKILL.md"
                )
                vta.write_text_resilient(ded_skill, rendered_ded)
        skipped_notice = vta.format_skipped_skills_notice(res.get("skipped_workspace_skills") or [])
        if skipped_notice:
            print(skipped_notice, flush=True)
        print(
            f"Đã đăng ký plugin MC Video (account={res['account_id']}, mode={res['mode']}), backup tại {res['backup_path']}",
            flush=True,
        )
        if res.get("active_bot_token") and os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() != "1":
            vta.sync_telegram_menu_for_token(res["active_bot_token"])
        _restart_openclaw_gateway_soft(config_path.parent)
        return res

    original = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(original, dict):
        raise RuntimeError("openclaw.json phải là JSON object.")
    config = json.loads(json.dumps(original))
    plugins = config.setdefault("plugins", {})
    load = plugins.setdefault("load", {})
    paths = load.setdefault("paths", [])
    plugin_dir = (target / "openclaw-video").resolve().as_posix()
    paths = [str(item) for item in paths if str(item).strip()]
    if plugin_dir not in paths:
        paths.append(plugin_dir)
    load["paths"] = paths
    entries = plugins.setdefault("entries", {})
    plugin_id = lock.get("plugin_id", "phongbanai-video")
    allowed = plugins.get("allow")
    if isinstance(allowed, list) and allowed and plugin_id not in allowed:
        allowed.append(plugin_id)
    current = entries.setdefault(plugin_id, {})
    current["enabled"] = True
    hooks = current.setdefault("hooks", {})
    hooks.pop("allowPromptInjection", None)
    hooks["allowPromptModification"] = False
    plugin_config = current.setdefault("config", {})
    plugin_config["accountId"] = telegram_account(config, plugin_config.get("accountId"),
                                                   lock.get("account_id", "emtroly"))
    plugin_config["rawEditorDir"] = (target / "raw-editor").resolve().as_posix()
    defaults = config.setdefault("agents", {}).setdefault("defaults", {})
    defaults["timeoutSeconds"] = max(int(defaults.get("timeoutSeconds") or 0), 1800)

    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = config_path.with_name(f"{config_path.name}.bak-mc-video-{stamp}")
    shutil.copy2(config_path, backup)
    temporary = config_path.with_name(f".{config_path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(config_path)
    print(f"Đã đăng ký plugin MC Video, backup tại {backup}", flush=True)
    _restart_openclaw_gateway_soft(config_path.parent)
    return None


def _sync_telegram_app_shortcuts(oc_root: Path) -> None:
    if os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() == "1":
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
            headers={"User-Agent": "EmTroLy-MCVideo/1.0"},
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
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "EmTroLy-MCVideo/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(set_req, timeout=12):
            pass
    except Exception:
        pass


def _restart_openclaw_gateway_soft(oc_root: Path) -> None:
    _sync_telegram_app_shortcuts(oc_root)
    if os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() == "1":
        return
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if os.name == "nt":
            inst_ps1 = oc_root / "openclaw-instance.ps1"
            ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            if inst_ps1.is_file() and ps_exe.is_file():
                subprocess.run(
                    [str(ps_exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(inst_ps1), "gateway", "restart"],
                    cwd=str(oc_root), stdin=subprocess.DEVNULL, capture_output=True, timeout=90, creationflags=no_win, check=False,
                )
                return
        oc_bin = shutil.which("openclaw") or str(Path.home() / ".local/bin/openclaw")
        if oc_bin and Path(oc_bin).is_file():
            env = dict(os.environ, OPENCLAW_STATE_DIR=str(oc_root), OPENCLAW_CONFIG_PATH=str(oc_root / "openclaw.json"))
            subprocess.run([oc_bin, "gateway", "restart"], cwd=str(oc_root), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=90, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def _clean_api_key(raw: str) -> str:
    s = str(raw or "").replace("\ufeff", "").strip().strip("\"'").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip().strip("\"'").strip()
    if not s or any(ch in s for ch in ("\r", "\n", " ", "\t")):
        return ""
    low = s.lower()
    if low in ("your_key_here", "none", "null") or low.startswith(("sk-your", "${", "{", "<")):
        return ""
    return s


def sync_raw_editor_env(target: Path, oc_cfg_path: Path | None = None, explicit_api_key: str = "") -> None:
    """Seed or repair raw-editor/.env with the active OpenClaw/EmTroLy Codex API key when missing or placeholder."""
    raw_editor = target / "raw-editor"
    if not raw_editor.is_dir():
        return
    active_key = _clean_api_key(explicit_api_key)
    home = Path.home()
    if not active_key:
        sec_candidates: list[Path] = []
        if oc_cfg_path is not None:
            sec_candidates.append(oc_cfg_path.parent / "member-provider.secret")
        sec_candidates.extend([
            home / "openclaw" / "member-provider.secret",
            *sorted(home.glob(".openclaw-member-*/member-provider.secret")),
            home / ".openclaw" / "member-provider.secret",
        ])
        for sec in sec_candidates:
            try:
                if sec.is_file():
                    cand = _clean_api_key(sec.read_text(encoding="utf-8-sig"))
                    if cand:
                        active_key = cand
                        break
            except OSError:
                continue
    if not active_key:
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        auth_candidates = ([Path(local_app) / "EmTroLy" / "Codex" / "auth.json"] if local_app else []) + [
            home / ".emtroly" / "Codex" / "auth.json",
            home / ".codex" / "auth.json",
        ]
        for af in auth_candidates:
            try:
                if af.is_file():
                    ad = json.loads(af.read_text(encoding="utf-8-sig"))
                    if isinstance(ad, dict):
                        cand = _clean_api_key(str(ad.get("OPENAI_API_KEY") or ""))
                        if cand:
                            active_key = cand
                            break
            except (OSError, ValueError, TypeError):
                continue
    if not active_key:
        return

    env_file = raw_editor / ".env"
    if not env_file.is_file():
        env_file.write_text(
            f"PBAI_CODEX_API_KEY={active_key}\nPBAI_CODEX_BASE_URL=https://codex.anhlaptrinh.vn/v1\n",
            encoding="utf-8",
        )
        return

    try:
        lines = env_file.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return
    has_valid_key = False
    pbai_idx = -1
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        k_clean = k.strip()
        if k_clean == "PBAI_CODEX_API_KEY":
            pbai_idx = idx
            if _clean_api_key(v) and not explicit_api_key:
                has_valid_key = True
        elif k_clean in ("TOKEN_CODEX_API_KEY", "OPENAI_API_KEY") and _clean_api_key(v) and not explicit_api_key:
            has_valid_key = True

    if not has_valid_key:
        new_line = f"PBAI_CODEX_API_KEY={active_key}"
        if pbai_idx >= 0:
            lines[pbai_idx] = new_line
        else:
            lines.append(new_line)
        if not any(ln.strip().startswith(("PBAI_CODEX_BASE_URL=", "OPENAI_BASE_URL=")) for ln in lines):
            lines.append("PBAI_CODEX_BASE_URL=https://codex.anhlaptrinh.vn/v1")
        env_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def stop_idle_editor(raw_editor: Path) -> bool:
    """Gracefully stop an idle local raw-editor server on 127.0.0.1:8183 so updated overlays & credentials load fresh."""
    if os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() == "1":
        return False
    try:
        with urllib.request.urlopen("http://127.0.0.1:8183/api/health", timeout=1) as resp:
            info = json.load(resp)
    except (OSError, ValueError):
        return True
    if info.get("service") != "phongbanai-raw-editor" or info.get("busy") is True:
        return False
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8183/api/shutdown",
            data=b"{}",
            headers={"Content-Type": "application/json", "Host": "127.0.0.1:8183", "X-PBAI-Editor": "1"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            if resp.status == 200:
                __import__("time").sleep(0.35)
                return True
    except Exception:
        pass
    return False


def start_editor(raw_editor: Path, *, restart_if_idle: bool = False) -> None:
    if restart_if_idle:
        stop_idle_editor(raw_editor)
    try:
        with urllib.request.urlopen("http://127.0.0.1:8183/api/health", timeout=1) as response:
            running = json.load(response).get("service") == "phongbanai-raw-editor"
    except (OSError, ValueError):
        running = False
    if running:
        print("MC Video đang chạy. Sau khi xuất xong, dừng và mở lại trình dựng để dùng bản vừa cài.", flush=True)
        return
    python = raw_editor / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    command = [str(python), str(raw_editor / "server.py"), "serve", "--open"]
    clean_env = {k: v for k, v in os.environ.items() if k != "TOKEN_CODEX_API_KEY"}
    kwargs: dict = {
        "cwd": str(raw_editor),
        "env": clean_env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(command, **kwargs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", default=True)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--open-only", action="store_true", help="Mở nhanh trình dựng MC Video nếu đã cài")
    parser.add_argument("--configure-only", action="store_true", help="Chỉ đồng bộ overlay & cập nhật cấu hình Bot/Owner/Group Telegram")
    parser.add_argument("--reinstall", action="store_true", help="Cài đặt lại toàn bộ mã nguồn và gói phụ thuộc")
    parser.add_argument("--update", action="store_true", help="Tìm và cài release MC Video mới nhất từ GitHub")
    parser.add_argument("--telegram-config", default="", help="Đường dẫn file JSON cấu hình Telegram riêng")
    parser.add_argument("--telegram-mode", default="", help="separate_bot hoặc existing_bot")
    parser.add_argument("--bot-token", default="", help="Telegram Bot Token riêng (tùy chọn)")
    parser.add_argument("--owner-ids", default="", help="Danh sách Telegram Owner ID riêng (tùy chọn)")
    parser.add_argument("--group-ids", default="", help="Danh sách Telegram Group ID riêng (tùy chọn)")
    args = parser.parse_args()
    lock = read_lock()
    target = app_root()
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

    already_ready = (target / "raw-editor" / "server.py").is_file() and _is_ditto_ready_on_target(target)
    if args.open_only and already_ready:
        apply_module_overlays(target, str(lock.get("version") or ""), prefer_remote=False)
        sync_raw_editor_env(target, find_openclaw_config_optional())
        start_editor(target / "raw-editor", restart_if_idle=True)
        return 0

    if (args.configure_only or (not args.update and not args.reinstall and bool(tg_opts.get("explicit")))) and already_ready:
        apply_module_overlays(target, str(lock.get("version") or ""), prefer_remote=False)
        oc_cfg_path = find_openclaw_config_optional()
        sync_raw_editor_env(target, oc_cfg_path, str(tg_opts.get("api_key") or ""))
        stop_idle_editor(target / "raw-editor")
        tg_res = None
        if oc_cfg_path:
            tg_res = merge_plugin_config(oc_cfg_path, target, lock, tg_opts=tg_opts)
        _write_app_ditto_ready_marker(target)
        print(f"Đã cập nhật cấu hình Telegram cho MC Video tại {target}", flush=True)
        if (
            os.environ.get("EMTROLY_CALLER_SENDS_TG_NOTICE", "").strip() != "1"
            and os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() != "1"
        ):
            _notify_telegram_owners_direct(is_update=True, tg_res=tg_res)
        if args.open and not args.no_open and not args.configure_only:
            start_editor(target / "raw-editor")
        return 0

    if (
        os.environ.get("MC_VIDEO_SKIP_DISK_CHECK", "").strip() != "1"
        and os.environ.get("MC_VIDEO_SKIP_DEPENDENCIES", "").strip() != "1"
        and os.environ.get("MC_VIDEO_SKIP_DITTO", "").strip() != "1"
        and not _is_ditto_ready_on_target(target, allow_runtime_marker=True)
    ):
        probe_dir = target if target.exists() else target.parent
        while not probe_dir.exists() and probe_dir.parent != probe_dir:
            probe_dir = probe_dir.parent
        try:
            free_bytes = shutil.disk_usage(probe_dir).free
            if free_bytes < 8 * 1024 * 1024 * 1024:
                free_gb = free_bytes / (1024 ** 3)
                raise RuntimeError(
                    f"Ổ đĩa chứa {target} chỉ còn trống {free_gb:.1f} GB (cần tối thiểu 8.0 GB để tải PyTorch & bộ khẩu hình Ditto). "
                    "Hãy giải phóng dung lượng ổ đĩa rồi bấm cài đặt lại."
                )
        except OSError:
            pass
    if args.update:
        latest = fetch_latest_release(lock)
        current_path = target / "mc-video.runtime.json"
        current = {}
        if current_path.is_file():
            try:
                current = json.loads(current_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = {}
        if _version_key(latest["version"]) <= _version_key(str(current.get("version") or "")) and _is_ditto_ready_on_target(target):
            apply_module_overlays(target, str(current.get("version") or latest["version"]), prefer_remote=False)
            oc_cfg_path = find_openclaw_config_optional()
            sync_raw_editor_env(target, oc_cfg_path, str(tg_opts.get("api_key") or ""))
            stop_idle_editor(target / "raw-editor")
            if oc_cfg_path:
                merge_plugin_config(oc_cfg_path, target, lock, tg_opts=tg_opts)
            print(f"MC Video & bộ khẩu hình Ditto đang ở bản mới nhất {current.get('version') or latest['version']}.", flush=True)
            return 0
        if _version_key(latest["version"]) > _version_key(str(current.get("version") or "")):
            lock = latest
            print(f"Đang cập nhật MC Video lên {lock['version']} từ {lock['source_repo']}...", flush=True)
        else:
            print("Phát hiện bộ khẩu hình Ditto chưa đầy đủ -> đang cài bổ sung Ditto cho MC Video...", flush=True)
    with tempfile.TemporaryDirectory(prefix="mc-video-install-") as temp:
        source = resolve_source(lock, Path(temp), allow_local_override=not args.update)
        source_manifest = {}
        manifest_path = source / "MC-VIDEO-MANIFEST.json"
        if manifest_path.is_file():
            source_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        copy_source(source, target)
    resolved_ver = str(source_manifest.get("version") or lock.get("version") or "")
    apply_module_overlays(target, resolved_ver, prefer_remote=bool(args.update))
    raw_editor = target / "raw-editor"
    oc_cfg_path = find_openclaw_config_optional()
    sync_raw_editor_env(target, oc_cfg_path, str(tg_opts.get("api_key") or ""))
    install_dependencies(raw_editor)
    stop_idle_editor(raw_editor)
    tg_res = None
    if oc_cfg_path:
        tg_res = merge_plugin_config(oc_cfg_path, target, lock, tg_opts=tg_opts)
    else:
        print(
            "[Lưu ý] Chưa tìm thấy openclaw.json trên máy — đã cài xong MC Video độc lập; "
            "plugin Telegram sẽ được gắn tự động sau khi cài Em Trợ Lý.",
            flush=True,
        )
    _write_app_ditto_ready_marker(target)
    (target / "mc-video.runtime.json").write_text(
        json.dumps(
            {
                "product": "mc-video",
                "version": lock["version"],
                "ditto_ready": True,
                "source_ref": source_manifest.get("source_commit") or lock.get("source_ref", ""),
                "source_tag": lock.get("source_tag", ""),
                "source_repo": lock.get("source_repo", ""),
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"MC Video đã cài tại {target}", flush=True)
    if (
        os.environ.get("EMTROLY_CALLER_SENDS_TG_NOTICE", "").strip() != "1"
        and os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() != "1"
    ):
        _notify_telegram_owners_direct(is_update=bool(args.update), tg_res=tg_res)
    if args.open and not args.no_open:
        start_editor(raw_editor)
    return 0


def _notify_telegram_owners_direct(*, is_update: bool = False, tg_res: dict | None = None) -> None:
    token = str((tg_res or {}).get("active_bot_token") or "").strip()
    owners: list[str] = list((tg_res or {}).get("owner_ids") or [])
    groups: list[str] = list((tg_res or {}).get("group_ids") or [])
    if not token or (not owners and not groups):
        cfg_path = find_openclaw_config_optional()
        if not cfg_path or not cfg_path.is_file():
            return
        oc_root = cfg_path.parent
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
            cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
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
        f'✅ Ứng dụng "Video Người Dẫn AI" trong Kho ứng dụng đã {verb}, xin mời sử dụng!\n\n'
        "👉 Anh/chị có thể gửi video tự quay hoặc nhắn mcvideo [chủ đề] để dựng video MC AI khẩu hình Ditto, phụ đề Karaoke & thẻ kính mờ ngay tại đây."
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
        print(f"MC Video lỗi: {exc}", file=sys.stderr)
        raise SystemExit(1)

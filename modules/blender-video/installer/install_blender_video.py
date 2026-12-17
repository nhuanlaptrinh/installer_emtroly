#!/usr/bin/env python3
from pathlib import Path
import argparse
import importlib.util
import json
import os
import re
import shutil


def _build_blender_routing_block(app_root: Path) -> str:
    app_str = str(app_root)
    return (
        "## Blender Video account routing\n\n"
        "This workspace is exclusively for the Telegram account `trolyblendervideo` (`@Blender_Alt_bot`).\n"
        "Every request to create, edit, render, or export a video in this account must use the local\n"
        f"Blender Video 3D Studio app at `{app_str}` (read `skills/blender-video/SKILL.md`).\n"
        "Never route a request to Video Ngắn AI, `video-creator`, `video-factory`, MC Video, or OpenMontage.\n"
        "For natural-language requests without attached footage (such as \"tạo video 3D...\"), run Turn 1 draft\n"
        "directly from the text topic (`cli.py --draft --prompt ...`) — NEVER block asking for source footage.\n"
        "When the user attaches or recently sent their own video/image, pass `--input-video` or `--input-image`.\n"
        "`/blendervideo`, `blendervideo`, and `vdblender` are direct commands.\n"
    )


def _sync_openclaw_workspaces(state_dir: Path, src_dir: Path, app_root: Path) -> None:
    if not state_dir.is_dir():
        return
    skill_src = src_dir / "skills" / "blender-video"
    if skill_src.is_dir():
        for ws_name in ("workspace", "workspace-blender-video"):
            ws_dir = state_dir / ws_name
            if ws_dir.is_dir() or ws_name == "workspace-blender-video":
                dest_skill = ws_dir / "skills" / "blender-video"
                dest_skill.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(skill_src, dest_skill, dirs_exist_ok=True)

    ded_agents = state_dir / "workspace-blender-video" / "AGENTS.md"
    routing_block = _build_blender_routing_block(app_root)
    if ded_agents.is_file():
        txt = ded_agents.read_text(encoding="utf-8")
        pattern = re.compile(
            r"## Blender Video account routing\s*\n.*?(?=\n## |\n<!-- |\Z)",
            flags=re.DOTALL,
        )
        if pattern.search(txt):
            updated = pattern.sub(lambda _: routing_block.rstrip(), txt, count=1)
        else:
            updated = routing_block + "\n" + txt
        if updated != txt:
            ded_agents.write_text(updated, encoding="utf-8")


def default_app_root(*, is_windows: bool | None = None) -> Path:
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    if win:
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        return base / "EmTroLy" / "Apps" / "blender-video"
    return Path.home() / ".local" / "share" / "installer_emtroly" / "apps" / "blender-video"


def discover_openclaw_states(*, is_windows: bool | None = None) -> list[Path]:
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    configured = os.environ.get("OPENCLAW_CONFIG_PATH", "").strip()
    if configured:
        return [Path(configured).expanduser().resolve().parent]
    raw_home = os.environ.get("USERPROFILE" if win else "HOME", "").strip()
    home = Path(raw_home).expanduser() if raw_home else Path.home()
    candidates = [
        home / "openclaw",
        *sorted(home.glob(".openclaw-member-*")),
        home / ".openclaw",
    ]
    states: list[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        if cand.is_dir():
            resolved = cand.resolve()
            if resolved not in seen:
                seen.add(resolved)
                states.append(resolved)
    if states:
        return states
    fallback = home / ("openclaw" if win else ".openclaw-member-emtroly")
    return [fallback]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target")
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--open-only", action="store_true")
    ap.add_argument("--configure-only", action="store_true")
    ap.add_argument("--sync-openclaw", action="store_true")
    ap.add_argument("--telegram-config", default="")
    ap.add_argument("--telegram-mode", default="")
    ap.add_argument("--bot-token", default="")
    ap.add_argument("--owner-ids", default="")
    ap.add_argument("--group-ids", default="")
    args = ap.parse_args()

    default_root = default_app_root()
    root = Path(args.target) if args.target else default_root
    src = Path(__file__).resolve().parents[1]

    if args.open_only and (root / "blender_app" / "cli.py").is_file():
        print(f"Blender Video ready at {root}")
        return

    root.mkdir(parents=True, exist_ok=True)

    for name in ("blender_app", "openclaw-plugin", "skills", "README.md", "module.json"):
        source = src / name
        dest = root / name
        if source.is_dir():
            shutil.copytree(source, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(source, dest)

    (root / "blender-video.runtime.json").write_text(
        json.dumps(
            {
                "product": "blender-video",
                "version": "2.0.0",
                "entrypoint": str(root / "blender_app" / "cli.py"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if args.bot_token:
        token_file = root / "telegram.token"
        token_file.write_text(args.bot_token.strip() + "\n", encoding="utf-8")
        try:
            token_file.chmod(0o600)
        except OSError:
            pass

    states = discover_openclaw_states()
    has_telegram_args = any(
        (args.telegram_config, args.telegram_mode, args.bot_token, args.owner_ids, args.group_ids)
    )
    is_default_target = not args.target or root.resolve() == default_root.resolve()

    if has_telegram_args:
        access = src.parent / "video_telegram_access.py"
        if access.is_file():
            spec = importlib.util.spec_from_file_location("emtroly_video_telegram_access", access)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for state in states:
                mod.apply_video_app_telegram_config(
                    state_dir=state,
                    app_id="blender-video",
                    requested_mode=args.telegram_mode,
                    bot_token=args.bot_token,
                    owner_ids=args.owner_ids,
                    group_ids=args.group_ids,
                    account_id_override="trolyblendervideo",
                    agent_id_override="blender-video-creator",
                    plugin_dir=root / "openclaw-plugin",
                    plugin_extra_config={"blenderVideoDir": str(root)},
                    prepend_plugin_path=True,
                    preserve_saved_when_unspecified=False,
                )

    if args.sync_openclaw or has_telegram_args or is_default_target:
        for state in states:
            _sync_openclaw_workspaces(state_dir=state, src_dir=src, app_root=root)

    print(f"Installed Blender Video to {root}")


if __name__ == "__main__":
    main()

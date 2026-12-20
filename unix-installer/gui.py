"""Desktop entry point for the official macOS and Linux installer (Em Trợ Lý).

Designed to match the Windows WPF installer layout (Left Sidebar + Top Header +
Update Banner + Scrollable Content + Sticky Bottom Bar + Rich Diagnostics &
One-Click Copy/Fix for Codex CLI).
"""

from datetime import datetime
import json
import os
from pathlib import Path
import platform
import queue
import re
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import python_exec
import store_env


def run_helper():
    from python_exec import restore_library_path

    restore_library_path(os.environ)
    script = Path(sys.argv[2]).resolve(strict=True)
    sys.argv = [str(script), *sys.argv[3:]]
    sys.path.insert(0, str(script.parent))
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--run-python-script":
    run_helper()
    raise SystemExit(0)


ANSI_PATTERN = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]|\x1B\][^\x07]*(\x07|\x1B\\)")
SECRET_TOKEN_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{12,}"),
)

INSTALL_STEPS = (
    (1, "Bước 1 · Kiểm tra máy, API & Bot Telegram"),
    (2, "Bước 2 · Ưu tiên cài Codex CLI → Antigravity IDE → Codex Extension"),
    (3, "Bước 3 · Chuẩn bị môi trường (Node.js, Python, FFmpeg)"),
    (4, "Bước 4 · Cài OpenClaw, tạo ảnh, kỹ năng văn phòng & Gateway"),
    (5, "Bước 5 · Cài đặt Zalo cá nhân & lệnh /zaloqr, /zalostatus"),
)


def strip_ansi(text, secret=""):
    cleaned = ANSI_PATTERN.sub("", text or "")
    if secret and len(secret) >= 6:
        cleaned = cleaned.replace(secret, "[ĐÃ ẨN KHÓA BÍ MẬT]")
    return cleaned


def scrub_all_secrets(text, secrets=()):
    cleaned = strip_ansi(str(text or ""))
    for sec in secrets or ():
        s_val = str(sec or "").strip()
        if len(s_val) >= 6:
            cleaned = cleaned.replace(s_val, "[ĐÃ ẨN KHÓA BÍ MẬT]")
    cleaned = SECRET_TOKEN_PATTERNS[0].sub("[ĐÃ ẨN API KEY]", cleaned)
    cleaned = SECRET_TOKEN_PATTERNS[1].sub("[ĐÃ ẨN BOT TOKEN]", cleaned)
    cleaned = SECRET_TOKEN_PATTERNS[2].sub(r"\1[ĐÃ ẨN TOKEN]", cleaned)
    return cleaned


def infer_install_stage(progress_text: str, current_step: int = 1) -> tuple[int, str, int, bool]:
    low = (progress_text or "").lower()
    is_heal = any(k in low for k in ("tự sửa", "auto-heal", "chẩn đoán", "đang sửa"))
    step = max(1, min(5, int(current_step or 1)))
    pct = {1: 12, 2: 30, 3: 52, 4: 74, 5: 92}.get(step, 15)

    if any(k in low for k in ("systemd --user", "linux-user-service", "systemd user")):
        step, pct = 1, 12
    elif any(k in low for k in ("zalo", "/zaloqr", "zalouser")):
        step, pct = 5, 90
    elif any(k in low for k in ("hoàn tất", "sẵn sàng")):
        step, pct = 5, 100
    elif any(k in low for k in ("openclaw", "tạo trợ lý", "skill", "kỹ năng", "gateway", "module", "dịch vụ")):
        step = max(step, 4)
        pct = 82 if "gateway" in low else (76 if ("skill" in low or "kỹ năng" in low) else 68)
    elif any(k in low for k in ("python", "ffmpeg", "môi trường")):
        step = max(step, 3)
        pct = 58 if "ffmpeg" in low else 50
    elif any(k in low for k in ("codex", "antigravity", "extension", "ide")):
        if not is_heal:
            step = max(step, 2)
            pct = 38 if ("antigravity" in low or "extension" in low) else 26
    elif "node.js" in low:
        step = max(step, 2)
        pct = 20
    elif any(k in low for k in ("systemd", "telegram", "nhà cung cấp ai", "kiểm tra")):
        step, pct = 1, 12

    stage_label = dict(INSTALL_STEPS).get(step, INSTALL_STEPS[0][1])
    return step, stage_label, pct, is_heal


def build_codex_fix_prompt(stage_label: str, summary: str, error_code: str = "") -> str:
    code_part = f" - mã: {error_code}" if error_code else ""
    clean_sum = (summary or "Lỗi cài đặt chưa rõ nguyên nhân").strip()
    return (
        f"Hãy kiểm tra và khắc phục sự cố sau trên máy Linux/macOS giúp tôi "
        f"({stage_label}{code_part}): {clean_sum}. "
        "Kiểm tra nhật ký/thư mục cài đặt, sửa nguyên nhân gốc rễ, xác minh lại và tóm tắt ngắn gọn kết quả."
    )


def build_codex_error_report(
    stage_label: str,
    summary: str,
    *,
    error_code: str = "",
    technical_lines=(),
    secrets=(),
    kind_label: str = "Hạng mục thực hiện",
    os_label: str = "",
) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe_summary = scrub_all_secrets(summary, secrets).strip() or "Quá trình cài đặt gặp sự cố."
    safe_stage = scrub_all_secrets(stage_label, secrets).strip() or "Cài đặt Em Trợ Lý"
    safe_code = scrub_all_secrets(error_code, secrets).strip()
    os_text = os_label or f"{platform.system()} {platform.release()} ({platform.machine()})"

    lines = [
        f"Thời điểm ghi nhận : {ts}",
        f"Hệ điều hành       : {os_text}",
        f"{kind_label:<19}: {safe_stage}",
    ]
    if safe_code:
        lines.append(f"Mã chẩn đoán       : {safe_code}")
    lines.append(f"Tóm tắt thông báo  : {safe_summary}")

    clean_tech = [scrub_all_secrets(str(ln), secrets).rstrip() for ln in (technical_lines or ()) if str(ln).strip()]
    if clean_tech:
        lines.append("")
        lines.append("--- Nhật ký kỹ thuật chi tiết (đã ẩn mã bí mật) ---")
        lines.extend(clean_tech[-45:])

    lines.append("")
    lines.append("--- Yêu cầu gợi ý gửi cho Codex CLI ---")
    lines.append(build_codex_fix_prompt(safe_stage, safe_summary, safe_code))
    return "\n".join(lines)


def find_codex_binary():
    try:
        import codex_setup

        found = codex_setup.find_codex_binary()
        if found:
            return found
    except Exception:
        pass
    binary = shutil.which("codex")
    if binary:
        return Path(binary)
    home = Path.home()
    for base in (
        home / ".antigravity/extensions",
        home / ".vscode/extensions",
    ):
        if not base.is_dir():
            continue
        for candidate in sorted(base.glob("openai.chatgpt-*/bin/*/codex"), reverse=True):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_installed_instance_root(preferred_member="emtroly"):
    home = Path.home()
    preferred = home / f".openclaw-member-{preferred_member}"
    if (preferred / "openclaw.json").is_file():
        return preferred
    for candidate in sorted(home.glob(".openclaw-member-*")):
        if (candidate / "openclaw.json").is_file():
            return candidate
    if (home / "openclaw/openclaw.json").is_file():
        return home / "openclaw"
    if (home / ".openclaw/openclaw.json").is_file():
        return home / ".openclaw"
    return None


def find_openclaw_cli_entry(inst_root):
    import runtime
    return runtime.find_cli_entry(inst_root)


def find_node_binary():
    home = Path.home()
    dep_root = home / ".local/share/installer_emtroly/dependencies"
    if dep_root.is_dir():
        for cand in sorted(dep_root.glob("node-v*/bin/node"), reverse=True):
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
    which_node = shutil.which("node")
    return Path(which_node) if which_node else None


def default_workspace_dir():
    inst = find_installed_instance_root()
    if inst:
        return str(inst)
    home = Path.home()
    for candidate in sorted(home.glob(".openclaw-member-*")):
        if candidate.is_dir():
            return str(candidate)
    if (home / "openclaw").is_dir():
        return str(home / "openclaw")
    return str(home)


def pick_uniform_font_family(available_families):
    available = {name.lower(): name for name in available_families}
    for preferred in ("Segoe UI", "SF Pro Text", "Helvetica Neue", "Ubuntu", "Inter", "DejaVu Sans", "Arial"):
        match = available.get(preferred.lower())
        if match:
            return match
    return "TkDefaultFont"


def read_installer_version(source: Path) -> str:
    manifest = source / "MANIFEST.txt"
    if manifest.is_file():
        for line in manifest.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("installer_version="):
                return line.split("=", 1)[1].strip()
    return "2026.12.20.5"


def _open_path_in_os(target: Path) -> None:
    try:
        if platform.system() == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except OSError:
        pass


def main():
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, messagebox, ttk
    import webbrowser

    import codex_setup
    import license_gate
    import provider
    import python_runtime
    import runner
    import service
    import settings
    import telegram
    import uninstaller
    import updater

    source = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)).resolve(strict=True)
    app_ver = read_installer_version(source)

    events = queue.Queue()
    codex_events = queue.Queue()
    qr_events = queue.Queue()
    update_events = queue.Queue()

    # App runtime states
    state = {
        "busy": False,
        "codex_busy": False,
        "codex_proc": None,
        "qr_proc": None,
        "qr_stop": threading.Event(),
        "active_view": "setup",
        "installed_mode": False,
        "setup_mode": "full",  # "full" | "dev3"
        "manage_edit": False,
        "zalo_connected": False,
        "current_step": 1,
        "install_logs": [],
        "mod_logs": [],
        "last_error_report": "",
        "last_error_summary": "",
        "last_error_stage": "",
        "last_error_code": "",
        "last_mod_selected": [],
    }
    update_state = {"checking": False, "downloading": False, "info": None}

    # Color Palette (Exact Windows WPF tokens)
    C_CANVAS = "#F1F5F9"
    C_CARD = "#FFFFFF"
    C_SUBTLE = "#F8FAFC"
    C_INFO = "#EFF6FF"
    C_INFO_BD = "#BFDBFE"
    C_INFO_HL = "#93C5FD"
    C_SUCCESS = "#ECFDF5"
    C_SUCCESS_BD = "#A7F3D0"
    C_SUCCESS_TXT = "#065F46"
    C_SUCCESS_DOT = "#059669"
    C_WARN = "#FFFBEB"
    C_WARN_BD = "#FDE68A"
    C_WARN_TXT = "#B45309"
    C_WARN_DOT = "#D97706"
    C_DANGER = "#FEF2F2"
    C_DANGER_BD = "#FCA5A5"
    C_DANGER_LT = "#FECACA"
    C_DANGER_BG2 = "#FFF8F8"
    C_DANGER_TXT = "#991B1B"
    C_DANGER_BTN = "#DC2626"
    C_DANGER_HOV = "#B91C1C"
    C_PRIMARY = "#2563EB"
    C_PRIMARY_HOV = "#1D4ED8"
    C_BORDER = "#E2E8F0"
    C_INPUT_BD = "#CBD5E1"
    C_TEXT = "#0F172A"
    C_TEXT2 = "#334155"
    C_SUB = "#64748B"
    C_MUTED = "#94A3B8"

    window = tk.Tk()
    window.title(f"Em Trợ Lý v{app_ver} - Cài đặt")
    sw = max(window.winfo_screenwidth(), 1024)
    sh = max(window.winfo_screenheight(), 740)
    win_w = min(1100, sw - 40)
    win_h = min(820, sh - 60)
    pos_x = max(0, (sw - win_w) // 2)
    pos_y = max(0, (sh - win_h) // 2)
    window.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    window.minsize(min(1020, sw - 40), min(720, sh - 60))
    window.configure(bg=C_CANVAS)

    family = pick_uniform_font_family(tkfont.families(window))
    font_h1 = (family, 14, "bold")
    font_brand = (family, 12, "bold")
    font_section = (family, 11, "bold")
    font_bold = (family, 10, "bold")
    font_regular = (family, 10)
    font_small = (family, 9)
    font_small_b = (family, 9, "bold")
    font_micro = (family, 8, "bold")
    font_mono = ("DejaVu Sans Mono" if "DejaVu Sans Mono" in tkfont.families(window) else "Courier", 9)

    window.option_add("*Font", font_regular)

    style = ttk.Style(window)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("TFrame", background=C_CARD)
    style.configure("Canvas.TFrame", background=C_CANVAS)
    style.configure("Card.TFrame", background=C_CARD)
    style.configure("Subtle.TFrame", background=C_SUBTLE)
    style.configure("Info.TFrame", background=C_INFO)
    style.configure("TLabel", background=C_CARD, foreground=C_TEXT, font=font_regular)
    style.configure("Canvas.TLabel", background=C_CANVAS, foreground=C_TEXT, font=font_regular)
    style.configure("Hint.TLabel", background=C_CARD, foreground=C_SUB, font=font_small)
    style.configure("Section.TLabel", background=C_CARD, foreground=C_TEXT, font=font_section)
    style.configure("Bold.TLabel", background=C_CARD, foreground=C_TEXT, font=font_bold)
    style.configure("TCheckbutton", background=C_CARD, foreground=C_TEXT, font=font_regular)
    style.configure("Subtle.TCheckbutton", background=C_SUBTLE, foreground=C_TEXT, font=font_regular)
    style.configure("Warn.TCheckbutton", background=C_WARN, foreground=C_TEXT, font=font_regular)
    style.configure("TRadiobutton", background=C_CARD, foreground=C_TEXT, font=font_regular)
    style.configure("TEntry", fieldbackground="#FFFFFF", foreground=C_TEXT, bordercolor=C_INPUT_BD, padding=6)
    style.configure("TCombobox", fieldbackground="#FFFFFF", foreground=C_TEXT, bordercolor=C_INPUT_BD, padding=5)

    # 5 Windows button variants
    style.configure(
        "Primary.TButton",
        background=C_PRIMARY,
        foreground="#FFFFFF",
        borderwidth=0,
        focusthickness=0,
        padding=(14, 7),
        font=font_bold,
    )
    style.map(
        "Primary.TButton",
        background=[("disabled", C_MUTED), ("active", C_PRIMARY_HOV), ("pressed", C_PRIMARY_HOV)],
        foreground=[("disabled", "#F8FAFC"), ("active", "#FFFFFF")],
    )
    style.configure(
        "Secondary.TButton",
        background="#FFFFFF",
        foreground="#1E293B",
        bordercolor=C_INPUT_BD,
        lightcolor="#FFFFFF",
        darkcolor="#FFFFFF",
        borderwidth=1,
        focusthickness=0,
        padding=(12, 7),
        font=font_small_b,
    )
    style.map("Secondary.TButton", background=[("active", C_SUBTLE), ("disabled", C_SUBTLE)], foreground=[("disabled", C_MUTED)])

    style.configure(
        "SoftAccent.TButton",
        background=C_INFO,
        foreground=C_PRIMARY,
        bordercolor=C_INFO_BD,
        lightcolor=C_INFO,
        darkcolor=C_INFO,
        borderwidth=1,
        focusthickness=0,
        padding=(12, 7),
        font=font_small_b,
    )
    style.map("SoftAccent.TButton", background=[("active", "#DBEAFE"), ("disabled", C_SUBTLE)], foreground=[("disabled", C_MUTED)])

    style.configure(
        "SoftDanger.TButton",
        background=C_DANGER,
        foreground=C_DANGER_BTN,
        bordercolor=C_DANGER_LT,
        lightcolor=C_DANGER,
        darkcolor=C_DANGER,
        borderwidth=1,
        focusthickness=0,
        padding=(12, 7),
        font=font_small_b,
    )
    style.map("SoftDanger.TButton", background=[("active", "#FEE2E2"), ("disabled", C_SUBTLE)], foreground=[("disabled", C_MUTED)])

    style.configure(
        "Danger.TButton",
        background=C_DANGER_BTN,
        foreground="#FFFFFF",
        borderwidth=0,
        focusthickness=0,
        padding=(14, 7),
        font=font_bold,
    )
    style.map("Danger.TButton", background=[("active", C_DANGER_HOV), ("disabled", C_MUTED)])

    style.configure("Blue.Horizontal.TProgressbar", troughcolor="#DBEAFE", background=C_PRIMARY, thickness=10, borderwidth=0)
    style.configure("Green.Horizontal.TProgressbar", troughcolor="#D1FAE5", background=C_SUCCESS_DOT, thickness=10, borderwidth=0)
    style.configure("Red.Horizontal.TProgressbar", troughcolor="#FEE2E2", background=C_DANGER_BTN, thickness=10, borderwidth=0)

    # Load alt.png logo
    logo_img = None
    logo_path = source / "alt.png"
    if logo_path.is_file():
        try:
            raw_logo = tk.PhotoImage(file=str(logo_path))
            window.iconphoto(True, raw_logo)
            factor = max(1, int(round(raw_logo.height() / 36)))
            logo_img = raw_logo.subsample(factor, factor) if factor > 1 else raw_logo
        except tk.TclError:
            logo_img = None

    # Helper UI builders
    def make_card(parent, *, bg=C_CARD, border=C_BORDER, bd=1, pad_x=18, pad_y=14):
        outer = tk.Frame(parent, bg=bg, highlightbackground=border, highlightcolor=border, highlightthickness=bd)
        inner = tk.Frame(outer, bg=bg, padx=pad_x, pady=pad_y)
        inner.pack(fill="both", expand=True)
        return outer, inner

    def bind_mousewheel(canvas):
        def _on_wheel(event):
            if getattr(event, "num", None) == 4:
                canvas.yview_scroll(-3, "units")
            elif getattr(event, "num", None) == 5:
                canvas.yview_scroll(3, "units")
            elif getattr(event, "delta", 0):
                step = -1 if event.delta > 0 else 1
                canvas.yview_scroll(step * 3, "units")

        def _enter(_e):
            window.bind_all("<MouseWheel>", _on_wheel)
            window.bind_all("<Button-4>", _on_wheel)
            window.bind_all("<Button-5>", _on_wheel)

        def _leave(_e):
            window.unbind_all("<MouseWheel>")
            window.unbind_all("<Button-4>")
            window.unbind_all("<Button-5>")

        canvas.bind("<Enter>", _enter)
        canvas.bind("<Leave>", _leave)

    def make_scrollable_view(parent, *, bg=C_CANVAS):
        wrap = tk.Frame(parent, bg=bg)
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        canvas = tk.Canvas(wrap, bg=bg, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        body = tk.Frame(canvas, bg=bg, padx=20, pady=14)
        body.columnconfigure(0, weight=1)
        win_id = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        def _sync_width(e):
            canvas.itemconfigure(win_id, width=e.width)

        def _sync_region(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        canvas.bind("<Configure>", _sync_width)
        body.bind("<Configure>", _sync_region)
        bind_mousewheel(canvas)
        return wrap, canvas, body

    def copy_to_clipboard(text: str) -> None:
        window.clipboard_clear()
        window.clipboard_append(text or "")
        window.update_idletasks()

    # =========================================================================
    # ROOT 2-COLUMN LAYOUT: LEFT SIDEBAR (238px) + RIGHT WORKSPACE
    # =========================================================================
    window.columnconfigure(0, weight=0, minsize=242)
    window.columnconfigure(1, weight=1)
    window.rowconfigure(0, weight=1)

    sidebar = tk.Frame(window, bg=C_CARD, width=242, highlightbackground=C_BORDER, highlightthickness=1)
    sidebar.grid(row=0, column=0, sticky="nsew")
    sidebar.grid_propagate(False)
    sidebar.columnconfigure(0, weight=1)
    sidebar.rowconfigure(2, weight=1)

    right_col = tk.Frame(window, bg=C_CANVAS)
    right_col.grid(row=0, column=1, sticky="nsew")
    right_col.columnconfigure(0, weight=1)
    right_col.rowconfigure(2, weight=1)

    # -------------------------------------------------------------------------
    # LEFT SIDEBAR: BRAND CARD + 2-GROUP NAVIGATION + UNIFIED FOOTER CARD
    # -------------------------------------------------------------------------
    brand_outer = tk.Frame(sidebar, bg=C_CARD, highlightbackground=C_INPUT_BD, highlightthickness=1)
    brand_outer.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 10))
    brand_outer.columnconfigure(0, weight=1)
    brand_top = tk.Frame(brand_outer, bg=C_CARD, padx=10, pady=10)
    brand_top.grid(row=0, column=0, sticky="ew")
    if logo_img is not None:
        tk.Label(brand_top, image=logo_img, bg=C_CARD).pack(anchor="center")
    else:
        tk.Label(brand_top, text="ANH LẬP TRÌNH", font=font_brand, bg=C_CARD, fg=C_TEXT).pack(anchor="center")
    tk.Frame(brand_outer, bg=C_BORDER, height=1).grid(row=1, column=0, sticky="ew")
    brand_bot = tk.Frame(brand_outer, bg=C_SUBTLE, padx=10, pady=8)
    brand_bot.grid(row=2, column=0, sticky="ew")
    brand_bot.columnconfigure(0, weight=1)
    b_row1 = tk.Frame(brand_bot, bg=C_SUBTLE)
    b_row1.grid(row=0, column=0, sticky="ew")
    tk.Label(b_row1, text="Em Trợ Lý", font=font_brand, bg=C_SUBTLE, fg=C_TEXT).pack(side="left")
    tk.Label(
        b_row1,
        text="AI SUITE",
        font=font_micro,
        bg=C_INFO,
        fg=C_PRIMARY_HOV,
        padx=6,
        pady=1,
        highlightbackground=C_INFO_BD,
        highlightthickness=1,
    ).pack(side="right")
    tk.Label(brand_bot, text="Telegram · Zalo · Codex CLI", font=font_small, bg=C_SUBTLE, fg=C_SUB).grid(
        row=1, column=0, sticky="w", pady=(2, 0)
    )

    nav_container = tk.Frame(sidebar, bg=C_CARD)
    nav_container.grid(row=1, column=0, sticky="new", padx=8)
    nav_container.columnconfigure(0, weight=1)

    nav_items: dict[str, dict] = {}

    def _add_nav_group(title_text: str, pad_top: int = 4):
        if pad_top > 4:
            tk.Frame(nav_container, bg=C_CANVAS, height=1).pack(fill="x", padx=6, pady=(8, 6))
        tk.Label(nav_container, text=title_text, font=font_micro, bg=C_CARD, fg=C_MUTED, anchor="w").pack(
            fill="x", padx=10, pady=(pad_top, 4)
        )

    def _add_nav_item(key: str, label_text: str, icon_txt: str, *, badge_text: str = "", badge_bg: str = C_INFO, badge_fg: str = C_PRIMARY_HOV):
        row_f = tk.Frame(nav_container, bg=C_CARD, cursor="hand2")
        row_f.pack(fill="x", pady=1)
        bar = tk.Frame(row_f, bg=C_CARD, width=4)
        bar.pack(side="left", fill="y", pady=5)
        inner = tk.Frame(row_f, bg=C_CARD, padx=8, pady=7)
        inner.pack(side="left", fill="both", expand=True)
        ico = tk.Label(inner, text=icon_txt, font=font_regular, bg=C_CARD, fg=C_SUB, width=2, anchor="w")
        ico.pack(side="left")
        lbl_var = tk.StringVar(value=label_text)
        lbl = tk.Label(inner, textvariable=lbl_var, font=font_regular, bg=C_CARD, fg=C_TEXT2, anchor="w")
        lbl.pack(side="left", fill="x", expand=True)
        badge = None
        if badge_text:
            badge = tk.Label(inner, text=badge_text, font=font_micro, bg=badge_bg, fg=badge_fg, padx=5, pady=1)
            badge.pack(side="right", padx=(4, 0))

        def _click(_e=None):
            if state["busy"] and key not in ("progress", "modular"):
                return
            navigate(key)

        for w in (row_f, bar, inner, ico, lbl, *([badge] if badge else [])):
            w.bind("<Button-1>", _click)

        nav_items[key] = {
            "row": row_f,
            "bar": bar,
            "inner": inner,
            "ico": ico,
            "lbl": lbl,
            "var": lbl_var,
        }

    _add_nav_group("TRIỂN KHAI & QUẢN LÝ", pad_top=2)
    _add_nav_item("home", "Cài đặt nhanh", "⌂")
    _add_nav_item("modular", "Cài từng phần (Lõi)", "☰")
    _add_nav_item("store", "Kho ứng dụng", "⊞", badge_text="MỚI", badge_bg="#DBEAFE", badge_fg=C_PRIMARY_HOV)
    _add_nav_item("skills", "Kho Skill", "⚡", badge_text="1 CHẠM", badge_bg="#DCFCE7", badge_fg="#047857")
    _add_nav_item("progress", "Tiến trình cài đặt", "✓")

    _add_nav_group("CÔNG CỤ & HỆ THỐNG", pad_top=8)
    _add_nav_item("codex", "Công cụ Codex CLI", ">_")
    _add_nav_item("diag", "Hệ thống & Hỗ trợ", "⚙")

    # Sidebar bottom unified status & license card
    sb_foot = tk.Frame(sidebar, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1, padx=10, pady=9)
    sb_foot.grid(row=3, column=0, sticky="sew", padx=12, pady=(8, 12))
    sb_foot.columnconfigure(0, weight=1)

    sb_lic_row = tk.Frame(sb_foot, bg=C_SUBTLE)
    sb_lic_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
    tk.Label(sb_lic_row, text="●", font=font_small, bg=C_SUBTLE, fg="#10B981").pack(side="left", padx=(0, 4))
    sb_lic_lbl = tk.Label(sb_lic_row, text="Bản quyền: OK", font=font_small_b, bg=C_SUBTLE, fg=C_TEXT2)
    sb_lic_lbl.pack(side="left")
    signout_lic_btn = tk.Label(sb_lic_row, text="Thoát", font=font_small_b, bg=C_SUBTLE, fg=C_DANGER_BTN, cursor="hand2")
    signout_lic_btn.pack(side="right")

    sb_inst_row = tk.Frame(sb_foot, bg=C_SUBTLE)
    sb_inst_row.grid(row=1, column=0, sticky="ew", pady=(0, 4))
    sb_inst_dot = tk.Label(sb_inst_row, text="●", font=font_small, bg=C_SUBTLE, fg=C_MUTED)
    sb_inst_dot.pack(side="left", padx=(0, 4))
    sb_inst_var = tk.StringVar(value="Chưa cài đặt")
    sb_inst_lbl = tk.Label(sb_inst_row, textvariable=sb_inst_var, font=font_small, bg=C_SUBTLE, fg=C_SUB)
    sb_inst_lbl.pack(side="left")

    sb_zalo_pill = tk.Label(
        sb_foot,
        text="● Zalo: Chưa kết nối",
        font=font_small_b,
        bg=C_WARN,
        fg=C_WARN_TXT,
        padx=8,
        pady=3,
        anchor="w",
        cursor="hand2",
        highlightbackground=C_WARN_BD,
        highlightthickness=1,
    )
    sb_zalo_pill.grid(row=2, column=0, sticky="ew", pady=(2, 6))
    sb_zalo_pill.grid_remove()

    tk.Frame(sb_foot, bg=C_BORDER, height=1).grid(row=3, column=0, sticky="ew", pady=(2, 6))
    sb_ver_row = tk.Frame(sb_foot, bg=C_SUBTLE)
    sb_ver_row.grid(row=4, column=0, sticky="ew")
    tk.Label(sb_ver_row, text=f"v{app_ver}", font=font_small, bg=C_SUBTLE, fg=C_SUB).pack(side="left")
    sb_upd_link = tk.Label(sb_ver_row, text="Cập nhật", font=font_small_b, bg=C_SUBTLE, fg=C_PRIMARY, cursor="hand2")
    sb_upd_link.pack(side="right")

    # -------------------------------------------------------------------------
    # RIGHT WORKSPACE BAND 1: SLIM TOP HEADER BAR
    # -------------------------------------------------------------------------
    top_header = tk.Frame(right_col, bg=C_CARD, padx=20, pady=10, highlightbackground=C_BORDER, highlightthickness=1)
    top_header.grid(row=0, column=0, sticky="ew")
    top_header.columnconfigure(0, weight=1)

    hdr_title_var = tk.StringVar(value="Cài đặt nhanh trọn gói A–Z")
    hdr_sub_var = tk.StringVar(value=f"v{app_ver} (Linux & macOS) · Ưu tiên cài Codex CLI → Antigravity → OpenClaw & Zalo")
    tk.Label(top_header, textvariable=hdr_title_var, font=font_h1, bg=C_CARD, fg=C_TEXT, anchor="w").grid(
        row=0, column=0, sticky="ew"
    )
    tk.Label(top_header, textvariable=hdr_sub_var, font=font_small, bg=C_CARD, fg=C_SUB, anchor="w").grid(
        row=1, column=0, sticky="ew", pady=(1, 0)
    )

    header_actions = tk.Frame(top_header, bg=C_CARD)
    header_actions.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))

    header_zalo_badge = tk.Label(
        header_actions,
        text="✓ Đã kết nối Zalo",
        font=font_small_b,
        bg=C_SUCCESS,
        fg=C_SUCCESS_TXT,
        padx=10,
        pady=5,
        cursor="hand2",
        highlightbackground="#6EE7B7",
        highlightthickness=1,
    )

    already_installed_hdr_btn = ttk.Button(header_actions, text="✓ Đã Cài Em Trợ Lý", style="SoftAccent.TButton")
    already_installed_hdr_btn.pack(side="left", padx=(0, 8))

    update_hdr_btn = ttk.Button(header_actions, text="↻ Kiểm tra cập nhật", style="Secondary.TButton")
    update_hdr_btn.pack(side="left")

    # -------------------------------------------------------------------------
    # RIGHT WORKSPACE BAND 2: COLLAPSIBLE UPDATE NOTIFICATION BANNER
    # -------------------------------------------------------------------------
    update_banner = tk.Frame(right_col, bg=C_INFO, highlightbackground=C_INFO_HL, highlightthickness=1, padx=20, pady=8)
    update_banner.grid(row=1, column=0, sticky="ew")
    update_banner.columnconfigure(1, weight=1)
    update_banner.grid_remove()

    update_pill_var = tk.StringVar(value="BẢN MỚI")
    tk.Label(update_banner, textvariable=update_pill_var, font=font_micro, bg=C_PRIMARY, fg="#FFFFFF", padx=8, pady=3).grid(
        row=0, column=0, sticky="w", padx=(0, 10)
    )
    update_banner_var = tk.StringVar(value="")
    tk.Label(
        update_banner,
        textvariable=update_banner_var,
        font=font_small_b,
        bg=C_INFO,
        fg="#1E3A8A",
        anchor="w",
        justify="left",
        wraplength=500,
    ).grid(row=0, column=1, sticky="ew")
    upd_btns_row = tk.Frame(update_banner, bg=C_INFO)
    upd_btns_row.grid(row=0, column=2, sticky="e", padx=(10, 0))
    update_gh_btn = ttk.Button(upd_btns_row, text="Xem GitHub", style="Secondary.TButton")
    update_gh_btn.pack(side="left", padx=(0, 6))
    update_now_btn = ttk.Button(upd_btns_row, text="↑ Cập nhật ngay", style="Primary.TButton")
    update_now_btn.pack(side="left", padx=(0, 6))
    update_dismiss_btn = ttk.Button(upd_btns_row, text="Để sau", style="Secondary.TButton")
    update_dismiss_btn.pack(side="left")

    # -------------------------------------------------------------------------
    # RIGHT WORKSPACE BAND 3: CENTER CONTENT STACK
    # -------------------------------------------------------------------------
    content_stack = tk.Frame(right_col, bg=C_CANVAS)
    content_stack.grid(row=2, column=0, sticky="nsew")
    content_stack.columnconfigure(0, weight=1)
    content_stack.rowconfigure(0, weight=1)

    # -------------------------------------------------------------------------
    # RIGHT WORKSPACE BAND 4: STICKY BOTTOM ACTION BAR
    # -------------------------------------------------------------------------
    bottom_bar = tk.Frame(right_col, bg=C_CARD, padx=20, pady=10, highlightbackground=C_BORDER, highlightthickness=1)
    bottom_bar.grid(row=3, column=0, sticky="ew")
    bottom_bar.columnconfigure(0, weight=1)

    footer_hint_var = tk.StringVar(
        value="Telegram tùy chọn — có thể bỏ trống. Luôn ưu tiên cài Codex CLI trước để tự sửa lỗi."
    )
    tk.Label(bottom_bar, textvariable=footer_hint_var, font=font_small, bg=C_CARD, fg=C_SUB, anchor="w").grid(
        row=0, column=0, sticky="ew", padx=(0, 12)
    )
    footer_btns = tk.Frame(bottom_bar, bg=C_CARD)
    footer_btns.grid(row=0, column=1, sticky="e")

    stop_task_btn = ttk.Button(footer_btns, text="Dừng lại", style="SoftDanger.TButton")
    exit_btn = ttk.Button(footer_btns, text="Thoát", style="Secondary.TButton")
    exit_btn.pack(side="left", padx=(0, 8))
    primary_action_btn = ttk.Button(footer_btns, text="Cài đặt trọn gói A–Z", style="Primary.TButton")
    primary_action_btn.pack(side="left")

    # =========================================================================
    # SHARED FORM VARIABLES
    # =========================================================================
    variables: dict[str, tk.StringVar] = {
        "member": tk.StringVar(value="emtroly"),
        "assistant_name": tk.StringVar(value="Em Trợ Lý"),
        "telegram_token": tk.StringVar(value=""),
        "ai_api_key": tk.StringVar(value=""),
        "owner_ids": tk.StringVar(value=""),
        "qr_owner_id": tk.StringVar(value=""),
        "group_id": tk.StringVar(value=""),
        "base_url": tk.StringVar(value="https://codex.anhlaptrinh.vn/v1"),
        "model": tk.StringVar(value="gpt-6.2-sol"),
        "gateway_port": tk.StringVar(value="0"),
        "gateway_token": tk.StringVar(value="emtroly"),
        "audience": tk.StringVar(value=""),
        "addressing": tk.StringVar(value=""),
        "style": tk.StringVar(value=""),
    }
    secret_entries: list[ttk.Entry] = []
    show_secrets_var = tk.BooleanVar(value=False)
    zalo_var = tk.BooleanVar(value=True)
    skip_editor_var = tk.BooleanVar(value=False)
    consent = tk.BooleanVar(value=True)

    # =========================================================================
    # VIEW 1: SETUP FORM (ZERO-SCROLL UNIFIED SETUP + MANAGE HOT-EDIT)
    # =========================================================================
    view_setup, setup_canvas, setup_body = make_scrollable_view(content_stack)

    # Optional saved draft banner
    draft_banner = tk.Frame(setup_body, bg=C_INFO, highlightbackground=C_INFO_BD, highlightthickness=1, padx=14, pady=8)
    draft_banner.columnconfigure(0, weight=1)
    draft_banner_var = tk.StringVar(value="✓ Đã tự động điền lại các thông số bạn đã nhập ở lần trước (lưu mã hóa trên máy).")
    tk.Label(draft_banner, textvariable=draft_banner_var, font=font_small_b, bg=C_INFO, fg="#1E3A8A", anchor="w").grid(
        row=0, column=0, sticky="ew"
    )
    clear_draft_btn = ttk.Button(draft_banner, text="Xóa thông số đã lưu", style="Secondary.TButton")
    clear_draft_btn.grid(row=0, column=1, sticky="e", padx=(10, 0))

    # Optional Manage Edit banner
    manage_edit_banner = tk.Frame(setup_body, bg=C_SUCCESS, highlightbackground=C_SUCCESS_BD, highlightthickness=1, padx=14, pady=9)
    manage_edit_banner.columnconfigure(0, weight=1)
    tk.Label(
        manage_edit_banner,
        text="✓ Chế độ cấu hình nhanh: chỉnh sửa thông tin trợ lý đang chạy (để trống ô Token/API Key nếu muốn giữ nguyên mã cũ).",
        font=font_small_b,
        bg=C_SUCCESS,
        fg=C_SUCCESS_TXT,
        anchor="w",
        wraplength=760,
    ).grid(row=0, column=0, sticky="ew")

    # STEP 1 CARD: 3-COLUMN COMBO PICKER
    step1_outer, step1_inner = make_card(setup_body, pad_x=18, pad_y=14)
    step1_outer.grid(row=1, column=0, sticky="ew", pady=(0, 12))
    step1_inner.columnconfigure(0, weight=1)

    s1_hdr = tk.Frame(step1_inner, bg=C_CARD)
    s1_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    tk.Label(s1_hdr, text="Bước 1 · Chọn gói cài đặt 1 chạm", font=font_section, bg=C_CARD, fg=C_TEXT).pack(side="left")
    tk.Label(
        s1_hdr,
        text="✓ Tự động dùng khóa codex.anhlaptrinh.vn đã kích hoạt",
        font=font_small_b,
        bg=C_CARD,
        fg=C_SUCCESS_DOT,
    ).pack(side="right")

    combo_grid = tk.Frame(step1_inner, bg=C_CARD)
    combo_grid.grid(row=1, column=0, sticky="ew")
    for c in range(3):
        combo_grid.columnconfigure(c, weight=1, uniform="combo3")

    combo_cards = {}

    def _build_combo_card(col: int, key: str, title: str, subtitle: str, badge_txt: str, badge_bg: str, badge_fg: str):
        cf = tk.Frame(combo_grid, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1, padx=12, pady=10, cursor="hand2")
        cf.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
        cf.columnconfigure(0, weight=1)
        top_r = tk.Frame(cf, bg=C_SUBTLE)
        top_r.grid(row=0, column=0, sticky="ew")
        dot = tk.Label(top_r, text="●" if key == "full" else "○", font=font_bold, bg=C_SUBTLE, fg=C_PRIMARY if key == "full" else C_MUTED)
        dot.pack(side="left", padx=(0, 5))
        t_lbl = tk.Label(top_r, text=title, font=font_bold, bg=C_SUBTLE, fg=C_TEXT, anchor="w", justify="left", wraplength=230)
        t_lbl.pack(side="left", fill="x", expand=True)
        sub_lbl = tk.Label(cf, text=subtitle, font=font_small, bg=C_SUBTLE, fg=C_SUB, anchor="w", justify="left", wraplength=215)
        sub_lbl.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        b_lbl = None
        if badge_txt:
            b_lbl = tk.Label(cf, text=badge_txt, font=font_micro, bg=badge_bg, fg=badge_fg, padx=5, pady=1)
            b_lbl.grid(row=2, column=0, sticky="w", pady=(6, 0))

        def _pick(_e=None):
            if key == "installed":
                enter_installed_mode()
                return
            state["setup_mode"] = key
            sync_setup_mode_cards()

        for w in (cf, top_r, dot, t_lbl, sub_lbl, *([b_lbl] if b_lbl else [])):
            w.bind("<Button-1>", _pick)
        combo_cards[key] = {"frame": cf, "top": top_r, "dot": dot, "title": t_lbl, "sub": sub_lbl}

    _build_combo_card(
        0,
        "full",
        "Trọn gói Em Trợ Lý (4 món)",
        "Codex CLI · Antigravity IDE · Extension · OpenClaw & Zalo",
        "KHUYÊN DÙNG",
        "#DBEAFE",
        C_PRIMARY_HOV,
    )
    _build_combo_card(
        1,
        "dev3",
        "Chỉ bộ Lập trình AI (3 món)",
        "Codex CLI · Antigravity IDE · Extension (Không cần Telegram)",
        "",
        C_INFO,
        C_PRIMARY,
    )
    _build_combo_card(
        2,
        "installed",
        "Đã Cài Em Trợ Lý",
        "Vào thẳng bảng quản lý, Kho ứng dụng, Zalo QR & Codex CLI",
        "VÀO THẲNG →",
        "#DCFCE7",
        C_SUCCESS_TXT,
    )

    # Green dev3 ready banner (shown when setup_mode == "dev3")
    dev3_ready_outer = tk.Frame(setup_body, bg="#F0FDF4", highlightbackground=C_SUCCESS_BD, highlightthickness=1, padx=16, pady=14)
    dev3_ready_outer.columnconfigure(0, weight=1)
    tk.Label(
        dev3_ready_outer,
        text="✓ Bộ Lập trình AI 3 món đã sẵn sàng cài 1 chạm (Codex CLI + Antigravity IDE + Codex Extension)",
        font=font_bold,
        bg="#F0FDF4",
        fg=C_SUCCESS_TXT,
        anchor="w",
    ).grid(row=0, column=0, sticky="w")
    tk.Label(
        dev3_ready_outer,
        text="Tự động dùng khóa bản quyền codex.anhlaptrinh.vn và model đang chọn — không cần Telegram Bot Token. Bấm nút xanh ở thanh dưới cùng để bắt đầu ngay!",
        font=font_small,
        bg="#F0FDF4",
        fg="#166534",
        anchor="w",
        wraplength=760,
    ).grid(row=1, column=0, sticky="w", pady=(4, 0))

    # STEP 2 CARD: TELEGRAM + OPTIONS + UNIFIED COLLAPSIBLE ADVANCED EXPANDER
    step2_outer, step2_inner = make_card(setup_body, pad_x=18, pad_y=14)
    step2_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
    step2_inner.columnconfigure(0, weight=1)

    s2_hdr = tk.Frame(step2_inner, bg=C_CARD)
    s2_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    s2_hdr.columnconfigure(0, weight=1)
    s2_title_col = tk.Frame(s2_hdr, bg=C_CARD)
    s2_title_col.grid(row=0, column=0, sticky="w")
    tk.Label(
        s2_title_col,
        text="Bước 2 · Kết nối Telegram Bot & Quyền hoạt động",
        font=font_section,
        bg=C_CARD,
        fg=C_TEXT,
    ).pack(anchor="w")
    tk.Label(
        s2_title_col,
        text="Telegram là tùy chọn — có thể bỏ trống nếu chỉ dùng Zalo / Codex CLI.",
        font=font_small,
        bg=C_CARD,
        fg=C_SUB,
    ).pack(anchor="w")
    s2_right = tk.Frame(s2_hdr, bg=C_CARD)
    s2_right.grid(row=0, column=1, sticky="ne", padx=(8, 0))
    botfather_lnk = tk.Label(s2_right, text="Mở @BotFather ↗", font=font_small_b, bg=C_CARD, fg=C_PRIMARY, cursor="hand2")
    botfather_lnk.pack(side="right", padx=(10, 0))
    botfather_lnk.bind("<Button-1>", lambda _e: webbrowser.open("https://t.me/BotFather"))

    def _toggle_secrets():
        ch = "" if show_secrets_var.get() else "*"
        for ent in secret_entries:
            try:
                ent.configure(show=ch)
            except tk.TclError:
                pass

    ttk.Checkbutton(s2_right, text="Hiện mã", variable=show_secrets_var, command=_toggle_secrets).pack(side="right")

    # Single Bot Token Row
    tok_row = tk.Frame(step2_inner, bg=C_CARD)
    tok_row.grid(row=1, column=0, sticky="ew", pady=(0, 8))
    tok_row.columnconfigure(1, weight=1)
    tk.Label(tok_row, text="Telegram Bot Token", font=font_small_b, bg=C_CARD, fg=C_TEXT2, width=18, anchor="w").grid(
        row=0, column=0, sticky="w", padx=(0, 8)
    )
    tg_tok_entry = ttk.Entry(tok_row, textvariable=variables["telegram_token"], show="*")
    tg_tok_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
    secret_entries.append(tg_tok_entry)
    fetch_btn = ttk.Button(tok_row, text="Lấy ID tự động", style="SoftAccent.TButton")
    fetch_btn.grid(row=0, column=2, padx=(0, 6))
    test_btn = ttk.Button(tok_row, text="Kiểm tra kết nối", style="Secondary.TButton")
    test_btn.grid(row=0, column=3)

    live_banner_var = tk.StringVar(value="")
    live_banner_lbl = tk.Label(
        step2_inner,
        textvariable=live_banner_var,
        font=font_small,
        bg=C_INFO,
        fg="#1E3A8A",
        anchor="w",
        justify="left",
        padx=10,
        pady=6,
        wraplength=760,
        highlightbackground=C_INFO_BD,
        highlightthickness=1,
    )

    def set_live_banner(msg: str, level: str = "info"):
        live_banner_var.set(msg or "")
        if not msg:
            live_banner_lbl.grid_remove()
            return
        pal = {
            "info": (C_INFO, "#1E3A8A", C_INFO_BD),
            "ok": (C_SUCCESS, C_SUCCESS_TXT, C_SUCCESS_BD),
            "warn": (C_WARN, C_WARN_TXT, C_WARN_BD),
            "err": (C_DANGER, C_DANGER_TXT, C_DANGER_BD),
        }.get(level, (C_INFO, "#1E3A8A", C_INFO_BD))
        live_banner_lbl.configure(bg=pal[0], fg=pal[1], highlightbackground=pal[2])
        live_banner_lbl.grid(row=2, column=0, sticky="ew", pady=(0, 8))

    # 2 side-by-side Option Cards (Zalo + Full Exec)
    opt_cards_row = tk.Frame(step2_inner, bg=C_CARD)
    opt_cards_row.grid(row=3, column=0, sticky="ew", pady=(2, 10))
    opt_cards_row.columnconfigure(0, weight=1, uniform="opt2")
    opt_cards_row.columnconfigure(1, weight=1, uniform="opt2")

    zalo_card = tk.Frame(opt_cards_row, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1, padx=12, pady=10)
    zalo_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
    ttk.Checkbutton(zalo_card, text="Kèm Zalo cá nhân (/zaloqr, /zalostatus)", variable=zalo_var, style="Subtle.TCheckbutton").pack(
        anchor="w"
    )
    tk.Label(
        zalo_card,
        text="Tự cài plugin Zalo & quét QR trực tiếp sau khi cài xong.",
        font=font_small,
        bg=C_SUBTLE,
        fg=C_SUB,
        anchor="w",
        justify="left",
        wraplength=310,
    ).pack(anchor="w", padx=(22, 0), pady=(2, 0))

    exec_card = tk.Frame(opt_cards_row, bg=C_WARN, highlightbackground=C_WARN_BD, highlightthickness=1, padx=12, pady=10)
    exec_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
    ttk.Checkbutton(exec_card, text="Đồng ý cấp quyền Full Exec cho Owner & Nhóm", variable=consent, style="Warn.TCheckbutton").pack(
        anchor="w"
    )
    tk.Label(
        exec_card,
        text="Cho phép trợ lý đọc/sửa tệp & chạy lệnh tự động trên máy.",
        font=font_small,
        bg=C_WARN,
        fg=C_WARN_TXT,
        anchor="w",
        justify="left",
        wraplength=310,
    ).pack(anchor="w", padx=(22, 0), pady=(2, 0))

    # Unified Collapsible Expander for Advanced / Optional Settings
    adv_expanded = {"open": False}
    adv_toggle_btn = tk.Button(
        step2_inner,
        text="▶ Tùy chỉnh nâng cao (Owner/Group thủ công, Model AI, Tên trợ lý, Cổng Gateway & Phong cách)",
        font=font_small_b,
        bg=C_SUBTLE,
        fg=C_TEXT2,
        activebackground="#E2E8F0",
        relief="flat",
        bd=0,
        anchor="w",
        padx=10,
        pady=7,
        cursor="hand2",
    )
    adv_toggle_btn.grid(row=4, column=0, sticky="ew")

    adv_body = tk.Frame(step2_inner, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1, padx=14, pady=12)
    adv_body.columnconfigure(0, weight=1, uniform="adv2")
    adv_body.columnconfigure(1, weight=1, uniform="adv2")

    def set_adv_expanded(open_flag: bool):
        adv_expanded["open"] = bool(open_flag)
        prefix = "▼" if open_flag else "▶"
        adv_toggle_btn.configure(
            text=f"{prefix} Tùy chỉnh nâng cao (Owner/Group thủ công, Model AI, Tên trợ lý, Cổng Gateway & Phong cách)"
        )
        if open_flag:
            adv_body.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        else:
            adv_body.grid_remove()

    adv_toggle_btn.configure(command=lambda: set_adv_expanded(not adv_expanded["open"]))

    # Advanced fields grid (gateway_token is readonly "emtroly")
    adv_fields = [
        ("owner_ids", "Telegram Owner IDs (tùy chọn)", False),
        ("group_id", "Telegram Group IDs (số âm, cách bởi dấu phẩy)", False),
        ("model", "Mô hình AI (Model)", False),
        ("assistant_name", "Tên hiển thị trợ lý", False),
        ("member", "Tên định danh (chữ thường/số)", False),
        ("gateway_port", "Cổng Gateway (0 = tự động)", False),
        ("gateway_token", "OpenClaw Gateway Token (mặc định cố định)", False),
        ("qr_owner_id", "Owner ID nhận QR Zalo (tùy chọn)", False),
        ("ai_api_key", "Provider API Key", True),
        ("base_url", "Địa chỉ Provider (HTTPS)", False),
        ("audience", "Đối tượng phục vụ (tùy chọn)", False),
        ("addressing", "Cách xưng hô (tùy chọn)", False),
        ("style", "Phong cách trả lời (tùy chọn)", False),
    ]
    for idx, (key, label_txt, is_secret) in enumerate(adv_fields):
        r, c = divmod(idx, 2)
        cell = tk.Frame(adv_body, bg=C_SUBTLE)
        cell.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 8, 8 if c == 0 else 0), pady=4)
        cell.columnconfigure(0, weight=1)
        tk.Label(cell, text=label_txt, font=font_small_b, bg=C_SUBTLE, fg=C_TEXT2, anchor="w").grid(row=0, column=0, sticky="w", pady=(0, 2))
        variable = variables[key]
        if key == "model":
            w_ent = ttk.Combobox(
                cell,
                textvariable=variable,
                state="readonly",
                values=("gpt-6.2-sol", "GPT-6.1-terra", "gpt-6.2-astra"),
            )
        elif key == "gateway_token":
            w_ent = ttk.Entry(cell, textvariable=variable, state="readonly")
        else:
            w_ent = ttk.Entry(cell, textvariable=variable, show="*" if is_secret else "")
            if is_secret:
                secret_entries.append(w_ent)
        w_ent.grid(row=1, column=0, sticky="ew")

    ttk.Checkbutton(
        adv_body,
        text="Bỏ qua cài đặt Antigravity IDE (vẫn luôn cài đặt Codex CLI để tự sửa lỗi cài đặt)",
        variable=skip_editor_var,
        style="Subtle.TCheckbutton",
    ).grid(row=(len(adv_fields) + 1) // 2 + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))

    # =========================================================================
    # VIEW 2: DASHBOARD (2x2 BENTO STATUS CARDS — MANAGE MODE)
    # =========================================================================
    view_dashboard, _dash_canvas, dash_body = make_scrollable_view(content_stack)

    dash_hero = tk.Frame(dash_body, bg=C_INFO, highlightbackground=C_INFO_BD, highlightthickness=1, padx=18, pady=14)
    dash_hero.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    dash_hero.columnconfigure(0, weight=1)
    dash_title_var = tk.StringVar(value="Em Trợ Lý đã sẵn sàng trên máy")
    dash_sub_var = tk.StringVar(value="Đang kiểm tra trạng thái OpenClaw Gateway, Telegram, Zalo & Codex CLI...")
    tk.Label(dash_hero, textvariable=dash_title_var, font=font_h1, bg=C_INFO, fg="#1E3A8A", anchor="w", justify="left", wraplength=410).grid(row=0, column=0, sticky="ew")
    tk.Label(dash_hero, textvariable=dash_sub_var, font=font_small, bg=C_INFO, fg="#1E40AF", anchor="w", justify="left", wraplength=410).grid(
        row=1, column=0, sticky="ew", pady=(3, 0)
    )
    dash_hero_btns = tk.Frame(dash_hero, bg=C_INFO)
    dash_hero_btns.grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))
    dash_new_setup_btn = ttk.Button(dash_hero_btns, text="← Cài đặt mới", style="Secondary.TButton")
    dash_new_setup_btn.pack(side="left", padx=(0, 6))
    dash_open_web_btn = ttk.Button(dash_hero_btns, text="Mở Dashboard Web", style="Primary.TButton")
    dash_open_web_btn.pack(side="left", padx=(0, 6))
    dash_refresh_btn = ttk.Button(dash_hero_btns, text="Làm mới", style="Secondary.TButton")
    dash_refresh_btn.pack(side="left")

    bento_grid = tk.Frame(dash_body, bg=C_CANVAS)
    bento_grid.grid(row=1, column=0, sticky="ew", pady=(0, 12))
    bento_grid.columnconfigure(0, weight=1, uniform="bento2")
    bento_grid.columnconfigure(1, weight=1, uniform="bento2")

    dash_card_vars: dict[str, dict] = {}

    def _make_bento_card(row: int, col: int, key: str, title: str, actions: list[tuple[str, str, object]]):
        outer, inner = make_card(bento_grid, pad_x=16, pad_y=14)
        outer.grid(row=row, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 6 if col == 0 else 0), pady=(0 if row == 0 else 6, 6 if row == 0 else 0))
        inner.columnconfigure(0, weight=1)
        top = tk.Frame(inner, bg=C_CARD)
        top.grid(row=0, column=0, sticky="ew")
        tk.Label(top, text=title, font=font_bold, bg=C_CARD, fg=C_TEXT).pack(side="left")
        badge = tk.Label(top, text="Đang kiểm tra", font=font_micro, bg=C_SUBTLE, fg=C_SUB, padx=7, pady=2)
        badge.pack(side="right")
        desc_v = tk.StringVar(value="...")
        tk.Label(inner, textvariable=desc_v, font=font_small, bg=C_CARD, fg=C_SUB, anchor="w", justify="left", wraplength=330).grid(
            row=1, column=0, sticky="ew", pady=(8, 12)
        )
        act_row = tk.Frame(inner, bg=C_CARD)
        act_row.grid(row=2, column=0, sticky="w")
        for idx_b, (b_text, b_style, b_cmd) in enumerate(actions):
            ttk.Button(act_row, text=b_text, style=b_style, command=b_cmd).pack(side="left", padx=(0 if idx_b == 0 else 6, 0))
        dash_card_vars[key] = {"badge": badge, "desc": desc_v}

    # Bottom maintenance strip
    maint_outer, maint_inner = make_card(dash_body, pad_x=18, pad_y=12)
    maint_outer.grid(row=2, column=0, sticky="ew")
    maint_inner.columnconfigure(0, weight=1)
    tk.Label(maint_inner, text="Chẩn đoán & Tự động sửa lỗi thông minh", font=font_bold, bg=C_CARD, fg=C_TEXT).grid(
        row=0, column=0, sticky="w"
    )
    tk.Label(
        maint_inner,
        text="Nếu trợ lý gặp sự cố kết nối, kỹ năng hoặc Gateway, bấm nút bên phải để Codex CLI kiểm tra và khắc phục ngay.",
        font=font_small,
        bg=C_CARD,
        fg=C_SUB,
        anchor="w",
        justify="left",
        wraplength=410,
    ).grid(row=1, column=0, sticky="ew", pady=(2, 0))
    maint_btns = tk.Frame(maint_inner, bg=C_CARD)
    maint_btns.grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))
    dash_autoheal_btn = ttk.Button(maint_btns, text="★ Tự sửa lỗi bằng Codex", style="Primary.TButton")
    dash_autoheal_btn.pack(side="left", padx=(0, 8))
    dash_export_btn = ttk.Button(maint_btns, text="Xuất báo cáo hỗ trợ", style="Secondary.TButton")
    dash_export_btn.pack(side="left")

    # =========================================================================
    # VIEW 3: PROGRESS + 5-STEP CHECKLIST + RICH ERROR & CODEX COPY CARD
    # =========================================================================
    view_progress, _prog_canvas, prog_body = make_scrollable_view(content_stack)

    # Top Progress Card
    prog_card_outer = tk.Frame(prog_body, bg=C_INFO, highlightbackground=C_INFO_BD, highlightthickness=1, padx=18, pady=14)
    prog_card_outer.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    prog_card_outer.columnconfigure(0, weight=1)

    status = tk.StringVar(value="Sẵn sàng cài đặt trọn gói từ A–Z (Codex CLI → Antigravity → OpenClaw & Zalo).")
    prog_pct_var = tk.StringVar(value="0%")
    prog_top_row = tk.Frame(prog_card_outer, bg=C_INFO)
    prog_top_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    prog_top_row.columnconfigure(0, weight=1)
    prog_status_lbl = tk.Label(
        prog_top_row,
        textvariable=status,
        font=font_section,
        bg=C_INFO,
        fg=C_TEXT,
        anchor="w",
        justify="left",
        wraplength=640,
    )
    prog_status_lbl.grid(row=0, column=0, sticky="ew")
    prog_pct_lbl = tk.Label(prog_top_row, textvariable=prog_pct_var, font=font_h1, bg=C_INFO, fg=C_PRIMARY)
    prog_pct_lbl.grid(row=0, column=1, sticky="e", padx=(12, 0))

    install_progress_bar = ttk.Progressbar(prog_card_outer, mode="determinate", maximum=100, value=0, style="Blue.Horizontal.TProgressbar")
    install_progress_bar.grid(row=1, column=0, sticky="ew")

    # 5-Step Checklist Card
    chk_outer, chk_inner = make_card(prog_body, pad_x=18, pad_y=14)
    chk_outer.grid(row=1, column=0, sticky="ew", pady=(0, 12))
    chk_inner.columnconfigure(1, weight=1)
    tk.Label(chk_inner, text="Tiến trình tự động từ A–Z", font=font_section, bg=C_CARD, fg=C_TEXT).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
    )

    step_widgets: dict[int, dict] = {}
    for idx_s, (step_num, step_title) in enumerate(INSTALL_STEPS, start=1):
        ico_l = tk.Label(chk_inner, text="○", font=font_bold, bg=C_CARD, fg=C_MUTED, width=3)
        ico_l.grid(row=idx_s, column=0, sticky="w", pady=5)
        txt_l = tk.Label(chk_inner, text=step_title, font=font_regular, bg=C_CARD, fg="#475569", anchor="w")
        txt_l.grid(row=idx_s, column=1, sticky="ew", pady=5)
        pill_l = tk.Label(
            chk_inner,
            text="Chờ thực hiện",
            font=font_small_b,
            bg=C_SUBTLE,
            fg=C_MUTED,
            padx=10,
            pady=3,
            width=18,
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        pill_l.grid(row=idx_s, column=2, sticky="e", padx=(10, 0), pady=4)
        step_widgets[step_num] = {"ico": ico_l, "txt": txt_l, "pill": pill_l}

    def set_checklist_step(step_num: int, mode: str, custom_badge: str = ""):
        w = step_widgets.get(step_num)
        if not w:
            return
        cfg = {
            "pending": ("○", C_MUTED, "#475569", font_regular, "Chờ thực hiện", C_SUBTLE, C_MUTED, C_BORDER),
            "active": ("●", C_PRIMARY, C_PRIMARY_HOV, font_bold, "Đang chạy...", C_INFO, C_PRIMARY, C_INFO_BD),
            "heal": ("↻", C_WARN_DOT, C_WARN_TXT, font_bold, "Codex đang tự sửa...", C_WARN, C_WARN_TXT, C_WARN_BD),
            "done": ("✓", C_SUCCESS_DOT, C_TEXT, font_bold, "Hoàn tất", C_SUCCESS, C_SUCCESS_TXT, C_SUCCESS_BD),
            "skipped": ("—", C_MUTED, C_MUTED, font_regular, "Bỏ qua", C_SUBTLE, C_MUTED, C_BORDER),
            "error": ("✕", C_DANGER_BTN, C_DANGER_BTN, font_bold, "Gặp lỗi", C_DANGER, C_DANGER_BTN, C_DANGER_LT),
        }.get(mode, ("○", C_MUTED, "#475569", font_regular, "Chờ thực hiện", C_SUBTLE, C_MUTED, C_BORDER))
        w["ico"].configure(text=cfg[0], fg=cfg[1])
        w["txt"].configure(fg=cfg[2], font=cfg[3])
        w["pill"].configure(text=custom_badge or cfg[4], bg=cfg[5], fg=cfg[6], highlightbackground=cfg[7])

    def reset_checklist():
        for sn in range(1, 6):
            set_checklist_step(sn, "pending")
        prog_card_outer.configure(bg=C_INFO, highlightbackground=C_INFO_BD)
        prog_top_row.configure(bg=C_INFO)
        prog_status_lbl.configure(bg=C_INFO, fg=C_TEXT)
        prog_pct_lbl.configure(bg=C_INFO, fg=C_PRIMARY)
        install_progress_bar.configure(style="Blue.Horizontal.TProgressbar", value=0)
        prog_pct_var.set("0%")

    # Auto-Heal Reassurance Card (hidden when error card shows)
    autoheal_note_outer, autoheal_note_inner = make_card(prog_body, pad_x=16, pad_y=12)
    autoheal_note_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
    tk.Label(
        autoheal_note_inner,
        text="✓ Tự động sửa lỗi (Auto-Heal): Bộ cài luôn cài đặt Codex CLI trước tiên — nếu gặp sự cố ở bất kỳ bước nào tiếp theo, Codex CLI sẽ tự chẩn đoán và khắc phục ngay (tối đa 2 lượt, tự ẩn toàn bộ mã bí mật).",
        font=font_small,
        bg=C_CARD,
        fg=C_TEXT2,
        anchor="w",
        justify="left",
        wraplength=760,
    ).pack(fill="x")

    # =========================================================================
    # RICH ERROR & DIAGNOSTIC CARD (MATCHES WINDOWS `InstallFailureActions`)
    # =========================================================================
    err_card_outer = tk.Frame(prog_body, bg=C_CARD, highlightbackground=C_DANGER_BD, highlightthickness=2, padx=18, pady=14)
    err_card_outer.columnconfigure(0, weight=1)

    err_hdr = tk.Frame(err_card_outer, bg=C_CARD)
    err_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    tk.Label(
        err_hdr,
        text="● CHI TIẾT SỰ CỐ & CHẨN ĐOÁN",
        font=font_micro,
        bg=C_DANGER,
        fg=C_DANGER_BTN,
        padx=8,
        pady=3,
        highlightbackground=C_DANGER_LT,
        highlightthickness=1,
    ).pack(side="left")
    err_stage_pill = tk.Label(
        err_hdr,
        text="",
        font=font_micro,
        bg=C_WARN,
        fg=C_WARN_TXT,
        padx=8,
        pady=3,
        highlightbackground=C_WARN_BD,
        highlightthickness=1,
    )
    err_stage_pill.pack(side="left", padx=(8, 0))

    err_actions = tk.Frame(err_card_outer, bg=C_CARD)
    err_actions.grid(row=1, column=0, sticky="ew", pady=(0, 8))
    err_copy_btn = ttk.Button(err_actions, text="⧉ Sao chép lỗi", style="Secondary.TButton")
    err_copy_btn.pack(side="left")
    err_open_codex_btn = ttk.Button(err_actions, text="Mở Công cụ Codex CLI →", style="SoftAccent.TButton")
    err_open_codex_btn.pack(side="left", padx=(6, 0))

    err_summary_var = tk.StringVar(value="")
    tk.Label(
        err_card_outer,
        textvariable=err_summary_var,
        font=font_bold,
        bg=C_CARD,
        fg=C_DANGER_TXT,
        anchor="w",
        justify="left",
        wraplength=760,
    ).grid(row=2, column=0, sticky="ew", pady=(0, 8))

    err_text_wrap = tk.Frame(err_card_outer, bg=C_DANGER_BG2, highlightbackground=C_DANGER_LT, highlightthickness=1)
    err_text_wrap.grid(row=3, column=0, sticky="ew", pady=(0, 12))
    err_text_wrap.columnconfigure(0, weight=1)
    err_detail_text = tk.Text(
        err_text_wrap,
        height=8,
        wrap="word",
        font=font_mono,
        bg=C_DANGER_BG2,
        fg=C_TEXT,
        relief="flat",
        padx=10,
        pady=8,
    )
    err_detail_sb = ttk.Scrollbar(err_text_wrap, orient="vertical", command=err_detail_text.yview)
    err_detail_text.configure(yscrollcommand=err_detail_sb.set, state="disabled")
    err_detail_text.grid(row=0, column=0, sticky="nsew")
    err_detail_sb.grid(row=0, column=1, sticky="ns")

    err_btn_row = tk.Frame(err_card_outer, bg=C_CARD)
    err_btn_row.grid(row=4, column=0, sticky="ew")
    for c in range(3):
        err_btn_row.columnconfigure(c, weight=1, uniform="err3")
    err_autoheal_btn = ttk.Button(err_btn_row, text="★ Tự sửa lỗi bằng Codex", style="Primary.TButton")
    err_autoheal_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
    err_back_setup_btn = ttk.Button(err_btn_row, text="← Quay lại kiểm tra cấu hình", style="Secondary.TButton")
    err_back_setup_btn.grid(row=0, column=1, sticky="ew", padx=3)
    err_export_btn = ttk.Button(err_btn_row, text="Xuất báo cáo hỗ trợ (.txt)", style="Secondary.TButton")
    err_export_btn.grid(row=0, column=2, sticky="ew", padx=(6, 0))

    # Collapsible Live Log Box in Progress View
    log_drawer_open = {"open": False}
    log_toggle_btn = tk.Button(
        prog_body,
        text="▶ Xem nhật ký cài đặt trực tiếp",
        font=font_small_b,
        bg=C_CARD,
        fg=C_SUB,
        relief="flat",
        anchor="w",
        padx=12,
        pady=6,
        cursor="hand2",
    )
    log_toggle_btn.grid(row=4, column=0, sticky="ew")
    prog_log_frame = tk.Frame(prog_body, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=10, pady=8)
    prog_log_frame.columnconfigure(0, weight=1)
    prog_log_text = tk.Text(prog_log_frame, height=7, wrap="word", font=font_mono, bg=C_SUBTLE, fg=C_TEXT2, relief="flat", padx=8, pady=6)
    prog_log_sb = ttk.Scrollbar(prog_log_frame, orient="vertical", command=prog_log_text.yview)
    prog_log_text.configure(yscrollcommand=prog_log_sb.set, state="disabled")
    prog_log_text.grid(row=0, column=0, sticky="nsew")
    prog_log_sb.grid(row=0, column=1, sticky="ns")

    def toggle_prog_log():
        log_drawer_open["open"] = not log_drawer_open["open"]
        log_toggle_btn.configure(text="▼ Ẩn nhật ký cài đặt trực tiếp" if log_drawer_open["open"] else "▶ Xem nhật ký cài đặt trực tiếp")
        if log_drawer_open["open"]:
            prog_log_frame.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        else:
            prog_log_frame.grid_remove()

    log_toggle_btn.configure(command=toggle_prog_log)

    def append_install_log(line: str, *, is_mod: bool = False):
        ts = datetime.now().strftime("%H:%M:%S")
        clean = scrub_all_secrets(line, (variables["telegram_token"].get(), variables["ai_api_key"].get()))
        entry = f"[{ts}] {clean}"
        if is_mod:
            state["mod_logs"].append(entry)
            if len(state["mod_logs"]) > 200:
                state["mod_logs"] = state["mod_logs"][-200:]
        else:
            state["install_logs"].append(entry)
            if len(state["install_logs"]) > 200:
                state["install_logs"] = state["install_logs"][-200:]
        prog_log_text.configure(state="normal")
        prog_log_text.insert("end", entry + "\n")
        prog_log_text.see("end")
        prog_log_text.configure(state="disabled")

    # =========================================================================
    # VIEW 4: MODULAR INSTALL (CÀI TỪNG PHẦN LÕI + INLINE PROGRESS & ERROR CARD)
    # =========================================================================
    view_modular, _mod_canvas, mod_body = make_scrollable_view(content_stack)

    mod_top_outer, mod_top_inner = make_card(mod_body, pad_x=16, pad_y=12)
    mod_top_outer.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    mod_top_inner.columnconfigure(0, weight=1)
    tk.Label(
        mod_top_inner,
        text="Chọn cài đặt hoặc cập nhật độc lập từng thành phần lõi — không cần cài lại toàn bộ.",
        font=font_small,
        bg=C_CARD,
        fg=C_SUB,
        anchor="w",
    ).grid(row=0, column=0, sticky="w")
    mod_top_acts = tk.Frame(mod_top_inner, bg=C_CARD)
    mod_top_acts.grid(row=0, column=1, sticky="e")
    ttk.Button(mod_top_acts, text="Chọn phần 1–3", style="SoftAccent.TButton", command=lambda: select_mod_dev3()).pack(
        side="left", padx=(0, 6)
    )
    mod_refresh_btn = ttk.Button(mod_top_acts, text="Làm mới", style="Secondary.TButton")
    mod_refresh_btn.pack(side="left")

    # Inline Modular Progress Card
    mod_prog_outer = tk.Frame(mod_body, bg=C_INFO, highlightbackground=C_INFO_BD, highlightthickness=1, padx=16, pady=12)
    mod_prog_outer.columnconfigure(0, weight=1)
    mod_progress_var = tk.StringVar(value="Sẵn sàng cài từng phần.")
    mod_prog_lbl = tk.Label(mod_prog_outer, textvariable=mod_progress_var, font=font_bold, bg=C_INFO, fg=C_TEXT, anchor="w", wraplength=740)
    mod_prog_lbl.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    mod_progress_bar = ttk.Progressbar(mod_prog_outer, mode="determinate", maximum=100, value=0, style="Blue.Horizontal.TProgressbar")
    mod_progress_bar.grid(row=1, column=0, sticky="ew")

    # Inline Modular Error & Codex Copy Card (matches Windows `ModFailureActions`)
    mod_err_outer = tk.Frame(mod_body, bg=C_CARD, highlightbackground=C_DANGER_BD, highlightthickness=2, padx=16, pady=12)
    mod_err_outer.columnconfigure(0, weight=1)
    mod_err_hdr = tk.Frame(mod_err_outer, bg=C_CARD)
    mod_err_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tk.Label(
        mod_err_hdr,
        text="● SỰ CỐ THÀNH PHẦN",
        font=font_micro,
        bg=C_DANGER,
        fg=C_DANGER_BTN,
        padx=8,
        pady=3,
        highlightbackground=C_DANGER_LT,
        highlightthickness=1,
    ).pack(side="left")
    mod_err_stage_pill = tk.Label(mod_err_hdr, text="", font=font_micro, bg=C_WARN, fg=C_WARN_TXT, padx=8, pady=3)
    mod_err_stage_pill.pack(side="left", padx=(8, 0))
    mod_err_open_codex_btn = ttk.Button(mod_err_hdr, text="Mở Công cụ Codex CLI →", style="SoftAccent.TButton")
    mod_err_open_codex_btn.pack(side="right", padx=(6, 0))
    mod_err_copy_btn = ttk.Button(mod_err_hdr, text="⧉ Sao chép lỗi cho Codex CLI", style="Secondary.TButton")
    mod_err_copy_btn.pack(side="right")

    mod_err_sum_var = tk.StringVar(value="")
    tk.Label(mod_err_outer, textvariable=mod_err_sum_var, font=font_bold, bg=C_CARD, fg=C_DANGER_TXT, anchor="w", wraplength=740).grid(
        row=1, column=0, sticky="ew", pady=(0, 6)
    )
    mod_err_text = tk.Text(
        mod_err_outer,
        height=6,
        wrap="word",
        font=font_mono,
        bg=C_DANGER_BG2,
        fg=C_TEXT,
        relief="solid",
        bd=1,
        padx=8,
        pady=6,
    )
    mod_err_text.configure(state="disabled")
    mod_err_text.grid(row=2, column=0, sticky="ew", pady=(0, 10))
    mod_err_btns = tk.Frame(mod_err_outer, bg=C_CARD)
    mod_err_btns.grid(row=3, column=0, sticky="ew")
    for c in range(3):
        mod_err_btns.columnconfigure(c, weight=1, uniform="merr3")
    mod_retry_btn = ttk.Button(mod_err_btns, text="Thử cài lại phần này", style="Primary.TButton")
    mod_retry_btn.grid(row=0, column=0, sticky="ew", padx=(0, 6))
    mod_autoheal_btn = ttk.Button(mod_err_btns, text="★ Tự sửa lỗi bằng Codex", style="SoftAccent.TButton")
    mod_autoheal_btn.grid(row=0, column=1, sticky="ew", padx=3)
    mod_export_btn = ttk.Button(mod_err_btns, text="Xuất báo cáo (.txt)", style="Secondary.TButton")
    mod_export_btn.grid(row=0, column=2, sticky="ew", padx=(6, 0))

    # 4 Aligned Component Rows
    mod_list_outer, mod_list_inner = make_card(mod_body, pad_x=16, pad_y=12)
    mod_list_outer.grid(row=3, column=0, sticky="ew", pady=(0, 10))
    mod_list_inner.columnconfigure(2, weight=1)

    mod_checks: dict[str, tk.BooleanVar] = {}
    mod_status_vars: dict[str, tk.StringVar] = {}
    mod_badges: dict[str, tk.Label] = {}
    mod_single_btns: dict[str, ttk.Button] = {}

    mod_specs = [
        ("codex-cli", "01", "1. Codex CLI riêng (codex)", "Trợ lý lập trình terminal & động cơ tự sửa lỗi (Auto-Heal)."),
        ("antigravity-ide", "02", "2. Antigravity IDE riêng", "Trình soạn thảo AI chính thức — không cần cấu hình Telegram."),
        ("codex-extension", "03", "3. Codex Extension trong Antigravity", "Cài extension OpenAI Codex trực tiếp vào Antigravity IDE."),
        ("openclaw", "04", "4. Em Trợ Lý (OpenClaw, Telegram & Zalo)", "Runtime riêng, kho kỹ năng, Gateway 24/7 & Zalo QR."),
    ]
    for idx_m, (ckey, num_str, title_txt, desc_txt) in enumerate(mod_specs):
        var_c = tk.BooleanVar(value=(ckey != "openclaw"))
        mod_checks[ckey] = var_c
        st_v = tk.StringVar(value="Đang kiểm tra...")
        mod_status_vars[ckey] = st_v

        row_box = tk.Frame(mod_list_inner, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1, padx=12, pady=10)
        row_box.grid(row=idx_m, column=0, sticky="ew", pady=4)
        row_box.columnconfigure(2, weight=1)
        ttk.Checkbutton(row_box, variable=var_c, style="Subtle.TCheckbutton").grid(row=0, column=0, rowspan=2, padx=(0, 8))
        tk.Label(row_box, text=num_str, font=font_small_b, bg=C_INFO, fg=C_PRIMARY_HOV, width=4, pady=4).grid(
            row=0, column=1, rowspan=2, padx=(0, 10)
        )
        tk.Label(row_box, text=title_txt, font=font_bold, bg=C_SUBTLE, fg=C_TEXT, anchor="w").grid(row=0, column=2, sticky="w")
        tk.Label(row_box, textvariable=st_v, font=font_small, bg=C_SUBTLE, fg=C_SUB, anchor="w").grid(row=1, column=2, sticky="w", pady=(2, 0))
        badge_m = tk.Label(row_box, text="Chưa cài", font=font_micro, bg=C_CARD, fg=C_SUB, padx=8, pady=3, highlightbackground=C_BORDER, highlightthickness=1)
        badge_m.grid(row=0, column=3, rowspan=2, padx=(8, 8))
        mod_badges[ckey] = badge_m
        s_btn = ttk.Button(row_box, text="Cài đặt", style="Secondary.TButton")
        s_btn.grid(row=0, column=4, rowspan=2, sticky="e")
        mod_single_btns[ckey] = s_btn

    def select_mod_dev3():
        for k in ("codex-cli", "antigravity-ide", "codex-extension"):
            mod_checks[k].set(True)
        mod_checks["openclaw"].set(False)

    # =========================================================================
    # VIEW 5: STORE & SKILL PACKS (KHO ỨNG DỤNG / KHO SKILL)
    # =========================================================================
    view_store, store_canvas, store_body = make_scrollable_view(content_stack)

    store_toolbar = tk.Frame(store_body, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=14, pady=10)
    store_toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    store_toolbar.columnconfigure(1, weight=1)
    store_search_var = tk.StringVar(value="")
    tk.Label(store_toolbar, text="Tìm kiếm:", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(row=0, column=0, sticky="w", padx=(0, 6))
    ttk.Entry(store_toolbar, textvariable=store_search_var).grid(row=0, column=1, sticky="ew", padx=(0, 8))
    store_sync_gh_btn = ttk.Button(store_toolbar, text="↻ Cập nhật Skill từ GitHub", style="SoftAccent.TButton")
    store_sync_gh_btn.grid(row=0, column=2, padx=(0, 6))
    store_refresh_btn = ttk.Button(store_toolbar, text="Làm mới", style="Secondary.TButton")
    store_refresh_btn.grid(row=0, column=3)

    store_filter_bar = tk.Frame(store_body, bg=C_CANVAS)
    store_filter_bar.grid(row=1, column=0, sticky="ew", pady=(0, 8))

    store_combo_frame = tk.Frame(store_body, bg=C_INFO, highlightbackground=C_INFO_BD, highlightthickness=1, padx=14, pady=12)
    store_combo_frame.grid(row=2, column=0, sticky="ew", pady=(0, 10))
    store_combo_frame.columnconfigure(0, weight=1)

    # Inline .env Editor Panel
    store_env_frame = tk.Frame(store_body, bg=C_CARD, highlightbackground=C_INFO_HL, highlightthickness=2, padx=14, pady=12)
    store_env_frame.columnconfigure(0, weight=1)

    store_cards_frame = tk.Frame(store_body, bg=C_CANVAS)
    store_cards_frame.grid(row=4, column=0, sticky="ew")
    store_cards_frame.columnconfigure(0, weight=1, uniform="sc2")
    store_cards_frame.columnconfigure(1, weight=1, uniform="sc2")

    store_active_cat = {"id": "all"}
    store_env_ctx = {"app": None, "env_path": None}
    store_env_title_var = tk.StringVar(value="Cấu hình API Key & Base URL (.env)")
    store_env_path_var = tk.StringVar(value="")
    store_env_status_var = tk.StringVar(value="")
    store_env_show_var = tk.BooleanVar(value=False)
    store_env_name_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]
    store_env_val_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]
    store_env_hint_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]
    store_env_val_entries = []
    store_env_url_name_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]
    store_env_url_val_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]
    store_env_url_hint_vars = [tk.StringVar() for _ in range(store_env.SLOT_COUNT)]

    def _current_store_member():
        return (variables["member"].get() or "emtroly").strip() or "emtroly"

    def _close_store_env_editor():
        store_env_ctx["app"] = None
        store_env_ctx["env_path"] = None
        store_env_frame.grid_remove()

    def _toggle_store_env_reveal():
        mask = "" if store_env_show_var.get() else "*"
        for ent in store_env_val_entries:
            ent.configure(show=mask)

    def _clear_store_env_slot(idx, is_url=False):
        if is_url:
            store_env_url_val_vars[idx].set("")
        else:
            store_env_val_vars[idx].set("")

    def _open_store_env_folder():
        env_p = store_env_ctx.get("env_path")
        if not env_p:
            return
        folder = Path(env_p).parent
        folder.mkdir(parents=True, exist_ok=True)
        _open_path_in_os(folder)

    def open_store_env_editor(app_item):
        if not app_item:
            return
        st = store_env.read_app_env_state(app_item, preferred_member=_current_store_member())
        store_env_ctx["app"] = app_item
        store_env_ctx["env_path"] = st["env_path"]
        store_env_title_var.set(f"Cấu hình API Key & Base URL (.env) · {app_item.get('name', '')}")
        store_env_path_var.set(st["env_path"])
        store_env_status_var.set(
            f"Đã lưu {st['configured_count']}/6 API Key và {st['configured_url_count']}/6 Base URL."
            if st["exists"]
            else "Chưa có tệp .env — nhập thông số rồi bấm Lưu & Cập nhật."
        )
        for i, sl in enumerate(st["slots"]):
            store_env_name_vars[i].set(sl["name"])
            store_env_val_vars[i].set(sl["value"])
            store_env_hint_vars[i].set(f"API Key #{i + 1} · {sl['label']}" + (f" ({sl['hint']})" if sl["hint"] else ""))
        for i, sl in enumerate(st["url_slots"]):
            store_env_url_name_vars[i].set(sl["name"])
            store_env_url_val_vars[i].set(sl["value"])
            store_env_url_hint_vars[i].set(f"Base URL #{i + 1} · {sl['label']}" + (f" ({sl['hint']})" if sl["hint"] else ""))
        store_env_show_var.set(False)
        _toggle_store_env_reveal()
        store_env_frame.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        store_canvas.yview_moveto(0.0)

    def _save_store_env_slots():
        app_item = store_env_ctx.get("app")
        if not app_item:
            return
        key_slots = [{"name": store_env_name_vars[i].get(), "value": store_env_val_vars[i].get()} for i in range(store_env.SLOT_COUNT)]
        url_slots = [{"name": store_env_url_name_vars[i].get(), "value": store_env_url_val_vars[i].get()} for i in range(store_env.SLOT_COUNT)]
        try:
            res = store_env.save_app_env_slots(app_item, key_slots, url_slots=url_slots, preferred_member=_current_store_member())
        except ValueError as exc:
            messagebox.showerror("Thông số .env chưa hợp lệ", str(exc))
            return
        store_env_status_var.set(
            f"✓ Đã lưu {res['configured_count']}/6 API Key & {res['configured_url_count']}/6 Base URL vào {res['env_path']}"
        )
        if str(app_item.get("id") or "") == "beatapi-video-mcp":
            sync_sp = source / "modules/beatapi-video-mcp/installer/install_beatapi_mcp.py"
            inst_r = find_installed_instance_root(_current_store_member())
            if sync_sp.is_file() and inst_r and (inst_r / "module-state/beatapi-video-mcp.json").is_file():
                env_s = _build_unix_store_env(str(sync_sp.parent))
                if (inst_r / "openclaw.json").is_file():
                    env_s["OPENCLAW_CONFIG_PATH"] = str(inst_r / "openclaw.json")
                py_s = _resolve_unix_store_python()
                cmd_s = (
                    python_exec.command(sync_sp, "--sync-env-only")
                    if (py_s == [sys.executable] and getattr(sys, "frozen", False))
                    else [*py_s, str(sync_sp), "--sync-env-only"]
                )
                threading.Thread(
                    target=lambda: subprocess.run(cmd_s, cwd=str(sync_sp.parent.parent), env=env_s, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False),
                    daemon=True,
                ).start()
        refresh_store_view()

    env_top = tk.Frame(store_env_frame, bg=C_CARD)
    env_top.grid(row=0, column=0, sticky="ew")
    env_top.columnconfigure(0, weight=1)
    tk.Label(env_top, textvariable=store_env_title_var, font=font_bold, bg=C_CARD, fg=C_TEXT).grid(row=0, column=0, sticky="w")
    ttk.Button(env_top, text="Đóng", style="Secondary.TButton", command=_close_store_env_editor).grid(row=0, column=1, sticky="e")

    env_path_r = tk.Frame(store_env_frame, bg=C_CARD)
    env_path_r.grid(row=1, column=0, sticky="ew", pady=(6, 4))
    env_path_r.columnconfigure(1, weight=1)
    tk.Label(env_path_r, text="Tệp .env:", font=font_small, bg=C_CARD, fg=C_SUB).grid(row=0, column=0, padx=(0, 6))
    ttk.Entry(env_path_r, textvariable=store_env_path_var, state="readonly").grid(row=0, column=1, sticky="ew", padx=(0, 6))
    ttk.Button(env_path_r, text="Mở thư mục", style="Secondary.TButton", command=_open_store_env_folder).grid(row=0, column=2)
    tk.Label(store_env_frame, textvariable=store_env_status_var, font=font_small, bg=C_CARD, fg=C_PRIMARY, anchor="w").grid(
        row=2, column=0, sticky="w", pady=(2, 6)
    )
    env_h = tk.Frame(store_env_frame, bg=C_CARD)
    env_h.grid(row=3, column=0, sticky="ew")
    tk.Label(env_h, text="6 cặp Tên API Key & Mã API Key (.env):", font=font_small_b, bg=C_CARD, fg=C_TEXT2).pack(side="left")
    ttk.Checkbutton(env_h, text="Hiện mã", variable=store_env_show_var, command=_toggle_store_env_reveal).pack(side="right")

    env_k_grid = tk.Frame(store_env_frame, bg=C_CARD)
    env_k_grid.grid(row=4, column=0, sticky="ew", pady=(4, 6))
    env_k_grid.columnconfigure(1, weight=1)
    for i in range(store_env.SLOT_COUNT):
        tk.Label(env_k_grid, textvariable=store_env_hint_vars[i], font=font_small, bg=C_CARD, fg=C_SUB).grid(
            row=i * 2, column=0, columnspan=3, sticky="w"
        )
        ttk.Entry(env_k_grid, textvariable=store_env_name_vars[i], width=24).grid(row=i * 2 + 1, column=0, sticky="ew", padx=(0, 6), pady=(0, 4))
        ve = ttk.Entry(env_k_grid, textvariable=store_env_val_vars[i], show="*")
        ve.grid(row=i * 2 + 1, column=1, sticky="ew", padx=(0, 6), pady=(0, 4))
        store_env_val_entries.append(ve)
        ttk.Button(env_k_grid, text="Xóa", style="Secondary.TButton", command=lambda idx=i: _clear_store_env_slot(idx, False)).grid(
            row=i * 2 + 1, column=2, pady=(0, 4)
        )

    tk.Label(store_env_frame, text="6 cặp Tên Base URL & Endpoint (http:// hoặc https://):", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(
        row=5, column=0, sticky="w", pady=(4, 4)
    )
    env_u_grid = tk.Frame(store_env_frame, bg=C_CARD)
    env_u_grid.grid(row=6, column=0, sticky="ew")
    env_u_grid.columnconfigure(1, weight=1)
    for i in range(store_env.SLOT_COUNT):
        tk.Label(env_u_grid, textvariable=store_env_url_hint_vars[i], font=font_small, bg=C_CARD, fg=C_SUB).grid(
            row=i * 2, column=0, columnspan=3, sticky="w"
        )
        ttk.Entry(env_u_grid, textvariable=store_env_url_name_vars[i], width=24).grid(row=i * 2 + 1, column=0, sticky="ew", padx=(0, 6), pady=(0, 4))
        ttk.Entry(env_u_grid, textvariable=store_env_url_val_vars[i]).grid(row=i * 2 + 1, column=1, sticky="ew", padx=(0, 6), pady=(0, 4))
        ttk.Button(env_u_grid, text="Xóa", style="Secondary.TButton", command=lambda idx=i: _clear_store_env_slot(idx, True)).grid(
            row=i * 2 + 1, column=2, pady=(0, 4)
        )

    env_act_r = tk.Frame(store_env_frame, bg=C_CARD)
    env_act_r.grid(row=7, column=0, sticky="ew", pady=(8, 0))
    ttk.Button(env_act_r, text="Tải lại từ .env", style="Secondary.TButton", command=lambda: open_store_env_editor(store_env_ctx.get("app"))).pack(
        side="left"
    )
    ttk.Button(env_act_r, text="Lưu & Cập nhật (.env)", style="Primary.TButton", command=_save_store_env_slots).pack(side="right")

    # =========================================================================
    # VIEW 6: CODEX CLI (CÔNG CỤ CODEX CLI — FULL HEIGHT OUTPUT + COPY)
    # =========================================================================
    view_codex = tk.Frame(content_stack, bg=C_CANVAS, padx=20, pady=14)
    view_codex.columnconfigure(0, weight=1)
    view_codex.rowconfigure(1, weight=1)

    codex_top_outer, codex_top_inner = make_card(view_codex, pad_x=16, pad_y=12)
    codex_top_outer.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    codex_top_inner.columnconfigure(1, weight=1)

    codex_dir_var = tk.StringVar(value=default_workspace_dir())
    codex_state_var = tk.StringVar(value="Đang kiểm tra Codex CLI...")

    dir_row = tk.Frame(codex_top_inner, bg=C_CARD)
    dir_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
    dir_row.columnconfigure(1, weight=1)
    tk.Label(dir_row, text="Thư mục:", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(row=0, column=0, padx=(0, 6))
    ttk.Entry(dir_row, textvariable=codex_dir_var).grid(row=0, column=1, sticky="ew", padx=(0, 6))

    def choose_codex_dir():
        chosen = filedialog.askdirectory(initialdir=codex_dir_var.get() or str(Path.home()))
        if chosen:
            codex_dir_var.set(chosen)

    def open_codex_terminal():
        ws = codex_dir_var.get().strip() or default_workspace_dir()
        if platform.system() == "Darwin":
            subprocess.Popen(["open", "-a", "Terminal", ws])
            return
        for term_cmd in (
            ["xfce4-terminal", "--working-directory", ws, "-e", "bash -lc 'codex || bash'"],
            ["gnome-terminal", "--working-directory", ws, "--", "bash", "-lc", "codex || bash"],
            ["x-terminal-emulator", "-e", f"bash -lc 'cd \"{ws}\" && (codex || bash)'"],
        ):
            if shutil.which(term_cmd[0]):
                subprocess.Popen(term_cmd)
                return
        messagebox.showinfo("Mở Terminal", f"Hãy mở Terminal tại thư mục:\n{ws}\nvà gõ lệnh: codex")

    ttk.Button(dir_row, text="Chọn...", style="Secondary.TButton", command=choose_codex_dir).grid(row=0, column=2, padx=(0, 4))
    ttk.Button(dir_row, text="Mở", style="Secondary.TButton", command=lambda: _open_path_in_os(Path(codex_dir_var.get() or str(Path.home())))).grid(
        row=0, column=3, padx=(0, 4)
    )
    ttk.Button(dir_row, text="Mở Terminal", style="SoftAccent.TButton", command=open_codex_terminal).grid(row=0, column=4, padx=(0, 6))
    tk.Label(dir_row, text="Codex CLI", font=font_micro, bg=C_INFO, fg=C_PRIMARY_HOV, padx=7, pady=3).grid(row=0, column=5)

    tk.Label(codex_top_inner, textvariable=codex_state_var, font=font_small, bg=C_CARD, fg=C_SUB, anchor="w").grid(
        row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8)
    )

    preset_row = tk.Frame(codex_top_inner, bg=C_CARD)
    preset_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 6))
    tk.Label(preset_row, text="Yêu cầu tiếng Việt cho Codex CLI", font=font_small_b, bg=C_CARD, fg=C_TEXT).pack(side="left")

    def set_codex_prompt(text_val: str):
        codex_prompt_box.delete("1.0", "end")
        codex_prompt_box.insert("1.0", text_val)

    ttk.Button(
        preset_row,
        text="Tự tìm & sửa lỗi",
        style="Secondary.TButton",
        command=lambda: set_codex_prompt(
            "Hãy kiểm tra các tệp trong thư mục này, nếu có lỗi cấu hình hoặc cú pháp thì sửa giúp tôi và tóm tắt ngắn gọn những gì đã sửa."
        ),
    ).pack(side="right", padx=(4, 0))
    ttk.Button(
        preset_row,
        text="Sửa kỹ năng",
        style="Secondary.TButton",
        command=lambda: set_codex_prompt("Hãy chỉnh sửa nội dung hướng dẫn / kỹ năng của trợ lý theo yêu cầu sau: "),
    ).pack(side="right", padx=(4, 0))
    ttk.Button(
        preset_row,
        text="Kiểm tra cấu hình",
        style="Secondary.TButton",
        command=lambda: set_codex_prompt("Hãy kiểm tra cấu hình trong thư mục này và chỉnh sửa giúp tôi theo yêu cầu: "),
    ).pack(side="right")

    codex_prompt_box = tk.Text(codex_top_inner, height=4, wrap="word", font=font_regular, bg="#FFFFFF", fg=C_TEXT, relief="solid", bd=1, padx=8, pady=6)
    codex_prompt_box.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 8))

    codex_act_row = tk.Frame(codex_top_inner, bg=C_CARD)
    codex_act_row.grid(row=4, column=0, columnspan=2, sticky="ew")
    allow_write_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(codex_act_row, text="Cho phép Codex sửa tệp trực tiếp", variable=allow_write_var).pack(side="left")
    codex_run_btn = ttk.Button(codex_act_row, text="▶ Thực hiện bằng Codex", style="Primary.TButton")
    codex_run_btn.pack(side="right", padx=(6, 0))
    codex_stop_btn = ttk.Button(codex_act_row, text="Dừng", style="SoftDanger.TButton")
    codex_stop_btn.pack(side="right", padx=(6, 0))
    codex_clear_btn = ttk.Button(codex_act_row, text="Xóa kết quả", style="Secondary.TButton")
    codex_clear_btn.pack(side="right")

    # Bottom Streaming Output Card (fills remaining height)
    codex_out_outer, codex_out_inner = make_card(view_codex, pad_x=16, pad_y=12)
    codex_out_outer.grid(row=1, column=0, sticky="nsew")
    codex_out_inner.columnconfigure(0, weight=1)
    codex_out_inner.rowconfigure(1, weight=1)

    co_hdr = tk.Frame(codex_out_inner, bg=C_CARD)
    co_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    tk.Label(co_hdr, text="Kết quả thực hiện & Nhật ký lỗi gần nhất", font=font_bold, bg=C_CARD, fg=C_TEXT).pack(side="left")
    codex_copy_out_btn = ttk.Button(co_hdr, text="⧉ Sao chép kết quả", style="Secondary.TButton")
    codex_copy_out_btn.pack(side="right")

    co_wrap = tk.Frame(codex_out_inner, bg=C_SUBTLE, highlightbackground=C_BORDER, highlightthickness=1)
    co_wrap.grid(row=1, column=0, sticky="nsew")
    co_wrap.columnconfigure(0, weight=1)
    co_wrap.rowconfigure(0, weight=1)
    codex_output_box = tk.Text(co_wrap, wrap="word", font=font_mono, bg=C_SUBTLE, fg=C_TEXT, relief="flat", padx=10, pady=8)
    co_sb = ttk.Scrollbar(co_wrap, orient="vertical", command=codex_output_box.yview)
    codex_output_box.configure(yscrollcommand=co_sb.set, state="disabled")
    codex_output_box.grid(row=0, column=0, sticky="nsew")
    co_sb.grid(row=0, column=1, sticky="ns")

    guide_message = (
        "Hướng dẫn nhanh sử dụng Codex CLI:\n"
        "1. Chọn thư mục cần chỉnh sửa (mặc định là thư mục trợ lý hoặc dự án).\n"
        "2. Nhập yêu cầu bằng tiếng Việt (hoặc bấm nút mẫu / nút 'Mở Công cụ Codex CLI' khi có lỗi).\n"
        "3. Bấm '▶ Thực hiện bằng Codex' — kết quả chạy trực tiếp sẽ hiện tại đây.\n"
    )

    def clear_codex_output(initial_text=""):
        codex_output_box.configure(state="normal")
        codex_output_box.delete("1.0", "end")
        if initial_text:
            codex_output_box.insert("end", initial_text)
        codex_output_box.configure(state="disabled")

    def append_codex_output(chunk: str):
        codex_output_box.configure(state="normal")
        codex_output_box.insert("end", chunk)
        codex_output_box.see("end")
        codex_output_box.configure(state="disabled")

    def _copy_codex_output():
        txt = codex_output_box.get("1.0", "end").strip()
        if not txt:
            return
        copy_to_clipboard(txt)
        codex_copy_out_btn.configure(text="✓ Đã sao chép")
        window.after(2200, lambda: codex_copy_out_btn.configure(text="⧉ Sao chép kết quả"))

    codex_copy_out_btn.configure(command=_copy_codex_output)
    codex_clear_btn.configure(command=lambda: clear_codex_output(guide_message))
    clear_codex_output(guide_message)

    # =========================================================================
    # VIEW 7: DIAGNOSTICS & SUPPORT (HỆ THỐNG & HỖ TRỢ + SAFE DANGER ZONE)
    # =========================================================================
    view_diag, _diag_canvas, diag_body = make_scrollable_view(content_stack)

    diag_top = tk.Frame(diag_body, bg=C_CANVAS)
    diag_top.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    diag_top.columnconfigure(0, weight=1, uniform="dt2")
    diag_top.columnconfigure(1, weight=1, uniform="dt2")

    d_upd_o, d_upd_i = make_card(diag_top, pad_x=16, pad_y=14)
    d_upd_o.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
    tk.Label(d_upd_i, text="Cập nhật Em Trợ Lý từ GitHub", font=font_bold, bg=C_CARD, fg=C_TEXT).pack(anchor="w")
    tk.Label(
        d_upd_i,
        text=f"Phiên bản hiện tại: v{app_ver} ({platform.system()} {platform.machine()}).\nTự kiểm tra phát hành mới và giữ nguyên cấu hình cũ.",
        font=font_small,
        bg=C_CARD,
        fg=C_SUB,
        justify="left",
    ).pack(anchor="w", pady=(6, 10))
    diag_upd_btn = ttk.Button(d_upd_i, text="↻ Kiểm tra & Cập nhật phiên bản", style="SoftAccent.TButton")
    diag_upd_btn.pack(anchor="w")

    d_net_o, d_net_i = make_card(diag_top, pad_x=16, pad_y=14)
    d_net_o.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
    tk.Label(d_net_i, text="Kiểm tra máy & kết nối mạng", font=font_bold, bg=C_CARD, fg=C_TEXT).pack(anchor="w")
    diag_sys_var = tk.StringVar(value="Bấm nút bên dưới để kiểm tra dung lượng ổ đĩa, systemd --user và kết nối API.")
    tk.Label(d_net_i, textvariable=diag_sys_var, font=font_small, bg=C_CARD, fg=C_SUB, justify="left", wraplength=340).pack(
        anchor="w", pady=(6, 10)
    )
    diag_check_btn = ttk.Button(d_net_i, text="Kiểm tra hệ thống ngay", style="Secondary.TButton")
    diag_check_btn.pack(anchor="w")

    # 3x3 Recovery / Support / License Grid
    d_mid_o, d_mid_i = make_card(diag_body, pad_x=16, pad_y=14)
    d_mid_o.grid(row=1, column=0, sticky="ew", pady=(0, 12))
    d_mid_i.columnconfigure(0, weight=1)
    tk.Label(d_mid_i, text="Công cụ khôi phục, Hỗ trợ kỹ thuật & Bản quyền", font=font_section, bg=C_CARD, fg=C_TEXT).grid(
        row=0, column=0, sticky="w", pady=(0, 10)
    )
    d_grid = tk.Frame(d_mid_i, bg=C_CARD)
    d_grid.grid(row=1, column=0, sticky="ew")
    for c in range(3):
        d_grid.columnconfigure(c, weight=1, uniform="dg3")

    # Consolidated Safe Danger Zone
    danger_outer = tk.Frame(diag_body, bg=C_DANGER, highlightbackground=C_DANGER_LT, highlightthickness=1, padx=16, pady=14)
    danger_outer.grid(row=2, column=0, sticky="ew")
    danger_outer.columnconfigure(0, weight=1)
    tk.Label(
        danger_outer,
        text="Khu vực đặt lại hệ thống (Gỡ trợ lý cũ / Reset trắng như máy mới)",
        font=font_bold,
        bg=C_DANGER,
        fg=C_DANGER_TXT,
        anchor="w",
    ).grid(row=0, column=0, sticky="w")
    tk.Label(
        danger_outer,
        text="Chỉ dùng khi muốn gỡ sạch bản cài lỗi hoặc đưa ứng dụng về trạng thái trắng tinh ban đầu.",
        font=font_small,
        bg=C_DANGER,
        fg=C_DANGER_TXT,
        anchor="w",
    ).grid(row=1, column=0, sticky="w", pady=(2, 0))
    dz_btns = tk.Frame(danger_outer, bg=C_DANGER)
    dz_btns.grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))
    diag_uninstall_btn = ttk.Button(dz_btns, text="Gỡ trợ lý cũ", style="Secondary.TButton")
    diag_uninstall_btn.pack(side="left", padx=(0, 8))
    diag_reset_btn = ttk.Button(dz_btns, text="↺ Reset từ đầu", style="Danger.TButton")
    diag_reset_btn.pack(side="left")

    # =========================================================================
    # VIEW 8: ZALO QR (FIXED 264x264 PIXEL CONTAINER — NO TK UNIT EXPLOSION)
    # =========================================================================
    view_zalo, _zalo_canvas, zalo_body = make_scrollable_view(content_stack)
    z_outer, z_inner = make_card(zalo_body, pad_x=20, pad_y=18)
    z_outer.grid(row=0, column=0, sticky="ew")
    z_inner.columnconfigure(1, weight=1)

    qr_box_frame = tk.Frame(z_inner, bg=C_SUBTLE, width=268, height=268, highlightbackground=C_BORDER, highlightthickness=1)
    qr_box_frame.grid(row=0, column=0, rowspan=5, sticky="nw", padx=(0, 20))
    qr_box_frame.pack_propagate(False)
    qr_canvas_lbl = tk.Label(
        qr_box_frame,
        text="Bấm 'Tạo mã QR mới'\nđể hiển thị mã QR Zalo",
        bg=C_SUBTLE,
        fg=C_SUB,
        font=font_bold,
        justify="center",
        wraplength=240,
    )
    qr_canvas_lbl.pack(fill="both", expand=True)

    qr_status_var = tk.StringVar(value="Sẵn sàng tạo mã QR đăng nhập Zalo cá nhân trực tiếp trên màn hình.")
    qr_tg_var = tk.StringVar(value="")
    tk.Label(z_inner, text="Đăng nhập Zalo cá nhân bằng mã QR", font=font_h1, bg=C_CARD, fg=C_TEXT, anchor="w").grid(
        row=0, column=1, sticky="ew"
    )
    tk.Label(z_inner, textvariable=qr_status_var, font=font_bold, bg=C_CARD, fg=C_PRIMARY, anchor="w", wraplength=440, justify="left").grid(
        row=1, column=1, sticky="ew", pady=(8, 4)
    )
    tk.Label(z_inner, textvariable=qr_tg_var, font=font_small, bg=C_CARD, fg=C_SUCCESS_DOT, anchor="w", wraplength=440, justify="left").grid(
        row=2, column=1, sticky="ew", pady=(0, 10)
    )
    tk.Label(
        z_inner,
        text=(
            "1. Mở ứng dụng Zalo trên điện thoại → chọn biểu tượng Quét QR.\n"
            "2. Hướng camera vào mã QR bên trái (hoặc mã QR vừa gửi vào Telegram).\n"
            "3. Bấm 'Đăng nhập' trên điện thoại — trạng thái sẽ tự chuyển sang Đã kết nối!"
        ),
        font=font_small,
        bg=C_SUBTLE,
        fg=C_TEXT2,
        anchor="w",
        justify="left",
        padx=12,
        pady=10,
        wraplength=440,
    ).grid(row=3, column=1, sticky="ew", pady=(0, 12))

    z_btns = tk.Frame(z_inner, bg=C_CARD)
    z_btns.grid(row=4, column=1, sticky="w")
    qr_start_btn = ttk.Button(z_btns, text="Tạo mã QR mới", style="Primary.TButton")
    qr_start_btn.pack(side="left", padx=(0, 8))
    qr_stop_btn = ttk.Button(z_btns, text="Dừng phiên QR", style="Secondary.TButton")
    qr_stop_btn.pack(side="left", padx=(0, 8))
    ttk.Button(z_btns, text="Về Tổng quan", style="Secondary.TButton", command=lambda: navigate("home")).pack(side="left")

    qr_photo_ref = {"img": None, "mtime": 0.0}

    # =========================================================================
    # NAVIGATION & MODE SYNC
    # =========================================================================
    ALL_VIEWS = {
        "setup": view_setup,
        "dashboard": view_dashboard,
        "progress": view_progress,
        "modular": view_modular,
        "store": view_store,
        "codex": view_codex,
        "diag": view_diag,
        "zaloqr": view_zalo,
    }
    for v_frame in ALL_VIEWS.values():
        v_frame.grid(row=0, column=0, sticky="nsew")
        v_frame.grid_remove()

    def _set_nav_active(nav_key: str):
        for k, meta in nav_items.items():
            is_act = k == nav_key
            bg_c = C_INFO if is_act else C_CARD
            fg_c = C_PRIMARY if is_act else C_TEXT2
            ico_c = C_PRIMARY if is_act else C_SUB
            meta["row"].configure(bg=bg_c)
            meta["inner"].configure(bg=bg_c)
            meta["bar"].configure(bg=C_PRIMARY if is_act else C_CARD)
            meta["lbl"].configure(bg=bg_c, fg=fg_c, font=font_bold if is_act else font_regular)
            meta["ico"].configure(bg=bg_c, fg=ico_c)

    def sync_setup_mode_cards():
        cur = state["setup_mode"]
        for key, meta in combo_cards.items():
            active = key == cur
            bg_c = C_INFO if active else ("#F0FDF4" if key == "installed" else C_SUBTLE)
            bd_c = C_PRIMARY if active else (C_SUCCESS_BD if key == "installed" else C_BORDER)
            meta["frame"].configure(bg=bg_c, highlightbackground=bd_c, highlightthickness=2 if active else 1)
            meta["top"].configure(bg=bg_c)
            meta["dot"].configure(bg=bg_c, text="●" if active else "○", fg=C_PRIMARY if active else (C_SUCCESS_DOT if key == "installed" else C_MUTED))
            meta["title"].configure(bg=bg_c, fg=C_PRIMARY_HOV if active else C_TEXT)
            meta["sub"].configure(bg=bg_c)

        if state["manage_edit"]:
            step1_outer.grid_remove()
            dev3_ready_outer.grid_remove()
            manage_edit_banner.grid(row=0, column=0, sticky="ew", pady=(0, 10))
            step2_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
            set_adv_expanded(True)
        else:
            manage_edit_banner.grid_remove()
            step1_outer.grid(row=1, column=0, sticky="ew", pady=(0, 12))
            if cur == "dev3":
                step2_outer.grid_remove()
                dev3_ready_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
            else:
                dev3_ready_outer.grid_remove()
                step2_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        sync_footer_bar()

    def sync_footer_bar():
        v = state["active_view"]
        is_busy = state["busy"]
        if is_busy:
            stop_task_btn.pack(side="left", padx=(0, 8), before=exit_btn)
            exit_btn.configure(text="Dừng & Thoát", style="Danger.TButton")
            primary_action_btn.pack_forget()
            footer_hint_var.set("Tiến trình đang chạy — bạn có thể bấm 'Dừng lại' bất kỳ lúc nào.")
            return
        stop_task_btn.pack_forget()
        exit_btn.configure(text="Thoát", style="Secondary.TButton")

        show_primary = True
        if v == "setup":
            if state["manage_edit"]:
                primary_action_btn.configure(text="Lưu thay đổi", command=start)
                footer_hint_var.set("Chế độ sửa nhanh: bấm 'Lưu thay đổi' để cập nhật cấu hình & khởi động lại Gateway.")
            elif state["setup_mode"] == "dev3":
                primary_action_btn.configure(text="Cài ngay 3 món (1 chạm)", command=lambda: start_modular_components(["codex-cli", "antigravity-ide", "codex-extension"]))
                footer_hint_var.set("Cài nhanh Codex CLI + Antigravity IDE + Codex Extension — không cần Telegram.")
            else:
                primary_action_btn.configure(text="Cài đặt trọn gói A–Z", command=start)
                footer_hint_var.set("Telegram tùy chọn — có thể bỏ trống. Luôn ưu tiên cài Codex CLI trước để tự sửa lỗi.")
        elif v == "dashboard":
            primary_action_btn.configure(text="Cấu hình nhanh", command=lambda: navigate("progress"))
            inst_root = find_installed_instance_root((variables["member"].get() or "emtroly").strip() or "emtroly")
            if inst_root:
                footer_hint_var.set("Em Trợ Lý đã sẵn sàng — chọn nhanh chức năng hoặc bấm 'Cấu hình nhanh'.")
            else:
                footer_hint_var.set("Chưa cài OpenClaw — bấm '← Cài đặt mới' để cài trợ lý, hoặc dùng Kho ứng dụng & Codex CLI.")
        elif v == "modular":
            primary_action_btn.configure(text="Cài / Cập nhật các phần đã chọn", command=start_selected_modular)
            footer_hint_var.set("Tích chọn các thành phần lõi muốn cài hoặc nâng cấp riêng lẻ.")
        elif v == "store" and store_active_cat["id"] == "skills":
            primary_action_btn.configure(
                text="⚡ Áp dụng trọn bộ Kho Skill",
                command=lambda: _apply_unix_skill_pack("skill-pack-all-customer", "Trọn bộ Kho Skill Khách Hàng"),
            )
            footer_hint_var.set("Đồng bộ nhanh toàn bộ kỹ năng vào Em Trợ Lý, Codex CLI & Antigravity IDE.")
        else:
            show_primary = False
            hints = {
                "progress": "Theo dõi 5 bước cài đặt tự động. Khi có lỗi sẽ hiện nút sao chép lỗi cho Codex CLI.",
                "codex": "Nhập yêu cầu tiếng Việt để Codex CLI tự kiểm tra và sửa lỗi ngay tại chỗ.",
                "diag": "Chẩn đoán hệ thống, xuất báo cáo hỗ trợ hoặc đặt lại từ đầu.",
                "zaloqr": "Quét mã QR Zalo trực tiếp bằng điện thoại để kết nối ngay.",
                "store": "Cài đặt ứng dụng mở rộng, chỉnh API Key (.env) và đồng bộ Kho Skill từ GitHub.",
            }
            footer_hint_var.set(hints.get(v, ""))

        if show_primary:
            if not primary_action_btn.winfo_ismapped():
                primary_action_btn.pack(side="left")
        else:
            primary_action_btn.pack_forget()

    def navigate(nav_key: str):
        # Map sidebar key to actual view frame + header title/subtitle
        target_view = nav_key
        highlight_nav = nav_key
        state["manage_edit"] = False

        if nav_key in {"store", "skills"} and state.get("active_view") != nav_key:
            store_search_var.set("")

        if nav_key == "home":
            if state["installed_mode"]:
                target_view = "dashboard"
                hdr_title_var.set("Bảng điều khiển tổng quan")
                hdr_sub_var.set("Quản lý OpenClaw Gateway, Telegram Bot, Zalo cá nhân & Codex CLI")
            else:
                target_view = "setup"
                hdr_title_var.set("Cài đặt nhanh trọn gói A–Z")
                hdr_sub_var.set(f"v{app_ver} ({platform.system()}) · Ưu tiên cài Codex CLI → Antigravity → OpenClaw & Zalo")
        elif nav_key == "progress":
            if state["installed_mode"] and not state["busy"]:
                target_view = "setup"
                state["manage_edit"] = True
                hdr_title_var.set("Cấu hình & Chỉnh sửa nhanh")
                hdr_sub_var.set("Cập nhật nhanh Model, Owner/Group, Token hoặc phong cách trả lời của trợ lý")
            else:
                target_view = "progress"
                hdr_title_var.set("Tiến trình cài đặt tự động A–Z")
                hdr_sub_var.set("Theo dõi từng bước cài đặt & chẩn đoán chi tiết khi có sự cố")
        elif nav_key == "modular":
            target_view = "modular"
            hdr_title_var.set("Cài đặt từng phần thủ công (Lõi)")
            hdr_sub_var.set("Cài riêng hoặc cập nhật Codex CLI, Antigravity IDE, Extension & OpenClaw")
            refresh_modular_status()
        elif nav_key == "store":
            target_view = "store"
            if store_active_cat["id"] == "skills":
                store_active_cat["id"] = "all"
            hdr_title_var.set("Kho ứng dụng mở rộng")
            hdr_sub_var.set("Cài thêm ứng dụng AI, quản lý API Key (.env) và cập nhật kỹ năng")
            refresh_store_view()
        elif nav_key == "skills":
            target_view = "store"
            store_active_cat["id"] = "skills"
            hdr_title_var.set("Kho Skill Khách Hàng (1 chạm · Đồng bộ GitHub)")
            hdr_sub_var.set("Đồng bộ kỹ năng vào Em Trợ Lý, Codex CLI & Antigravity IDE chỉ với 1 chạm")
            refresh_store_view()
        elif nav_key == "codex":
            target_view = "codex"
            hdr_title_var.set("Chỉnh sửa nhanh bằng Codex CLI")
            hdr_sub_var.set("Giao yêu cầu tiếng Việt hoặc dán lỗi cài đặt để Codex CLI tự sửa trực tiếp")
            refresh_codex_state()
        elif nav_key == "diag":
            target_view = "diag"
            hdr_title_var.set("Chẩn đoán hệ thống & Hỗ trợ")
            hdr_sub_var.set("Kiểm tra máy, xuất báo cáo kỹ thuật, quản lý bản quyền & đặt lại hệ thống")
        elif nav_key == "zaloqr":
            target_view = "zaloqr"
            highlight_nav = "home"
            hdr_title_var.set("Đăng nhập Zalo cá nhân bằng mã QR")
            hdr_sub_var.set("Quét QR trực tiếp trên màn hình và đồng bộ ảnh QR về Telegram Owner")

        state["active_view"] = target_view
        for k, f in ALL_VIEWS.items():
            if k == target_view:
                f.grid()
                f.lift()
            else:
                f.grid_remove()
        _set_nav_active(highlight_nav)
        if target_view == "setup":
            sync_setup_mode_cards()
        else:
            sync_footer_bar()

    def sync_sidebar_mode_labels():
        if state["installed_mode"]:
            nav_items["home"]["var"].set("Tổng quan")
            nav_items["progress"]["var"].set("Cấu hình nhanh")
            inst_root = find_installed_instance_root((variables["member"].get() or "emtroly").strip() or "emtroly")
            if inst_root:
                sb_inst_dot.configure(fg=C_SUCCESS_DOT)
                sb_inst_var.set("Đã cài đặt · Sẵn sàng")
                sb_inst_lbl.configure(fg=C_SUCCESS_TXT)
            else:
                sb_inst_dot.configure(fg=C_WARN_DOT)
                sb_inst_var.set("Chưa cài OpenClaw")
                sb_inst_lbl.configure(fg=C_WARN_TXT)
            already_installed_hdr_btn.pack_forget()
            sb_zalo_pill.grid()
        else:
            nav_items["home"]["var"].set("Cài đặt nhanh")
            nav_items["progress"]["var"].set("Tiến trình cài đặt")
            sb_inst_dot.configure(fg=C_MUTED)
            sb_inst_var.set("Chưa cài đặt")
            sb_inst_lbl.configure(fg=C_SUB)
            if not already_installed_hdr_btn.winfo_ismapped():
                already_installed_hdr_btn.pack(side="left", padx=(0, 8), before=update_hdr_btn)
            sb_zalo_pill.grid_remove()
            header_zalo_badge.pack_forget()

    def set_zalo_connected_ui(connected: bool):
        state["zalo_connected"] = bool(connected)
        if connected:
            sb_zalo_pill.configure(text="✓ Zalo: Đã kết nối", bg=C_SUCCESS, fg=C_SUCCESS_TXT, highlightbackground="#6EE7B7")
            if state["installed_mode"] and not header_zalo_badge.winfo_ismapped():
                header_zalo_badge.pack(side="left", padx=(0, 8), before=update_hdr_btn)
        else:
            sb_zalo_pill.configure(text="● Zalo: Chưa kết nối", bg=C_WARN, fg=C_WARN_TXT, highlightbackground=C_WARN_BD)
            header_zalo_badge.pack_forget()

    sb_zalo_pill.bind("<Button-1>", lambda _e: navigate("zaloqr"))
    header_zalo_badge.bind("<Button-1>", lambda _e: navigate("zaloqr"))

    # =========================================================================
    # ERROR DISPLAY, COPY FOR CODEX CLI & EXPORT SUPPORT REPORT
    # =========================================================================
    def export_support_report():
        desktop = Path.home() / "Desktop"
        out_dir = desktop if desktop.is_dir() else Path.home()
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_file = out_dir / f"emtroly-support-report-{ts}.txt"
        secrets_tuple = (variables["telegram_token"].get(), variables["ai_api_key"].get())
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        sections = [
            f"=== BÁO CÁO HỖ TRỢ KỸ THUẬT EM TRỢ LÝ v{app_ver} ===",
            f"Thời điểm : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"Hệ điều hành: {platform.system()} {platform.release()} ({platform.machine()})",
            f"Thư mục trợ lý: {inst_root or 'Chưa cài'}",
            f"Codex CLI : {find_codex_binary() or 'Chưa tìm thấy'}",
            f"Node.js   : {find_node_binary() or 'Chưa tìm thấy'}",
            "",
        ]
        if state["last_error_report"]:
            sections.append("=== SỰ CỐ GẦN NHẤT ===")
            sections.append(state["last_error_report"])
            sections.append("")
        if state["install_logs"] or state["mod_logs"]:
            sections.append("=== NHẬT KÝ CÀI ĐẶT GẦN NHẤT ===")
            sections.extend((state["install_logs"] + state["mod_logs"])[-80:])
            sections.append("")
        if inst_root and (inst_root / "logs").is_dir():
            for lf in sorted((inst_root / "logs").glob("*.log")):
                try:
                    tail = lf.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
                    sections.append(f"=== LOG: {lf.name} ===")
                    sections.extend(scrub_all_secrets(ln, secrets_tuple) for ln in tail)
                    sections.append("")
                except OSError:
                    pass
        try:
            out_file.write_text("\n".join(sections), encoding="utf-8")
            messagebox.showinfo("Đã xuất báo cáo hỗ trợ", f"✓ Đã lưu báo cáo (đã ẩn toàn bộ mã bí mật) tại:\n{out_file}")
            _open_path_in_os(out_dir)
        except OSError as exc:
            messagebox.showerror("Không thể xuất báo cáo", str(exc))

    def mirror_error_to_codex(full_report: str, stage_label: str, summary: str, error_code: str = "", *, is_modular: bool = False):
        header_tag = "=== CHI TIẾT LỖI THÀNH PHẦN GẦN NHẤT ===" if is_modular else "=== CHI TIẾT LỖI GẦN NHẤT TRÊN GIAO DIỆN ==="
        clear_codex_output(
            f"{header_tag}\n\n{full_report}\n\n"
            "(Bấm nút '▶ Thực hiện bằng Codex' phía trên để giao yêu cầu cho Codex CLI xử lý trực tiếp.)\n"
        )
        cur_prompt = codex_prompt_box.get("1.0", "end").strip()
        if not cur_prompt:
            set_codex_prompt(build_codex_fix_prompt(stage_label, summary, error_code))

    def launch_codex_auto_fix():
        if not state["last_error_report"]:
            set_codex_prompt(
                "Hãy kiểm tra toàn bộ cài đặt Em Trợ Lý (OpenClaw, Gateway, Telegram, Zalo, Codex CLI) trên máy này, "
                "tìm nguyên nhân lỗi (nếu có), tự khắc phục và tóm tắt ngắn gọn kết quả."
            )
        else:
            set_codex_prompt(
                build_codex_fix_prompt(
                    state["last_error_stage"] or "Cài đặt Em Trợ Lý",
                    state["last_error_summary"] or "Sự cố cài đặt",
                    state["last_error_code"],
                )
            )
        navigate("codex")
        if find_codex_binary():
            run_codex_task()
        else:
            messagebox.showwarning(
                "Chưa thấy Codex CLI",
                "Chưa tìm thấy tệp thực thi Codex CLI trên máy. Hãy bấm 'Cài từng phần (Lõi)' để cài mục 01 (Codex CLI) trước, hoặc bấm '⧉ Sao chép lỗi' để gửi hỗ trợ.",
            )

    def show_rich_failure_diagnostics(summary: str, *, error_code: str = "", technical_lines=(), is_modular: bool = False, stage_override: str = ""):
        secrets_tuple = (variables["telegram_token"].get(), variables["ai_api_key"].get())
        safe_summary = scrub_all_secrets(summary, secrets_tuple)
        stage_lbl = stage_override or dict(INSTALL_STEPS).get(state["current_step"], "Cài đặt Em Trợ Lý")
        logs_src = list(technical_lines or [])
        if not logs_src:
            logs_src = list(state["mod_logs"] if is_modular else state["install_logs"])[-35:]

        full_report = build_codex_error_report(
            stage_lbl,
            safe_summary,
            error_code=error_code,
            technical_lines=logs_src,
            secrets=secrets_tuple,
            kind_label="Thành phần đang cài" if is_modular else "Hạng mục thực hiện",
        )
        state["last_error_report"] = full_report
        state["last_error_summary"] = safe_summary
        state["last_error_stage"] = stage_lbl
        state["last_error_code"] = error_code

        mirror_error_to_codex(full_report, stage_lbl, safe_summary, error_code, is_modular=is_modular)

        if is_modular:
            mod_prog_outer.configure(bg=C_DANGER, highlightbackground=C_DANGER_BD)
            mod_prog_lbl.configure(bg=C_DANGER, fg=C_DANGER_TXT)
            mod_progress_bar.configure(style="Red.Horizontal.TProgressbar", mode="determinate", value=100)
            mod_err_stage_pill.configure(text=stage_lbl)
            mod_err_sum_var.set(safe_summary)
            mod_err_text.configure(state="normal")
            mod_err_text.delete("1.0", "end")
            mod_err_text.insert("1.0", full_report)
            mod_err_text.configure(state="disabled")
            mod_err_copy_btn.configure(text="⧉ Sao chép lỗi cho Codex CLI")
            mod_err_outer.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        else:
            prog_card_outer.configure(bg=C_DANGER, highlightbackground=C_DANGER_BD)
            prog_top_row.configure(bg=C_DANGER)
            prog_status_lbl.configure(bg=C_DANGER, fg=C_DANGER_TXT)
            prog_pct_lbl.configure(bg=C_DANGER, fg=C_DANGER_BTN)
            prog_pct_var.set("Gặp sự cố")
            install_progress_bar.configure(style="Red.Horizontal.TProgressbar", mode="determinate", value=100)
            set_checklist_step(state["current_step"], "error")
            autoheal_note_outer.grid_remove()

            err_stage_pill.configure(text=stage_lbl)
            err_summary_var.set(safe_summary)
            err_detail_text.configure(state="normal")
            err_detail_text.delete("1.0", "end")
            err_detail_text.insert("1.0", full_report)
            err_detail_text.configure(state="disabled")
            err_copy_btn.configure(text="⧉ Sao chép lỗi")
            err_card_outer.grid(row=3, column=0, sticky="ew", pady=(0, 12))

    def _copy_error_btn_click(btn_widget):
        if not state["last_error_report"]:
            return
        copy_to_clipboard(state["last_error_report"])
        btn_widget.configure(text="✓ Đã sao chép cho Codex CLI")
        restore_txt = "⧉ Sao chép lỗi" if btn_widget is err_copy_btn else "⧉ Sao chép lỗi cho Codex CLI"
        window.after(2600, lambda: btn_widget.configure(text=restore_txt))

    err_copy_btn.configure(command=lambda: _copy_error_btn_click(err_copy_btn))
    err_open_codex_btn.configure(command=lambda: navigate("codex"))
    err_autoheal_btn.configure(command=launch_codex_auto_fix)
    err_back_setup_btn.configure(command=lambda: navigate("home"))
    err_export_btn.configure(command=export_support_report)

    mod_err_copy_btn.configure(command=lambda: _copy_error_btn_click(mod_err_copy_btn))
    mod_err_open_codex_btn.configure(command=lambda: navigate("codex"))
    mod_autoheal_btn.configure(command=launch_codex_auto_fix)
    mod_export_btn.configure(command=export_support_report)

    dash_autoheal_btn.configure(command=launch_codex_auto_fix)
    dash_export_btn.configure(command=export_support_report)

    # =========================================================================
    # TELEGRAM AUTO-FETCH & CONNECTION TEST (BUG-FIXED CLOSURE)
    # =========================================================================
    def do_auto_fetch_ids():
        tok = telegram.normalize_token(variables["telegram_token"].get())
        if not tok:
            messagebox.showwarning("Thiếu Bot Token", "Hãy dán Telegram Bot Token trước rồi bấm Lấy ID tự động.")
            return
        variables["telegram_token"].set(tok)
        fetch_btn.state(["disabled"])
        set_live_banner("Đang đọc tin nhắn gần nhất từ Telegram Bot để lấy Owner ID & Group ID...", "info")

        def _run_fetch():
            try:
                res = telegram.fetch_ids_from_updates(tok)
                owners = [str(x).strip() for x in (res.get("owners") or []) if str(x).strip()]
                groups = [str(x).strip() for x in (res.get("groups") or []) if str(x).strip()]
                uname = str(res.get("bot_username") or "Bot")
                priv_warn = str(res.get("privacy_warning") or "").strip()

                def _apply_ok():
                    try:
                        fetch_btn.state(["!disabled"])
                        if owners:
                            variables["owner_ids"].set(",".join(owners))
                            variables["qr_owner_id"].set(owners[0])
                        if groups:
                            variables["group_id"].set(",".join(groups))
                        set_adv_expanded(True)
                        if owners or groups:
                            msg_ok = (
                                f"✓ Kết nối {uname} thành công! Đã tự điền Owner ID: {', '.join(owners) or '(trống)'}"
                                f" · Group ID: {', '.join(groups) or '(trống)'}"
                            )
                            if priv_warn:
                                msg_ok += f"\n{priv_warn}"
                            set_live_banner(msg_ok, "ok")
                        else:
                            msg_warn = (
                                f"✓ Kết nối {uname} thành công nhưng chưa thấy tin nhắn mới. "
                                "Hãy nhắn /start cho bot trên Telegram rồi bấm 'Lấy ID tự động' lại."
                            )
                            if priv_warn:
                                msg_warn += f"\n{priv_warn}"
                            set_live_banner(msg_warn, "warn")
                    except Exception as ui_exc:
                        set_live_banner(f"Không cập nhật được ID lên giao diện: {ui_exc}", "err")

                window.after(0, _apply_ok)
            except Exception as exc:
                err_txt = strip_ansi(str(exc), tok)

                def _apply_err():
                    fetch_btn.state(["!disabled"])
                    set_live_banner(f"Không lấy được ID tự động: {err_txt}", "err")

                window.after(0, _apply_err)

        threading.Thread(target=_run_fetch, daemon=True).start()

    def do_test_connection():
        tok = telegram.normalize_token(variables["telegram_token"].get())
        key_v = variables["ai_api_key"].get().strip()
        base_u = variables["base_url"].get().strip() or "https://codex.anhlaptrinh.vn/v1"
        mdl = variables["model"].get().strip() or "gpt-6.2-sol"
        test_btn.state(["disabled"])
        set_live_banner("Đang kiểm tra kết nối Provider AI & Bot Telegram...", "info")

        def _run_test():
            parts = []
            level = "ok"
            try:
                if key_v:
                    verified_m = provider.verify(base_u, key_v, mdl)
                    parts.append(f"AI Provider: OK ({verified_m})")
                else:
                    parts.append("AI Provider: chưa nhập API Key")
                    level = "warn"
            except Exception as exc:
                parts.append(f"AI Provider lỗi: {scrub_all_secrets(str(exc), (key_v,))}")
                level = "err"
            try:
                if tok:
                    bi = telegram.verify_bot(tok)
                    parts.append(f"Telegram Bot: OK (@{bi.get('username', '?')})")
                else:
                    parts.append("Telegram: bỏ trống (tùy chọn)")
            except Exception as exc:
                parts.append(f"Telegram lỗi: {scrub_all_secrets(str(exc), (tok,))}")
                level = "err"
            msg_out = " · ".join(parts)
            window.after(0, lambda: (test_btn.state(["!disabled"]), set_live_banner(msg_out, level)))

        threading.Thread(target=_run_test, daemon=True).start()

    fetch_btn.configure(command=do_auto_fetch_ids)
    test_btn.configure(command=do_test_connection)

    # =========================================================================
    # UPDATES (GITHUB APP UPDATE + OPENCLAW VERSION CHECK)
    # =========================================================================
    def open_release_page():
        info = update_state.get("info") or {}
        url = info.get("release_url") or f"https://github.com/{updater.OFFICIAL_REPO}/releases/latest"
        webbrowser.open(url)

    def _get_openclaw_update_state():
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        if not inst_root:
            return None, {"installed": False, "needs_upgrade": False}
        try:
            ver_info = runner.get_openclaw_version_info(inst_root, source, home=Path.home())
        except Exception:
            ver_info = {"installed": False, "needs_upgrade": False}
        return inst_root, ver_info

    def sync_openclaw_update_indicators():
        info = update_state.get("info") or {}
        if info.get("has_update"):
            return
        inst_root, oc_ver = _get_openclaw_update_state()
        if inst_root and oc_ver.get("installed") and oc_ver.get("needs_upgrade"):
            t_ver = str(oc_ver.get("target_version") or "")
            c_ver = str(oc_ver.get("installed_version") or "?")
            update_pill_var.set(f"OPENCLAW v{t_ver}")
            update_hdr_btn.configure(text=f"↑ Cập nhật OpenClaw v{t_ver}", style="Primary.TButton")
            sb_upd_link.configure(text=f"↑ OpenClaw v{t_ver}")
            update_banner_var.set(f"OpenClaw trên máy đang là v{c_ver} — đã có bản v{t_ver} mới hơn (giữ nguyên dữ liệu & Zalo).")
            update_now_btn.configure(text="↑ Cập nhật OpenClaw", command=lambda: start_openclaw_upgrade(interactive=True))
            update_banner.grid()

    def start_openclaw_upgrade(interactive=True):
        if state["busy"]:
            return
        inst_root, oc_ver = _get_openclaw_update_state()
        if not inst_root or not oc_ver.get("installed"):
            if interactive:
                messagebox.showinfo("OpenClaw", "Chưa tìm thấy bản Em Trợ Lý nào để nâng cấp.")
            return
        t_ver = str(oc_ver.get("target_version") or "")
        state["busy"] = True
        sync_footer_bar()
        update_hdr_btn.state(["disabled"])
        update_now_btn.state(["disabled"])
        update_banner_var.set(f"Đang nâng cấp OpenClaw lên v{t_ver}...")
        update_banner.grid()

        def _bg_upg():
            try:
                res = runner.upgrade_openclaw_runtime(
                    inst_root,
                    Path.home(),
                    source,
                    progress=lambda msg: events.put(("oc_upg_progress", msg)),
                )
                events.put(("oc_upg_done", res))
            except Exception as exc:
                events.put(("oc_upg_error", scrub_all_secrets(str(exc))))

        threading.Thread(target=_bg_upg, daemon=True).start()

    def start_self_update():
        info = update_state.get("info") or {}
        if not info.get("has_update") or update_state["downloading"]:
            return
        update_state["downloading"] = True
        update_now_btn.state(["disabled"])
        update_dismiss_btn.state(["disabled"])
        update_hdr_btn.state(["disabled"])
        update_banner_var.set(f"Đang tải Em Trợ Lý v{info.get('latest_version', '')} từ GitHub...")

        def _bg_dl():
            try:
                dl = updater.download_and_verify_update(info, progress=lambda m: update_events.put(("dl_progress", m)))
                res = updater.apply_and_relaunch_update(dl["archive_path"], info, progress=lambda m: update_events.put(("dl_progress", m)))
                update_events.put(("apply_done", res))
            except Exception as exc:
                update_events.put(("apply_error", str(exc)))

        threading.Thread(target=_bg_dl, daemon=True).start()

    def start_update_check(interactive=True):
        if update_state["checking"] or update_state["downloading"]:
            return
        update_state["checking"] = True
        update_hdr_btn.configure(text="Đang kiểm tra...")
        update_hdr_btn.state(["disabled"])

        def _bg_chk():
            res = updater.check_for_updates(app_ver)
            update_events.put(("check_done", (res, interactive)))

        threading.Thread(target=_bg_chk, daemon=True).start()

    def _on_header_update_click():
        info = update_state.get("info") or {}
        if info.get("has_update"):
            start_self_update()
            return
        inst_root, oc_ver = _get_openclaw_update_state()
        if inst_root and oc_ver.get("installed") and oc_ver.get("needs_upgrade"):
            start_openclaw_upgrade(interactive=True)
            return
        start_update_check(interactive=True)

    update_hdr_btn.configure(command=_on_header_update_click)
    sb_upd_link.bind("<Button-1>", lambda _e: _on_header_update_click())
    diag_upd_btn.configure(command=lambda: start_update_check(interactive=True))
    update_gh_btn.configure(command=open_release_page)
    update_now_btn.configure(command=start_self_update)
    update_dismiss_btn.configure(command=update_banner.grid_remove)

    # =========================================================================
    # DASHBOARD & INSTALLED MODE HELPERS
    # =========================================================================
    def _resolve_unix_gateway_url():
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        port_v = 19789
        tok_v = "emtroly"
        if inst_root and (inst_root / "openclaw.json").is_file():
            try:
                cfg = json.loads((inst_root / "openclaw.json").read_text(encoding="utf-8"))
                gw = cfg.get("gateway") or {}
                if gw.get("port"):
                    port_v = int(gw["port"])
                auth_t = (gw.get("auth") or {}).get("token")
                if auth_t:
                    tok_v = str(auth_t)
            except Exception:
                pass
        return f"http://127.0.0.1:{port_v}/?token={tok_v}"

    def _set_bento_badge(key: str, text_v: str, ok_level: str):
        pal = {
            "ok": (C_SUCCESS, C_SUCCESS_TXT),
            "warn": (C_WARN, C_WARN_TXT),
            "err": (C_DANGER, C_DANGER_BTN),
            "idle": (C_SUBTLE, C_SUB),
        }.get(ok_level, (C_SUBTLE, C_SUB))
        dash_card_vars[key]["badge"].configure(text=text_v, bg=pal[0], fg=pal[1])

    def refresh_unix_dashboard():
        member_val = (variables["member"].get() or "emtroly").strip() or "emtroly"
        inst_root = find_installed_instance_root(member_val)
        codex_bin = find_codex_binary()
        assumed = license_gate.is_assumed_installed()
        state["installed_mode"] = bool(inst_root or assumed)
        sync_sidebar_mode_labels()

        name_disp = variables["assistant_name"].get().strip() or "Em Trợ Lý"
        if inst_root:
            dash_title_var.set(f"{name_disp} đã sẵn sàng trên máy")
            port_v = 19789
            tg_ok = False
            zalo_ok = (inst_root / "workspace/skills/telegram-zalo-owner-login/SKILL.md").is_file()
            try:
                cfg = json.loads((inst_root / "openclaw.json").read_text(encoding="utf-8"))
                port_v = int((cfg.get("gateway") or {}).get("port") or 19789)
                tg_ok = bool(((cfg.get("channels") or {}).get("telegram") or {}).get("enabled"))
            except Exception:
                pass
            dash_sub_var.set(f"Thư mục: {inst_root} · Model: {variables['model'].get()} · Gateway: 127.0.0.1:{port_v}")

            # Probe local gateway port quickly
            gw_up = False
            try:
                with socket.create_connection(("127.0.0.1", port_v), timeout=0.6):
                    gw_up = True
            except OSError:
                gw_up = False

            _set_bento_badge("gw", "Đang chạy" if gw_up else "Chưa chạy", "ok" if gw_up else "warn")
            dash_card_vars["gw"]["desc"].set(
                (
                    f"Gateway lắng nghe tại cổng {port_v} ("
                    + ("process người dùng" if (inst_root and (Path(inst_root) / "user-gateway.cjs").is_file()) else "systemd --user")
                    + ")."
                ) if gw_up else f"Không kết nối được cổng {port_v}. Bấm Khởi động lại hoặc Tự sửa bằng Codex."
            )
            _set_bento_badge("tg", "Đã bật" if tg_ok else "Tùy chọn", "ok" if tg_ok else "idle")
            dash_card_vars["tg"]["desc"].set(
                "Bot Telegram đã cấu hình trong openclaw.json." if tg_ok else "Chưa bật Telegram Bot (có thể cấu hình bất kỳ lúc nào)."
            )
            _set_bento_badge("zalo", "Đã cài Zalo" if zalo_ok else "Chưa cài", "ok" if zalo_ok else "warn")
            dash_card_vars["zalo"]["desc"].set(
                "Hỗ trợ quét QR trực tiếp & lệnh /zaloqr, /zalostatus." if zalo_ok else "Chưa cài kỹ năng Zalo cá nhân."
            )
            set_zalo_connected_ui(state["zalo_connected"])
        else:
            dash_title_var.set(f"{name_disp} (Chế độ quản lý nhanh)")
            dash_sub_var.set("Chưa phát hiện thư mục OpenClaw cục bộ — bạn có thể cài mới hoặc dùng Kho ứng dụng & Codex CLI.")
            for k in ("gw", "tg", "zalo"):
                _set_bento_badge(k, "Chưa cài", "idle")
                dash_card_vars[k]["desc"].set("Bấm '← Cài đặt mới' để cài đặt tự động từ A–Z.")

        _set_bento_badge("codex", "Sẵn sàng" if codex_bin else "Chưa cài", "ok" if codex_bin else "warn")
        dash_card_vars["codex"]["desc"].set(
            f"Codex CLI sẵn sàng tại {codex_bin}" if codex_bin else "Chưa tìm thấy Codex CLI — vào Cài từng phần (Lõi) để cài mục 01."
        )

    def open_assistant_folder_action():
        inst_root = find_installed_instance_root((variables["member"].get() or "emtroly").strip() or "emtroly")
        if not inst_root:
            messagebox.showinfo("Thư mục trợ lý", "Chưa tìm thấy Em Trợ Lý đã cài trên máy.")
            return
        _open_path_in_os(Path(inst_root))

    def restart_gateway_action():
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        if not inst_root:
            messagebox.showinfo("Gateway", "Chưa tìm thấy Em Trợ Lý đã cài trên máy.")
            return
        node_bin = find_node_binary()
        entry_js = find_openclaw_cli_entry(inst_root)
        if not (node_bin and entry_js and Path(entry_js).is_file()):
            messagebox.showwarning("Gateway", "Không tìm thấy runtime OpenClaw. Hãy bấm '★ Tự sửa lỗi bằng Codex'.")
            return
        env_g = os.environ.copy()
        env_g["OPENCLAW_STATE_DIR"] = str(inst_root)
        env_g["OPENCLAW_CONFIG_PATH"] = str(inst_root / "openclaw.json")
        try:
            helper = Path(inst_root) / "user_gateway_unix.py"
            if helper.is_file() and (Path(inst_root) / "user-gateway.cjs").is_file():
                restarted = subprocess.run([sys.executable, str(helper), "restart"], env=env_g, capture_output=True, text=True, timeout=90)
                if restarted.returncode != 0:
                    raise RuntimeError((restarted.stderr or "Gateway restart failed").strip())
            else:
                restarted = subprocess.run([str(node_bin), str(entry_js), "gateway", "restart"], env=env_g, capture_output=True, text=True, timeout=45)
                if restarted.returncode != 0:
                    started = subprocess.run([str(node_bin), str(entry_js), "gateway", "start"], env=env_g, capture_output=True, text=True, timeout=45)
                    if started.returncode != 0:
                        raise RuntimeError((started.stderr or restarted.stderr or "Gateway restart failed").strip())
            health = subprocess.run([str(node_bin), str(entry_js), "gateway", "health", "--json"], env=env_g, capture_output=True, text=True, timeout=30)
            refresh_unix_dashboard()
            if health.returncode == 0:
                messagebox.showinfo("OpenClaw Gateway", "✓ Gateway đã khởi động lại và đang khỏe.")
            else:
                messagebox.showwarning("OpenClaw Gateway", "Đã gửi lệnh khởi động lại, nhưng Gateway chưa báo khỏe. Hãy bấm '★ Tự sửa lỗi bằng Codex'.")
        except Exception as exc:
            messagebox.showerror("Lỗi Gateway", str(exc))

    def enter_installed_mode():
        license_gate.set_assumed_installed()
        state["installed_mode"] = True
        refresh_unix_dashboard()
        navigate("home")

    def exit_installed_mode_to_setup():
        license_gate.clear_assumed_installed()
        state["installed_mode"] = False
        sync_sidebar_mode_labels()
        navigate("home")

    already_installed_hdr_btn.configure(command=enter_installed_mode)
    dash_new_setup_btn.configure(command=exit_installed_mode_to_setup)
    dash_open_web_btn.configure(command=lambda: webbrowser.open(_resolve_unix_gateway_url()))
    dash_refresh_btn.configure(command=refresh_unix_dashboard)

    _make_bento_card(
        0,
        0,
        "gw",
        "OpenClaw Gateway",
        [("Khởi động lại Gateway", "Secondary.TButton", restart_gateway_action)],
    )
    _make_bento_card(
        0,
        1,
        "tg",
        "Kết nối Telegram Bot",
        [("Đổi Owner ID / Bot Token", "Secondary.TButton", lambda: navigate("progress"))],
    )
    def sync_zalo_addons_action():
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        if not inst_root:
            messagebox.showinfo("7 tính năng Zalo", "Chưa tìm thấy Em Trợ Lý đã cài trên máy. Hãy cài mục 04 trước.")
            return
        addons_script = next(
            (p for p in (source / "zalo/run_zalo_addons.py", inst_root / "module-catalog/zalo/run_zalo_addons.py") if p.is_file()),
            None,
        )
        if not addons_script:
            messagebox.showerror("7 tính năng Zalo", "Không tìm thấy tệp zalo/run_zalo_addons.py trong bộ cài.")
            return
        py_prefix = _resolve_unix_store_python()
        extra_args = ["--root", str(inst_root), "--home", str(Path.home()), "--apply", "--json"]
        node_b = find_node_binary()
        if node_b:
            extra_args.extend(["--node", str(node_b)])
        cmd = (
            python_exec.command(addons_script, *extra_args)
            if (py_prefix == [sys.executable] and getattr(sys, "frozen", False))
            else [*py_prefix, str(addons_script), *extra_args]
        )

        def _bg_zalo():
            try:
                proc = subprocess.run(
                    cmd,
                    env=_build_unix_store_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                )
                out = (proc.stdout or "").strip()
                data = json.loads(out[out.find("{"):]) if "{" in out else {}
                ok = proc.returncode == 0
                det = (proc.stderr or proc.stdout or "").strip()[-600:]
            except Exception as exc:
                ok, data, det = False, {}, str(exc)

            def _done_zalo():
                refresh_unix_dashboard()
                if ok:
                    cnt = int(data.get("addon_count") or data.get("applied_count") or 7)
                    messagebox.showinfo(
                        "Đồng bộ 7 tính năng Zalo thành công",
                        f"✓ Đã kích hoạt/đồng bộ {cnt} tính năng Zalo User (Voice STT, Delivery Guard, Human Takeover, Silent Archive, Auto-Bind Owner, Tra SĐT, Watchdog)!",
                    )
                else:
                    show_rich_failure_diagnostics(det or "Không đồng bộ được bộ tính năng Zalo", stage_override="Đồng bộ 7 tính năng Zalo")
                    navigate("progress")

            window.after(0, _done_zalo)

        threading.Thread(target=_bg_zalo, daemon=True).start()
        messagebox.showinfo("7 tính năng Zalo", "Đang đồng bộ 7 tính năng Zalo cá nhân ở chế độ nền...")

    _make_bento_card(
        1,
        0,
        "zalo",
        "Zalo cá nhân (/zaloqr)",
        [
            ("Quét QR Zalo", "SoftAccent.TButton", lambda: navigate("zaloqr")),
            ("Đồng bộ 7 tính năng Zalo", "Secondary.TButton", sync_zalo_addons_action),
        ],
    )
    _make_bento_card(
        1,
        1,
        "codex",
        "Antigravity & Codex CLI",
        [
            ("Cài / Sửa Antigravity", "Secondary.TButton", lambda: (navigate("modular"), start_modular_components(["codex-cli", "antigravity-ide", "codex-extension"]))),
            ("Dùng Codex CLI", "SoftAccent.TButton", lambda: navigate("codex")),
        ],
    )

    # =========================================================================
    # CODEX CLI RUNNER
    # =========================================================================
    def refresh_codex_state():
        codex_bin = find_codex_binary()
        if state["codex_busy"]:
            codex_state_var.set("● Codex CLI đang chạy yêu cầu trực tiếp...")
            codex_run_btn.state(["disabled"])
            codex_stop_btn.state(["!disabled"])
        elif codex_bin:
            codex_state_var.set(f"✓ Codex CLI sẵn sàng: {codex_bin}")
            codex_run_btn.state(["!disabled"])
            codex_stop_btn.state(["disabled"])
        else:
            codex_state_var.set("⚠ Chưa thấy Codex CLI — hãy cài mục 01 trong 'Cài từng phần (Lõi)' hoặc Cài trọn gói A–Z.")
            codex_run_btn.state(["!disabled"])
            codex_stop_btn.state(["disabled"])

    def stop_codex():
        proc = state.get("codex_proc")
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        state["codex_busy"] = False
        refresh_codex_state()

    def run_codex_task():
        if state["codex_busy"]:
            return
        prompt_val = codex_prompt_box.get("1.0", "end").strip()
        if not prompt_val:
            messagebox.showwarning("Thiếu yêu cầu", "Hãy nhập yêu cầu tiếng Việt cho Codex CLI trước khi chạy.")
            return
        codex_bin = find_codex_binary()
        if not codex_bin:
            messagebox.showwarning("Chưa có Codex CLI", "Chưa tìm thấy lệnh codex trên máy. Hãy cài mục 01 (Codex CLI) trước.")
            return
        ws = codex_dir_var.get().strip() or default_workspace_dir()
        if not Path(ws).is_dir():
            ws = str(Path.home())
            codex_dir_var.set(ws)

        sandbox_mode = "workspace-write" if allow_write_var.get() else "read-only"
        cmd = [
            str(codex_bin),
            "exec",
            "--skip-git-repo-check",
            "--color",
            "never",
            "--sandbox",
            sandbox_mode,
            "-C",
            ws,
            "-",
        ]
        state["codex_busy"] = True
        refresh_codex_state()
        append_codex_output(f"\n>>> [{datetime.now().strftime('%H:%M:%S')}] Bắt đầu chạy Codex CLI ({sandbox_mode}) tại {ws}\n")

        def _worker():
            exit_c = 1
            try:
                env_c = python_exec.restore_library_path(os.environ.copy())
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env_c,
                )
                state["codex_proc"] = proc
                if proc.stdin:
                    proc.stdin.write(prompt_val + "\n")
                    proc.stdin.close()
                if proc.stdout:
                    for ln in proc.stdout:
                        codex_events.put(("line", scrub_all_secrets(ln, (variables["telegram_token"].get(), variables["ai_api_key"].get()))))
                exit_c = proc.wait()
            except Exception as exc:
                codex_events.put(("line", f"Lỗi chạy Codex CLI: {exc}\n"))
            finally:
                state["codex_proc"] = None
                codex_events.put(("done", exit_c))

        threading.Thread(target=_worker, daemon=True).start()

    codex_run_btn.configure(command=run_codex_task)
    codex_stop_btn.configure(command=stop_codex)

    # =========================================================================
    # ZALO QR SESSION
    # =========================================================================
    def stop_qr_session():
        state["qr_stop"].set()
        proc = state.get("qr_proc")
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        state["qr_proc"] = None

    def start_qr_session():
        stop_qr_session()
        state["qr_stop"] = threading.Event()
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        if not inst_root:
            qr_status_var.set("Chưa tìm thấy Em Trợ Lý đã cài đặt trên máy.")
            return
        node_bin = find_node_binary()
        qr_script = source / "windows-installer/zalo-qr-session.mjs"
        if not (node_bin and qr_script.is_file()):
            qr_status_var.set("Thiếu Node.js hoặc tệp zalo-qr-session.mjs.")
            return

        tmp_dir = Path(tempfile.mkdtemp(prefix="emtroly-zalo-qr-"))
        state_file = tmp_dir / "state.json"
        img_file = tmp_dir / "qr.png"
        qr_photo_ref["img"] = None
        qr_photo_ref["mtime"] = 0.0
        qr_canvas_lbl.configure(image="", text="Đang khởi tạo phiên QR Zalo...\n(khoảng 3–5 giây)", bg=C_SUBTLE, fg=C_SUB)
        qr_status_var.set("Đang kết nối Gateway để tạo mã QR Zalo...")
        qr_tg_var.set("")

        def _watch():
            try:
                env_q = python_exec.restore_library_path(os.environ.copy())
                env_q["OPENCLAW_STATE_DIR"] = str(inst_root)
                env_q["OPENCLAW_CONFIG_PATH"] = str(inst_root / "openclaw.json")
                proc = subprocess.Popen(
                    [str(node_bin), str(qr_script), "--root", str(inst_root), "--state-file", str(state_file), "--qr-out", str(img_file)],
                    env=env_q,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                state["qr_proc"] = proc
                while not state["qr_stop"].is_set():
                    if state_file.is_file():
                        try:
                            st_doc = json.loads(state_file.read_text(encoding="utf-8"))
                            qr_events.put(("state", (st_doc, img_file)))
                            if st_doc.get("connected") is True:
                                break
                        except Exception:
                            pass
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
                rc = proc.poll()
                err_text = ""
                if rc not in (0, None) and proc.stderr:
                    try:
                        err_text = proc.stderr.read() or ""
                    except Exception:
                        err_text = ""
                qr_events.put(("done", (rc, err_text)))
            except Exception:
                qr_events.put(("done", (1, "")))

        threading.Thread(target=_watch, daemon=True).start()

    qr_start_btn.configure(command=start_qr_session)
    qr_stop_btn.configure(command=stop_qr_session)

    # =========================================================================
    # MODULAR INSTALL LOGIC
    # =========================================================================
    def refresh_modular_status():
        try:
            st_map = codex_setup.get_modular_status(preferred_member=variables["member"].get().strip() or "emtroly")
        except Exception:
            st_map = {}
        key_map = {
            "codex-cli": "codex_cli",
            "antigravity-ide": "antigravity_ide",
            "codex-extension": "codex_extension",
            "openclaw": "openclaw",
        }
        for ckey, mkey in key_map.items():
            info = st_map.get(mkey) or {}
            inst = bool(info.get("installed"))
            det = info.get("detail") or ("Đã cài đặt trên máy" if inst else "Chưa cài đặt")
            mod_status_vars[ckey].set(det)
            if inst:
                mod_badges[ckey].configure(text="✓ Đã cài", bg=C_SUCCESS, fg=C_SUCCESS_TXT, highlightbackground=C_SUCCESS_BD)
                mod_single_btns[ckey].configure(text="Cập nhật / Kiểm tra", command=lambda c=ckey: start_modular_components([c], force_reinstall=True))
            else:
                mod_badges[ckey].configure(text="Chưa cài", bg=C_CARD, fg=C_SUB, highlightbackground=C_BORDER)
                mod_single_btns[ckey].configure(text="Cài đặt", command=lambda c=ckey: start_modular_components([c], force_reinstall=False))

    mod_refresh_btn.configure(command=refresh_modular_status)

    def start_modular_components(components: list[str], force_reinstall: bool = False):
        if state["busy"] or not components:
            return
        values = collect_form_values()
        state["busy"] = True
        state["last_mod_selected"] = list(components)
        state["mod_logs"].clear()
        mod_err_outer.grid_remove()
        mod_prog_outer.configure(bg=C_INFO, highlightbackground=C_INFO_BD)
        mod_prog_lbl.configure(bg=C_INFO, fg=C_TEXT)
        mod_progress_bar.configure(style="Blue.Horizontal.TProgressbar", mode="indeterminate")
        mod_progress_bar.start(14)
        mod_prog_outer.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        mod_progress_var.set(f"Đang cài đặt thành phần: {', '.join(components)}...")
        for b in mod_single_btns.values():
            b.state(["disabled"])
        sync_footer_bar()
        if state["active_view"] != "modular":
            navigate("modular")

        def _work():
            try:
                res = runner.install_components(
                    components,
                    values,
                    source,
                    progress=lambda t: events.put(("mod_progress", t)),
                    force_reinstall=force_reinstall,
                )
                events.put(("mod_success", res))
            except Exception as err:
                msg = scrub_all_secrets(str(err), (values.get("telegram_token"), values.get("ai_api_key")))
                events.put(("mod_failure", {"message": msg, "code": type(err).__name__, "components": components, "tb": traceback.format_exc()}))

        threading.Thread(target=_work, daemon=True).start()

    def start_selected_modular():
        picked = [k for k, v in mod_checks.items() if v.get()]
        if not picked:
            messagebox.showwarning("Chưa chọn thành phần", "Hãy tích chọn ít nhất 1 thành phần muốn cài đặt.")
            return
        start_modular_components(picked)

    mod_retry_btn.configure(command=lambda: start_modular_components(state["last_mod_selected"] or ["codex-cli"], force_reinstall=True))

    # =========================================================================
    # STORE & SKILL PACKS LOGIC (WITH FIXED `platform` + `python_runtime`)
    # =========================================================================
    def load_store_catalog():
        for cand in (source / "profiles/apps-catalog.json", source / "apps-catalog.json"):
            if cand.is_file():
                try:
                    return json.loads(cand.read_text(encoding="utf-8"))
                except Exception:
                    return {}
        return {}

    def _resolve_unix_store_python() -> list[str]:
        dep_root = Path.home() / ".local/share/installer_emtroly/dependencies"
        if dep_root.is_dir():
            for d in sorted(dep_root.glob("python*"), reverse=True):
                for py_cand in (d / "bin/python3.12", d / "bin/python3"):
                    if py_cand.is_file():
                        return [str(py_cand)]
        if not getattr(sys, "frozen", False) and Path(sys.executable).is_file():
            return [str(sys.executable)]
        for sys_py in ("python3.12", "python3"):
            found = shutil.which(sys_py)
            if found:
                if platform.system() == "Darwin" and found == "/usr/bin/python3":
                    try:
                        clt = subprocess.run(["xcode-select", "-p"], stdin=subprocess.DEVNULL, capture_output=True, timeout=4)
                        if clt.returncode != 0:
                            continue
                    except (OSError, subprocess.SubprocessError):
                        continue
                return [found]
        try:
            installed_py = python_runtime.install(dep_root.resolve())
            if installed_py and Path(installed_py).is_file():
                return [str(installed_py)]
        except Exception:
            pass
        return python_exec.command("")[:-1]

    def _build_unix_store_env(extra_pythonpath: str = "") -> dict[str, str]:
        env_copy = python_exec.restore_library_path(os.environ.copy())
        dep_root = Path.home() / ".local/share/installer_emtroly/dependencies"
        extra_bins: list[str] = []
        if dep_root.is_dir():
            for d in sorted(dep_root.iterdir(), reverse=True):
                if d.is_dir():
                    extra_bins.append(str(d / "bin" if (d / "bin").is_dir() else d))
        for p in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
            if p.is_dir():
                extra_bins.append(str(p))
        cur_path = env_copy.get("PATH", "")
        env_copy["PATH"] = os.pathsep.join([*extra_bins, *([cur_path] if cur_path else [])])
        env_copy["PYTHONUTF8"] = "1"
        if extra_pythonpath:
            env_copy["PYTHONPATH"] = extra_pythonpath
        return env_copy

    def _load_skill_packs_catalog() -> dict:
        for cand in (source / "profiles/customer-skill-packs.json", source / "customer-skill-packs.json"):
            if cand.is_file():
                try:
                    return json.loads(cand.read_text(encoding="utf-8-sig"))
                except Exception:
                    return {}
        return {}

    def _resolve_unix_skill_pack_skills(pack_id: str) -> tuple[dict, list[str]]:
        doc = _load_skill_packs_catalog()
        pack_map = {str(p.get("id")): p for p in (doc.get("packs") or []) if p.get("id")}
        if pack_id not in pack_map:
            return {}, []
        excluded = {str(x).strip() for x in (doc.get("internal_exclude") or []) if x}
        visited: set[str] = set()
        ordered: list[str] = []

        def _visit(pid: str) -> None:
            if pid not in pack_map or pid in visited:
                return
            visited.add(pid)
            for child in pack_map[pid].get("includes_packs") or []:
                _visit(str(child).strip())
            ordered.append(pid)

        _visit(pack_id)
        skills: list[str] = []
        for pid in ordered:
            for sk in pack_map[pid].get("skills") or []:
                s_name = str(sk).strip()
                if s_name and s_name not in excluded and s_name not in skills:
                    skills.append(s_name)
        return pack_map[pack_id], skills

    def _is_unix_skill_pack_installed(pack_id: str) -> bool:
        if not pack_id:
            return False
        _, skills = _resolve_unix_skill_pack_skills(pack_id)
        if not skills:
            return False
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        if inst_root and (inst_root / "openclaw.json").is_file():
            ws = inst_root / "workspace/skills"
            return all((ws / sk / "SKILL.md").is_file() for sk in skills)
        receipt = Path.home() / ".local/share/installer_emtroly/skill-packs" / f"{pack_id}.json"
        if not receipt.is_file():
            return False
        codex_s = Path.home() / ".codex/skills"
        agy_s = Path.home() / ".agents/skills"
        return all((codex_s / sk / "SKILL.md").is_file() or (agy_s / sk / "SKILL.md").is_file() for sk in skills)

    def _show_unix_skill_pack_summary(pack_id: str, fallback_title: str = "") -> None:
        meta, skills = _resolve_unix_skill_pack_skills(pack_id)
        if not skills:
            messagebox.showinfo("Kho Skill", "Không đọc được danh sách kỹ năng của gói này.")
            return
        preview = ", ".join(skills[:18]) + (f", ... (+{len(skills) - 18} kỹ năng khác)" if len(skills) > 18 else "")
        messagebox.showinfo(
            fallback_title or meta.get("name", pack_id),
            f"{meta.get('description', '')}\n\n• Tổng cộng: {len(skills)} kỹ năng sạch\n• Đồng bộ vào: Em Trợ Lý, Codex CLI & Antigravity IDE\n\n{preview}",
        )

    def _apply_unix_skill_pack(pack_id: str, display_name: str = "") -> None:
        applier = source / "native/apply_skill_pack.py"
        if not applier.is_file():
            messagebox.showerror("Kho Skill", "Không tìm thấy native/apply_skill_pack.py.")
            return
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        py_prefix = _resolve_unix_store_python()
        extra_args = ["apply", "--pack", pack_id, "--json"]
        if inst_root:
            extra_args.extend(["--openclaw-root", str(inst_root)])
        cmd = python_exec.command(applier, *extra_args) if (py_prefix == [sys.executable] and getattr(sys, "frozen", False)) else [*py_prefix, str(applier), *extra_args]
        try:
            proc = subprocess.run(cmd, env=_build_unix_store_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "").strip()[-400:])
            out = (proc.stdout or "").strip()
            data = json.loads(out[out.find("{"):]) if "{" in out else {}
            cnt = int(data.get("skill_count") or 0)
            refresh_store_view()
            messagebox.showinfo("Đã áp dụng Kho Skill", f"✓ Đã áp dụng thành công {cnt} kỹ năng từ '{display_name or pack_id}'!")
        except Exception as exc:
            messagebox.showerror("Lỗi áp dụng Kho Skill", f"Không thể áp dụng gói '{pack_id}':\n{exc}")

    def _sync_unix_skills_from_github() -> None:
        applier = source / "native/apply_skill_pack.py"
        if not applier.is_file():
            messagebox.showerror("Kho Skill", "Không tìm thấy native/apply_skill_pack.py.")
            return
        inst_root = find_installed_instance_root(variables["member"].get().strip() or "emtroly")
        py_prefix = _resolve_unix_store_python()
        extra_args = ["sync-github", "--apply-all", "--json"]
        if inst_root:
            extra_args.extend(["--openclaw-root", str(inst_root)])
        cmd = python_exec.command(applier, *extra_args) if (py_prefix == [sys.executable] and getattr(sys, "frozen", False)) else [*py_prefix, str(applier), *extra_args]
        store_sync_gh_btn.configure(state="disabled", text="Đang tải từ GitHub...")

        def _worker():
            try:
                proc = subprocess.run(cmd, env=_build_unix_store_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
                if proc.returncode != 0:
                    raise RuntimeError((proc.stderr or proc.stdout or "").strip()[-400:])
                out = (proc.stdout or "").strip()
                data = json.loads(out[out.find("{"):]) if "{" in out else {}
                ok, err_m = True, ""
            except Exception as exc:
                data, ok, err_m = {}, False, str(exc)

            def _done():
                store_sync_gh_btn.configure(state="normal", text="↻ Cập nhật Skill từ GitHub")
                refresh_store_view()
                if ok:
                    messagebox.showinfo(
                        "Cập nhật từ GitHub thành công",
                        f"✓ Đã kéo bản mới nhất từ GitHub!\n• Đã tải: {int(data.get('fetched_customer_skills') or 0)} kỹ năng\n• Đang kích hoạt: {int(data.get('skill_count') or 0)} kỹ năng",
                    )
                else:
                    messagebox.showerror("Không thể cập nhật từ GitHub", err_m)

            window.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    store_sync_gh_btn.configure(command=_sync_unix_skills_from_github)

    def is_catalog_app_installed(app_item, st_map):
        act_type = (app_item.get("action_type") or "").strip().lower()
        if act_type == "modular":
            comps = [c.strip().lower() for c in (app_item.get("components") or []) if c]
            km = {"codex-cli": "codex_cli", "antigravity-ide": "antigravity_ide", "codex-extension": "codex_extension", "openclaw": "openclaw"}
            return bool(comps) and all(st_map.get(km.get(c, ""), {}).get("installed") for c in comps)
        if act_type == "zalo-plugin":
            ir = find_installed_instance_root(_current_store_member())
            return bool(ir and (ir / "workspace/skills/telegram-zalo-owner-login/SKILL.md").is_file())
        if act_type == "video-factory":
            ir = find_installed_instance_root(_current_store_member())
            if ir and (ir / "video-factory/make_reel.py").is_file():
                return True
            if (Path.home() / ".local/share/installer_emtroly/apps/video-factory-ai/video-factory/make_reel.py").is_file():
                return True
        if app_item.get("id") in ("higgsfield-video-mcp", "beatapi-video-mcp"):
            ir = find_installed_instance_root(_current_store_member())
            if ir and (ir / f"module-state/{app_item.get('id')}.json").is_file():
                return True
        if act_type == "skill-pack":
            return _is_unix_skill_pack_installed((app_item.get("skill_pack_id") or app_item.get("id") or "").strip())
        detect_path = (app_item.get("unix_detect_path") or app_item.get("detect_path") or "").strip()
        if detect_path:
            if Path(os.path.expanduser(detect_path.replace("%USERPROFILE%", str(Path.home())).replace("\\", "/"))).exists():
                return True
        detect_cmd = (app_item.get("detect_command") or "").strip()
        return bool(detect_cmd and shutil.which(detect_cmd))

    def open_video_app_telegram_dialog(app_item, installed, force_reinstall=False):
        app_id_val = str(app_item.get("id") or "")
        app_title = app_item.get("name", "Ứng dụng Video")
        rel_script = (app_item.get("unix_script") or app_item.get("install_script") or "").strip().replace("\\", "/")
        script_path = source / rel_script if rel_script else None
        if not (script_path and script_path.is_file()):
            messagebox.showerror("Không tìm thấy module", f"Không tìm thấy tệp khởi chạy: {rel_script}")
            return

        inst_root = find_installed_instance_root(_current_store_member())
        tg_rel = {
            "mc-video": "phongbanai-video/telegram.json",
            "openmontage-video": "openmontage-video/telegram.json",
            "higgsfield-video-mcp": "higgsfield-video-mcp/telegram.json",
            "beatapi-video-mcp": "beatapi-video-mcp/telegram.json",
        }.get(app_id_val, "openmontage-video/telegram.json")
        saved_tg = {}
        if inst_root and (inst_root / tg_rel).is_file():
            try:
                saved_tg = json.loads((inst_root / tg_rel).read_text(encoding="utf-8-sig"))
            except Exception:
                saved_tg = {}

        dlg = tk.Toplevel(window)
        dlg.title(f"Cấu hình Telegram · {app_title}")
        dlg.configure(bg=C_CARD)
        dlg.transient(window)
        dlg.grab_set()
        dlg.geometry("620x485" if app_id_val == "beatapi-video-mcp" else "620x420")

        default_mode = "separate_bot" if app_id_val in ("higgsfield-video-mcp", "beatapi-video-mcp") else "existing_bot"
        mode_var = tk.StringVar(value=str(saved_tg.get("mode") or default_mode))
        tok_var = tk.StringVar(value="")
        beatapi_key_var = tk.StringVar(value="")
        inherit_ids = bool(saved_tg.get("inherit_emtroly_ids", True))
        init_owners = "" if inherit_ids else ",".join(saved_tg.get("custom_owner_ids") or saved_tg.get("owner_ids") or [])
        init_groups = "" if inherit_ids else ",".join(saved_tg.get("custom_group_ids") or saved_tg.get("group_ids") or [])
        owner_var = tk.StringVar(value=init_owners)
        group_var = tk.StringVar(value=init_groups)

        frm = tk.Frame(dlg, bg=C_CARD, padx=18, pady=16)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(0, weight=1)
        tk.Label(frm, text=f"{'Cấu hình' if installed and not force_reinstall else 'Cài đặt'} {app_title}", font=font_section, bg=C_CARD, fg=C_TEXT).grid(row=0, column=0, sticky="w")
        tk.Label(
            frm,
            text="Owner ID & Group ID đều tùy chọn — nếu để trống sẽ tự kế thừa từ Em Trợ Lý hoặc bản nháp đã lưu.",
            font=font_small,
            bg=C_CARD,
            fg=C_SUB,
            wraplength=560,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(2, 10))

        m_frame = tk.Frame(frm, bg=C_CARD)
        m_frame.grid(row=2, column=0, sticky="w", pady=(0, 8))
        ttk.Radiobutton(m_frame, text="Mặc định dùng Bot Em Trợ Lý", variable=mode_var, value="existing_bot").pack(side="left", padx=(0, 14))
        ttk.Radiobutton(m_frame, text="Dùng Bot Telegram riêng", variable=mode_var, value="separate_bot").pack(side="left")

        tk.Label(frm, text="Telegram Bot Token riêng (bỏ trống = dùng Bot Em Trợ Lý):", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(row=3, column=0, sticky="w")
        ttk.Entry(frm, textvariable=tok_var, show="*").grid(row=4, column=0, sticky="ew", pady=(2, 8))
        tk.Label(frm, text="Telegram Owner ID riêng (tùy chọn — bỏ trống tự kế thừa):", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(row=5, column=0, sticky="w")
        ttk.Entry(frm, textvariable=owner_var).grid(row=6, column=0, sticky="ew", pady=(2, 8))
        tk.Label(frm, text="Telegram Group ID riêng (tùy chọn, VD -1001234567890 — bỏ trống tự kế thừa):", font=font_small_b, bg=C_CARD, fg=C_TEXT2).grid(row=7, column=0, sticky="w")
        ttk.Entry(frm, textvariable=group_var).grid(row=8, column=0, sticky="ew", pady=(2, 8 if app_id_val == "beatapi-video-mcp" else 14))
        next_row = 9
        if app_id_val == "beatapi-video-mcp":
            tk.Label(
                frm,
                text="BeatAPI API Key (lấy tại beatapi.io/dashboard/apikeys — bỏ trống giữ khóa đã lưu):",
                font=font_small_b,
                bg=C_CARD,
                fg=C_TEXT2,
            ).grid(row=9, column=0, sticky="w")
            ttk.Entry(frm, textvariable=beatapi_key_var, show="*").grid(row=10, column=0, sticky="ew", pady=(2, 14))
            next_row = 11

        btn_row = tk.Frame(frm, bg=C_CARD)
        btn_row.grid(row=next_row, column=0, sticky="e")

        def _submit():
            raw_owners = [x.strip() for x in owner_var.get().replace(";", ",").split(",") if x.strip()]
            raw_groups = [x.strip() for x in group_var.get().replace(";", ",").split(",") if x.strip()]
            if any(not x.isdigit() or x.startswith("0") for x in raw_owners):
                messagebox.showerror("Owner ID không hợp lệ", "Telegram Owner ID phải là số nguyên dương.", parent=dlg)
                return
            if any(not (x.startswith("-") and x[1:].isdigit() and not x.startswith("-0")) for x in raw_groups):
                messagebox.showerror("Group ID không hợp lệ", "Telegram Group ID phải bắt đầu bằng dấu trừ, VD -1001234567890.", parent=dlg)
                return

            # Fallback to saved setup draft if machine has no OpenClaw yet (matches Windows v2026.12.07.5)
            if not inst_root and (not raw_owners or not raw_groups):
                draft_fb = license_gate.get_saved_setup_draft() or {}
                if not raw_owners and draft_fb.get("owner_ids"):
                    raw_owners = [x.strip() for x in str(draft_fb["owner_ids"]).replace(";", ",").split(",") if x.strip().isdigit()]
                if not raw_groups and draft_fb.get("group_id"):
                    raw_groups = [x.strip() for x in str(draft_fb["group_id"]).replace(";", ",").split(",") if x.strip().startswith("-")]

            cfg_payload = {
                "mode": mode_var.get(),
                "bot_token": tok_var.get().strip(),
                "owner_ids": ",".join(raw_owners),
                "group_ids": ",".join(raw_groups),
            }
            if app_id_val == "beatapi-video-mcp" and beatapi_key_var.get().strip():
                cfg_payload["beatapi_api_key"] = beatapi_key_var.get().strip()
            fd, tmp_cfg = tempfile.mkstemp(prefix="emtroly-vid-tg-", suffix=".json")
            os.close(fd)
            Path(tmp_cfg).write_text(json.dumps(cfg_payload, ensure_ascii=False), encoding="utf-8")
            try:
                os.chmod(tmp_cfg, 0o600)
            except OSError:
                pass
            dlg.destroy()

            extra_args = ["--no-open", "--telegram-config", tmp_cfg]
            if installed and force_reinstall:
                extra_args.append("--update")
            elif installed:
                extra_args.append("--configure-only")

            env_copy = _build_unix_store_env(str(script_path.parent))
            env_copy["EMTROLY_CALLER_SENDS_TG_NOTICE"] = "1"
            if inst_root and (inst_root / "openclaw.json").is_file():
                env_copy["OPENCLAW_CONFIG_PATH"] = str(inst_root / "openclaw.json")
            py_prefix = _resolve_unix_store_python()
            command = (
                python_exec.command(script_path, *extra_args)
                if (py_prefix == [sys.executable] and getattr(sys, "frozen", False))
                else [*py_prefix, str(script_path), *extra_args]
            )
            member_snap = _current_store_member()

            def _bg():
                try:
                    proc = subprocess.run(
                        command,
                        cwd=str(script_path.parent.parent),
                        env=env_copy,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=3600,
                    )
                    ok = proc.returncode == 0
                    detail = (proc.stderr or proc.stdout or "").strip()[-700:]
                except Exception as exc:
                    ok, detail = False, str(exc)
                finally:
                    Path(tmp_cfg).unlink(missing_ok=True)
                if ok:
                    try:
                        telegram.send_owner_install_notice(
                            target_type="app",
                            app_id=app_id_val,
                            app_name=app_title,
                            is_update=bool(installed),
                            preferred_member=member_snap,
                        )
                    except Exception:
                        pass

                def _done():
                    refresh_store_view()
                    if ok:
                        messagebox.showinfo(f"{app_title} · Hoàn tất", f"✓ Đã lưu cấu hình & cài/cập nhật {app_title}!")
                    else:
                        show_rich_failure_diagnostics(detail or f"Lỗi cài đặt {app_title}", stage_override=f"Kho ứng dụng · {app_title}")
                        navigate("progress")

                window.after(0, _done)

            threading.Thread(target=_bg, daemon=True).start()
            messagebox.showinfo(app_title, f"Đang áp dụng cấu hình cho {app_title} ở chế độ nền...")

        ttk.Button(btn_row, text="Đóng", style="Secondary.TButton", command=dlg.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Lưu cấu hình & cập nhật" if installed else f"Cài {app_title}", style="Primary.TButton", command=_submit).pack(side="right")

    def invoke_store_app(app_item, installed, force_reinstall=False, configure_telegram=False):
        act_type = (app_item.get("action_type") or "coming_soon").strip().lower()
        if app_item.get("id") in ("mc-video", "openmontage-video", "higgsfield-video-mcp", "beatapi-video-mcp") and (
            app_item.get("id") in ("higgsfield-video-mcp", "beatapi-video-mcp") or configure_telegram or not installed or force_reinstall
        ):
            open_video_app_telegram_dialog(app_item, installed, force_reinstall=force_reinstall)
            return
        if act_type == "video-factory":
            vf_gui = source / "modules/video-factory-member/installer/app_gui.py"
            if vf_gui.is_file():
                py_p = _resolve_unix_store_python()
                env_vf = _build_unix_store_env(str(vf_gui.parent))
                cmd_vf = python_exec.command(vf_gui) if (py_p == [sys.executable] and getattr(sys, "frozen", False)) else [*py_p, str(vf_gui)]
                subprocess.Popen(cmd_vf, cwd=str(vf_gui.parent), env=env_vf)
            else:
                open_store_env_editor(app_item)
            return
        if act_type == "skill-pack":
            pid = (app_item.get("skill_pack_id") or app_item.get("id") or "").strip()
            if installed and not force_reinstall:
                _show_unix_skill_pack_summary(pid, app_item.get("name", ""))
            else:
                _apply_unix_skill_pack(pid, app_item.get("name", ""))
            return
        if act_type == "coming_soon":
            messagebox.showinfo(app_item.get("name", "Ứng dụng"), app_item.get("note") or "Ứng dụng sắp ra mắt.")
            return
        if installed and not force_reinstall:
            if app_item.get("open_view") in ("store-env", "social-publisher") or app_item.get("id") == "fanpage-auto-reply":
                open_store_env_editor(app_item)
                return
            if app_item.get("open_view") == "codex":
                navigate("codex")
                return
            if act_type == "zalo-plugin":
                navigate("zaloqr")
                return
        if act_type == "modular":
            comps = [c for c in (app_item.get("components") or []) if c]
            if comps:
                navigate("modular")
                start_modular_components(comps, force_reinstall=force_reinstall)
            return
        if act_type == "zalo-plugin":
            navigate("zaloqr")
            start_qr_session()
            return
        if act_type == "script":
            rel = (app_item.get("unix_script") or app_item.get("install_script") or "").strip().replace("\\", "/")
            sp = source / rel if rel else None
            if not (sp and sp.is_file()):
                messagebox.showerror("Không tìm thấy module", f"Không tìm thấy tệp: {rel}")
                return
            env_c = _build_unix_store_env(str(sp.parent))
            app_id = str(app_item.get("id") or "")
            is_open_only = False
            if installed and force_reinstall:
                extra = ["--update"]
            elif installed and not force_reinstall and app_id in ("openmontage-video", "mc-video"):
                extra = ["--open-only"]
                is_open_only = True
            else:
                extra = []
            py_p = _resolve_unix_store_python()
            cmd = python_exec.command(sp, *extra) if (py_p == [sys.executable] and getattr(sys, "frozen", False)) else [*py_p, str(sp), *extra]
            app_title = app_item.get("name", "Ứng dụng")

            def _bg():
                try:
                    proc = subprocess.run(cmd, cwd=str(sp.parent.parent), env=env_c, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
                    ok = proc.returncode == 0
                    det = (proc.stderr or proc.stdout or "").strip()[-700:]
                except Exception as exc:
                    ok, det = False, str(exc)

                def _done():
                    refresh_store_view()
                    if ok:
                        if not is_open_only:
                            messagebox.showinfo(f"{app_title} · Hoàn tất", f"✓ Đã cài đặt / cập nhật hoàn tất {app_title}!")
                    else:
                        show_rich_failure_diagnostics(det or f"Lỗi cài đặt {app_title}", stage_override=f"Kho ứng dụng · {app_title}")
                        navigate("progress")

                window.after(0, _done)

            threading.Thread(target=_bg, daemon=True).start()
            if not is_open_only:
                messagebox.showinfo(app_title, f"Đang cài đặt/cập nhật {app_title} ở chế độ nền...")

    def refresh_store_view(*_args):
        catalog = load_store_catalog()
        try:
            st_map = codex_setup.get_modular_status(preferred_member=_current_store_member())
        except Exception:
            st_map = {}

        for w in store_filter_bar.winfo_children():
            w.destroy()
        apps = list(catalog.get("apps") or [])
        inst_states = {a.get("id"): is_catalog_app_installed(a, st_map) for a in apps}
        inst_total = sum(1 for v in inst_states.values() if v)
        for cat in catalog.get("categories") or [{"id": "all", "label": "Tất cả"}]:
            cid = cat.get("id", "all")
            lbl = cat.get("label", cid)
            if cid == "all":
                lbl = f"{lbl} ({len(apps)})"
            elif cid == "installed":
                lbl = f"{lbl} ({inst_total})"
            ttk.Button(
                store_filter_bar,
                text=lbl,
                style="Primary.TButton" if store_active_cat["id"] == cid else "Secondary.TButton",
                command=lambda c=cid: (store_active_cat.__setitem__("id", c), refresh_store_view(), sync_footer_bar()),
            ).pack(side="left", padx=(0, 6))

        for w in store_combo_frame.winfo_children():
            w.destroy()
        combos = list(catalog.get("combos") or [])
        if combos:
            matched_cb = [c for c in combos if (c.get("category") == "skills") == (store_active_cat["id"] == "skills")]
            cb = matched_cb[0] if matched_cb else combos[0]
            cb_done = is_catalog_app_installed(cb, st_map)
            is_sk = (cb.get("action_type") or "").strip().lower() == "skill-pack"
            tk.Label(store_combo_frame, text=cb.get("name", "Gói Combo"), font=font_bold, bg=C_INFO, fg="#1E3A8A", anchor="w").grid(
                row=0, column=0, sticky="w"
            )
            tk.Label(store_combo_frame, text=cb.get("description", ""), font=font_small, bg=C_INFO, fg=C_PRIMARY, anchor="w", wraplength=540).grid(
                row=1, column=0, sticky="w", pady=(2, 0)
            )
            ttk.Button(
                store_combo_frame,
                text=("✓ Đã áp dụng trọn bộ" if is_sk else "✓ Đã cài cả gói") if cb_done else (cb.get("button_label") or "Cài cả gói"),
                style="Primary.TButton",
                command=(
                    (lambda item=cb: _apply_unix_skill_pack(item.get("skill_pack_id") or "skill-pack-all-customer", item.get("name", "")))
                    if is_sk
                    else (lambda item=cb: (navigate("modular"), start_modular_components(list(item.get("components") or []))))
                ),
            ).grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))

        for w in store_cards_frame.winfo_children():
            w.destroy()
        q = store_search_var.get().strip().lower()
        shown = 0
        for app_item in apps:
            installed = bool(inst_states.get(app_item.get("id")))
            cid = store_active_cat["id"]
            if cid == "installed" and not installed:
                continue
            if cid not in ("all", "installed") and app_item.get("category") != cid:
                continue
            if q and q not in f"{app_item.get('name', '')} {app_item.get('description', '')}".lower():
                continue
            r_idx, c_idx = divmod(shown, 2)
            card = tk.Frame(store_cards_frame, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=14, pady=12)
            card.grid(row=r_idx, column=c_idx, sticky="nsew", padx=(0 if c_idx == 0 else 6, 6 if c_idx == 0 else 0), pady=5)
            card.columnconfigure(0, weight=1)
            is_sk = (app_item.get("action_type") or "").strip().lower() == "skill-pack"
            env_st = store_env.read_app_env_state(app_item, preferred_member=_current_store_member())
            badges = []
            if installed:
                badges.append("Đã áp dụng" if is_sk else "Đã cài")
            if int(env_st.get("configured_count", 0)) > 0:
                badges.append(f"{env_st['configured_count']}/6 Key")
            title_t = app_item.get("name", "") + (f" · {' · '.join(badges)}" if badges else "")
            tk.Label(card, text=title_t, font=font_bold, bg=C_CARD, fg=C_SUCCESS_TXT if installed else C_TEXT, anchor="w").grid(
                row=0, column=0, sticky="w"
            )
            tk.Label(card, text=app_item.get("description", ""), font=font_small, bg=C_CARD, fg=C_SUB, anchor="w", justify="left", wraplength=340).grid(
                row=1, column=0, sticky="ew", pady=(4, 10)
            )
            aw = tk.Frame(card, bg=C_CARD)
            aw.grid(row=2, column=0, sticky="e")
            if installed:
                ttk.Button(aw, text="Xem kỹ năng" if is_sk else "Mở", style="Secondary.TButton", command=lambda it=app_item: invoke_store_app(it, True)).pack(
                    side="left", padx=(0, 4)
                )
                ttk.Button(
                    aw,
                    text="↻ Đồng bộ lại" if is_sk else "Cập nhật",
                    style="Secondary.TButton",
                    command=lambda it=app_item: invoke_store_app(it, True, force_reinstall=True),
                ).pack(side="left", padx=(0, 0 if is_sk else 4))
            else:
                ttk.Button(
                    aw,
                    text="⚡ Áp dụng ngay" if is_sk else "Cài đặt",
                    style="Primary.TButton" if is_sk else "SoftAccent.TButton",
                    command=lambda it=app_item: invoke_store_app(it, False),
                ).pack(side="left", padx=(0, 0 if is_sk else 4))
            if not is_sk:
                ttk.Button(aw, text="API Key (.env)", style="Secondary.TButton", command=lambda it=app_item: open_store_env_editor(it)).pack(side="left")
            shown += 1
        if shown == 0:
            tk.Label(store_cards_frame, text="Không tìm thấy ứng dụng phù hợp.", font=font_regular, bg=C_CANVAS, fg=C_SUB, pady=16).grid(
                row=0, column=0, columnspan=2
            )

    store_search_var.trace_add("write", refresh_store_view)
    store_refresh_btn.configure(command=refresh_store_view)

    # =========================================================================
    # DIAGNOSTICS SYSTEM CHECK + UNINSTALL + FACTORY RESET
    # =========================================================================
    def run_system_check():
        diag_check_btn.state(["disabled"])
        diag_sys_var.set("Đang kiểm tra ổ đĩa, systemd --user và kết nối mạng...")

        def _bg():
            lines = []
            try:
                free_gb = shutil.disk_usage(Path.home()).free / (1024**3)
                lines.append(f"✓ Ổ đĩa trống: {free_gb:.1f} GB")
            except OSError:
                lines.append("⚠ Không đọc được dung lượng ổ đĩa")
            if platform.system() == "Linux":
                try:
                    service.check_linux_user_service()
                    lines.append("✓ systemd --user: Sẵn sàng")
                except Exception:
                    lines.append("⚠ systemd --user: Không có; Gateway sẽ chạy bằng process người dùng giống Windows")
            for host_name in ("codex.anhlaptrinh.vn", "api.telegram.org", "github.com"):
                try:
                    with socket.create_connection((host_name, 443), timeout=3):
                        lines.append(f"✓ Kết nối {host_name}: OK")
                except OSError:
                    lines.append(f"✕ Kết nối {host_name}: Không thể kết nối")
            out = "\n".join(lines)
            window.after(0, lambda: (diag_check_btn.state(["!disabled"]), diag_sys_var.set(out)))

        threading.Thread(target=_bg, daemon=True).start()

    diag_check_btn.configure(command=run_system_check)

    def do_uninstall():
        if state["busy"]:
            return
        member_val = settings.clean_text(variables["member"].get()).lower() or "emtroly"
        resolved_home = Path.home().resolve()
        if not (resolved_home / f".openclaw-member-{member_val}").exists():
            found_root = find_installed_instance_root(member_val)
            if found_root and found_root.name.startswith(".openclaw-member-"):
                member_val = found_root.name[len(".openclaw-member-"):].strip().lower() or member_val
        if not messagebox.askyesno(
            "Xác nhận gỡ trợ lý cũ",
            f"Bạn có muốn dừng dịch vụ nền, sao lưu cấu hình và gỡ bỏ trợ lý '{member_val}' để cài lại từ đầu không?",
        ):
            return
        stop_qr_session()
        license_gate.clear_assumed_installed()
        try:
            res = uninstaller.uninstall_instance(member_val)
            refresh_unix_dashboard()
            refresh_modular_status()
            status.set(f"✓ Đã gỡ bỏ trợ lý '{member_val}' (sao lưu tại {res['backup']}). Sẵn sàng cài mới!")
            messagebox.showinfo("Đã gỡ cài đặt", f"Đã gỡ bỏ trợ lý '{member_val}'.\nBản sao lưu: {res['backup']}")
        except FileNotFoundError:
            refresh_unix_dashboard()
            refresh_modular_status()
            messagebox.showinfo("Chưa có trợ lý", f"Chưa tìm thấy trợ lý '{member_val}' trên máy — bạn có thể bấm Cài đặt ngay.")
        except Exception as exc:
            messagebox.showerror("Không thể gỡ cài đặt", str(exc))

    def do_factory_reset():
        if state["busy"] or state["codex_busy"]:
            messagebox.showwarning("Đang bận", "Hãy đợi tác vụ đang chạy hoàn tất trước khi Reset.")
            return
        if not messagebox.askyesno(
            "Xác nhận Reset từ đầu (Như máy mới)",
            "Thao tác này sẽ xóa sạch Em Trợ Lý (OpenClaw), Telegram/Zalo, Codex CLI, môi trường tải riêng, bản nháp và khóa bản quyền trên máy.\n\nBạn có chắc chắn muốn tiếp tục?",
        ):
            return
        stop_qr_session()
        try:
            uninstaller.factory_reset_emtroly()
            license_gate.clear_assumed_installed()
            unlocked_state["ok"] = False
            defaults = {
                "member": "emtroly",
                "assistant_name": "Em Trợ Lý",
                "telegram_token": "",
                "ai_api_key": "",
                "owner_ids": "",
                "qr_owner_id": "",
                "group_id": "",
                "base_url": "https://codex.anhlaptrinh.vn/v1",
                "model": "gpt-6.2-sol",
                "gateway_port": "0",
                "gateway_token": "emtroly",
                "audience": "",
                "addressing": "",
                "style": "",
            }
            for k, v in defaults.items():
                variables[k].set(v)
            zalo_var.set(True)
            skip_editor_var.set(False)
            consent.set(True)
            set_live_banner("")
            codex_dir_var.set(str(Path.home()))
            clear_codex_output(guide_message)
            state["installed_mode"] = False
            refresh_unix_dashboard()
            refresh_modular_status()
            refresh_store_view()
            refresh_codex_state()
            navigate("home")
            messagebox.showinfo("Đã reset từ đầu", "Máy đã trở về trạng thái trắng tinh ban đầu!")
            lic_var.set("")
            lic_msg.set("")
            license_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            license_overlay.lift()
            lic_entry.focus_set()
        except Exception as exc:
            messagebox.showerror("Không thể reset", str(exc))

    diag_uninstall_btn.configure(command=do_uninstall)
    diag_reset_btn.configure(command=do_factory_reset)

    # =========================================================================
    # FORM COLLECTION, FULL INSTALL START, STOP & EVENT POLLING
    # =========================================================================
    def collect_form_values():
        vals = {key: variable.get() for key, variable in variables.items()}
        vals["accept_full_access"] = consent.get()
        vals["configure_zalo"] = zalo_var.get()
        vals["skip_editor"] = skip_editor_var.get()
        vals = settings.normalize(vals)
        for key in ("member", "owner_ids", "group_id", "qr_owner_id", "gateway_port", "telegram_token"):
            if key in variables and isinstance(vals.get(key), str):
                variables[key].set(vals[key])
        return vals

    def persist_unix_draft():
        vals = collect_form_values()
        if any(vals.get(k, "").strip() for k in ("telegram_token", "owner_ids", "group_id", "qr_owner_id", "audience", "addressing", "style")):
            try:
                license_gate.save_setup_draft(vals)
            except OSError:
                pass

    def _clear_saved_draft():
        try:
            license_gate.clear_saved_setup_draft()
        except Exception:
            pass
        draft_banner.grid_remove()
        set_live_banner("Đã xóa thông số lưu nháp trên máy.", "info")

    clear_draft_btn.configure(command=_clear_saved_draft)

    def stop_current_task():
        if not state["busy"]:
            return
        if not messagebox.askyesno("Dừng tác vụ", "Bạn có muốn dừng tiến trình cài đặt hiện tại không?"):
            return
        stop_codex()
        state["busy"] = False
        status.set("Đã dừng tiến trình theo yêu cầu.")
        sync_footer_bar()

    stop_task_btn.configure(command=stop_current_task)

    def close():
        persist_unix_draft()
        stop_qr_session()
        if state["busy"]:
            if not messagebox.askyesno("Xác nhận dừng và thoát", "Tiến trình đang chạy. Bạn có muốn dừng ngay và thoát ứng dụng không?"):
                return
            stop_codex()
            window.destroy()
            os._exit(2)
        if state["codex_busy"]:
            if not messagebox.askyesno("Xác nhận dừng và thoát", "Codex CLI đang chạy. Bạn có muốn dừng lệnh và thoát không?"):
                return
            stop_codex()
        window.destroy()

    exit_btn.configure(command=close)

    def start():
        if state["busy"]:
            return
        values = collect_form_values()
        try:
            license_gate.save_setup_draft(values)
        except OSError:
            pass
        state["busy"] = True
        state["current_step"] = 1
        state["install_logs"].clear()
        prog_log_text.configure(state="normal")
        prog_log_text.delete("1.0", "end")
        prog_log_text.configure(state="disabled")
        err_card_outer.grid_remove()
        autoheal_note_outer.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        reset_checklist()
        set_checklist_step(1, "active")
        status.set("Đang bắt đầu quá trình cài đặt tự động A–Z...")
        append_install_log("Bắt đầu cài đặt Em Trợ Lý (Linux/macOS)...")
        for b in mod_single_btns.values():
            b.state(["disabled"])
        navigate("progress")
        sync_footer_bar()

        def work():
            try:
                result = runner.install(values, source, progress=lambda text: events.put(("progress", text)))
                events.put(("success", result))
            except Exception as error:
                messages = {
                    "invalid-member": "Tên định danh phải gồm chữ thường, số, dấu gạch ngang hoặc gạch dưới.",
                    "missing-assistant-name": "Vui lòng nhập tên trợ lý.",
                    "invalid-owners": "Telegram Owner ID phải là số dương, cách nhau bằng dấu phẩy.",
                    "duplicate-owners": "Không nhập trùng Telegram Owner ID.",
                    "invalid-group": "Telegram Group ID phải là số âm (hoặc để trống nếu không dùng nhóm).",
                    "invalid-telegram-token": "Telegram Bot Token không đúng định dạng.",
                    "missing-api-key": "Vui lòng nhập Provider API Key.",
                    "invalid-model": "Model không được hỗ trợ.",
                    "invalid-base-url": "Provider URL phải là HTTPS và không chứa thông tin đăng nhập.",
                    "invalid-port": "Cổng Gateway phải là 0 hoặc nằm trong khoảng 1024–65000.",
                    "full-access-consent-required": "Cần tích xác nhận quyền Full Exec trước khi cài đặt.",
                    "invalid-qr-owner": "Owner nhận QR phải nằm trong danh sách Owner ID.",
                    "linux-user-service-unavailable": "Không kết nối được dịch vụ systemd của người dùng (systemd --user). Hãy đăng nhập bằng tài khoản Ubuntu thường và không chạy bằng sudo.",
                    "linux-linger-required": "Ubuntu chưa bật linger cho tài khoản này. Hãy chạy: sudo loginctl enable-linger $USER rồi cài lại, nếu không bot sẽ tắt khi thoát SSH.",
                }
                raw_msg = str(error)
                message = messages.get(raw_msg, raw_msg) if raw_msg else type(error).__name__
                scrubbed = scrub_all_secrets(message, (values.get("telegram_token"), values.get("ai_api_key")))
                tb_lines = traceback.format_exc().splitlines()[-12:]
                events.put(("failure", {"message": scrubbed, "code": type(error).__name__, "tb": tb_lines}))

        threading.Thread(target=work, daemon=True).start()

    def _unlock_all_buttons():
        state["busy"] = False
        for b in mod_single_btns.values():
            b.state(["!disabled"])
        update_hdr_btn.state(["!disabled"])
        update_now_btn.state(["!disabled"])
        sync_footer_bar()

    def poll():
        while True:
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                status.set(value)
                append_install_log(value)
                step_n, _stage_lbl, pct_v, is_heal = infer_install_stage(value, state["current_step"])
                for prev in range(1, step_n):
                    set_checklist_step(prev, "done")
                state["current_step"] = step_n
                set_checklist_step(step_n, "heal" if is_heal else "active")
                install_progress_bar.configure(value=pct_v)
                prog_pct_var.set(f"{pct_v}%")
                refresh_codex_state()
            elif kind == "mod_progress":
                mod_progress_var.set(value)
                append_install_log(value, is_mod=True)
                refresh_codex_state()
            elif kind == "oc_upg_progress":
                update_banner_var.set(value)
                append_install_log(value)
            elif kind in ("oc_upg_done", "oc_upg_error"):
                _unlock_all_buttons()
                refresh_codex_state()
                refresh_modular_status()
                refresh_unix_dashboard()
                if kind == "oc_upg_done":
                    t_ver = str(value.get("target_version") or runner.runtime.OPENCLAW_VERSION)
                    updater.mark_openclaw_auto_upgrade_attempted(t_ver, "completed")
                    sync_openclaw_update_indicators()
                    msg = f"✓ Đã nâng cấp OpenClaw lên v{t_ver} thành công!"
                    update_banner_var.set(msg)
                    messagebox.showinfo("Nâng cấp OpenClaw hoàn tất", msg)
                else:
                    show_rich_failure_diagnostics(str(value), error_code="openclaw-upgrade-error", stage_override="Nâng cấp OpenClaw Runtime")
                    navigate("progress")
            elif kind in ("mod_success", "mod_failure"):
                _unlock_all_buttons()
                mod_progress_bar.stop()
                refresh_codex_state()
                refresh_modular_status()
                refresh_unix_dashboard()
                if kind == "mod_success":
                    mod_prog_outer.configure(bg=C_SUCCESS, highlightbackground=C_SUCCESS_BD)
                    mod_prog_lbl.configure(bg=C_SUCCESS, fg=C_SUCCESS_TXT)
                    mod_progress_bar.configure(style="Green.Horizontal.TProgressbar", mode="determinate", value=100)
                    done_names = ", ".join(list(value.get("components", [])))
                    mod_progress_var.set(f"✓ Hoàn tất cài đặt thành phần: {done_names}!")
                    messagebox.showinfo("Hoàn tất cài từng phần", f"Đã cài đặt thành công: {done_names}!")
                else:
                    err_m = value.get("message", str(value)) if isinstance(value, dict) else str(value)
                    err_c = value.get("code", "modular-error") if isinstance(value, dict) else "modular-error"
                    comps_s = ", ".join(value.get("components", [])) if isinstance(value, dict) else "Thành phần lõi"
                    mod_progress_var.set(f"Chưa hoàn tất: {err_m}")
                    show_rich_failure_diagnostics(err_m, error_code=err_c, is_modular=True, stage_override=f"Cài từng phần ({comps_s})")
            elif kind == "success":
                _unlock_all_buttons()
                for sn in range(1, 6):
                    set_checklist_step(sn, "done")
                prog_card_outer.configure(bg=C_SUCCESS, highlightbackground=C_SUCCESS_BD)
                prog_top_row.configure(bg=C_SUCCESS)
                prog_status_lbl.configure(bg=C_SUCCESS, fg=C_SUCCESS_TXT)
                prog_pct_lbl.configure(bg=C_SUCCESS, fg=C_SUCCESS_DOT)
                prog_pct_var.set("100%")
                install_progress_bar.configure(style="Green.Horizontal.TProgressbar", value=100)

                variables["telegram_token"].set("")
                cli_info = value.get("cli") or {}
                command_str = cli_info.get("command") or "emtroly"
                codex_dir_var.set(value.get("root") or default_workspace_dir())
                status.set("✓ Hoàn tất cài đặt trọn gói! Em Trợ Lý đã sẵn sàng hoạt động.")
                refresh_codex_state()
                refresh_modular_status()
                refresh_unix_dashboard()
                messagebox.showinfo(
                    "Cài đặt hoàn tất",
                    f"✓ Đã cài đặt thành công Codex CLI, OpenClaw và Gateway!\n\nThư mục: {value.get('root', '')}\nLệnh CLI: {command_str} status",
                )
                if zalo_var.get():
                    navigate("zaloqr")
                    start_qr_session()
                else:
                    navigate("home")
            elif kind == "failure":
                _unlock_all_buttons()
                err_m = value.get("message", str(value)) if isinstance(value, dict) else str(value)
                err_c = value.get("code", "install-error") if isinstance(value, dict) else "install-error"
                tb_l = value.get("tb", []) if isinstance(value, dict) else []
                status.set("Cài đặt chưa hoàn tất: " + err_m)
                append_install_log(f"LỖI ({err_c}): {err_m}")
                tech = list(state["install_logs"][-30:]) + ([""] + list(tb_l) if tb_l else [])
                stage_override = ""
                if "systemd" in err_m.lower() or "linux-user-service" in err_m.lower():
                    stage_override = "Bước 1 · Kiểm tra điều kiện máy (systemd --user)"
                show_rich_failure_diagnostics(
                    err_m,
                    error_code=err_c,
                    technical_lines=tech,
                    is_modular=False,
                    stage_override=stage_override,
                )

        while True:
            try:
                ckind, cval = codex_events.get_nowait()
            except queue.Empty:
                break
            if ckind == "line":
                append_codex_output(cval)
            elif ckind == "done":
                state["codex_busy"] = False
                append_codex_output(
                    "\n" + "-" * 56 + "\n" + ("✓ Hoàn tất yêu cầu Codex CLI thành công.\n" if cval == 0 else f"Codex CLI kết thúc với mã {cval}.\n")
                )
                refresh_codex_state()

        while True:
            try:
                qkind, qval = qr_events.get_nowait()
            except queue.Empty:
                break
            if qkind == "state":
                st_doc, img_path = qval
                if st_doc.get("message"):
                    qr_status_var.set(st_doc["message"])
                if st_doc.get("telegramNote"):
                    qr_tg_var.set(st_doc["telegramNote"])
                if img_path.is_file():
                    try:
                        mt = img_path.stat().st_mtime
                        if mt != qr_photo_ref["mtime"] and img_path.stat().st_size > 64:
                            photo = tk.PhotoImage(file=str(img_path))
                            qr_photo_ref["img"] = photo
                            qr_photo_ref["mtime"] = mt
                            qr_canvas_lbl.configure(image=photo, text="")
                    except tk.TclError:
                        pass
                if st_doc.get("connected") is True:
                    qr_canvas_lbl.configure(image="", text="✓ ĐÃ KẾT NỐI ZALO\nTRỰC TUYẾN!", fg=C_SUCCESS_TXT, bg=C_SUCCESS)
                    set_zalo_connected_ui(True)
                    stop_qr_session()
                    messagebox.showinfo("Đăng nhập Zalo thành công", "Em Trợ Lý đã kết nối Zalo cá nhân thành công!")
            elif qkind == "done":
                rc, err_text = qval if isinstance(qval, tuple) else (qval, "")
                if rc not in (0, None) and qr_photo_ref["mtime"] == 0.0:
                    qr_canvas_lbl.configure(image="", text="Chưa tạo được mã QR\nBấm 'Tạo mã QR mới' để thử lại", bg=C_SUBTLE, fg=C_SUB)
                    detail = scrub_all_secrets(err_text).strip().splitlines()
                    hint = detail[-1] if detail else "hãy kiểm tra Gateway đang chạy rồi bấm Tạo mã QR mới"
                    qr_status_var.set("Không tạo được mã QR Zalo (" + hint + ").")

        while True:
            try:
                ukind, uval = update_events.get_nowait()
            except queue.Empty:
                break
            if ukind == "check_done":
                res, interactive = uval
                update_state["checking"] = False
                update_hdr_btn.state(["!disabled"])
                if not res.get("ok"):
                    update_hdr_btn.configure(text="↻ Kiểm tra cập nhật", style="Secondary.TButton")
                    if interactive:
                        messagebox.showwarning("Kiểm tra cập nhật", res.get("message") or "Không thể kết nối GitHub.")
                elif res.get("has_update"):
                    update_state["info"] = res
                    update_pill_var.set(f"v{res['latest_version']}")
                    update_hdr_btn.configure(text=f"↑ Cập nhật v{res['latest_version']}", style="Primary.TButton")
                    sb_upd_link.configure(text=f"↑ Có bản v{res['latest_version']}")
                    update_banner_var.set(
                        f"Đã có phiên bản mới Em Trợ Lý v{res['latest_version']} trên GitHub (đang dùng v{res['current_version']}) — giữ nguyên dữ liệu & bản quyền."
                    )
                    update_now_btn.configure(text="↑ Cập nhật ngay", command=start_self_update)
                    update_now_btn.state(["!disabled"])
                    update_dismiss_btn.state(["!disabled"])
                    update_banner.grid()
                    if interactive and messagebox.askyesno(
                        "Có phiên bản mới trên GitHub",
                        f"Đã có Em Trợ Lý v{res['latest_version']} (hiện tại: v{res['current_version']}). Tải và cập nhật ngay?",
                    ):
                        start_self_update()
                else:
                    update_state["info"] = res
                    update_hdr_btn.configure(text="↻ Kiểm tra cập nhật", style="Secondary.TButton")
                    sync_openclaw_update_indicators()
                    if interactive:
                        messagebox.showinfo("Đã là phiên bản mới nhất", res.get("message") or f"Đang dùng bản mới nhất v{app_ver}.")
            elif ukind == "dl_progress":
                update_banner_var.set(uval)
            elif ukind == "apply_done":
                update_state["downloading"] = False
                if not uval.get("ok"):
                    update_now_btn.state(["!disabled"])
                    update_dismiss_btn.state(["!disabled"])
                    update_hdr_btn.state(["!disabled"])
                    manual_cmd = uval.get("manual_command", "")
                    detail = uval.get("message") or "Cập nhật chưa được cài vào máy."
                    update_banner_var.set(detail)
                    messagebox.showwarning(
                        "Cập nhật chưa hoàn tất",
                        detail + (f"\n\nChạy lệnh:\n{manual_cmd}" if manual_cmd else ""),
                    )
                    return
                if uval.get("relaunched"):
                    persist_unix_draft()
                    stop_qr_session()
                    window.destroy()
                    return
                update_now_btn.state(["!disabled"])
                update_dismiss_btn.state(["!disabled"])
                update_hdr_btn.state(["!disabled"])
                saved_to = uval.get("installed_path", "")
                manual_cmd = uval.get("manual_command", "")
                update_banner_var.set(f"✓ Đã tải & xác minh SHA-256 v{uval.get('version', '')}: {saved_to}")
                messagebox.showinfo(
                    "Đã tải xong bản cập nhật",
                    f"Đã tải bản v{uval.get('version', '')} tại:\n{saved_to}" + (f"\n\nChạy lệnh:\n{manual_cmd}" if manual_cmd else ""),
                )
            elif ukind == "apply_error":
                update_state["downloading"] = False
                update_now_btn.state(["!disabled"])
                update_dismiss_btn.state(["!disabled"])
                update_hdr_btn.state(["!disabled"])
                update_banner_var.set(f"Cập nhật chưa hoàn tất: {uval}")
                messagebox.showerror("Không thể cập nhật", uval)

        window.after(200, poll)

    # =========================================================================
    # LICENSE GATE OVERLAY & DIAGNOSTICS 3x3 GRID BINDING
    # =========================================================================
    saved_unix_draft = license_gate.get_saved_setup_draft()
    if isinstance(saved_unix_draft, dict):
        for key, variable in variables.items():
            if key == "gateway_token":
                continue
            val = saved_unix_draft.get(key)
            if isinstance(val, str) and val.strip():
                variable.set(val.strip())
        if "configure_zalo" in saved_unix_draft:
            zalo_var.set(bool(saved_unix_draft["configure_zalo"]))
        if "skip_editor" in saved_unix_draft:
            skip_editor_var.set(bool(saved_unix_draft["skip_editor"]))
        if "accept_full_access" in saved_unix_draft:
            consent.set(bool(saved_unix_draft["accept_full_access"]))
        draft_banner.grid(row=0, column=0, sticky="ew", pady=(0, 10))

    saved_unix_key = license_gate.get_saved_license_key()
    license_overlay = tk.Frame(window, bg=C_CANVAS)
    lic_card = tk.Frame(license_overlay, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=32, pady=28)
    lic_card.place(relx=0.5, rely=0.5, anchor="center", width=500)
    if logo_img is not None:
        tk.Label(lic_card, image=logo_img, bg=C_CARD).pack(pady=(0, 10))
    tk.Label(lic_card, text="Kích hoạt Em Trợ Lý", font=(family, 16, "bold"), bg=C_CARD, fg=C_TEXT).pack(pady=(0, 6))
    tk.Label(
        lic_card,
        text="Nhập Provider API Key trên codex.anhlaptrinh.vn để mở khóa ứng dụng.",
        font=font_small,
        bg=C_CARD,
        fg=C_SUB,
        wraplength=420,
        justify="center",
    ).pack(pady=(0, 14))
    lic_var = tk.StringVar()
    lic_entry = ttk.Entry(lic_card, textvariable=lic_var, show="*")
    lic_entry.pack(fill="x", pady=(0, 6))
    lic_show_v = tk.BooleanVar(value=False)
    ttk.Checkbutton(
        lic_card,
        text="Hiện khóa API",
        variable=lic_show_v,
        command=lambda: lic_entry.configure(show="" if lic_show_v.get() else "*"),
    ).pack(anchor="w", pady=(0, 6))
    lic_msg = tk.StringVar(value="")
    tk.Label(lic_card, textvariable=lic_msg, font=font_small, bg=C_CARD, fg=C_DANGER_BTN, wraplength=420).pack(pady=(0, 10))
    lic_btns = tk.Frame(lic_card, bg=C_CARD)
    lic_btns.pack(fill="x")

    unlocked_state = {"ok": bool(saved_unix_key)}
    auto_oc_state = {"checked": False}

    def maybe_auto_upgrade_openclaw():
        if auto_oc_state["checked"] or not unlocked_state["ok"] or state["busy"] or state["codex_busy"]:
            return
        if os.environ.get("TEST_MODE"):
            return
        auto_oc_state["checked"] = True
        inst_root, oc_ver = _get_openclaw_update_state()
        if updater.evaluate_auto_openclaw_upgrade(
            bool(inst_root and oc_ver.get("installed")),
            bool(oc_ver.get("needs_upgrade")),
            str(oc_ver.get("target_version") or ""),
        ):
            start_openclaw_upgrade(interactive=False)

    def unlock_unix_app(verified_key: str, *, persist: bool = True):
        clean_k = (verified_key or "").strip()
        if clean_k:
            if persist:
                try:
                    license_gate.save_license_key(clean_k)
                except OSError:
                    pass
            if not variables["ai_api_key"].get().strip():
                variables["ai_api_key"].set(clean_k)
        lic_var.set("")
        lic_msg.set("")
        license_overlay.place_forget()
        unlocked_state["ok"] = True
        sb_lic_row.grid()
        if persist:
            window.after(250, maybe_auto_upgrade_openclaw)

    def lock_and_sign_out_unix_license():
        if state["busy"] or state["codex_busy"]:
            messagebox.showwarning("Đang bận", "Hãy đợi tác vụ đang chạy hoàn tất trước khi thoát bản quyền.")
            return
        if not messagebox.askyesno(
            "Xác nhận thoát bản quyền",
            "Bạn có muốn thoát bản quyền trên giao diện ứng dụng không?\n\n(Các dịch vụ đã cài vẫn chạy bình thường, nhưng bạn cần nhập lại API Key để mở lại ứng dụng.)",
        ):
            return
        license_gate.sign_out_license()
        unlocked_state["ok"] = False
        variables["ai_api_key"].set("")
        lic_var.set("")
        lic_msg.set("Đã thoát bản quyền. Vui lòng nhập API Key trên codex.anhlaptrinh.vn để mở khóa.")
        sb_lic_row.grid_remove()
        license_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        license_overlay.lift()
        lic_entry.focus_set()

    signout_lic_btn.bind("<Button-1>", lambda _e: lock_and_sign_out_unix_license())

    # Populate 3x3 Diagnostics tools now that callbacks exist
    diag_tools = [
        ("★ Tự sửa lỗi bằng Codex", "Primary.TButton", launch_codex_auto_fix),
        ("Khởi động lại Gateway", "Secondary.TButton", restart_gateway_action),
        ("Lấy mã QR Zalo", "Secondary.TButton", lambda: (navigate("zaloqr"), start_qr_session())),
        ("Cài / Đồng bộ 7 tính năng Zalo", "Secondary.TButton", sync_zalo_addons_action),
        ("Cài / Sửa Antigravity", "Secondary.TButton", lambda: (navigate("modular"), start_modular_components(["codex-cli", "antigravity-ide", "codex-extension"]))),
        ("Xuất báo cáo (.txt)", "Secondary.TButton", export_support_report),
        ("Mở thư mục trợ lý", "Secondary.TButton", open_assistant_folder_action),
        ("Mở Công cụ Codex CLI", "SoftAccent.TButton", lambda: navigate("codex")),
        ("Thoát bản quyền", "SoftDanger.TButton", lock_and_sign_out_unix_license),
    ]
    for idx_d, (dt_lbl, dt_st, dt_cmd) in enumerate(diag_tools):
        dr, dc = divmod(idx_d, 3)
        ttk.Button(d_grid, text=dt_lbl, style=dt_st, command=dt_cmd).grid(row=dr, column=dc, sticky="ew", padx=4, pady=4)

    def do_activate():
        key_val = lic_var.get().strip()
        act_btn.state(["disabled"])
        lic_msg.set("Đang xác thực bản quyền với codex.anhlaptrinh.vn...")

        def _check():
            res = license_gate.verify_license_key(key_val)

            def _finish():
                act_btn.state(["!disabled"])
                if res["valid"]:
                    unlock_unix_app(key_val, persist=True)
                else:
                    lic_msg.set(res["message"])

            window.after(0, _finish)

        threading.Thread(target=_check, daemon=True).start()

    ttk.Button(lic_btns, text="Thoát", style="Secondary.TButton", command=window.destroy).pack(side="left")
    act_btn = ttk.Button(lic_btns, text="Kích hoạt & Mở khóa", style="Primary.TButton", command=do_activate)
    act_btn.pack(side="right")
    lic_entry.bind("<Return>", lambda _e: do_activate())

    if saved_unix_key:
        unlock_unix_app(saved_unix_key, persist=False)
    else:
        sb_lic_row.grid_remove()
        license_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        license_overlay.lift()
        lic_entry.focus_set()

    # Initial sync
    refresh_unix_dashboard()
    refresh_modular_status()
    refresh_store_view()
    refresh_codex_state()
    sync_openclaw_update_indicators()
    navigate("home")

    if os.environ.get("EMTROLY_DISABLE_AUTO_UPDATE_CHECK") != "1":
        window.after(450, lambda: start_update_check(interactive=False))
    window.after(600, maybe_auto_upgrade_openclaw)
    window.protocol("WM_DELETE_WINDOW", close)
    window.after(200, poll)
    window.mainloop()


if __name__ == "__main__":
    main()

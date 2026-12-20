"""Interactive, per-user Ubuntu terminal installer."""

import argparse
import os
from pathlib import Path
import platform
import shlex
import sys

import license_gate
import python_runtime
import runner
import service
import settings
import uninstaller


DEFAULT_OWNERS = ""
DEFAULT_BASE_URL = "https://codex.anhlaptrinh.vn/v1"


ERROR_MESSAGES = {
    "invalid-member": "Tên instance phải bắt đầu bằng chữ thường và chỉ gồm chữ thường, số, - hoặc _.",
    "missing-assistant-name": "Vui lòng nhập tên trợ lý.",
    "invalid-owners": "Telegram owner ID phải là số dương, cách nhau bằng dấu phẩy.",
    "duplicate-owners": "Không nhập trùng Telegram owner ID.",
    "invalid-qr-owner": "Owner nhận QR phải nằm trong danh sách owner ID.",
    "invalid-group": "Telegram group ID phải là số âm (hoặc nhấn Enter để bỏ qua).",
    "invalid-telegram-token": "Telegram bot token không đúng định dạng.",
    "missing-api-key": "Vui lòng nhập provider API key.",
    "invalid-model": "Model không được hỗ trợ.",
    "invalid-base-url": "Provider URL phải là HTTPS và không chứa thông tin đăng nhập.",
    "invalid-port": "Port phải là 0 hoặc nằm trong khoảng 1024–65000.",
    "invalid-gateway-token": "Gateway Token mặc định phải là emtroly.",
    "full-access-consent-required": "Chưa đồng ý Full Exec; không cài trợ lý.",
}


def preflight(interactive, *, require_user_service=True):
    sys_name = platform.system()
    if sys_name not in {"Linux", "Darwin"}:
        raise RuntimeError("Bộ cài terminal chỉ hỗ trợ macOS và Linux.")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("Không chạy bằng root hoặc sudo; hãy đăng nhập bằng tài khoản người dùng thường.")
    if interactive and (not sys.stdin.isatty() or not sys.stdout.isatty()):
        raise RuntimeError("Cần terminal tương tác để nhập thông tin an toàn.")
    if sys_name == "Linux" and require_user_service and not service.linux_user_service_available():
        print("Không có systemd --user; Gateway sẽ chạy bằng process người dùng giống Windows.", flush=True)


def bootstrap_python():
    current = Path(sys.executable).resolve()
    if python_runtime._verify(current):
        return
    print("Đang chuẩn bị Python riêng phù hợp; không thay Python hệ thống.", flush=True)
    target = python_runtime.install(Path.home().resolve() / ".local/share/installer_emtroly/dependencies")
    if target.resolve() == current:
        raise RuntimeError("Python hiện tại không đáp ứng yêu cầu.")
    environment = dict(os.environ)
    environment["PATH"] = str(target.parent) + os.pathsep + environment.get("PATH", "")
    os.execve(str(target), [str(target), str(Path(__file__).resolve()), *sys.argv[1:]], environment)


def prompt(label, default=""):
    suffix = " [" + default + "]" if default else ""
    return input(label + suffix + ": ").strip() or default


def collect():
    os_title = "macOS" if platform.system() == "Darwin" else "Linux / Ubuntu"
    print(f"\nCài Em Trợ Lý trọn gói cho {os_title} (Ưu tiên cài Codex CLI & tự sửa lỗi)")
    print("Cần Internet. Telegram là tùy chọn (nhấn Enter để bỏ qua). Gateway Token mặc định: emtroly.")
    values = {
        "member": prompt("Tên instance", "member01"),
        "assistant_name": prompt("Tên trợ lý", "Trợ lý"),
        "owner_ids": prompt("Telegram owner ID (tùy chọn — Enter để bỏ qua, cách nhau bằng dấu phẩy)", DEFAULT_OWNERS),
    }
    values["owner_ids"] = ",".join(owner.strip() for owner in values["owner_ids"].split(",") if owner.strip())
    first_owner = values["owner_ids"].split(",", 1)[0].strip() if values["owner_ids"] else ""
    group_id = prompt("Telegram group IDs (tùy chọn, số âm, cách bởi dấu phẩy — không cần tag/mention; Enter để bỏ qua)")
    print("Token và API key sẽ hiện trên màn hình khi nhập; không chia sẻ màn hình hoặc ảnh chụp.")
    values.update({
        "qr_owner_id": first_owner,
        "group_id": group_id,
        "telegram_token": prompt("Telegram bot token (tùy chọn — Enter để bỏ qua)"),
        "gateway_token": "emtroly",
        "base_url": DEFAULT_BASE_URL,
        "ai_api_key": prompt("Provider API key"),
        "model": "gpt-6.2-sol",
        "gateway_port": "0",
        "audience": "",
        "addressing": "",
        "style": "",
    })
    if prompt("Tùy chỉnh nâng cao? [y/N]", "N").lower() == "y":
        values.update({
            "qr_owner_id": prompt("Owner ID nhận QR (tùy chọn)", first_owner),
            "base_url": prompt("Provider URL", DEFAULT_BASE_URL),
            "model": prompt("Model", values["model"]),
            "gateway_port": prompt("Gateway port (0 = tự động)", "0"),
            "audience": prompt("Đối tượng phục vụ (có thể bỏ trống)"),
            "addressing": prompt("Cách xưng hô (có thể bỏ trống)"),
            "style": prompt("Phong cách trả lời (có thể bỏ trống)"),
        })
    print(f"\nCấu hình áp dụng: instance={values['member']}, provider={values['base_url']}, model={values['model']}, gateway_token=emtroly")
    if values["telegram_token"]:
        print("Các Telegram ID sẽ được cấp Full Exec: " + values["owner_ids"])
        if values.get("group_id", "").strip():
            print("Các nhóm Telegram được cấp Full Exec cho thành viên trong nhóm: " + values["group_id"])
    else:
        print("Chế độ cài nhanh không gắn Telegram (truy cập qua OpenClaw Dashboard Web với Gateway Token: emtroly).")
    values["accept_full_access"] = prompt("Nhập DONGY để xác nhận cấp quyền Full Exec và bắt đầu") == "DONGY"
    return settings.normalize(values)


def safe_error(error, values):
    message = ERROR_MESSAGES.get(str(error), str(error))
    for name in ("telegram_token", "ai_api_key"):
        value = values.get(name, "")
        if value:
            message = message.replace(value, "[đã ẩn]")
    return message


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cài Em Trợ Lý trên macOS / Linux qua terminal.")
    parser.add_argument("--check", action="store_true", help="Chỉ kiểm tra điều kiện, không cài.")
    parser.add_argument("--uninstall", metavar="MEMBER", help="Gỡ cài đặt an toàn instance đã chọn (ví dụ: emtroly).")
    parser.add_argument(
        "--reset-all",
        action="store_true",
        help="Reset toàn bộ Em Trợ Lý về trạng thái ban đầu như một người mới chưa từng cài ứng dụng.",
    )
    parser.add_argument("--logout-license", action="store_true", help="Thoát bản quyền ứng dụng (bắt buộc nhập lại API Key ở lần mở sau).")
    parser.add_argument(
        "--components",
        metavar="LIST",
        help="Cài từng phần (phân tách bằng dấu phẩy): codex-cli,antigravity-ide,codex-extension,openclaw",
    )
    args = parser.parse_args(argv)
    values = {}
    try:
        if args.logout_license:
            license_gate.sign_out_license()
            print("Đã thoát bản quyền ứng dụng (các dịch vụ chạy ngầm trước đó vẫn giữ nguyên).")
            return 0
        if args.reset_all:
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                raise RuntimeError("Không chạy bằng root hoặc sudo; hãy đăng nhập bằng tài khoản người dùng thường.")
            res = uninstaller.factory_reset_emtroly()
            print(f"Đã reset toàn bộ Em Trợ Lý về trạng thái ban đầu như máy mới ({res['home']}).")
            return 0
        component_list = [c.strip().lower() for c in (args.components or "").split(",") if c.strip()]
        require_user_service = (not args.components) or ("openclaw" in component_list)
        preflight(
            interactive=not (args.check or args.uninstall),
            require_user_service=require_user_service,
        )
        if args.check:
            if platform.system() == "Linux" and not service.linux_user_service_available():
                print("Điều kiện user đạt. systemd --user không có; Gateway sẽ chạy bằng process người dùng. Chưa tải môi trường hoặc kiểm tra Telegram/provider.")
            else:
                print("Điều kiện user/systemd đạt. Chưa tải môi trường hoặc kiểm tra Telegram/provider.")
                if platform.system() == "Linux" and not service.ensure_linux_linger():
                    print("Cảnh báo: chưa bật systemd linger. Cài đặt vẫn chạy được, nhưng bot có thể tắt khi thoát SSH. Hãy dùng: sudo loginctl enable-linger $USER")
            return 0
        if args.uninstall:
            res = uninstaller.uninstall_instance(args.uninstall)
            print(f"Đã gỡ cài đặt {res['member']} ({res['root']}). Sao lưu cấu hình tại: {res['backup']}")
            return 0
        bootstrap_python()
        if args.components:
            comps = [c.strip().lower() for c in args.components.split(",") if c.strip()]
            source = Path(__file__).resolve().parent.parent
            if "openclaw" in comps:
                values = collect()
                settings.validate(values)
            else:
                print("\nCài từng phần (" + ", ".join(comps) + ") — chỉ cần API Key codex.anhlaptrinh.vn và Model:")
                values = {
                    "base_url": DEFAULT_BASE_URL,
                    "ai_api_key": prompt("Provider API key (codex.anhlaptrinh.vn)"),
                    "model": prompt("Model", "gpt-6.2-sol"),
                }
            res = runner.install_components(comps, values, source, progress=lambda m: print(m, flush=True))
            print("\nHoàn tất cài từng phần: " + ", ".join(res["components"]))
            return 0
        values = collect()
        settings.validate(values)
        source = Path(__file__).resolve().parent.parent
        result = runner.install(values, source, progress=lambda message: print(message, flush=True))
        cli_info = result.get("cli") or {}
        command_name = cli_info.get("command") or "openclaw"
        command_dir = cli_info.get("directory") or str(Path.home() / ".local/bin")
        if result.get("skipped"):
            print("\nEm Trợ Lý đã có trên máy và Gateway đã được kiểm tra. Không cài lại.")
        elif result.get("upgraded"):
            print("\nĐã nâng cấp OpenClaw và kiểm tra Gateway. Đăng nhập Zalo vẫn cần quét QR bằng /zaloqr.")
        else:
            print("\nCài đặt hoàn tất. Đăng nhập Zalo vẫn cần quét QR bằng /zaloqr.")
        print("Thư mục: " + result["root"])
        print("Lệnh kiểm tra: " + command_name + " status")
        print('Nếu cài bằng bash, chạy trong terminal hiện tại: export PATH="$PATH:$HOME/.local/bin"; hash -r')
        shell_path = cli_info.get("shell_path", {})
        if not (shell_path.get("updated") or shell_path.get("reason") == "already-configured"):
            print("Chưa thiết lập được PATH lâu dài (" + shell_path.get("reason", "không rõ") + ").")
        print("Lệnh trực tiếp: " + shlex.quote(str(Path(command_dir) / command_name)) + " status")
        print("Trên Telegram dùng /zaloqr hoặc /zalostatus.")
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nĐã dừng. Nếu đã tạo instance, hãy kiểm tra trước khi cài lại.", file=sys.stderr)
    except (RuntimeError, ValueError, FileExistsError) as error:
        print("Chưa hoàn tất: " + safe_error(error, values), file=sys.stderr)
    except Exception:
        print("Chưa hoàn tất do lỗi môi trường. Kiểm tra instance trước khi thử lại.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

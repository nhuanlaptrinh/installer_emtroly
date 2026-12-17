"""Safely validate a Telegram bot and preserve its existing command menu."""

import json
import os
from pathlib import Path
import re
import time
import urllib.request

import net_utils
import settings


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_token(token: str) -> str:
    cleaned = settings.clean_text(token)
    cleaned = re.sub(r"\s+", "", cleaned)
    m = re.fullmatch(r"(?i)bot([0-9]{5,}:[A-Za-z0-9_-]{20,})", cleaned)
    return m.group(1) if m else cleaned


def privacy_warning(bot_me) -> str:
    if isinstance(bot_me, dict) and bot_me.get("can_read_all_group_messages") is False:
        return (
            "Lưu ý: Bot đang bật Privacy Mode — hãy mở @BotFather gõ /setprivacy → chọn Bot → Disable "
            "(hoặc cấp quyền Admin nhóm cho Bot) để Bot đọc được mọi tin nhắn trong nhóm."
        )
    return ""


def api(token, method, body=None):
    token = normalize_token(token)
    if not re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Invalid Telegram token")
    if method not in {"getMe", "getMyCommands", "setMyCommands", "getUpdates", "sendMessage"}:
        raise ValueError("Unsupported Telegram operation")
    url = "https://api.telegram.org/bot" + token + "/" + method
    if method == "getUpdates":
        url += "?limit=50"
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json; charset=utf-8"})
    req_timeout = 15 if method == "sendMessage" else 45
    req_retries = 0 if method == "sendMessage" else None
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with net_utils.urlopen_with_retry(
            request, timeout=req_timeout, retries=req_retries, opener=opener, handlers=(_NoRedirect(),)
        ) as response:
            result = json.loads(response.read(1024 * 1024))
    except Exception:
        raise RuntimeError("Telegram request failed; check the connection and bot token") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram did not accept the request")
    return result.get("result")


def verify_bot(token):
    result = api(token, "getMe")
    if not isinstance(result, dict) or result.get("is_bot") is not True:
        raise RuntimeError("Telegram did not confirm a bot")
    return result


def fetch_ids_from_updates(token):
    me = verify_bot(token)
    bot_name = ("@" + me["username"]) if me.get("username") else str(me.get("first_name", "Bot"))
    updates = api(token, "getUpdates") or []
    owners = []
    groups = []
    seen_owners = set()
    seen_groups = set()
    for upd in updates if isinstance(updates, list) else []:
        if not isinstance(upd, dict):
            continue
        candidates = [
            upd.get(k)
            for k in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member")
            if isinstance(upd.get(k), dict)
        ]
        cbq = upd.get("callback_query")
        if isinstance(cbq, dict):
            if isinstance(cbq.get("from"), dict):
                candidates.append({"from": cbq["from"]})
            if isinstance(cbq.get("message"), dict):
                candidates.append(cbq["message"])
        for item in candidates:
            frm = item.get("from")
            if isinstance(frm, dict) and not frm.get("is_bot"):
                uid = str(frm.get("id", ""))
                if re.fullmatch(r"[1-9][0-9]*", uid) and uid not in seen_owners:
                    seen_owners.add(uid)
                    owners.append(uid)
            chat = item.get("chat")
            if isinstance(chat, dict):
                cid = str(chat.get("id", ""))
                if re.fullmatch(r"-[1-9][0-9]*", cid) and cid not in seen_groups:
                    seen_groups.add(cid)
                    groups.append(cid)
                elif re.fullmatch(r"[1-9][0-9]*", cid) and chat.get("type") == "private" and cid not in seen_owners:
                    seen_owners.add(cid)
                    owners.append(cid)
    return {
        "bot_username": bot_name,
        "owner_id": owners[0] if owners else "",
        "group_id": ",".join(groups),
        "owners": owners,
        "groups": groups,
        "can_read_all_group_messages": me.get("can_read_all_group_messages"),
        "privacy_warning": privacy_warning(me),
    }


def ensure_menu(token):
    current = api(token, "getMyCommands")
    if not isinstance(current, list):
        raise RuntimeError("Telegram command menu has an unexpected format")
    required = [{"command": "zaloqr", "description": "Tao QR dang nhap Zalo"},
                {"command": "zalostatus", "description": "Kiem tra trang thai Zalo"}]
    names = {item["command"] for item in required}
    for item in current:
        if not isinstance(item, dict) or not isinstance(item.get("command"), str) or not isinstance(item.get("description"), str):
            raise RuntimeError("Telegram command menu has an unexpected entry")
        if item["command"] not in names:
            required.append({"command": item["command"], "description": item["description"]})
            names.add(item["command"])
    if len(required) > 100:
        raise RuntimeError("Telegram command menu is full; existing commands were not changed")
    if api(token, "setMyCommands", {"commands": required}) is not True:
        raise RuntimeError("Telegram command menu was not updated")
    for attempt in range(8):
        result = api(token, "getMyCommands")
        if isinstance(result, list) and {"zaloqr", "zalostatus"}.issubset(
                {item.get("command") for item in result if isinstance(item, dict)}):
            return
        if attempt < 7:
            time.sleep(2)
    raise RuntimeError("Telegram command menu could not be verified")


_APP_DEFAULT_NAMES = {
    "social-auto-publisher": "Đăng Bài Đa Kênh",
    "beatapi-video-mcp": "Muse Video 2 (BeatAPI MCP)",
    "higgsfield-video-mcp": "Higgsfield Video MCP",
    "mc-video": "Video Người Dẫn AI",
    "openmontage-video": "Video Đồ Họa Studio",
    "video-factory-ai": "Video Ngắn AI",
    "zalo-personal": "Kết Nối Zalo Cá Nhân",
    "codex-cli": "Codex CLI",
    "antigravity-suite": "Antigravity IDE",
    "combo-dev-3": "Bộ Công Cụ Lập Trình AI (3 trong 1)",
}

_APP_USAGE_GUIDES = {
    "social-auto-publisher": "👉 Lệnh tắt: dangbai (hoặc /dangbai, dbdk) — Anh/chị điền khóa kết nối (.env) trong Kho ứng dụng rồi nhắn dangbai để lên lịch đăng Fanpage, YouTube, TikTok.",
    "beatapi-video-mcp": "👉 Lệnh tắt: musevideo (hoặc /musevideo, beatapi) — Dán BEATAPI_API_KEY và nhắn yêu cầu tạo video 720p có âm thanh ngay trong Bot Telegram riêng.",
    "higgsfield-video-mcp": "👉 Lệnh tắt: higgsfield (hoặc /higgsfield, hfvideo) — Kết nối OAuth Higgsfield rồi nhắn yêu cầu tạo video trong Bot Telegram riêng.",
    "mc-video": '👉 Lệnh tắt: mcvideo (hoặc /mcvideo, vdmc) — Anh/chị gửi video tự quay hoặc nhắn "mcvideo 20s [chủ đề]" để dựng MC AI & hậu kỳ Karaoke ngay tại đây.',
    "openmontage-video": '👉 Lệnh tắt: videodohoa (hoặc /videodohoa, vdh) — Anh/chị nhắn "vdh 24s [chủ đề]" để dựng video đồ họa đa cảnh hoặc ghép clip ngay tại đây.',
    "video-factory-ai": '👉 Lệnh tắt: videongan (hoặc /videongan, vdn) — Anh/chị nhắn "vdn 20s [chủ đề]" ngay tại đây để sản xuất video ngắn Reels/TikTok.',
    "zalo-personal": "👉 Lệnh tắt: /zaloqr (hoặc zaloqr, zalostatus) — Anh/chị gõ ngay tại đây để quét mã QR đăng nhập Zalo cá nhân.",
    "codex-cli": "👉 Lệnh tắt: codex — Công cụ lập trình & tự sửa lỗi Codex CLI đã sẵn sàng trên máy.",
    "antigravity-suite": "👉 Môi trường lập trình AI Antigravity IDE tích hợp Codex đã sẵn sàng trên máy.",
    "combo-dev-3": "👉 Trọn gói Codex CLI, Antigravity IDE & Codex Extension đã sẵn sàng trên máy.",
}


def _clean_valid_token(raw: str) -> str:
    if not raw or not str(raw).strip():
        return ""
    norm = normalize_token(str(raw))
    return norm if re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", norm) else ""


def _extract_owner_ids(raw_items) -> list[str]:
    owners: list[str] = []
    if isinstance(raw_items, str):
        parts = re.split(r"[,;\s]+", raw_items)
    elif isinstance(raw_items, (list, tuple, set)):
        parts = [str(x) for x in raw_items]
    else:
        parts = []
    for part in parts:
        tok = str(part or "").strip()
        if not tok or tok.lower().startswith("zalouser:"):
            continue
        m = re.fullmatch(r"(?i)(?:telegram:)?([1-9][0-9]*)", tok)
        if m and m.group(1) not in owners:
            owners.append(m.group(1))
    return owners


def resolve_instance_notice_targets(
    *,
    token: str = "",
    owner_ids: str | list[str] = "",
    assistant_name: str = "",
    root: str | Path | None = None,
    preferred_member: str = "emtroly",
    home: str | Path | None = None,
) -> dict:
    resolved_home = Path(home) if home is not None else Path.home()
    candidates: list[Path] = []
    if root:
        candidates.append(Path(root))
    clean_member = str(preferred_member or "emtroly").strip() or "emtroly"
    candidates.append(resolved_home / f".openclaw-member-{clean_member}")
    candidates.append(resolved_home / "openclaw")
    try:
        candidates.extend(sorted(resolved_home.glob(".openclaw-member-*"), key=lambda p: p.stat().st_mtime, reverse=True))
    except OSError:
        pass
    candidates.append(resolved_home / ".openclaw")

    resolved_root: Path | None = None
    seen_paths: set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        if (cand / "openclaw.json").is_file() and not (cand / ".emtroly-installing.json").is_file():
            resolved_root = cand
            break

    resolved_token = _clean_valid_token(token)
    resolved_owners = _extract_owner_ids(owner_ids)
    resolved_assistant = str(assistant_name or "").strip()

    cfg = None
    if resolved_root is not None:
        if not resolved_token:
            tf = resolved_root / "telegram.token"
            if tf.is_file():
                try:
                    resolved_token = _clean_valid_token(tf.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
        try:
            cfg = json.loads((resolved_root / "openclaw.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            cfg = None

    if isinstance(cfg, dict):
        if not resolved_assistant:
            main_ag = ((cfg.get("agents") or {}).get("entries") or {}).get("main") or {}
            if isinstance(main_ag, dict) and main_ag.get("name"):
                resolved_assistant = str(main_ag["name"]).strip()

        tg_cfg = (cfg.get("channels") or {}).get("telegram") or {}
        if not resolved_token and isinstance(tg_cfg, dict):
            def _read_tok_path(raw_p: str) -> str:
                if not raw_p:
                    return ""
                p_obj = Path(str(raw_p).strip())
                tries = [p_obj]
                if resolved_root is not None and p_obj.name:
                    tries.append(resolved_root / p_obj.name)
                for pt in tries:
                    if pt.is_file():
                        try:
                            t = _clean_valid_token(pt.read_text(encoding="utf-8", errors="ignore"))
                            if t:
                                return t
                        except OSError:
                            pass
                return ""

            accounts = tg_cfg.get("accounts") if isinstance(tg_cfg.get("accounts"), dict) else {}
            acct_order: list[str] = []
            if tg_cfg.get("defaultAccount"):
                acct_order.append(str(tg_cfg["defaultAccount"]))
            for k in accounts:
                if str(k) not in acct_order:
                    acct_order.append(str(k))
            for a_name in acct_order:
                acc = accounts.get(a_name)
                if not isinstance(acc, dict):
                    continue
                if acc.get("botToken"):
                    resolved_token = _clean_valid_token(str(acc["botToken"]))
                    if resolved_token:
                        break
                if acc.get("tokenFile"):
                    resolved_token = _read_tok_path(str(acc["tokenFile"]))
                    if resolved_token:
                        break
            if not resolved_token and tg_cfg.get("botToken"):
                resolved_token = _clean_valid_token(str(tg_cfg["botToken"]))
            if not resolved_token and tg_cfg.get("tokenFile"):
                resolved_token = _read_tok_path(str(tg_cfg["tokenFile"]))

        if not resolved_owners:
            cmd_owners = (cfg.get("commands") or {}).get("ownerAllowFrom") or []
            if isinstance(cmd_owners, list):
                tg_prefixed = [str(x) for x in cmd_owners if str(x).strip().lower().startswith("telegram:")]
                resolved_owners = _extract_owner_ids(tg_prefixed)
            if not resolved_owners:
                elev_tg = (((cfg.get("tools") or {}).get("elevated") or {}).get("allowFrom") or {}).get("telegram") or []
                resolved_owners = _extract_owner_ids(elev_tg)
            if not resolved_owners and isinstance(tg_cfg, dict):
                accounts = tg_cfg.get("accounts") if isinstance(tg_cfg.get("accounts"), dict) else {}
                for acc in accounts.values():
                    if isinstance(acc, dict) and acc.get("allowFrom"):
                        resolved_owners.extend(x for x in _extract_owner_ids(acc["allowFrom"]) if x not in resolved_owners)
                if not resolved_owners and tg_cfg.get("allowFrom"):
                    resolved_owners = _extract_owner_ids(tg_cfg["allowFrom"])

    if not resolved_token or not resolved_owners:
        try:
            import license_gate
            draft = license_gate.get_saved_setup_draft()
            if isinstance(draft, dict):
                if not resolved_token and draft.get("telegram_token"):
                    resolved_token = _clean_valid_token(str(draft["telegram_token"]))
                if not resolved_owners and draft.get("owner_ids"):
                    resolved_owners = _extract_owner_ids(str(draft["owner_ids"]))
                if not resolved_assistant and draft.get("assistant_name"):
                    resolved_assistant = str(draft["assistant_name"]).strip()
        except Exception:
            pass

    return {
        "token": resolved_token,
        "owner_ids": resolved_owners,
        "assistant_name": resolved_assistant or "Em Trợ Lý",
        "root": str(resolved_root) if resolved_root else "",
    }


def format_install_notice_message(
    *,
    target_type: str = "emtroly",
    app_id: str = "",
    app_name: str = "",
    assistant_name: str = "Em Trợ Lý",
    version: str = "",
    is_update: bool = False,
) -> str:
    clean_assistant = str(assistant_name or "").strip() or "Em Trợ Lý"
    ver_clean = str(version or "").strip()
    if ver_clean:
        ver_suffix = f" ({ver_clean})" if ver_clean.lower().startswith("v") else f" (v{ver_clean})"
    else:
        ver_suffix = ""

    if str(target_type or "").strip().lower() == "emtroly":
        label = f"Em Trợ Lý{ver_suffix}" if clean_assistant.lower() == "em trợ lý" else f"Em Trợ Lý ({clean_assistant}){ver_suffix}"
        if is_update:
            return (
                f"✅ {label} đã cập nhật xong, xin mời sử dụng!\n\n"
                "👉 Hệ thống & Gateway đã sẵn sàng hoạt động. Anh/chị có thể nhắn yêu cầu công việc trực tiếp tại đây "
                "(hoặc gõ /zaloqr để kiểm tra kết nối Zalo cá nhân)."
            )
        return (
            f"✅ {label} đã cài xong, xin mời sử dụng!\n\n"
            "👉 Bot Telegram & Gateway đã sẵn sàng hoạt động. Anh/chị có thể nhắn yêu cầu công việc trực tiếp tại đây "
            "(hoặc gõ /zaloqr nếu muốn kết nối thêm Zalo cá nhân)."
        )

    aid = str(app_id or "").strip().lower()
    clean_app = str(app_name or "").strip() or _APP_DEFAULT_NAMES.get(aid, "Ứng dụng mở rộng")
    verb = "cập nhật xong" if is_update else "cài xong"
    guide = _APP_USAGE_GUIDES.get(aid, "👉 Ứng dụng đã tích hợp sẵn sàng cùng Em Trợ Lý.")
    return f'✅ Ứng dụng "{clean_app}"{ver_suffix} trong Kho ứng dụng đã {verb}, xin mời sử dụng!\n\n{guide}'


def send_owner_install_notice(
    *,
    target_type: str = "emtroly",
    app_id: str = "",
    app_name: str = "",
    assistant_name: str = "",
    version: str = "",
    is_update: bool = False,
    token: str = "",
    owner_ids: str | list[str] = "",
    root: str | Path | None = None,
    preferred_member: str = "emtroly",
    home: str | Path | None = None,
    custom_message: str = "",
) -> dict:
    if os.environ.get("EMTROLY_DISABLE_TELEGRAM_NOTICE", "").strip() == "1":
        return {"sent": False, "sent_count": 0, "owner_count": 0, "message_ids": [], "error": "disabled"}

    targets = resolve_instance_notice_targets(
        token=token,
        owner_ids=owner_ids,
        assistant_name=assistant_name,
        root=root,
        preferred_member=preferred_member,
        home=home,
    )
    bot_token = targets["token"]
    owners = list(targets["owner_ids"])
    if not bot_token or not owners:
        return {
            "sent": False,
            "sent_count": 0,
            "owner_count": len(owners),
            "message_ids": [],
            "error": "missing-telegram-credentials",
        }

    text = str(custom_message or "").strip() or format_install_notice_message(
        target_type=target_type,
        app_id=app_id,
        app_name=app_name,
        assistant_name=targets["assistant_name"],
        version=version,
        is_update=is_update,
    )

    sent_count = 0
    msg_ids: list[str] = []
    last_err = ""

    for owner_id in owners:
        try:
            res_obj = api(
                bot_token,
                "sendMessage",
                {
                    "chat_id": str(owner_id),
                    "text": text,
                    "disable_web_page_preview": True,
                },
            )
            sent_count += 1
            if isinstance(res_obj, dict) and res_obj.get("message_id") is not None:
                msg_ids.append(str(res_obj["message_id"]))
        except Exception as exc:
            err_s = str(exc)
            if bot_token:
                err_s = err_s.replace(bot_token, "[REDACTED_TELEGRAM_TOKEN]")
            last_err = err_s

    return {
        "sent": sent_count > 0,
        "sent_count": sent_count,
        "owner_count": len(owners),
        "message_ids": msg_ids,
        "error": last_err,
    }

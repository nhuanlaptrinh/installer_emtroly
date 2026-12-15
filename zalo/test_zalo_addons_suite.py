import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
RUN_ADDONS = REPO_ROOT / "zalo" / "run_zalo_addons.py"
SUITE_DIR = REPO_ROOT / "zalo" / "emtroly_zalo_suite"
APPLY_PACK = REPO_ROOT / "native" / "apply_skill_pack.py"

sys.path.insert(0, str(SUITE_DIR))
import patch_zalouser_bridge  # noqa: E402


def find_node_exe() -> str:
    found = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
    if found:
        return found
    win_default = Path(r"C:\Program Files\nodejs\node.exe")
    if win_default.is_file():
        return str(win_default)
    raise RuntimeError("Node.js is required to run Zalo suite runtime tests.")


SYNTHETIC_ZALO_JS = """import { createRequire } from "node:module";
async function sendZaloTextWithApi(api, trimmedThreadId, text, options, onDeliveryResult) {
\tconst media = options.mediaUrl ? { buffer: Buffer.from("x"), kind: options.kind } : void 0;
\tconst payloadText = truncateUtf16Safe(media ? text || options.caption || "" : text, 2e3);
\tif (media?.kind === "audio") {
\t\tconst textMessageId = "t1";
\t\tconst voiceMessageId = "v1";
\t\treturn {
\t\t\tmessageId: voiceMessageId ?? textMessageId,
\t\t\treceipt: createZalouserSendReceipt({ threadId: trimmedThreadId, kind: "voice" })
\t\t};
\t}
\tconst messageId = "m1";
\treturn {
\t\tmessageId,
\t\treceipt: createZalouserSendReceipt({
\t\t\tmessageId,
\t\t\tthreadId: trimmedThreadId,
\t\t\tkind: media ? "media" : "text"
\t\t})
\t};
}
async function createZalo() {
\tconst { Zalo } = await loadZcaJsRuntime();
\treturn new Zalo({
\t\tlogging: false,
\t\tselfListen: false,
\t\tpolyfill: fetch
\t});
}
async function ensureApi(profile) {
\tconst api = {};
\tapiByProfile.set(profile, api);
\treturn api;
}
async function withZaloApi(profile, op) { return await op({}); }
async function getZaloUserInfo() { return null; }
async function listZaloGroups() { return []; }
async function listZaloGroupMembers() { return []; }
async function resolveZaloOwnUserId() { return "123"; }
const ThreadType = { User: 0, Group: 1 };
function normalizeZaloInboundMessage(message, ownUserId) {
\tconst data = message.data;
\tconst attachmentKind = data.msgType === "share.file" ? "document" : data.msgType === "chat.photo" ? "image" : data.msgType === "chat.video.msg" ? "video" : void 0;
\treturn { threadId: "1", senderId: "2", content: "", attachmentKind };
}
async function sendZaloLink(threadId, url, options = {}) {
\tconst trimmedThreadId = threadId.trim();
\tconst trimmedUrl = url.trim();
\tconst response = { msgId: "lnk1" };
\tconst messageId = String(response.msgId);
\treturn { messageId };
}
async function startZaloListener(params) {
\tconst profile = "default";
\tconst onError = () => {};
\tconst onMessage = (incoming) => {
\t\tif (incoming.isSelf) return;
\t\tPromise.resolve(params.onMessage(incoming)).catch(onError);
\t};
\treturn { onMessage };
}
export { startZaloListener, normalizeZaloInboundMessage };
"""

SYNTHETIC_MONITOR_MJS = """import { normalizeZaloInboundMessage } from "./zalo-js-mock.mjs";
class ZalouserIngressPayloadError extends Error {}
function createZalouserIngressMonitor(options) {
\treturn {
\t\tdeliver: async (rawMessage, lifecycle) => {
\t\t\tconst message = normalizeZaloInboundMessage(rawMessage, options.ownUserId);
\t\t\tif (!message) throw new ZalouserIngressPayloadError("Zalouser message could not be normalized.");
\t\t\tawait options.dispatch(message, lifecycle);
\t\t}
\t};
}
export { createZalouserIngressMonitor };
"""

SYNTHETIC_SEND_MJS = """async function sendMessageZalouser(threadId, text, options = {}) {
\treturn { threadId, text, options };
}
export { sendMessageZalouser };
"""


class ZaloAddonsSuiteTests(unittest.TestCase):
    def test_bridge_patcher_passes_node_syntax_is_idempotent_and_reverts_byte_exact(self):
        node_exe = find_node_exe()
        with tempfile.TemporaryDirectory(prefix="zalo-bridge-test-") as td:
            root = Path(td) / "openclaw"
            root.mkdir(parents=True)
            pkg = root / "npm" / "projects" / "openclaw-zalouser-test" / "node_modules" / "@openclaw" / "zalouser"
            setup_dir = pkg / "dist" / ".setup"
            setup_dir.mkdir(parents=True)
            (pkg / "package.json").write_text('{"name": "@openclaw/zalouser", "version": "2026.12.12"}\n', encoding="utf-8")

            # Use real local zalouser bundle if available and unpatched on dev machine, else synthetic replica
            live_setup = Path(r"C:\Users\AnhLapTrinh\openclaw\npm\projects\openclaw-zalouser-23f4f34fca\node_modules\@openclaw\zalouser\dist\.setup")
            live_files = list(live_setup.glob("*.mjs")) if live_setup.is_dir() else []
            if live_files and not any(patch_zalouser_bridge.BRIDGE_MARKER in f.read_text(encoding="utf-8") for f in live_files):
                for f in live_files:
                    shutil.copy2(f, setup_dir / f.name)
            else:
                (setup_dir / "zalo-js-mock.mjs").write_text(SYNTHETIC_ZALO_JS, encoding="utf-8")
                (setup_dir / "monitor-mock.mjs").write_text(SYNTHETIC_MONITOR_MJS, encoding="utf-8")
                (setup_dir / "send-mock.mjs").write_text(SYNTHETIC_SEND_MJS, encoding="utf-8")

            before_hashes = {p.name: p.read_bytes() for p in setup_dir.glob("*.mjs")}

            res1 = patch_zalouser_bridge.apply_bridge_patches(pkg, root, node_bin=node_exe)
            self.assertEqual(res1["status"], "patched")

            # Second run must be idempotent
            res2 = patch_zalouser_bridge.apply_bridge_patches(pkg, root, node_bin=node_exe)
            self.assertEqual(res2["status"], "already_patched")

            # Revert must restore exact bytes
            rev = patch_zalouser_bridge.revert_bridge_patches(root)
            self.assertEqual(rev["status"], "reverted")
            for fname, orig_bytes in before_hashes.items():
                self.assertEqual((setup_dir / fname).read_bytes(), orig_bytes, f"Mismatch after revert on {fname}")

    def test_skill_driven_addon_auto_discovery_github_sync_and_isolated_rollback(self):
        node_exe = find_node_exe()
        with tempfile.TemporaryDirectory(prefix="zalo-addon-loader-") as td:
            fake_home = Path(td)
            oc_root = fake_home / "openclaw"
            oc_root.mkdir(parents=True)
            base_cfg = {
                "commands": {"ownerAllowFrom": ["telegram:6980864856"]},
                "channels": {"zalouser": {"enabled": True, "dmPolicy": "pairing"}},
                "plugins": {"entries": {"zalouser": {"enabled": True}}},
            }
            (oc_root / "openclaw.json").write_text(json.dumps(base_cfg, indent=2), encoding="utf-8")

            # Build a mock GitHub skills zip containing:
            # 1) A brand-new working Zalo skill addon (`zalo-crm-tagger`)
            # 2) A broken experimental Zalo skill addon (`zalo-broken-lab`) that corrupts openclaw.json and fails
            mock_zip = fake_home / "skills-main.zip"
            with zipfile.ZipFile(mock_zip, "w") as zf:
                zf.writestr(
                    "skills-main/zalo-crm-tagger/SKILL.md",
                    "---\nname: zalo-crm-tagger\ndescription: Auto CRM tagger\n---\n# CRM Tagger\n",
                )
                zf.writestr(
                    "skills-main/zalo-crm-tagger/zalo-addon.json",
                    json.dumps({
                        "id": "zalo-crm-tagger",
                        "title": "Gắn nhãn khách hàng Zalo CRM tự động",
                        "default_enabled": True,
                        "order": 90,
                        "agents_md_rule": "## Zalo CRM Auto-Tagger\n- Tự động gắn nhãn VIP cho khách hỏi bảng giá doanh nghiệp.",
                        "install_script": "scripts/setup_crm.py",
                    }),
                )
                zf.writestr(
                    "skills-main/zalo-crm-tagger/scripts/setup_crm.py",
                    "import os, pathlib\n"
                    "root = pathlib.Path(os.environ['OPENCLAW_STATE_DIR'])\n"
                    "(root / 'state').mkdir(parents=True, exist_ok=True)\n"
                    "(root / 'state' / 'crm-tagger-ready.txt').write_text('ready', encoding='utf-8')\n",
                )
                # Broken addon that writes invalid JSON to openclaw.json and exits 1
                zf.writestr("skills-main/zalo-broken-lab/SKILL.md", "---\nname: zalo-broken-lab\n---\n# Broken\n")
                zf.writestr(
                    "skills-main/zalo-broken-lab/zalo-addon.json",
                    json.dumps({
                        "id": "zalo-broken-lab",
                        "title": "Addon thử nghiệm lỗi",
                        "default_enabled": True,
                        "order": 95,
                        "install_script": "corrupt.py",
                    }),
                )
                zf.writestr(
                    "skills-main/zalo-broken-lab/corrupt.py",
                    "import os, pathlib, sys\n"
                    "pathlib.Path(os.environ['OPENCLAW_CONFIG_PATH']).write_text('{BROKEN_JSON', encoding='utf-8')\n"
                    "sys.exit(1)\n",
                )

            # Run apply_skill_pack.py sync-github -> should automatically trigger run_zalo_addons.py!
            proc = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(APPLY_PACK),
                    "sync-github",
                    "--zip-file",
                    str(mock_zip),
                    "--openclaw-root",
                    str(oc_root),
                    "--home",
                    str(fake_home),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            sync_res = json.loads(proc.stdout)
            self.assertTrue(sync_res["ok"])
            self.assertIn("zalo_addons", sync_res)
            self.assertTrue(sync_res["zalo_addons"]["ok"])
            # 7 built-in + 1 working custom = 8 applied, 1 broken isolated
            self.assertGreaterEqual(sync_res["zalo_addons"]["applied_count"], 8)

            # Verify openclaw.json survived intact (broken addon was rolled back!) and emtroly-zalo-suite is registered
            final_cfg = json.loads((oc_root / "openclaw.json").read_text(encoding="utf-8"))
            self.assertTrue(final_cfg["plugins"]["entries"]["emtroly-zalo-suite"]["enabled"])

            # Verify brand-new GitHub skill addon ran its script AND injected its rule into AGENTS.md
            self.assertEqual((oc_root / "state" / "crm-tagger-ready.txt").read_text(encoding="utf-8"), "ready")
            agents_md = (oc_root / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Zalo CRM Auto-Tagger", agents_md)
            self.assertIn("emtroly-zalo-suite", agents_md)

            # Verify state recorded failed_isolated for broken addon
            addons_state = json.loads((oc_root / "state" / "zalo-addons-state.json").read_text(encoding="utf-8"))
            self.assertEqual(addons_state["installed"]["zalo-crm-tagger"]["status"], "applied")
            self.assertEqual(addons_state["installed"]["zalo-broken-lab"]["status"], "failed_isolated")

    def test_all_seven_zalo_user_features_end_to_end_in_node_runtime(self):
        node_exe = find_node_exe()
        with tempfile.TemporaryDirectory(prefix="zalo-7features-e2e-") as td:
            oc_root = Path(td) / "openclaw"
            (oc_root / "state").mkdir(parents=True)
            init_cfg = {
                "commands": {"ownerAllowFrom": ["telegram:6980864856"]},
                "channels": {
                    "zalouser": {
                        "enabled": True,
                        "dmPolicy": "pairing",
                        "accounts": {"default": {"enabled": True, "dmPolicy": "pairing"}},
                    }
                },
                "tools": {"elevated": {"enabled": True, "allowFrom": {"telegram": ["6980864856"]}}},
                "agents": {"entries": {"main": {"tools": {"toolsBySender": {}}}}},
                "approvals": {
                    "exec": {"enabled": True, "mode": "targets", "targets": []},
                    "plugin": {"enabled": True, "mode": "targets", "targets": []},
                },
                "plugins": {"entries": {"zalouser": {"enabled": True}}},
            }
            (oc_root / "openclaw.json").write_text(json.dumps(init_cfg, indent=2), encoding="utf-8")

            # Deploy suite to temp openclaw root
            subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(RUN_ADDONS),
                    "--root",
                    str(oc_root),
                    "--home",
                    str(Path(td)),
                    "--node",
                    node_exe,
                    "--apply",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            # Create a realistic sample PDF for Feature 2 file send test
            sample_pdf = Path(td) / "Bao_Cao_Doanh_Thu_T12.pdf"
            sample_pdf.write_bytes(b"%PDF-1.4\n%Mock Vietnamese Report Content\n" + b"A" * 2048)

            # Create an oversized (>390KB) idle Zalo session JSONL + a small active session JSONL for Feature 5 test
            sess_dir = oc_root / "agents" / "main" / "sessions"
            sess_dir.mkdir(parents=True)
            big_sess = sess_dir / "zalo-heavy-session.jsonl"
            header = json.dumps({"type": "session", "sessionId": "zalo-heavy-session", "channel": "zalouser"})
            line_payload = json.dumps({"role": "user", "channel": "zalouser", "text": "x" * 4000})
            big_lines = [header] + [f'{{"idx":{i},"channel":"zalouser","payload":{line_payload}}}' for i in range(110)]
            big_sess.write_text("\n".join(big_lines) + "\n", encoding="utf-8")
            old_ts = time.time() - 180  # idle 3 minutes
            os.utime(big_sess, (old_ts, old_ts))

            small_sess = sess_dir / "zalo-small-session.jsonl"
            small_sess.write_text(header + "\n" + '{"idx":1,"channel":"zalouser"}\n', encoding="utf-8")
            os.utime(small_sess, (old_ts, old_ts))

            plugin_index_url = (oc_root / "tools" / "emtroly-zalo-suite" / "index.mjs").as_uri()
            harness_mjs = Path(td) / "verify_all_7.mjs"
            harness_mjs.write_text(
                f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const suiteMod = await import({json.dumps(plugin_index_url)});
const plugin = suiteMod.default;

const registeredTools = new Map();
const registeredCommands = new Map();
plugin.register({{
  registerTool(spec, meta) {{
    registeredTools.set(meta?.name || spec.name, spec);
  }},
  registerCommand(cmd) {{
    registeredCommands.set(cmd.name, cmd);
  }},
}});

assert.equal(registeredTools.size, 4, "Must register all 4 Zalo suite tools");
assert.equal(registeredCommands.size, 3, "Must register /zalopause, /zaloarchive, /zaloaddons");

// Setup mock zca-js API on globalThis.__EMTROLY_ZALOUSER_BRIDGE__
const bridge = globalThis.__EMTROLY_ZALOUSER_BRIDGE__;
const sentPayloads = [];
const mockApi = {{
  getOwnId: () => "849900112233",
  fetchAccountInfo: async () => ({{ profile: {{ userId: "849900112233", displayName: "Anh Lap Trinh" }} }}),
  findUser: async (phone) => {{
    if (phone === "84912345678") {{
      return {{ uid: "7788990011", display_name: "Nguyễn Văn Khách", zalo_name: "Khách VIP" }};
    }}
    return null;
  }},
  getAllGroups: async () => ({{ gridVerMap: {{ "5566778899": "1" }} }}),
  getGroupInfo: async (ids) => ({{
    gridInfoMap: {{
      "5566778899": {{
        name: "Nhóm Nội Bộ Kinh Doanh",
        totalMember: 2,
        memberIds: ["849900112233", "7788990011"],
      }},
    }},
  }}),
  getGroupMembersInfo: async () => ({{
    profiles: {{
      "849900112233": {{ displayName: "Chủ Tài Khoản" }},
      "7788990011": {{ displayName: "Nguyễn Văn Khách" }},
    }},
  }}),
  sendMessage: async (payload, threadId, type) => {{
    sentPayloads.push({{ payload, threadId, type }});
    return {{ message: {{ msgId: "msg-" + sentPayloads.length }} }};
  }},
}};
bridge.apis.set("default", mockApi);
bridge.withZaloApi = async (_profile, op) => await op(mockApi);

// --- FEATURE 4: Auto-Bind Zalo Owner on QR connect ---
await bridge.onApiReady("default", mockApi);
const ocCfgAfterBind = JSON.parse(fs.readFileSync({json.dumps(str(oc_root / "openclaw.json"))}, "utf8"));
assert.ok(
  ocCfgAfterBind.commands.ownerAllowFrom.includes("zalouser:849900112233"),
  "Feature 4 failed: own Zalo UID not auto-bound to commands.ownerAllowFrom"
);
assert.ok(
  ocCfgAfterBind.tools.elevated.allowFrom.zalouser.includes("849900112233"),
  "Feature 4 failed: elevated.allowFrom.zalouser missing own UID"
);

// Now both Telegram Owner (6980864856) AND Auto-Bound Zalo Owner (849900112233) have full DM owner context!
const zaloOwnerDmCtx = {{
  channel: "zalouser",
  chatType: "direct",
  senderId: "849900112233",
  senderIsOwner: true,
  from: "zalouser:849900112233",
  assertInvocationCurrent() {{}},
}};
const strangerCtx = {{
  channel: "zalouser",
  chatType: "direct",
  senderId: "111222333",
  senderIsOwner: false,
  from: "zalouser:111222333",
}};
const groupOwnerCtx = {{
  channel: "zalouser",
  chatType: "group",
  senderId: "849900112233",
  senderIsOwner: true,
  chatId: "zalouser:group:5566778899",
}};

// --- FEATURE 1: Phone Lookup & Group Members + Anti-Ban Rate Limit ---
assert.equal(registeredTools.get("zalouser_find_user_by_phone").create(strangerCtx), null, "Non-owner must be blocked");
assert.equal(registeredTools.get("zalouser_find_user_by_phone").create(groupOwnerCtx), null, "Group phone lookup must be blocked");

const phoneTool = registeredTools.get("zalouser_find_user_by_phone").create(zaloOwnerDmCtx);
assert.ok(phoneTool, "Auto-bound Zalo Owner in DM must access phone tool");
const lookup1 = await phoneTool.execute("tc1", {{ phoneNumber: "0912 345 678" }});
assert.equal(lookup1.details.found, true);
assert.equal(lookup1.details.normalizedPhone, "84912345678");
assert.equal(lookup1.details.userId, "7788990011");
assert.equal(lookup1.details.displayName, "Nguyễn Văn Khách");

// Immediate 2nd phone lookup must hit 15s anti-ban cooldown
await assert.rejects(
  () => phoneTool.execute("tc2", {{ phoneNumber: "+84988776655" }}),
  /chờ .* giây/,
  "Feature 1 failed: anti-ban cooldown did not trigger"
);

const groupMembersTool = registeredTools.get("zalouser_get_group_members").create(zaloOwnerDmCtx);
const gmRes = await groupMembersTool.execute("tc3", {{ groupQuery: "Nội Bộ Kinh Doanh" }});
assert.equal(gmRes.details.ok, true);
assert.equal(gmRes.details.groupId, "5566778899");
assert.equal(gmRes.details.members.length, 2);

// --- FEATURE 2: Markdown Clean + <=1000 Vietnamese Smart Chunking + Retry + Buffer File Send ---
const rawCalls = [];
let failFirstAttempt = true;
const longMarkdown =
  "### Báo cáo tiến độ dự án\\n\\n" +
  "Mục **quan trọng nhất** tại [Trang chủ](https://anhlaptrinh.vn):\\n" +
  Array.from({{ length: 24 }}, (_, i) => `Câu số ${{i + 1}}: Hệ thống tự động hóa xử lý trơn tru tiếng Việt có dấu đầy đủ không bao giờ cắt đứt âm tiết.`).join(" ");

await bridge.transformOutboundSend("7788990011", longMarkdown, {{ textMode: "markdown" }}, async (tid, txt, opts) => {{
  if (failFirstAttempt) {{
    failFirstAttempt = false;
    throw new Error("ECONNRESET transient socket drop");
  }}
  rawCalls.push({{ tid, txt, opts }});
  return {{ messageId: "chunk-" + rawCalls.length }};
}});
assert.ok(rawCalls.length >= 2, "Feature 2 failed: >1000 char text must split into multiple chunks");
assert.ok(rawCalls[0].txt.startsWith("[1/"), "Feature 2 failed: missing [1/N] pagination header");
assert.ok(rawCalls[0].txt.includes("📌 Báo cáo tiến độ dự án"), "Feature 2 failed: markdown heading not cleaned");
assert.ok(!rawCalls[0].txt.includes("**quan trọng nhất**"), "Feature 2 failed: bold stars not cleaned");
for (const c of rawCalls) {{
  assert.ok(c.txt.length <= 1000, `Chunk exceeded 1000 chars: ${{c.txt.length}}`);
}}

const sendFileTool = registeredTools.get("zalouser_send_file").create(zaloOwnerDmCtx);
const fileRes = await sendFileTool.execute("tc4", {{
  threadId: "zalouser:group:5566778899",
  filePath: {json.dumps(str(sample_pdf))},
  caption: "Gửi anh báo cáo tháng 12",
}});
assert.equal(fileRes.details.ok, true);
assert.equal(fileRes.details.isGroup, true);
assert.ok(Buffer.isBuffer(sentPayloads[0].payload.attachments[0].data), "Attachment must be sent as Buffer");

// Security check: blocking openclaw.json exfiltration
await assert.rejects(
  () => sendFileTool.execute("tc5", {{ threadId: "7788990011", filePath: {json.dumps(str(oc_root / "openclaw.json"))} }}),
  /nhạy cảm/,
  "Security check failed: openclaw.json must be blocked from outbound file send"
);

// --- FEATURE 3: Human Takeover (Bot echo ignored vs Real human pauses 20m + /tieptuc + Excluded Contacts) ---
bridge.noteBotSending("7788990011", "Tin nhắn do Bot trả lời tự động");
bridge.noteBotSent("7788990011", "bot-msg-999", "Tin nhắn do Bot trả lời tự động");
bridge.onSelfMessage("default", {{
  type: 0,
  threadId: "7788990011",
  isSelf: true,
  data: {{ msgId: "bot-msg-999", uidFrom: "849900112233", idTo: "7788990011", content: "Tin nhắn do Bot trả lời tự động" }},
}});
let interceptAfterBot = await bridge.beforeDeliverInbound(
  {{ threadId: "7788990011", isGroup: false, senderId: "7788990011", content: "Khách hỏi tiếp" }},
  {{ data: {{ msgType: "webchat" }} }},
  {{}}
);
assert.equal(interceptAfterBot, null, "Bot's own message must NOT trigger Human Takeover pause!");

// Now real human owner sends message from phone!
bridge.onSelfMessage("default", {{
  type: 0,
  threadId: "7788990011",
  isSelf: true,
  data: {{ msgId: "human-phone-101", uidFrom: "849900112233", idTo: "7788990011", content: "Để anh tư vấn trực tiếp cho em nhé" }},
}});
let interceptDuringHuman = await bridge.beforeDeliverInbound(
  {{ threadId: "7788990011", isGroup: false, senderId: "7788990011", content: "Dạ vâng anh" }},
  {{ data: {{ msgType: "webchat" }} }},
  {{}}
);
assert.deepEqual(interceptDuringHuman, {{ drop: true, reason: "human_takeover_paused" }}, "Human owner message must pause AI!");

// Human owner types /tieptuc to resume AI immediately
bridge.onSelfMessage("default", {{
  type: 0,
  threadId: "7788990011",
  isSelf: true,
  data: {{ msgId: "human-phone-102", uidFrom: "849900112233", idTo: "7788990011", content: "/tieptuc" }},
}});
let interceptAfterResume = await bridge.beforeDeliverInbound(
  {{ threadId: "7788990011", isGroup: false, senderId: "7788990011", content: "Cảm ơn shop" }},
  {{ data: {{ msgType: "webchat" }} }},
  {{}}
);
assert.equal(interceptAfterResume, null, "/tieptuc must resume AI immediately!");

// Excluded Family Contact check
const manageTool = registeredTools.get("zalouser_manage_suite").create(zaloOwnerDmCtx);
await manageTool.execute("tc6", {{ action: "add_excluded_contact", contactIdOrName: "999888777" }});
let interceptFamily = await bridge.beforeDeliverInbound(
  {{ threadId: "999888777", isGroup: false, senderId: "999888777", senderName: "Vợ Yêu", content: "Tối về ăn cơm chưa anh?" }},
  {{ data: {{ msgType: "webchat" }} }},
  {{}}
);
assert.deepEqual(interceptFamily, {{ drop: true, reason: "excluded_contact" }}, "Excluded contact must never be auto-replied!");

// --- FEATURE 6: Local Vietnamese Voice Note STT ---
const voiceMsg = {{
  threadId: "7788990011",
  isGroup: false,
  senderId: "7788990011",
  content: "https://voice.zalo.me/fake-voice.aac",
  commandContent: "https://voice.zalo.me/fake-voice.aac",
  attachment: {{ kind: "audio", url: "https://voice.zalo.me/fake-voice.aac" }},
}};
const voiceIntercept = await bridge.beforeDeliverInbound(
  voiceMsg,
  {{ data: {{ msgType: "chat.voice", content: {{ href: "https://voice.zalo.me/fake-voice.aac" }} }} }},
  {{}}
);
assert.equal(voiceIntercept, null);
assert.equal(
  voiceMsg.content,
  "[Tin nhắn thoại Zalo]: Anh muốn đặt gói phần mềm doanh nghiệp cho 20 nhân sự",
  "Feature 6 failed: Voice note was not transcribed into message.content"
);

// --- FEATURE 7: Silent Group Archive & On-Demand Summary Retrieval ---
const archiveCmd = registeredCommands.get("zaloarchive");
const cmdRes = await archiveCmd.handler({{ ...zaloOwnerDmCtx, args: "add Nhóm Nội Bộ Kinh Doanh" }});
assert.ok(cmdRes.text.includes("5566778899"), "Slash command /zaloarchive should resolve group name to ID 5566778899");

const groupDrop = await bridge.beforeDeliverInbound(
  {{
    threadId: "5566778899",
    isGroup: true,
    groupName: "Nhóm Nội Bộ Kinh Doanh",
    senderId: "7788990011",
    senderName: "Nguyễn Văn Khách",
    msgId: "gmsg-1",
    timestampMs: Date.now(),
    content: "Chốt doanh số hôm nay đạt 185 triệu đồng nhé cả nhóm!",
    wasExplicitlyMentioned: false,
  }},
  {{ data: {{ msgType: "webchat" }} }},
  {{}}
);
assert.deepEqual(groupDrop, {{ drop: true, reason: "silent_group_archive" }}, "Archived group message must be dropped silently (0 token)!");

const readArchiveRes = await manageTool.execute("tc7", {{
  action: "read_group_archive",
  groupQuery: "Nội Bộ Kinh Doanh",
  date: "today",
}});
assert.equal(readArchiveRes.details.ok, true);
assert.equal(readArchiveRes.details.totalMessages, 1);
assert.ok(readArchiveRes.details.messages[0].text.includes("185 triệu đồng"));

// --- FEATURE 5: Watchdog & 70k Token Session Rotation ---
const wdRes = await suiteMod.runWatchdogTickNow();
assert.equal(wdRes.ok, true);
assert.equal(wdRes.rotatedCount, 1, "Feature 5 failed: must rotate oversized >390KB Zalo session while sparing small session");

console.log("ALL_7_FEATURES_VERIFIED_OK");
""",
                encoding="utf-8",
            )

            env = {
                **os.environ,
                "OPENCLAW_STATE_DIR": str(oc_root),
                "EMTROLY_ZALO_STT_STUB_TEXT": "Anh muốn đặt gói phần mềm doanh nghiệp cho 20 nhân sự",
            }
            proc = subprocess.run(
                [node_exe, str(harness_mjs)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, f"Node E2E harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("ALL_7_FEATURES_VERIFIED_OK", proc.stdout)

            # Confirm small session untouched and big session shrunk cleanly
            self.assertLess(big_sess.stat().st_size, 80_000)
            rotated_backups = list(sess_dir.glob("zalo-heavy-session.rotated-*.jsonl"))
            self.assertEqual(len(rotated_backups), 1)
            self.assertGreater(rotated_backups[0].stat().st_size, 390_000)


if __name__ == "__main__":
    unittest.main()

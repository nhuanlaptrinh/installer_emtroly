"""Unit & integration tests for Video Đồ Họa Studio Pro installer, audio/SFX, raw video editor, and studio renderer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[3]
INSTALLER_DIR = Path(__file__).resolve().parent
STUDIO_DIR = Path(__file__).resolve().parents[1] / "studio"
sys.path.insert(0, str(INSTALLER_DIR))
sys.path.insert(0, str(STUDIO_DIR))

import audio_studio  # noqa: E402
import brand_kit  # noqa: E402
import install_openmontage_video as om_installer  # noqa: E402
import raw_video_editor  # noqa: E402
import telegram_studio_render as om_studio  # noqa: E402


class OpenMontageVideoModuleTests(unittest.TestCase):
    def test_catalog_lock_plugin_and_skill_entries_are_valid(self):
        catalog = json.loads((ROOT / "profiles/apps-catalog.json").read_text(encoding="utf-8"))
        matches = [a for a in catalog["apps"] if a.get("id") == "openmontage-video"]
        self.assertEqual(len(matches), 1)
        app = matches[0]
        self.assertEqual(app["name"], "Video Đồ Họa Studio")
        self.assertEqual(app["category"], "media")
        self.assertEqual(app["action_type"], "script")
        self.assertEqual(app["update_source_repo"], "https://github.com/OpenMontageInc/OpenMontage")
        self.assertEqual(len(app["api_keys"]), 6)
        self.assertEqual(len(app["base_urls"]), 6)

        lock = om_installer.read_lock()
        self.assertEqual(lock["product"], "openmontage-video")
        self.assertEqual(lock["source_repo"], "https://github.com/OpenMontageInc/OpenMontage")

        plugin_manifest = json.loads(
            (ROOT / "modules/openmontage-video/openclaw-plugin/openclaw.plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(plugin_manifest["id"], "openmontage-video")
        self.assertEqual(plugin_manifest["commandAliases"][0]["name"], "openmontage")

        registry = json.loads((ROOT / "modules/registry.json").read_text(encoding="utf-8"))
        self.assertIn("openmontage-video", registry["optional_modules"])

        skill_map = json.loads((ROOT / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertEqual(skill_map.get("openmontage-video"), ["openmontage-video"])
        self.assertTrue((ROOT / "native/skills/openmontage-video/SKILL.md").is_file())
        self.assertTrue((ROOT / "modules/openmontage-video/skills/openmontage-video/SKILL.md").is_file())
        self.assertTrue((STUDIO_DIR / "ui/studio_pro.html").is_file())
        self.assertTrue((STUDIO_DIR / "atelier/StudioProReel.tsx").is_file())
        self.assertTrue((STUDIO_DIR / "atelier/StudioFootageReel.tsx").is_file())

    def test_piper_quang_huy_defaults_and_minimal_plan(self):
        self.assertEqual(om_studio.VOICE_ID, "piper-quang-huy")
        self.assertEqual(om_studio.PIPER_SPEAKER_ID, 2)
        spoken = om_studio.normalize_vi_pronunciation("Dùng OpenClaw và OpenMontage xuất MP4 Full HD")
        self.assertIn("Ô pần Clo", spoken)
        self.assertIn("Ô pần Mông ta", spoken)
        self.assertIn("em pi bốn", spoken)

        clean, dur, aspect = om_studio.parse_brief_options("/openmontage Tạo video 15s dọc về 3 mẹo tiết kiệm điện")
        self.assertEqual(dur, 15)
        self.assertEqual(aspect, "9:16")
        self.assertIn("tiết kiệm điện", clean)
        clean_vdh, dur_vdh, aspect_vdh = om_studio.parse_brief_options("vdh 18s dọc về 3 mẹo làm việc nhanh")
        self.assertEqual(dur_vdh, 18)
        self.assertEqual(aspect_vdh, "9:16")
        self.assertNotIn("vdh", clean_vdh.lower())
        self.assertIn("làm việc nhanh", clean_vdh)
        props, sections = om_studio.build_minimal_plan(clean, dur, aspect)
        self.assertEqual(len(sections), 4)
        self.assertEqual(len(props["steps"]), 3)

    def test_pro_storyboard_presets_and_brand_kit(self):
        self.assertEqual(om_studio.infer_style_preset("Tự động hóa Excel bằng Python và AI"), "tech_explainer")
        self.assertEqual(om_studio.infer_style_preset("Ưu đãi đăng ký khóa học mới"), "course_promo")
        self.assertEqual(om_studio.infer_style_preset("Báo cáo doanh thu và KPI quý 4"), "data_infographic")

        plan = om_studio.build_fallback_pro_storyboard("Tự động hóa quy trình làm việc", 24, "16:9", "tech_explainer")
        self.assertGreaterEqual(len(plan["scenes"]), 5)
        self.assertEqual(plan["scenes"][0]["kind"], "hero_cinematic")
        self.assertEqual(plan["scenes"][-1]["kind"], "cta_outro")

        with tempfile.TemporaryDirectory(prefix="om-bk-") as td:
            om_root = Path(td)
            saved = brand_kit.save_brand_kit(om_root, {"brandName": "Anh Lập Trình", "themeId": "editorial_vox"})
            self.assertEqual(saved["brandName"], "Anh Lập Trình")
            brand_kit.save_brand_asset(om_root, "logo1.png", b"\x89PNG\r\n\x1a\nfake", kind="logo")
            loaded = brand_kit.load_brand_kit(om_root)
            self.assertEqual(loaded["logoFile"], "brand_logo.png")
            pub_dir = om_root / "public"
            staged_name = brand_kit.stage_brand_logo_to_public(om_root, loaded, pub_dir)
            self.assertEqual(staged_name, "brand_logo.png")
            self.assertTrue((pub_dir / "brand_logo.png").is_file())

    def test_retake_deduplication_and_prompt_clip_extraction(self):
        segs = [
            {"text": "Hôm nay anh chia sẻ ba cách tự động", "enabled": True},
            {"text": "Hôm nay anh chia sẻ ba cách tự động hóa công việc cực nhanh", "enabled": True},
            {"text": "Bước đầu tiên là chuẩn hóa dữ liệu nguồn sạch sẽ", "enabled": True},
        ]
        cleaned = raw_video_editor._flag_retake_duplicates(segs)
        self.assertFalse(cleaned[0]["enabled"])
        self.assertTrue(cleaned[1]["enabled"])
        self.assertTrue(cleaned[2]["enabled"])

        with tempfile.TemporaryDirectory(prefix="om-clips-") as td:
            c1 = Path(td) / "quay 1.mp4"
            c2 = Path(td) / "demo.mov"
            c1.write_bytes(b"0000")
            c2.write_bytes(b"0000")
            prompt = f'/videodohoa Ghép video "{c1}" và "{c2}" dọc 9:16'
            extracted = om_studio.extract_clips_from_prompt(prompt)
            self.assertEqual(len(extracted), 2)

            img1 = Path(td) / "ban be 3 nguoi.jpg"
            img1.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 600)
            img_prompt = f'Tạo video nói về tình bạn giữa 3 người nhé. dùng ảnh này "{img1}"'
            extracted_imgs = om_studio.extract_images_from_prompt(img_prompt)
            self.assertEqual(len(extracted_imgs), 1)
            clean_t, _, _ = om_studio.parse_brief_options("tạo video nói về tình bạn giữ 3 người nhé. dùng ảnh này")
            self.assertIn("tình bạn", clean_t)
            self.assertNotIn("dùng ảnh này", clean_t.lower())

            ios_topic, _, _ = om_studio.parse_brief_options("dùng video đồ hoạ edit nói về cuộc sống thoải mái với video này e nja")
            self.assertEqual(ios_topic.lower(), "cuộc sống thoải mái")
            multi_topic, multi_dur, multi_asp = om_studio.parse_brief_options(
                "Chỉnh sửa 3 video clip đính kèm thành video dọc khoảng 20 giây, nội dung nói về cuộc sống lạc quan, yêu đời."
            )
            self.assertEqual(multi_dur, 20)
            self.assertEqual(multi_asp, "9:16")
            self.assertEqual(multi_topic.lower(), "cuộc sống lạc quan, yêu đời")

            plan_sample = om_studio.build_fallback_pro_storyboard(clean_t, 20, "16:9", "cinematic_broll")
            formatted_txt = om_studio.format_studio_plan_for_approval(clean_t, 20, "16:9", plan_sample, image_count=1)
            self.assertIn("Đã gắn 1 ảnh đính kèm", formatted_txt)

            import media_harvester
            pub = Path(td) / "pub_imgs"
            enriched = media_harvester.harvest_scene_visuals(
                plan_sample["scenes"],
                [4.0] * len(plan_sample["scenes"]),
                "16:9",
                pub,
                ai_cfg=None,
                env_vars={},
                user_images=[img1],
            )
            self.assertEqual(enriched[0].get("imageFile"), "user_photo_1.jpg")
            self.assertEqual(enriched[-1].get("imageFile"), "user_photo_1.jpg")

    @unittest.skipIf(audio_studio.np is None, "numpy is required for raw audio synthesis")
    def test_bgm_and_sfx_audio_synthesis(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory(prefix="om-audio-") as td:
            out_dir = Path(td)
            bgm = audio_studio.compose_studio_bgm(out_dir / "bgm.wav", duration_sec=4.0, mood="tech_pulse")
            self.assertIsNotNone(bgm)
            self.assertTrue(bgm.is_file())
            self.assertGreater(bgm.stat().st_size, 50_000)

            sfx = audio_studio.render_sfx_track(
                out_dir / "sfx.wav",
                duration_sec=4.0,
                events=[
                    {"timeSec": 0.15, "kind": "riser_hit", "volume": 0.9},
                    {"timeSec": 1.2, "kind": "whoosh", "volume": 0.9},
                    {"timeSec": 2.0, "kind": "pop", "volume": 0.8},
                ],
            )
            self.assertIsNotNone(sfx)
            self.assertTrue(sfx.is_file())

    def test_zip_staging_preserves_env_and_studio_config_and_registers_plugin(self):
        with tempfile.TemporaryDirectory(prefix="om-test-") as td:
            tmp = Path(td)
            fake_zip = tmp / "OpenMontage-mock.zip"
            deep_rel = (
                "OpenMontage-ba0f204eabf9e9e7ecbc7ad2f14a0c4988e39745/"
                ".agents/skills/music-to-video/references/templates/"
                "held-text-strobe-burst/assets/texture-mask-text/masks/sample.txt"
            )
            with zipfile.ZipFile(fake_zip, "w") as zf:
                zf.writestr("OpenMontage-ba0f204eabf9e9e7ecbc7ad2f14a0c4988e39745/render_demo.py", "print('ok')\n")
                zf.writestr("OpenMontage-ba0f204eabf9e9e7ecbc7ad2f14a0c4988e39745/.env", "SHOULD_NOT_OVERWRITE=1\n")
                zf.writestr(deep_rel, "deep-ok\n")

            local_appdata = tmp / "LocalAppData"
            oc_home = tmp / "openclaw"
            (oc_home / "workspace").mkdir(parents=True)
            (oc_home / "openclaw.json").write_text(
                json.dumps({"channels": {"telegram": {"defaultAccount": "emtroly"}}}),
                encoding="utf-8",
            )

            target = local_appdata / "EmTroLy" / "Apps" / "openmontage-video"
            target.mkdir(parents=True)
            (target / ".env").write_text("OPENAI_API_KEY=keep-user-secret\n", encoding="utf-8")
            (target / ".studio_config").mkdir(parents=True)
            (target / ".studio_config/brand_kit.json").write_text('{"brandName":"Anh Lap Trinh"}\n', encoding="utf-8")

            old_env = os.environ.copy()
            try:
                os.environ["LOCALAPPDATA"] = str(local_appdata)
                os.environ["OPENMONTAGE_SOURCE_DIR"] = str(fake_zip)
                os.environ["OPENMONTAGE_SKIP_DEPENDENCIES"] = "1"
                os.environ["OPENCLAW_CONFIG_PATH"] = str(oc_home / "openclaw.json")
                sys.argv = ["install_openmontage_video.py", "--no-open", "--reinstall"]
                rc = om_installer.main()
                self.assertEqual(rc, 0)
            finally:
                os.environ.clear()
                os.environ.update(old_env)

            self.assertTrue((target / "render_demo.py").is_file())
            self.assertTrue((target / "studio/telegram_studio_render.py").is_file())
            self.assertTrue((target / "studio/studio_server.py").is_file())
            self.assertTrue((target / "studio/ui/studio_pro.html").is_file())
            self.assertTrue((target / "openclaw-plugin/index.mjs").is_file())
            self.assertEqual((target / ".env").read_text(encoding="utf-8"), "OPENAI_API_KEY=keep-user-secret\n")
            self.assertIn("Anh Lap Trinh", (target / ".studio_config/brand_kit.json").read_text(encoding="utf-8"))
            self.assertTrue((oc_home / "workspace/skills/openmontage-video/SKILL.md").is_file())

            oc_cfg = json.loads((oc_home / "openclaw.json").read_text(encoding="utf-8"))
            self.assertTrue(oc_cfg["plugins"]["entries"]["openmontage-video"]["enabled"])
            self.assertNotIn("allowPromptInjection", oc_cfg["plugins"]["entries"]["openmontage-video"].get("hooks", {}))
            self.assertFalse(oc_cfg["plugins"]["entries"]["openmontage-video"]["hooks"]["allowPromptModification"])
            self.assertEqual(oc_cfg["plugins"]["entries"]["openmontage-video"]["config"]["accountId"], "emtroly")
            self.assertTrue((target / "openclaw-plugin/ai-context-router.mjs").is_file())

    def test_ai_context_router_unified_session_and_llm_intents(self):
        import subprocess

        om_router = ROOT / "modules/openmontage-video/openclaw-plugin/ai-context-router.mjs"
        mc_router = ROOT / "modules/mc-video/overlays/openclaw-video/ai-context-router.mjs"
        self.assertTrue(om_router.is_file())
        self.assertTrue(mc_router.is_file())
        self.assertEqual(om_router.read_bytes(), mc_router.read_bytes(), "Shared AI Context Router must stay identical across plugins")

        node_bin = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
        if not node_bin:
            self.skipTest("node not installed")

        with tempfile.TemporaryDirectory(prefix="om-ai-router-") as td:
            state_dir = Path(td)
            (state_dir / "member-provider.secret").write_text("sk-fake-test-secret", encoding="utf-8")
            (state_dir / "openclaw.json").write_text(
                json.dumps(
                    {
                        "models": {
                            "providers": {
                                "customer": {
                                    "baseUrl": "https://mock.ai.local/v1",
                                    "apiKey": "${MEMBER_SECRET}",
                                    "models": [{"id": "gpt-6.2-astra"}],
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            router_url = om_router.resolve().as_uri()
            js_test = f"""
import assert from "node:assert/strict";
import path from "node:path";
import {{
  classifyContextualIntent,
  getInstantTurnMedia,
  hasMediaDownloadFailure,
  noteInstantTurnMedia,
  readUnifiedSession,
  recordInboundTurn,
  resolveMediaPath,
  shouldConsultAiRouter,
  stripReplyAndMediaTags,
  updateUnifiedSession,
}} from {json.dumps(router_url)};

const stateRoot = {json.dumps(str(state_dir))};
assert.equal(stripReplyAndMediaTags("[Replying to bot]\\n> 📝 KỊCH BẢN...\\nA DUYỆT NHÉ"), "A DUYỆT NHÉ");
assert.equal(
  stripReplyAndMediaTags("[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m Sun 2026-12-06 12:04:44 GMT+7] Nguyễn Nhuần (@altnhuan113): <media:video>"),
  ""
);
assert.equal(
  stripReplyAndMediaTags("[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): Tạo video 9:16 dọc"),
  "Tạo video 9:16 dọc"
);
assert.equal(hasMediaDownloadFailure("[media unavailable: download failed]"), true);
assert.equal(hasMediaDownloadFailure("[media unavailable: file exceeds 20 MB limit]"), true);
assert.equal(hasMediaDownloadFailure("[media unavailable: 2 of 3 attachments could not be downloaded]"), true);
assert.equal(
  resolveMediaPath(stateRoot, "media://inbound/sample-clip.mp4"),
  path.join(stateRoot, "media", "inbound", "sample-clip.mp4")
);
noteInstantTurnMedia(stateRoot, "emtroly", "1001", "msg-99", {{ clips: ["media://inbound/sample-clip.mp4"] }});
assert.equal(
  getInstantTurnMedia("emtroly", "1001", "msg-99").clips[0],
  path.join(stateRoot, "media", "inbound", "sample-clip.mp4")
);

// 1. Multi-plugin inbound media deduplication
await recordInboundTurn(stateRoot, "emtroly", "1001", {{ text: "tạo video tình bạn 3 người", images: ["a.jpg"] }});
await recordInboundTurn(stateRoot, "emtroly", "1001", {{ text: "tạo video tình bạn 3 người", images: ["a.jpg"] }});
await recordInboundTurn(stateRoot, "emtroly", "1001", {{ text: "dùng ảnh này" }});
let sess = await readUnifiedSession(stateRoot, "emtroly", "1001");
assert.equal(sess.images.length, 1);
assert.equal(sess.recentMessages.length, 2);

// 2. Idle unrelated message does NOT invoke AI router (0ms overhead)
const idleSess = await readUnifiedSession(stateRoot, "emtroly", "2002");
assert.equal(shouldConsultAiRouter("Hôm nay giá vàng bao nhiêu em?", idleSess), false);

// 3. Active awaiting_approval + natural slang + compound edit_and_approve + cross-plugin single-call cache
sess = await updateUnifiedSession(stateRoot, "emtroly", "1001", {{
  activeApp: "mc-video",
  stage: "awaiting_approval",
  storyboardId: "abcdef0123456789abcdef0123456789",
  topic: "tình bạn giữa 3 người",
  draftSummary: "Câu 1: Tình bạn... Câu 2: Lắng nghe...",
}});

let apiCalls = 0;
globalThis.__EMTROLY_AI_FETCH = async (_url, init) => {{
  apiCalls += 1;
  const body = JSON.parse(init.body);
  const usr = body.messages[1].content;
  let replyObj;
  if (usr.includes("A DUYỆT NHÉ")) {{
    replyObj = {{ intent: "approve", target_app: "mc-video" }};
  }} else if (usr.includes("rút gọn câu 2 rồi làm luôn")) {{
    replyObj = {{ intent: "edit_and_approve", target_app: "mc-video", edit_instructions: "Rút gọn câu 2 ngắn hơn" }};
  }} else if (usr.includes("chuyển qua làm Video Đồ Họa")) {{
    replyObj = {{ intent: "switch_app", target_app: "openmontage-video", merged_topic: "tình bạn giữa 3 người" }};
  }} else {{
    replyObj = {{ intent: "general_chat", target_app: "other" }};
  }}
  return {{
    ok: true,
    async json() {{
      return {{ choices: [{{ message: {{ content: JSON.stringify(replyObj) }} }}] }};
    }},
  }};
}};

const d1 = await classifyContextualIntent({{
  stateRoot,
  accountId: "emtroly",
  sender: "1001",
  userMessage: "> 📝 KỊCH BẢN\\nA DUYỆT NHÉ",
  unifiedSession: sess,
}});
// Second call simulating the 2nd plugin inspecting the exact same message in before_dispatch!
const d1Cached = await classifyContextualIntent({{
  stateRoot,
  accountId: "emtroly",
  sender: "1001",
  userMessage: "> 📝 KỊCH BẢN\\nA DUYỆT NHÉ",
  unifiedSession: sess,
}});
assert.equal(d1.intent, "approve");
assert.equal(d1Cached.intent, "approve");
assert.equal(apiCalls, 1, "Both plugins must share 1 single AI call per message");

const d2 = await classifyContextualIntent({{
  stateRoot,
  accountId: "emtroly",
  sender: "1001",
  userMessage: "Câu 2 hơi dài, rút gọn câu 2 rồi làm luôn cho anh nhé",
  unifiedSession: sess,
}});
assert.equal(d2.intent, "edit_and_approve");
assert.equal(d2.edit_instructions, "Rút gọn câu 2 ngắn hơn");

const d3 = await classifyContextualIntent({{
  stateRoot,
  accountId: "emtroly",
  sender: "1001",
  userMessage: "Thôi đừng làm MC nữa, chuyển qua làm Video Đồ Họa đi em",
  unifiedSession: sess,
}});
assert.equal(d3.intent, "switch_app");
assert.equal(d3.target_app, "openmontage-video");
console.log("AI_ROUTER_SUITE_OK");
"""
            res = subprocess.run(
                [node_bin, "--input-type=module", "-e", js_test],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("AI_ROUTER_SUITE_OK", res.stdout)

    def test_cross_machine_offline_fonts_portable_ffmpeg_ai_visual_fallback_and_mc_video_autonomy(self):
        from unittest import mock
        import media_harvester

        # 1. Bundled offline Vietnamese fonts in OpenMontage Studio (no @remotion/google-fonts runtime dependency)
        self.assertTrue((STUDIO_DIR / "fonts/BeVietnamPro-Regular.ttf").is_file())
        self.assertTrue((STUDIO_DIR / "fonts/BeVietnamPro-Bold.ttf").is_file())
        shared_tsx = (STUDIO_DIR / "atelier/StudioShared.tsx").read_text(encoding="utf-8")
        minimal_tsx = (STUDIO_DIR / "atelier/MinimalStudioReel.tsx").read_text(encoding="utf-8")
        self.assertNotIn("@remotion/google-fonts", shared_tsx)
        self.assertNotIn("@remotion/google-fonts", minimal_tsx)
        self.assertIn("_fonts/BeVietnamPro-Regular.ttf", shared_tsx)
        self.assertIn("_fonts/BeVietnamPro-Bold.ttf", shared_tsx)

        # 2. Portable FFmpeg resolution when system PATH lacks ffmpeg on a fresh Windows PC
        with tempfile.TemporaryDirectory(prefix="om-port-ff-") as td:
            tmp_p = Path(td)
            ff_dir = tmp_p / "MemberInstaller/dependencies/ffmpeg-9.1/bin"
            ff_dir.mkdir(parents=True)
            fake_ff = ff_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            fake_ff.write_bytes(b"")
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(tmp_p), "PATH": ""}, clear=False):
                audio_studio.ensure_studio_toolchain_path()
                if os.name == "nt":
                    self.assertIn(str(ff_dir).lower(), os.environ["PATH"].lower())

            # 3. AI visual fallback synthesizes prompts from brollQuery when Pexels/Pixabay keys are absent
            captured_prompts: list[str] = []

            def fake_gen_img(prompt_en, fallback_query, aspect, out_jpg, ai_cfg, env_vars, used_ids):
                captured_prompts.append(prompt_en)
                out_jpg.parent.mkdir(parents=True, exist_ok=True)
                out_jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 3000)
                return True

            scenes_no_img_prompt = [
                {"kind": "hero_cinematic", "headline": "Tự động hóa AI", "brollQuery": "vietnamese team collaborating office"},
                {"kind": "broll_quote_focus", "headline": "Tiết kiệm 3 giờ", "brollQuery": "modern laptop analytics dashboard"},
            ]
            with mock.patch.object(media_harvester, "generate_scene_image", side_effect=fake_gen_img):
                enriched = media_harvester.harvest_scene_visuals(
                    scenes_no_img_prompt,
                    [4.0, 4.0],
                    "9:16",
                    tmp_p / "pub_ai_fallback",
                    ai_cfg={"api_key": "sk-test", "base_url": "https://codex.anhlaptrinh.vn/v1", "image_model": "cx/gpt-image-2"},
                    env_vars={},
                    user_images=[],
                )
            self.assertEqual(len(captured_prompts), 2)
            self.assertEqual(enriched[0].get("imageFile"), "visual_1.jpg")
            self.assertEqual(enriched[1].get("imageFile"), "visual_2.jpg")

        # 4. MC Video overlay includes portable generate_voice.py and Ditto-free Presenter fallback
        mc_overlay = ROOT / "modules/mc-video/overlays/raw-editor"
        self.assertTrue((mc_overlay / "generate_voice.py").is_file())
        gen_vid_txt = (mc_overlay / "generate_video.py").read_text(encoding="utf-8")
        self.assertIn("def has_ditto_runtime(", gen_vid_txt)
        self.assertIn("def _render_cinematic_presenter_fallback(", gen_vid_txt)
        self.assertNotIn('raise ValueError("Máy chưa cài bộ tạo người dẫn Ditto', gen_vid_txt)

    def test_font_loading_lifecycle_and_error_summarizer_guards(self):
        # 1. Regression guard: StudioShared.tsx must NEVER call delayRender() at top-level module scope
        # (top-level delayRender collides with @remotion/bundler CJS initialization and leaves a 28s timeout bomb).
        shared_tsx = (STUDIO_DIR / "atelier/StudioShared.tsx").read_text(encoding="utf-8")
        before_hook = shared_tsx.split("export function useStudioFonts", 1)[0]
        self.assertNotIn("delayRender(", before_hook)
        self.assertIn("useDelayRender", shared_tsx)
        self.assertIn("export function useStudioFonts()", shared_tsx)

        for comp_name in ("StudioProReel.tsx", "StudioFootageReel.tsx", "MinimalStudioReel.tsx"):
            comp_src = (STUDIO_DIR / "atelier" / comp_name).read_text(encoding="utf-8")
            self.assertIn("useStudioFonts()", comp_src, f"{comp_name} must invoke useStudioFonts() inside React")

        # 2. Error summarizer extracts actual Remotion failure detail and scrubs Windows backslashes (`\n` in `\nodejs\npx.CMD`)
        sample_exc = RuntimeError(
            "Kết xuất Video Đồ Họa Studio thất bại: Atelier (bespoke) Remotion render failed: "
            "Command '['C:\\\\Program Files\\\\nodejs\\\\npx.CMD', 'remotion', 'render', "
            "'C:\\\\Users\\\\AnhLapTrinh\\\\AppData\\\\Local\\\\EmTroLy\\\\Apps\\\\openmontage-video\\\\remotion-composer\\\\projects\\\\om-1\\\\index.tsx']' "
            "returned non-zero exit status 1.\n"
            "Bundling 100%\n"
            "Rendered 120/625, time remaining: 22s\n"
            "Error: A delayRender() \"Loading bundled Vietnamese BeVietnamPro fonts\" was called but not cleared after 28000ms."
        )
        summary = om_studio.summarize_studio_error(sample_exc, max_len=240)
        self.assertNotIn("npx.CMD", summary)
        self.assertNotIn("\\n", summary)
        self.assertNotIn("\\", summary)
        self.assertIn("delayRender()", summary)
        self.assertLessEqual(len(summary), 240)

    def test_media_uri_resolution_and_pro_broll_clip_harvesting(self):
        import subprocess
        import media_harvester

        with tempfile.TemporaryDirectory(prefix="om-media-uri-") as td:
            oc_root = Path(td) / "openclaw"
            inbound = oc_root / "media" / "inbound"
            inbound.mkdir(parents=True)
            clip_file = inbound / "cafe-morning.mp4"
            img_file = inbound / "photo-1.jpg"
            img_file.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 1024)

            if shutil.which("ffmpeg"):
                subprocess.run(
                    [
                        audio_studio.find_media_bin("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=#2b1d14:s=360x640:r=30:d=4",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(clip_file),
                    ],
                    check=True,
                    timeout=30,
                    stdin=subprocess.DEVNULL,
                )
            else:
                clip_file.write_bytes(b"0000")

            resolved_clip = om_studio.resolve_local_media_path("media://inbound/cafe-morning.mp4", oc_root=oc_root)
            resolved_img = om_studio.resolve_local_media_path("media://inbound/photo-1.jpg", oc_root=oc_root)
            self.assertEqual(resolved_clip, clip_file.resolve())
            self.assertEqual(resolved_img, img_file.resolve())

            extracted_from_uri = om_studio.extract_clips_from_prompt(
                "Tạo video đồ họa từ media://inbound/cafe-morning.mp4", oc_root=oc_root
            )
            self.assertEqual(extracted_from_uri, [clip_file.resolve()])

            if shutil.which("ffmpeg"):
                # Portrait clip without explicit aspect keyword should auto-select 9:16
                inferred_aspect = om_studio.infer_aspect_from_clips("Kể về một buổi sáng đi cà phê", "16:9", [clip_file])
                self.assertEqual(inferred_aspect, "9:16")

                mode, _ = om_studio.classify_clip_production_mode(
                    "Dùng phong cách video đồ họa kể về một buổi sáng đi cà phê",
                    [clip_file],
                    Path(td) / "stt_work",
                )
                self.assertEqual(mode, "pro_broll")
                for pro_cue in (
                    "tạo video nói về anh lập trình em nhé",
                    "Tạo video dọc 20s giới thiệu Anh Lập Trình, giọng Piper Quang Huy, B-Roll",
                    "Lời thoại: Anh Lập Trình là đơn vị chuyên xây dựng trợ lý AI",
                ):
                    self.assertIsNotNone(om_studio._PRO_VOICEOVER_CUE_RE.search(pro_cue), pro_cue)
                self.assertIsNone(
                    om_studio._RAW_MONTAGE_CUE_RE.search("Ưu tiên lồng ghép video người dùng gửi làm B-Roll nền"),
                    "'lồng ghép video' must NEVER trigger raw footage montage!",
                )
                self.assertIsNotNone(om_studio._RAW_MONTAGE_CUE_RE.search("Ghép nhiều video tự quay này lại và cắt khoảng lặng"))

                plan = om_studio.build_fallback_pro_storyboard("Buổi sáng đi cà phê", 16, "9:16", "cinematic_broll")
                draft_text = om_studio.format_studio_plan_for_approval(
                    "Buổi sáng đi cà phê", 16, "9:16", plan, image_count=0, clip_count=1
                )
                self.assertIn("Đã gắn 1 video đính kèm", draft_text)

                pub = Path(td) / "pub_broll"
                enriched = media_harvester.harvest_scene_visuals(
                    plan["scenes"],
                    [3.5] * len(plan["scenes"]),
                    "9:16",
                    pub,
                    ai_cfg=None,
                    env_vars={},
                    user_images=[],
                    user_clips=[clip_file],
                )
                self.assertEqual(enriched[0].get("videoFile"), "user_broll_1.mp4")
                self.assertTrue((pub / "user_broll_1.mp4").is_file())
                self.assertEqual(enriched[-1].get("videoFile"), f"user_broll_{len(plan['scenes'])}.mp4")

    def test_end_to_end_telegram_plugin_video_simulation_all_9_scenarios(self):
        """Full E2E simulation driving the real OpenClaw plugin (`index.mjs`) + Python runner across all 9 Telegram video scenarios."""
        import subprocess

        node_bin = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
        if not node_bin or not shutil.which("ffmpeg"):
            self.skipTest("node and ffmpeg are required for full E2E plugin simulation")

        plugin_entry = (ROOT / "modules/openmontage-video/openclaw-plugin/index.mjs").resolve()
        self.assertTrue(plugin_entry.is_file())

        with tempfile.TemporaryDirectory(prefix="om-e2e-sim-", ignore_cleanup_errors=True) as td:
            sim_root = Path(td).resolve()
            state_dir = sim_root / "openclaw"
            inbound_dir = state_dir / "media" / "inbound"
            inbound_dir.mkdir(parents=True)

            # Isolated OpenMontage app dir with repo `STUDIO_DIR` and lightweight `.venv` linked via `.pth` (zero junctions)
            fake_om_dir = sim_root / "om-app"
            shutil.copytree(STUDIO_DIR, fake_om_dir / "studio")
            (fake_om_dir / ".env").write_text(
                "OPENAI_API_KEY=sk-sim-local\nOPENAI_BASE_URL=http://127.0.0.1:1\n",
                encoding="utf-8",
            )
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(fake_om_dir / ".venv")], check=True, timeout=60)
            real_installed_om = om_installer.app_root()
            for sp_cand in (
                real_installed_om / ".venv/Lib/site-packages",
                *sorted((real_installed_om / ".venv/lib").glob("python*/site-packages")),
            ):
                if sp_cand.is_dir():
                    target_sp = fake_om_dir / ".venv" / ("Lib/site-packages" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
                    target_sp.mkdir(parents=True, exist_ok=True)
                    (target_sp / "shared_om.pth").write_text(str(sp_cand.resolve()) + "\n", encoding="utf-8")
                    break

            # Synthesize 3 distinct real vertical 720x1280 test videos in media/inbound
            ffmpeg_bin = audio_studio.find_media_bin("ffmpeg")
            clip_old = inbound_dir / "IMG_4060---11111111-2222-3333-4444-555555555555.mp4"
            clip_new_mov = inbound_dir / "IMG_4062---aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.mov"
            clip_disk_fallback = inbound_dir / "IMG_4099---99999999-8888-7777-6666-555555555555.mp4"

            for color_hex, out_vid in (
                ("#3b2314", clip_old),
                ("#123524", clip_new_mov),
                ("#1b2a4a", clip_disk_fallback),
            ):
                subprocess.run(
                    [
                        ffmpeg_bin, "-nostdin", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", f"color=c={color_hex}:s=720x1280:r=30:d=5",
                        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                        "-shortest",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac",
                        str(out_vid),
                    ],
                    check=True,
                    timeout=30,
                    stdin=subprocess.DEVNULL,
                )

            (state_dir / "member-provider.secret").write_text("sk-sim-secret", encoding="utf-8")
            oc_cfg = {
                "commands": {"ownerAllowFrom": ["6980864856"]},
                "channels": {
                    "telegram": {
                        "enabled": True,
                        "defaultAccount": "emtroly",
                        "dmPolicy": "allowlist",
                        "allowFrom": ["6980864856"],
                        "accounts": {
                            "emtroly": {
                                "enabled": True,
                                "dmPolicy": "allowlist",
                                "allowFrom": ["6980864856"],
                            }
                        },
                    }
                },
                "plugins": {
                    "enabled": True,
                    "entries": {
                        "openmontage-video": {
                            "enabled": True,
                            "config": {"accountId": "emtroly", "openmontageDir": str(fake_om_dir)},
                        }
                    },
                },
                "models": {
                    "providers": {
                        "customer": {
                            "baseUrl": "http://127.0.0.1:1/v1",
                            "apiKey": "${MEMBER_SECRET}",
                            "models": [{"id": "gpt-6.2-astra"}],
                        }
                    }
                },
            }
            (state_dir / "openclaw.json").write_text(json.dumps(oc_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            sim_js = f"""
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import plugin from {json.dumps(plugin_entry.as_uri())};

const stateRoot = {json.dumps(str(state_dir))};
const omDir = {json.dumps(str(fake_om_dir))};
const clipOldName = {json.dumps(clip_old.name)};
const clipOldPath = {json.dumps(str(clip_old.resolve()))};
const clipNewMovName = {json.dumps(clip_new_mov.name)};
const clipNewMovPath = {json.dumps(str(clip_new_mov.resolve()))};
const clipFallbackPath = {json.dumps(str(clip_disk_fallback.resolve()))};
const ocCfg = JSON.parse(await fs.readFile(path.join(stateRoot, "openclaw.json"), "utf8"));

// Mock AI Context Router LLM endpoint deterministically
globalThis.__EMTROLY_AI_FETCH = async (_url, init) => {{
  const body = JSON.parse(init.body);
  const usr = body.messages[1].content;
  let out = {{ intent: "general_chat", target_app: "other" }};
  if (usr.includes("cuộc sống thoải mái")) {{
    out = {{
      intent: "create_new",
      target_app: "openmontage-video",
      merged_topic: "dùng video đồ hoạ edit nói về cuộc sống thoải mái với video này e nja",
    }};
  }} else if (usr.includes("buổi sáng cà phê")) {{
    out = {{
      intent: "create_new",
      target_app: "openmontage-video",
      merged_topic: "Tạo video đồ họa 15s về buổi sáng cà phê",
    }};
  }} else if (usr.includes("A duyệt nhé")) {{
    out = {{ intent: "approve", target_app: "openmontage-video" }};
  }}
  return {{
    ok: true,
    async json() {{
      return {{ choices: [{{ message: {{ content: JSON.stringify(out) }} }}] }};
    }},
  }};
}};

const hooks = new Map();
const commands = new Map();
let scheduledJob = null;
let outboundSends = 0;

const mockApi = {{
  pluginConfig: {{ accountId: "emtroly", openmontageDir: omDir }},
  logger: {{ warn() {{}}, error(m) {{ console.error("PLUGIN_ERR:", m); }} }},
  runtime: {{
    state: {{ resolveStateDir: () => stateRoot }},
    config: {{ current: () => ocCfg }},
    channel: {{
      media: {{
        async saveMediaBuffer(buf, _mime, _dir, _limit, name) {{
          const p = path.join(stateRoot, "media", "outbound", name);
          await fs.mkdir(path.dirname(p), {{ recursive: true }});
          await fs.writeFile(p, buf);
          return {{ path: p }};
        }},
      }},
      outbound: {{
        async loadAdapter() {{
          return {{
            async sendMedia() {{ outboundSends += 1; return {{ messageId: "sim-out-1" }}; }},
            async sendText() {{ outboundSends += 1; return {{ messageId: "sim-out-2" }}; }},
          }};
        }},
      }},
    }},
  }},
  on(eventName, fn) {{ hooks.set(eventName, fn); }},
  registerCommand(cmd) {{ commands.set(cmd.name, cmd); }},
  registerService(svc) {{
    svc.start({{
      scheduler: {{
        signal: new AbortController().signal,
        schedule(spec) {{ scheduledJob = spec; }},
      }},
    }});
  }},
}};

plugin.register(mockApi);
const onMessageReceived = hooks.get("message_received");
const onBeforeDispatch = hooks.get("before_dispatch");
assert.ok(onMessageReceived && onBeforeDispatch && scheduledJob);

const baseCtx = (msgId) => ({{
  channelId: "telegram",
  accountId: "emtroly",
  conversationId: "6980864856",
  sessionKey: "agent:main:main",
  senderId: "6980864856",
  messageId: String(msgId),
}});

// SCENARIO 1: Captionless video with `media://inbound/...` URI + mismatched full vs numeric messageId + `[Video attachment not analyzed...]`
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "telegram:emtroly:6980864856:101",
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): <media:video>",
    media: [{{ path: `media://inbound/${{clipOldName}}`, kind: "video", contentType: "video/mp4" }}],
  }},
  baseCtx("telegram:emtroly:6980864856:101")
);
const r1 = await onBeforeDispatch(
  {{
    messageId: "101",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): <media:video>\\n[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("101")
);
assert.equal(r1?.handled, true, "Scenario 1 must intercept captionless video");
assert.match(r1.text, /IMG_4060\\.mp4/);

// SCENARIO 2: Follow-up iOS Vietnamese text prompt ("đồ hoạ", "edit", "với video này e nja") -> real Python `--plan-only`
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "102",
    content: "dùng video đồ hoạ edit nói về cuộc sống thoải mái với video này e nja",
    media: [],
  }},
  baseCtx("102")
);
const r2 = await onBeforeDispatch(
  {{
    messageId: "102",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): dùng video đồ hoạ edit nói về cuộc sống thoải mái với video này e nja",
  }},
  baseCtx("102")
);
assert.equal(r2?.handled, true, "Scenario 2 must generate storyboard draft");
assert.match(r2.text, /9:16 \\(1080×1920\\)/);
assert.match(r2.text, /Đã gắn 1 video đính kèm/);
assert.match(r2.text, /Chủ đề: cuộc sống thoải mái/i);

// SCENARIO 3: User uploads brand new `.mov` (`IMG_4062.mov`) WITH verification question ("ý là video này e nhận dc ko  ?")
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "telegram:emtroly:6980864856:103",
    content: "ý là video này e nhận dc ko  ?",
    media: [{{ path: `media://inbound/${{clipNewMovName}}`, kind: "document", contentType: "video/quicktime" }}],
  }},
  baseCtx("telegram:emtroly:6980864856:103")
);
const r3 = await onBeforeDispatch(
  {{
    messageId: "103",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): ý là video này e nhận dc ko  ?\\n\\n[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("103")
);
assert.equal(r3?.handled, true, "Scenario 3 must intercept .mov + question without hitting broken embedded agent");
assert.match(r3.text, /IMG_4062\\.mov/);

// SCENARIO 4: Follow-up receipt question WITHOUT media ("video này e ko nhận dc hả") -> must report newest clip IMG_4062.mov
const r4 = await onBeforeDispatch(
  {{
    messageId: "104",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): video này e ko nhận dc hả",
  }},
  baseCtx("104")
);
assert.equal(r4?.handled, true, "Scenario 4 must answer receipt question directly");
assert.match(r4.text, /IMG_4062\\.mov/);

// SCENARIO 5: Layer-2 filesystem fallback when `message_received` NEVER fired at all!
const now = new Date();
await fs.utimes(clipFallbackPath, now, now);
const r5 = await onBeforeDispatch(
  {{
    messageId: "9999",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): <media:video>",
    body: "[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("9999")
);
assert.equal(r5?.handled, true, "Scenario 5 must recover IMG_4099.mp4 directly from media/inbound even if message_received never fired");
assert.match(r5.text, /IMG_4099\\.mp4/);

// SCENARIO 6: Telegram cloud download timeout `[media unavailable: download failed]` WITH caption -> clears old clips & saves topic!
const r6 = await onBeforeDispatch(
  {{
    messageId: "106",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +2m] Nguyễn Nhuần (@altnhuan113): Làm video đồ họa du lịch Đà Lạt\\n[media unavailable: download failed]",
  }},
  baseCtx("106")
);
assert.equal(r6?.handled, true, "Scenario 6 must intercept media download timeout");
assert.match(r6.text, /du lịch Đà Lạt/);
const unifiedAfterTimeout = JSON.parse(await fs.readFile(path.join(stateRoot, "unified-app-context.json"), "utf8"));
assert.equal(unifiedAfterTimeout.sessions["emtroly:6980864856"].clips.length, 0, "Stale clips must be cleared on download failure");

// SCENARIO 7: Single-message video (`IMG_4062.mov`) + caption ("Tạo video đồ họa 15s về buổi sáng cà phê") sent together!
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "107",
    content: "Tạo video đồ họa 15s về buổi sáng cà phê",
    media: [{{ path: `media://inbound/${{clipNewMovName}}`, kind: "video", contentType: "video/quicktime" }}],
  }},
  baseCtx("107")
);
const r7 = await onBeforeDispatch(
  {{
    messageId: "107",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Telegram Nguyễn Nhuần (@altnhuan113) id:6980864856 +1m] Nguyễn Nhuần (@altnhuan113): Tạo video đồ họa 15s về buổi sáng cà phê\\n[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("107")
);
assert.equal(r7?.handled, true, "Scenario 7 must build draft from single-message video + caption");
assert.match(r7.text, /Đã gắn 1 video đính kèm/);
assert.match(r7.text, /9:16 \\(1080×1920\\)/);

// Verify awaiting file stores exact resolved IMG_4062.mov path!
const omStateDir = path.join(stateRoot, "openmontage-video");
const omFiles = await fs.readdir(omStateDir);
const awaitingName = omFiles.find((f) => f.endsWith(".awaiting.json"));
assert.ok(awaitingName, "Awaiting draft file must exist before approval");
const awaitingData = JSON.parse(await fs.readFile(path.join(omStateDir, awaitingName), "utf8"));
assert.deepEqual(awaitingData.clips, [clipNewMovPath], "Awaiting draft MUST point to exact IMG_4062.mov path");

// SCENARIO 9: Duplicate-delivery lock check on delivery service scheduler
const hashPrefix = awaitingName.split(".")[0];
const fakeJobId = "om-simdup01";
const pendFile = path.join(omStateDir, `${{hashPrefix}}.${{fakeJobId}}.pending`);
const stFile = path.join(omStateDir, `${{fakeJobId}}.status.json`);
await fs.writeFile(pendFile, "");
await fs.writeFile(stFile, JSON.stringify({{ job_id: fakeJobId, state: "done", direct_delivery: "sending", mp4_path: clipOldPath }}));
await scheduledJob.run();
assert.equal(outboundSends, 0, "Scheduler must NOT duplicate-send while Python direct_delivery is sending");
await fs.writeFile(stFile, JSON.stringify({{ job_id: fakeJobId, state: "done", direct_delivery: "sent", mp4_path: clipOldPath }}));
await scheduledJob.run();
assert.equal(outboundSends, 0, "Scheduler must NOT duplicate-send after Python direct_delivery already sent");
const remainingFiles = await fs.readdir(omStateDir);
assert.equal(remainingFiles.includes(`${{hashPrefix}}.${{fakeJobId}}.pending`), false, "Pending marker must be cleaned up once direct_delivery=sent");

// SCENARIO 10: Explicit user `resend_video` MUST still deliver MP4 even when `direct_delivery === "sent"`!
const latestMarker = path.join(omStateDir, `${{hashPrefix}}.latest`);
await fs.writeFile(latestMarker, fakeJobId);
await fs.writeFile(
  path.join(stateRoot, "unified-app-context.json"),
  JSON.stringify({{
    version: 1,
    sessions: {{
      "emtroly:6980864856": {{
        activeApp: "openmontage-video",
        stage: "done",
        jobId: fakeJobId,
        topic: "Tạo video đồ họa 15s về buổi sáng cà phê",
        updatedAt: Date.now(),
      }},
    }},
  }})
);
process.env.EMTROLY_AI_ROUTER_MOCK_JSON = JSON.stringify({{ intent: "resend_video", target_app: "openmontage-video" }});
const r10 = await onBeforeDispatch(
  {{
    messageId: "110",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "Gửi lại video giúp anh nhé",
  }},
  baseCtx("110")
);
delete process.env.EMTROLY_AI_ROUTER_MOCK_JSON;
assert.equal(r10?.handled, true, "Scenario 10 must handle resend_video");
assert.equal(outboundSends, 1, "Scenario 10 must force-resend MP4 via sendMedia even when direct_delivery=sent");

// SCENARIO 11: User uploaded a real video clip and says generic "tạo video nói về anh lập trình em nhé" (without typing "đồ họa")
// MUST route to openmontage-video (NOT video-factory-ai) so the user's attached video is used!
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "111",
    content: "<media:video>",
    media: [{{ path: `media://inbound/${{clipNewMovName}}`, kind: "video", contentType: "video/quicktime" }}],
  }},
  baseCtx("111")
);
await onBeforeDispatch(
  {{
    messageId: "111",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "<media:video>\\n[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("111")
);
const r11 = await onBeforeDispatch(
  {{
    messageId: "112",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "tạo video nói về anh lập trình em nhé",
  }},
  baseCtx("112")
);
assert.equal(r11?.handled, true, "Scenario 11 must intercept generic video creation when user clip is staged");
assert.match(r11.text, /Đã gắn 1 video đính kèm/);

// SCENARIO 12: Plain-text shortcuts without '/' (vdh, lenhtat, videongan, mcvideo, dangbai)
const r12Guide = await onBeforeDispatch(
  {{
    messageId: "113",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "lenhtat",
  }},
  baseCtx("113")
);
assert.equal(r12Guide?.handled, true);
assert.match(r12Guide.text, /mcvideo[\\s\\S]*videodohoa[\\s\\S]*videongan/);

const r12Vdh = await onBeforeDispatch(
  {{
    messageId: "114",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "vdh 18s dọc về 3 mẹo tự động hóa báo cáo",
  }},
  baseCtx("114")
);
assert.equal(r12Vdh?.handled, true, "Plain 'vdh ...' without slash must route directly to Video Đồ Họa Studio");

const r12Vdn = await onBeforeDispatch(
  {{
    messageId: "115",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "vdn 20s lợi ích của AI",
  }},
  baseCtx("115")
);
assert.equal(r12Vdn, undefined, "'vdn ...' must yield cleanly to Video Ngắn AI skill");

const r12Mc = await onBeforeDispatch(
  {{
    messageId: "116",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "mcvideo 20s chia sẻ mẹo AI",
  }},
  baseCtx("116")
);
assert.equal(r12Mc, undefined, "'mcvideo ...' must yield cleanly from OpenMontage to MC Video plugin");

// SCENARIO 13: Multi-video ALBUM upload (3 videos sent at once in a single turn -> replaces consumed clips & keeps all 3 in exact order!)
const clipFallbackName = path.basename(clipFallbackPath);
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "130",
    content: "<media:video> <media:video> <media:video>",
    media: [
      {{ path: `media://inbound/${{clipOldName}}`, kind: "video", contentType: "video/mp4" }},
      {{ path: `media://inbound/${{clipNewMovName}}`, kind: "video", contentType: "video/quicktime" }},
      {{ path: `media://inbound/${{clipFallbackName}}`, kind: "video", contentType: "video/mp4" }},
    ],
  }},
  baseCtx("130")
);
const r13Album = await onBeforeDispatch(
  {{
    messageId: "130",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "<media:video> <media:video> <media:video>\\n[Video attachment not analyzed: no video-understanding model is configured]",
  }},
  baseCtx("130")
);
assert.equal(r13Album?.handled, true);
assert.match(r13Album.text, /gom sẵn \\*\\*3 video\\*\\*/);
assert.match(r13Album.text, /IMG_4060\\.mp4[\\s\\S]*IMG_4062\\.mov[\\s\\S]*IMG_4099\\.mp4/);

const r13Draft = await onBeforeDispatch(
  {{
    messageId: "131",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "vdh Chỉnh sửa 3 video clip đính kèm thành video dọc khoảng 20 giây, nội dung nói về cuộc sống lạc quan, yêu đời.",
  }},
  baseCtx("131")
);
assert.equal(r13Draft?.handled, true);
assert.match(r13Draft.text, /Đã gắn 3 video đính kèm: IMG_4060\\.mp4, IMG_4062\\.mov, IMG_4099\\.mp4/);
assert.match(r13Draft.text, /Chủ đề: cuộc sống lạc quan, yêu đời/i);
const awaitingMulti = JSON.parse(await fs.readFile(path.join(omStateDir, awaitingName), "utf8"));
assert.deepEqual(
  awaitingMulti.clips,
  [clipOldPath, clipNewMovPath, clipFallbackPath],
  "Multi-video draft MUST preserve all 3 clips in exact upload order"
);

// SCENARIO 14: Consecutive multi-video uploads (sending 2 videos one-by-one) MUST purge the previous draft's 3 consumed clips and keep ONLY the 2 new clips!
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "140",
    content: "<media:video>",
    media: [{{ path: `media://inbound/${{clipNewMovName}}`, kind: "video", contentType: "video/quicktime" }}],
  }},
  baseCtx("140")
);
const r14First = await onBeforeDispatch(
  {{
    messageId: "140",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "<media:video>",
  }},
  baseCtx("140")
);
assert.equal(r14First?.handled, true);
assert.doesNotMatch(r14First.text, /IMG_4060\\.mp4/, "Old consumed clip IMG_4060 must NOT leak into new batch");

onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "141",
    content: "<media:video>",
    media: [{{ path: `media://inbound/${{clipFallbackName}}`, kind: "video", contentType: "video/mp4" }}],
  }},
  baseCtx("141")
);
const r14Second = await onBeforeDispatch(
  {{
    messageId: "141",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "<media:video>",
  }},
  baseCtx("141")
);
assert.equal(r14Second?.handled, true);
assert.match(r14Second.text, /gom đủ \\*\\*2 video\\*\\*[\\s\\S]*IMG_4062\\.mov[\\s\\S]*IMG_4099\\.mp4/);
const awaitingConsec = JSON.parse(await fs.readFile(path.join(omStateDir, awaitingName), "utf8"));
assert.deepEqual(awaitingConsec.clips, [clipNewMovPath, clipFallbackPath]);

// SCENARIO 15: Input-clip filename verification ("gửi lại video này xem IMG_4062.mov xem đúng ko") MUST NOT trigger `resend_video` (old MP4)!
const sendsBeforeVerify = outboundSends;
const r15Match = await onBeforeDispatch(
  {{
    messageId: "150",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "gửi lại video này xem  IMG_4062.mov xem đúng ko",
  }},
  baseCtx("150")
);
assert.equal(r15Match?.handled, true);
assert.equal(outboundSends, sendsBeforeVerify, "Filename check must NEVER resend old finished output MP4");
assert.match(r15Match.text, /Chuẩn xác 100%[\\s\\S]*IMG_4062\\.mov/);

const r15Missing = await onBeforeDispatch(
  {{
    messageId: "151",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "gửi lại video này xem IMG_8888.mp4 xem đúng ko",
  }},
  baseCtx("151")
);
assert.equal(r15Missing?.handled, true);
assert.equal(outboundSends, sendsBeforeVerify);
assert.match(r15Missing.text, /chưa có tệp IMG_8888\\.mp4/);

// SCENARIO 16: Partial multi-video album failure (`[media unavailable: 2 of 3 attachments could not be downloaded]`) + Oversize >20 MB notice
// First seal previous clips via clear_attachments so we test partial album cleanly
await onBeforeDispatch(
  {{
    messageId: "159",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "vdh xóa video",
  }},
  baseCtx("159")
);
onMessageReceived(
  {{
    from: "telegram:6980864856",
    senderId: "6980864856",
    sessionKey: "agent:main:main",
    messageId: "160",
    content: "Ghép 3 clip du lịch\\n[media unavailable: 2 of 3 attachments could not be downloaded]",
    media: [{{ path: `media://inbound/${{clipNewMovName}}`, kind: "video", contentType: "video/quicktime" }}],
  }},
  baseCtx("160")
);
const r16Partial = await onBeforeDispatch(
  {{
    messageId: "160",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "Ghép 3 clip du lịch\\n[media unavailable: 2 of 3 attachments could not be downloaded]",
  }},
  baseCtx("160")
);
assert.equal(r16Partial?.handled, true);
assert.match(r16Partial.text, /1\\/3 tệp[\\s\\S]*IMG_4062\\.mov[\\s\\S]*2 video còn thiếu/);

const r16Oversize = await onBeforeDispatch(
  {{
    messageId: "161",
    sessionKey: "agent:main:main",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "Làm video mới từ file 4K\\n[media unavailable: file exceeds 20 MB limit]",
  }},
  baseCtx("161")
);
assert.equal(r16Oversize?.handled, true);
assert.match(r16Oversize.text, /20 MB\\/tệp/);

console.log("ALL_E2E_PLUGIN_SCENARIOS_PASSED");
""";

            sim_env = {
                **os.environ,
                "USERPROFILE": str(sim_root),
                "HOME": str(sim_root),
                "OPENCLAW_STATE_DIR": str(state_dir),
                "EMTROLY_SKIP_WHISPER": "1",
            }
            res = subprocess.run(
                [node_bin, "--input-type=module", "-e", sim_js],
                env=sim_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=120,
            )
            self.assertEqual(res.returncode, 0, f"STDOUT:\\n{res.stdout}\\nSTDERR:\\n{res.stderr}")
            self.assertIn("ALL_E2E_PLUGIN_SCENARIOS_PASSED", res.stdout)

            # SCENARIO 8: Real Studio Pro precheck render verification with `.mov` clip -> verify real B-Roll MP4 segments + 1080x1920 Remotion PNG frames!
            real_om = om_installer.app_root()
            import importlib.util as _imp_util
            if (
                (real_om / "remotion-composer/node_modules/@remotion/cli/remotion-cli.js").is_file()
                and audio_studio.np is not None
                and _imp_util.find_spec("jsonschema") is not None
            ):
                from unittest import mock

                with mock.patch.dict(
                    os.environ,
                    {"OPENAI_API_KEY": "sk-sim-local", "OPENAI_BASE_URL": "http://127.0.0.1:1"},
                    clear=False,
                ):
                    precheck_rep = om_studio.run_studio_job(
                        om_root=real_om,
                        job_id="om-sim-precheck-mov",
                        prompt="Tạo video đồ họa 15s về buổi sáng cà phê",
                        review_only=True,
                        clips=[clip_new_mov],
                    )
                self.assertTrue(precheck_rep["ok"])
                self.assertEqual(precheck_rep["composition"], "StudioProReel")
                self.assertEqual(precheck_rep["resolution"], "1080x1920")
                self.assertGreaterEqual(len(precheck_rep["review_frames"]), 4)
                proj_pub = real_om / "projects/om-sim-precheck-mov/public"
                self.assertTrue((proj_pub / "user_broll_1.mp4").is_file())
                shutil.rmtree(real_om / "projects/om-sim-precheck-mov", ignore_errors=True)

    def test_per_video_app_telegram_bot_owner_group_config_and_emtroly_fallback(self):
        sys.path.insert(0, str(ROOT / "modules"))
        import video_telegram_access as vta

        with tempfile.TemporaryDirectory(prefix="vta-cfg-") as td:
            state_dir = Path(td) / "openclaw"
            apps_dir = Path(td) / "apps"
            state_dir.mkdir(parents=True)
            (state_dir / "telegram.token").write_text("111111:EMTROLY_MAIN_BOT_TOKEN\n", encoding="utf-8")
            (state_dir / "openclaw.json").write_text(
                json.dumps(
                    {
                        "commands": {"ownerAllowFrom": ["telegram:6980864856"]},
                        "agents": {
                            "entries": {
                                "main": {
                                    "tools": {
                                        "profile": "full",
                                        "toolsBySender": {
                                            "id:6980864856": {"allow": ["*"]},
                                            "*": {"deny": ["exec", "process"]},
                                        },
                                    }
                                }
                            }
                        },
                        "channels": {
                            "telegram": {
                                "enabled": True,
                                "defaultAccount": "emtroly",
                                "accounts": {
                                    "emtroly": {
                                        "enabled": True,
                                        "dmPolicy": "allowlist",
                                        "allowFrom": ["6980864856"],
                                        "groupPolicy": "allowlist",
                                        "groupAllowFrom": ["*"],
                                        "groups": {
                                            "-100111222333": {
                                                "groupPolicy": "allowlist",
                                                "requireMention": False,
                                                "tools": {"allow": ["*"]},
                                            }
                                        },
                                    }
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 1) Blank fallback: omitting bot_token, owner_ids, group_ids inherits Em Tro Ly's bot, owners, and groups
            res_default = vta.apply_video_app_telegram_config(
                state_dir=state_dir,
                app_id="openmontage-video",
                requested_mode="existing_bot",
                bot_token="",
                owner_ids=[],
                group_ids=[],
                plugin_dir=apps_dir / "openmontage-video/openclaw-plugin",
            )
            self.assertEqual(res_default["mode"], "existing_bot")
            self.assertEqual(res_default["account_id"], "emtroly")
            self.assertEqual(res_default["owner_ids"], ["6980864856"])
            self.assertEqual(res_default["group_ids"], ["-100111222333"])
            self.assertTrue(res_default["inherit_emtroly_ids"])

            # 2) Separate Bot + Separate Owner + Separate Group (full member permissions) for Video Do Hoa Studio
            res_sep = vta.apply_video_app_telegram_config(
                state_dir=state_dir,
                app_id="openmontage-video",
                requested_mode="separate_bot",
                bot_token="222222:SEPARATE_OPENMONTAGE_TOKEN",
                owner_ids=["777000111"],
                group_ids=["-100777888999"],
                plugin_dir=apps_dir / "openmontage-video/openclaw-plugin",
            )
            self.assertEqual(res_sep["mode"], "separate_bot")
            self.assertEqual(res_sep["account_id"], "trolyvideodohoa")
            self.assertTrue((state_dir / "telegram-openmontage.token").is_file())

            # 3) Group-only custom override on shared Em Tro Ly bot for MC Video -> inherits Em Tro Ly owner + full group peer binding
            res_mc_grp = vta.apply_video_app_telegram_config(
                state_dir=state_dir,
                app_id="mc-video",
                requested_mode="existing_bot",
                bot_token="",
                owner_ids=[],
                group_ids=["-100444555666"],
                plugin_dir=apps_dir / "mc-video/openclaw-video",
            )
            self.assertEqual(res_mc_grp["account_id"], "emtroly")
            self.assertEqual(res_mc_grp["owner_ids"], ["6980864856"])
            self.assertEqual(res_mc_grp["group_ids"], ["-100444555666"])
            self.assertFalse(res_mc_grp["inherit_emtroly_ids"])

            cfg_after = json.loads((state_dir / "openclaw.json").read_text(encoding="utf-8"))
            self.assertNotIn("SEPARATE_OPENMONTAGE_TOKEN", json.dumps(cfg_after))
            sep_acc = cfg_after["channels"]["telegram"]["accounts"]["trolyvideodohoa"]
            self.assertEqual(sep_acc["allowFrom"], ["777000111"])
            self.assertEqual(sep_acc["groupAllowFrom"], ["*"])
            self.assertFalse(sep_acc["groups"]["-100777888999"]["requireMention"])
            self.assertEqual(sep_acc["groups"]["-100777888999"]["tools"], {"allow": ["*"]})
            self.assertIn("openmontage-creator", cfg_after["agents"]["entries"])

            em_acc = cfg_after["channels"]["telegram"]["accounts"]["emtroly"]
            self.assertIn("6980864856", em_acc["allowFrom"])
            self.assertIn("-100111222333", em_acc["groups"])
            self.assertIn("-100444555666", em_acc["groups"])
            self.assertIn("telegram-group-full", cfg_after["agents"]["entries"])
            self.assertEqual(
                cfg_after["plugins"]["entries"]["phongbanai-video"]["config"]["groupIds"],
                ["-100444555666"],
            )

            # 4) Separate Bot WITH blank owner_ids & blank group_ids -> automatically inherits Em Trợ Lý default Owner & Group IDs!
            res_sep_inherit = vta.apply_video_app_telegram_config(
                state_dir=state_dir,
                app_id="openmontage-video",
                requested_mode="separate_bot",
                bot_token="333333:SEPARATE_INHERIT_DEFAULT_IDS_TOKEN",
                owner_ids=[],
                group_ids=[],
                plugin_dir=apps_dir / "openmontage-video/openclaw-plugin",
            )
            self.assertEqual(res_sep_inherit["mode"], "separate_bot")
            self.assertTrue(res_sep_inherit["inherit_emtroly_ids"])
            self.assertEqual(res_sep_inherit["owner_ids"], ["6980864856"])
            self.assertIn("-100111222333", res_sep_inherit["group_ids"])

            # 5) Secondary Telegram-less member instance (.openclaw-member-member01) alongside ~/openclaw:
            #    - cross-instance fallback inherits Em Trợ Lý's default Owner/Group IDs without error
            #    - register_openclaw_plugin in separate_bot mode binds dedicated bot only to primary ~/openclaw
            sec_member_dir = state_dir.parent / ".openclaw-member-member01"
            sec_member_dir.mkdir(parents=True)
            (sec_member_dir / "openclaw.json").write_text(json.dumps({"agents": {"defaults": {}}}), encoding="utf-8")

            res_cross = vta.apply_video_app_telegram_config(
                state_dir=sec_member_dir,
                app_id="openmontage-video",
                requested_mode="separate_bot",
                bot_token="444444:CROSS_INSTANCE_TOKEN",
                owner_ids=[],
                group_ids=[],
                plugin_dir=apps_dir / "openmontage-video/openclaw-plugin",
            )
            self.assertEqual(res_cross["mode"], "separate_bot")
            self.assertEqual(res_cross["owner_ids"], ["6980864856"])

            # 6) Completely Telegram-less machine (Em Trợ Lý also installed without Telegram -> 0 Owner IDs & 0 Group IDs):
            #    Owner ID & Group ID are 100% optional and never raise ValueError even in separate_bot mode!
            with tempfile.TemporaryDirectory(prefix="om-zero-ids-") as zero_td:
                zero_state = Path(zero_td) / "openclaw"
                zero_state.mkdir(parents=True)
                (zero_state / "openclaw.json").write_text(json.dumps({"agents": {"defaults": {}}}), encoding="utf-8")
                res_zero = vta.apply_video_app_telegram_config(
                    state_dir=zero_state,
                    app_id="openmontage-video",
                    requested_mode="separate_bot",
                    bot_token="555555:ZERO_OWNER_OPTIONAL_TOKEN",
                    owner_ids=[],
                    group_ids=[],
                    plugin_dir=apps_dir / "openmontage-video/openclaw-plugin",
                )
                self.assertEqual(res_zero["mode"], "separate_bot")
                self.assertEqual(res_zero["owner_ids"], [])
                self.assertEqual(res_zero["group_ids"], [])

    def test_openmontage_then_mc_video_transition_and_group_member_full_access(self):
        import subprocess

        node_bin = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
        if not node_bin:
            self.skipTest("node not installed")

        om_plugin_url = (ROOT / "modules/openmontage-video/openclaw-plugin/index.mjs").resolve().as_uri()

        with tempfile.TemporaryDirectory(prefix="om-to-mc-sim-") as td:
            sim_root = Path(td)
            state_dir = sim_root / "openclaw"
            inbound_dir = state_dir / "media/inbound"
            om_dir = sim_root / "om-app"
            mc_dir = sim_root / "mc-app"
            inbound_dir.mkdir(parents=True)
            (om_dir / "studio").mkdir(parents=True)
            (mc_dir / "raw-editor").mkdir(parents=True)
            staged_mc_plugin = mc_dir / "openclaw-video"
            shutil.copytree(ROOT / "modules/mc-video/overlays/openclaw-video", staged_mc_plugin)
            if not (staged_mc_plugin / "generation-request.mjs").is_file():
                (staged_mc_plugin / "generation-request.mjs").write_text(
                    "export const MAX_BRIEF = 4096;\n"
                    "export const MAX_SCRIPT = 3500;\n"
                    "export const plain = (v) => String(v ?? '').normalize('NFD').replace(/\\p{M}/gu, '').replace(/đ/gi, 'd').toLowerCase().trim().replace(/\\s+/g, ' ');\n"
                    "export function splitGenerationRequest(input) { return { brief: String(input ?? '').trim(), script: '' }; }\n",
                    encoding="utf-8",
                )
            mc_plugin_url = (staged_mc_plugin / "index.mjs").resolve().as_uri()

            # Create fake runner for OpenMontage --plan-only so draft succeeds deterministically offline
            py_rel = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
            fake_venv_py = om_dir / ".venv" / py_rel
            fake_venv_py.parent.mkdir(parents=True)
            shutil.copy2(Path(sys.executable), fake_venv_py)
            (om_dir / "studio/telegram_studio_render.py").write_text(
                "import argparse, json\n"
                "p = argparse.ArgumentParser()\n"
                "p.add_argument('--job-id', default='om-test1234')\n"
                "p.add_argument('--prompt', default='')\n"
                "p.add_argument('--plan-only', action='store_true')\n"
                "p.add_argument('--approved', action='store_true')\n"
                "args, _ = p.parse_known_args()\n"
                "print(json.dumps({'ok': True, 'job_id': args.job_id, 'formatted_script': f'🎬 KỊCH BẢN STUDIO PRO: {args.prompt}'}, ensure_ascii=False))\n",
                encoding="utf-8",
            )

            # User clip consumed during Video Do Hoa + bot-rendered MP4 staged when user replies to bot output
            user_clip = inbound_dir / "IMG_4065---11111111-2222-3333-4444-555555555555.mp4"
            bot_rendered_clip = inbound_dir / "om-3675900c53b3---3a660d4e-ae21-4090-a709-2b0efbd62d8c.mp4"
            user_clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 2048)
            bot_rendered_clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"1" * 2048)

            (state_dir / "openclaw.json").write_text(
                json.dumps(
                    {
                        "commands": {"ownerAllowFrom": ["telegram:6980864856"]},
                        "plugins": {
                            "enabled": True,
                            "entries": {
                                "openmontage-video": {"enabled": True, "config": {"accountId": "emtroly"}},
                                "phongbanai-video": {"enabled": True, "config": {"accountId": "emtroly"}},
                            },
                        },
                        "channels": {
                            "telegram": {
                                "enabled": True,
                                "defaultAccount": "emtroly",
                                "accounts": {
                                    "emtroly": {
                                        "enabled": True,
                                        "dmPolicy": "allowlist",
                                        "allowFrom": ["6980864856"],
                                        "groupPolicy": "allowlist",
                                        "groupAllowFrom": ["*"],
                                        "groups": {
                                            "-1001234567890": {
                                                "groupPolicy": "allowlist",
                                                "requireMention": False,
                                                "tools": {"allow": ["*"]},
                                            }
                                        },
                                    }
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            cross_js = f"""
import assert from "node:assert/strict";
import http from "node:http";
import fs from "node:fs/promises";
import path from "node:path";
import omPlugin from {json.dumps(om_plugin_url)};
import mcPlugin from {json.dumps(mc_plugin_url)};

const stateRoot = {json.dumps(str(state_dir))};
const omDir = {json.dumps(str(om_dir))};
const mcDir = {json.dumps(str(mc_dir))};
const userClipName = {json.dumps(user_clip.name)};
const botClipName = {json.dumps(bot_rendered_clip.name)};

let uploadedRawProjects = 0;
const storyboards = new Map();
const generations = new Map();

const server = http.createServer(async (req, res) => {{
  const chunks = [];
  for await (const ch of req) chunks.push(ch);
  const rawBody = Buffer.concat(chunks);
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  if (req.url === "/api/health") {{
    res.end(JSON.stringify({{ ok: true, service: "phongbanai-raw-editor", generation: true }}));
    return;
  }}
  if (req.method === "POST" && req.url.startsWith("/api/projects")) {{
    uploadedRawProjects += 1;
    res.end(JSON.stringify({{ id: "a".repeat(32) }}));
    return;
  }}
  if (req.method === "POST" && req.url === "/api/storyboards") {{
    const body = JSON.parse(rawBody.toString("utf8"));
    const id = (storyboards.size + 1).toString(16).padStart(32, "0");
    const mode = body.sourceProject ? "self_recorded_speaker" : "ai_presenter";
    const rec = {{
      id,
      state: "done",
      mode,
      brief: body.brief,
      sourceProject: body.sourceProject || "",
      storyboard: {{ mode, title: body.brief, seconds: 15 }},
      formattedScript: `🎙️ KỊCH BẢN MC (${{mode}}): ${{body.brief}}`,
    }};
    storyboards.set(id, rec);
    res.end(JSON.stringify({{ storyboardId: id }}));
    return;
  }}
  if (req.method === "GET" && req.url.startsWith("/api/storyboards/")) {{
    const id = req.url.split("/").pop();
    res.end(JSON.stringify(storyboards.get(id) || {{ state: "missing" }}));
    return;
  }}
  if (req.method === "POST" && req.url === "/api/generations") {{
    const body = JSON.parse(rawBody.toString("utf8"));
    const id = (generations.size + 1).toString(16).padStart(32, "b");
    generations.set(id, {{ id, state: "running", brief: body.brief, storyboardId: body.storyboardId }});
    res.end(JSON.stringify({{ generationId: id }}));
    return;
  }}
  res.statusCode = 404;
  res.end(JSON.stringify({{ error: "not found" }}));
}});

await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const editorPort = server.address().port;
const cfgObj = JSON.parse(await fs.readFile(path.join(stateRoot, "openclaw.json"), "utf8"));

function makeApi(pluginConfig) {{
  const hooks = {{ message_received: [], before_dispatch: [] }};
  const commands = new Map();
  return {{
    hooks,
    commands,
    api: {{
      pluginConfig,
      logger: {{ info() {{}}, warn() {{}}, error(m) {{ console.error(m); }} }},
      runtime: {{
        state: {{ resolveStateDir: () => stateRoot }},
        config: {{ current: () => cfgObj }},
        channel: {{
          media: {{ saveMediaBuffer: async (buf, _ct, _dir, _lim, name) => ({{ path: path.join(stateRoot, name) }}) }},
          outbound: {{ loadAdapter: async () => ({{ sendMedia: async () => ({{ messageId: "901" }}), sendText: async () => ({{ messageId: "902" }}) }}) }},
        }},
      }},
      registerService() {{}},
      registerCommand(spec) {{ commands.set(spec.name, spec); }},
      on(ev, fn) {{ hooks[ev].push(fn); }},
    }},
  }};
}}

const omHarness = makeApi({{ accountId: "emtroly", openmontageDir: omDir }});
const mcHarness = makeApi({{ accountId: "emtroly", editorDir: mcDir, editorPort }});
omPlugin.register(omHarness.api);
mcPlugin.register(mcHarness.api);

async function dispatchTurn(event, ctx) {{
  for (const fn of omHarness.hooks.message_received) fn(event, ctx);
  for (const fn of mcHarness.hooks.message_received) fn(event, ctx);
  const rOm = await omHarness.hooks.before_dispatch[0](event, ctx);
  if (rOm?.handled) return {{ by: "openmontage-video", ...rOm }};
  const rMc = await mcHarness.hooks.before_dispatch[0](event, ctx);
  if (rMc?.handled) return {{ by: "mc-video", ...rMc }};
  return {{ by: "none" }};
}}

const dmCtx = (mid) => ({{
  channelId: "telegram",
  channel: "telegram",
  accountId: "emtroly",
  senderId: "6980864856",
  from: "telegram:6980864856",
  to: "telegram:6980864856",
  conversationId: "6980864856",
  sessionKey: "agent:main:telegram:direct:6980864856",
  messageId: mid,
  config: cfgObj,
}});

// 1) User sends raw clip IMG_4065.mp4 + asks for Video Do Hoa -> approves -> job finishes
const t1 = await dispatchTurn(
  {{
    messageId: "1",
    from: "telegram:6980864856",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "dùng video đồ họa nói về cuộc sống thoải mái",
    media: [{{ path: `media://inbound/${{userClipName}}`, kind: "video", contentType: "video/mp4" }}],
  }},
  dmCtx("1")
);
assert.equal(t1.by, "openmontage-video");
assert.match(t1.text, /KỊCH BẢN STUDIO PRO/);

const t2Approve = await dispatchTurn(
  {{
    messageId: "2",
    from: "telegram:6980864856",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "Anh duyệt nhé",
  }},
  dmCtx("2")
);
assert.equal(t2Approve.by, "openmontage-video");
assert.match(t2Approve.text, /bắt đầu sản xuất Video Đồ Họa Studio Pro/);

// 2) Immediately afterward (even when replying to the rendered bot video om-3675900c53b3!), user asks for Video MC!
const t3Mc = await dispatchTurn(
  {{
    messageId: "3",
    from: "telegram:6980864856",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "[Replying to Em Trợ Lý]\\n> ✅ Video Đồ Họa Studio đã xong\\ndùng video mc tạo video 15s hướng dẫn cách chăm sóc vợ bầu",
    media: [{{ path: `media://inbound/${{botClipName}}`, kind: "video", contentType: "video/mp4" }}],
  }},
  dmCtx("3")
);
assert.equal(t3Mc.by, "mc-video", "Must route cleanly to MC Video after OpenMontage");
assert.equal(uploadedRawProjects, 0, "MC Video must NOT steal consumed OpenMontage clip or bot-rendered MP4");
assert.match(t3Mc.text, /soạn kịch bản Video Người Dẫn AI/);
const createdSb1 = [...storyboards.values()][0];
assert.equal(createdSb1.mode, "ai_presenter");
assert.equal(createdSb1.sourceProject, "");
assert.match(createdSb1.brief, /tạo video 15s hướng dẫn cách chăm sóc vợ bầu/);

const t4McApprove = await dispatchTurn(
  {{
    messageId: "4",
    from: "telegram:6980864856",
    senderId: "6980864856",
    channel: "telegram",
    isGroup: false,
    content: "Duyệt luôn em nhé",
  }},
  dmCtx("4")
);
assert.equal(t4McApprove.by, "mc-video");
assert.equal(generations.size, 1);

// 3) Non-owner member (888888888) inside allowlisted group -1001234567890 has 100% full access to BOTH Video Do Hoa & Video MC!
const groupCtx = (mid) => ({{
  channelId: "telegram",
  channel: "telegram",
  accountId: "emtroly",
  senderId: "888888888",
  from: "telegram:888888888",
  to: "telegram:-1001234567890",
  conversationId: "-1001234567890",
  sessionKey: "agent:telegram-group-full:telegram:group:-1001234567890",
  messageId: mid,
  config: cfgObj,
}});

const g1SlashOm = await omHarness.commands.get("vdh").handler({{
  ...groupCtx("10"),
  args: "15s 3 mẹo làm việc nhanh với Excel",
}});
assert.match(g1SlashOm.text, /KỊCH BẢN STUDIO PRO/);

const g2SwitchMc = await dispatchTurn(
  {{
    messageId: "11",
    from: "telegram:888888888",
    senderId: "888888888",
    conversationId: "-1001234567890",
    channel: "telegram",
    isGroup: true,
    content: "mcvideo 15s 3 bí quyết họp nhóm hiệu quả",
  }},
  groupCtx("11")
);
assert.equal(g2SwitchMc.by, "mc-video");
assert.match(g2SwitchMc.text, /soạn kịch bản Video Người Dẫn AI/);
const createdSb2 = [...storyboards.values()][1];
assert.equal(createdSb2.mode, "ai_presenter");
assert.match(createdSb2.brief, /15s 3 bí quyết họp nhóm hiệu quả/);

server.close();
console.log("OPENMONTAGE_TO_MC_AND_GROUP_FULL_ACCESS_OK");
""";
            res = subprocess.run(
                [node_bin, "--input-type=module", "-e", cross_js],
                env={**os.environ, "USERPROFILE": str(sim_root), "HOME": str(sim_root), "OPENCLAW_STATE_DIR": str(state_dir)},
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, f"STDOUT:\\n{res.stdout}\\nSTDERR:\\n{res.stderr}")
            self.assertIn("OPENMONTAGE_TO_MC_AND_GROUP_FULL_ACCESS_OK", res.stdout)

    def test_self_recorded_videos_preserve_natural_full_brightness_without_dark_scrims(self) -> None:
        from unittest import mock
        import media_harvester

        shared_tsx = (STUDIO_DIR / "atelier" / "StudioShared.tsx").read_text(encoding="utf-8")
        pro_tsx = (STUDIO_DIR / "atelier" / "StudioProReel.tsx").read_text(encoding="utf-8")
        footage_tsx = (STUDIO_DIR / "atelier" / "StudioFootageReel.tsx").read_text(encoding="utf-8")

        self.assertIn("export function isUserRealVideoFile", shared_tsx)
        self.assertIn('preserveNaturalVideo\n              ? "none"', shared_tsx)
        self.assertIn("{!preserveNaturalVideo && (", shared_tsx)
        self.assertIn("{hasMedia && !preserveNaturalVideo && (", shared_tsx)
        self.assertGreaterEqual(pro_tsx.count("isUserVideo={scene.isUserVideo}"), 9)

        # StudioFootageReel Layout 1 must render full-screen speaker arollFile with zero dark gradient scrim
        aroll_idx = footage_tsx.index('effectiveLayout === "cutaway" && props.arollFile')
        split_idx = footage_tsx.index('effectiveLayout === "split_vertical"')
        aroll_block = footage_tsx[aroll_idx:split_idx]
        self.assertNotIn("linear-gradient", aroll_block)
        self.assertNotIn("rgba(6,11,22", aroll_block)

        # harvest_scene_visuals must tag user_clips scenes with isUserVideo=True
        with tempfile.TemporaryDirectory(prefix="om-bright-user-clip-") as td:
            tmp_dir = Path(td)
            fake_clip = tmp_dir / "self_recorded.mp4"
            fake_clip.write_bytes(b"0" * 4096)
            pub_dir = tmp_dir / "public"
            scenes = [
                {"id": "sc1", "kind": "hero_cinematic", "headline": "Cảnh thực tế 1"},
                {"id": "sc2", "kind": "split_showcase", "headline": "Cảnh thực tế 2"},
            ]
            with (
                mock.patch.object(media_harvester, "_probe_clip_duration", return_value=8.0),
                mock.patch.object(
                    media_harvester,
                    "_stage_user_video_segment",
                    side_effect=lambda _src, out_p, *_a, **_kw: (out_p.parent.mkdir(parents=True, exist_ok=True), out_p.write_bytes(b"mp4"), True)[2],
                ),
            ):
                enriched = media_harvester.harvest_scene_visuals(
                    scenes, [4.0, 4.0], "9:16", pub_dir, ai_cfg=None, env_vars={}, user_clips=[fake_clip]
                )
            self.assertEqual(enriched[0]["videoFile"], "user_broll_1.mp4")
            self.assertTrue(enriched[0]["isUserVideo"])
            self.assertEqual(enriched[1]["videoFile"], "user_broll_2.mp4")
            self.assertTrue(enriched[1]["isUserVideo"])

    def test_openmontage_separate_bot_survives_winerror5_locked_skills_and_broken_junctions(self) -> None:
        import stat
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory(prefix="om-winerr5-repro-") as td:
            root = Path(td)
            oc_dir = root / ".openclaw"
            ws_skills = oc_dir / "workspace" / "skills"
            ws_skills.mkdir(parents=True)
            (oc_dir / "workspace" / "AGENTS.md").write_text("# OpenClaw Main\n", encoding="utf-8")

            # Existing read-only openmontage-video/SKILL.md in workspace/skills
            om_sk = ws_skills / "openmontage-video"
            om_sk.mkdir()
            om_md = om_sk / "SKILL.md"
            om_md.write_text("# Old ReadOnly OM\n", encoding="utf-8")
            os.chmod(om_md, stat.S_IREAD)

            # Broken junction + ACL-locked skill folder inside workspace/skills
            broken_tgt = root / "deleted-codex-target"
            broken_tgt.mkdir()
            broken_link = ws_skills / "review-agent"
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(broken_link), str(broken_tgt)], check=True, capture_output=True)
            else:
                broken_link.symlink_to(broken_tgt, target_is_directory=True)
            broken_tgt.rmdir()

            locked_sk = ws_skills / "reliable-media-delivery"
            locked_sk.mkdir()
            (locked_sk / "SKILL.md").write_text("# Locked\n", encoding="utf-8")
            if os.name == "nt":
                subprocess.run(["icacls", str(locked_sk), "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)(F)"], check=False, capture_output=True)
            else:
                os.chmod(locked_sk, 0)

            oc_cfg = oc_dir / "openclaw.json"
            oc_cfg.write_text(
                json.dumps(
                    {
                        "commands": {"ownerAllowFrom": ["telegram:123456"]},
                        "channels": {"telegram": {"defaultAccount": "emtroly", "accounts": {"emtroly": {"allowFrom": ["123456"]}}}},
                    }
                ),
                encoding="utf-8",
            )
            fake_target = root / "om-app"
            (fake_target / "openclaw-plugin").mkdir(parents=True)
            (fake_target / "openclaw-plugin" / "openclaw.plugin.json").write_text('{"id":"openmontage-video"}\n', encoding="utf-8")

            try:
                with mock.patch.dict(
                    os.environ,
                    {"OPENCLAW_CONFIG_PATH": str(oc_cfg), "OPENMONTAGE_SKIP_DEPENDENCIES": "1"},
                    clear=False,
                ):
                    om_installer.sync_openclaw_skill()
                    res = om_installer.register_openclaw_plugin(
                        fake_target,
                        tg_opts={
                            "explicit": True,
                            "mode": "separate_bot",
                            "bot_token": "888999:AAHseparateOpenMontageToken12345678",
                            "owner_ids": "",
                            "group_ids": "",
                            "api_key": "",
                        },
                    )

                self.assertIsNotNone(res)
                assert res is not None
                self.assertEqual(res["mode"], "separate_bot")
                self.assertEqual(res["account_id"], "trolyvideodohoa")
                ded_ws = oc_dir / "workspace-openmontage"
                self.assertTrue((ded_ws / "skills" / "openmontage-video" / "SKILL.md").is_file())
                self.assertTrue((ded_ws / "AGENTS.md").is_file())
                self.assertIn("review-agent", res["skipped_workspace_skills"])
            finally:
                try:
                    os.chmod(om_md, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
                if os.name == "nt":
                    subprocess.run(["icacls", str(locked_sk), "/reset", "/T", "/C"], check=False, capture_output=True)
                    if broken_link.exists() or broken_link.is_symlink():
                        subprocess.run(["cmd", "/c", "rmdir", str(broken_link)], check=False, capture_output=True)
                else:
                    try:
                        os.chmod(locked_sk, 0o755)
                    except OSError:
                        pass
                    broken_link.unlink(missing_ok=True)

    def test_composer_marker_backlot_log_agents_sync_and_spawn_failure_guard(self) -> None:
        import hashlib
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory(prefix="om-marker-backlot-") as td:
            target = Path(td) / "om"
            target.mkdir(parents=True)
            (target / "render_demo.py").write_text("print('demo')\n", encoding="utf-8")
            py_bin = om_installer.venv_python_path(target)
            py_bin.parent.mkdir(parents=True, exist_ok=True)
            py_bin.write_bytes(b"fake-python")

            composer = target / "remotion-composer"
            (composer / "node_modules" / "@remotion" / "cli").mkdir(parents=True)
            pkg_json = composer / "package.json"
            pkg_json.write_text('{"name":"composer","version":"1.0.0"}\n', encoding="utf-8")

            with mock.patch.dict(os.environ, {"OPENMONTAGE_SKIP_DEPENDENCIES": "0"}, clear=False):
                # Partial copy without .emtroly-pkg.sha256 must NOT be treated as ready for full install
                self.assertFalse(om_installer._composer_dependencies_ready(target))
                self.assertFalse(om_installer.is_already_installed(target))
                self.assertTrue(om_installer.is_already_installed(target, require_composer=False))

                pkg_hash = hashlib.sha256(pkg_json.read_bytes()).hexdigest()
                (composer / "node_modules" / ".emtroly-pkg.sha256").write_text(pkg_hash + "\n", encoding="utf-8")
                self.assertTrue(om_installer._composer_dependencies_ready(target))
                self.assertTrue(om_installer.is_already_installed(target))

                pkg_json.write_text('{"name":"composer","version":"1.0.1"}\n', encoding="utf-8")
                self.assertFalse(om_installer._composer_dependencies_ready(target))
                self.assertFalse(om_installer.is_already_installed(target))

            # Verify open_backlot writes logs/backlot.log and configures UTF-8 env + stdout/stderr redirection
            (target / "studio").mkdir(parents=True, exist_ok=True)
            (target / "studio" / "studio_server.py").write_text("print('studio')\n", encoding="utf-8")
            captured_popen: dict = {}

            def _fake_popen(cmd, **kwargs):
                captured_popen["cmd"] = cmd
                captured_popen["kwargs"] = kwargs
                out_fp = kwargs.get("stdout")
                if out_fp is not None:
                    out_fp.write("Backlot child log line tiếng Việt\n")
                    out_fp.flush()
                return mock.MagicMock()

            with (
                mock.patch.dict(os.environ, {"OPENMONTAGE_SKIP_DEPENDENCIES": "1"}, clear=False),
                mock.patch.object(om_installer.subprocess, "Popen", side_effect=_fake_popen),
            ):
                om_installer.open_backlot(target, port=4759)

            log_file = target / "logs" / "backlot.log"
            self.assertTrue(log_file.is_file())
            log_txt = log_file.read_text(encoding="utf-8")
            self.assertIn("Backlot start", log_txt)
            self.assertIn("port=4759", log_txt)
            self.assertIn("Backlot child log line tiếng Việt", log_txt)
            self.assertEqual(captured_popen["kwargs"]["stderr"], subprocess.STDOUT)
            self.assertEqual(captured_popen["kwargs"]["env"]["PYTHONUTF8"], "1")
            self.assertEqual(captured_popen["kwargs"]["env"]["PYTHONIOENCODING"], "utf-8")

            # Verify sync_openclaw_skill preserves cau-hinh-alt-codex and openai/cx/gpt-image-2 in AGENTS.md
            oc_dir = Path(td) / ".openclaw"
            (oc_dir / "workspace").mkdir(parents=True)
            (oc_dir / "openclaw.json").write_text("{}\n", encoding="utf-8")
            (oc_dir / "workspace" / "AGENTS.md").write_text(
                "# Rules\n<!-- emtroly-video-script-approval:start -->\nold block\n<!-- emtroly-video-script-approval:end -->\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"OPENCLAW_CONFIG_PATH": str(oc_dir / "openclaw.json")}, clear=False):
                om_installer.sync_openclaw_skill()
            synced_agents = (oc_dir / "workspace" / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("cau-hinh-alt-codex", synced_agents)
            self.assertIn("openai/cx/gpt-image-2", synced_agents)

        # Verify openclaw-plugin/index.mjs syntax and failed-spawn / early-exit status transition
        node_bin = shutil.which("node.exe" if os.name == "nt" else "node") or shutil.which("node")
        if node_bin:
            plugin_mjs = ROOT / "modules/openmontage-video/openclaw-plugin/index.mjs"
            chk = subprocess.run([node_bin, "--check", str(plugin_mjs)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)
            plugin_src = plugin_mjs.read_text(encoding="utf-8")
            self.assertIn('proc.once("error"', plugin_src)
            self.assertIn('proc.once("exit"', plugin_src)


if __name__ == "__main__":
    unittest.main()

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

VIDEO_FACTORY_DIR = Path(__file__).resolve().parents[1] / "video_factory"
if str(VIDEO_FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(VIDEO_FACTORY_DIR))

import fast_renderer
import make_reel


class MakeReelEnvTests(unittest.TestCase):
    def test_default_voice_uses_piper_and_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (
                mock.patch.object(make_reel, "CACHE_DIR", folder / "cache"),
                mock.patch.object(make_reel, "_synth_piper", side_effect=RuntimeError("Piper unavailable")) as piper,
                mock.patch.object(make_reel, "_synth_edge_once") as edge,
                mock.patch.object(make_reel, "_synth_gtts_fallback") as gtts,
            ):
                self.assertEqual(make_reel.DEFAULT_VOICE, "piper-quang-huy")
                with self.assertRaisesRegex(RuntimeError, "Piper unavailable"):
                    make_reel._synth_voice_impl("Xin chào.", make_reel.DEFAULT_VOICE, "+5%", [],
                                                folder / "voice.mp3", folder / "voice.srt")
                piper.assert_called_once()
                edge.assert_not_called()
                gtts.assert_not_called()

    def test_find_bin_discovers_member_installer_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ff_bin = tmp_path / "MemberInstaller" / "dependencies" / "ffmpeg-9.0.2-essentials_build" / "bin"
            ff_bin.mkdir(parents=True)
            exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            expected = ff_bin / exe_name
            expected.write_bytes(b"")

            with mock.patch.object(make_reel.shutil, "which", return_value=None), mock.patch.dict(
                os.environ, {"LOCALAPPDATA": str(tmp_path)}
            ):
                if os.name == "nt":
                    self.assertEqual(make_reel.find_bin("ffmpeg"), str(expected))
                else:
                    with mock.patch.object(
                        make_reel, "_candidate_bin_dirs", return_value=[ff_bin]
                    ):
                        self.assertEqual(make_reel.find_bin("ffmpeg"), str(expected))

    def test_load_codex_api_key_falls_back_to_home_openclaw(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            secret = home / "openclaw" / "member-provider.secret"
            secret.parent.mkdir(parents=True)
            secret.write_text("sk-test-member-secret\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"TOKEN_CODEX_API_KEY": ""}), mock.patch.object(
                make_reel, "OPENCLAW_DIR", home / "other"
            ), mock.patch.object(make_reel, "ROOT", home / "repo"), mock.patch.object(
                make_reel.Path, "home", return_value=home
            ):
                self.assertEqual(make_reel.load_codex_api_key(), "sk-test-member-secret")

    def test_generate_ai_image_fails_over_when_stale_env_key_returns_http_401(self):
        import base64
        import io
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            secret = home / "openclaw" / "member-provider.secret"
            secret.parent.mkdir(parents=True)
            secret.write_text("sk-valid-member-key-999\n", encoding="utf-8")

            seen_auth = []
            fake_png = b"\x89PNG\r\n\x1a\n" + (b"X" * 12000)

            class _Resp:
                def __init__(self, payload: bytes):
                    self._buf = io.BytesIO(payload)

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self):
                    return self._buf.read()

            def fake_urlopen(req, timeout=300):
                auth = req.get_header("Authorization") or ""
                seen_auth.append(auth)
                if auth == "Bearer sk-stale-hkcu-key-000":
                    raise urllib.error.HTTPError(
                        req.full_url, 401, "Unauthorized", hdrs=None, fp=io.BytesIO(b'{"error":"Unauthorized"}')
                    )
                if auth == "Bearer sk-valid-member-key-999":
                    body = json.dumps({"data": [{"b64_json": base64.b64encode(fake_png).decode("ascii")}]}).encode("utf-8")
                    return _Resp(body)
                raise AssertionError(f"Unexpected Authorization header: {auth}")

            make_reel._WORKING_CODEX_KEY = ""
            out_png = home / "out.png"
            with (
                mock.patch.dict(
                    os.environ,
                    {"TOKEN_CODEX_API_KEY": "sk-stale-hkcu-key-000", "LOCALAPPDATA": str(home / "local")},
                    clear=True,
                ),
                mock.patch.object(make_reel, "OPENCLAW_DIR", home / "openclaw"),
                mock.patch.object(make_reel, "ROOT", home / "vf"),
                mock.patch.object(make_reel, "CACHE_DIR", home / "cache"),
                mock.patch.object(make_reel.Path, "home", return_value=home),
                mock.patch.object(make_reel.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res_path = make_reel.generate_ai_image(
                    "Studio portrait",
                    out_png,
                    "sk-stale-hkcu-key-000",
                    {"img_size": "1024x1536", "comp_desc": "vertical 9:16 composition"},
                )
                self.assertEqual(res_path, out_png)
                self.assertTrue(out_png.is_file())
                self.assertEqual(seen_auth, ["Bearer sk-stale-hkcu-key-000", "Bearer sk-valid-member-key-999"])

    def test_fast_renderer_hook_and_subtitle_png_render_cleanly(self):
        font = VIDEO_FACTORY_DIR / "assets" / "fonts" / "BeVietnamPro-Bold.ttf"
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            hook_png = out_dir / "hook.png"
            sub_png = out_dir / "sub.png"
            hx, hy = fast_renderer._build_hook_png("Trợ lý AI 1-Click cho người Việt", 1080, 1920, font, hook_png)
            sx, sy = fast_renderer._build_subtitle_png("Kết nối Zalo cá nhân siêu nhanh", 1080, 1920, font, sub_png)
            self.assertTrue(hook_png.is_file() and hook_png.stat().st_size > 1000)
            self.assertTrue(sub_png.is_file() and sub_png.stat().st_size > 1000)
            self.assertGreater(sy, hy)
            self.assertGreaterEqual(hx, 0)
            self.assertGreaterEqual(sx, 0)

    def test_split_short_cues_prefers_comma_boundaries(self):
        chunks = fast_renderer._split_short_cues(
            [(0.0, 4.0, "Kết nối Zalo cá nhân, quét mã là chạy ngay.")],
            max_words=6,
        )
        texts = [c[2] for c in chunks]
        self.assertEqual(texts, ["Kết nối Zalo cá nhân,", "quét mã là chạy ngay."])

    def test_build_reel_synthesizes_single_audio_track_never_per_scene_concat(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            work_dir = tmp_path / "work"
            outbound_dir = tmp_path / "outbound"
            cache_dir = tmp_path / "cache"
            assets_dir = tmp_path / "assets"
            assets_dir.mkdir(parents=True)
            img_paths = []
            for idx in range(3):
                p = assets_dir / f"img{idx + 1}.png"
                p.write_bytes(b"fake-png")
                img_paths.append(p)

            script_file = tmp_path / "script.json"
            script_file.write_text(
                json.dumps(
                    {
                        "job_id": "single-voice-test",
                        "version": "v1",
                        "title": "Demo single voice",
                        "caption": "Caption demo",
                        "voice": "vi-VN-NamMinhNeural",
                        "scenes": [
                            {"voice": "Cảnh một giới thiệu trợ lý.", "text": "Cảnh 1", "image": str(img_paths[0])},
                            {"voice": "Cảnh hai kết nối nhanh.", "image": str(img_paths[1])},
                            {"voice": "Cảnh ba hoàn tất tự động.", "image": str(img_paths[2])},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            tts_calls = []
            render_calls = []

            async def fake_edge_once(text, voice, rate):
                tts_calls.append((text, voice, rate))
                cues = [
                    (0.0, 2.2, "Cảnh một giới thiệu trợ lý."),
                    (2.2, 4.4, "Cảnh hai kết nối nhanh."),
                    (4.4, 7.0, "Cảnh ba hoàn tất tự động."),
                ]
                return b"FAKE_MP3_BYTES", cues

            def fake_render_fast_reel(**kwargs):
                render_calls.append(kwargs)
                kwargs["final_mp4"].write_bytes(b"FAKE_FINAL_MP4")

            fake_probe = {
                "streams": [
                    {"codec_type": "video", "width": 1080, "height": 1920},
                    {"codec_type": "audio", "codec_name": "aac"},
                ],
                "format": {"duration": "7.25"},
            }

            with mock.patch.object(make_reel, "WORK_DIR", work_dir), \
                 mock.patch.object(make_reel, "OUTBOUND_DIR", outbound_dir), \
                 mock.patch.object(make_reel, "CACHE_DIR", cache_dir), \
                 mock.patch.object(make_reel, "_synth_edge_once", side_effect=fake_edge_once), \
                 mock.patch.object(make_reel, "media_duration", return_value=7.0), \
                 mock.patch.object(make_reel, "find_bin", return_value="ffmpeg"), \
                 mock.patch.object(make_reel, "image_to_clip", side_effect=lambda src, dur, dest, preset: dest.write_bytes(b"clip")), \
                 mock.patch.object(make_reel, "ffprobe_info", return_value=fake_probe), \
                 mock.patch.object(make_reel.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
                 mock.patch("fast_renderer.render_fast_reel", side_effect=fake_render_fast_reel):
                review = make_reel.build_reel(script_file, review_only=True)
                self.assertEqual(review["stage"], "review-ready")
                self.assertEqual(len(review["scenes"]), 3)
                self.assertTrue(Path(review["subtitles"]).is_file())
                self.assertTrue((Path(review["workspace"]) / "review.json").is_file())
                self.assertFalse(outbound_dir.exists())
                self.assertEqual(render_calls, [])
                result = make_reel.build_reel(script_file)

            self.assertTrue(result["ok"])
            self.assertEqual(len(tts_calls), 1, f"Expected exact 1 TTS call for full narration, got {len(tts_calls)}")
            self.assertEqual(tts_calls[0][1], "vi-VN-NamMinhNeural")
            ws = work_dir / "workspaces" / "single-voice-test-v1"
            self.assertTrue((ws / "input" / "voice.mp3").is_file())
            self.assertTrue((ws / "input" / "voice.srt").is_file())
            self.assertFalse((ws / "input" / "voice-1.mp3").exists())
            self.assertFalse((ws / "input" / "voice-2.mp3").exists())
            self.assertFalse((ws / "input" / "voice-3.mp3").exists())
            html_txt = (ws / "index.html").read_text(encoding="utf-8")
            self.assertIn('src="input/voice.mp3"', html_txt)
            self.assertNotIn("voice-1.mp3", html_txt)
            self.assertEqual(len(render_calls), 1)
            tl = render_calls[0]["timeline"]
            self.assertEqual([t["start"] for t in tl], [0.0, 2.2, 4.4])
            self.assertAlmostEqual(sum(t["duration"] for t in tl), 7.25, places=2)

    def test_fast_renderer_uses_single_audio_stream_without_audio_concat(self):
        font = VIDEO_FACTORY_DIR / "assets" / "fonts" / "BeVietnamPro-Bold.ttf"
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            (ws / "input").mkdir(parents=True)
            for idx in range(1, 3):
                (ws / "input" / f"scene-{idx}.mp4").write_bytes(b"v")
            (ws / "input" / "voice.mp3").write_bytes(b"single-audio")
            final_mp4 = Path(tmp) / "final.mp4"
            captured = {}

            def fake_run(cmd, **_kwargs):
                if "-filter_complex" in cmd:
                    captured["cmd"] = cmd
                    final_mp4.write_bytes(b"ok")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(fast_renderer, "_detect_best_h264_encoder", return_value=["-c:v", "libx264"]), \
                 mock.patch.object(fast_renderer.subprocess, "run", side_effect=fake_run):
                fast_renderer.render_fast_reel(
                    ffmpeg="ffmpeg",
                    ws=ws,
                    timeline=[
                        {"index": 1, "scene": {"text": "Hook"}, "start": 0.0, "duration": 2.0},
                        {"index": 2, "scene": {}, "start": 2.0, "duration": 2.5},
                    ],
                    total_duration=4.5,
                    w=1080,
                    h=1920,
                    title="Demo",
                    font_bold=font,
                    final_mp4=final_mp4,
                    cues=[(0.0, 2.0, "Câu một."), (2.0, 4.2, "Câu hai.")],
                )

            cmd = captured["cmd"]
            fc = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn(str(ws / "input" / "voice.mp3"), cmd)
            self.assertNotIn("voice-1.mp3", " ".join(cmd))
            self.assertNotIn("a=1[amaster]", fc)
            self.assertIn("[2:a]apad,atrim=0:4.500", fc)

    def test_hyperframes_version_upgraded_to_0_9_106_and_bin_prefers_mjs(self):
        pkg = json.loads((VIDEO_FACTORY_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg["dependencies"]["hyperframes"], "0.9.106")
        self.assertEqual(pkg["dependencies"]["gsap"], "3.15.1")
        self.assertEqual(pkg["scripts"]["check"], "hyperframes check")
        self.assertEqual(pkg["scripts"]["dev"], "hyperframes preview")

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            mjs = fake_root / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
            mjs.parent.mkdir(parents=True)
            mjs.write_text("", encoding="utf-8")
            with mock.patch.object(make_reel, "ROOT", fake_root), \
                 mock.patch.object(make_reel, "find_bin", side_effect=lambda name: name):
                self.assertEqual(make_reel.hyperframes_bin(), ["node", str(mjs)])

            mjs.unlink()
            with mock.patch.object(make_reel, "ROOT", fake_root), \
                 mock.patch.object(make_reel, "find_bin", side_effect=lambda name: name):
                self.assertEqual(make_reel.hyperframes_bin(), ["npx", "--yes", "hyperframes@0.9.106"])

    def test_pro_composition_builds_word_captions_transitions_ducking_and_lower_third(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "ws"
            (ws / "input").mkdir(parents=True)
            (ws / "assets" / "sfx").mkdir(parents=True)
            (ws / "input" / "voice.mp3").write_bytes(b"mp3")
            bgm = ws / "input" / "bgm.wav"
            bgm.write_bytes(b"wav" * 500)
            pop = ws / "assets" / "sfx" / "pop.mp3"
            whoosh = ws / "assets" / "sfx" / "whoosh-short.mp3"
            pop.write_bytes(b"sfx")
            whoosh.write_bytes(b"sfx")
            for idx in (1, 2):
                (ws / "input" / f"scene-{idx}.mp4").write_bytes(b"mp4")

            cues = [(0.15, 1.8, "Trợ lý AI siêu nhanh."), (1.9, 3.6, "Tạo video như editor.")]
            words = make_reel._derive_word_cues_from_phrases(cues)
            tl = [
                {"index": 1, "scene": {"text": "Bí quyết AI", "lower_third": {"title": "Em Trợ Lý", "subtitle": "Tự động 100%"}}, "start": 0.0, "duration": 1.9},
                {"index": 2, "scene": {"stat": {"value": "3x", "label": "Nhanh hơn"}, "transition": "slide_left"}, "start": 1.9, "duration": 1.9},
            ]
            sfx_ev = make_reel._build_pro_composition(
                ws=ws,
                script={"tag": "MẸO HAY", "show_chapters": True},
                timeline=tl,
                total_duration=3.8,
                audio_dur=3.6,
                cues=cues,
                word_cues=words,
                credits={1: "", 2: ""},
                aspect="9:16",
                w=1080,
                h=1920,
                title="Bí quyết AI",
                brand_logo=None,
                bgm_wav=bgm,
                sfx_assets={"pop.mp3": pop, "whoosh-short.mp3": whoosh},
            )
            html_txt = (ws / "index.html").read_text(encoding="utf-8")
            css_txt = (ws / "styles.css").read_text(encoding="utf-8")
            self.assertIn('data-motion-blur="on"', html_txt)
            self.assertIn('id="audio-bgm"', html_txt)
            self.assertIn("data-automation=", html_txt)
            self.assertIn("data-fx-chain=", html_txt)
            self.assertIn('id="sfx-hook"', html_txt)
            self.assertIn('id="sfx-cut-2"', html_txt)
            self.assertIn('id="lt-1"', html_txt)
            self.assertIn('id="stat-2"', html_txt)
            self.assertIn('id="sub-0-w-0"', html_txt)
            self.assertIn('data-track-index="0"', html_txt)
            self.assertIn('data-track-index="1"', html_txt)
            self.assertNotIn("__WIDTH__", css_txt)
            self.assertEqual(len(sfx_ev), 2)

            # Also verify enhanced fast_renderer uses xfade + sidechain BGM ducking + lower-third when extra audio passed
            final_mp4 = tmp_path / "fast.mp4"
            captured = {}

            def fake_run(cmd, **_kwargs):
                if "-filter_complex" in cmd:
                    captured["cmd"] = cmd
                    final_mp4.write_bytes(b"ok")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(fast_renderer, "_detect_best_h264_encoder", return_value=["-c:v", "libx264"]), \
                 mock.patch.object(fast_renderer.subprocess, "run", side_effect=fake_run):
                fast_renderer.render_fast_reel(
                    ffmpeg="ffmpeg",
                    ws=ws,
                    timeline=tl,
                    total_duration=3.8,
                    w=1080,
                    h=1920,
                    title="Bí quyết AI",
                    font_bold=VIDEO_FACTORY_DIR / "assets" / "fonts" / "BeVietnamPro-Bold.ttf",
                    final_mp4=final_mp4,
                    cues=cues,
                    word_cues=words,
                    bgm_path=bgm,
                    sfx_events=sfx_ev,
                    tag_text="MẸO HAY",
                )
            fc = captured["cmd"][captured["cmd"].index("-filter_complex") + 1]
            self.assertIn("xfade=transition=", fc)
            self.assertIn("sidechaincompress=", fc)
            self.assertIn("adelay=", fc)

    def test_user_self_recorded_video_priority_and_progressive_slicing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            oc_dir = tmp_path / "openclaw"
            inbound = oc_dir / "media" / "inbound"
            inbound.mkdir(parents=True)
            user_clip = inbound / "tg_self_recorded.mp4"
            user_clip.write_bytes(b"0" * 16384)

            unified_ctx = oc_dir / "unified-app-context.json"
            unified_ctx.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "sessions": {
                            "emtroly:6980864856": {
                                "clips": [{"path": str(user_clip), "expires": 9999999999999}],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch.object(make_reel, "OPENCLAW_DIR", oc_dir), mock.patch.object(
                make_reel.Path, "home", return_value=tmp_path
            ):
                found = make_reel.discover_recent_telegram_videos()
                self.assertEqual(found, [str(user_clip.resolve())])

            scenes = [
                {"voice": "Câu một mở đầu.", "image_prompt": "AI prompt 1"},
                {"voice": "Câu hai triển khai.", "image_prompt": "AI prompt 2"},
                {"voice": "Câu ba minh họa AI riêng.", "image_prompt": "AI prompt 3", "use_ai_broll": True},
                {"voice": "Câu bốn kết luận.", "image_prompt": "AI prompt 4"},
            ]
            script = {"source_videos": [str(user_clip)], "scenes": scenes}
            prioritized = make_reel._apply_user_video_priority_to_scenes(script, scenes)
            self.assertEqual(prioritized, [user_clip.resolve()])
            self.assertEqual(scenes[0]["video"], str(user_clip.resolve()))
            self.assertEqual(scenes[1]["video"], str(user_clip.resolve()))
            self.assertNotIn("video", scenes[2])
            self.assertEqual(scenes[3]["video"], str(user_clip.resolve()))

            timeline = [
                {"index": 1, "start": 0.0, "duration": 4.0, "scene": scenes[0]},
                {"index": 2, "start": 4.0, "duration": 4.0, "scene": scenes[1]},
                {"index": 3, "start": 8.0, "duration": 4.0, "scene": scenes[2]},
                {"index": 4, "start": 12.0, "duration": 4.0, "scene": scenes[3]},
            ]
            with mock.patch.object(
                make_reel, "_probe_video_geometry", return_value={"width": 1080, "height": 1920, "duration": 20.0, "has_audio": True}
            ):
                offsets = make_reel._plan_local_video_slices(timeline)
            self.assertLess(offsets[1], offsets[2])
            self.assertLess(offsets[2], offsets[4])
            self.assertNotIn(3, offsets)

    def test_cross_machine_portable_toolchain_hyperframes_env_and_pro_skill_bundle(self):
        repo_root = VIDEO_FACTORY_DIR.parents[2]
        self.assertTrue((repo_root / "native/skills/xuong-video-ai-pro/SKILL.md").is_file())
        self.assertTrue((repo_root / "modules/video-factory-member/skills/xuong-video-ai-pro/SKILL.md").is_file())
        self.assertTrue((repo_root / "native/skills/xuong-video-ai-pro/examples/script-20s-template.json").is_file())
        skill_map = json.loads((repo_root / "native/module-skills.json").read_text(encoding="utf-8"))
        self.assertIn("xuong-video-ai-pro", skill_map.get("video-factory-member", []))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            node_dir = tmp_path / "MemberInstaller" / "dependencies" / "node-v22.14.0-win-x64"
            wg_ff_dir = (
                tmp_path
                / "Microsoft"
                / "WinGet"
                / "Packages"
                / "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
                / "ffmpeg-9.1-full_build"
                / "bin"
            )
            node_dir.mkdir(parents=True)
            wg_ff_dir.mkdir(parents=True)
            node_exe = node_dir / ("node.exe" if os.name == "nt" else "node")
            ff_exe = wg_ff_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            node_exe.write_bytes(b"")
            ff_exe.write_bytes(b"")

            with mock.patch.object(make_reel.shutil, "which", return_value=None), mock.patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": str(tmp_path),
                    "TOKEN_CODEX_API_KEY": "sk-secret-must-not-leak-to-browser",
                },
            ):
                if os.name == "nt":
                    self.assertEqual(make_reel.find_bin("node"), str(node_exe))
                    self.assertEqual(make_reel.find_bin("ffmpeg"), str(ff_exe))
                env_out = make_reel._hyperframes_env(str(ff_exe), [str(node_exe), "cli.js"])
                self.assertIn(str(wg_ff_dir), env_out["PATH"])
                self.assertIn(str(node_dir), env_out["PATH"])
                self.assertEqual(env_out["DO_NOT_TRACK"], "1")
                self.assertNotIn("TOKEN_CODEX_API_KEY", env_out)

    def test_self_recorded_video_preserves_natural_brightness_in_pro_and_fast_engines(self):
        make_reel_src = (VIDEO_FACTORY_DIR / "make_reel.py").read_text(encoding="utf-8")
        self.assertNotIn("eq=contrast=1.04", make_reel_src)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "ws"
            (ws / "input").mkdir(parents=True)
            (ws / "assets").mkdir(parents=True)
            (ws / "input" / "voice.mp3").write_bytes(b"mp3")
            for idx in (1, 2):
                (ws / "input" / f"scene-{idx}.mp4").write_bytes(b"mp4")

            cues = [(0.1, 1.8, "Video tự quay giữ nguyên độ sáng."), (1.9, 3.6, "Không bao giờ làm tối màu.")]
            words = make_reel._derive_word_cues_from_phrases(cues)
            tl_user = [
                {"index": 1, "scene": {"video": str(tmp_path / "user_clip.mp4"), "text": "Video Thật"}, "start": 0.0, "duration": 1.9},
                {"index": 2, "scene": {"video": str(tmp_path / "user_clip.mp4")}, "start": 1.9, "duration": 1.9},
            ]
            make_reel._build_pro_composition(
                ws=ws,
                script={"tag": "THỰC TẾ"},
                timeline=tl_user,
                total_duration=3.8,
                audio_dur=3.6,
                cues=cues,
                word_cues=words,
                credits={1: "", 2: ""},
                aspect="9:16",
                w=1080,
                h=1920,
                title="Video tự quay",
                brand_logo=None,
                bgm_wav=None,
                sfx_assets={},
            )
            html_user = (ws / "index.html").read_text(encoding="utf-8")
            css_user = (ws / "styles.css").read_text(encoding="utf-8")
            self.assertIn('data-natural-video="1"', html_user)
            self.assertNotIn('<div class="scrim-top"></div>', html_user)
            self.assertNotIn('<div class="scrim-bottom"></div>', html_user)
            self.assertNotIn('<div class="vignette-layer"></div>', html_user)
            self.assertIn('#root[data-natural-video="1"] .scrim-top', css_user)

            # Fast renderer must also omit scrim.png overlay on self-recorded video scenes
            final_mp4 = tmp_path / "fast_user.mp4"
            captured = {}

            def fake_run(cmd, **_kwargs):
                if "-filter_complex" in cmd:
                    captured["cmd"] = cmd
                    final_mp4.write_bytes(b"ok")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.object(fast_renderer, "_detect_best_h264_encoder", return_value=["-c:v", "libx264"]),
                mock.patch.object(fast_renderer.subprocess, "run", side_effect=fake_run),
            ):
                fast_renderer.render_fast_reel(
                    ffmpeg="ffmpeg",
                    ws=ws,
                    timeline=tl_user,
                    total_duration=3.8,
                    w=1080,
                    h=1920,
                    title="Video tự quay",
                    font_bold=VIDEO_FACTORY_DIR / "assets" / "fonts" / "BeVietnamPro-Bold.ttf",
                    final_mp4=final_mp4,
                    cues=cues,
                    word_cues=words,
                )
            self.assertFalse((ws / "overlays" / "scrim.png").exists())
            self.assertNotIn("scrim.png", " ".join(captured["cmd"]))


if __name__ == "__main__":
    unittest.main()

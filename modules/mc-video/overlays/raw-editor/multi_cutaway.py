"""Build multi-scene 1080x1920 broadcast cutaway cards and seamless karaoke captions."""
from html import escape
import json
from pathlib import Path
import shutil
import tempfile
import textwrap
import wave

import pipeline as edit
from typography import FONT_CSS, FONT_FILE

BG_DIR = edit.HERE / "assets" / "cutaway_backgrounds"


_DANGLING_TAIL_WORDS = {
    "từ", "của", "và", "với", "cho", "để", "trong", "tại", "bằng",
    "khi", "nhưng", "hoặc", "về", "là", "một", "các", "những", "hay", "mà",
}


def short_badge(text: str, max_words: int = 8, max_chars: int = 44) -> str:
    """Keep overlay pills concise without chopping mid-compound or leaving dangling prepositions."""
    words = [w for w in str(text or "").strip().rstrip(".!?…,:;").split() if w]
    picked = []
    truncated = False
    for idx, w in enumerate(words):
        if idx >= max_words:
            truncated = True
            break
        candidate = " ".join([*picked, w])
        if len(candidate) > max_chars and picked:
            truncated = True
            break
        picked.append(w)
    while truncated and len(picked) > 3 and picked[-1].lower().strip(",;:") in _DANGLING_TAIL_WORDS:
        picked.pop()
    return " ".join(picked)


def build_seamless_captions(voice_wav: Path, lines: list[str], cuts: list[list[float]], duration: float) -> list[dict]:
    """Split spoken sentences at natural acoustic energy dips and attach wordStarts."""
    try:
        import numpy as np
        with wave.open(str(voice_wav), "rb") as wf:
            sr = wf.getframerate()
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        sr, pcm = 16000, None

    def find_split(t0: float, t1: float, ratio: float) -> float:
        center = t0 + (t1 - t0) * ratio
        if pcm is None:
            return round(center, 3)
        lo, hi = max(t0 + 0.32, center - 0.30), min(t1 - 0.32, center + 0.30)
        if hi <= lo:
            return round(center, 3)
        win = max(1, int(0.04 * sr))
        step = max(1, int(0.01 * sr))
        best_t, best_e = center, 1e9
        for s in range(int(lo * sr), int(hi * sr), step):
            chunk = pcm[max(0, s - win // 2): min(len(pcm), s + win // 2)]
            e = float((chunk * chunk).mean()) if len(chunk) else 0.0
            if e < best_e:
                best_e, best_t = e, s / sr
        return round(best_t, 3)

    def word_starts(t0: float, t1: float, text: str) -> list[float]:
        words = text.split()
        if not words:
            return []
        weights = [max(1.0, len(w.strip(".,!?;:()\"'“”")) ** 0.65) for w in words]
        total_w = sum(weights)
        span = max(0.04, t1 - t0 - 0.07)
        starts, acc = [], 0.0
        for w in weights:
            starts.append(round(min(max(0.0, t1 - t0 - 0.01), acc), 3))
            acc += span * (w / total_w)
        return starts

    def split_phrase_recursive(t0: float, t1: float, phrase_words: list[str], out_list: list[dict]) -> None:
        text_str = " ".join(phrase_words).strip()
        if not text_str:
            return
        if len(phrase_words) <= 5 or (t1 - t0) < 0.95:
            out_list.append({"start": round(t0, 3), "end": round(t1, 3), "text": text_str, "wordStarts": word_starts(t0, t1, text_str)})
            return
        target = 4 if len(phrase_words) <= 8 else 5
        best_idx = min(len(phrase_words) - 2, max(2, target))
        for cand in range(max(2, target - 1), min(len(phrase_words) - 1, target + 2)):
            if phrase_words[cand - 1].endswith((",", ";", ":", "?", "!", ".")):
                best_idx = cand
                break
        left_words = phrase_words[:best_idx]
        right_words = phrase_words[best_idx:]
        char_ratio = sum(len(w) for w in left_words) / max(1, sum(len(w) for w in phrase_words))
        mid_t = find_split(t0, t1, char_ratio)
        if mid_t - t0 >= 0.16 and t1 - mid_t >= 0.16:
            split_phrase_recursive(t0, mid_t, left_words, out_list)
            split_phrase_recursive(mid_t, t1, right_words, out_list)
        else:
            out_list.append({"start": round(t0, 3), "end": round(t1, 3), "text": text_str, "wordStarts": word_starts(t0, t1, text_str)})

    captions = []
    for idx, (line, (raw_a, raw_b)) in enumerate(zip(lines, cuts)):
        a = round(max(0.0, float(raw_a)), 3)
        b = round(min(duration, float(raw_b)), 3)
        if b - a < 0.05:
            continue
        next_a = float(cuts[idx + 1][0]) if idx + 1 < len(cuts) else duration
        b_hold = round(min(duration, max(b, min(next_a - 0.04, b + 0.14))), 3)
        words = [w for w in line.split() if w]
        split_phrase_recursive(a, b_hold, words, captions)
    return captions


def select_backgrounds(count: int) -> list[Path]:
    # Intentionally exclude bg_lifestyle.jpg so cutaway cards never display a second competing human face.
    order = ["bg_workflow.jpg", "bg_command.jpg", "bg_media.jpg"]
    available = [BG_DIR / name for name in order if (BG_DIR / name).is_file()]
    if not available:
        available = [p for p in (sorted(BG_DIR.glob("*.jpg")) + sorted(BG_DIR.glob("*.png"))) if "lifestyle" not in p.name.lower()]
    if not available:
        return []
    return [available[i % len(available)] for i in range(count)]


def render_cutaway_cards(project_dir: Path, project: dict, specs: list[dict], accent: str = "#7DE7FF") -> list[dict]:
    """Render 1080x1920 Studio Broadcast glassmorphic cutaway scene PNGs via HyperFrames snapshot."""
    if not specs:
        return []
    gsap = edit.HERE / "node_modules" / "gsap" / "dist" / "gsap.min.js"
    cli, env = edit.hyperframes()

    with tempfile.TemporaryDirectory(prefix="pbai-cards-", ignore_cleanup_errors=True) as tmp:
        stage = Path(tmp)
        (stage / "fonts").mkdir(parents=True, exist_ok=True)
        for f in (FONT_CSS, FONT_FILE):
            shutil.copyfile(f, stage / "fonts" / f.name)
        shutil.copyfile(gsap, stage / "gsap.min.js")

        slides_html = []
        tl_js = []
        times = []
        for idx, spec in enumerate(specs):
            tag_txt = escape(str(spec.get("tag") or f"ĐIỂM CHÍNH 0{idx + 1}")[:38])
            head_txt = escape(str(spec.get("headline") or "")[:64])
            items = [str(x).strip()[:52] for x in (spec.get("items") or []) if str(x).strip()][:3]
            if len(items) == 2:
                body_html = (
                    f'<div class="flow">'
                    f'<div class="box"><div class="box-kicker">BƯỚC 01</div><div class="box-val">{escape(items[0])}</div></div>'
                    f'<div class="arrow">→</div>'
                    f'<div class="box active"><div class="box-kicker">KẾT QUẢ</div><div class="box-val">{escape(items[1])}</div></div>'
                    f'</div>'
                )
            else:
                rows = "".join(
                    f'<div class="row-pill"><span class="step-num">0{r_idx}</span><span class="row-txt">{escape(it)}</span></div>'
                    for r_idx, it in enumerate((items or [head_txt]), 1)
                )
                body_html = f'<div class="rows">{rows}</div>'

            slides_html.append(
                f'<div id="s{idx}" class="slide clip" data-start="{idx}" data-duration="1" data-track-index="{idx}">'
                f'<div class="mesh-bg"></div><div class="grid-lines"></div><div class="orb-top"></div><div class="orb-pip"></div>'
                f'<div class="card">'
                f'<div class="card-glow"></div>'
                f'<div class="tag"><span class="dot"></span>{tag_txt}</div>'
                f'<div class="headline">{head_txt}</div>'
                f'{body_html}'
                f'</div>'
                f'<div class="pip-halo"></div>'
                f'</div>'
            )
            for j in range(len(specs)):
                tl_js.append(f'tl.set("#s{j}",{{opacity:{1 if j == idx else 0}}},{idx});')
            times.append(f"{idx + 0.5:.1f}")

        html = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<link rel="stylesheet" href="fonts/be-vietnam-pro.css">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{background:#050B16;font-family:"Be Vietnam Pro",sans-serif;font-weight:600;font-synthesis:none}}
#stage{{position:relative;width:1080px;height:1920px;overflow:hidden;background:#050B16;color:#F8FAFC;--acc:{escape(accent)}}}
.slide{{position:absolute;inset:0;width:1080px;height:1920px}}
.mesh-bg{{position:absolute;inset:0;background:radial-gradient(circle at 18% 16%, rgba(34,211,238,0.22) 0%, transparent 48%),radial-gradient(circle at 84% 26%, rgba(255,216,77,0.14) 0%, transparent 44%),radial-gradient(circle at 50% 66%, rgba(56,189,248,0.18) 0%, transparent 52%),linear-gradient(180deg,#061020 0%,#09172B 52%,#050C18 100%)}}
.grid-lines{{position:absolute;inset:0;background-image:linear-gradient(rgba(148,163,184,0.06) 1px,transparent 1px),linear-gradient(90deg,rgba(148,163,184,0.06) 1px,transparent 1px);background-size:72px 72px;mask-image:radial-gradient(ellipse at center,black 35%,transparent 88%);-webkit-mask-image:radial-gradient(ellipse at center,black 35%,transparent 88%)}}
.orb-top{{position:absolute;top:90px;right:-80px;width:420px;height:420px;border-radius:50%;background:radial-gradient(circle,rgba(125,231,255,0.20) 0%,transparent 70%)}}
.orb-pip{{position:absolute;top:790px;left:50%;transform:translateX(-50%);width:660px;height:660px;border-radius:50%;background:radial-gradient(circle,rgba(34,211,238,0.18) 0%,rgba(255,216,77,0.07) 42%,transparent 70%)}}
.card{{position:absolute;top:158px;left:56px;right:56px;padding:34px 38px 36px;border-radius:32px;background:linear-gradient(145deg,rgba(8,19,38,0.92) 0%,rgba(14,28,50,0.84) 100%);border:1.5px solid rgba(125,231,255,0.42);box-shadow:0 28px 68px rgba(2,6,16,0.62),inset 0 1px 0 rgba(255,255,255,0.20);overflow:hidden}}
.card-glow{{position:absolute;top:0;left:14%;right:14%;height:3.5px;background:linear-gradient(90deg,transparent,#22D3EE 25%,#FFD84D 52%,#A78BFA 78%,transparent)}}
.tag{{display:inline-flex;align-items:center;gap:10px;padding:8px 20px;border-radius:999px;background:linear-gradient(90deg,rgba(6,182,212,0.26),rgba(59,130,246,0.24));border:1.5px solid rgba(125,231,255,0.48);color:#F0F9FF;font-size:22px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;margin-bottom:18px}}
.dot{{width:10px;height:10px;border-radius:50%;background:#FFD84D;box-shadow:0 0 12px #FFD84D}}
.headline{{font-size:41px;font-weight:700;line-height:1.22;letter-spacing:-0.015em;color:#FFFFFF;margin-bottom:24px;text-wrap:balance}}
.flow{{display:flex;align-items:stretch;gap:16px}}
.box{{flex:1;padding:20px 22px;border-radius:22px;background:rgba(255,255,255,0.06);border:1.5px solid rgba(255,255,255,0.14);display:flex;flex-direction:column;justify-content:center}}
.box.active{{background:linear-gradient(135deg,rgba(34,211,238,0.18),rgba(255,216,77,0.10));border-color:rgba(125,231,255,0.58)}}
.box-kicker{{font-size:17px;letter-spacing:.08em;color:#7DE7FF;margin-bottom:6px;text-transform:uppercase}}
.box.active .box-kicker{{color:#FFD84D}}
.box-val{{font-size:27px;line-height:1.28;color:#F8FAFC;text-wrap:balance}}
.arrow{{width:52px;height:52px;align-self:center;border-radius:50%;flex-shrink:0;display:flex;align-items:center;justify-content:center;background:linear-gradient(135deg,#22D3EE,#FFD84D);color:#061220;font-size:28px;font-weight:700;box-shadow:0 8px 22px rgba(34,211,238,0.35)}}
.rows{{display:flex;flex-direction:column;gap:13px}}
.row-pill{{display:flex;align-items:center;gap:16px;padding:15px 20px;border-radius:20px;background:rgba(255,255,255,0.065);border:1.5px solid rgba(125,231,255,0.24)}}
.step-num{{width:42px;height:42px;border-radius:13px;background:linear-gradient(135deg,rgba(34,211,238,0.28),rgba(59,130,246,0.28));border:1px solid rgba(125,231,255,0.55);color:#FFD84D;font-size:21px;font-weight:700;display:flex;align-items:center;justify-content:center;flex-shrink:0}}
.row-txt{{font-size:27px;color:#F8FAFC;line-height:1.26;text-wrap:pretty}}
.pip-halo{{position:absolute;top:796px;left:50%;transform:translateX(-50%);width:518px;height:628px;border-radius:38px;border:1.5px dashed rgba(125,231,255,0.22);background:rgba(8,18,34,0.36)}}
</style></head><body>
<div id="stage" data-composition-id="cards" data-start="0" data-duration="{len(specs)}" data-width="1080" data-height="1920" data-fps="30">
{"".join(slides_html)}
</div>
<script src="gsap.min.js"></script>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{paused:true}});
{"".join(tl_js)}
tl.to({{}},{{duration:{len(specs)}}},0);
window.__timelines.cards = tl;
</script></body></html>"""
        (stage / "index.html").write_text(html, encoding="utf-8")
        out_dir = stage / "snaps"
        raw_json = edit.run(
            [*cli, "snapshot", str(stage), "--at", ",".join(times), "--no-end", "--keep", "-o", str(out_dir), "--json"],
            cwd=stage,
            env=env,
            timeout=120,
        )
        # Parse trailing JSON object from hyperframes output
        brace = raw_json.find("{")
        parsed = json.loads(raw_json[brace:]) if brace >= 0 else {}
        frames = parsed.get("frames", [])
        created_assets = []
        for idx, frame_info in enumerate(frames):
            snap_path = Path(frame_info["path"])
            if snap_path.is_file():
                asset = edit.add_asset(project_dir, snap_path, f"Minh họa {idx + 1} · {specs[idx].get('headline', '')[:40]}", ".png")
                project["assets"].append(asset)
                created_assets.append(asset)
        return created_assets


def build_alternating_cutaways(project_dir: Path, project: dict, cues: list[tuple[int, dict]], duration: float, visual: dict) -> tuple[list[dict], list[dict]]:
    """Alternate Presenter <-> Full-frame Cutaway across spoken sentences, with hidden 2-camera zooms."""
    if len(cues) < 3:
        return [], []
    # Pick odd cue indices strictly between opening hook (0) and closing line (len-1)
    cut_indices = [1] if len(cues) == 3 else [i for i in range(1, len(cues) - 1, 2)][:3]
    if not cut_indices:
        return [], []

    raw_cards = visual.get("cutaways") if isinstance(visual.get("cutaways"), list) else []
    specs = []
    for pos, cue_pos in enumerate(cut_indices):
        _, cue = cues[cue_pos]
        card = raw_cards[pos] if pos < len(raw_cards) and isinstance(raw_cards[pos], dict) else {}
        text_clean = cue["text"].strip(" .,!?;:")
        words = text_clean.split()
        default_head = " ".join(words[:7]) if len(words) > 7 else text_clean
        chunks = [c.strip(" .,!?;:") for c in textwrap.wrap(text_clean, 34, break_long_words=False)[:2] if c.strip()]
        specs.append({
            "tag": card.get("tag") or f"ĐIỂM CHÍNH 0{pos + 1}",
            "headline": card.get("headline") or default_head,
            "items": card.get("items") if isinstance(card.get("items"), list) and len(card.get("items")) >= 2 else chunks,
        })

    assets = render_cutaway_cards(project_dir, project, specs, accent=visual.get("accent", "#7DE7FF"))
    if not assets:
        return [], []

    brolls = []
    for asset, cue_pos in zip(assets, cut_indices):
        prev_end = cues[cue_pos - 1][1]["end"]
        cur_start = cues[cue_pos][1]["start"]
        cur_end = cues[cue_pos][1]["end"]
        next_start = cues[cue_pos + 1][1]["start"]
        start = round((prev_end + cur_start) / 2, 3)
        end = round(min(duration - 0.8, (cur_end + next_start) / 2), 3)
        if end - start >= 0.9:
            brolls.append({"asset": asset["id"], "start": start, "end": end})

    # Place hidden 2-camera closeup cuts ("mode": "cut") on alternate MC return shots
    zooms = []
    for idx, pos in enumerate(range(2, len(cues), 4)):
        mc_cue = cues[pos][1]
        prev_broll = next((b for b in reversed(brolls) if b["end"] <= mc_cue["start"] + 0.25), None)
        next_broll = next((b for b in brolls if b["start"] >= mc_cue["end"] - 0.25), None)
        z_start = round(prev_broll["end"] - 0.25, 3) if prev_broll else round(mc_cue["start"], 3)
        z_end = round(next_broll["start"] + 0.25, 3) if next_broll else duration
        if z_end - z_start >= 1.2 and not any(z["end"] > z_start and z["start"] < z_end for z in zooms):
            zooms.append({"start": max(0.0, z_start), "end": min(duration, z_end), "scale": 1.07 if idx == 0 else 1.08, "mode": "cut"})

    return brolls, zooms

"""Turn an editable source-clock project into a verified vertical MP4."""
from html import escape
from fractions import Fraction
from array import array
import math
import os
from pathlib import Path
import random
import shutil
import tempfile
import uuid
import wave

from pipeline import FPS, HERE, hyperframes, load, probe, run, tool, write_json
from social_video import STYLE, TEMPLATE, visual_plan
from typography import FONT_CSS, FONT_FILE, ILLUSTRATION_FILE, embed_illustration_font

SOCIAL_CSS = HERE / "templates" / "social-talking-head.css"


def frame(t):
    return round(t * FPS)


def edit_map(p):
    at, spans = 0, []
    for row in p["segments"]:
        if row["keep"]:
            a, b = frame(row["start"]), frame(row["end"])
            if spans and spans[-1][1] == a:
                spans[-1] = (spans[-1][0], b, spans[-1][2])
            else:
                spans.append((a, b, at))
            at += b - a
    return spans, at


def map_rows(rows, spans):
    for row in rows:
        for a, b, out in spans:
            start, end = max(a, frame(row["start"])), min(b, frame(row["end"]))
            if end > start:
                yield row, (out + start - a) / FPS, (end - start) / FPS, (start - frame(row["start"])) / FPS


def graph_args(ffmpeg, out, name, graph):
    if os.name != "nt" or len(graph) <= 24000:
        return ["-filter_complex", graph]
    # The command line on Windows cannot hold large edit graphs.
    (out/name).write_text(graph, encoding="ascii")
    help_text = run([ffmpeg, "-hide_banner", "-h", "full"])
    opt = "-filter_complex_script" if "-filter_complex_script" in help_text else "-/filter_complex"
    return [opt, name]


def materialize(d, out, spans, *, clean=False, copy_video=False):
    ffmpeg = tool("ffmpeg")
    cleanup = (
        "highpass=f=80,lowpass=f=14000,afftdn=nr=12:nf=-35:tn=1,"
        "equalizer=f=3100:width_type=q:width=1.1:g=2.0,"
        "acompressor=threshold=-21dB:ratio=2.5:attack=5:release=150:makeup=1.4"
    ) if clean else "anull"
    if copy_video:
        seconds = spans[0][1] / FPS
        run([ffmpeg, "-y", "-v", "error", "-nostdin", "-i", str(d/"source.mp4"),
             "-map", "0:V:0", "-an", "-c:v", "copy", "video.mp4",
             "-map", "0:a:0", "-vn", "-af",
             f"{cleanup},atrim=end={seconds:.9f},asetpts=PTS-STARTPTS,apad=whole_dur={seconds:.9f}",
             "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", "voice.wav"], cwd=out)
        return
    # Trim the original voice at the exact same frames as the video.
    count = len(spans)
    filters = []
    if clean:
        tracks = "".join(f"[original{i}]" for i in range(count))
        filters.append(f"[0:a]{cleanup},asplit={count}{tracks}" if count>1 else f"[0:a]{cleanup}{tracks}")
    for i, (a, b, _) in enumerate(spans):
        start, end = a/FPS, b/FPS
        length = end-start
        # Ease only real splice edges (around 10 ms); neither the audio nor
        # the caption clock gets shorter.
        fade = (",afade=t=in:d=0.010" if i else "")
        fade += (f",afade=t=out:st={length-.01:.9f}:d=0.010" if i+1 < count else "")
        voice = f"[original{i}]" if clean else "[0:a]"
        filters += [f"[0:v]trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS[v{i}]",
                    f"{voice}atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS{fade},apad=whole_dur={(b-a)/FPS:.9f}[a{i}]"]
    filters.append("".join(f"[v{i}][a{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=1[video][voice]")
    graph = ";\n".join(filters)
    # Keep the video element muted in HyperFrames and provide its synchronized
    # voice as a separate WAV track. This avoids relying on browser audio
    # autoplay while preserving the exact same cut points for both streams.
    run([ffmpeg, "-y", "-v", "error", "-nostdin", "-i", str(d/"source.mp4"),
         *graph_args(ffmpeg, out, "cut.ffmpeg", graph), "-map", "[video]", "-an",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
         "-fps_mode", "cfr", "-r", str(FPS), "-movflags", "+faststart", "video.mp4",
         "-map", "[voice]", "-vn", "-c:a", "pcm_s16le",
         "-ar", "48000", "-ac", "2", "voice.wav"], cwd=out)


def mix_presenter(d, out, speaker, asset, spans):
    if not speaker or not speaker["voice"]:
        return
    slices = []
    for _, start, length, offset in map_rows([speaker], spans):
        length = min(length, asset["audioDuration"]-offset)
        if length >= 1/FPS:
            slices.append((start, length, offset))
    if not slices:
        return
    duck = "+".join(f"between(t,{s:.6f},{s+l:.6f})" for s, l, _ in slices)
    filters = [f"[0:a]volume=0.25:enable='{duck}'[main]"]
    for i, (s, l, offset) in enumerate(slices):
        filters.append(f"[1:a]atrim=start={offset:.6f}:duration={l:.6f},asetpts=PTS-STARTPTS,"
                       f"aresample=48000,adelay={round(s*48000)}S:all=1[p{i}]")
    filters.append("[main]" + "".join(f"[p{i}]" for i in range(len(slices)))
                   + f"amix=inputs={len(slices)+1}:duration=first:normalize=0,alimiter=limit=0.96:latency=true[out]")
    ffmpeg = tool("ffmpeg")
    run([ffmpeg, "-v", "error", "-nostdin", "-i", "voice.wav", "-i", str(d/asset["file"]),
         *graph_args(ffmpeg, out, "mix.ffmpeg", ";".join(filters)), "-map", "[out]", "-c:a", "pcm_s16le",
         "-ar", "48000", "-ac", "2", "mix.wav"], cwd=out)
    (out/"mix.wav").replace(out/"voice.wav")


def sound_hits(p, spans):
    cfg = TEMPLATE["sound"]
    candidates = [(start, 0, "whoosh") for _, start, _, offset in map_rows(p["brolls"], spans) if not offset]
    candidates += [(start, 1 if row.get("mode") == "takeaway" else 2, "pop")
                   for row, start, _, offset in map_rows(p["graphics"], spans) if not offset]
    chosen = []
    for at, _, kind in sorted(candidates, key=lambda row: (row[1], row[0])):
        if at >= 1.0 and all(abs(at-t) >= cfg["minGap"] for t, _ in chosen):
            chosen.append((at, kind))
            if len(chosen) >= cfg["maxHits"]:
                break
    return sorted(chosen)


def _synthesize_warm_bgm_wav(dest_wav: Path, duration: float, rate: int = 48000) -> None:
    """Synthesize a warm 4-chord harmonic studio pad (Fmaj9 -> G6 -> Em7 -> Am9) with stereo shimmer."""
    dur_s = max(2.5, float(duration))
    total_samples = max(1, int(round(dur_s * rate)))
    chords = (
        (174.61, 220.00, 261.63, 329.63, 392.00),
        (196.00, 246.94, 293.66, 329.63, 392.00),
        (164.81, 196.00, 246.94, 293.66, 392.00),
        (220.00, 261.63, 329.63, 392.00, 493.88),
    )
    bar_s = 2.6
    two_pi = 2.0 * math.pi
    fade_in_s = 0.55
    fade_out_s = min(1.0, dur_s * 0.25)
    buf = array("h", [0]) * (total_samples * 2)
    for n in range(total_samples):
        t = n / rate
        pos = t / bar_s
        idx0 = int(pos) % len(chords)
        idx1 = (idx0 + 1) % len(chords)
        frac = pos - int(pos)
        xfade = 0.5 - 0.5 * math.cos(math.pi * max(0.0, (frac - 0.72) / 0.28)) if frac > 0.72 else 0.0
        c0, c1 = chords[idx0], chords[idx1]
        pulse = 0.86 + 0.14 * math.sin(two_pi * (t / (bar_s * 0.5)))
        l_val = 0.0
        r_val = 0.0
        for v_i, (f0, f1) in enumerate(zip(c0, c1)):
            w_v = 0.30 if v_i == 0 else (0.20 if v_i < 3 else 0.14)
            det = 1.0 + (v_i - 2) * 0.0012
            s0_l = math.sin(two_pi * f0 * t)
            s0_r = math.sin(two_pi * f0 * det * t + 0.35 * v_i)
            if xfade > 0.0:
                s1_l = math.sin(two_pi * f1 * t)
                s1_r = math.sin(two_pi * f1 * det * t + 0.35 * v_i)
                l_val += w_v * ((1.0 - xfade) * s0_l + xfade * s1_l)
                r_val += w_v * ((1.0 - xfade) * s0_r + xfade * s1_r)
            else:
                l_val += w_v * s0_l
                r_val += w_v * s0_r
        env = pulse * 0.068
        if t < fade_in_s:
            env *= t / fade_in_s
        if dur_s - t < fade_out_s:
            env *= max(0.0, (dur_s - t) / fade_out_s)
        buf[2 * n] = max(-32767, min(32767, int(round(l_val * env * 32767))))
        buf[2 * n + 1] = max(-32767, min(32767, int(round(r_val * env * 32767))))
    with wave.open(str(dest_wav), "wb") as wf:
        wf.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(buf.tobytes())


def mix_social_sound(out, p, spans, duration):
    # Produce subtle SFX + warm 4-chord Studio ambient BGM with voice-headroom mixing locally.
    rate = 48000
    hits = sound_hits(p, spans) if p.get("socialSound") else []
    tail = min(duration, hits[-1][0]+.26) if hits else .04
    track = array("h", [0]) * max(1, round(tail * rate))
    rng = random.Random(8)
    for at, kind in hits:
        seconds = .26 if kind == "whoosh" else .12
        offset = round((at-.06 if kind == "whoosh" else at)*rate)
        count = min(round(seconds*rate), len(track)-offset)
        low = 0
        for n in range(count):
            x = n / round(seconds*rate)
            if kind == "whoosh":
                low += .16 * (rng.uniform(-1, 1) - low)
                value = low * math.sin(math.pi*x)**2
            else:
                value = math.sin(2*math.pi*seconds*(720*x-170*x*x)) * math.sin(math.pi*x)**2 * .38
            track[offset+n] = round(value*32767)
    with wave.open(str(out/"sfx.wav"), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(track.tobytes())
    volume = TEMPLATE["sound"]["volume"]
    use_bgm = p.get("socialBgm") is not False and duration >= 2.5
    if use_bgm:
        _synthesize_warm_bgm_wav(out / "bgm.wav", duration, rate=rate)
        bgm_fc = (
            "[2:a]lowpass=f=680,aformat=channel_layouts=stereo[bgm];"
            f"[0:a]loudnorm=I=-16:TP=-1.5:LRA=7,aresample={rate}[voice];"
            f"[1:a]aformat=channel_layouts=stereo,volume={volume}[sfx];"
            "[voice][sfx][bgm]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.89:latency=true[out]"
        )
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-i", "voice.wav", "-i", "sfx.wav", "-i", "bgm.wav",
             "-filter_complex", bgm_fc,
             "-map", "[out]", "-ar", str(rate), "-ac", "2", "-c:a", "pcm_s16le", "social.wav"], cwd=out)
    else:
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-i", "voice.wav", "-i", "sfx.wav",
             "-filter_complex", f"[0:a]loudnorm=I=-16:TP=-1.5:LRA=7,aresample=48000[voice];"
             f"[1:a]aformat=channel_layouts=stereo,volume={volume}[sfx];"
             "[voice][sfx]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84:latency=true[out]",
             "-map", "[out]", "-ar", str(rate), "-ac", "2", "-c:a", "pcm_s16le", "social.wav"], cwd=out)
    (out/"social.wav").replace(out/"voice.wav")


def scene_motion(selector, start, duration, offset, transition, *, ends=True):
    edge = min(.22, duration/4)
    init_props = {"wipe": 'clipPath:"inset(0% 100% 0% 0%)",opacity:0',
                  "slide": 'xPercent:6,opacity:0'}.get(transition, "opacity:0")
    shown = {"wipe": 'clipPath:"inset(0% 0% 0% 0%)",opacity:1',
             "slide": 'xPercent:0,opacity:1'}.get(transition, "opacity:1")
    exit_props = {"wipe": 'clipPath:"inset(0% 100% 0% 0%)",opacity:0',
                  "slide": 'xPercent:-4,opacity:0'}.get(transition, "opacity:0")
    moves = [f'tl.set("{selector}",{{{init_props}}},0);']
    if not offset:
        moves.append(f'tl.to("{selector}",{{{shown},duration:{edge:.6f},ease:"power2.out"}},{start:.6f});')
    else:
        moves.append(f'tl.set("{selector}",{{{shown}}},{start:.6f});')
    if ends:
        moves.append(f'tl.to("{selector}",{{{exit_props},duration:{edge:.6f},ease:"power2.in"}},{max(start + edge, start+duration-edge):.6f});')
        moves.append(f'tl.set("{selector}",{{opacity:0}},{start+duration:.6f});')
    return moves


def visual_object_markup(row):
    """Render typed brief objects as shapes/cards, never as a plain caption."""
    kind = row.get("kind")
    title = escape(str(row.get("title") or ""), quote=True)
    text = escape(str(row.get("text") or ""), quote=True)
    if kind in ("bar-chart", "bar-chart-3d"):
        bars = "".join(f'<i class="viz-bar" style="--bar:{height}%"><b></b></i>'
                        for height in (38, 54, 72, 91))
        return f'<div class="viz-title">{title or "Tăng trưởng"}</div><div class="viz-bars">{bars}</div>'
    if kind == "highlight-strip":
        return f'<span>{title or "Điểm nổi bật"}</span>'
    if kind == "video-card":
        return f'<div class="viz-pixel-grid"></div><div class="viz-play">▶</div><span>{title or "Video sản phẩm"}</span>'
    if kind == "rating":
        value = row.get("value")
        shown = f'{float(value):.1f}/5' if isinstance(value, (int, float)) else "Đánh giá"
        return f'<div class="viz-stars">★★★★★</div><strong id="rating-value">{escape(shown)}</strong><span>{title or "Đánh giá"}</span>'
    if kind == "price-counter":
        value = row.get("value")
        shown = str(value) if value is not None else "GIÁ"
        return f'<span>{title or "Giá"}</span><strong id="price-value">{escape(shown)}</strong>'
    if kind == "cta-button":
        return f'<span>{text or title or "Mở Shopee"}</span><b>→</b>'
    return f'<span>{text or title}</span>'


def _should_preserve_natural_brightness(p, project_dir=None):
    """Mandatory rule: NEVER darken self-recorded / real user videos with top/bottom dark scrims."""
    if isinstance(p.get("naturalVideoBrightness"), bool):
        return p["naturalVideoBrightness"]
    if project_dir is not None and not (Path(project_dir) / "Nguoi-Dan.png").is_file():
        return True
    return False


def _resolve_brand_logo(project_dir: Path | None = None) -> Path | None:
    candidates = []
    if project_dir is not None:
        candidates.append(Path(project_dir) / "brand-logo.png")
    candidates.extend([
        HERE / "assets" / "brand-logo.png",
        Path.home() / "openclaw" / "video-factory" / "assets" / "brand" / "logo.png",
        Path.home() / ".openclaw" / "video-factory" / "assets" / "brand" / "logo.png",
    ])
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def composition(p, spans, frames, *, natural_video=None, has_brand_logo=False):
    dur = frames / FPS
    social = p.get("style") == STYLE
    preserve_brightness = (
        _should_preserve_natural_brightness(p)
        if natural_video is None
        else bool(natural_video)
    )
    theme = visual_plan(visual=p["theme"]) if social and p.get("theme") else None
    visual_attrs = ""
    if theme:
        vars_ = ";".join(f"--social-{css}:{theme[key]}" for css, key in
                         (("accent", "accent"), ("ink", "ink"), ("paper", "paper"), ("bg", "bg")))
        visual_attrs = f' style="{escape(vars_, quote=True)}" data-caption="{theme["caption"]}" data-theme="{theme["id"]}"'
    if preserve_brightness:
        visual_attrs += ' data-natural-video="1"'
    parts = [f'<video id="speaker" class="clip" muted playsinline src="video.mp4" data-start="0" data-duration="{dur:.6f}" data-track-index="0"></video>',
             f'<audio id="voice" class="clip" src="voice.wav" data-start="0" data-duration="{dur:.6f}" data-track-index="1"></audio>']
    moves = [f'tl.to({{}},{{duration:{dur:.6f}}},0);']
    if social:
        if not preserve_brightness:
            parts.extend([
                '<div class="scrim-top"></div>',
                '<div class="scrim-bottom"></div>',
            ])
        if has_brand_logo:
            parts.append('<div class="brand-logo-badge"><img src="brand-logo.png" alt="Logo"></div>')
        badge_label = "STUDIO PRO" if preserve_brightness else "MC AI STUDIO"
        parts.append(f'<div class="studio-live-pill"><span class="live-dot"></span>{badge_label}</div>')
        parts.append('<div class="progress-track"><div id="progress-bar" class="progress-bar"></div></div>')
        moves.append(f'tl.fromTo("#progress-bar",{{scaleX:0}},{{scaleX:1,duration:{dur:.6f},ease:"none"}},0);')
    assets = {x["id"]: x for x in p["assets"]}
    for row, start, duration, _ in map_rows(p["zooms"], spans):
        if row.get("mode") == "cut":
            moves += [f'tl.set("#speaker",{{scale:{row["scale"]}}},{start:.6f});',
                      f'tl.set("#speaker",{{scale:1}},{start+duration:.6f});']
            continue
        ease = min(duration/3, .42)
        moves += [f'tl.fromTo("#speaker",{{scale:1}},{{scale:{row["scale"]},duration:{ease:.6f},ease:"power1.inOut",immediateRender:false}}, {start:.6f});',
                  f'tl.to("#speaker",{{scale:1,duration:{ease:.6f},ease:"power1.inOut"}}, {start+duration-ease:.6f});']
    track = 2
    for row, start, duration, offset in map_rows(p["brolls"], spans):
        asset = assets[row["asset"]]
        if asset["kind"] == "video":
            duration = min(duration, asset["duration"] - offset)
            if duration < 1/FPS:
                continue
        mode = " inset" if row.get("mode") == "inset" else ""
        attr = f'id="c{track}" class="clip broll{mode}" data-start="{start:.6f}" data-duration="{duration:.6f}" data-track-index="{track}" src="{asset["file"]}"'
        parts.append(f'<img {attr} decoding="sync" loading="eager">' if asset["kind"] == "image" else f'<video {attr} data-media-start="{offset:.6f}" muted playsinline></video>')
        if social:
            ends = offset+duration >= min(row["end"]-row["start"], asset["duration"] or duration)-1/FPS
            moves.extend(scene_motion(f"#c{track}", start, duration, offset,
                                      theme["transition"] if theme else "fade", ends=ends))
        track += 1
        # Keep the live lip-synced presenter visible in a broadcast studio PiP window during image cutaway cards!
        if social and not mode and asset["kind"] == "image" and duration >= 0.85 and not p.get("presenter"):
            pip_id = f"c{track}"
            parts.append(
                f'<video id="{pip_id}" class="clip mc-pip" data-start="{start:.6f}" '
                f'data-duration="{duration:.6f}" data-track-index="{track}" '
                f'data-media-start="{start:.6f}" src="video.mp4" muted playsinline></video>'
            )
            pip_edge = min(0.24, duration / 4)
            moves.extend([
                f'tl.set("#{pip_id}",{{opacity:0,scale:0.93}},0);',
                f'tl.to("#{pip_id}",{{opacity:1,scale:1,duration:{pip_edge:.6f},ease:"expo.out"}},{start:.6f});',
                f'tl.to("#{pip_id}",{{opacity:0,scale:0.95,duration:{pip_edge:.6f},ease:"power2.in"}},{max(start + pip_edge, start+duration-pip_edge):.6f});',
                f'tl.set("#{pip_id}",{{opacity:0}},{start+duration:.6f});',
            ])
            track += 1
    for row, start, duration, offset in map_rows(p.get("visualObjects", []), spans):
        if duration < 1/FPS:
            continue
        ident = f"c{track}"
        kind = escape(str(row.get("kind", "")), quote=True)
        parts.append(f'<div id="{ident}" class="clip visual-object {kind}" data-start="{start:.6f}" '
                     f'data-duration="{duration:.6f}" data-track-index="{track}">'
                     f'{visual_object_markup(row)}</div>')
        moves.extend(scene_motion(f"#{ident}", start, duration, offset,
                                  theme["transition"] if theme else "fade"))
        if row.get("kind") in ("bar-chart", "bar-chart-3d"):
            moves.append(f'tl.fromTo("#{ident} .viz-bar",{{scaleY:0}},{{scaleY:1,duration:.55,ease:"back.out(1.4)",stagger:.08,immediateRender:false}},{start:.6f});')
        track += 1
    speaker = p.get("presenter")
    if speaker:
        asset = assets[speaker["asset"]]
        src = escape(asset["matte"] if speaker["transparent"] else asset["file"], quote=True)
        mode = " matte" if speaker["transparent"] else ""
        position = escape(speaker["position"], quote=True)
        for _, start, length, offset in map_rows([speaker], spans):
            parts.append(f'<video id="c{track}" class="clip presenter {position}{mode}" '
                         f'data-start="{start:.6f}" data-duration="{length:.6f}" data-track-index="{track}" '
                         f'data-media-start="{offset:.6f}" src="{src}" muted playsinline></video>')
            track += 1
    for layer in ("graphics", "titles", "captions"):
        for row, start, duration, offset in map_rows(p[layer], spans):
            ident = f"c{track}"
            mode = escape(row.get("mode", ""), quote=True)
            content = escape(row["text"])
            moves.extend([
                f'tl.set("#{ident}",{{opacity:0}},0);',
                f'tl.set("#{ident}",{{opacity:1}},{start:.6f});',
                f'tl.set("#{ident}",{{opacity:0}},{start+duration:.6f});',
            ])
            if social and layer == "captions" and row.get("wordStarts"):
                starts = row["wordStarts"]
                active = max((i for i, at in enumerate(starts) if at <= offset), default=-1)
                content = " ".join(f'<b class="cue-token{(" active" if i==active else "")}" id="{ident}-w{i}">{escape(word)}</b>'
                                   for i, word in enumerate(row["text"].split()))
                for i, at in enumerate(starts):
                    when = start + at - offset
                    if i <= active or when >= start+duration:
                        continue
                    moves.append(
                        f'tl.to("#{ident}-w{i}",{{color:"#ffd84d",backgroundColor:"rgba(255,216,77,0.20)",'
                        f'borderColor:"rgba(255,216,77,0.46)",duration:0.04,ease:"power2.out",overwrite:"auto"}},{when:.6f});'
                    )
                    if i:
                        moves.append(
                            f'tl.to("#{ident}-w{i-1}",{{color:"#ffffff",backgroundColor:"rgba(255,216,77,0)",'
                            f'borderColor:"rgba(255,216,77,0)",duration:0.04,ease:"power2.out",overwrite:"auto"}},{when:.6f});'
                        )
            parts.append(f'<div id="{ident}" class="clip overlay {layer}" data-mode="{mode}" data-start="{start:.6f}" data-duration="{duration:.6f}" data-track-index="{track}"><span>{content}</span></div>')
            if social and mode == "card":
                moves.extend(scene_motion(f"#{ident}", start, duration, offset, theme["transition"] if theme else "fade",
                                          ends=start+duration < dur-1/FPS and offset+duration >= row["end"]-row["start"]-1/FPS))
            elif layer != "captions" and not offset:
                pose = "x:-40,scale:.94" if social and mode == "point" else "y:32,scale:.92" if social else "y:32"
                if theme:
                    pose = {"slide": "x:-40", "rise": "y:32", "pop": "scale:.84"}[theme["motion"]]
                moves.append(f'tl.fromTo("#{ident} span",{{{pose},opacity:0}},{{x:0,y:0,scale:1,opacity:1,duration:{min(.28,duration/2):.6f},ease:"power2.out",immediateRender:false}}, {start:.6f});')
                if social:
                    edge = min(.18, duration/4)
                    moves.append(f'tl.to("#{ident} span",{{opacity:0,duration:{edge:.6f},ease:"sine.inOut"}},{start+duration-edge:.6f});')
            track += 1
    return """<!doctype html><html lang="vi"><head><meta charset="utf-8">
<link rel="stylesheet" href="fonts/be-vietnam-pro.css">
<style>
*{box-sizing:border-box}html,body{margin:0;background:#101318}
#raw{position:relative;width:1080px;height:1920px;overflow:hidden;background:#101318;color:white;font:600 1rem "Be Vietnam Pro",Arial,sans-serif;font-synthesis:none;container-type:inline-size}
#raw b,#raw strong{font-weight:inherit}
#raw.social[data-theme="shop"]{background:#fff;color:#111}
#raw.social[data-theme="shop"]::before{content:"";position:absolute;z-index:0;pointer-events:none;left:-18%;top:-12%;width:136%;height:34%;background:var(--social-accent);border-radius:0 0 50% 50%;transform:rotate(-3deg);opacity:.96}
#raw.social[data-theme="shop"]::after{content:"";position:absolute;z-index:0;pointer-events:none;left:-18%;top:-6%;width:136%;height:34%;border-bottom:8px solid #111;border-radius:0 0 50% 50%;transform:rotate(-3deg);opacity:.12}
#speaker,.broll{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
#speaker{z-index:1}.broll{z-index:2}
.presenter{position:absolute;z-index:3;width:42%;height:38%;object-fit:contain;object-position:center bottom}
.presenter:not(.matte){background:#111821;border:4px solid #eef3f2;border-radius:42px;object-fit:cover}
.presenter.bottom-right,.presenter.top-right{right:5%}.presenter.bottom-left,.presenter.top-left{left:5%}
.presenter.bottom-right,.presenter.bottom-left{bottom:14%}.presenter.top-right,.presenter.top-left{top:12%}
.presenter.center{width:68%;height:60%;left:16%;bottom:14%}
.overlay{position:absolute;left:68px;right:68px;text-align:center;line-height:1.16;text-wrap:balance;overflow-wrap:anywhere}
.overlay span{display:inline-block;padding:.25em .5em;border-radius:.27em}
.captions{bottom:190px;font-size:58px;font-weight:600;z-index:6}.captions>span{background:#101318eb}.captions .cue-token{display:inline;padding:0;background:transparent}
.titles{top:160px;font-size:72px;font-weight:600;color:#122;z-index:5}.titles span{background:#b5f480}
.graphics{top:40%;font-size:65px;font-weight:600;z-index:4}.graphics span{background:#131623ed;border-left:10px solid #b5f480;padding:.55em .7em}
.visual-object{position:absolute;z-index:4;pointer-events:none;box-shadow:0 .8cqw 2cqw #07111a2c}
.visual-object.highlight-strip{left:7%;right:12%;top:28%;height:8%;display:flex;align-items:center;padding:0 4%;background:var(--social-accent);color:var(--social-ink);border-radius:1.2cqw;font-size:5.2cqw;font-weight:600;transform:skewX(-12deg)}
.visual-object.highlight-strip span{transform:skewX(12deg)}
.visual-object.bar-chart,.visual-object.bar-chart-3d{right:7%;top:30%;width:46%;height:27%;padding:4% 4% 3%;background:#fff;color:#111;border:1px solid #111;border-radius:2cqw}
.viz-title{font-size:4.2cqw;font-weight:600;margin-bottom:5%;text-align:left}.viz-bars{height:72%;display:flex;align-items:end;gap:4%;border-bottom:2px solid #111;padding:0 3%}.viz-bar{display:block;position:relative;flex:1;height:var(--bar);background:var(--social-accent);transform-origin:bottom;border-radius:1cqw 1cqw 0 0}.viz-bar b{position:absolute;inset:0 -1px -1px auto;width:22%;background:#111;opacity:.2;transform:skewY(-28deg);transform-origin:bottom}
.visual-object.bar-chart-3d{perspective:900px}.bar-chart-3d .viz-bar{transform:skewY(-10deg) rotateX(2deg);box-shadow:8px 0 0 #1765c1}
.visual-object.video-card{left:7%;top:43%;width:45%;height:22%;padding:4%;background:#fff;border:1px solid #111;border-radius:2cqw;color:#111}.viz-pixel-grid{position:absolute;inset:12% 10% 27%;background:repeating-linear-gradient(90deg,#dcecff 0 9%,#fff 9% 12%),repeating-linear-gradient(0deg,#2e8bff33 0 12%,transparent 12% 16%);border:2px solid #111}.viz-play{position:absolute;left:45%;top:30%;font-size:8cqw;color:#111}.video-card span{position:absolute;left:10%;bottom:7%;font-size:3.8cqw;font-weight:600}
.visual-object.rating{left:7%;top:68%;width:43%;padding:4%;background:#fff;border:1px solid #111;border-radius:2cqw;color:#111}.viz-stars{font-size:5.2cqw;letter-spacing:.08em;color:var(--social-accent);text-shadow:1px 1px #111}.rating strong{display:block;font-size:5.2cqw}.rating span{font-size:3.5cqw;font-weight:600}
.visual-object.price-counter{right:7%;top:63%;width:42%;padding:4%;background:var(--social-accent);color:#111;border-radius:2cqw;display:flex;align-items:center;justify-content:space-between;font-weight:600}.price-counter span{font-size:3.8cqw}.price-counter strong{font-size:7cqw}
.visual-object.cta-button{right:7%;bottom:17%;padding:3% 5%;background:#111;color:#fff;border-radius:4cqw;font-size:4.2cqw;font-weight:600;display:flex;gap:1.5cqw;align-items:center}.cta-button b{font-size:6cqw;line-height:.7;color:var(--social-accent)}
#raw.generated .titles,#raw.generated .graphics{top:100px;left:90px;right:90px;font-size:52px}
#raw.generated .titles{color:#f7fffe}#raw.generated .titles span{background:#0e2639ec;border-top:5px solid #7de7cc;padding:.32em .65em}
#raw.generated .graphics span{background:#0e2639e8;border-left:6px solid #7de7cc;padding:.3em .6em}
</style>""" + ('<link rel="stylesheet" href="social-talking-head.css">' if social else "") + f'''</head><body>
<div id="raw" class="{'social' if social else 'generated' if p.get('generated') else ''}"{visual_attrs} data-composition-id="raw" data-start="0" data-duration="{dur:.6f}" data-width="1080" data-height="1920" data-fps="30">
{"".join(parts)}
</div>
<script src="gsap.min.js"></script>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{paused:true}});
{"".join(moves)}
window.__timelines.raw = tl;
</script></body></html>'''


def render(d, quality="looks"):
    p = load(d)
    spans, frames = edit_map(p)
    gsap = HERE / "node_modules" / "gsap" / "dist" / "gsap.min.js"
    if not gsap.is_file():
        raise ValueError("Chưa cài GSAP. Chạy npm ci trong raw-editor hoặc dùng setup.ps1.")
    cli, env = hyperframes()
    # On Windows Chromium can briefly hold the render directory open after
    # capture. Keep it outside the project so publishing the job can proceed.
    with tempfile.TemporaryDirectory(prefix="pbai-render-", ignore_cleanup_errors=True) as name:
        out = Path(name)
        whole = p["source"].get("wholeProxy") is True and spans == [(0, frame(p["source"]["duration"]), 0)]
        materialize(d, out, spans, clean=p.get("audioClean") is True, copy_video=whole)
        files = set()
        assets = {a["id"]: a for a in p["assets"]}
        for row in p["brolls"]:
            files.add(assets[row["asset"]]["file"])
        speaker = p.get("presenter")
        if speaker:
            asset = assets[speaker["asset"]]
            files.add(asset["matte"] if speaker["transparent"] else asset["file"])
            mix_presenter(d, out, speaker, asset, spans)
        if p.get("style") == STYLE:
            mix_social_sound(out, p, spans, frames/FPS)
            shutil.copyfile(SOCIAL_CSS, out/SOCIAL_CSS.name)
        fonts = out/"fonts"
        fonts.mkdir()
        for file in (FONT_CSS, FONT_FILE):
            shutil.copyfile(file, fonts/file.name)
        for file in files:
            target = out/file
            if file == ILLUSTRATION_FILE:
                target.write_bytes(embed_illustration_font((d/file).read_bytes()))
            else:
                try:
                    os.link(d/file, target)
                except OSError:
                    shutil.copyfile(d/file, target)
        shutil.copyfile(gsap, out/"gsap.min.js")
        brand_logo = _resolve_brand_logo(d)
        has_logo = False
        if brand_logo is not None:
            shutil.copyfile(brand_logo, out / "brand-logo.png")
            has_logo = True
        preserve_brightness = _should_preserve_natural_brightness(p, d)
        (out/"index.html").write_text(
            composition(p, spans, frames, natural_video=preserve_brightness, has_brand_logo=has_logo),
            encoding="utf-8",
        )
        run([*cli, "render", ".", "--fps", str(FPS), "--quality", quality, "--workers", "2",
             "--output", "export.mp4"], cwd=out, env=env)
        v, duration, voice = probe(out/"export.mp4")
        if (v["codec_name"] != "h264" or (v["width"], v["height"]) != (1080, 1920)
                or Fraction(v["avg_frame_rate"]) != FPS or not voice or voice["codec_name"] != "aac"
                or abs(duration - frames/FPS) > .2):
            raise ValueError("MP4 xuất ra không đạt kiểm tra kích thước, tiếng hoặc thời lượng.")
        run([tool("ffmpeg"), "-v", "error", "-xerror", "-nostdin", "-i", "export.mp4", "-f", "null", "-"], cwd=out)
        if (out/"export.mp4").stat().st_size > 8 * 1024 * 1024:
            run([tool("ffmpeg"), "-y", "-v", "error", "-nostdin", "-i", "export.mp4",
                 "-c:v", "libx264", "-preset", "fast", "-crf", "22",
                 "-maxrate", "3000k", "-bufsize", "6000k", "-pix_fmt", "yuv420p",
                 "-c:a", "copy", "-movflags", "+faststart", "export-tg.mp4"], cwd=out)
            (out/"export-tg.mp4").replace(out/"export.mp4")
        pending = d / (".export-" + uuid.uuid4().hex + ".mp4")
        try:
            shutil.copyfile(out/"export.mp4", pending)
            pending.replace(d/"export.mp4")
        finally:
            pending.unlink(missing_ok=True)
    result = {"revision": p["revision"], "duration": duration, "width":1080, "height":1920, "output": "export.mp4"}
    write_json(d/"export.json", result)
    return result

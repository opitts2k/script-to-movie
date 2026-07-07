#!/usr/bin/env python3
"""
script_to_movie.py — Open-source Script-to-Movie pipeline
============================================================
Turns a JSON script into a finished broadcast-style MP4 using:
  - Free, local text-to-speech (edge-tts — Microsoft Neural voices, no API key)
  - Any existing "talking head" source footage you already have
  - Pure ffmpeg for color grading, chyrons/lower-thirds, ticker, title
    cards, and crossfade-transition assembly

No GPU. No paid API. No cloud dependency. Runs in well under a minute
for a typical multi-segment news-style episode.

------------------------------------------------------------
SCRIPT FORMAT
------------------------------------------------------------
Accepts either of these JSON shapes (auto-detected):

1) "Episode" shape (news-broadcast style):
{
  "episode": {"title": "My Show — July 5", "produced_by": "Anyone"},
  "segments": [
    {"id": "greeting", "type": "anchor", "script": "Good evening..."},
    {"id": "story_1",  "type": "anchor", "script": "Our top story...",
     "lower_third": {"name": "EMILY", "title": "Reporting on Tech"}},
    {"id": "broll_1",  "type": "broll", "duration_sec": 5, "notes": "B-roll: office"},
    {"id": "signoff",  "type": "anchor", "script": "That's all for today."}
  ]
}

2) "Generic" shape:
{
  "title": "My Show",
  "segments": [
    {"id": "intro",  "type": "title_card", "duration": 3,
     "lines": [["MY SHOW", 36, "#22D3EE"]]},
    {"id": "seg_a",  "type": "talking", "script": "Hello and welcome..."},
    {"id": "outro",  "type": "title_card", "duration": 3,
     "lines": [["THANKS FOR WATCHING", 28, "#F8FAFC"]]}
  ]
}

Segment types understood:
  anchor / talking   -> narrated talking-head clip (TTS + source footage + chyron)
  broll              -> text-overlay placeholder card (captioned with "notes")
  bumper / title_card / intro / outro -> title card (uses "lines" if given,
                         otherwise auto-generated from episode/show title)
  anything else      -> skipped with a warning

------------------------------------------------------------
USAGE
------------------------------------------------------------
  python3 script_to_movie.py --script episode.json --footage talking_head.mp4 \\
      --output my_episode.mp4

  # Free voice, tweak overlay:
  python3 script_to_movie.py --script episode.json --footage footage.mp4 \\
      --voice en-US-GuyNeural --no-ticker --output out.mp4

  # Publish straight into a Soulaan-TV-style content library:
  python3 script_to_movie.py --script episode.json --footage footage.mp4 \\
      --publish /opt/EMILYMOVIEMAKER/content/news --news-date 2026-07-05

  # Zero-footage "virtual anchor desk" mode — render backgrounds straight
  # from a Blender news-studio asset instead of reusing source footage.
  # Per-segment "camera" fields (e.g. "anchor_wide", "anchor_close") pick
  # the angle; see blender_stage.py for the preset -> camera-object map.
  python3 script_to_movie.py --script episode.json \\
      --studio-blend /path/to/NewsStudio012.blend \\
      --output my_episode.mp4
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from blender_stage import render_camera_still, resolve_camera, load_presets
except ImportError:
    render_camera_still = resolve_camera = load_presets = None  # studio mode unavailable

FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


DEFAULT_VOICE = "en-US-AriaNeural"

# Broadcast-style ffmpeg filters (face enhance + color grade), CPU-only.
ENHANCE = (
    "smartblur=lr=1.0:ls=-0.5:lt=-3.0:cr=0.5:cs=-0.5:ct=-3.0,"
    "unsharp=5:5:0.6:5:5:0.0,"
    "colorbalance=rs=0.06:gs=0.01:bs=-0.04:rm=0.04:gm=0.01:bm=-0.03"
)
COLOR_GRADE = (
    "curves=all='0/0.05 0.25/0.30 0.5/0.55 0.75/0.80 1/1.0',"
    "eq=contrast=1.0:saturation=1.15:brightness=0.02"
)
BASE_FILTERS = f"{ENHANCE},{COLOR_GRADE}"


# ============================================================
# SHELL / MEDIA HELPERS
# ============================================================
def run(cmd: str, label: str, verbose: bool = True) -> bool:
    if verbose:
        print(f"  → {label}")
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"  ✗ FAIL: {r.stderr[-400:]}", file=sys.stderr)
        return False
    if verbose:
        print("  ✓ ok")
    return True


def get_duration(path: str) -> float:
    r = subprocess.run(
        f'ffprobe -v quiet -show_entries format=duration -of csv=p=0 "{path}"',
        shell=True, capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def get_dims(path: str) -> tuple[int, int]:
    r = subprocess.run(
        f'ffprobe -v error -select_streams v:0 -show_entries stream=width,height '
        f'-of csv=p=0:s=x "{path}"',
        shell=True, capture_output=True, text=True,
    )
    try:
        w, h = r.stdout.strip().split("x")
        return int(w), int(h)
    except Exception:
        return 480, 832


def escape_drawtext(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "'\\''").replace(":", "\\:")


# ============================================================
# TTS (free, local, no API key)
# ============================================================
async def generate_tts(text: str, out_path: str, voice: str, rate: str = "+0%", pitch: str = "+0Hz") -> bool:
    try:
        import edge_tts
    except ImportError:
        print("✗ edge-tts not installed. Run: pip install edge-tts", file=sys.stderr)
        return False
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(out_path)
    ok = Path(out_path).exists() and Path(out_path).stat().st_size > 0
    if ok:
        print(f"  ✓ TTS: {Path(out_path).name} ({get_duration(out_path):.1f}s)")
    return ok


# ============================================================
# TITLE CARDS
# ============================================================
def make_title_card(out_path: str, lines: list, duration: float, w: int, h: int, fps: int,
                    bg_color: str = "#0F172A") -> bool:
    """lines: list of (text, size, color) tuples, centered vertically."""
    y_start = h // 2 - (len(lines) * 40) // 2
    filter_str = f"color=c={bg_color}:s={w}x{h}:d={duration}:r={fps}"
    for i, (text, size, color) in enumerate(lines):
        y = y_start + i * (size + 20)
        safe_text = escape_drawtext(text)
        filter_str += (
            f",drawtext=text='{safe_text}':fontsize={size}:fontcolor={color}:"
            f"fontfile={FONT_BOLD}:x=(w-tw)/2:y={y}"
        )
    filter_str += f",fade=t=in:st=0:d=0.5,fade=t=out:st={max(0, duration - 0.5)}:d=0.5"

    cmd = (
        f'ffmpeg -y -f lavfi -i "{filter_str}" '
        f'-f lavfi -i anullsrc=r=44100:cl=stereo -t {duration} '
        f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -shortest "{out_path}"'
    )
    label = lines[0][0] if lines else "title card"
    return run(cmd, f"Title card: {label}")


def make_broll_placeholder(out_path: str, caption: str, duration: float, w: int, h: int, fps: int) -> bool:
    """Simple captioned placeholder for a b-roll slot when no b-roll footage is supplied."""
    safe = escape_drawtext(caption or "B-ROLL")
    filter_str = (
        f"color=c=#111827:s={w}x{h}:d={duration}:r={fps},"
        f"drawtext=text='{safe}':fontsize=20:fontcolor=#94A3B8:"
        f"fontfile={FONT_REG}:x=(w-tw)/2:y=(h-th)/2:box=1:boxcolor=black@0.4:boxborderw=10,"
        f"fade=t=in:st=0:d=0.3,fade=t=out:st={max(0, duration - 0.3)}:d=0.3"
    )
    cmd = (
        f'ffmpeg -y -f lavfi -i "{filter_str}" '
        f'-f lavfi -i anullsrc=r=44100:cl=stereo -t {duration} '
        f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -shortest "{out_path}"'
    )
    return run(cmd, f"B-roll placeholder: {caption[:40]}")


# ============================================================
# TALKING-HEAD SEGMENT (footage + chyron overlay)
# ============================================================
def cut_talking_segment(out_path: str, source: str, ss: float, dur: float,
                        name: str, title: str, ticker_text: str,
                        show_chyron: bool = True, show_ticker: bool = True,
                        show_live_badge: bool = True, show_time: bool = True) -> bool:
    filters = [BASE_FILTERS]

    if show_chyron:
        safe_name = escape_drawtext(name)
        safe_title = escape_drawtext(title)
        filters.append(
            f"drawbox=x=0:y=ih-ih/4:w=iw:h=ih/6:color=black@0.7:t=fill,"
            f"drawtext=text='{safe_name}':fontsize=26:fontcolor=white:"
            f"x=20:y=h-h/4+8:fontfile={FONT_BOLD},"
            f"drawtext=text='{safe_title}':fontsize=16:fontcolor=#CCCCCC:"
            f"x=20:y=h-h/4+40:fontfile={FONT_REG}"
        )

    if show_ticker and ticker_text:
        safe_ticker = escape_drawtext(ticker_text)
        filters.append(
            f"drawtext=text='{safe_ticker}':"
            f"fontsize=14:fontcolor=white:fontfile={FONT_REG}:"
            f"x=w-mod(t*60\\,w+tw):y=h-22:borderw=1:bordercolor=black@0.8"
        )

    if show_live_badge:
        filters.append(
            f"drawbox=x=15:y=15:w=60:h=28:color=red@0.9:t=fill,"
            f"drawtext=text='LIVE':fontsize=18:fontcolor=white:"
            f"x=22:y=18:fontfile={FONT_BOLD}"
        )

    if show_time:
        filters.append(
            f"drawtext=text='%{{localtime\\:%H\\:%M}}':fontsize=16:fontcolor=white:"
            f"x=w-80:y=20:fontfile={FONT_REG}:borderw=1:bordercolor=black@0.5"
        )

    vf = ",".join(filters)
    cmd = (
        f'ffmpeg -y -ss {ss} -t {dur} -i "{source}" '
        f'-f lavfi -i anullsrc=r=44100:cl=stereo '
        f'-vf "{vf}" '
        f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -shortest "{out_path}"'
    )
    return run(cmd, f"Segment footage: {name} — {title or '(no title)'}")


def cut_studio_segment(out_path: str, still_image: str, dur: float,
                       name: str, title: str, ticker_text: str, w: int, h: int, fps: int,
                       show_chyron: bool = True, show_ticker: bool = True,
                       show_live_badge: bool = True, show_time: bool = True) -> bool:
    """Same overlay treatment as cut_talking_segment(), but the source is a
    single static Blender-rendered studio still (looped for `dur` seconds)
    instead of a window of real footage."""
    filters = [BASE_FILTERS, f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"]

    if show_chyron:
        safe_name = escape_drawtext(name)
        safe_title = escape_drawtext(title)
        filters.append(
            f"drawbox=x=0:y=ih-ih/4:w=iw:h=ih/6:color=black@0.7:t=fill,"
            f"drawtext=text='{safe_name}':fontsize=26:fontcolor=white:"
            f"x=20:y=h-h/4+8:fontfile={FONT_BOLD},"
            f"drawtext=text='{safe_title}':fontsize=16:fontcolor=#CCCCCC:"
            f"x=20:y=h-h/4+40:fontfile={FONT_REG}"
        )

    if show_ticker and ticker_text:
        safe_ticker = escape_drawtext(ticker_text)
        filters.append(
            f"drawtext=text='{safe_ticker}':"
            f"fontsize=14:fontcolor=white:fontfile={FONT_REG}:"
            f"x=w-mod(t*60\\,w+tw):y=h-22:borderw=1:bordercolor=black@0.8"
        )

    if show_live_badge:
        filters.append(
            f"drawbox=x=15:y=15:w=60:h=28:color=red@0.9:t=fill,"
            f"drawtext=text='LIVE':fontsize=18:fontcolor=white:"
            f"x=22:y=18:fontfile={FONT_BOLD}"
        )

    if show_time:
        filters.append(
            f"drawtext=text='%{{localtime\\:%H\\:%M}}':fontsize=16:fontcolor=white:"
            f"x=w-80:y=20:fontfile={FONT_REG}:borderw=1:bordercolor=black@0.5"
        )

    vf = ",".join(filters)
    cmd = (
        f'ffmpeg -y -loop 1 -i "{still_image}" -t {dur} '
        f'-f lavfi -i anullsrc=r=44100:cl=stereo '
        f'-vf "{vf}" -r {fps} '
        f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -shortest "{out_path}"'
    )
    return run(cmd, f"Studio segment: {name} — {title or '(no title)'}")


def mux_audio_to_video(video_path: str, audio_path: str, output_path: str) -> bool:
    """Mux TTS audio onto the cut segment, matching duration to the narration."""

    audio_dur = get_duration(audio_path)
    video_dur = get_duration(video_path)
    if audio_dur <= 0:
        print("  ✗ Audio duration is 0", file=sys.stderr)
        return False

    if audio_dur > video_dur:
        cmd = (
            f'ffmpeg -y -stream_loop -1 -i "{video_path}" -i "{audio_path}" '
            f'-t {audio_dur + 0.3} -map 0:v -map 1:a '
            f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -b:a 128k '
            f'-shortest "{output_path}"'
        )
    else:
        target_dur = audio_dur + 0.5
        cmd = (
            f'ffmpeg -y -i "{video_path}" -i "{audio_path}" '
            f'-t {target_dur} -map 0:v -map 1:a '
            f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -b:a 128k '
            f'"{output_path}"'
        )
    return run(cmd, f"Mux audio → {Path(output_path).name}")


# ============================================================
# CROSSFADE ASSEMBLY
# ============================================================
def crossfade_concat(inputs: list[str], output: str, xfade_dur: float = 0.5) -> bool:
    if len(inputs) == 1:
        shutil.copy(inputs[0], output)
        return True

    input_args = " ".join(f'-i "{f}"' for f in inputs)
    durations = [get_duration(f) for f in inputs]

    offset = durations[0] - xfade_dur
    vf = f"[0:v][1:v]xfade=transition=fade:duration={xfade_dur}:offset={offset}"
    af = f"[0:a][1:a]acrossfade=d={xfade_dur}"

    if len(inputs) == 2:
        vf += "[outv]"
        af += "[outa]"
    else:
        vf += "[v01]"
        af += "[a01]"
        for i in range(2, len(inputs)):
            offset = sum(durations[:i]) - xfade_dur * i
            prev_v = f"[v{i-2:02d}{i-1:02d}]" if i > 2 else "[v01]"
            prev_a = f"[a{i-2:02d}{i-1:02d}]" if i > 2 else "[a01]"
            if i == len(inputs) - 1:
                vf += f";{prev_v}[{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={offset}[outv]"
                af += f";{prev_a}[{i}:a]acrossfade=d={xfade_dur}[outa]"
            else:
                vf += f";{prev_v}[{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={offset}[v{i-1:02d}{i:02d}]"
                af += f";{prev_a}[{i}:a]acrossfade=d={xfade_dur}[a{i-1:02d}{i:02d}]"

    cmd = (
        f'ffmpeg -y {input_args} '
        f'-filter_complex "{vf};{af}" '
        f'-map "[outv]" -map "[outa]" '
        f'-c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac "{output}"'
    )
    return run(cmd, f"Crossfade concat: {len(inputs)} clips → {Path(output).name}")


# ============================================================
# SCRIPT NORMALIZATION (accepts either JSON shape)
# ============================================================
def load_script(path: Path) -> dict:
    data = json.loads(path.read_text())
    if "episode" in data:
        title = data["episode"].get("title") or "UNTITLED SHOW"
    else:
        title = data.get("title") or "UNTITLED SHOW"
    segments = data.get("segments", [])
    return {"title": title, "segments": segments}


def classify_segment(seg: dict) -> str:
    t = seg.get("type", "")
    if t in ("anchor", "talking") and seg.get("script"):
        return "talking"
    if t == "broll":
        return "broll"
    if t in ("bumper", "title_card", "intro", "outro"):
        return "title_card"
    return "skip"


def segment_display(seg: dict) -> tuple[str, str]:
    """Return (name, title) chyron text for a talking segment."""
    lt = seg.get("lower_third") or {}
    name = lt.get("name") or seg.get("id", "SEGMENT").upper()
    title = lt.get("title") or seg.get("notes") or ""
    return name, title


# ============================================================
# MAIN BUILD
# ============================================================
async def build_movie(script_path: Path, footage: str | None, output: Path,
                      voice: str, rate: str, pitch: str,
                      xfade: float, ticker_text: str,
                      show_chyron: bool, show_ticker: bool,
                      show_live_badge: bool, show_time: bool,
                      workdir: Path,
                      studio_blend: str | None = None,
                      studio_camera_presets: str | None = None,
                      studio_default_camera: str | None = None,
                      blender_bin: str | None = None,
                      studio_width: int = 1280,
                      studio_height: int = 720) -> bool:
    workdir.mkdir(parents=True, exist_ok=True)
    show = load_script(script_path)
    segments = show["segments"]
    print(f"🎬 SCRIPT-TO-MOVIE: {show['title']}")
    print(f"   {len(segments)} segment(s) in script\n")

    studio_mode = bool(studio_blend)
    if studio_mode and render_camera_still is None:
        print("✗ --studio-blend given but blender_stage.py could not be imported.", file=sys.stderr)
        return False
    camera_presets = load_presets(studio_camera_presets) if studio_mode else {}
    studio_still_cache: dict[str, str] = {}

    w, h = (480, 832)
    if footage:
        w, h = get_dims(footage)
    elif studio_mode:
        w, h = studio_width, studio_height
    fps = 24

    source_dur = get_duration(footage) if footage else 0.0
    cursor = 2.0  # skip first couple seconds of source footage (often unstable)


    clips: list[str] = []
    for i, seg in enumerate(segments):
        kind = classify_segment(seg)
        sid = seg.get("id", f"seg_{i}")

        if kind == "title_card":
            lines = seg.get("lines")
            if not lines:
                lines = [
                    ("━━━━━━━━━━━━━━━", 12, "#334155"),
                    (show["title"], 32, "#22D3EE"),
                    ("━━━━━━━━━━━━━━━", 12, "#334155"),
                ]
            dur = float(seg.get("duration", seg.get("duration_sec", 3)))
            card = str(workdir / f"{i:02d}_{sid}_card.mp4")
            if make_title_card(card, lines, dur, w, h, fps):
                clips.append(card)

        elif kind == "broll":
            dur = float(seg.get("duration_sec", seg.get("duration", 5)))
            caption = seg.get("notes") or f"B-ROLL: {sid}"
            broll = str(workdir / f"{i:02d}_{sid}_broll.mp4")
            if make_broll_placeholder(broll, caption, dur, w, h, fps):
                clips.append(broll)

        elif kind == "talking":
            if not footage and not studio_mode:
                print(f"  ⚠ Skipping talking segment '{sid}': no --footage or --studio-blend supplied", file=sys.stderr)
                continue
            text = seg["script"]
            audio_path = str(workdir / f"{i:02d}_{sid}.mp3")
            if not await generate_tts(text, audio_path, voice, rate, pitch):
                print(f"  ⚠ TTS failed for '{sid}', skipping segment", file=sys.stderr)
                continue
            audio_dur = get_duration(audio_path)
            name, title = segment_display(seg)

            if footage:
                # Pick a window of source footage; wrap around if we run past the end.
                need = audio_dur + 1.5
                if source_dur and cursor + need > source_dur:
                    cursor = 1.0
                ss = cursor if source_dur else 0.0
                cursor += need + 3.0  # advance + gap for next segment's variety

                raw = str(workdir / f"{i:02d}_{sid}_raw.mp4")
                if not cut_talking_segment(
                    raw, footage, ss, need, name, title, ticker_text,
                    show_chyron=show_chyron, show_ticker=show_ticker,
                    show_live_badge=show_live_badge, show_time=show_time,
                ):
                    continue
            else:
                # Studio mode: render (or reuse cached render of) the
                # requested camera angle as a static background plate.
                cam_key = seg.get("camera") or studio_default_camera
                cam_name = resolve_camera(cam_key, camera_presets)
                still = studio_still_cache.get(cam_name)
                if still is None:
                    still = render_camera_still(
                        studio_blend, cam_name, w, h,
                        cache_dir=str(workdir / "_studio_cache"),
                        blender_bin=blender_bin,
                    )
                    if still:
                        studio_still_cache[cam_name] = still
                if not still:
                    print(f"  ⚠ Studio render failed for '{sid}' (camera={cam_name}), skipping segment", file=sys.stderr)
                    continue

                need = audio_dur + 1.5
                raw = str(workdir / f"{i:02d}_{sid}_raw.mp4")
                if not cut_studio_segment(
                    raw, still, need, name, title, ticker_text, w, h, fps,
                    show_chyron=show_chyron, show_ticker=show_ticker,
                    show_live_badge=show_live_badge, show_time=show_time,
                ):
                    continue

            talking = str(workdir / f"{i:02d}_{sid}_talking.mp4")
            if mux_audio_to_video(raw, audio_path, talking):
                clips.append(talking)


        else:
            print(f"  · Skipping unsupported segment '{sid}' (type={seg.get('type')})")

    if not clips:
        print("✗ No usable segments produced — nothing to assemble.", file=sys.stderr)
        return False

    print(f"\n🎞  Assembling {len(clips)} clip(s) with crossfades...")
    output.parent.mkdir(parents=True, exist_ok=True)
    if not crossfade_concat(clips, str(output), xfade_dur=xfade):
        return False

    total_dur = get_duration(str(output))
    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"\n{'='*60}")
    print("  ✅ MOVIE COMPLETE")
    print(f"{'='*60}")
    print(f"  File:     {output}")
    print(f"  Duration: {total_dur:.1f}s")
    print(f"  Size:     {size_mb:.1f} MB")
    return True


def publish(output: Path, publish_dir: Path, news_date: str | None) -> Path:
    publish_dir.mkdir(parents=True, exist_ok=True)
    from datetime import date
    slug = news_date or date.today().isoformat()
    dest = publish_dir / f"news_{slug}.mp4"
    shutil.copy(str(output), str(dest))
    print(f"  📤 Published: {dest}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--script", required=True, type=Path, help="Path to episode/script JSON")
    ap.add_argument("--footage", type=str, default=None,
                    help="Source talking-head video to reuse for narrated segments")
    ap.add_argument("--studio-blend", type=str, default=None,
                    help="Path to a Blender .blend news-studio asset. When given "
                         "(and --footage is omitted), narrated segments render "
                         "against a static virtual-studio background plate instead "
                         "of reusing source footage — a fully zero-footage mode.")
    ap.add_argument("--studio-camera-presets", type=str, default=None,
                    help="Optional JSON file mapping preset names (e.g. 'anchor_wide') "
                         "to camera object names in --studio-blend, merged over the "
                         "built-in defaults in blender_stage.py")
    ap.add_argument("--studio-default-camera", type=str, default=None,
                    help="Camera preset/name to use for talking segments that don't "
                         "specify their own 'camera' field (default: first preset)")
    ap.add_argument("--blender-bin", type=str, default=None,
                    help="Path to the blender executable (default: $BLENDER_BIN or 'blender' on PATH)")
    ap.add_argument("--studio-width", type=int, default=1280, help="Studio render width (studio mode)")
    ap.add_argument("--studio-height", type=int, default=720, help="Studio render height (studio mode)")
    ap.add_argument("--output", type=Path, default=Path("movie_output.mp4"))

    ap.add_argument("--voice", default=DEFAULT_VOICE, help="edge-tts voice name")
    ap.add_argument("--rate", default="+0%", help="edge-tts speech rate delta")
    ap.add_argument("--pitch", default="+0Hz", help="edge-tts pitch delta")
    ap.add_argument("--xfade", type=float, default=0.5, help="Crossfade duration (s)")
    ap.add_argument("--ticker-text", default=(
        "Open-source script-to-movie pipeline  ●  "
        "Free local TTS + ffmpeg broadcast overlay  ●  "
        "No GPU, no paid API required"
    ))
    ap.add_argument("--no-chyron", action="store_true")
    ap.add_argument("--no-ticker", action="store_true")
    ap.add_argument("--no-live-badge", action="store_true")
    ap.add_argument("--no-time", action="store_true")
    ap.add_argument("--publish", type=Path, default=None,
                    help="Also copy finished movie into this content-library dir as news_<date>.mp4")
    ap.add_argument("--news-date", default=None, help="Date slug to use with --publish (default: today)")
    ap.add_argument("--workdir", type=Path, default=None,
                    help="Scratch directory for intermediate clips (default: <output_dir>/_work)")
    args = ap.parse_args()

    workdir = args.workdir or (args.output.parent / "_work")

    ok = asyncio.run(build_movie(
        script_path=args.script,
        footage=args.footage,
        output=args.output,
        voice=args.voice,
        rate=args.rate,
        pitch=args.pitch,
        xfade=args.xfade,
        ticker_text=args.ticker_text,
        show_chyron=not args.no_chyron,
        show_ticker=not args.no_ticker,
        show_live_badge=not args.no_live_badge,
        show_time=not args.no_time,
        workdir=workdir,
        studio_blend=args.studio_blend,
        studio_camera_presets=args.studio_camera_presets,
        studio_default_camera=args.studio_default_camera,
        blender_bin=args.blender_bin,
        studio_width=args.studio_width,
        studio_height=args.studio_height,
    ))

    if not ok:
        return 1

    if args.publish:
        publish(args.output, args.publish, args.news_date)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

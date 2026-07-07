# script-to-movie

A tiny, **fully open-source** pipeline that turns a JSON script into a
finished broadcast-style video — no GPU, no paid API keys, no cloud
dependency required.

```
script.json  +  existing talking-head footage
        │
        ▼
   script_to_movie.py
        │
        ├─ free local TTS narration      (edge-tts — Microsoft Neural voices)
        ├─ ffmpeg color grade + enhance  (broadcast look)
        ├─ chyron / lower-third / ticker / LIVE badge / clock overlays
        ├─ title cards for intro/outro/bumpers
        ├─ placeholder captions for b-roll slots
        └─ crossfade-transition assembly
        ▼
   finished .mp4
```

## Why this exists

Full AI-anchor pipelines (ComfyUI + Wan/Hunyuan video generation, lipsync
models, LAB color governance, etc.) are powerful but need GPUs, model
downloads, and often paid APIs (ElevenLabs, Fal.ai, Kling...). This tool
is the **zero-dependency fallback / rapid-iteration tier**: reuse any
footage you already have (a single "talking head" clip is enough) and
get a fully produced, narrated, broadcast-styled episode in well under
a minute.

It was extracted and generalized from a working single-purpose demo so
that **any** script and **any** footage can be used — not hardcoded to
one character or show.

## Requirements

- Python 3.9+
- `ffmpeg` / `ffprobe` on PATH
- `pip install edge-tts`
- A DejaVu font (usually preinstalled on Linux at
  `/usr/share/fonts/truetype/dejavu/`) — override `FONT_BOLD`/`FONT_REG`
  at the top of the script if yours live elsewhere.
- **Optional, for zero-footage "virtual anchor desk" mode:** a `blender`
  binary (4.x recommended) and a studio `.blend` asset. See
  [Zero-footage mode](#zero-footage-virtual-anchor-desk-mode) below.

## Quick start

```bash
python3 script_to_movie.py \
  --script examples/sample_episode.json \
  --footage /path/to/any_talking_head_source.mp4 \
  --output out/my_episode.mp4
```

That's it — the tool will:
1. Read every segment in the script
2. Generate free local narration for each "anchor"/"talking" segment
3. Cut a matching window of your source footage and overlay
   chyron / ticker / LIVE badge / clock
4. Build title cards for bumpers/intros/outros
5. Build placeholder captions for b-roll slots
6. Crossfade everything together into one finished MP4

## Zero-footage "virtual anchor desk" mode

Don't have any source footage at all? Swap `--footage` for `--studio-blend`
and point it at a Blender news-studio `.blend` asset. Instead of cutting a
window of real footage, each narrated segment renders against a static
background plate captured from a camera inside the `.blend` scene:

```bash
python3 script_to_movie.py \
  --script examples/studio_test_episode.json \
  --studio-blend /path/to/NewsStudio012.blend \
  --output out/virtual_anchor_episode.mp4
```

Notes:
- Requires a working `blender` binary on PATH, or pass `--blender-bin` /
  set `BLENDER_BIN`.
- Each unique camera angle is rendered once and cached (by blend-file +
  camera + resolution) in `<workdir>/_studio_cache/`, so re-running the
  same script is fast after the first render.
- Pick the camera angle per-segment with a `"camera"` field in the script
  (e.g. `"camera": "anchor_wide"`). Built-in presets (`anchor_wide`,
  `anchor_medium`, `anchor_close`, `anchor_tight`) are defined in
  `blender_stage.py`'s `DEFAULT_CAMERA_PRESETS` — remap them (or pass a
  literal camera object name) with `--studio-camera-presets your_map.json`
  if you swap in a different studio asset.
- `--studio-default-camera` sets the fallback camera for segments that
  don't specify their own `"camera"` field.
- `--studio-width` / `--studio-height` control render resolution
  (default 1280x720).
- This mode still uses the same free local TTS narration and the same
  chyron/ticker/LIVE-badge/clock overlay treatment — the only thing that
  changes is where the background pixels come from.


## Script format

Two JSON shapes are accepted (auto-detected):

**News-broadcast style** (`episode` + `segments`):
```json
{
  "episode": {"title": "My Show — July 5"},
  "segments": [
    {"id": "greeting", "type": "anchor", "script": "Good evening..."},
    {"id": "story_1", "type": "anchor", "script": "Our top story...",
     "lower_third": {"name": "EMILY", "title": "Reporting on Tech"}},
    {"id": "broll_1", "type": "broll", "duration_sec": 5, "notes": "Office B-roll"},
    {"id": "signoff", "type": "anchor", "script": "That's all for today."}
  ]
}
```

**Generic style** (`title` + `segments`):
```json
{
  "title": "My Show",
  "segments": [
    {"id": "intro", "type": "title_card", "duration": 3,
     "lines": [["MY SHOW", 36, "#22D3EE"]]},
    {"id": "seg_a", "type": "talking", "script": "Hello and welcome..."},
    {"id": "outro", "type": "title_card", "duration": 3,
     "lines": [["THANKS FOR WATCHING", 28, "#F8FAFC"]]}
  ]
}
```

| Segment `type` | Behavior |
|---|---|
| `anchor` / `talking` (with `script`) | Narrated talking-head clip: TTS + footage window + chyron/ticker overlay |
| `broll` | Captioned placeholder card (swap in real b-roll footage yourself if you have it) |
| `bumper` / `title_card` / `intro` / `outro` | Title card (uses `lines` if given, else auto-generated from show title) |
| anything else | Skipped with a warning |

## Useful flags

```
--voice en-US-GuyNeural      # any edge-tts voice (run `edge-tts --list-voices`)
--rate +10%  --pitch +2Hz    # tweak delivery
--no-chyron --no-ticker --no-live-badge --no-time
--xfade 0.75                 # crossfade duration between segments
--publish /path/to/content/news --news-date 2026-07-05
                              # copy the result into a content-library
                              # folder as news_<date>.mp4 (compatible with
                              # ingest tools that watch for that naming
                              # convention)
```

## Upgrading later

This tool is intentionally the "tier 0" fallback. When you're ready for
higher production value, the same script JSON can be fed into a full
generative pipeline (ComfyUI + Wan/Hunyuan i2v, canonical-reference
chaining, LAB color governance, lipsync) — this tool doesn't lock you
in, it just gets you a finished video *today* with what you already have.

## License

MIT — see `LICENSE`.

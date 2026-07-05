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

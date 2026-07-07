#!/usr/bin/env python3
"""
blender_stage.py — Renders a still "virtual news-desk" background plate from
a Blender (.blend) studio asset, for use as a zero-footage anchor background
in script_to_movie.py.

This is *not* a full 3D animation pipeline — it renders one still frame per
camera angle (cached, so each unique angle is only rendered once), and that
still is used as a static backdrop behind the usual chyron / ticker / LIVE
badge / clock overlays. That means script_to_movie.py can produce a fully
"virtual anchor desk" episode using nothing but free local TTS narration —
no source footage required at all.

Requires a working `blender` binary. Blender 4.x is recommended, and must
be able to open the .blend file's saved version (open the file once by
hand, or check its header bytes, e.g. `head -c12 file.blend`, which reads
like b'BLENDER-v404' for a file saved with Blender 4.04). Set --blender-bin
or the BLENDER_BIN environment variable if `blender` isn't on PATH.

------------------------------------------------------------
CAMERA PRESETS
------------------------------------------------------------
DEFAULT_CAMERA_PRESETS below maps friendly preset names (used in a script's
per-segment "camera" field, e.g. "anchor_wide") to actual camera *object*
names inside NewsStudio012.blend. These were chosen by rendering a contact
sheet of all 15 cameras in the file and visually picking one establishing/
wide shot and a few medium/close angles on the anchor desk. If you swap in
a different studio .blend, either:
  - rename/re-map the presets below to match its camera objects, or
  - pass a literal camera object name directly in a segment's "camera"
    field (resolve_camera() falls back to treating any unrecognized
    string as a literal camera name).
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

DEFAULT_CAMERA_PRESETS = {
    "anchor_wide": "1200x1200",     # default establishing camera, wide desk shot
    "anchor_medium": "Camera20-05",  # medium shot on the anchor desk
    "anchor_close": "Camera20-08",   # closer-in shot on the anchor desk
    "anchor_tight": "Camera20-11",   # tightest crop on the anchor desk
}

# Rendered in-process by Blender (`blender -b file.blend --python <this> -- args`).
_RENDER_SCRIPT = r'''
import bpy
import sys

argv = sys.argv[sys.argv.index("--") + 1:]
cam_name, out_path, width, height = argv[0], argv[1], int(argv[2]), int(argv[3])

scene = bpy.context.scene
cam = bpy.data.objects.get(cam_name)
if cam is None or cam.type != "CAMERA":
    print(f"CAMERA_NOT_FOUND: {cam_name}")
    sys.exit(1)

scene.camera = cam
try:
    scene.render.engine = "BLENDER_EEVEE_NEXT"
except Exception:
    try:
        scene.render.engine = "BLENDER_EEVEE"
    except Exception:
        pass

scene.render.resolution_x = width
scene.render.resolution_y = height
scene.render.resolution_percentage = 100
scene.render.filepath = out_path
scene.render.image_settings.file_format = "PNG"

try:
    scene.eevee.taa_render_samples = 64
except Exception:
    pass

bpy.ops.render.render(write_still=True)
print(f"RENDER_OK: {out_path}")
'''


def _cache_key(blend_file: str, camera_name: str, width: int, height: int) -> str:
    raw = f"{Path(blend_file).resolve()}::{camera_name}::{width}x{height}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def render_camera_still(
    blend_file: str,
    camera_name: str,
    width: int,
    height: int,
    cache_dir: str,
    blender_bin: str | None = None,
    force: bool = False,
) -> str | None:
    """Render (or reuse a cached render of) a single camera's still frame.

    Returns the path to a PNG on success, or None on failure.
    """
    blender_bin = blender_bin or os.environ.get("BLENDER_BIN", "blender")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    key = _cache_key(blend_file, camera_name, width, height)
    out_path = str(Path(cache_dir) / f"studio_{key}.png")

    if not force and Path(out_path).exists() and Path(out_path).stat().st_size > 0:
        print(f"  ✓ Studio plate (cached): {camera_name} -> {Path(out_path).name}")
        return out_path

    script_path = str(Path(cache_dir) / "_render_stage.py")
    Path(script_path).write_text(_RENDER_SCRIPT)

    cmd = [
        blender_bin, "-b", blend_file,
        "--python", script_path,
        "--", camera_name, out_path, str(width), str(height),
    ]
    print(f"  → Rendering studio plate: {camera_name} ({width}x{height})")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        print(f"  ✗ Blender binary not found: {blender_bin} "
              f"(set --blender-bin or BLENDER_BIN)", file=sys.stderr)
        return None
    except subprocess.TimeoutExpired:
        print("  ✗ Blender render timed out", file=sys.stderr)
        return None

    if "RENDER_OK" not in r.stdout or not Path(out_path).exists():
        print(
            f"  ✗ Blender render failed for camera '{camera_name}':\n"
            f"{r.stdout[-800:]}\n{r.stderr[-800:]}",
            file=sys.stderr,
        )
        return None

    print(f"  ✓ Studio plate rendered: {Path(out_path).name}")
    return out_path


def resolve_camera(preset_or_name: str | None, presets: dict[str, str]) -> str:
    """Map a segment's 'camera' field to an actual camera object name.

    If the value matches a known preset key, use its mapped camera name.
    Otherwise assume the caller already gave a literal camera object name
    that exists in the .blend file, and pass it through unchanged. If no
    value is given at all, fall back to the first configured preset.
    """
    if not preset_or_name:
        return next(iter(presets.values()))
    return presets.get(preset_or_name, preset_or_name)


def load_presets(path: str | None) -> dict[str, str]:
    """Load a JSON {preset_name: camera_object_name} map, merged over the
    built-in defaults. Returns defaults unchanged if path is None."""
    presets = dict(DEFAULT_CAMERA_PRESETS)
    if path:
        import json
        overrides = json.loads(Path(path).read_text())
        presets.update(overrides)
    return presets

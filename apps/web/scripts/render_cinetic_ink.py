"""Bake Cinetic's Python Jump ink splash into a transparent sprite sheet.

Runs Cinetic's original `examples/jump/spring.py` `flourish()` layers (NumPy +
OpenCV domain-warped pigment plate and two 700-drop ballistic ink layers) and
packs the expansion frames into one lossless WebP sprite sheet consumed by
`src/components/InkJumpMark.tsx`.

Reproduce (requires Python 3.10+, numpy, opencv-python-headless, skia-python, pillow):
    uv run --with numpy --with opencv-python-headless --with skia-python --with pillow \
        python apps/web/scripts/render_cinetic_ink.py

Set CINETIC_REPO to point at a local checkout of https://github.com/Leonxlnx/cinetic.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2 as cv
import numpy as np
import skia as sk
from PIL import Image

CINETIC_REPO = Path(os.environ.get("CINETIC_REPO", "/tmp/cinetic-review"))
JUMP_DIR = CINETIC_REPO / "examples" / "jump"
if not (JUMP_DIR / "spring.py").exists():
    raise SystemExit(f"Cinetic Jump example not found in {JUMP_DIR}; set CINETIC_REPO.")

sys.path.insert(0, str(JUMP_DIR))
import spring  # noqa: E402

# Warm cinnabar / amber palette derived from the workbench accent (#a94f38),
# shaped to spring.py's six-slot ink contract:
# [shadow, body-1, body-2, highlight, rim-droplet-1, rim-droplet-2].
BRAND_INKS = ("5E1F14", "A93B26", "D9653B", "F6BE82", "C97A24", "F0C86E")

FRAMES = 28
COLS = 7
ROWS = 4
CELL_W, CELL_H = 240, 168
ORIGIN_X, ORIGIN_Y = CELL_W // 2, 96
SCALE = 0.082

# Runtime opacity envelope lives in InkJumpMark.tsx so the splash settles into
# a quiet, dry ink stain; the preview strip below simulates that envelope.
OUT_NAME = Path(__file__).resolve().parents[1] / "src" / "assets" / "cinetic-ink-splash.webp"


def render_sheet() -> None:
    cv.setNumThreads(2)
    sheet = np.zeros((ROWS * CELL_H, COLS * CELL_W, 4), np.uint8)
    for i in range(FRAMES):
        progress = i / (FRAMES - 1)
        age = 0.8 + (60.0 - 0.8) * (progress ** 1.12)
        surface = sk.Surface(CELL_W, CELL_H)
        canvas = surface.getCanvas()
        canvas.clear(0)
        canvas.translate(ORIGIN_X, ORIGIN_Y)
        canvas.scale(SCALE, SCALE)
        for layer in (0, 1):
            spring.flourish(canvas, age, BRAND_INKS, layer)
        rgba = surface.makeImageSnapshot().toarray(
            colorType=sk.kRGBA_8888_ColorType,
            alphaType=sk.kUnpremul_AlphaType,
        )
        col, row = i % COLS, i // COLS
        sheet[row * CELL_H:(row + 1) * CELL_H, col * CELL_W:(col + 1) * CELL_W] = rgba

    image = Image.fromarray(sheet, "RGBA")
    image.save(OUT_NAME, format="WEBP", lossless=True, method=6)

    # Preview strip over both light paper and dark surface for inspection.
    picks = [0, 5, 10, 16, 23, 27]
    for label, bg in (("light", (250, 249, 246, 255)), ("dark", (37, 36, 33, 255))):
        tiles = []
        for idx in picks:
            c, r = idx % COLS, idx // COLS
            cell = image.crop((c * CELL_W, r * CELL_H, (c + 1) * CELL_W, (r + 1) * CELL_H))
            # Simulate the resting fade of the final frames.
            alpha_scale = 1.0 if idx < 23 else (0.55 if idx < 27 else 0.38)
            a = cell.getchannel("A").point(lambda v: int(v * alpha_scale))
            cell.putalpha(a)
            plate_bg = Image.new("RGBA", (CELL_W, CELL_H), bg)
            plate_bg.alpha_composite(cell)
            tiles.append(plate_bg)
        strip = Image.new("RGBA", (CELL_W * len(tiles), CELL_H))
        for t, tile in enumerate(tiles):
            strip.paste(tile, (t * CELL_W, 0))
        strip.save(f"/tmp/qna-demo/ink-sprite-{label}.png")

    kb = OUT_NAME.stat().st_size / 1024
    print(f"Wrote {OUT_NAME} ({kb:.1f} KiB), {COLS}x{ROWS} cells of {CELL_W}x{CELL_H}")


if __name__ == "__main__":
    render_sheet()

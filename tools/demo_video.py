"""Turns the frames recorded by frontend/tests/browser/demo-record.mjs into demonstration videos.

    node frontend/tests/browser/demo-record.mjs <frames>     (in frontend/)
    python tools/demo_video.py <frames> <videos>

For every scene: <videos>/<id>.webm (a title card, then the screen with a caption band under it) and <id>.png (a
still from the middle, for a poster); and demo-all.webm with every scene in a row. WebM (VP8) needs only OpenCV
(opencv-python), no other program. Captions are the ones the recorder said, at the moment it said them.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FPS = 12
BAND = 110                     # caption band under the screen, in pixels
TITLE_SECONDS = 2.2
DARK = (20, 22, 26)
ACCENT = (249, 115, 22)
LIGHT = (240, 238, 232)
MUTED = (160, 164, 172)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = (["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"] if bold else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"])
    for name in names:
        for folder in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/Library/Fonts"):
            path = Path(folder) / name
            if path.exists():
                return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def wrap(draw: ImageDraw.ImageDraw, text: str, face, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        test = f"{line} {word}".strip()
        if draw.textlength(test, font=face) <= width or not line:
            line = test
        else:
            lines.append(line)
            line = word
    return [*lines, line] if line else lines


class Painter:
    def __init__(self, width: int, height: int, total: int) -> None:
        self.width, self.height, self.total = width, height, total
        self.caption_face = font(30)
        self.small = font(22)
        self.title_face = font(64, bold=True)
        self.number_face = font(30, bold=True)

    def title_card(self, number: int, title: str) -> np.ndarray:
        image = Image.new("RGB", (self.width, self.height + BAND), DARK)
        draw = ImageDraw.Draw(image)
        draw.rectangle([0, 0, 14, self.height + BAND], fill=ACCENT)
        draw.text((120, (self.height + BAND) // 2 - 110), f"PART {number} OF {self.total}", font=self.number_face, fill=ACCENT)
        y = (self.height + BAND) // 2 - 50
        for line in wrap(draw, title, self.title_face, self.width - 240):
            draw.text((120, y), line, font=self.title_face, fill=LIGHT)
            y += 80
        draw.text((120, self.height + BAND - 90), "Analysis — product demonstration", font=self.small, fill=MUTED)
        return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)

    def frame(self, screen: np.ndarray, caption: str, title: str) -> np.ndarray:
        if screen.shape[1] != self.width or screen.shape[0] != self.height:
            screen = cv2.resize(screen, (self.width, self.height), interpolation=cv2.INTER_AREA)
        band = Image.new("RGB", (self.width, BAND), DARK)
        draw = ImageDraw.Draw(band)
        draw.rectangle([0, 0, self.width, 4], fill=ACCENT)
        draw.text((32, 16), title.upper(), font=self.small, fill=ACCENT)
        lines = wrap(draw, caption, self.caption_face, self.width - 64)[:2]
        y = 46 if len(lines) == 1 else 40
        for line in lines:
            draw.text((32, y), line, font=self.caption_face, fill=LIGHT)
            y += 34
        return np.vstack([screen, cv2.cvtColor(np.asarray(band), cv2.COLOR_RGB2BGR)])


def scene_frames(folder: Path, scene: dict, painter: Painter, number: int):
    """Yields the scene's video frames: the title card, then the screen at FPS with the caption of the moment."""
    card = painter.title_card(number, scene["title"])
    for _ in range(int(TITLE_SECONDS * FPS)):
        yield card
    frames = scene["frames"]
    if not frames:
        return
    captions = scene["captions"]
    start, end = frames[0][0], max(scene.get("ended", frames[-1][0]), frames[-1][0])
    index, shown, last = 0, None, None
    step = 1 / FPS
    moment = start
    while moment <= end:
        while index + 1 < len(frames) and frames[index + 1][0] <= moment:
            index += 1
        if shown != index:
            screen = cv2.imread(str(folder / frames[index][1]))
            if screen is not None:
                last = screen
            shown = index
        said = [text for at, text in captions if at <= moment]
        if last is not None:
            yield painter.frame(last, said[-1] if said else scene["title"], scene["title"])
        moment += step


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("frames", type=Path)
    parser.add_argument("videos", type=Path)
    args = parser.parse_args()
    meta = json.loads((args.frames / "scenes.json").read_text(encoding="utf-8"))
    width, height = int(meta["width"]), int(meta["height"])
    scenes = [s for s in meta["scenes"] if s["frames"]]
    args.videos.mkdir(parents=True, exist_ok=True)
    painter = Painter(width, height, len(scenes))
    size = (width, height + BAND)
    codec = cv2.VideoWriter_fourcc(*"VP80")
    everything = cv2.VideoWriter(str(args.videos / "demo-all.webm"), codec, FPS, size)
    if not everything.isOpened():
        print("OpenCV cannot write WebM (VP8) here", file=sys.stderr)
        return 1
    for number, scene in enumerate(scenes, 1):
        path = args.videos / f"{scene['id']}.webm"
        writer = cv2.VideoWriter(str(path), codec, FPS, size)
        frames = list(scene_frames(args.frames, scene, painter, number))
        for frame in frames:
            writer.write(frame)
            everything.write(frame)
        writer.release()
        middle = frames[int(TITLE_SECONDS * FPS) + (len(frames) - int(TITLE_SECONDS * FPS)) // 2]
        cv2.imwrite(str(args.videos / f"{scene['id']}.png"), middle)
        problems = f"; problem: {scene['problems'][0]}" if scene.get("problems") else ""
        print(f"{path.name}: {len(frames) / FPS:.0f} s, {path.stat().st_size / 1e6:.1f} MB{problems}")
    everything.release()
    total = args.videos / "demo-all.webm"
    print(f"{total.name}: {total.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

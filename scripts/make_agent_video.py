#!/usr/bin/env python3
"""Compose the camera frames and agent output into a stacked MP4.

Layout: camera on top, agent events on the bottom. Frames come from
record_frames.py; text comes from the agent's JSONL trace.
"""

import argparse
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

WIDTH = 1280
TOP_HEIGHT = 720
BOTTOM_HEIGHT = 360
BG = (11, 16, 32)
PANEL = (10, 14, 27)
TEXT = (224, 230, 240)
MUTED = (143, 161, 191)
CYAN = (94, 234, 255)
ORANGE = (255, 159, 28)
RED = (255, 107, 107)


def font_path():
    for candidate in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def load_font(size):
    path = font_path()
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def wrap_lines(text, width):
    return textwrap.wrap(
        str(text),
        width=width,
        break_long_words=True,
        break_on_hyphens=False,
        replace_whitespace=False,
    ) or [""]


def format_event(event):
    kind = event.get("event", "")
    if kind == "fast_path":
        return f"FAST  {event.get('command', '')}"
    if kind == "turn":
        return f"TURN  {event.get('token', '')}"
    if kind == "action":
        steps = event.get("steps") or []
        parts = []
        for step in steps:
            if isinstance(step, dict):
                name = step.get("action", "?")
                if "x" in step and "y" in step:
                    parts.append(f"{name}({step['x']},{step['y']})")
                elif "text_chars" in step:
                    parts.append(f"{name}({step['text_chars']} chars)")
                else:
                    parts.append(name)
            else:
                parts.append(str(step))
        return "ACTION  " + ", ".join(parts)
    if kind == "result":
        state = event.get("state") or {}
        obj = state.get("object_pos_w")
        z = f"{obj[2]:.3f}" if isinstance(obj, list) and len(obj) > 2 else "-"
        tcp = state.get("tcp_pos_w")
        tcp_s = (
            f"{tcp[0]:.3f},{tcp[1]:.3f},{tcp[2]:.3f}"
            if isinstance(tcp, list) and len(tcp) > 2
            else "-"
        )
        parts = [
            f"RESULT  halt={str(bool(event.get('halt'))).lower()}",
            f"reason={event.get('halt_reason') or '-'}",
            f"object_z={z}",
            f"tcp={tcp_s}",
        ]
        if event.get("ms") is not None:
            parts.append(f"{event['ms']}ms")
        return "  ".join(parts)
    if kind == "done":
        return "DONE  " + str(event.get("message", ""))
    if kind == "error":
        return "ERROR  " + str(event.get("message", ""))
    return kind.upper() + "  " + json.dumps(event, ensure_ascii=False)[:300]


def load_frames(frames_dir):
    meta = Path(frames_dir) / "frames.jsonl"
    frames = []
    for line in meta.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        path = Path(frames_dir) / entry["file"]
        if path.is_file():
            frames.append({"t": float(entry["t"]), "path": path})
    frames.sort(key=lambda item: item["t"])
    return frames


def load_events(trace_path):
    events = []
    for line in Path(trace_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "t" in event and "event" in event:
            events.append(event)
    events.sort(key=lambda item: int(item["t"]))
    return events


def compose(frame_path, events, frame_time, title, fonts):
    frame = Image.open(frame_path).convert("RGB")
    canvas = Image.new("RGB", (WIDTH, TOP_HEIGHT + BOTTOM_HEIGHT), BG)
    top = ImageOps.contain(frame, (WIDTH, TOP_HEIGHT), Image.Resampling.LANCZOS)
    x = (WIDTH - top.width) // 2
    y = (TOP_HEIGHT - top.height) // 2
    canvas.paste(top, (x, y))

    draw = ImageDraw.Draw(canvas)
    draw.rectangle(
        [0, TOP_HEIGHT, WIDTH, TOP_HEIGHT + BOTTOM_HEIGHT], fill=PANEL
    )
    draw.line([(0, TOP_HEIGHT), (WIDTH, TOP_HEIGHT)], fill=(35, 48, 77), width=2)
    draw.text((24, TOP_HEIGHT + 14), title, font=fonts["title"], fill=CYAN)
    draw.text(
        (WIDTH - 180, TOP_HEIGHT + 18),
        "AGENT OUTPUT",
        font=fonts["small"],
        fill=ORANGE,
    )

    frame_ms = int(frame_time * 1000)
    visible = [event for event in events if int(event["t"]) <= frame_ms]
    lines = []
    for event in visible:
        color = MUTED
        if event.get("event") == "done":
            color = CYAN
        elif event.get("event") == "error":
            color = RED
        elif event.get("event") == "result" and event.get("halt"):
            color = RED
        for wrapped in wrap_lines(format_event(event), 112):
            lines.append((wrapped, color))

    line_height = 22
    max_lines = max(1, (BOTTOM_HEIGHT - 58) // line_height)
    lines = lines[-max_lines:]
    ly = TOP_HEIGHT + 48
    for text, color in lines:
        draw.text((24, ly), text, font=fonts["log"], fill=color)
        ly += line_height
    return canvas


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames-dir", required=True)
    parser.add_argument("--trace", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--fps", type=float, default=10.0)
    parser.add_argument("--title", default="Opensky × IsaacLab · local Qwen4 pick")
    args = parser.parse_args()

    frames = load_frames(args.frames_dir)
    if not frames:
        raise SystemExit("No recorded frames. Did the recorder run?")
    events = load_events(args.trace)

    out = Path(args.out) if args.out else Path(args.frames_dir) / "pick.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    composite = Path(args.frames_dir) / "composite"
    if composite.exists():
        shutil.rmtree(composite)
    composite.mkdir(parents=True)

    fonts = {
        "title": load_font(20),
        "small": load_font(13),
        "log": load_font(15),
    }
    for index, item in enumerate(frames):
        image = compose(
            item["path"], events, item["t"], args.title, fonts
        )
        image.save(composite / f"frame_{index:06d}.jpg", quality=86)

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg is required to encode the video.")
    command = [
        ffmpeg,
        "-y",
        "-framerate",
        f"{max(1.0, args.fps):g}",
        "-i",
        str(composite / "frame_%06d.jpg"),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-2000:], file=sys.stderr)
        raise SystemExit("ffmpeg failed")
    duration = len(frames) / max(1.0, args.fps)
    print(f"video: {out} ({len(frames)} frames, {duration:.1f}s)", flush=True)


if __name__ == "__main__":
    main()

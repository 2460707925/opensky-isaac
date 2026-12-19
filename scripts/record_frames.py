#!/usr/bin/env python3
"""Record JPEG frames from opensky-robot/1 /rbp/observe while an agent runs.

The recorder is intentionally dependency-free (Python standard library only).
Frames are written with timestamps so a later compositor can line them up with
the agent trace without assuming a constant frame interval.
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.request
from pathlib import Path


def observe(base, timeout):
    with urllib.request.urlopen(base + "/rbp/observe", timeout=timeout) as response:
        return json.loads(response.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bridge", default="http://127.0.0.1:8765")
    parser.add_argument("--out", required=True)
    parser.add_argument("--fps", type=float, default=10.0)
    parser.add_argument("--stop-file", default="")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stop = Path(args.stop_file) if args.stop_file else out / "stop"
    if stop.exists():
        stop.unlink()

    meta = (out / "frames.jsonl").open("a", encoding="utf-8")
    interval = 1.0 / max(0.5, args.fps)
    next_at = time.monotonic()
    count = 0
    errors = 0
    print(f"[record] {args.bridge} -> {out} at {args.fps:g} fps", file=sys.stderr, flush=True)

    try:
        while not stop.exists():
            started = time.monotonic()
            try:
                observation = observe(args.bridge, args.timeout)
                jpeg = base64.b64decode(observation["frame"]["jpeg"])
                name = f"frame_{count:06d}.jpg"
                (out / name).write_bytes(jpeg)
                meta.write(
                    json.dumps(
                        {
                            "file": name,
                            "t": time.time(),
                            "frame_id": observation["frame"].get("frame_id"),
                        }
                    )
                    + "\n"
                )
                meta.flush()
                count += 1
            except Exception as exc:  # noqa: BLE001 - keep recording through a hiccup
                errors += 1
                if errors <= 3:
                    print(f"[record] skipped frame: {exc}", file=sys.stderr, flush=True)
            next_at += interval
            delay = next_at - time.monotonic()
            if delay < 0:
                next_at = time.monotonic()
                delay = 0
            time.sleep(max(0.0, delay))
    finally:
        meta.close()
        print(f"[record] wrote {count} frames ({errors} skipped)", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()

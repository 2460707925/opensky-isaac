#!/usr/bin/env python3
"""Smoke-test an opensky-robot/1 bridge: health, info, hold, click, state.

Usage:
  python3 check_bridge.py --port 8765 --x 500 --y 560
  python3 check_bridge.py --port 8765 --skip-safety   # skip the hold probe
"""

import argparse
import base64
import json
import urllib.error
import urllib.request
from pathlib import Path


def get(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def get_json(url, timeout=30):
    return json.loads(get(url, timeout=timeout))


def post(url, payload, timeout=180):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def save_frame(base, path):
    """Prefer the JSON observation endpoint; fall back to the raw /screen stream."""
    try:
        observation = get_json(base + "/rbp/observe")
        frame = observation["frame"]
        path.write_bytes(base64.b64decode(frame["jpeg"]))
        return observation
    except (urllib.error.HTTPError, KeyError, ValueError, TypeError):
        path.write_bytes(get(base + "/screen"))
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--x", type=float, default=500)
    parser.add_argument("--y", type=float, default=560)
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent.parent / "runs"),
    )
    parser.add_argument("--skip-safety", action="store_true")
    args = parser.parse_args()
    base = f"http://{args.host}:{args.port}"

    health = get_json(base + "/health")
    print("health:", json.dumps(health, indent=2))
    try:
        info = get_json(base + "/rbp/info")
        print("protocol:", info.get("protocol"), "task:", info.get("task"))
    except urllib.error.HTTPError:
        print("protocol: legacy bridge (no /rbp/info)")
    try:
        view = get(base + "/view")
        print("view:", "ok" if b"E-STOP" in view else "FAIL (no E-STOP)")
    except urllib.error.HTTPError:
        print("view: unavailable")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    before = out / "before.jpg"
    save_frame(base, before)
    print("saved", before)

    if not args.skip_safety:
        post(base + "/rbp/hold", {"reason": "smoke-test"})
        blocked = post(
            base + "/rbp/act",
            {"steps": [{"action": "click", "x": args.x, "y": args.y}]},
        )
        print("hold probe:", "halt=" + str(blocked.get("halt")), blocked.get("text"))
        post(base + "/rbp/resume", {})
        if not blocked.get("halt"):
            raise SystemExit("FAIL: the bridge accepted an action while held")
        print("hold probe: PASS")

    result = post(
        base + "/rbp/act",
        {"steps": [{"action": "click", "x": args.x, "y": args.y}]},
    )
    print("act:", result.get("text"))
    print("halt:", result.get("halt"))
    print("state:", json.dumps(result.get("state"), indent=2))

    after = out / "after.jpg"
    save_frame(base, after)
    print("saved", after)


if __name__ == "__main__":
    main()

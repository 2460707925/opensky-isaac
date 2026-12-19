#!/usr/bin/env python3
"""对桥接服务做一次冒烟测试：健康检查 -> 截图 -> 点击 -> 再截图 -> 状态。

用法：
  python3 check_bridge.py --port 8765 --x 500 --y 560
"""

import argparse
import json
import urllib.request
from pathlib import Path


def get(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def post(url, payload, timeout=180):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--x", type=float, default=500)
    parser.add_argument("--y", type=float, default=560)
    parser.add_argument("--out-dir", default=str(Path(__file__).resolve().parent.parent / "runs"))
    args = parser.parse_args()
    base = f"http://{args.host}:{args.port}"

    health = json.loads(get(base + "/health"))
    print("health:", json.dumps(health, indent=2))

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "before.jpg").write_bytes(get(base + "/screen"))
    print("saved", out / "before.jpg")

    result = post(base + "/act", {"steps": [{"action": "click", "x": args.x, "y": args.y}]})
    print("act:", result.get("text"))
    print("state:", json.dumps(result.get("state"), indent=2))

    (out / "after.jpg").write_bytes(get(base + "/screen"))
    print("saved", out / "after.jpg")


if __name__ == "__main__":
    main()

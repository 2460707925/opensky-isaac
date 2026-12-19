"""极简 OpenAI-compatible mock VLM，用于在没有接入 strata 时演练整条链路。

它不依赖任何模型，只按对话轮次返回脚本化的 desktop 工具调用：

  第 1 轮 -> click    (MOCK_X, MOCK_Y)
  第 2 轮 -> double_click（同一点，闭合夹爪）
  第 3 轮 -> 文本答案

用法：

  python mock_vlm.py --port 8000 --x 500 --y 560

  ISAAC_VLM_BASE_URL=http://127.0.0.1:8000/v1 \
  ISAAC_VLM_MODEL=strata-mock \
  node agent/opensky_isaac_agent.js --request "pick up the cube"

真实 strata 就绪后，把 ISAAC_VLM_BASE_URL / ISAAC_VLM_MODEL 换成它的
/v1 地址和模型名即可，本文件不必再启动。
"""

from __future__ import annotations

import argparse
import json
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = None


def tool_call(name: str, steps: list):
    return [
        {
            "id": "call_" + uuid.uuid4().hex[:8],
            "type": "function",
            "function": {"name": name, "arguments": json.dumps({"steps": steps})},
        }
    ]


class Handler(BaseHTTPRequestHandler):
    server_version = "MockVLM/1.0"

    def log_message(self, fmt, *args):
        print(f"[mock-vlm] {fmt % args}", flush=True)

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            self._json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": "strata-mock",
                            "object": "model",
                            "owned_by": "local",
                            "created": int(time.time()),
                        }
                    ],
                },
            )
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception as exc:
            self._json(400, {"error": {"message": str(exc)}})
            return

        messages = body.get("messages") or []
        has_tools = bool(body.get("tools"))
        tool_turns = 0
        for message in messages:
            if message.get("role") == "tool":
                tool_turns += 1

        model = body.get("model") or "strata-mock"
        message = {"role": "assistant", "content": None}
        finish = "stop"

        if has_tools and tool_turns == 0:
            steps = [{"action": "click", "x": ARGS.x, "y": ARGS.y}]
            if ARGS.combined:
                steps.append(
                    {"action": "double_click", "x": ARGS.x, "y": ARGS.y}
                )
            message["tool_calls"] = tool_call("desktop", steps)
            finish = "tool_calls"
        elif has_tools and tool_turns == 1 and not ARGS.combined:
            message["tool_calls"] = tool_call(
                "desktop",
                [{"action": "double_click", "x": ARGS.x, "y": ARGS.y}],
            )
            finish = "tool_calls"
        else:
            message["content"] = (
                "Scripted mock finished: clicked the target, moved the arm, "
                "and closed the gripper. Swap in strata for real reasoning."
            )

        self._json(
            200,
            {
                "id": "chatcmpl-" + uuid.uuid4().hex[:12],
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {"index": 0, "message": message, "finish_reason": finish}
                ],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            },
        )


def main():
    global ARGS
    parser = argparse.ArgumentParser(description="Scripted mock VLM for the Isaac bridge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--x", type=float, default=500.0, help="normalized click x (0..1000)")
    parser.add_argument("--y", type=float, default=500.0, help="normalized click y (0..1000)")
    parser.add_argument(
        "--combined",
        action="store_true",
        help="send click + double_click in one tool call (one-reply pick)",
    )
    ARGS = parser.parse_args()
    server = ThreadingHTTPServer((ARGS.host, ARGS.port), Handler)
    server.daemon_threads = True
    print(
        f"[mock-vlm] listening on http://{ARGS.host}:{ARGS.port}/v1 "
        f"(click at {ARGS.x}, {ARGS.y})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

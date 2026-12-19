"""IsaacLab <-> Opensky 桥接服务。

把 IsaacLab 环境包装成一个"可被桌面 agent 操控的屏幕"：

  GET  /health          健康检查
  GET  /state           机器人 / 物体状态
  GET  /screen          当前相机画面（JPEG，兼容旧客户端）
  POST /act             {"steps": [...]} 执行 opensky desktop 工具的动作
  POST /reset           重置环境
  GET  /rbp/info        opensky-robot/1 能力声明
  GET  /rbp/observe     新协议：相机 + 状态
  POST /rbp/act         新协议动作端点（含 halt）
  POST /rbp/goto        新协议指针端点
  POST /rbp/reset       新协议重置端点
  POST /rbp/hold        软件急停：在仿真步之间停止
  POST /rbp/resume      解除 hold
  GET  /view            浏览器观察 / E-STOP / 人工接管页

动作映射（MVP）：
  click / move / double_click / right_click
      -> 把像素反投影成世界坐标点，作为 Franka 末端 TCP 的目标位置
  double_click 额外闭合夹爪；right_click 打开夹爪
  type "close|open|home|reset"
  wait / label / box / line
  其它动作返回不支持提示，不中断会话

运行（推荐 headless + camera）：

  conda run -n env_isaaclab --no-capture-output python isaac_bridge.py \
      --headless --enable_cameras --host 127.0.0.1 --port 8765

注意：本文件只绑定 127.0.0.1，不暴露到网络。
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import queue
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# Isaac Sim 启动（必须在其它 omni / isaaclab 导入之前）
# ---------------------------------------------------------------------------

from isaaclab.app import AppLauncher  # noqa: E402  (导入不等价于启动 kit)

parser = argparse.ArgumentParser(description="IsaacLab bridge for Opensky")
parser.add_argument("--task", type=str, default="Isaac-Lift-Cube-Franka-IK-Abs-v0")
parser.add_argument("--host", type=str, default="127.0.0.1")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--width", type=int, default=640)
parser.add_argument("--height", type=int, default=480)
parser.add_argument("--cam-pos", type=float, nargs=3, default=(1.45, 0.0, 1.25))
parser.add_argument("--cam-target", type=float, nargs=3, default=(0.5, 0.0, 0.05))
parser.add_argument("--focal-length", type=float, default=24.0)
parser.add_argument("--hover", type=float, default=0.02, help="点击目标在表面法向上的悬停高度 (m)")
parser.add_argument("--grasp-depth", type=float, default=0.035, help="double_click 时从表面向下压的深度 (m)")
parser.add_argument("--lift-height", type=float, default=0.10, help="闭合夹爪后抬升的高度 (m)")
parser.add_argument("--plane-z", type=float, default=0.02, help="背景像素射线求交平面高度 (m)")
parser.add_argument(
    "--object-pos",
    type=float,
    nargs=2,
    default=(0.04, 0.12),
    metavar=("X", "Y"),
    help="物体相对默认位置的水平偏移 (m)；默认不再正对夹爪下方",
)
parser.add_argument(
    "--object-yaw",
    type=float,
    default=0.0,
    help="物体相对默认朝向的 yaw 偏移 (rad)",
)
parser.add_argument(
    "--object-range",
    type=float,
    nargs=3,
    default=None,
    metavar=("X", "Y", "YAW"),
    help="在 ±X/±Y/±YAW 内随机放置物体；设置后忽略 --object-pos/--object-yaw",
)
parser.add_argument("--settle-steps", type=int, default=10, help="每个动作后的仿真步数")
parser.add_argument("--gripper-steps", type=int, default=15, help="开/合夹爪后的仿真步数")
parser.add_argument("--max-depth", type=float, default=8.0)
AppLauncher.add_app_launcher_args(parser)

args_cli = parser.parse_args()
args_cli.enable_cameras = True  # 本桥接必须有相机

app_launcher = AppLauncher(args_cli)
simulation_app = app_launcher.app

# ---------------------------------------------------------------------------
# 以下导入依赖 kit，必须在 AppLauncher 之后
# ---------------------------------------------------------------------------

import gymnasium as gym  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402

import isaaclab_tasks  # noqa: F401,E402  (注册任务)

from env_cfg import make_lift_cfg  # noqa: E402
from geometry import (  # noqa: E402
    frame_pose_from_world,
    quat_inv,
    quat_mul,
    quat_rotate,
    pixel_to_world,
    world_to_frame,
)


# ---------------------------------------------------------------------------
# 仿真状态与动作执行
# ---------------------------------------------------------------------------


@dataclass
class Command:
    kind: str
    steps: list
    future: Future


class Halted(Exception):
    """A software hold arrived while a batch was executing."""


class SimBridge:
    def __init__(self, env, args):
        self.env = env
        self.args = args
        self.robot = env.scene["robot"]
        self.object = env.scene["object"]
        self.camera = env.scene["camera"]
        self.body_idx = self.robot.body_names.index("panda_hand")

        arm_cfg = env.cfg.actions.arm_action
        if getattr(arm_cfg, "body_offset", None) is not None:
            self.tcp_offset = np.asarray(arm_cfg.body_offset.pos, dtype=np.float64)
        else:
            self.tcp_offset = np.zeros(3, dtype=np.float64)

        self.lock = threading.Lock()
        self.frame_info = None
        self.state = {}
        self.cmds: queue.Queue[Command] = queue.Queue()
        self.stop = threading.Event()
        # Set by POST /rbp/hold from another thread; checked between sim steps.
        self.halt = threading.Event()
        self.halt_reason = ""

        self.gripper = 1.0
        self.last_point_w = None
        self.last_action = self._hold_action()

        # 让机器人先稳定在 reset 姿态，再记录 hold 动作
        self.env.step(self.last_action)
        self._capture()
        self.home_point_w = self._tcp_pos_w().copy()
        self.home_action = self._hold_action()

        self.step_dt = float(env.step_dt)

    # -- 状态读取 ---------------------------------------------------------

    def _root_pose(self):
        return (
            self.robot.data.root_pos_w[0].detach().cpu().numpy(),
            self.robot.data.root_quat_w[0].detach().cpu().numpy(),
        )

    def _tcp_pos_w(self) -> np.ndarray:
        hand_pos = self.robot.data.body_pos_w[0, self.body_idx].detach().cpu().numpy()
        hand_quat = self.robot.data.body_quat_w[0, self.body_idx].detach().cpu().numpy()
        return hand_pos + quat_rotate(hand_quat, self.tcp_offset)

    def _tcp_pose_b(self):
        """当前 TCP 在机器人 root 系下的位姿 (pos, quat)。"""
        hand_pos_w = self.robot.data.body_pos_w[0, self.body_idx].detach().cpu().numpy()
        hand_quat_w = self.robot.data.body_quat_w[0, self.body_idx].detach().cpu().numpy()
        tcp_w = hand_pos_w + quat_rotate(hand_quat_w, self.tcp_offset)
        root_pos, root_quat = self._root_pose()
        return frame_pose_from_world(tcp_w, hand_quat_w, root_pos, root_quat)

    def _hold_action(self) -> torch.Tensor:
        pos_b, quat_b = self._tcp_pose_b()
        return self._action_from_base(pos_b, quat_b, self.gripper)

    def _action_from_base(self, pos_b, quat_b, gripper) -> torch.Tensor:
        return torch.tensor(
            [[*pos_b.tolist(), *quat_b.tolist(), float(gripper)]],
            dtype=torch.float32,
            device=self.env.device,
        )

    def _action_for_point(self, point_w, gripper=None) -> torch.Tensor:
        """把世界坐标目标点转成 IK-Abs 指令，保持当前末端朝向。"""
        if gripper is None:
            gripper = self.gripper
        hand_quat_w = self.robot.data.body_quat_w[0, self.body_idx].detach().cpu().numpy()
        root_pos, root_quat = self._root_pose()
        pos_b = world_to_frame(point_w, root_pos, root_quat)
        quat_b = quat_mul(quat_inv(root_quat), hand_quat_w)
        return self._action_from_base(pos_b, quat_b, gripper)

    def _capture(self):
        rgb = self.camera.data.output["rgb"][0].detach().cpu().numpy()
        depth = self.camera.data.output["distance_to_image_plane"][0].detach().cpu().numpy()
        rgb = np.asarray(rgb, dtype=np.uint8)[..., :3]
        if depth.ndim == 3:
            depth = np.asarray(depth, dtype=np.float32)[..., 0]
        else:
            depth = np.asarray(depth, dtype=np.float32)

        image = Image.fromarray(rgb)
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=85)

        intrinsic = self.camera.data.intrinsic_matrices[0].detach().cpu().numpy()
        cam_pos = self.camera.data.pos_w[0].detach().cpu().numpy()
        cam_quat_ros = self.camera.data.quat_w_ros[0].detach().cpu().numpy()

        ee_pos = self.robot.data.body_pos_w[0, self.body_idx].detach().cpu().numpy()
        tcp_pos = self._tcp_pos_w()
        object_pos = self.object.data.root_pos_w[0].detach().cpu().numpy()

        with self.lock:
            stamp = time.time()
            self.frame_info = {
                "jpeg": buf.getvalue(),
                "depth": depth,
                "intrinsic": intrinsic,
                "cam_pos": cam_pos,
                "cam_quat_ros": cam_quat_ros,
                "width": int(rgb.shape[1]),
                "height": int(rgb.shape[0]),
                "stamp": stamp,
                "frame_id": self.state.get("frame_id", 0) + 1,
            }
            self.state = {
                "frame_id": self.frame_info["frame_id"],
                "stamp": stamp,
                "image_width": int(rgb.shape[1]),
                "image_height": int(rgb.shape[0]),
                "ee_pos_w": [float(x) for x in ee_pos],
                "tcp_pos_w": [float(x) for x in tcp_pos],
                "object_pos_w": [float(x) for x in object_pos],
                "gripper": float(self.gripper),
                "holding": bool(self.gripper < 0 and float(object_pos[2]) > 0.05),
                "halted": self.halt.is_set(),
                "halt_reason": self.halt_reason if self.halt.is_set() else "",
                # Task-specific readout for the Lift-Cube scene; adapters own success.
                "success": bool(float(object_pos[2]) > 0.08),
                "last_point_w": None
                if self.last_point_w is None
                else [float(x) for x in self.last_point_w],
            }

    def _latest_frame(self):
        with self.lock:
            if self.frame_info is None:
                return None
            return self.frame_info

    def _latest_state(self):
        with self.lock:
            return dict(self.state)

    # -- 仿真步进 ---------------------------------------------------------

    def _step(self, n: int = 1):
        for _ in range(max(1, int(n))):
            if self.halt.is_set():
                raise Halted(self.halt_reason or "operator hold")
            self.env.step(self.last_action)
            self._capture()

    def _reset(self) -> str:
        self.halt.clear()
        self.halt_reason = ""
        self.env.reset()
        self.gripper = 1.0
        self.last_action = self._hold_action()
        self.home_point_w = self._tcp_pos_w().copy()
        self.home_action = self.last_action
        self.last_point_w = None
        self._step(2)
        return "Environment reset; robot returned to its initial pose with the gripper open."

    # -- 动作执行 ---------------------------------------------------------

    def _pixel_to_point(self, step):
        frame = self._latest_frame()
        if frame is None:
            raise RuntimeError("No camera frame available yet.")
        x = float(step.get("x", 500.0))
        y = float(step.get("y", 500.0))
        u = x / 1000.0 * (frame["width"] - 1)
        v = y / 1000.0 * (frame["height"] - 1)
        point_w, source = pixel_to_world(
            u,
            v,
            frame["depth"],
            frame["intrinsic"],
            frame["cam_pos"],
            frame["cam_quat_ros"],
            plane_z=float(self.args.plane_z),
            max_depth=float(self.args.max_depth),
        )
        if point_w is None:
            raise RuntimeError(
                f"No 3D surface under pixel ({x:.0f}, {y:.0f}); the ray missed the scene."
            )
        return point_w, source

    def execute(self, steps: list) -> dict:
        messages = []
        executed = []
        halted = False
        halt_reason = ""
        if self.halt.is_set():
            return {
                "ok": True,
                "halt": True,
                "halt_reason": "operator_hold",
                "text": "STOP: " + (self.halt_reason or "operator hold"),
                "executed": [],
                "state": self._latest_state(),
            }
        for step in steps:
            if self.halt.is_set():
                halted = True
                halt_reason = "operator_hold"
                messages.append("STOP: " + (self.halt_reason or "operator hold"))
                break
            action = (step or {}).get("action", "")
            try:
                if action in ("click", "move", "double_click", "right_click"):
                    point_w, source = self._pixel_to_point(step)
                    target = point_w.copy()
                    target[2] += float(self.args.hover)
                    self.last_action = self._action_for_point(target)
                    self.last_point_w = target
                    self._step(int(self.args.settle_steps))
                    executed.append(
                        {
                            "action": action,
                            "x": step.get("x"),
                            "y": step.get("y"),
                            "world": [float(x) for x in point_w],
                            "source": source,
                        }
                    )
                    messages.append(
                        f"{action} at ({float(step.get('x', 500)):.0f}, "
                        f"{float(step.get('y', 500)):.0f}) -> world "
                        f"({point_w[0]:.3f}, {point_w[1]:.3f}, {point_w[2]:.3f}) "
                        f"via {source}; end effector target set to "
                        f"({target[0]:.3f}, {target[1]:.3f}, {target[2]:.3f})."
                    )
                    if action == "double_click":
                        # 接近 -> 下压到物体中部 -> 闭合 -> 抬升
                        object_z_before = float(self.object.data.root_pos_w[0][2])
                        grasp = np.array(
                            [
                                float(point_w[0]),
                                float(point_w[1]),
                                max(0.01, float(point_w[2]) - float(self.args.grasp_depth)),
                            ]
                        )
                        self.gripper = 1.0
                        self.last_action = self._action_for_point(grasp, 1.0)
                        self._step(int(self.args.settle_steps))
                        self.gripper = -1.0
                        self.last_action = self._action_for_point(grasp, -1.0)
                        self._step(int(self.args.gripper_steps))
                        lift = grasp + np.array([0.0, 0.0, float(self.args.lift_height)])
                        self.last_action = self._action_for_point(lift, -1.0)
                        self._step(max(int(self.args.settle_steps), 20))
                        self.last_point_w = lift
                        object_z_after = float(self.object.data.root_pos_w[0][2])
                        lifted = object_z_after - object_z_before >= 0.02
                        executed[-1]["grasp_world"] = [float(x) for x in grasp]
                        executed[-1]["grasp_z_before"] = object_z_before
                        executed[-1]["grasp_z_after"] = object_z_after
                        executed[-1]["lifted"] = lifted
                        if lifted:
                            messages.append(
                                f"Grasp: descended to z={grasp[2]:.3f}, closed the gripper; "
                                f"object z {object_z_before:.3f} -> {object_z_after:.3f}."
                            )
                        else:
                            halted = True
                            halt_reason = "grasp_failed"
                            messages.append(
                                f"Grasp failed: the gripper closed but the object did not lift "
                                f"(z {object_z_before:.3f} -> {object_z_after:.3f}). "
                                "Inspect the new screen; do not repeat this action."
                            )
                    elif action == "right_click":
                        self.gripper = 1.0
                        self.last_action = self._action_for_point(target, 1.0)
                        self._step(int(self.args.gripper_steps))
                        messages.append("Gripper opened.")

                elif action == "type":
                    text = str(step.get("text", "")).strip().lower()
                    if text in ("close", "grasp", "pick", "hold"):
                        self.gripper = -1.0
                        self.last_action = self._hold_action()
                        self._step(int(self.args.gripper_steps))
                        messages.append("Gripper closed (type=close).")
                    elif text in ("open", "release", "drop", "let go"):
                        self.gripper = 1.0
                        self.last_action = self._hold_action()
                        self._step(int(self.args.gripper_steps))
                        messages.append("Gripper opened (type=open).")
                    elif text in ("home", "arm home", "return"):
                        self.last_point_w = self.home_point_w.copy()
                        self.last_action = self._action_for_point(self.home_point_w, 1.0)
                        self._step(max(int(self.args.settle_steps), 40))
                        messages.append("End effector moved toward the home pose.")
                    elif text in ("reset", "reset scene", "restart"):
                        messages.append(self._reset())
                    else:
                        messages.append(
                            f"type '{text}' is not a robot command; supported: "
                            "close, open, home, reset."
                        )
                    executed.append({"action": action, "text": text})

                elif action == "wait":
                    steps_n = max(1, int(round(0.4 / self.step_dt)))
                    self._step(steps_n)
                    messages.append(f"Waited {steps_n} sim steps.")
                    executed.append({"action": action})

                elif action in ("label", "box", "line"):
                    label = str(step.get("text", ""))
                    messages.append(
                        f"{action} '{label}' recorded (marks are display-only in the sim)."
                    )
                    executed.append({"action": action, "text": label})

                elif action == "scroll":
                    messages.append("scroll is not mapped in Isaac mode; ignored.")
                    executed.append({"action": action})

                else:
                    messages.append(
                        f"action '{action}' is not supported by the IsaacLab bridge; ignored."
                    )
                    executed.append({"action": action, "unsupported": True})
            except Halted as exc:
                messages.append("STOP: " + str(exc))
                halted = True
                halt_reason = "operator_hold"
                break
            except Exception as exc:  # 单步失败不终止整个批次
                messages.append(f"{action} failed: {exc}")
                executed.append({"action": action, "error": str(exc)})
            if halted:
                break

        state = self._latest_state()
        text = "\n".join(messages)
        return {
            "ok": True,
            "halt": halted,
            "halt_reason": halt_reason,
            "text": text,
            "executed": executed,
            "state": state,
        }

    def _reset_command(self) -> dict:
        text = self._reset()
        return {
            "ok": True,
            "halt": False,
            "halt_reason": "",
            "text": text,
            "state": self._latest_state(),
        }

    # -- 主循环 -----------------------------------------------------------

    def handle_command(self, cmd: Command):
        try:
            if cmd.kind == "act":
                result = self.execute(cmd.steps)
            elif cmd.kind == "reset":
                result = self._reset_command()
            else:
                raise RuntimeError("Unknown command")
            cmd.future.set_result(result)
        except Exception as exc:
            cmd.future.set_exception(exc)

    def run(self):
        next_tick = time.monotonic()
        while simulation_app.is_running() and not self.stop.is_set():
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                cmd = None
            if cmd is not None:
                self.handle_command(cmd)
                continue

            now = time.monotonic()
            if now >= next_tick:
                if not self.halt.is_set():
                    self.env.step(self.last_action)
                self._capture()
                # 不累积欠账，避免命令处理后追赶大量仿真步
                next_tick = now + self.step_dt
            else:
                time.sleep(min(0.002, next_tick - now))


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402


VIEW_PATH = Path(__file__).resolve().parent.parent / "docs" / "view.html"


class Handler(BaseHTTPRequestHandler):
    bridge: SimBridge = None  # 由 main 注入
    server_version = "IsaacBridge/1.0"

    def _send_html(self, body: str):
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} {fmt % args}", flush=True)

    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 4 * 1024 * 1024:
            raise ValueError("invalid Content-Length")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def _wait_frame(self, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.bridge._latest_frame()
            if frame is not None:
                return frame
            time.sleep(0.05)
        return None

    def _rbp_info(self):
        return {
            "protocol": "opensky-robot/1",
            "name": "isaaclab-" + self.bridge.args.task,
            "task": self.bridge.args.task,
            "arms": ["franka"],
            "pointer": True,
            "units": [
                "click",
                "move",
                "double_click",
                "right_click",
                "type",
                "wait",
                "label",
                "box",
                "line",
            ],
            "cameras": ["top"],
            "privileged": False,
        }

    def _rbp_observe(self):
        frame = self._wait_frame()
        if frame is None:
            return None
        return {
            "protocol": "opensky-robot/1",
            "frame": {
                "mime": "image/jpeg",
                "jpeg": base64.b64encode(frame["jpeg"]).decode("ascii"),
                "w": frame["width"],
                "h": frame["height"],
                "frame_id": frame["frame_id"],
            },
            "state": self.bridge._latest_state(),
        }

    def do_GET(self):
        if self.path == "/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "task": self.bridge.args.task,
                    "step_dt": self.bridge.step_dt,
                    "state": self.bridge._latest_state(),
                },
            )
        elif self.path == "/state":
            self._send_json(200, {"ok": True, "state": self.bridge._latest_state()})
        elif self.path == "/rbp/info":
            self._send_json(200, self._rbp_info())
        elif self.path == "/rbp/observe":
            observation = self._rbp_observe()
            if observation is None:
                self._send_json(503, {"ok": False, "error": "no frame yet"})
            else:
                self._send_json(200, observation)
        elif self.path in ("/view", "/view/"):
            if not VIEW_PATH.is_file():
                self._send_json(404, {"ok": False, "error": "view page not found"})
                return
            self._send_html(VIEW_PATH.read_text(encoding="utf-8"))
        elif self.path == "/screen":
            frame = self._wait_frame()
            if frame is None:
                self._send_json(503, {"ok": False, "error": "no frame yet"})
                return
            body = frame["jpeg"]
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Id", str(frame["frame_id"]))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        try:
            payload = self._read_json()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if self.path in ("/act", "/rbp/act", "/rbp/goto", "/reset", "/rbp/reset"):
            if self.path in ("/act", "/rbp/act"):
                steps = payload.get("steps")
                if not isinstance(steps, list) or not steps or len(steps) > 16:
                    self._send_json(
                        400, {"ok": False, "error": "steps must be a list of 1..16"}
                    )
                    return
                cmd = Command("act", steps, Future())
            elif self.path == "/rbp/goto":
                try:
                    x = float(payload.get("x"))
                    y = float(payload.get("y"))
                except (TypeError, ValueError):
                    self._send_json(
                        400, {"ok": False, "error": "goto needs numeric x and y"}
                    )
                    return
                if not (0 <= x <= 1000 and 0 <= y <= 1000):
                    self._send_json(
                        400, {"ok": False, "error": "goto needs x/y in 0..1000"}
                    )
                    return
                cmd = Command("act", [{"action": "click", "x": x, "y": y}], Future())
            else:
                cmd = Command("reset", [], Future())

            self.bridge.cmds.put(cmd)
            try:
                result = cmd.future.result(timeout=180)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, result)
        elif self.path == "/rbp/hold":
            self.bridge.halt_reason = str(payload.get("reason", "operator"))[:200]
            self.bridge.halt.set()
            self._send_json(
                200,
                {"ok": True, "halted": True, "reason": self.bridge.halt_reason},
            )
        elif self.path == "/rbp/resume":
            self.bridge.halt.clear()
            self.bridge.halt_reason = ""
            self._send_json(200, {"ok": True, "halted": False})
        else:
            self._send_json(404, {"ok": False, "error": "not found"})


def main():
    object_pose_offset = (
        float(args_cli.object_pos[0]),
        float(args_cli.object_pos[1]),
        float(args_cli.object_yaw),
    )
    object_pose_range = (
        tuple(float(v) for v in args_cli.object_range)
        if args_cli.object_range is not None
        else None
    )
    cfg = make_lift_cfg(
        width=args_cli.width,
        height=args_cli.height,
        cam_pos=tuple(args_cli.cam_pos),
        cam_target=tuple(args_cli.cam_target),
        focal_length=args_cli.focal_length,
        object_pose_offset=object_pose_offset,
        object_pose_range=object_pose_range,
    )
    env = gym.make(args_cli.task, cfg=cfg).unwrapped
    env.reset()

    if env.sim.has_gui():
        env.sim.set_camera_view(eye=tuple(args_cli.cam_pos), target=tuple(args_cli.cam_target))

    bridge = SimBridge(env, args_cli)
    Handler.bridge = bridge
    httpd = ThreadingHTTPServer((args_cli.host, args_cli.port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()

    print(
        f"[bridge] task={args_cli.task} camera={args_cli.width}x{args_cli.height} "
        f"listening on http://{args_cli.host}:{args_cli.port}",
        flush=True,
    )
    try:
        bridge.run()
    finally:
        bridge.stop.set()
        httpd.shutdown()
        env.close()
        simulation_app.close()


if __name__ == "__main__":
    main()

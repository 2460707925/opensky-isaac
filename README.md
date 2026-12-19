<div align="center">

# Opensky × IsaacLab

### See pixels. Call tools. Move robots.

A vision-language model drives a Franka Panda in IsaacLab by reusing [Opensky](https://github.com/saadkamal/opensky)'s desktop-agent loop.
The model sees a camera frame, emits the same `desktop` tool call it already knows, and a tiny HTTP bridge turns that click into an IK target.
The same contract is built to extend to new robots, sensors, and tasks.

**VLM → normalized click → 3D raycast → IK → grasp.** No robot SDK rewrite. No new action vocabulary.

![IsaacLab](https://img.shields.io/badge/IsaacLab-2.3.2-76B900?style=for-the-badge)
![Isaac Sim](https://img.shields.io/badge/Isaac%20Sim-5.1.0-76B900?style=for-the-badge)
![Opensky](https://img.shields.io/badge/agent-Opensky-0EA5E9?style=for-the-badge)
![Qwen4](https://img.shields.io/badge/VLM-Qwen4%2035B--A3B-7C3AED?style=for-the-badge)
![License](https://img.shields.io/badge/license-MIT-22C55E?style=for-the-badge)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Verified result](#verified-result) · [Roadmap](#roadmap)

<img src="docs/assets/demo.gif" width="640" alt="VLM-driven Franka grasp in IsaacLab">

</div>

> **中文一句话**：让本地 VLM 通过 Opensky 的 desktop 工具接口，把相机画面里的点击变成 IsaacLab 里 Franka 的 IK 动作。

---

## Why this exists

Most VLM-robotics demos build a new action language for the model. Opensky already has one: a screenshot in, a `desktop` tool call out, a real action executed, then a fresh screenshot.

This project swaps the desktop for an IsaacLab camera and the mouse for a Franka arm:

| Route | What it controls | Use it for |
| --- | --- | --- |
| **A. Desktop GUI** | Isaac Sim's menus, Play/Pause, buttons | Demos and UI automation |
| **B. This bridge** ⭐ | Franka TCP / gripper / reset, via the sim | Actual VLM → robot closed loop |

No changes are made to Opensky core. The agent imports `app/vercel.js` and reuses `CustomGateway`; the bridge is a separate loopback-only process.

### Designed to extend

The stable seam is the versioned **`opensky-robot/1`** protocol:

- `GET /rbp/info` declares the robot's task, cameras, pointer support, and units.
- `GET /rbp/observe` returns one camera frame plus robot state.
- `POST /rbp/act` accepts Opensky's existing `desktop` steps and returns `{ok, halt, text, state}`.
- `POST /rbp/goto` points the active tool at normalized `(x, y)`.
- `POST /rbp/reset`, `/rbp/hold`, `/rbp/resume` own lifecycle and the software E-stop.

A new robot, sensor stack, or simulator implements these endpoints; the prompt, agent loop, and safety rules stay unchanged. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

## How it works

```mermaid
flowchart LR
    VLM["Strata / Qwen4 VLM<br/>OpenAI-compatible"] <-->|"chat + tools"| Agent["Opensky agent loop<br/>CustomGateway"]
    Agent -->|"GET /rbp/observe"| Bridge["IsaacLab bridge<br/>127.0.0.1:8765"]
    Agent -->|"POST /rbp/act<br/>click / double_click"| Bridge
    Bridge -->|"raycast + IK"| Sim["IsaacLab<br/>Lift-Cube-Franka-IK-Abs"]
    Sim -->|"RGB-D camera"| Bridge
```

The bridge maps Opensky's existing actions onto the robot:

| Opensky action | IsaacLab meaning |
| --- | --- |
| `click` / `move` | Raycast the pixel through the depth camera, add hover height, set the Franka TCP as an IK-Abs target |
| `double_click` | Same point → descend → close gripper → lift |
| `right_click` | Move to the point → open gripper |
| `type close/open/home/reset` | Gripper close/open, home pose, scene reset |
| `wait` | Advance the simulation ~0.4 s |
| `label / box / line` | Display-only annotations; no robot motion |

## Verified result

One run, real local VLM, real simulation:

| Signal | Value |
| --- | --- |
| VLM | `qwen4-35b-a3b-balanced` on local Strata, OpenAI-compatible |
| Object offset | Default is no longer directly under the gripper: `x=+0.04 m, y=+0.12 m, yaw=0` |
| First action | `click (591, 553)` → world `(0.562, 0.118, 0.046)` |
| Grasp action | `double_click (591, 553)` → close + lift |
| Object height | `z ≈ 0.021` → `z ≈ 0.098` |
| Gripper | `-1` (closed), cube held above the table |

<table>
<tr>
<td width="50%"><img src="docs/assets/before_labeled.jpg" alt="Before: cube on the table"></td>
<td width="50%"><img src="docs/assets/after_labeled.jpg" alt="After: cube held by the gripper"></td>
</tr>
<tr>
<td align="center"><b>01 · VLM sees the cube</b></td>
<td align="center"><b>02 · bridge → IK → grasp</b></td>
</tr>
</table>

> Verified on Ubuntu 24.04, IsaacLab 2.3.2, Isaac Sim 5.1.0, RTX 3090, Node.js 24.

## Quick start

### Prerequisites

- IsaacLab **2.3.2** + Isaac Sim **5.1.0**, in a conda env (default name `env_isaaclab`; override with `ISAAC_CONDA_ENV`)
- Node.js **24**
- An Opensky source checkout (`app/vercel.js` is used by the agent)
- An OpenAI-compatible vision + tools endpoint. A local Strata/Qwen4 server is the reference setup.

```sh
git clone https://github.com/2460707925/opensky-isaac.git
cd opensky-isaac
export OPENSKY_DIR="$HOME/workspace/opensky"   # or the path to your Opensky checkout
```

### 1. Start a VLM

Any server that accepts `image_url` and `tools` works. With local Strata:

```sh
strata launch --preset strata
curl http://127.0.0.1:8081/health
```

The model ID from `/v1/models` goes to `ISAAC_VLM_MODEL` below. No API key is needed for a loopback server that reports `"api_key": false`.

### 2. Start the IsaacLab bridge

```sh
./scripts/run_bridge.sh --port 8765
# GUI window for debugging:
# ISAAC_GUI=1 ./scripts/run_bridge.sh --port 8765
```

First start loads Isaac Sim and may download assets. Wait for `listening on http://127.0.0.1:8765`.
Open **http://127.0.0.1:8765/view** for the camera, live state, E-STOP, resume, and `home`/`close`/`open`/`reset` teleop buttons.

The cube defaults to a side offset (`x=+0.04 m, y=+0.12 m, yaw=0`), so it is not directly under the gripper. Change it when starting the bridge:

```sh
./scripts/run_bridge.sh --port 8765 --object-pos 0.04 0.12 --object-yaw 0
./scripts/run_bridge.sh --port 8765 --object-range 0.10 0.20 0.35  # random
./scripts/run_bridge.sh --port 8765 --object-pos 0 0 --object-yaw 0  # center, easier
```

### 3. Smoke-test the bridge

```sh
python3 scripts/check_bridge.py --port 8765 --x 500 --y 500
```

It saves `runs/before.jpg` and `runs/after.jpg`, prints the protocol/task and the raycast world point, and probes `/rbp/hold` before the click (the action must be refused while held). Use `--skip-safety` for a capture-only run, or `--hold-race` on a real bridge to press hold during a long action.

### 4. Let the VLM drive

```sh
ISAAC_VLM_BASE_URL=http://127.0.0.1:8081/v1 \
ISAAC_VLM_MODEL=qwen4-35b-a3b-balanced \
./scripts/run_agent.sh --request "pick up the cube"
```

Add `--json` for newline-delimited events. Add `--trace runs/agent.jsonl` for structured evidence. The agent prints each action, the bridge state after it, and the final answer.

### 5. Restore VRAM after the demo

If you used Strata's elastic VRAM reserve:

```sh
curl -X POST http://127.0.0.1:8081/v1/vram \
  -H 'Content-Type: application/json' -d '{"reserve_mib": 0}'
```

### 6. One-command real pick

When Strata and IsaacLab are already installed, the whole real pick can run from one command:

```sh
./scripts/run_real_pick.sh
```

It checks Strata, reserves 6000 MiB, starts the bridge if 8765 is free, resets the scene, runs the pick, then stops the bridge and releases the VRAM. An already-running bridge is left alone.

```sh
./scripts/run_real_pick.sh \
  --request "pick up the cube" \
  --model qwen4-35b-a3b-balanced \
  --vlm-base http://127.0.0.1:8081/v1 \
  --reserve-mib 6000 \
  --object-pos 0.04 0.12 --object-yaw 0 \
  --trace runs/my-pick.jsonl
```

The cube defaults to a side offset (`x=+0.04 m, y=+0.12 m, yaw=0`). Use `--object-pos X Y`, `--object-range X Y YAW` for a random placement, or `--object-center` for the easier centered scene.

It prints the agent exit code, trace path, bridge log path, and the MP4 path. By default it records **camera on top, agent events on the bottom** into `runs/video-<timestamp>/pick.mp4`; use `--no-video` to skip recording, or `--video-fps 15` for a smoother file. Video composition needs `ffmpeg` and Pillow (the bridge already uses Pillow). Use the manual three-terminal flow above when you want to keep `/view` open during the run.

## Harness v0.2 (P0)

The harness now owns the robot loop instead of passing raw HTTP through the model:

- **Fast-path:** exact `stop`, `resume`, `home`, `close`, `open`, `reset` bypass the model entirely.
- **Software E-stop:** `POST /rbp/hold` sets a halt that is checked between simulation steps; late model replies are dropped by an epoch token.
- **Success verification:** `double_click` compares the object's z before/after. A failed grasp returns `halt: true` with `halt_reason: "grasp_failed"`, stops the batch, and makes the CLI exit 1 — the model is never told it succeeded.
- **One-reply pick:** the prompt asks for `click` + `double_click` in the same steps array; the bridge settles each step. The mock VLM has a `--combined` mode and a test covers the one-reply path.
- **Trace:** `--trace runs/agent.jsonl` records turns, actions, bridge results, `halt_reason`, and timings without storing prompt text.
- **Human view:** `http://127.0.0.1:8765/view` shows the camera, `halted`/reason, object height, holding/success, and E-STOP / resume / home / close / open / reset buttons. It is a software hold; a real robot still needs a hardware E-stop.
- **Off-center object:** the default cube offset is `x=+0.04 m, y=+0.12 m, yaw=0`; use `--object-pos`, `--object-range`, or `--object-center` on the bridge.
- **Mock and tests:** a zero-GPU adapter and `npm test` cover the protocol, client, fast-path, hold, failure halt, trace, and the view page.

Try the harness without a GPU:

```sh
npm test
node mock/mock_robot_server.js 8765
node agent/opensky_isaac_agent.js --bridge http://127.0.0.1:8765 --request "home" --json
node agent/opensky_isaac_agent.js --bridge http://127.0.0.1:8765 --request "stop" --json
```

The wire contract is in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Running a local VLM next to Isaac Sim

Strata's expert cache fills a 24 GB card by design. Isaac Sim needs several GB at the same time:

```sh
# enable once in the saved preset
strata launch --preset strata --set vram_elastic=true --save-preset strata --restart --no-tui

# reserve room before starting Isaac Sim
curl -X POST http://127.0.0.1:8081/v1/vram \
  -H 'Content-Type: application/json' -d '{"reserve_mib": 6000}'
```

This reduced Strata's expert cache from 16.6 GB to 11.8 GB and let the bridge load. Release the reserve after stopping the bridge.

## Why Qwen4 needs the coordinate hint

Qwen4 sometimes treats raw image pixels as normalized coordinates. Without a hint it may emit `(320, 235)` for a cube at pixel `(320, 235)` — the tool contract expects `(501, 490)`.

The agent now sends an explicit 640×480 → 0–1000 conversion rule and sets `temperature: 0`. If you change the camera resolution, update that hint or derive it from `/health`.

## Limitations

- Fixed single environment, fixed camera, fixed Lift-Cube scene.
- `click` is a point target, not a grasp pose; success drops when object position or size changes.
- The bridge now checks object lift after `double_click` and halts the batch when the grasp failed; full task-level success and force/tactile checks are still open.
- ~30 Hz sim loop; `/act` blocks the loop while it executes.
- This is a VLM control interface, not a training pipeline (no rewards, no success labels).

## Roadmap

- [ ] Object-centric grasp point instead of raw depth point
- [ ] `rotate` and `z±` actions for non-top grasps
- [ ] Approach → descend → close → lift as a verified primitive
- [ ] Independent grasp-success detection from `/state`
- [ ] Record image/action/state tuples for VLA training data
- [ ] Multi-object instruction following

## Safety

- **Simulation only.** Do not point this bridge at a real robot without a hardware safety layer and a reviewed motion envelope.
- The bridge listens on `127.0.0.1` only; the agent rejects non-loopback bridge URLs.
- Opensky's action approval still applies in the desktop app. For the standalone agent, inspect the printed actions and keep a Stop path available.

## Credits

Built on [Opensky](https://github.com/saadkamal/opensky) by Saad Kamal and contributors.
Simulation from [IsaacLab](https://github.com/isaac-sim/IsaacLab).
Local VLM served by [Strata](https://github.com/Niko1221/Strata) with Qwen4 35B-A3B.

## License

MIT — see [LICENSE](LICENSE).

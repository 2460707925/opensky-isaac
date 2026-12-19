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

The stable seam is the two-endpoint contract between the agent and the simulator:

- `GET /screen` returns the current camera frame.
- `POST /act` accepts Opensky's existing `desktop` steps.

IsaacLab is the first backend. A new robot, sensor stack, or simulator only needs to implement those two endpoints; the VLM prompt and tool schema stay unchanged.

## How it works

```mermaid
flowchart LR
    VLM["Strata / Qwen4 VLM<br/>OpenAI-compatible"] <-->|"chat + tools"| Agent["Opensky agent loop<br/>CustomGateway"]
    Agent -->|"GET /screen"| Bridge["IsaacLab bridge<br/>127.0.0.1:8765"]
    Agent -->|"POST /act<br/>click / double_click"| Bridge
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
| First action | `click (500, 511)` → world `(0.510, 0.000, 0.046)` |
| Grasp action | `double_click (500, 511)` → close + lift |
| Object height | `z ≈ 0.021` → `z ≈ 0.113` |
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

### 3. Smoke-test the bridge

```sh
python3 scripts/check_bridge.py --port 8765 --x 500 --y 500
```

It saves `runs/before.jpg` and `runs/after.jpg`, then prints the raycast world point and the TCP state.

### 4. Let the VLM drive

```sh
ISAAC_VLM_BASE_URL=http://127.0.0.1:8081/v1 \
ISAAC_VLM_MODEL=qwen4-35b-a3b-balanced \
./scripts/run_agent.sh --request "pick up the cube"
```

Add `--json` for newline-delimited events. The agent prints each action, the bridge state after it, and the final answer.

### 5. Restore VRAM after the demo

If you used Strata's elastic VRAM reserve:

```sh
curl -X POST http://127.0.0.1:8081/v1/vram \
  -H 'Content-Type: application/json' -d '{"reserve_mib": 0}'
```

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
- No independent grasp-success check yet: the bridge reports the sequence, so verify `/state` object height.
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

# opensky-robot/1

A small, versioned HTTP contract between the harness and a robot adapter.
The harness owns the model loop, fast-path, safety, success handling, and
trace. The adapter only owns robot-specific motion, cameras, and state.

## Security

- Bind to `127.0.0.1` only. The protocol has no authentication.
- Reach a remote robot through an SSH tunnel, never by exposing the bridge.
- The client refuses non-loopback HTTP URLs.
- `/rbp/hold` is a **software** hold. A real robot still needs a hardware
  emergency stop and a person watching the workspace.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/rbp/info` | Protocol name, task, cameras, pointer support, action units |
| GET | `/rbp/observe` | One camera frame plus robot state |
| POST | `/rbp/act` | Execute 1–16 OpenSky `desktop` steps |
| POST | `/rbp/goto` | Point the active tool at normalized `(x, y)` |
| POST | `/rbp/reset` | Start a new episode; clears a hold |
| POST | `/rbp/hold` | Stop motion and refuse actions until resume |
| POST | `/rbp/resume` | Allow actions again |
| GET | `/view` | Local human page: camera, state, E-STOP, resume, teleop buttons |

All bodies are JSON. A `POST` body may be `{}` when no fields are needed.
`/view` is not part of the robot protocol; it is a local operator page served
by the adapter. It uses only the endpoints above and has no authentication.

### `GET /rbp/info`

```json
{
  "protocol": "opensky-robot/1",
  "name": "isaaclab-Isaac-Lift-Cube-Franka-IK-Abs-v0",
  "task": "Isaac-Lift-Cube-Franka-IK-Abs-v0",
  "arms": ["franka"],
  "pointer": true,
  "units": ["click", "double_click", "right_click", "type", "wait"],
  "cameras": ["top"],
  "privileged": false
}
```

`units` is a capability declaration, not a promise that every action succeeds.
The adapter must refuse unknown or unsupported units.

### `GET /rbp/observe`

```json
{
  "protocol": "opensky-robot/1",
  "frame": {
    "mime": "image/jpeg",
    "jpeg": "<base64>",
    "w": 640,
    "h": 480,
    "frame_id": 42
  },
  "state": {
    "frame_id": 42,
    "tcp_pos_w": [0.466, 0.0, 0.383],
    "object_pos_w": [0.5, 0.0, 0.021],
    "gripper": 1,
    "holding": false,
    "halted": false,
    "halt_reason": "",
    "success": false,
    "last_point_w": null
  }
}
```

The harness uses `frame_id` to detect stale frames and `state` to verify
outcomes. `success` is adapter-owned and task-specific; for the Lift-Cube
bridge it means the cube is above the lift threshold. Do not put model prompts
or private user text in state.

### `GET /view`

A self-contained local operator page. It polls `/rbp/observe`, shows the
camera, `halted`/`halt_reason`, gripper, object z, holding, success, and a
state JSON panel. Buttons call `/rbp/hold`, `/rbp/resume`, `/rbp/reset`, and
`/rbp/act` with `type home|close|open`. It is a software stop only; keep a
person at the hardware E-stop for a real robot.

### `POST /rbp/act`

```json
{"steps": [{"action": "click", "x": 500, "y": 511}]}
```

Response:

```json
{
  "ok": true,
  "halt": false,
  "halt_reason": "",
  "text": "click at (500, 511) -> world (0.510, 0.000, 0.046)",
  "executed": [{"action": "click", "x": 500, "y": 511}],
  "state": {"frame_id": 43, "...": "..."}
}
```

- `ok: false` means the request was malformed or the adapter refused it.
- `halt: true` means the batch stopped on a safety event or a failed outcome.
  The harness stops the turn and does not ask the model to retry blindly.
- `halt_reason` is a short machine-readable code such as `operator_hold` or
  `grasp_failed`; the trace and CLI use it for failure classification.
- A batch must check `/rbp/hold` between action steps. It may not run to the
  end after a hold, a refused action, a missed grasp, or a slipped object.
- Coordinates are normalized to `0..1000` on the current frame, origin top-left.

### `POST /rbp/goto`

```json
{"x": 500, "y": 511}
```

Optional but strongly recommended. The adapter moves the active tool so its
table point lands on `(x, y)`, keeping the current height. This lets the model
pick and place in one reply.

### Lifecycle

- `POST /rbp/reset` starts a new episode and clears a hold.
- `POST /rbp/hold` returns immediately; it must not wait for the current
  action to finish. Set a flag checked between action steps.
- `POST /rbp/resume` clears the hold only after the robot is safe to move.
- The harness sends an epoch token with every turn. A reply that arrives after
  a hold, operator takeover, or newer turn is dropped.

## Success semantics

A tool result may contain `halt: true` even when `ok: true`. Examples:

- the gripper closed but the object did not lift;
- a held object slipped;
- a move was refused because the target is outside the safe workspace;
- an operator pressed hold.

The harness treats `halt` as a failed turn: it stops, reports the failure, and
returns a non-zero exit status. The model's `done` is never treated as task
success by itself; the adapter or environment owns the success signal.

## Adapter checklist

1. Serve all endpoints on `127.0.0.1`; no credentials, no redirects.
2. Check `halt` between action steps and inside long motions.
3. Verify a grasp with state (object height, holding flag), not with a
   hard-coded "lifted" message. Return `halt_reason: "grasp_failed"` when it
   did not lift.
4. Keep coordinates normalized; declare `pointer` only if `goto` works.
5. Return clean `text` for the model; keep stack traces in the adapter log.
6. Run `python3 scripts/check_bridge.py --port <port>` — it checks `/rbp/hold`
   refuses an action, then clicks and prints state. Add `--hold-race` on a real
   bridge to press hold during a long action.
7. Add the adapter to the zero-GPU mock's contract tests (`npm test`).

## Versioning

The protocol name is `opensky-robot/1`. Within version 1, fields are added, not
renamed or removed. A breaking change becomes `opensky-robot/2`, and the client
must refuse a bridge with a different protocol.

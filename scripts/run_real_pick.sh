#!/usr/bin/env bash
# One-command real IsaacLab + Qwen4 pick.
#
# It checks the local Strata server, reserves VRAM, starts the bridge if needed,
# resets the scene, runs the agent, then stops the bridge and releases VRAM.
# It never starts Strata itself; start it with `strata launch --preset strata`.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PORT="${ISAAC_BRIDGE_PORT:-8765}"
VLM_BASE="${ISAAC_VLM_BASE_URL:-http://127.0.0.1:8081/v1}"
MODEL="${ISAAC_VLM_MODEL:-qwen4-35b-a3b-balanced}"
REQUEST="pick up the cube"
RESERVE_MIB="${ISAAC_RESERVE_MIB:-6000}"
TRACE=""
VIDEO="${ISAAC_VIDEO:-1}"
VIDEO_FPS="${ISAAC_VIDEO_FPS:-10}"
VIDEO_DIR=""
VIDEO_OUT=""
RECORDER_PID=""
OBJECT_ARGS=()

usage() {
  cat <<'EOF'
Usage: ./scripts/run_real_pick.sh [options]

  --request TEXT       robot request (default: "pick up the cube")
  --model ID           VLM model (default: qwen4-35b-a3b-balanced)
  --vlm-base URL       OpenAI-compatible base URL (default: http://127.0.0.1:8081/v1)
  --port PORT          bridge port (default: 8765)
  --reserve-mib N      VRAM to free for Isaac Sim (default: 6000)
  --trace FILE         trace path (default: runs/real-pick-<timestamp>.jsonl)
  --object-pos X Y     fixed object offset in meters (default: 0.04 0.12)
  --object-yaw RAD     fixed object yaw offset (default: 0.0)
  --object-range X Y YAW  random object placement within ±X/±Y/±YAW
  --object-center      shorthand for --object-pos 0 0 --object-yaw 0
  --no-video           skip the MP4 recording
  --video-fps N        recorded frame rate (default: 10)
  -h, --help           show this help

The script starts the bridge if the port is free. If a bridge is already
running, it leaves it alone and does not change the VRAM reserve; object
options only affect a bridge this script starts. By default it records the
camera and agent output into an MP4 under runs/.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --request) REQUEST="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    --vlm-base) VLM_BASE="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --reserve-mib) RESERVE_MIB="$2"; shift 2 ;;
    --trace) TRACE="$2"; shift 2 ;;
    --object-pos) OBJECT_ARGS+=(--object-pos "$2" "$3"); shift 3 ;;
    --object-yaw) OBJECT_ARGS+=(--object-yaw "$2"); shift 2 ;;
    --object-range) OBJECT_ARGS+=(--object-range "$2" "$3" "$4"); shift 4 ;;
    --object-center) OBJECT_ARGS+=(--object-pos 0 0 --object-yaw 0); shift ;;
    --video) VIDEO=1; shift ;;
    --no-video) VIDEO=0; shift ;;
    --video-fps) VIDEO_FPS="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

STRATA_BASE="${VLM_BASE%/}"
if [[ "$STRATA_BASE" == *"/v1" ]]; then STRATA_BASE="${STRATA_BASE%/v1}"; fi
BRIDGE="http://127.0.0.1:$PORT"
STARTED_BRIDGE=0
BRIDGE_PID=""
RESERVED=0
BRIDGE_LOG=""

stop_bridge() {
  if [[ "${STARTED_BRIDGE}" != "1" ]]; then return; fi
  [[ -n "${BRIDGE_PID}" ]] && kill "${BRIDGE_PID}" 2>/dev/null || true
  local pid
  pid="$(ss -ltnp 2>/dev/null | grep ":$PORT" | grep -o 'pid=[0-9]*' | cut -d= -f2 | head -1 || true)"
  [[ -n "${pid}" ]] && kill -9 "${pid}" 2>/dev/null || true
  # The conda wrapper may outlive its python child, and a failed agent can
  # leave the child listening. Kill both by their exact command line.
  for p in $(pgrep -f "isaac_bridge.py.*--port ${PORT}" 2>/dev/null || true); do
    kill -9 "$p" 2>/dev/null || true
  done
  for p in $(pgrep -f "run_bridge.sh --port ${PORT}" 2>/dev/null || true); do
    kill -9 "$p" 2>/dev/null || true
  done
  for _ in $(seq 1 20); do
    ss -ltn 2>/dev/null | grep -q ":$PORT" || return 0
    sleep 1
  done
  [[ -n "${pid}" ]] && kill -9 "${pid}" 2>/dev/null || true
}

stop_recorder() {
  if [[ -z "${RECORDER_PID}" ]]; then return; fi
  touch "$VIDEO_DIR/stop" 2>/dev/null || true
  wait "$RECORDER_PID" 2>/dev/null || true
  RECORDER_PID=""
}

cleanup() {
  local code=$?
  trap - EXIT INT TERM
  stop_recorder
  stop_bridge
  if [[ "${RESERVED}" == "1" ]]; then
    curl -sS -m 120 -X POST "$STRATA_BASE/v1/vram" \
      -H 'Content-Type: application/json' -d '{"reserve_mib":0}' >/dev/null 2>&1 || true
  fi
  if [[ -n "${BRIDGE_LOG}" ]]; then echo "bridge log: $BRIDGE_LOG" >&2; fi
  exit "$code"
}
trap cleanup EXIT INT TERM

echo "== Strata =="
if ! health="$(curl -fsS -m 5 "$STRATA_BASE/health" 2>/dev/null)"; then
  echo "Strata is not reachable at $STRATA_BASE." >&2
  echo "Start it with: strata launch --preset strata --no-tui" >&2
  exit 1
fi
service="$(printf '%s' "$health" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("service",""))')"
if [[ "$service" != "strata" ]]; then
  echo "The server at $STRATA_BASE is not Strata (service='$service')." >&2
  exit 1
fi
echo "Strata OK: $STRATA_BASE"

if curl -fsS -m 2 "$BRIDGE/health" >/dev/null 2>&1; then
  echo "== Bridge already running at $BRIDGE; leaving it and the VRAM reserve alone =="
else
  echo "== Bridge =="
  BRIDGE_LOG="${TMPDIR:-/tmp}/opensky-isaac-bridge-$$.log"
  echo "reserving ${RESERVE_MIB} MiB of Strata VRAM for Isaac Sim"
  reserved="$(curl -sS -m 120 -X POST "$STRATA_BASE/v1/vram" \
    -H 'Content-Type: application/json' \
    -d "{\"reserve_mib\":${RESERVE_MIB}}")" || {
      echo "Could not reserve VRAM. Enable elastic VRAM on the preset:" >&2
      echo "  strata launch --preset strata --set vram_elastic=true --save-preset strata --restart --no-tui" >&2
      exit 1
    }
  printf '%s' "$reserved" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("status")=="ok" else 1)' || {
    echo "Strata refused the reserve: $reserved" >&2
    exit 1
  }
  RESERVED=1

  echo "starting bridge on port $PORT (first start can take a minute)"
  ./scripts/run_bridge.sh --port "$PORT" ${OBJECT_ARGS[@]+"${OBJECT_ARGS[@]}"} >"$BRIDGE_LOG" 2>&1 &
  BRIDGE_PID=$!
  STARTED_BRIDGE=1

  ready=0
  for _ in $(seq 1 300); do
    if curl -fsS -m 2 "$BRIDGE/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    if grep -qE "Traceback|CUDA out of memory|out of memory|Aborted|Failed to|ERROR" "$BRIDGE_LOG" 2>/dev/null; then
      echo "Bridge failed to start:" >&2
      tail -40 "$BRIDGE_LOG" >&2
      exit 1
    fi
    sleep 1
  done
  if [[ "$ready" != "1" ]]; then
    echo "Bridge did not become ready in 300s:" >&2
    tail -40 "$BRIDGE_LOG" >&2
    exit 1
  fi
  echo "Bridge ready: $BRIDGE/view"
fi

echo "== Reset scene =="
curl -sS -m 60 -X POST "$BRIDGE/rbp/reset" \
  -H 'Content-Type: application/json' -d '{}' >/dev/null

if [[ -z "$TRACE" ]]; then
  mkdir -p runs
  TRACE="runs/real-pick-$(date +%Y%m%d-%H%M%S).jsonl"
fi

if [[ "$VIDEO" == "1" ]]; then
  VIDEO_DIR="runs/video-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$VIDEO_DIR"
  echo "recording frames to $VIDEO_DIR"
  python3 scripts/record_frames.py \
    --bridge "$BRIDGE" \
    --out "$VIDEO_DIR" \
    --fps "$VIDEO_FPS" \
    --stop-file "$VIDEO_DIR/stop" &
  RECORDER_PID=$!
fi

echo "== Agent: $REQUEST =="
set +e
ISAAC_VLM_BASE_URL="$VLM_BASE" ISAAC_VLM_MODEL="$MODEL" \
  ./scripts/run_agent.sh \
    --bridge "$BRIDGE" \
    --request "$REQUEST" \
    --trace "$TRACE"
code=$?
set -e

if [[ "$VIDEO" == "1" ]]; then
  echo "== Video =="
  sleep 2
  stop_recorder
  if python3 scripts/make_agent_video.py \
    --frames-dir "$VIDEO_DIR" \
    --trace "$TRACE" \
    --out "$VIDEO_DIR/pick.mp4" \
    --fps "$VIDEO_FPS"; then
    VIDEO_OUT="$VIDEO_DIR/pick.mp4"
  else
    echo "video composition failed; frames remain in $VIDEO_DIR" >&2
  fi
fi

echo "== Result =="
echo "agent exit: $code"
echo "trace: $TRACE"
if [[ -n "$VIDEO_OUT" ]]; then echo "video: $VIDEO_OUT"; fi
if [[ -f "$TRACE" ]]; then tail -n 3 "$TRACE" || true; fi
exit "$code"

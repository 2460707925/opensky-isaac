#!/usr/bin/env bash
# 启动 opensky -> IsaacLab 的 agent 循环。
set -euo pipefail
cd "$(dirname "$0")/.."
exec node agent/opensky_isaac_agent.js "$@"

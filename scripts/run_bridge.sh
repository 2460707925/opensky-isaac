#!/usr/bin/env bash
# 启动 IsaacLab 桥接服务。默认 headless；ISAAC_GUI=1 时开 GUI 窗口。
# 默认使用 conda 环境 env_isaaclab，可用 ISAAC_CONDA_ENV 指定其他环境。
set -euo pipefail

cd "$(dirname "$0")/../bridge"

export PYTHONUNBUFFERED=1
export OMNI_KIT_ACCEPT_EULA=YES

if ! command -v conda >/dev/null 2>&1; then
  echo "conda not found. Install Miniconda/Anaconda or edit ISAAC_CONDA_ENV." >&2
  exit 1
fi

if [[ "${ISAAC_GUI:-0}" != "1" ]]; then
  set -- --headless "$@"
fi

exec conda run -n "${ISAAC_CONDA_ENV:-env_isaaclab}" --no-capture-output \
  python isaac_bridge.py --enable_cameras "$@"

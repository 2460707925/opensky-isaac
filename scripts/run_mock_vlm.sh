#!/usr/bin/env bash
# 启动脚本化 mock VLM（strata 尚未就绪时用于端到端演练）。
set -euo pipefail
cd "$(dirname "$0")/../bridge"
exec python3 mock_vlm.py "$@"

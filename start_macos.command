#!/bin/zsh
set -eu
cd -- "$(dirname -- "$0")"
if [[ ! -x .venv/bin/python ]]; then
  echo "缺少项目 .venv。请先让 Codex 按 docs/MACOS-SETUP.md 部署。"
  exit 1
fi
exec .venv/bin/python scripts/launch.py

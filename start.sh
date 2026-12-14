#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
echo "启动 Vest 雷达看板（http://127.0.0.1:8765）..."
python -m vestradar serve --open

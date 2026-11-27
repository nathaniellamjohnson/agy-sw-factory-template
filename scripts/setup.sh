#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if command -v uv >/dev/null 2>&1; then
  uv venv .venv --python 3.12 --allow-existing
  uv pip install --python .venv/bin/python "protobuf>=5.29.0"
else
  python3 -m venv .venv
  .venv/bin/pip install "protobuf>=5.29.0"
fi

mkdir -p factory/proto_gen
protoc -I . --python_out=factory/proto_gen proto/config.proto proto/task.proto proto/test_report.proto
touch factory/proto_gen/__init__.py factory/proto_gen/proto/__init__.py

echo "Setup complete: .venv ready and factory/proto_gen populated."

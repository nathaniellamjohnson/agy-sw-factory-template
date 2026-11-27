#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

RUN_BAZEL_CLEAN=0
DRY_RUN=0
FORWARD_ARGS=()

for arg in "$@"; do
  case "$arg" in
    --bazel)
      RUN_BAZEL_CLEAN=1
      ;;
    --dry-run)
      DRY_RUN=1
      FORWARD_ARGS+=("$arg")
      ;;
    *)
      FORWARD_ARGS+=("$arg")
      ;;
  esac
done

PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="python3"
fi

"$PYTHON_BIN" "$REPO_ROOT/scripts/queue_cli.py" --repo-root "$REPO_ROOT" clean "${FORWARD_ARGS[@]}"

if [[ "$RUN_BAZEL_CLEAN" -eq 1 ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] Would run: bazel clean"
  else
    bazel clean
  fi
fi

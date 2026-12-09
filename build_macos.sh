#!/bin/bash
set -euo pipefail
ROOT="$(dirname "$(realpath "$0")")"
BUILD_ENV="${OFFLINE_AI_BUILD_ENV:-$HOME/Library/Caches/Offline AI Build/venv}"
export PYTHONDONTWRITEBYTECODE=1

if [[ "${1:-}" == "--install-build-deps" ]]; then
  shift
  if [[ ! -x "$BUILD_ENV/bin/python" ]]; then
    "${PYTHON:-python3}" -m venv "$BUILD_ENV"
  fi
  "$BUILD_ENV/bin/python" -m pip install -r "$ROOT/native/build-requirements.txt"
fi

if [[ ! -x "$BUILD_ENV/bin/python" ]]; then
  printf 'Build tools are not installed. Run:\n  bash build_macos.sh --install-build-deps\n' >&2
  exit 1
fi

exec "$BUILD_ENV/bin/python" "$ROOT/native/package_macos.py" "$@"

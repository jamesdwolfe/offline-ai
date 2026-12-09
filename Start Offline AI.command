#!/bin/bash
set -euo pipefail
ROOT="$(dirname "$(realpath "$0")")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec python3 -B "$ROOT/app.py" --open --load-model

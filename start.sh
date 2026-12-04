#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

mkdir -p .tmp .android
export TEMP="$SCRIPT_DIR/.tmp"
export TMP="$SCRIPT_DIR/.tmp"
export ANDROID_USER_HOME="$SCRIPT_DIR/.android"

python3 main.py "$@"

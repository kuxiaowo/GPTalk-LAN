#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
exec conda run -n gptalk-lan python -B "$root/installer.py" uninstall "$@"

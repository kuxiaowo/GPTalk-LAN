#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
if ! conda run -n gptalk-lan python -V >/dev/null 2>&1; then
    conda env create -y -f "$root/environment.yml"
fi
exec conda run -n gptalk-lan python -B "$root/installer.py" install "$@"

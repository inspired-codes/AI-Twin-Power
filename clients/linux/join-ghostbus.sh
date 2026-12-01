#!/usr/bin/env bash
# Join this Linux machine to the Ghost Bus as a worker host.
# Run from the unpacked join bundle:  bash linux/join-ghostbus.sh [--no-runner] [--no-llm] [--no-autostart]
set -euo pipefail
B="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

missing=()
command -v python3 >/dev/null || missing+=("python3")
command -v ssh >/dev/null || missing+=("openssh-client (ssh)")
command -v ssh-keygen >/dev/null || missing+=("ssh-keygen")
command -v git >/dev/null || missing+=("git")
if [ "${#missing[@]}" -gt 0 ]; then
    echo "Missing: ${missing[*]}"
    echo "Install, e.g.  Fedora: sudo dnf install python3 openssh-clients git"
    echo "               Debian/Ubuntu: sudo apt install python3 openssh-client git"
    exit 1
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { echo "Python >= 3.8 required"; exit 1; }

if ! command -v ollama >/dev/null; then
    echo "Note: no Ollama found. For the free local-LLM worker install it (https://ollama.com/download),"
    echo "      then e.g. 'ollama pull qwen2.5:7b-instruct' and re-run this script."
fi

exec python3 "$B/ghost-setup.py" "$@"

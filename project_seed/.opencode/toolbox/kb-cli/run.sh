#!/usr/bin/env bash
# kb-cli — thin wrapper for the knowledge base CLI (.opencode/kb_cli.py).
# Usage: .opencode/toolbox/kb-cli/run.sh <command> [args...]  (same surface as kb_cli.py)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # .opencode/
exec "$ROOT/../.venv/bin/python" "$ROOT/kb_cli.py" "$@"

#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# run.sh  –  Install dependencies and launch Internet Monitor directly.
#            No .app bundle needed — great for development / quick testing.
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "════════════════════════════════════════════"
echo "  Internet Monitor — Quick Launch"
echo "════════════════════════════════════════════"

# ── 1. Ensure Python 3.9+ ────────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
  echo "❌  python3 not found."
  echo "    Install from: https://www.python.org/downloads/"
  exit 1
fi

PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJ=$(echo "$PY_VER" | cut -d. -f1)
PY_MIN=$(echo "$PY_VER" | cut -d. -f2)
if [[ "$PY_MAJ" -lt 3 || ( "$PY_MAJ" -eq 3 && "$PY_MIN" -lt 9 ) ]]; then
  echo "❌  Python 3.9+ required (found $PY_VER)."
  echo "    Install from: https://www.python.org/downloads/"
  exit 1
fi
echo "✅  Python $PY_VER"

# ── 2. Virtual environment ────────────────────────────────────────────────────
VENV="$SCRIPT_DIR/.venv"
if [ ! -d "$VENV" ]; then
  echo "⚙️   Creating virtual environment…"
  python3 -m venv "$VENV"
fi
# shellcheck source=/dev/null
source "$VENV/bin/activate"

# ── 3. Dependencies ───────────────────────────────────────────────────────────
echo "📦  Installing / verifying dependencies…"
pip install --quiet --upgrade pip
pip install --quiet rumps

# ── 4. Launch detached (terminal can be closed) ───────────────────────────────
echo ""
echo "🚀  Launching Internet Monitor in the background…"
echo "    A menu-bar icon will appear. Use 'Quit' in the menu to stop."
echo ""
nohup "$VENV/bin/python3" internet_monitor.py \
  > "$HOME/Library/Logs/Internet Monitor/app.log" 2>&1 &
disown
echo "✅  Running (PID $!). You can close this terminal."

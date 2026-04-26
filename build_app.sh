#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# build_app.sh  –  Package Internet Monitor as a standalone macOS .app bundle.
#                  Output: dist/Internet Monitor.app
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

APP_NAME="Internet Monitor"
APP_PATH="$SCRIPT_DIR/dist/$APP_NAME.app"

echo "════════════════════════════════════════════"
echo "  Internet Monitor — Build .app Bundle"
echo "════════════════════════════════════════════"

# ── 1. Python check ───────────────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
  echo "❌  python3 not found."
  exit 1
fi
PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJ=$(echo "$PY_VER" | cut -d. -f1)
PY_MIN=$(echo "$PY_VER" | cut -d. -f2)
if [[ "$PY_MAJ" -lt 3 || ( "$PY_MAJ" -eq 3 && "$PY_MIN" -lt 10 ) ]]; then
  echo "❌  Python 3.10+ required (found $PY_VER)."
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
echo "📦  Installing build dependencies…"
pip install --quiet --upgrade pip
pip install --quiet rumps py2app

# ── 4. Clean previous build ───────────────────────────────────────────────────
echo "🧹  Cleaning old build artifacts…"
rm -rf build dist

# ── 5. Build ──────────────────────────────────────────────────────────────────
echo "🔨  Building .app bundle (this may take 1-2 minutes)…"
python3 setup.py py2app 2>&1

# ── 6. Result ─────────────────────────────────────────────────────────────────
if [ -d "$APP_PATH" ]; then
  SIZE=$(du -sh "$APP_PATH" 2>/dev/null | cut -f1)
  echo ""
  echo "════════════════════════════════════════════"
  echo "✅  Build successful!"
  echo "    App:  $APP_PATH"
  echo "    Size: $SIZE"
  echo ""
  echo "  Install to Applications:"
  echo "    cp -r \"$APP_PATH\" ~/Applications/"
  echo ""
  echo "  Or open now:"
  echo "    open \"$APP_PATH\""
  echo "════════════════════════════════════════════"

  read -r -p "Open the app now? [y/N] " yn
  if [[ "$yn" =~ ^[Yy]$ ]]; then
    open "$APP_PATH"
  fi

  read -r -p "Copy to ~/Applications? [y/N] " yn
  if [[ "$yn" =~ ^[Yy]$ ]]; then
    cp -r "$APP_PATH" ~/Applications/
    echo "✅  Copied to ~/Applications/$APP_NAME.app"
  fi
else
  echo "❌  Build failed — 'dist/$APP_NAME.app' not found."
  exit 1
fi

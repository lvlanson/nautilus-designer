#!/usr/bin/env bash
# Restores the original Nautilus look and removes Nautilus Designer.
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/nautilus-designer"
BIN="$HOME/.local/bin/nautilus-designer"
ID="io.github.nautilus_designer"

if [ -x "$BIN" ]; then
    "$BIN" --restore || { echo "Could not restore the original look; nothing was removed." >&2; exit 1; }
fi
rm -f "$BIN" "$APP/nautilus_designer.py" "$DATA/applications/$ID.desktop" \
      "$DATA/icons/hicolor/scalable/apps/$ID.svg"
rm -rf "$APP/__pycache__" "${XDG_CACHE_HOME:-$HOME/.cache}/nautilus-designer"
rmdir "$APP" 2>/dev/null || true
echo "Removed. Restart Files to see the original look."
echo "Your saved designs are still in ${XDG_CONFIG_HOME:-$HOME/.config}/nautilus-designer (delete it if you like)."

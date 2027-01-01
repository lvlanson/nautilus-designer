#!/usr/bin/env bash
# Installs Nautilus Designer for the current user.
# Root is only used (via sudo, after asking) if system packages are missing.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/nautilus-designer"
BIN="$HOME/.local/bin"
ID="io.github.nautilus_designer"

die() { printf 'Error: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || die "run this as your normal user, not with sudo."

PY=/usr/bin/python3   # the system Python is the one that has the GTK bindings
[ -x "$PY" ] || PY="$(command -v python3 || true)"

deps_ok() {
    command -v nautilus >/dev/null && [ -n "$PY" ] && "$PY" - 2>/dev/null <<'PYEOF'
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk
import cairo
gi.require_foreign("cairo")
PYEOF
}

if ! deps_ok; then
    if command -v pacman >/dev/null; then
        cmd=(sudo pacman -S --needed nautilus gtk4 libadwaita python-gobject python-cairo adwaita-icon-theme)
    elif command -v apt-get >/dev/null; then
        cmd=(sudo apt-get install nautilus python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 adwaita-icon-theme)
    elif command -v dnf >/dev/null; then
        cmd=(sudo dnf install nautilus python3-gobject python3-cairo gtk4 libadwaita adwaita-icon-theme)
    elif command -v zypper >/dev/null; then
        cmd=(sudo zypper install nautilus python3-gobject python3-gobject-Gdk python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 adwaita-icon-theme)
    else
        die "missing packages. Please install Nautilus, GTK 4, libadwaita, PyGObject and pycairo, then run this again."
    fi
    printf 'Some required packages are missing. This would run:\n\n  %s\n\n' "${cmd[*]}"
    read -r -p "Continue? [y/N] " answer || answer=n
    [[ "$answer" =~ ^[Yy] ]] || die "cancelled, nothing was installed."
    "${cmd[@]}"
    PY=/usr/bin/python3; [ -x "$PY" ] || PY="$(command -v python3)"
    deps_ok || die "the required packages still cannot be loaded."
fi

"$PY" - <<'PYEOF' || die "your system is too old: GTK 4.16 and libadwaita 1.6 or newer are needed (GNOME 47+)."
import sys, gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk
gtk = (Gtk.get_major_version(), Gtk.get_minor_version())
adw = (Adw.get_major_version(), Adw.get_minor_version())
print("Found GTK %d.%d, libadwaita %d.%d" % (gtk + adw))
sys.exit(not (gtk >= (4, 16) and adw >= (1, 6)))
PYEOF

install -Dm755 "$HERE/nautilus_designer.py" "$APP/nautilus_designer.py"
install -Dm644 "$HERE/nautilus-designer.svg" "$DATA/icons/hicolor/scalable/apps/$ID.svg"
mkdir -p "$BIN" "$DATA/applications"
printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$PY" "$APP/nautilus_designer.py" > "$BIN/nautilus-designer"
chmod 755 "$BIN/nautilus-designer"
cat > "$DATA/applications/$ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Nautilus Designer
Comment=Design the look of the Files app
Exec="$BIN/nautilus-designer"
Icon=$ID
Terminal=false
Categories=GNOME;GTK;Settings;
EOF
update-desktop-database "$DATA/applications" 2>/dev/null || true

echo
echo "Installed. Open \"Nautilus Designer\" from your app launcher, or run:"
echo "  $BIN/nautilus-designer"

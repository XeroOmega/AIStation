#!/usr/bin/env bash
# A login-screen session "AIStation (machine working)": a bare kiosk compositor showing only the working-mode card,
# for someone coming back to a logged-out machine that works for another one. Its two buttons both end the session
# (back to the login screen): let the work finish, or stop it all (models unloaded, VRAM checked) first.
# Same pattern as a gamescope session: a /usr/share/wayland-sessions entry whose program exits -> the login screen.
#   sudo setup/aistation-session.sh on | off      status: no sudo
# Writes exactly two files; `off` removes exactly those two (nothing else).
set -euo pipefail

cmd="${1:-status}"
desktop_file="/usr/share/wayland-sessions/aistation.desktop"
bin_file="/usr/local/bin/aistation-session"
AISTATION_DIR="$(dirname "$(dirname "$(realpath "$0")")")"

compositor() {
  if command -v cage >/dev/null 2>&1; then echo cage
  elif command -v gamescope >/dev/null 2>&1; then echo gamescope
  else echo none; fi
}

need_root() { [ "$(id -u)" = 0 ] || { echo "run with sudo: sudo $0 $cmd"; exit 1; }; }

case "$cmd" in
on)
  need_root
  [ -f "$AISTATION_DIR/aistation.py" ] || { echo "no aistation.py in $AISTATION_DIR"; exit 1; }
  [ "$(compositor)" != none ] || echo "note: neither cage nor gamescope is installed: sudo apt install cage"
  mkdir -p /usr/share/wayland-sessions /usr/local/bin
  cat >"$desktop_file" <<EOF
[Desktop Entry]
Name=AIStation (machine working)
Comment=Only AIStation's working-mode card: let the work finish or stop it, then back to the login screen
Exec=$bin_file
Type=Application
DesktopNames=aistation
EOF
  chmod 644 "$desktop_file"
  cat >"$bin_file" <<EOF
#!/bin/bash
# Written by $AISTATION_DIR/setup/aistation-session.sh (off removes it).
card=(python3 "$AISTATION_DIR/aistation.py" --working --kiosk)
log="\$HOME/.local/state/aistation/session.log"     # what the compositor and the card said (for a bug report)
mkdir -p "\$(dirname "\$log")"
echo "=== \$(date -Is) AIStation session start" >> "\$log"
if command -v cage >/dev/null 2>&1; then exec cage -- "\${card[@]}" >> "\$log" 2>&1
elif command -v gamescope >/dev/null 2>&1; then exec gamescope -- "\${card[@]}" >> "\$log" 2>&1
else echo "no kiosk compositor: sudo apt install cage" >> "\$log"; exit 1; fi
EOF
  chmod 755 "$bin_file"
  echo "on: $desktop_file and $bin_file written (compositor: $(compositor)). Pick \"AIStation (machine working)\" at the login screen."
  ;;
off)
  need_root
  rm -f -- "$desktop_file" "$bin_file"
  echo "off: removed $desktop_file and $bin_file"
  ;;
status)
  for f in "$desktop_file" "$bin_file"; do
    [ -e "$f" ] && echo "present: $f" || echo "missing: $f"
  done
  echo "compositor: $(compositor)"
  ;;
*)
  echo "usage: sudo $0 on | off    or: $0 status"; exit 1 ;;
esac

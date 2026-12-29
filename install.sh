#!/usr/bin/env bash
# AIStation installer for this user (Pop!_OS / Ubuntu 24.04). Run from the unpacked folder:  ./install.sh
# Puts the app in the menu and starts the LAN node (aistationd) as a user service. Asks for sudo only for apt and
# linger, and says so first. Safe to run again.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "AIStation in: $DIR"

need=()
python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" 2>/dev/null \
  || need+=(python3-gi gir1.2-gtk-4.0 gir1.2-adw-1)
python3 -c "import gi; gi.require_version('Vte','3.91')" 2>/dev/null || need+=(gir1.2-vte-3.91)
if [ ${#need[@]} -gt 0 ]; then
  echo "Installing with apt (needs sudo): ${need[*]}"
  sudo apt install -y "${need[@]}"
fi

# App menu launcher, with this folder's real path.
mkdir -p ~/.local/share/applications
sed "s|@AISTATION_DIR@|$DIR|g" "$DIR/aistation.desktop" > ~/.local/share/applications/aistation.desktop
rm -f ~/.local/share/applications/helper-manager.desktop
update-desktop-database ~/.local/share/applications 2>/dev/null || true
echo "Launcher: AIStation (app menu)"

# LAN node as a user service, with this folder's real path.
mkdir -p ~/.config/systemd/user "$DIR/state/backups"
sed "s|%h/dev/AIStation|$DIR|g" "$DIR/aistationd.service" > ~/.config/systemd/user/aistationd.service
systemctl --user daemon-reload
systemctl --user enable aistationd
systemctl --user restart aistationd        # restart, not just start: after an update it must load the new code
sleep 1
python3 "$DIR/aistationd.py" --ping 127.0.0.1 || echo "aistationd didn't answer: journalctl --user -u aistationd"

if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
  echo "Keeping the node running with nobody logged in (needed for Wake-on-LAN later) needs sudo:"
  sudo loginctl enable-linger "$USER" || echo "skipped; run later: sudo loginctl enable-linger $USER"
fi

# Sleeping again after work (M18): the daemon may suspend this machine without a password (this user only)
if ! sudo -n test -f /etc/polkit-1/rules.d/50-aistation-suspend.rules 2>/dev/null; then
  echo "Letting AIStation put this machine back to sleep after work it was woken for needs sudo:"
  sudo "$DIR/setup/power-polkit.sh" on "$USER" || echo "skipped; later: Settings > Sleeping after work > Set up"
fi

command -v ollama >/dev/null || echo "Note: Ollama isn't installed on this machine (https://ollama.com/download)."

cat <<EOF

Done. Last step: give this machine the SAME secret as your other one (by hand or over SSH, never via a web service):
  on the other machine:  python3 ~/dev/AIStation/aistationd.py --show-secret
  here:                  python3 "$DIR/aistationd.py" --set-secret <the 64 characters>
                         systemctl --user restart aistationd
  check from here:       python3 "$DIR/aistationd.py" --info <other machine's IP>
                         python3 "$DIR/aistationd.py" --find
Optional, to use this machine's models from the others:  sudo "$DIR/setup/ollama-lan.sh" on   (README)

Your profile: in the app, Who? > Add a person… (each person adds their own, with their own PIN). On your first
machine the first profile with a PIN becomes the COMMANDER, the only person who decides the helpers' rules and
training setup (machines joining later take the commander from the hub). Or from a shell:
  python3 "$DIR/aistationd.py" --profile-add YOURNAME --home $(hostname)
  python3 "$DIR/aistationd.py" --profile-pin YOURNAME
Then set up a project's helper rules + VISION.md:  python3 "$DIR/aistationd.py" --kit PROJECT_FOLDER   (README)
EOF

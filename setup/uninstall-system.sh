#!/usr/bin/env bash
# Undoes AIStation's system (root) changes on this machine; the app's Settings > Uninstall runs it (pkexec):
#   sudo ./setup/uninstall-system.sh
# - the suspend rule (setup/power-polkit.sh off)
# - the Ollama LAN setup, if it was on (setup/ollama-lan.sh off: Ollama back to 127.0.0.1, AIStation's firewall
#   rules removed; restarting Ollama unloads its models)
# - AIStation's CPU Ollama service (/etc/systemd/system/ollama-cpu.service, from setup/ollama-cpu.service), if it is
#   AIStation's (its Description line); the models stay (they are the main Ollama's)
# Not undone (other things may use them): the apt packages, "linger" (loginctl disable-linger USER), the SSH server.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

"$DIR/power-polkit.sh" off

lan_on=no
compgen -G "/etc/systemd/system/ollama*.service.d/aistation-lan.conf" >/dev/null && lan_on=yes
command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q aistation && lan_on=yes
if [ "$lan_on" = yes ]; then
  "$DIR/ollama-lan.sh" off
else
  echo "Ollama LAN setup: wasn't on."
fi
cpu=/etc/systemd/system/ollama-cpu.service
if [ -f "$cpu" ] && grep -q '^Description=Ollama (CPU only, port 11435)$' "$cpu"; then
  systemctl disable --now ollama-cpu 2>/dev/null || true
  rm -f "$cpu"
  systemctl daemon-reload
  echo "CPU Ollama service: removed (the models stay)."
elif [ -f "$cpu" ]; then
  echo "CPU Ollama service: $cpu isn't AIStation's: left alone."
else
  echo "CPU Ollama service: wasn't installed."
fi
echo "System changes undone."

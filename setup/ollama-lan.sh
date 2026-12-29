#!/usr/bin/env bash
# Makes this machine's Ollama usable from the other machines on the PRIVATE LAN, and from nowhere else.
#   sudo ./setup/ollama-lan.sh on       Ollama(s) listen on all addresses; firewall allows only the LAN subnet
#   sudo ./setup/ollama-lan.sh off      back to 127.0.0.1 only; removes AIStation's firewall rules
#   sudo ./setup/ollama-lan.sh status
# What "on" changes (nothing else):
#   /etc/systemd/system/ollama.service.d/aistation-lan.conf      OLLAMA_HOST=0.0.0.0:11434, OLLAMA_MAX_LOADED_MODELS=1
#   /etc/systemd/system/ollama-cpu.service.d/aistation-lan.conf  OLLAMA_HOST=0.0.0.0:11435 (only if ollama-cpu exists)
#   ufw rules tagged "aistation": allow the LAN subnet to tcp 11434, 11435, 11500 and udp 11501; deny everyone else
#   on 11434 / 11435. Ollama has no login: the firewall is what keeps it on the LAN (the router keeps the internet out).
# Restarting Ollama unloads its models: don't run this while a helper is working.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
cmd="${1:-status}"

iface=$(ip -4 route show default | awk '{print $5; exit}')
cidr=$(ip -4 -o addr show dev "$iface" | awk '{print $4; exit}')
subnet=$(python3 -c "import ipaddress,sys; n=ipaddress.ip_interface(sys.argv[1]).network; \
print(n if n.is_private else '')" "$cidr")
[ -n "$subnet" ] || { echo "the default network ($iface $cidr) isn't a private LAN; refusing"; exit 1; }

units=(ollama)
systemctl list-unit-files ollama-cpu.service >/dev/null 2>&1 && units+=(ollama-cpu)
port_of() { [ "$1" = ollama ] && echo 11434 || echo 11435; }

ufw_rules() {   # the allows go in first: ufw takes the first rule that matches
  for port in 11434 11435 11500; do ufw allow from "$subnet" to any port $port proto tcp comment aistation; done
  ufw allow from "$subnet" to any port 11501 proto udp comment aistation
  for port in 11434 11435; do ufw deny $port/tcp comment aistation; done
}

case "$cmd" in
on)
  command -v ufw >/dev/null || { echo "ufw isn't installed: sudo apt install ufw, then run this again"; exit 1; }
  echo "LAN: $subnet (on $iface)"
  ufw_rules
  if ! ufw status | grep -q "Status: active"; then
    echo
    echo "ufw is OFF, so the rules above don't apply yet. Turning it on blocks every other incoming connection"
    echo "(outgoing stays open). SSH from the LAN is allowed too if this machine has an SSH server."
    read -r -p "Turn ufw on now? [y/N] " yes
    if [ "${yes,,}" = y ]; then
      systemctl list-unit-files ssh.service >/dev/null 2>&1 && ufw allow from "$subnet" to any port 22 proto tcp comment aistation
      ufw --force enable
    else
      echo "Left ufw off. Ollama will NOT be opened without the firewall; nothing else changed."
      exit 1
    fi
  fi
  for u in "${units[@]}"; do
    d=/etc/systemd/system/$u.service.d
    mkdir -p "$d"
    {
      echo "# AIStation (setup/ollama-lan.sh): reachable from the LAN; ufw keeps everyone else out."
      echo "[Service]"
      echo "Environment=\"OLLAMA_HOST=0.0.0.0:$(port_of "$u")\""
      [ "$u" = ollama ] && echo 'Environment="OLLAMA_MAX_LOADED_MODELS=1"'
    } > "$d/aistation-lan.conf"
  done
  systemctl daemon-reload
  for u in "${units[@]}"; do systemctl restart "$u"; done
  echo "On. From another machine:  curl http://$(ip -4 -o addr show dev "$iface" | awk '{split($4,a,"/"); print a[1]; exit}'):11434/api/version"
  ;;
off)
  for u in "${units[@]}"; do rm -f "/etc/systemd/system/$u.service.d/aistation-lan.conf"; done
  systemctl daemon-reload
  for u in "${units[@]}"; do systemctl restart "$u"; done
  # 'ufw delete' needs each rule spelled the same way it was added:
  if command -v ufw >/dev/null; then
    for port in 11434 11435 11500; do ufw delete allow from "$subnet" to any port $port proto tcp >/dev/null 2>&1 || true; done
    ufw delete allow from "$subnet" to any port 11501 proto udp >/dev/null 2>&1 || true
    ufw delete allow from "$subnet" to any port 22 proto tcp >/dev/null 2>&1 || true
    for port in 11434 11435; do ufw delete deny $port/tcp >/dev/null 2>&1 || true; done
  fi
  echo "Off: Ollama listens on 127.0.0.1 only again; AIStation's ufw rules removed (ufw itself left as it was)."
  ;;
status)
  echo "LAN: $subnet (on $iface)"
  for u in "${units[@]}"; do
    f="/etc/systemd/system/$u.service.d/aistation-lan.conf"
    echo "$u: $([ -f "$f" ] && echo "on the LAN" || echo "local only")"
  done
  command -v ufw >/dev/null && ufw status | grep -E "Status|aistation" || echo "ufw not installed"
  ss -ltn 2>/dev/null | grep -E ':(11434|11435|11500) ' || true
  ;;
*) echo "usage: sudo $0 on|off|status"; exit 1 ;;
esac

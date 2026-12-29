#!/usr/bin/env bash
# Lets AIStation's daemon (a user service) put this machine back to sleep after work it was woken for (M18).
# Without it, logind refuses: suspending from outside the active session needs an admin password.
#   sudo ./setup/power-polkit.sh on USER     USER = the account the aistationd service runs as
#   sudo ./setup/power-polkit.sh off
#   sudo ./setup/power-polkit.sh status
# What "on" changes (nothing else):
#   /etc/polkit-1/rules.d/50-aistation-suspend.rules (root, 0644): USER may suspend (login1.suspend,
#   suspend-multiple-sessions, suspend-ignore-inhibit). Nothing else: not reboot, not power off, no other user.
# polkit reads its rules by itself: nothing is restarted. Only names from `man 8 polkit` are used.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
cmd="${1:-status}"
rule=/etc/polkit-1/rules.d/50-aistation-suspend.rules

case "$cmd" in
on)
  who="${2:-}"
  [ -n "$who" ] || { echo "usage: sudo $0 on USER   (the account aistationd runs as)"; exit 1; }
  [[ "$who" =~ ^[a-z_][a-z0-9_.-]*$ ]] || { echo "\"$who\" isn't a valid user name"; exit 1; }
  id -u "$who" >/dev/null 2>&1 || { echo "there is no user \"$who\" on this machine"; exit 1; }
  install -d -m 0755 /etc/polkit-1/rules.d
  tmp=$(mktemp)
  cat >"$tmp" <<EOF
// AIStation (setup/power-polkit.sh): $who may suspend this machine, so a machine woken for work sleeps again.
polkit.addRule(function(action, subject) {
  if (subject.user == "$who" && (
      action.id == "org.freedesktop.login1.suspend" ||
      action.id == "org.freedesktop.login1.suspend-multiple-sessions" ||
      action.id == "org.freedesktop.login1.suspend-ignore-inhibit")) {
    return polkit.Result.YES;
  }
});
EOF
  install -o root -g root -m 0644 "$tmp" "$rule"
  rm -f "$tmp"
  echo "On: $who may suspend this machine ($rule)."
  ;;
off)
  rm -f "$rule"
  echo "Off: the rule is removed; suspending from the daemon needs an admin password again."
  ;;
status)
  if [ -f "$rule" ]; then
    echo "On: $(grep -o 'subject.user == "[^"]*"' "$rule" | cut -d'"' -f2) may suspend this machine ($rule)."
  else
    echo "Off: no AIStation suspend rule (the daemon can't put this machine to sleep)."
  fi
  ;;
*)
  echo "usage: sudo $0 on USER | off | status"
  exit 1
  ;;
esac

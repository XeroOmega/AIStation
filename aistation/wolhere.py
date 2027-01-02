"""Is THIS machine ready to be woken by Wake-on-LAN? (2027-01-01; `aistationd.py --wol-check`). Reads the active
wired connection's NetworkManager setting and the card's PCI wakeup flag as the user; ethtool's Wake-on lines need
root, so the user runs `sudo ethtool <iface> > /tmp/ethtool.txt` and passes the file (this never runs sudo). The
verdict comes from wolcheck (card 22). Read-only: changes nothing."""
import subprocess
from pathlib import Path

from . import wolcheck


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def check_here(ethtool_file=None):
    """The wired connection NetworkManager has up, checked with wolcheck. Returns 0 ready, 2 not."""
    if ethtool_file and not Path(ethtool_file).is_file():       # 2027-01-01: a missing file gave a traceback
        print(f"there's no file {ethtool_file}: make it first with  sudo ethtool <the card's name> > {ethtool_file}  "
              f"(the card's name: run this without --ethtool, it prints it first, e.g. enp4s0)")
        return 2
    conns = [ln.split(":") for ln in _run(["nmcli", "-t", "-f", "NAME,DEVICE,TYPE", "connection", "show",
                                            "--active"]).splitlines()]
    wired = [(c[0], c[1]) for c in conns if len(c) == 3 and c[2] == "802-3-ethernet"
             and Path(f"/sys/class/net/{c[1]}/device").exists()]
    if not wired:
        print("no active wired connection here: wake-on-LAN needs a cable")
        return 2
    code = 0
    for name, dev in wired:
        nm = _run(["nmcli", "-g", "802-3-ethernet.wake-on-lan", "connection", "show", name])
        try:
            wake = Path(f"/sys/class/net/{dev}/device/power/wakeup").read_text()
        except OSError:
            wake = ""
        eth = Path(ethtool_file).read_text() if ethtool_file else _run(["ethtool", dev])
        r = wolcheck.check(eth, nm, wake)
        known = bool(wolcheck.ethtool(eth)["supports"])
        if not known:                                  # no ethtool lines = unknown, not "unsupported"
            r["problems"] = [x for x in r["problems"] if not x.startswith("the network card doesn't support")]
        print(f"{dev} ({name}): {'READY' if r['ready'] else 'not ready' if r['problems'] else 'card unknown'}")
        for pr in r["problems"]:
            print("  - " + pr.replace("<iface>", dev).replace("<conn>", repr(name)))
            if pr.startswith("the card's PCI device"):       # the concrete commands, not just "a udev rule"
                print(f"      now:   echo enabled | sudo tee /sys/class/net/{dev}/device/power/wakeup")
                print(f"      keep:  echo 'ACTION==\"add\", SUBSYSTEM==\"net\", KERNEL==\"{dev}\", "
                      f"ATTR{{device/power/wakeup}}=\"enabled\"' | sudo tee /etc/udev/rules.d/81-wol.rules")
        if not known:
            print(f"  - the card itself: unknown (ethtool needs root for these lines: run  sudo ethtool {dev} > /tmp/ethtool.txt  then this "
                  f"again with  --ethtool /tmp/ethtool.txt)")
        code = code if r["ready"] else 2
    return code

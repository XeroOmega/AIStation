"""
Utilities for parsing output from ethtool and nmcli to determine if a machine is ready for Wake‑On‑LAN.
"""

import re

def ethtool(text):
    """Parse ethtool output and return {'supports': str, 'wake_on': str}."""
    if not isinstance(text, str):
        text = ""
    supports = ""
    wake_on = ""
    for line in text.splitlines():
        if not supports:
            m = re.search(r"^\s*Supports Wake-on:\s*(\S+)", line)
            if m:
                supports = m.group(1)
        if not wake_on:
            m = re.search(r"^\s*Wake-on:\s*(\S+)", line)
            if m:
                wake_on = m.group(1)
        if supports and wake_on:
            break
    return {"supports": supports, "wake_on": wake_on}

def nmcli(text):
    """Parse nmcli output and return the wake‑on‑lan value."""
    if not isinstance(text, str):
        return ""
    lines = text.splitlines()
    # Look for full output line
    for line in lines:
        if "802-3-ethernet.wake-on-lan:" in line:
            m = re.search(r"802-3-ethernet.wake-on-lan:\s*(\S+)", line)
            if m:
                return m.group(1)
    # No full line, take first non‑empty line
    for line in lines:
        if line.strip():
            val = line.strip()
            val = re.sub(r",\s+", ",", val)
            return val
    return ""

def check(ethtool_text, nmcli_text, wakeup_text):
    """Return {'ready': bool, 'problems': [str]} describing WOL readiness."""
    ethtool_res = ethtool(ethtool_text)
    supports = ethtool_res.get("supports", "")
    wake_on = ethtool_res.get("wake_on", "")
    nmcli_val = nmcli(nmcli_text)
    wakeup = wakeup_text.strip() if isinstance(wakeup_text, str) else ""

    problems = []

    # 1. Supports Wake‑on‑lan must contain 'g'
    if "g" not in supports:
        problems.append(
            "the network card doesn't support magic-packet wake (ethtool shows no 'g' in Supports Wake-on): "
            "check the BIOS (Wake on PCI-E, ErP off)"
        )
    else:
        # 2. Wake‑on must contain 'g'
        if "g" not in wake_on:
            problems.append(
                f"wake on magic packet is off (Wake-on: {wake_on or 'unknown'}): "
                "turn it on with ethtool -s <iface> wol g"
            )

    # 3. NetworkManager must keep it on
    if "magic" not in nmcli_val:
        problems.append(
            f"NetworkManager doesn't keep it on (wake-on-lan: {nmcli_val or 'unknown'}): "
            "nmcli connection modify <conn> 802-3-ethernet.wake-on-lan magic"
        )

    # 4. PCI device wake‑up must be enabled
    if wakeup != "enabled":
        problems.append(
            f"the card's PCI device may not wake the machine (power/wakeup: {wakeup or 'unknown'}): "
            "enable it (a udev rule keeps it)"
        )

    return {"ready": not problems, "problems": problems}

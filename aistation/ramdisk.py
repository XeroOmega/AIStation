"""/tmp in RAM (a "ramdisk"), so work files don't wear the SSD: the status, a suggested size, and the exact commands
(+ backup and undo) for the user to run with their own sudo. It never runs anything itself: it only reads and
builds text. Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 4), reviewed and fixed by Claude."""

import os
import re
from typing import Dict, List, Optional, Union

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
OPTIONS = "defaults,noatime,nosuid,nodev,mode=1777"


# ----------------------------------------------------------------------
# Helper functions
# ----------------------------------------------------------------------
def ram_gib(meminfo_text: str) -> float:
    """Convert the MemTotal line of /proc/meminfo to GiB (rounded to 1 decimal).
    Return 0.0 if the line is missing or cannot be parsed."""
    if not isinstance(meminfo_text, str):
        return 0.0
    for line in meminfo_text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    kb = float(parts[1])
                    gib = kb / 1024**2
                    return round(gib, 1)
                except ValueError:
                    pass
    return 0.0


def _parse_size_to_gib(size_str: str) -> Optional[float]:
    """Convert a size string like '8388608k', '512m', '8g' to GiB (rounded to 1 decimal).
    Return None if the suffix is unknown."""
    match = re.fullmatch(r"(\d+)([kKmMgG])", size_str.strip())
    if not match:
        return None
    value, unit = match.groups()
    try:
        val = int(value)
    except ValueError:
        return None
    unit = unit.lower()
    if unit == "k":
        multiplier = 1024
    elif unit == "m":
        multiplier = 1024**2
    elif unit == "g":
        multiplier = 1024**3
    else:
        return None
    bytes_ = val * multiplier
    gib = bytes_ / 1024**3
    return round(gib, 1)


def tmp_mount(mounts_text: str) -> Optional[Dict[str, Union[str, float, None]]]:
    """Parse /proc/mounts and return the /tmp entry.
    Output: {"type": type, "size_gib": <float or None>}.
    Return None if /tmp is not mounted."""
    if not isinstance(mounts_text, str):
        return None
    for line in mounts_text.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        target = fields[1]
        if target != "/tmp":
            continue
        mtype = fields[2]
        options = fields[3]
        size_gib = None
        for opt in options.split(","):
            if opt.startswith("size="):
                size_gib = _parse_size_to_gib(opt.split("=", 1)[1])
                break
        return {"type": mtype, "size_gib": size_gib}
    return None


def fstab_tmp(fstab_text: str) -> Optional[str]:
    """Return the first non‑comment, non‑blank /etc/fstab line whose second field is /tmp."""
    if not isinstance(fstab_text, str):
        return None
    for line in fstab_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) >= 2 and fields[1] == "/tmp":
            return stripped
    return None


def suggest_gib(ram: float) -> Optional[int]:
    """Suggest a /tmp size as an int GiB: ram//8, clamped 2–16. Return None if ram < 8."""
    if ram < 8:
        return None
    n = int(ram // 8)
    if n < 2:
        n = 2
    if n > 16:
        n = 16
    return n


def status(
    mounts_text: str, meminfo_text: str, fstab_text: str
) -> Dict[str, Union[bool, float, str, None]]:
    """Return a status dict describing the current /tmp situation."""
    mount = tmp_mount(mounts_text)
    in_ram = mount is not None and mount["type"] in ("tmpfs", "ramfs")
    size_gib = mount["size_gib"] if mount else None
    ram_gib_val = ram_gib(meminfo_text)
    fstab_line = fstab_tmp(fstab_text)

    if in_ram:
        size_part = f"{size_gib:.1f}" if size_gib is not None else "?"
        say = (
            f"/tmp is in RAM ({size_part} GiB of {ram_gib_val:.1f} GiB): "
            f"work files there never touch the SSD"
        )
    else:
        say = "/tmp is on the disk: work files there are written to the SSD"

    return {
        "in_ram": in_ram,
        "size_gib": size_gib,
        "ram_gib": ram_gib_val,
        "fstab_line": fstab_line,
        "say": say,
    }


def plan(
    ram: float, fstab_text: str, size_gib: Optional[int] = None
) -> Dict[str, Union[bool, int, str, List[str]]]:
    """Build a plan to add /tmp to RAM."""
    # Low RAM
    if ram < 8:
        return {
            "ok": False,
            "reason": f"this machine has {ram:g} GiB of RAM: too little to give /tmp its own share",
        }

    # Size validation
    if size_gib is None:
        size_gib = suggest_gib(ram)
        if size_gib is None:
            return {
                "ok": False,
                "reason": "unable to suggest a size",
            }
    else:
        if not isinstance(size_gib, int) or size_gib < 1 or size_gib > int(ram // 2):
            max_allowed = int(ram // 2)
            return {
                "ok": False,
                "reason": f"the size must be a whole number of GiB from 1 to {max_allowed} (half the RAM), "
                          f"not {size_gib!r}",
            }

    # Existing /tmp line
    existing = fstab_tmp(fstab_text)
    if existing:
        return {
            "ok": False,
            "reason": f"/etc/fstab already has a /tmp line: {existing}: change it by hand, or remove it first",
        }

    # Build line
    line = f"tmpfs /tmp tmpfs {OPTIONS},size={size_gib}G 0 0"

    return {
        "ok": True,
        "size_gib": size_gib,
        "line": line,
        "commands": [
            "sudo cp /etc/fstab /etc/fstab.aistation-backup",
            f"echo '{line}' | sudo tee -a /etc/fstab",
            "sudo systemctl daemon-reload",
        ],
        "undo": [
            "sudo cp /etc/fstab.aistation-backup /etc/fstab",
            "sudo systemctl daemon-reload",
        ],
        "after": (
            "Restart the computer: /tmp is in RAM after that. Anything in /tmp is gone at every restart, "
            "so keep nothing there you need."
        ),
        "say": f"/tmp gets up to {size_gib} GiB of RAM; it only uses RAM as files fill it",
    }


def scratch(project_name: str, in_ram: bool) -> Optional[str]:
    """Return a scratch directory path under /tmp/aistation-work if valid."""
    if not in_ram:
        return None
    if not isinstance(project_name, str):
        return None
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", project_name):
        return None
    if project_name in (".", ".."):
        return None
    return f"/tmp/aistation-work/{project_name}"


# ----------------------------------------------------------------------
# Read status from the real system – used only internally
# ----------------------------------------------------------------------
def read_status() -> Dict[str, Union[bool, float, str, None]]:
    """Read the real /proc/mounts, /proc/meminfo and /etc/fstab.
    Any file that cannot be read returns an empty string for its content."""
    def _read(path: str) -> str:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    mounts = _read("/proc/mounts")
    meminfo = _read("/proc/meminfo")
    fstab = _read("/etc/fstab")
    return status(mounts, meminfo, fstab)

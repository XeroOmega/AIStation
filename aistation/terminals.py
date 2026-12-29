"""What the Terminal tab runs: a local shell, or SSH to a LAN node. No GTK here, so it can be tested.

Remote shells are plain `ssh` (its own login, keys and encryption); AIStation never runs commands on a node itself.
Like everything else, SSH targets must be private LAN addresses.
"""
import os
import pathlib
import pwd
import re
import shutil
import socket
import subprocess

from . import lan

USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")


def local_user():
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def shell_command():
    """argv for a local login shell."""
    sh = os.environ.get("SHELL") or (pwd.getpwuid(os.getuid()).pw_shell if hasattr(os, "getuid") else "")
    if not sh or not os.path.exists(sh):
        sh = shutil.which("bash") or "/bin/sh"
    return [sh, "-l"]


def ssh_command(host, user=None, port=22):
    """argv for `ssh user@host` to a LAN node. Raises (RuntimeError / ValueError) for a non-LAN host or a bad user."""
    if not shutil.which("ssh"):
        raise RuntimeError("ssh isn't installed (sudo apt install openssh-client)")
    lan.resolve_lan(host)                                  # LAN only, checked before anything runs
    user = (user or local_user()).strip()
    if not USER_RE.match(user):
        raise ValueError(f"not a user name: {user!r}")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"not a port: {port!r}")
    argv = ["ssh", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4"]
    if port != 22:
        argv += ["-p", str(port)]
    return argv + ["--", f"{user}@{host}"]


# ---------- easy SSH setup (Nodes tab "Set up SSH") ----------
SSH_DIR = pathlib.Path.home() / ".ssh"
OPTS = ["-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=6"]   # LAN: trust a new machine's key once


def ssh_server_up(host="127.0.0.1", port=22, timeout=1.0):
    """Is an SSH server listening (on this machine, by default)?"""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            return s.recv(4).startswith(b"SSH-")
    except OSError:
        return False


def public_key():
    """This user's SSH public key file, or None."""
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        p = SSH_DIR / name
        if p.is_file():
            return p
    return None


def make_key():
    """Makes an ed25519 key (no passphrase, so AIStation can log in by itself). Returns the .pub path."""
    have = public_key()
    if have:
        return have
    SSH_DIR.mkdir(mode=0o700, exist_ok=True)
    key = SSH_DIR / "id_ed25519"
    r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"aistation@{socket.gethostname()}",
                        "-f", str(key)], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(f"ssh-keygen failed: {(r.stderr or r.stdout).strip()}")
    return key.with_suffix(".pub")


def ssh_works(host, user, port=22):
    """True if a key login to user@host works now (no password, no questions)."""
    argv = ssh_command(host, user, port)
    argv[1:1] = ["-o", "BatchMode=yes"] + OPTS
    try:
        return subprocess.run(argv + ["true"], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def copy_key_command(host, user, port=22):
    """argv for ssh-copy-id (run in a terminal: the user types that machine's password once)."""
    if not shutil.which("ssh-copy-id"):
        raise RuntimeError("ssh-copy-id isn't installed (sudo apt install openssh-client)")
    pub = public_key()
    if not pub:
        raise RuntimeError("no SSH key yet (make one first)")
    argv = ssh_command(host, user, port)
    return ["ssh-copy-id", "-i", str(pub)] + OPTS + (["-p", str(port)] if port != 22 else []) + [argv[-1]]


ALLOW_SSH = ["pkexec", "sh", "-c", "apt-get install -y openssh-server && systemctl enable --now ssh"]


def environment():
    """Environment for a terminal child: ours, with a proper TERM and without things meant only for this app."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIO_LAUNCHED_", "DESKTOP_STARTUP_ID"))}
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    return [f"{k}={v}" for k, v in env.items()]

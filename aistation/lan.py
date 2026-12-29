"""The LAN rules every AIStation network call follows, plus this machine's network facts.

- Private LAN only: the daemon answers, and the client talks to, only private / loopback / link-local addresses.
  A public address is refused before any packet is sent.
- Signed requests: HMAC-SHA256 with the shared secret (state/secret) over method, path, time, a one-time nonce and the
  body's hash. The secret never crosses the network; a request older than WINDOW seconds or seen before is refused.
"""
import hashlib
import hmac
import ipaddress
import os
import pathlib
import secrets
import socket
import threading
import time

from . import team

SECRET = team.STATE / "secret"
PORT = 11500
WINDOW = 30            # seconds a signed request stays valid (both machines keep NTP time on Pop!_OS)


def is_lan(addr):
    """True for a private, loopback or link-local IP (v4 or v6, including v4-mapped v6)."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified and not ip.is_reserved)


def resolve_lan(host):
    """The address to use for `host` (an IP or a LAN name). Raises if any address it resolves to isn't on the LAN."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise RuntimeError(f"can't find {host}: {e}") from None
    addrs = [i[4][0] for i in infos]
    bad = [a for a in addrs if not is_lan(a)]
    if not addrs or bad:
        raise RuntimeError(f"{host} is not a private LAN address ({', '.join(bad or ['nothing found'])}); refused")
    return addrs[0]


# ---------- the shared secret ----------
def load_secret(path=None):
    """The shared secret (bytes). Made on first use (64 hex chars, file mode 600). Copy the same file to every node."""
    p = pathlib.Path(path or SECRET)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32) + "\n")
    text = p.read_text().strip()
    if len(text) < 32:
        raise RuntimeError(f"{p} is too short to be a secret (want 64 hex chars)")
    return text.encode()


def set_secret(text, path=None):
    text = text.strip()
    if len(text) < 32:
        raise RuntimeError("a secret must be at least 32 characters")
    p = pathlib.Path(path or SECRET)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text + "\n")
    os.replace(tmp, p)


# ---------- signing ----------
def _message(method, path, ts, nonce, body):
    return "\n".join([method.upper(), path, str(ts), nonce, hashlib.sha256(body or b"").hexdigest()]).encode()


def sign(secret, method, path, body=b"", ts=None, nonce=None):
    """Headers for a signed request."""
    ts = int(time.time()) if ts is None else ts
    nonce = nonce or secrets.token_hex(16)
    sig = hmac.new(secret, _message(method, path, ts, nonce, body), hashlib.sha256).hexdigest()
    return {"X-AIS-Time": str(ts), "X-AIS-Nonce": nonce, "X-AIS-Sig": sig}


class Verifier:
    """Checks signed requests; remembers nonces for WINDOW*2 seconds so a captured request can't be replayed."""

    def __init__(self, secret, window=WINDOW, clock=time.time):
        self.secret, self.window, self.clock = secret, window, clock
        self.seen = {}
        self.lock = threading.Lock()

    def check(self, method, path, headers, body):
        """None if the request is good, else the reason it's refused."""
        try:
            ts, nonce, sig = int(headers["X-AIS-Time"]), headers["X-AIS-Nonce"], headers["X-AIS-Sig"]
        except (KeyError, TypeError, ValueError):
            return "not signed"
        now = self.clock()
        if abs(now - ts) > self.window:
            return "too old (or the clocks differ by more than %ds)" % self.window
        if not (8 <= len(nonce) <= 64):
            return "bad nonce"
        want = hmac.new(self.secret, _message(method, path, ts, nonce, body), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, sig):
            return "bad signature (a different secret?)"
        with self.lock:
            for n, t in list(self.seen.items()):
                if now - t > self.window * 2:
                    del self.seen[n]
            if nonce in self.seen:
                return "replayed"
            self.seen[nonce] = now
        return None


# ---------- this machine ----------
def default_iface():
    """The network interface of the default route (from /proc/net/route), or None."""
    try:
        for line in pathlib.Path("/proc/net/route").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000":
                return f[0]
    except OSError:
        pass
    return None


def lan_ip():
    """This machine's IPv4 address on the LAN (the one its default route uses), or None. Sends nothing."""
    try:
        for line in pathlib.Path("/proc/net/route").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000":
                gw = socket.inet_ntoa(int(f[2], 16).to_bytes(4, "little"))
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    s.connect((gw, 9))              # UDP connect only picks the route; no packet goes out
                    ip = s.getsockname()[0]
                finally:
                    s.close()
                return ip if is_lan(ip) else None
    except (OSError, ValueError):
        pass
    return None


def iface_info(name):
    """{name, mac, wired} for an interface (wired = not Wi-Fi; Wake-on-LAN usually needs wired)."""
    base = pathlib.Path("/sys/class/net") / name
    try:
        mac = (base / "address").read_text().strip()
    except OSError:
        mac = ""
    return {"name": name, "mac": mac, "wired": not (base / "wireless").exists()}

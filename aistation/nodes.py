"""The machines this AIStation knows (state/nodes.json), and finding AIStation nodes on the LAN.

Finding: the app broadcasts a signed "discover" on UDP DISCOVERY_PORT; each daemon with the same secret answers with a
signed "here" (host name, port, IP, MAC). A daemon with another secret doesn't answer, and a reply that isn't signed
with ours is ignored, so strangers on the LAN neither see us nor get listed.
"""
import datetime
import hashlib
import hmac
import json
import os
import secrets
import socket
import threading
import time

from . import lan, team

FILE = team.STATE / "nodes.json"
DISCOVERY_PORT = 11501
MAX_PACKET = 2048


# ---------- the list ----------
def load():
    """[{name, host, port, mac, added}] of the peers (this machine isn't listed; it's always 127.0.0.1)."""
    try:
        data = json.loads(FILE.read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(nodes):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(nodes, indent=2) + "\n")
    os.replace(tmp, FILE)


def add(host, port=lan.PORT, name=None, mac=None):
    """Adds (or updates) a peer. Refuses an address that isn't on the private LAN."""
    lan.resolve_lan(host)
    nodes = [n for n in load() if not (n["host"] == host and n.get("port", lan.PORT) == port)]
    entry = {"name": name or host, "host": host, "port": port, "mac": mac or "",
             "added": datetime.datetime.now().isoformat(timespec="seconds")}
    nodes.append(entry)
    _save(nodes)
    team.log(f"nodes: added {entry['name']} ({host}:{port})")
    return entry


def remember(host, port, **facts):
    """Updates what we know of a peer (name, mac) after it answered; only fields that changed are written."""
    nodes = load()
    for n in nodes:
        if n["host"] == host and n.get("port", lan.PORT) == port:
            changed = {k: v for k, v in facts.items() if v and n.get(k) != v}
            if changed:
                n.update(changed)
                _save(nodes)
            return


def learn(found, me=None):
    """The hub keeps its list up to date from discovery (`discover()`'s answers, all signed with our secret):
    a new machine is added; a known MAC at a new address is moved there (DHCP); `me` (this machine's host name)
    is skipped. Returns the names added or moved."""
    me = me or socket.gethostname()
    nodes, changed, dirty = load(), [], False
    for f in found:
        ip, port, mac, name = f.get("ip") or f.get("from"), f.get("port") or lan.PORT, f.get("mac") or "", f.get("host")
        if not ip or name == me or not lan.is_lan(ip):
            continue
        same_mac = next((n for n in nodes if mac and n.get("mac", "").lower() == mac.lower()), None)
        same_addr = next((n for n in nodes if n["host"] == ip and n.get("port", lan.PORT) == port), None)
        if same_addr:
            if mac and not same_addr.get("mac"):
                same_addr["mac"], dirty = mac, True
            continue
        if same_mac:
            team.log(f"nodes: {same_mac.get('name')} moved {same_mac['host']} -> {ip}")
            same_mac.update(host=ip, port=port)
            changed.append(same_mac.get("name") or ip)
            continue
        entry = {"name": name or ip, "host": ip, "port": port, "mac": mac,
                 "added": datetime.datetime.now().isoformat(timespec="seconds"), "found": True}
        nodes.append(entry)
        team.log(f"nodes: found {entry['name']} ({ip}:{port}) on the LAN")
        changed.append(entry["name"])
    if changed or dirty:
        _save(nodes)
    return changed


def remove(host, port=lan.PORT):
    nodes = load()
    keep = [n for n in nodes if not (n["host"] == host and n.get("port", lan.PORT) == port)]
    if len(keep) != len(nodes):
        _save(keep)
        team.log(f"nodes: removed {host}:{port}")


# ---------- discovery ----------
def _mac(secret, fields):
    text = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(secret, b"aistation-discovery\n" + text, hashlib.sha256).hexdigest()


def _signed(secret, fields):
    return json.dumps(dict(fields, sig=_mac(secret, fields))).encode()


def _check(secret, data):
    """The fields of a signed packet, or None if it's not ours (bad JSON, unsigned, other secret, too old)."""
    try:
        msg = json.loads(data)
        sig = msg.pop("sig")
        if not hmac.compare_digest(_mac(secret, msg), sig):
            return None
        if abs(time.time() - int(msg["ts"])) > lan.WINDOW:
            return None
        return msg
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def serve_discovery(secret, facts, port=DISCOVERY_PORT, bind="0.0.0.0", allow=lan.is_lan):
    """Starts the daemon's answerer in a thread; facts() -> {host, port, ip, mac}. Returns the socket (close to stop)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((bind, port))

    def run():
        while True:
            try:
                data, addr = sock.recvfrom(MAX_PACKET)
            except OSError:
                return                                    # socket closed: stop
            if not allow(addr[0]):
                continue
            msg = _check(secret, data)
            if not msg or msg.get("ais") != "discover":
                continue
            try:
                reply = dict(facts(), ais="here", v=1, nonce=msg.get("nonce", ""), ts=int(time.time()))
                sock.sendto(_signed(secret, reply), addr)
            except OSError:
                pass
    threading.Thread(target=run, daemon=True, name="aistation-discovery").start()
    return sock


def discover(secret, timeout=1.5, port=DISCOVERY_PORT, targets=("255.255.255.255",)):
    """[{host, port, ip, mac, from}] of the nodes that answered (signed with our secret) within `timeout` s."""
    nonce = secrets.token_hex(12)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", 0))
    found = {}
    try:
        packet = _signed(secret, {"ais": "discover", "v": 1, "nonce": nonce, "ts": int(time.time())})
        for t in targets:
            try:
                sock.sendto(packet, (t, port))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            sock.settimeout(left)
            try:
                data, addr = sock.recvfrom(MAX_PACKET)
            except (socket.timeout, OSError):
                break
            if not lan.is_lan(addr[0]):
                continue
            msg = _check(secret, data)
            if msg and msg.get("ais") == "here" and msg.get("nonce") == nonce:
                found[(addr[0], msg.get("port"))] = {"host": msg.get("host", ""), "port": msg.get("port", lan.PORT),
                                                     "ip": msg.get("ip") or addr[0], "mac": msg.get("mac", ""),
                                                     "from": addr[0]}
    finally:
        sock.close()
    return list(found.values())

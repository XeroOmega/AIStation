"""idlewatch: a fake compositor on a socketpair speaks the Wayland wire format back; and how power uses it."""
import pathlib
import socket
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from aistation import idlewatch, power, team  # noqa: E402


def s(text):
    b = text.encode() + b"\0"
    return struct.pack("=I", len(b)) + b + b"\0" * (-len(b) % 4)


def msg(obj, op, payload=b""):
    return struct.pack("=II", obj, ((8 + len(payload)) << 16) | op) + payload


class FakeCompositor:
    """Reads the client's requests and checks each one's object, opcode and arguments."""

    def __init__(self, sock, offer=("wl_compositor", "wl_seat", "ext_idle_notifier_v1"), version=7):
        self.sock, self.offer, self.got, self.buf, self.version = sock, offer, [], b"", version

    def read(self):
        while True:
            if len(self.buf) >= 8:
                obj, word = struct.unpack_from("=II", self.buf)
                if len(self.buf) >= word >> 16:
                    m = (obj, word & 0xFFFF, self.buf[8:word >> 16])
                    self.buf = self.buf[word >> 16:]
                    self.got.append(m)
                    return m
            self.buf += self.sock.recv(4096)

    def handshake(self):
        obj, op, body = self.read()
        assert (obj, op) == (1, 1), (obj, op)                          # wl_display.get_registry
        (reg,) = struct.unpack("=I", body)
        obj, op, body = self.read()
        assert (obj, op) == (1, 0), (obj, op)                          # wl_display.sync
        (cb,) = struct.unpack("=I", body)
        out = b""
        for n, iface in enumerate(self.offer, start=1):
            out += msg(reg, 0, struct.pack("=I", n) + s(iface) + struct.pack("=I", self.version))   # wl_registry.global
        out += msg(cb, 0, struct.pack("=I", 99))                       # wl_callback.done
        self.sock.sendall(out)
        return reg


class Wire(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        saved = team.LOG
        team.LOG = pathlib.Path(d.name) / "actions.log"
        self.addCleanup(setattr, team, "LOG", saved)

    def pair(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        return a, b

    def test_handshake_subscribe_and_events(self):
        client, server = self.pair()
        events = []
        c = idlewatch.Connection("x", 2.5, events.append, connect=lambda _p: client)
        fake = FakeCompositor(server)
        t = threading.Thread(target=c.start)
        t.start()
        reg = fake.handshake()
        seat_bind = fake.read()
        notifier_bind = fake.read()
        sub = fake.read()
        t.join(5)
        # wl_registry.bind(name, interface, version, new_id): seat was global 2, the notifier 3
        self.assertEqual(seat_bind[:2], (reg, 0))
        self.assertEqual(seat_bind[2], struct.pack("=I", 2) + s("wl_seat") + struct.pack("=II", 1, 4))
        self.assertEqual(notifier_bind[2], struct.pack("=I", 3) + s("ext_idle_notifier_v1") + struct.pack("=II", 2, 5))
        # version 2 offered: get_input_idle_notification (opcode 2)(new_id, timeout ms, seat)
        self.assertEqual(sub, (5, 2, struct.pack("=III", 6, 2500, 4)))
        self.assertTrue(c.input_only)
        server.sendall(msg(6, 0) + msg(6, 1) + msg(6, 0)[:5])           # idled, resumed, half a message
        c.pump()
        self.assertEqual(events, ["idled", "resumed"])
        server.sendall(msg(6, 0)[5:])
        c.pump()
        self.assertEqual(events, ["idled", "resumed", "idled"])

    def test_version_1_desktop_gets_the_plain_notification(self):
        client, server = self.pair()
        c = idlewatch.Connection("x", 1, lambda e: None, connect=lambda _p: client)
        fake = FakeCompositor(server, version=1)
        t = threading.Thread(target=c.start)
        t.start()
        fake.handshake()
        fake.read()
        notifier_bind = fake.read()
        sub = fake.read()
        t.join(5)
        self.assertEqual(notifier_bind[2][-8:], struct.pack("=II", 1, 5))
        self.assertEqual(sub, (5, 1, struct.pack("=III", 6, 1000, 4)))
        self.assertFalse(c.input_only)

    def test_desktop_without_idle_notify_says_so(self):
        client, server = self.pair()
        c = idlewatch.Connection("x", 10, lambda e: None, connect=lambda _p: client)
        fake = FakeCompositor(server, offer=("wl_seat",))
        errors = []

        def run():
            try:
                c.start()
            except OSError as e:
                errors.append(str(e))
        t = threading.Thread(target=run)
        t.start()
        fake.handshake()
        t.join(5)
        self.assertEqual(errors, ["this desktop doesn't offer ext_idle_notifier_v1 (no idle info)"])

    def test_wayland_error_is_raised(self):
        client, server = self.pair()
        c = idlewatch.Connection("x", 10, lambda e: None, connect=lambda _p: client)
        c.registry = 2
        server.sendall(msg(1, 0, struct.pack("=II", 3, 1) + s("bad request")))
        with self.assertRaisesRegex(OSError, "Wayland error 1: bad request"):
            c.pump()

    def test_watch_state(self):
        w = idlewatch.IdleWatch(timeout_s=1, clock=lambda: 50.0)
        self.assertIsNone(w.present())                                 # never connected: ask logind instead
        w.error = None
        self.assertFalse(w.present())                                  # connected, not known yet
        w._on("resumed")
        self.assertFalse(w.present())                                  # a fresh notification isn't proof
        w._on("idled")
        self.assertFalse(w.present())
        w._on("resumed")
        self.assertTrue(w.present())                                   # input after an idle: someone is here
        self.assertEqual(w.last_input, 50.0)

    def test_sockets(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("wayland-1", "wayland-1.lock", "wayland-0"):
                (pathlib.Path(d) / n).touch()
            self.assertEqual(idlewatch.sockets({"XDG_RUNTIME_DIR": d}),
                             [f"{d}/wayland-0", f"{d}/wayland-1"])
            self.assertEqual(idlewatch.sockets({"XDG_RUNTIME_DIR": d, "WAYLAND_DISPLAY": "wayland-1"}),
                             [f"{d}/wayland-1", f"{d}/wayland-0"])


class WithLogind(unittest.TestCase):
    LOCAL = {"Name": "ann", "Class": "user", "Type": "wayland", "Remote": "no", "Active": "yes", "State": "active",
             "LockedHint": "no", "IdleHint": "no"}

    def test_compositor_decides_local_sessions(self):
        self.assertEqual(power.in_use([self.LOCAL], None), ["ann (wayland)"])    # no compositor: logind
        self.assertEqual(power.in_use([self.LOCAL], True), ["ann (wayland)"])
        self.assertEqual(power.in_use([self.LOCAL], False), [])                  # COSMIC, locked / away
        ssh = dict(self.LOCAL, Remote="yes", Active="no", Type="tty")
        self.assertEqual(power.in_use([ssh], False), ["ann (remote)"])           # SSH isn't the keyboard


if __name__ == "__main__":
    unittest.main()

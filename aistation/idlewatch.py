"""Is someone at the keyboard? Asks the Wayland compositor (ext-idle-notify-v1), standard library only.

Why: some desktops (COSMIC, measured 2026-12-29) never tell logind they are locked or idle, so logind alone says
"in use" for any logged-in machine and the after-work sleep (M18) could never happen. The compositor knows when
input last happened, on the lock screen too (typing the password counts: that is "came back", M19).

The Wayland wire format (wayland.xml): every message is
    object id (uint32) | (size << 16) | opcode (uint32) | arguments, each padded to 4 bytes
in the machine's byte order. A string is uint32 length (with its NUL) + bytes + NUL + padding; registry.bind's
new_id is "interface string, version uint32, id uint32". Opcodes are each request / event's position in its
interface, counted separately (checked against /usr/share/wayland/wayland.xml and
/usr/share/wayland-protocols/staging/ext-idle-notify/ext-idle-notify-v1.xml).
"""
import glob
import os
import socket
import struct
import threading
import time

from . import team

DISPLAY_ID = 1
# requests
DISPLAY_SYNC, DISPLAY_GET_REGISTRY = 0, 1                 # wl_display
REGISTRY_BIND = 0                                         # wl_registry
NOTIFIER_GET_IDLE_NOTIFICATION = 1                        # ext_idle_notifier_v1 (0 = destroy)
NOTIFIER_GET_INPUT_IDLE_NOTIFICATION = 2                  # since version 2: input only, ignores idle inhibitors
# events
DISPLAY_ERROR, DISPLAY_DELETE_ID = 0, 1                   # wl_display
REGISTRY_GLOBAL = 0                                       # wl_registry (1 = global_remove)
CALLBACK_DONE = 0                                         # wl_callback
IDLED, RESUMED = 0, 1                                     # ext_idle_notification_v1

SEAT, NOTIFIER = "wl_seat", "ext_idle_notifier_v1"


def _string(s):
    b = s.encode() + b"\0"
    return struct.pack("=I", len(b)) + b + b"\0" * (-len(b) % 4)


def message(obj, opcode, payload=b""):
    return struct.pack("=II", obj, ((8 + len(payload)) << 16) | opcode) + payload


def parse_string(data, at):
    """-> (text, next offset)."""
    (n,) = struct.unpack_from("=I", data, at)
    text = data[at + 4: at + 4 + n - 1].decode(errors="replace") if n else ""
    return text, at + 4 + n + (-n % 4)


def sockets(env=None):
    """Where the session's compositor listens: $WAYLAND_DISPLAY, else every wayland-* socket in the runtime dir
    (a user service often lacks WAYLAND_DISPLAY)."""
    env = os.environ if env is None else env
    run = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    named = env.get("WAYLAND_DISPLAY")
    out = []
    if named:
        out.append(named if named.startswith("/") else os.path.join(run, named))
    out += sorted(p for p in glob.glob(os.path.join(run, "wayland-*")) if not p.endswith(".lock"))
    return list(dict.fromkeys(out))


class Connection:
    """One Wayland client connection that asks to be told after `timeout_s` without input, and when input resumes.
    on_event("idled" | "resumed")."""

    def __init__(self, path, timeout_s, on_event, connect=None):
        self.sock = connect(path) if connect else self._connect(path)
        self.timeout_ms = int(timeout_s * 1000)
        self.on_event = on_event
        self.next_id = 2
        self.buf = b""
        self.globals = {}                    # interface -> (name, version)
        self.registry = self.sync_cb = self.notification = None
        self.synced = False
        self.input_only = False

    @staticmethod
    def _connect(path):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(path)
        return s

    def _new(self):
        i, self.next_id = self.next_id, self.next_id + 1
        return i

    def send(self, data):
        self.sock.sendall(data)

    def start(self):
        """registry + a sync (its done = every global has been announced), then subscribe."""
        self.registry = self._new()
        self.send(message(DISPLAY_ID, DISPLAY_GET_REGISTRY, struct.pack("=I", self.registry)))
        self.sync_cb = self._new()
        self.send(message(DISPLAY_ID, DISPLAY_SYNC, struct.pack("=I", self.sync_cb)))
        while not self.synced:
            self.pump()
        missing = [i for i in (SEAT, NOTIFIER) if i not in self.globals]
        if missing:
            raise OSError("this desktop doesn't offer " + " / ".join(missing) + " (no idle info)")
        # Version 2's input-only notification: the plain one never goes idle while any app holds an idle inhibitor
        # (a video playing), so a person coming back would never be seen (ext-idle-notify-v1.xml, interface
        # ext_idle_notification_v1's description).
        self.input_only = self.globals[NOTIFIER][1] >= 2
        seat, notifier = self._bind(SEAT), self._bind(NOTIFIER, 2 if self.input_only else 1)
        self.notification = self._new()
        self.send(message(notifier, NOTIFIER_GET_INPUT_IDLE_NOTIFICATION if self.input_only
                          else NOTIFIER_GET_IDLE_NOTIFICATION,
                          struct.pack("=III", self.notification, self.timeout_ms, seat)))

    def _bind(self, iface, version=1):
        name, _offered = self.globals[iface]
        new = self._new()
        self.send(message(self.registry, REGISTRY_BIND,
                          struct.pack("=I", name) + _string(iface) + struct.pack("=II", version, new)))
        return new

    def pump(self):
        """Reads what has arrived and handles every whole message. Raises OSError when the compositor is gone."""
        data = self.sock.recv(65536)
        if not data:
            raise OSError("the compositor closed the connection")
        self.buf += data
        while len(self.buf) >= 8:
            obj, word = struct.unpack_from("=II", self.buf)
            size, op = word >> 16, word & 0xFFFF
            if size < 8:
                raise OSError("bad Wayland message")
            if len(self.buf) < size:
                break
            body, self.buf = self.buf[8:size], self.buf[size:]
            self._event(obj, op, body)

    def _event(self, obj, op, body):
        if obj == DISPLAY_ID and op == DISPLAY_ERROR:
            _o, code = struct.unpack_from("=II", body)
            text, _ = parse_string(body, 8)
            raise OSError(f"Wayland error {code}: {text}")
        if obj == self.registry and op == REGISTRY_GLOBAL:
            (name,) = struct.unpack_from("=I", body)
            iface, at = parse_string(body, 4)
            (version,) = struct.unpack_from("=I", body, at)
            self.globals.setdefault(iface, (name, version))
        elif obj == self.sync_cb and op == CALLBACK_DONE:
            self.synced = True
        elif self.notification is not None and obj == self.notification and op in (IDLED, RESUMED):
            self.on_event("idled" if op == IDLED else "resumed")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class CardSpell:
    """When the working-mode card opens: someone comes BACK while another machine's work runs here, i.e. input
    after this machine was idle during that work (a machine woken for work starts idle). Someone already at it when
    the work arrives isn't interrupted until they step away and return. Once per busy spell."""

    def __init__(self):
        self.away = self.shown = False

    def step(self, busy, present):
        """busy: other machines' jobs run here; present: IdleWatch.present(). True = open the card now."""
        if not busy:
            self.away = self.shown = False          # the spell is over: the next one starts fresh
            return False
        if present is False:
            self.away = True
            return False
        if present is True and self.away and not self.shown:
            self.shown = True
            return True
        return False


class IdleWatch:
    """Keeps a connection to the session's compositor (reconnects every `retry` s). State:
    - known: False until the first "idled" (a new notification starts out "not idle" whatever the person does);
    - idle: True after `timeout_s` without input, False on the next input;
    - last_input: when input last resumed (monotonic), or None.
    error: why there's no connection (None while connected)."""

    def __init__(self, timeout_s=120, retry=30, clock=time.monotonic, find=sockets, connect=None):
        self.timeout_s, self.retry, self.clock, self.find, self.connect = timeout_s, retry, clock, find, connect
        self.known = self.idle = False
        self.last_input = None
        self.error = "not started"
        self.mode = None
        self.path = None
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def _on(self, ev):
        with self.lock:
            if ev == "idled":
                self.known, self.idle = True, True
            else:
                self.idle, self.last_input = False, self.clock()
                if self.known:
                    team.log("power: someone is at the keyboard (the desktop saw input)")

    def state(self):
        """What the watch knows now, for `--work` (why a working-mode card did or didn't open)."""
        with self.lock:
            ago = None if self.last_input is None else round(self.clock() - self.last_input)
            return {"error": self.error, "mode": self.mode, "socket": self.path, "seen_idle_yet": self.known,
                    "idle": self.idle, "last_input_s_ago": ago, "idle_after_s": self.timeout_s}

    def present(self):
        """True = a person used the keyboard / mouse and hasn't gone idle again; False = idle or not known yet;
        None = no compositor to ask (the caller falls back to logind)."""
        with self.lock:
            if self.error:
                return None
            return self.known and not self.idle

    def run_once(self):
        last = "no Wayland socket found"
        for path in self.find():
            try:
                c = Connection(path, self.timeout_s, self._on, self.connect)
            except OSError as e:
                last = f"{os.path.basename(path)}: {e}"
                continue
            try:
                c.start()
                c.sock.settimeout(None)
                with self.lock:
                    self.error, self.known, self.idle = None, False, False
                    self.path = path                 # the desktop's socket: where the working-mode card opens
                    self.mode = "keyboard + mouse only" if c.input_only else "any activity (older desktop)"
                while not self.stop.is_set():
                    c.pump()
            except OSError as e:
                last = f"{os.path.basename(path)}: {e}"
            finally:
                c.close()
        with self.lock:
            self.error = last

    def run_forever(self):
        while not self.stop.is_set():
            self.run_once()
            self.stop.wait(self.retry)

    def session_env(self):
        """The environment a window needs to open on this desktop (a user service has none of it), or None."""
        with self.lock:
            path = None if self.error else self.path
        if not path:
            return None
        run = os.path.dirname(path)
        env = dict(os.environ, WAYLAND_DISPLAY=os.path.basename(path), XDG_RUNTIME_DIR=run, GDK_BACKEND="wayland")
        if os.path.exists(os.path.join(run, "bus")):
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={run}/bus"
        return env

    def start(self):
        threading.Thread(target=self.run_forever, daemon=True, name="aistation-idle").start()
        return self

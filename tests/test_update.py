"""Updates (M16): archive checks, the hub's GitHub fetch (fake GitHub), installing (temp folders), the LAN API."""
import io
import json
import pathlib
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from aistation import __version__, daemon, lan, roles, team, update  # noqa: E402

_maj, _min, _pat = map(int, __version__.split("."))
NEW = f"{_maj}.{_min + 1}.0"          # always newer than the code running the tests
TAG = f"v{NEW}"
from aistation.node_api import NodeClient  # noqa: E402


def archive(version=NEW, top=f"AIStation-{NEW}", extra=(), files=None, link=None):
    """A GitHub-like release .tar.gz (bytes)."""
    files = dict(files if files is not None else {
        "aistationd.py": "print('new daemon')\n",
        "aistation/__init__.py": f'"""AIStation."""\n__version__ = "{version}"\n',
        "aistation/new_module.py": "X = 1\n",
        "install.sh": "#!/bin/sh\necho hi\n"})
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT,
                      pax_headers={"comment": "github"}) as tf:
        d = tarfile.TarInfo(top)
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        for name, text in list(files.items()) + list(extra):
            data = text.encode()
            ti = tarfile.TarInfo(name if name.startswith(("/", "..", "other")) else f"{top}/{name}")
            ti.size, ti.mode = len(data), 0o755 if name.endswith(".sh") else 0o644
            tf.addfile(ti, io.BytesIO(data))
        if link:
            ti = tarfile.TarInfo(f"{top}/{link}")
            ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tf.addfile(ti)
    return buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        saved = (update.HUB_DIR, update.MINE, update.BACKUPS, team.LOG, roles.CONFIG)
        update.HUB_DIR, update.MINE, update.BACKUPS = self.d / "hub", self.d / "mine", self.d / "backups"
        team.LOG, roles.CONFIG = self.d / "actions.log", self.d / "config.json"
        self.addCleanup(lambda: (setattr(update, "HUB_DIR", saved[0]), setattr(update, "MINE", saved[1]),
                                 setattr(update, "BACKUPS", saved[2]), setattr(team, "LOG", saved[3]),
                                 setattr(roles, "CONFIG", saved[4])))
        self.root = self.d / "install"
        (self.root / "aistation").mkdir(parents=True)
        (self.root / "aistationd.py").write_text("print('old daemon')\n")
        (self.root / "aistation" / "__init__.py").write_text('__version__ = "0.12.3"\n')
        (self.root / "aistation" / "dropped.py").write_text("OLD = 1\n")
        (self.root / "state").mkdir()
        (self.root / "state" / "secret").write_text("keep me")
        (self.root / "notes.txt").write_text("the user's own file")

    def file(self, data, name="a.tar.gz"):
        p = self.d / name
        p.write_bytes(data)
        return p


class Archive(Base):
    def test_good_one(self):
        names = [n for n, _m in update.check_archive(self.file(archive()), TAG)]
        self.assertIn("aistation/new_module.py", names)

    def test_refused(self):
        cases = [(archive(extra=[("../evil.py", "x")]), "unsafe path"),
                 (archive(extra=[("/etc/evil", "x")]), "unsafe path"),
                 (archive(link="aistation/link.py"), "link or special file"),
                 (archive(extra=[("other-top/x.py", "x")]), "exactly one top folder"),
                 (archive(version="0.12.9"), f"says version 0.12.9, its tag says {TAG}"),
                 (archive(files={"README.md": "hi"}), "isn't AIStation"),
                 (b"not a tarball", "unreadable")]
        for data, why in cases:
            with self.subTest(why=why):
                with self.assertRaisesRegex(update.UpdateError, why):
                    update.check_archive(self.file(data), TAG)

    def test_versions(self):
        self.assertTrue(update.newer(NEW, "0.12.3"))
        self.assertTrue(update.newer("v0.12.10", "0.12.9"))           # numbers, not text
        self.assertFalse(update.newer("0.12.3", "0.12.3"))
        self.assertFalse(update.newer("garbage", "0.12.3"))


class FakeGitHub:
    def __init__(self, tags, blob):
        self.tags, self.blob, self.urls = tags, blob, []

    def __call__(self, url, timeout=30):
        self.urls.append(url)
        if url.startswith("https://api.github.com/"):
            if self.tags is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return io.BytesIO(json.dumps([{"name": t} for t in self.tags]).encode())
        return io.BytesIO(self.blob)


class Hub(Base):
    def test_fetch_newest_tag_once(self):
        gh = FakeGitHub(["v0.9.0", TAG, "v0.12.3", "nightly", f"{TAG}-rc1"], archive())
        self.assertEqual(update.hub_fetch("someone/AIStation", gh), f"the hub fetched {TAG}")
        self.assertEqual(gh.urls[1], f"https://codeload.github.com/someone/AIStation/tar.gz/refs/tags/{TAG}")
        o = update.offer()
        self.assertEqual((o["version"], o["name"]), (NEW, f"AIStation-{TAG}.tar.gz"))
        self.assertEqual(update.hub_fetch("someone/AIStation", gh), f"the hub already has {TAG}")
        self.assertEqual(len(gh.urls), 3)                               # asked for tags, didn't download again

    def test_bad_release_is_not_offered(self):
        with self.assertRaisesRegex(update.UpdateError, f"its tag says {TAG}"):
            update.hub_fetch("someone/AIStation", FakeGitHub([TAG], archive(version="0.12.0")))
        self.assertEqual(update.offer(), {})
        self.assertEqual(list(update.HUB_DIR.glob("*.part")), [])

    def test_no_repo_or_no_tag(self):
        with self.assertRaisesRegex(update.UpdateError, "no such public repo"):
            update.hub_fetch("someone/Nope", FakeGitHub(None, b""))
        self.assertEqual(update.hub_fetch("someone/AIStation", FakeGitHub(["main"], b"")),
                         "someone/AIStation has no vX.Y.Z tag yet")
        from unittest import mock
        with mock.patch.object(update, "repo", lambda: None):
            self.assertIn("updates are off", update.hub_fetch(None, FakeGitHub([], b"")))

    def test_repo_setting_and_file(self):
        self.assertIsNone(update.repo(self.root))
        (self.root / "UPDATE_REPO").write_text("someone/AIStation\n")
        self.assertEqual(update.repo(self.root), "someone/AIStation")
        roles.set_setting("update_repo", "bad repo; rm -rf")
        self.assertIsNone(update.repo(self.root))                      # never a strange value in a URL


class Install(Base):
    def offer(self, data=None):
        update.hub_fetch("someone/AIStation", FakeGitHub([TAG], data or archive()))

    def test_installs_keeps_data_backs_up_and_restarts(self):
        self.offer()
        restarted = []
        note = update.node_check(update.LocalHub(), self.root, restart=lambda: restarted.append(1))
        self.assertIn(f"installed {NEW} (was", note)
        self.assertEqual((self.root / "aistationd.py").read_text(), "print('new daemon')\n")
        self.assertTrue((self.root / "aistation" / "new_module.py").is_file())
        self.assertEqual((self.root / "state" / "secret").read_text(), "keep me")       # data untouched
        self.assertEqual((self.root / "notes.txt").read_text(), "the user's own file")
        self.assertTrue((self.root / "aistation" / "dropped.py").is_file())  # not in a previous release: kept
        self.assertTrue((self.root / "install.sh").stat().st_mode & 0o100)    # executable stays executable
        backup = next(update.BACKUPS.glob("update-*"))
        self.assertEqual((backup / "aistationd.py").read_text(), "print('old daemon')\n")
        self.assertEqual(restarted, [1])
        self.assertEqual(update.status()["latest"], NEW)
        self.assertFalse((update.MINE / "new").exists())

    def test_the_result_is_recorded_before_the_restart(self):
        """2026-12-29: the restart came first, killed the daemon, and --update waited for a note never written."""
        self.offer()
        seen = []
        update.node_check(update.LocalHub(), self.root, restart=lambda: seen.append(update.status()))
        self.assertEqual(seen[0]["installed"], NEW)
        self.assertIn(f"installed {NEW}", seen[0]["note"])
        roles.set_setting("auto_update", False)                          # a next round that installs nothing
        update.node_check(update.LocalHub(), self.root, restart=lambda: None)
        self.assertNotIn("installed", update.status())

    def test_a_file_the_previous_release_had_is_removed(self):
        update.MINE.mkdir(parents=True)
        (update.MINE / "manifest.json").write_text(json.dumps(["aistation/dropped.py", "state/secret"]))
        self.offer()
        update.node_check(update.LocalHub(), self.root, restart=lambda: None)
        self.assertFalse((self.root / "aistation" / "dropped.py").exists())
        self.assertTrue((self.root / "state" / "secret").exists())     # KEEP wins over any manifest

    def test_a_release_with_state_files_never_writes_them(self):
        self.offer(archive(extra=[("state/secret", "stolen")]))
        update.node_check(update.LocalHub(), self.root, restart=lambda: None)
        self.assertEqual((self.root / "state" / "secret").read_text(), "keep me")

    def test_broken_code_changes_nothing(self):
        self.offer(archive(extra=[("aistation/broken.py", "def (:\n")]))
        note = update.node_check(update.LocalHub(), self.root, restart=lambda: None)
        self.assertIn("doesn't compile (aistation/broken.py", note)
        self.assertEqual((self.root / "aistationd.py").read_text(), "print('old daemon')\n")

    def test_when_not(self):
        self.offer()
        (self.root / ".git").mkdir()
        self.assertIn("git checkout", update.node_check(update.LocalHub(), self.root, restart=lambda: None))
        (self.root / ".git").rmdir()
        roles.set_setting("auto_update", False)
        self.assertIn("automatic updates are off", update.node_check(update.LocalHub(), self.root))
        roles.set_setting("auto_update", True)
        self.assertIn("busy: 2 job(s); tried again later",
                      update.node_check(update.LocalHub(), self.root, busy=lambda: "2 job(s)"))
        self.assertEqual((self.root / "aistationd.py").read_text(), "print('old daemon')\n")

    def test_up_to_date_and_nothing_offered(self):
        self.assertEqual(update.node_check(update.LocalHub(), self.root), "the hub has no release yet")
        from aistation import __version__ as v
        update.hub_fetch("someone/AIStation", FakeGitHub([f"v{v}"], archive(version=v)))
        self.assertEqual(update.node_check(update.LocalHub(), self.root), f"up to date ({v})")


class Api(Base):
    def test_over_the_lan(self):
        update.hub_fetch("someone/AIStation", FakeGitHub([TAG], archive()))
        secret = b"ab" * 32
        roles.set_setting("roles", ["hub"])
        node = daemon.Node(jobs=False, hub=object())
        srv = daemon.make_server("127.0.0.1", 0, secret, node, allow=lambda ip: True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        c = NodeClient("127.0.0.1", srv.server_address[1], secret=secret)
        o = c.update_info()
        self.assertEqual(o["version"], NEW)
        restarted = []
        self.assertIn(f"installed {NEW}", update.node_check(c, self.root, restart=lambda: restarted.append(1)))
        self.assertEqual(restarted, [1])
        with self.assertRaises(Exception):
            c.update_download(dict(o, name="../../secret"), self.d / "x")


class Installed(unittest.TestCase):
    def test_reads_the_version_on_disk(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            root = pathlib.Path(t)
            self.assertIsNone(update.installed_version(root))
            (root / "aistation").mkdir()
            (root / "aistation" / "__init__.py").write_text('"""x"""\n__version__ = "9.8.7"\n')
            self.assertEqual(update.installed_version(root), "9.8.7")
        self.assertEqual(update.installed_version(), __version__)


class Poke(Base):
    def serve(self, node):
        secret = b"ab" * 32
        srv = daemon.make_server("127.0.0.1", 0, secret, node, allow=lambda ip: True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return NodeClient("127.0.0.1", srv.server_address[1], secret=secret)

    def test_the_hub_pokes_and_the_node_checks_now(self):
        checked = threading.Event()
        node = daemon.Node(jobs=False)
        node.update_check = lambda **kw: checked.set()
        roles.set_setting("hub", "127.0.0.1")              # the poke comes from this machine's hub
        c = self.serve(node)
        peers = [{"name": "pc1", "host": "127.0.0.1"}, {"name": "asleep", "host": "192.168.1.99"}]

        class Asleep:
            def update_poke(self):
                raise OSError("timed out")
        took = update.poke_nodes(peers, lambda n: c if n["name"] == "pc1" else Asleep())
        self.assertEqual(took, ["pc1"])                    # the asleep one is skipped, never woken
        self.assertTrue(checked.wait(5))

    def test_only_its_own_hub_may_poke(self):
        node = daemon.Node(jobs=False)
        node.update_check = lambda **kw: self.fail("checked on a stranger's poke")
        roles.set_setting("hub", "192.168.1.250")
        with self.assertRaisesRegex(daemon.ApiError, "only this machine's hub"):
            node.update_poke({}, "192.168.1.30")
        roles.set_setting("hub", "")
        with self.assertRaisesRegex(daemon.ApiError, "only this machine's hub"):
            node.update_poke({}, "127.0.0.1")              # no hub set: nobody may



class LocalBuilds(Base):                                        # 2027-01-01: the commander's checkout -> the hub
    def take(self, build, version=__version__):
        return update.hub_take_local(self.file(archive(version, top="AIStation-local"), f"b{build}.tar.gz"),
                                     version, build)

    def test_the_hub_takes_newer_builds_only(self):
        with self.assertRaisesRegex(update.UpdateError, "build number of 1 or more"):
            self.take(0)
        o = self.take(1)
        self.assertEqual((o["build"], o["local"], o["tag"]), (1, True, f"v{__version__}+b1"))
        self.assertEqual(update.label(o), f"{__version__} build 1")
        with self.assertRaisesRegex(update.UpdateError, "isn't newer"):
            self.take(1)
        self.assertEqual(self.take(2)["build"], 2)
        self.assertEqual(len(list(update.HUB_DIR.glob("*.tar.gz"))), 1)            # the old build is gone
        with self.assertRaisesRegex(update.UpdateError, "says version"):            # checked like a release
            update.hub_take_local(self.file(archive(NEW), "x.tar.gz"), __version__, 3)

    def test_github_keeps_a_newer_local_build_and_a_newer_release_wins(self):
        self.take(2)
        same = FakeGitHub([f"v{__version__}"], archive(__version__))
        self.assertIn("newer local build", update.hub_fetch("someone/AIStation", same))
        self.assertEqual(update.offer()["build"], 2)
        self.assertEqual(update.hub_fetch("someone/AIStation", FakeGitHub([TAG], archive())), f"the hub fetched {TAG}")
        self.assertEqual(update.build_of(update.offer()), 0)
        self.assertFalse(update.newer_offer({"version": NEW, "build": 0}, NEW, 0))
        self.assertTrue(update.newer_offer({"version": NEW, "build": 1}, NEW, 0))
        self.assertFalse(update.newer_offer({"version": __version__, "build": 9}, NEW, 0))

    def test_a_machine_installs_a_build_of_its_own_version_once(self):
        (self.root / "aistation" / "__init__.py").write_text(f'__version__ = "{__version__}"\n')
        self.take(1)
        note = update.node_check(update.LocalHub(), self.root, restart=lambda: None)
        self.assertIn(f"installed {__version__}", note)
        self.assertEqual(update.installed_build(), 1)
        self.assertIn("up to date", update.node_check(update.LocalHub(), self.root, restart=lambda: None))

    def test_pack_takes_code_not_data(self):
        root = self.d / "checkout"
        for rel in ("aistationd.py", "aistation/__init__.py", "aistation/new.py", "notes.txt", "state/secret",
                    "handoff.md", "extra todo.txt", "aistation/__pycache__/x.pyc"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("x")
        (root / ".git").mkdir()

        class R:
            def __init__(self, out):
                self.returncode, self.stdout, self.stderr = 0, out, ""

        def run(cmd, **kw):
            if "-o" in cmd:                                   # untracked, not ignored
                return R("aistation/new.py\0extra todo.txt\0")
            return R("aistationd.py\0aistation/__init__.py\0notes.txt\0state/secret\0handoff.md\0"
                     "aistation/__pycache__/x.pyc\0")
        names = update.pack_local(self.d / "out.tar.gz", root, run=run)
        self.assertEqual(names, ["aistation/__init__.py", "aistation/new.py", "aistationd.py", "notes.txt"])
        with tarfile.open(self.d / "out.tar.gz") as tf:
            self.assertTrue(all(n.startswith("AIStation-local/") for n in tf.getnames()))
        (root / ".git").rmdir()
        with self.assertRaisesRegex(update.UpdateError, "only a git checkout"):
            update.pack_local(self.d / "o2.tar.gz", root, run=run)

    def test_the_hub_takes_pushes_only_from_allowed_machines(self):
        node = daemon.Node(jobs=False)
        node.hub = object()
        roles.set_setting("local_builds_from", ["192.168.1.20"])
        with self.assertRaisesRegex(daemon.ApiError, "only from the machines"):
            node.update_push({"upload": "up_0000000000000000", "version": __version__, "build": 1}, "192.168.1.30")
        with self.assertRaisesRegex(daemon.ApiError, "no such upload"):
            node.update_push({"upload": "up_0000000000000000", "version": __version__, "build": 1}, "192.168.1.20")


if __name__ == "__main__":
    unittest.main()

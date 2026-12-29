"""Easy SSH setup: is a server up, make a key, the ssh-copy-id command, a key login test; /v1/info says it."""
import os
import pathlib
import shutil
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, terminals  # noqa: E402
from aistation.node_api import NodeClient  # noqa: E402


class SshSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = terminals.SSH_DIR
        terminals.SSH_DIR = pathlib.Path(self.tmp.name) / ".ssh"
        self.addCleanup(setattr, terminals, "SSH_DIR", saved)

    def banner_server(self, text):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        self.addCleanup(s.close)

        def answer():
            try:
                c, _ = s.accept()
                c.sendall(text)
                c.close()
            except OSError:
                pass
        threading.Thread(target=answer, daemon=True).start()
        return s.getsockname()[1]

    def test_server_up_only_for_a_real_ssh_banner(self):
        self.assertTrue(terminals.ssh_server_up("127.0.0.1", self.banner_server(b"SSH-2.0-OpenSSH_9.6\r\n")))
        self.assertFalse(terminals.ssh_server_up("127.0.0.1", self.banner_server(b"HTTP/1.1 200\r\n")))
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        self.assertFalse(terminals.ssh_server_up("127.0.0.1", port))

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen")
    def test_make_key_once(self):
        self.assertIsNone(terminals.public_key())
        pub = terminals.make_key()
        self.assertEqual(pub.name, "id_ed25519.pub")
        self.assertTrue(pub.read_text().startswith("ssh-ed25519 "))
        self.assertEqual(oct(terminals.SSH_DIR.stat().st_mode & 0o777), "0o700")
        self.assertEqual(terminals.make_key(), pub)                        # never replaced

    @unittest.skipUnless(shutil.which("ssh-copy-id") and shutil.which("ssh"), "needs openssh-client")
    def test_copy_command_and_lan_only(self):
        with self.assertRaisesRegex(RuntimeError, "no SSH key"):
            terminals.copy_key_command("192.168.1.30", "sam")
        terminals.SSH_DIR.mkdir()
        (terminals.SSH_DIR / "id_ed25519.pub").write_text("ssh-ed25519 AAAA test\n")
        argv = terminals.copy_key_command("192.168.1.30", "sam")
        self.assertEqual(argv[0], "ssh-copy-id")
        self.assertIn("StrictHostKeyChecking=accept-new", argv)
        self.assertEqual(argv[-1], "sam@192.168.1.30")
        with self.assertRaises(Exception):
            terminals.copy_key_command("8.8.8.8", "sam")                   # LAN only
        with self.assertRaises(ValueError):
            terminals.copy_key_command("192.168.1.30", "bad user;rm")
        self.assertFalse(terminals.ssh_works("127.0.0.1", "nobody-here", port=1))

    def test_allow_ssh_is_one_approved_command(self):
        self.assertEqual(terminals.ALLOW_SSH[0], "pkexec")                # the user approves with their password
        self.assertIn("openssh-server", terminals.ALLOW_SSH[-1])

    def test_info_says_user_and_server(self):
        srv = daemon.make_server("127.0.0.1", 0, b"s" * 64, daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        info = NodeClient("127.0.0.1", srv.server_address[1], b"s" * 64).info()
        from aistation import __version__
        self.assertEqual(info["version"], __version__)
        ssh = info["ssh"]
        self.assertEqual(ssh["user"], terminals.local_user())
        self.assertIsInstance(ssh["server"], bool)


if __name__ == "__main__":
    unittest.main()

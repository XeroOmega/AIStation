import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import terminals  # noqa: E402


class Terminals(unittest.TestCase):
    def test_ssh_to_a_lan_node(self):
        argv = terminals.ssh_command("192.168.1.30", "alex")
        self.assertEqual(argv[0], "ssh")
        self.assertEqual(argv[-2:], ["--", "alex@192.168.1.30"])     # '--': the target can't be read as an option
        self.assertIn("ServerAliveInterval=30", argv)
        self.assertEqual(terminals.ssh_command("192.168.1.30", "alex", 2222)[-4:-2], ["-p", "2222"])

    def test_ssh_refuses_public_hosts(self):
        with self.assertRaisesRegex(RuntimeError, "not a private LAN address"):
            terminals.ssh_command("8.8.8.8", "alex")

    def test_ssh_refuses_odd_user_names_and_ports(self):
        for bad in ("-oProxyCommand=x", "root@evil", "a b", "x;y", "UPPER", ""):
            with self.assertRaises(ValueError, msg=bad):
                terminals.ssh_command("192.168.1.30", bad if bad else " ")
        with self.assertRaises(ValueError):
            terminals.ssh_command("192.168.1.30", "alex", 0)

    def test_default_user_is_ours(self):
        self.assertEqual(terminals.ssh_command("127.0.0.1")[-1], f"{terminals.local_user()}@127.0.0.1")

    def test_shell_and_environment(self):
        sh = terminals.shell_command()
        self.assertTrue(os.path.exists(sh[0]))
        env = dict(e.split("=", 1) for e in terminals.environment())
        self.assertEqual(env["TERM"], "xterm-256color")
        self.assertNotIn("DESKTOP_STARTUP_ID", env)


if __name__ == "__main__":
    unittest.main()

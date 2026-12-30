"""/tmp in RAM: status + the commands for the user (tests by Claude, 2026-12-30; the module is the model's)."""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import ramdisk as rd  # noqa: E402

MEM64 = "MemTotal:       65748124 kB\nMemFree:         1000 kB\n"
MEM6 = "MemTotal:        6000000 kB\n"
MOUNTS_RAM = ("sysfs /sys sysfs rw 0 0\ntmpfs /tmp tmpfs rw,nosuid,nodev,noatime,size=8388608k,inode64 0 0\n"
              "tmpfs /tmp/x tmpfs rw,size=1g 0 0\n")
MOUNTS_DISK = "/dev/nvme0n1p2 / ext4 rw,relatime 0 0\ntmpfs /run tmpfs rw,size=6m 0 0\n"
FSTAB_OWNER = ("# /etc/fstab\nUUID=abc / ext4 defaults 0 1\n"
               "tmpfs /tmp tmpfs defaults,noatime,nosuid,nodev,mode=1777,size=8G 0 0\n")
FSTAB_PLAIN = "# comment /tmp\n\nUUID=abc / ext4 defaults 0 1\n#tmpfs /tmp tmpfs defaults 0 0\n"


class Reading(unittest.TestCase):
    def test_ram(self):
        self.assertEqual((rd.ram_gib(MEM64), rd.ram_gib(MEM6), rd.ram_gib("nothing")), (62.7, 5.7, 0.0))

    def test_tmp_mount(self):
        self.assertEqual(rd.tmp_mount(MOUNTS_RAM), {"type": "tmpfs", "size_gib": 8.0})
        self.assertIsNone(rd.tmp_mount(MOUNTS_DISK))                       # /run and /tmp/x are not /tmp
        self.assertEqual(rd.tmp_mount("tmpfs /tmp tmpfs rw,size=512m 0 0")["size_gib"], 0.5)
        self.assertEqual(rd.tmp_mount("tmpfs /tmp tmpfs rw,size=8g 0 0")["size_gib"], 8.0)
        self.assertEqual(rd.tmp_mount("/dev/sda1 /tmp ext4 rw 0 0"), {"type": "ext4", "size_gib": None})

    def test_fstab(self):
        self.assertEqual(rd.fstab_tmp(FSTAB_OWNER),
                         "tmpfs /tmp tmpfs defaults,noatime,nosuid,nodev,mode=1777,size=8G 0 0")
        self.assertIsNone(rd.fstab_tmp(FSTAB_PLAIN))                       # comments don't count

    def test_suggest(self):
        self.assertEqual([rd.suggest_gib(r) for r in (62.7, 16.0, 8.0, 7.9, 256.0)], [7, 2, 2, None, 16])


class Status(unittest.TestCase):
    def test_in_ram(self):
        s = rd.status(MOUNTS_RAM, MEM64, FSTAB_OWNER)
        self.assertEqual((s["in_ram"], s["size_gib"], s["ram_gib"]), (True, 8.0, 62.7))
        self.assertEqual(s["fstab_line"], "tmpfs /tmp tmpfs defaults,noatime,nosuid,nodev,mode=1777,size=8G 0 0")
        self.assertEqual(s["say"], "/tmp is in RAM (8.0 GiB of 62.7 GiB): work files there never touch the SSD")

    def test_on_disk(self):
        s = rd.status(MOUNTS_DISK, MEM64, FSTAB_PLAIN)
        self.assertEqual((s["in_ram"], s["fstab_line"]), (False, None))
        self.assertEqual(s["say"], "/tmp is on the disk: work files there are written to the SSD")

    def test_size_unknown(self):
        s = rd.status("tmpfs /tmp tmpfs rw 0 0", MEM64, "")
        self.assertIn("(? GiB of 62.7 GiB)", s["say"])


class Plan(unittest.TestCase):
    def test_the_owners_setup_on_a_new_machine(self):
        p = rd.plan(62.7, FSTAB_PLAIN, size_gib=8)
        line = "tmpfs /tmp tmpfs defaults,noatime,nosuid,nodev,mode=1777,size=8G 0 0"
        self.assertEqual((p["ok"], p["size_gib"], p["line"]), (True, 8, line))
        self.assertEqual(p["commands"], ["sudo cp /etc/fstab /etc/fstab.aistation-backup",
                                         f"echo '{line}' | sudo tee -a /etc/fstab", "sudo systemctl daemon-reload"])
        self.assertEqual(p["undo"], ["sudo cp /etc/fstab.aistation-backup /etc/fstab", "sudo systemctl daemon-reload"])
        self.assertIn("Restart the computer", p["after"])
        self.assertIn("gone at every restart", p["after"])
        self.assertEqual(p["say"], "/tmp gets up to 8 GiB of RAM; it only uses RAM as files fill it")

    def test_suggested_size(self):
        self.assertEqual(rd.plan(16.0, "")["size_gib"], 2)
        self.assertEqual(rd.plan(62.7, "")["line"].split("size=")[1], "7G 0 0")

    def test_refusals(self):
        r = rd.plan(5.7, "")
        self.assertEqual(r, {"ok": False, "reason": "this machine has 5.7 GiB of RAM: too little to give /tmp its "
                                                    "own share"})
        r = rd.plan(62.7, FSTAB_OWNER)
        self.assertIs(r["ok"], False)
        self.assertIn("already has a /tmp line", r["reason"])
        self.assertIn("size=8G", r["reason"])
        for bad in (0, 32, "8", 2.5):
            r = rd.plan(62.7, "", size_gib=bad)
            self.assertIs(r["ok"], False, bad)
        self.assertIn("31", rd.plan(62.7, "", size_gib=40)["reason"])           # says the most it may be
        self.assertIn("40", rd.plan(62.7, "", size_gib=40)["reason"])           # and the value it got

    def test_never_runs_anything(self):                 # the code itself, not its words (a docstring may say "empty")
        tree = ast.parse(open(rd.__file__, encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
                self.assertFalse({"subprocess", "pty", "shutil"} & {n.split(".")[0] for n in names}, names)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                self.assertFalse(node.attr in ("system", "popen", "spawnv", "spawnl", "fork")
                                 or node.attr.startswith("exec"), node.attr)


class Scratch(unittest.TestCase):
    def test_scratch(self):
        self.assertEqual(rd.scratch("AIStation", True), "/tmp/aistation-work/AIStation")
        self.assertIsNone(rd.scratch("AIStation", False))
        for bad in ("..", ".", "a/b", "", "x" * 65, None):
            self.assertIsNone(rd.scratch(bad, True), bad)


if __name__ == "__main__":
    unittest.main()

import os, sys, tempfile, unittest, stat
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from aistation.claude_session import PREFIX, allowed, temp_dir, remove, sweep, end_events, on_event

class TestClaudeSession(unittest.TestCase):
    def test_allowed_cases(self):
        owner = "alice"
        owner_account = "alice"
        # not active profile
        res = allowed(owner, "alice", owner_account, "bob")
        self.assertTrue(res["ok"])
        self.assertFalse(res["allowed"])
        self.assertIsNone(res["mode"])
        self.assertIn("only alice can use it", res["say"])
        # own account
        res = allowed(owner, owner_account, owner_account, owner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["allowed"])
        self.assertEqual(res["mode"], "own")
        # temporary account
        res = allowed(owner, "charlie", owner_account, owner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["allowed"])
        self.assertEqual(res["mode"], "temporary")
        # non-string argument
        res = allowed(owner, owner_account, owner_account, 123)
        self.assertFalse(res["ok"])
        self.assertIn("active_profile must be a string", res["reason"])
        # None active profile
        res = allowed(owner, owner_account, owner_account, None)
        self.assertTrue(res["ok"])
        self.assertFalse(res["allowed"])
        self.assertIsNone(res["mode"])
        self.assertIn("only alice can use it", res["say"])
        self.assertIn("(the active profile is none)", res["say"])

    def test_temp_dir(self):
        with tempfile.TemporaryDirectory() as run_base:
            session_id = "abcd1234"
            res = temp_dir(run_base, session_id)
            self.assertTrue(res["ok"])
            path = res["path"]
            self.assertTrue(os.path.isdir(path))
            st = os.stat(path)
            self.assertEqual(st.st_mode & 0o777, 0o700)
            self.assertEqual(res["env"]["CLAUDE_CONFIG_DIR"], path)
            # attempt to create again
            res2 = temp_dir(run_base, session_id)
            self.assertFalse(res2["ok"])
            self.assertIn("already exists", res2["reason"])
            # bad session id
            res3 = temp_dir(run_base, "BAD-ID!")
            self.assertFalse(res3["ok"])
            self.assertIn("session_id must be", res3["reason"])
            # missing run_base
            res4 = temp_dir("/nonexistent", "abcd1234")
            self.assertFalse(res4["ok"])
            self.assertIn("is not an existing directory", res4["reason"])

    def test_remove_folder(self):
        with tempfile.TemporaryDirectory() as run_base:
            session_id = "temp1234"
            res = temp_dir(run_base, session_id)
            path = res["path"]
            # create a file inside
            with open(os.path.join(path, "file.txt"), "w") as f:
                f.write("data")
            # remove
            rem = remove(run_base, session_id)
            self.assertTrue(rem["ok"])
            self.assertTrue(rem["removed"])
            self.assertFalse(os.path.exists(path))
            # missing
            rem2 = remove(run_base, "doesnotexist")
            self.assertTrue(rem2["ok"])
            self.assertFalse(rem2["removed"])
            # symlink case
            target = os.path.join(run_base, PREFIX + "target")
            os.makedirs(target)
            with open(os.path.join(target, "f"), "w"):
                pass
            link = os.path.join(run_base, PREFIX + "symlink")
            os.symlink(target, link)
            reslink = remove(run_base, "symlink")
            self.assertFalse(reslink["ok"])
            self.assertIn("is a symlink", reslink["reason"])
            self.assertTrue(os.path.exists(target))
            self.assertTrue(os.path.exists(os.path.join(target, "f")))
            # attempt to delete with a dangerous session_id
            inner = os.path.join(run_base, "run")             # the victim sits next to it, inside the temp folder
            os.makedirs(inner)
            victim = os.path.join(run_base, "victim")
            os.makedirs(victim)
            with open(os.path.join(victim, "data"), "w"):
                pass
            resbad = remove(inner, "../victim")
            self.assertFalse(resbad["ok"])
            self.assertTrue(os.path.exists(victim))
            self.assertTrue(os.path.exists(os.path.join(victim, "data")))

    def test_sweep(self):
        with tempfile.TemporaryDirectory() as run_base:
            # create two temp dirs
            for sid in ("a1b2c3d4", "e5f6g7h8"):
                td = temp_dir(run_base, sid)
                with open(os.path.join(td["path"], "x"), "w"):
                    pass
            # unrelated dir
            os.makedirs(os.path.join(run_base, "other"))
            # symlink leftover
            target = os.path.join(run_base, "target")
            os.makedirs(target)
            symlink = os.path.join(run_base, PREFIX + "symlink")
            os.symlink(target, symlink)
            sweep_res = sweep(run_base)
            self.assertTrue(sweep_res["ok"])
            removed = sweep_res["removed"]
            self.assertIn(PREFIX + "a1b2c3d4", removed)
            self.assertIn(PREFIX + "e5f6g7h8", removed)
            self.assertIn(PREFIX + "symlink", removed)
            self.assertFalse(os.path.exists(os.path.join(run_base, PREFIX + "a1b2c3d4")))
            self.assertFalse(os.path.exists(os.path.join(run_base, PREFIX + "e5f6g7h8")))
            self.assertFalse(os.path.exists(symlink))
            self.assertTrue(os.path.exists(target))
            self.assertTrue(os.path.exists(os.path.join(run_base, "other")))

    def test_on_event(self):
        with tempfile.TemporaryDirectory() as run_base:
            sid = "session1"
            for ev in end_events()[:-1]:  # all but start
                temp_dir(run_base, sid)
                rem = on_event(run_base, sid, ev)
                self.assertTrue(rem["ok"])
                self.assertTrue(rem["removed"])
                self.assertFalse(os.path.exists(os.path.join(run_base, PREFIX + sid)))
            # recreate for start test
            temp_dir(run_base, sid)
            sweep_res = on_event(run_base, sid, "start")
            self.assertTrue(sweep_res["ok"])
            self.assertIn(PREFIX + sid, sweep_res["removed"])
            self.assertFalse(os.path.exists(os.path.join(run_base, PREFIX + sid)))
            # unknown event
            unknown = on_event(run_base, sid, "unknown")
            self.assertFalse(unknown["ok"])
            self.assertIn("unknown event", unknown["reason"])

if __name__ == "__main__":
    unittest.main()

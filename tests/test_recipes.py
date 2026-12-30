import os, sys, tempfile, unittest, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import recipes

class TestRecipes(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.folder = self.tmpdir.name

    def tearDown(self):
        self.tmpdir.cleanup()

    def _valid_recipe(self, name="test-recipe", about="About the recipe", steps=None, today="2026-12-29"):
        if steps is None:
            steps = [{"say": f"Say {i}", "command": f"cmd {i}"} for i in range(2)]
        return name, about, steps, today

    def test_roundtrip_and_crud(self):
        name, about, steps, today = self._valid_recipe()
        r = recipes.save(self.folder, name, about, steps, today)
        self.assertTrue(r["ok"])
        load = recipes.load(self.folder, name)
        self.assertTrue(load["ok"])
        self.assertEqual(load["recipe"], {"name": name, "about": about, "steps": steps, "made": today})
        self.assertEqual(recipes.names(self.folder), [name])
        delres = recipes.delete(self.folder, name)
        self.assertTrue(delres["ok"])
        self.assertEqual(recipes.names(self.folder), [])

    def _expect_fail(self, func, *args, reason_contains, **kwargs):
        res = func(*args, **kwargs)
        self.assertFalse(res["ok"])
        self.assertIn(reason_contains, res["reason"])

    def test_invalid_name(self):
        name, about, steps, today = self._valid_recipe(name="InvalidName")
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="recipe name")

    def test_long_about(self):
        name, about, steps, today = self._valid_recipe(about="x"*201)
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="about")

    def test_no_steps(self):
        name, about, steps, today = self._valid_recipe(steps=[])
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="steps")

    def test_many_steps(self):
        name, about, steps, today = self._valid_recipe(steps=[{"say":"a","command":"b"}]*51)
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="steps")

    def test_extra_key(self):
        name, about, steps, today = self._valid_recipe()
        steps[0]["extra"] = "value"
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="must contain exactly")

    def test_empty_say(self):
        name, about, steps, today = self._valid_recipe()
        steps[0]["say"] = ""
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="step 1 say")

    def test_newline_in_command(self):
        name, about, steps, today = self._valid_recipe()
        steps[0]["command"] = "echo line1\nline2"
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="step 1 command")

    def test_secret_patterns(self):
        patterns = [
            "password=secret",
            "TOKEN:12345",
            "api_key=abc",
            "mysql -pmysecret",
            "sudo -S ls",
        ]
        for pat in patterns:
            name, about, steps, today = self._valid_recipe()
            steps[0]["command"] = pat
            self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="step 1 command")

    def test_plain_sudo_allowed(self):
        name, about, steps, today = self._valid_recipe()
        steps[0]["command"] = "sudo ls"
        r = recipes.save(self.folder, name, about, steps, today)
        self.assertTrue(r["ok"])

    def test_overwrite_refused_by_default(self):
        name, about, steps, today = self._valid_recipe()
        recipes.save(self.folder, name, about, steps, today)
        self._expect_fail(recipes.save, self.folder, name, about, steps, today, reason_contains="already exists")

    def test_overwrite_allowed(self):
        name, about, steps, today = self._valid_recipe()
        recipes.save(self.folder, name, about, steps, today)
        new_steps = [{"say":"new","command":"newcmd"}]
        r = recipes.save(self.folder, name, about, new_steps, today, overwrite=True)
        self.assertTrue(r["ok"])
        load = recipes.load(self.folder, name)
        self.assertTrue(load["ok"])
        self.assertEqual(load["recipe"]["steps"], new_steps)

    def test_handedited_secret(self):
        name, about, steps, today = self._valid_recipe()
        recipes.save(self.folder, name, about, steps, today)
        path = os.path.join(self.folder, f"{name}.json")
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        data["steps"][0]["command"] = "secret=bad"
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(data, fp)
        load = recipes.load(self.folder, name)
        self.assertFalse(load["ok"])
        self.assertIn("step 1 command", load["reason"])

    def test_no_tmp_left(self):
        name, about, steps, today = self._valid_recipe()
        recipes.save(self.folder, name, about, steps, today)
        tmp_files = [f for f in os.listdir(self.folder) if f.endswith(".tmp")]
        self.assertEqual(tmp_files, [])

    def test_names_ignores_tmp(self):
        name, about, steps, today = self._valid_recipe()
        recipes.save(self.folder, name, about, steps, today)
        # create stray .tmp
        tmp_path = os.path.join(self.folder, "stray.tmp")
        with open(tmp_path, "w") as fp:
            fp.write("foo")
        self.assertEqual(recipes.names(self.folder), [name])

    def test_replay_plan(self):
        name, about, steps, today = self._valid_recipe()
        r = recipes.replay_plan({"steps": steps})
        expected = [
            "Step 1 of 2: Say 0\n  runs: cmd 0",
            "Step 2 of 2: Say 1\n  runs: cmd 1",
        ]
        self.assertEqual(r, expected)

if __name__ == "__main__":
    unittest.main()

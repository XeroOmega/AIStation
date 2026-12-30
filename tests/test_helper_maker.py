import os, sys, tempfile, unittest
import json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import helper_maker

class TestHelperMaker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = os.path.join(self.tmp.name, "ws")       # "outside the workspace" stays inside the temp folder
        os.mkdir(self.work)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_gpu_and_cpu(self):
        template = "Agent: {{agent}}\nModel: {{model}}\nSlot: {{slot_word}}\n"
        for role, expected_num_gpu in [("gpu", None), ("cpu", 0)]:
            p = helper_maker.plan("alpha", "base", 4096, role, template, self.work)
            self.assertTrue(p["ok"])
            ollama = p["ollama"]
            self.assertEqual(ollama["name"], "helper-alpha")
            self.assertEqual(ollama["from"], "base")
            self.assertEqual(ollama["parameters"]["num_ctx"], 4096)
            if expected_num_gpu is None:
                self.assertNotIn("num_gpu", ollama["parameters"])
            else:
                self.assertEqual(ollama["parameters"]["num_gpu"], 0)

            op = p["opencode_entry"]["entry"]["limit"]
            self.assertEqual(op["context"], 4096)
            self.assertEqual(op["output"], min(4096 // 4, 16384))

            rel, content = next(iter(p["files"].items()))
            self.assertEqual(rel, ".opencode/agents/alpha.md")
            self.assertIn("Agent: alpha", content)
            self.assertIn("Model: ollama/helper-alpha", content)
            self.assertIn(f"Slot: {'GPU' if role=='gpu' else 'system RAM'}", content)

        # leftover placeholder
        bad_template = "Text {{foo}}"
        p = helper_maker.plan("beta", "base", 4096, "gpu", bad_template, self.work)
        self.assertFalse(p["ok"])
        self.assertIn("unrecognized placeholder", p["reason"])

    def test_plan_invalid_inputs(self):
        cases = [
            ("Alpha", "base", 4096, "gpu", "t", self.work, "name"),
            ("alpha", "", 4096, "gpu", "t", self.work, "base"),
            ("alpha", "base", 1000, "gpu", "t", self.work, "ctx"),
            ("alpha", "base", 4096, "gpu2", "t", self.work, "role"),
            ("alpha", "base", 4096, "gpu", 123, self.work, "template"),
            ("alpha", "base", 4096, "gpu", "t", "/does/not/exist", "workspace"),
        ]
        for name, base, ctx, role, template, ws, key in cases:
            p = helper_maker.plan(name, base, ctx, role, template, ws)
            self.assertFalse(p["ok"])
            self.assertIn(key, p["reason"])

    def test_apply_and_undo(self):
        template = "Agent: {{agent}}\n"
        p = helper_maker.plan("gamma", "base", 4096, "gpu", template, self.work)
        self.assertTrue(p["ok"])
        res = helper_maker.apply(self.work, p)
        self.assertTrue(res["ok"])
        # Check files and dirs
        agent_file = os.path.join(self.work, ".opencode/agents/gamma.md")
        self.assertTrue(os.path.isfile(agent_file))
        records_dir = os.path.join(self.work, ".ai/records/gamma")
        self.assertTrue(os.path.isdir(records_dir))
        # Manifest
        manifest_file = os.path.join(self.work, res["manifest"])
        self.assertTrue(os.path.isfile(manifest_file))
        # Undo
        undo_res = helper_maker.undo(self.work, "gamma")
        self.assertTrue(undo_res["ok"])
        self.assertFalse(os.path.exists(agent_file))
        self.assertFalse(os.path.exists(records_dir))
        self.assertFalse(os.path.exists(manifest_file))
        self.assertIn(".opencode/agents/gamma.md", undo_res["removed"])
        self.assertIn(".ai/records/gamma", undo_res["removed"])

    def test_undo_keeps_non_empty_records(self):
        template = "Agent: {{agent}}\n"
        p = helper_maker.plan("delta", "base", 4096, "gpu", template, self.work)
        helper_maker.apply(self.work, p)
        # Create a file inside records
        rec_file = os.path.join(self.work, ".ai/records/delta", "rec.txt")
        os.makedirs(os.path.dirname(rec_file), exist_ok=True)
        with open(rec_file, "w") as f:
            f.write("data")
        undo_res = helper_maker.undo(self.work, "delta")
        self.assertTrue(undo_res["ok"])
        # records dir still exists
        records_dir = os.path.join(self.work, ".ai/records/delta")
        self.assertTrue(os.path.isdir(records_dir))
        self.assertIn(".ai/records/delta", undo_res["kept"])
        self.assertIn(".opencode/agents/delta.md", undo_res["removed"])
        self.assertFalse(os.path.exists(os.path.join(self.work, ".ai/helper-maker/delta.json")))

    def test_apply_fails_if_file_exists(self):
        template = "Agent: {{agent}}\n"
        p = helper_maker.plan("epsilon", "base", 4096, "gpu", template, self.work)
        # Pre-create the agent file
        os.makedirs(os.path.join(self.work, ".opencode/agents"), exist_ok=True)
        with open(os.path.join(self.work, ".opencode/agents/epsilon.md"), "w") as f:
            f.write("existing")
        res = helper_maker.apply(self.work, p)
        self.assertFalse(res["ok"])
        self.assertIn("already exists", res["reason"])

    def test_undo_fails_with_outside_path(self):
        template = "Agent: {{agent}}\n"
        p = helper_maker.plan("zeta", "base", 4096, "gpu", template, self.work)
        helper_maker.apply(self.work, p)
        # Edit manifest to point outside
        manifest_file = os.path.join(self.work, ".ai/helper-maker/zeta.json")
        with open(manifest_file, "r") as f:
            data = json.load(f)
        data["files"].append("../outside.txt")
        with open(manifest_file, "w") as f:
            json.dump(data, f)
        # Create the outside file
        outside_path = os.path.join(os.path.dirname(self.work), "outside.txt")
        with open(outside_path, "w") as f:
            f.write("oops")
        undo_res = helper_maker.undo(self.work, "zeta")
        self.assertFalse(undo_res["ok"])
        self.assertIn("outside", undo_res["reason"])
        self.assertTrue(os.path.exists(outside_path))

if __name__ == "__main__":
    unittest.main()

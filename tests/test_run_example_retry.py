"""The example runner starts again when a controller reports a start that cannot work."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "control"))

import run_example  # noqa: E402


class RetryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run_dir = Path(folder.name)
        (self.run_dir / "machine.bsg").write_text("prepared")

    def run_with(self, outcomes, attempts=3, **options):
        example = run_example.PreparedExample("demo", self.run_dir / "machine.bsg", Path("c.py"), self.run_dir, {}, "X_", attempts)
        calls = []

        def fake(_example, **kwargs):
            code, failed = outcomes[len(calls)]
            calls.append(kwargs)
            (self.run_dir / "steps.jsonl").write_text(f"run {len(calls)}")
            if failed:
                (self.run_dir / "failed_start.json").write_text(json.dumps({"reason": "test"}))
            return code

        with mock.patch.object(run_example, "execute_prepared", fake), mock.patch("builtins.print"):
            return run_example.execute_with_retries(example, **options), calls

    def test_failed_start_is_repeated_and_its_files_are_kept(self):
        code, calls = self.run_with([(1, True), (0, False)], edit_before_start=True)
        self.assertEqual((code, len(calls)), (0, 2))
        self.assertEqual([c["edit_before_start"] for c in calls], [True, False])
        self.assertEqual((self.run_dir / "failed_start_1" / "steps.jsonl").read_text(), "run 1")
        self.assertEqual((self.run_dir / "steps.jsonl").read_text(), "run 2")
        self.assertTrue((self.run_dir / "machine.bsg").exists())
        self.assertFalse((self.run_dir / "failed_start.json").exists())

    def test_other_failures_are_not_repeated(self):
        code, calls = self.run_with([(1, False)])
        self.assertEqual((code, len(calls)), (1, 1))

    def test_attempts_are_limited(self):
        code, calls = self.run_with([(1, True)] * 3)
        self.assertEqual((code, len(calls)), (1, 3))
        code, calls = self.run_with([(1, True)], attempts=1)
        self.assertEqual((code, len(calls)), (1, 1))


class FreshSceneTests(unittest.TestCase):
    def arguments(self, name):
        with tempfile.TemporaryDirectory() as folder:
            example = run_example.PreparedExample(name, Path(folder) / "m.bsg", Path("c.py"), Path(folder), {}, "X_")
            with mock.patch("besiege_cli.run.cmd_run", side_effect=lambda args: args):
                return run_example.execute_prepared(example, native_view=False)

    def test_examples_that_need_it_unload_the_scene(self):
        self.assertTrue(self.arguments("transforming_car_aerobatics").reload_sandbox)
        self.assertFalse(self.arguments("rocket_orbit_return").reload_sandbox)


if __name__ == "__main__":
    unittest.main()

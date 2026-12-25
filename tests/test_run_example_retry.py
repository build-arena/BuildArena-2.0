"""A start that cannot fly is reported by the controller and started again by the example runner."""

import ast
import json
import sys
import tempfile
import types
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

    def test_every_start_of_the_large_machine_unloads_the_scene(self):
        self.assertTrue(self.arguments("starship_flight16").reload_sandbox)
        self.assertFalse(self.arguments("rocket_orbit_return").reload_sandbox)


class FailedStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (REPO / "control/examples/starship_flight16/controller.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "failed_start")
        scope = {}
        exec(ast.unparse(node), scope)  # noqa: S102 - the function alone, without the SDK imports of the controller
        cls.check = staticmethod(scope["failed_start"])

    def state(self, ph, t0=5.0, **log):
        return types.SimpleNamespace(ph=ph, t0=t0, log=log)

    def test_recorded_starts(self):
        self.assertIsNone(self.check(0.1, self.state("hold", T={"z": [-0.7, -0.7, -0.7, -0.7]})))
        self.assertIsNone(self.check(0.4, self.state("hold", T={"z": [0.36, 0.43, 0.35, 0.35]})))
        self.assertIsNone(self.check(9.0, self.state("ascent", h=50.0)))
        self.assertIn("ropes", self.check(0.4, self.state("hold", T={"z": [-5.2, -5.9, -4.7, -5.1]})))
        self.assertIn("engines", self.check(9.5, self.state("ascent", h=0.0)))
        self.assertIn("leans", self.check(12.0, self.state("scrub")))


if __name__ == "__main__":
    unittest.main()

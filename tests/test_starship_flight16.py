"""Checks of the Starship Flight 16 example that need neither the game nor a rebuild of the machine."""

import ast
import json
import random
import runpy
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "control" / "examples" / "starship_flight16"
sys.path.insert(0, str(REPO / "control"))

import run_example  # noqa: E402


class ExampleTests(unittest.TestCase):
    """The example is registered and has the same files as the other examples."""

    def test_same_layout_as_the_other_examples(self):
        for name in ("README.md", "machine.json", "controller.py", "mission.py", "run.py"):
            self.assertTrue((EXAMPLE / name).is_file(), name)
        self.assertEqual([p.name for p in EXAMPLE.glob("*.json")], ["machine.json"])

    def test_registered_with_its_mission_settings(self):
        self.assertEqual(run_example.EXAMPLES["starship_flight16"][0], "LONE ORB")
        self.assertIn("starship_flight16", run_example.FRESH_SCENE)
        settings = runpy.run_path(str(EXAMPLE / "mission.py"))
        self.assertEqual((settings["SPAWN_Y"], settings["START_ATTEMPTS"]), (0.348, 3))

    def test_history_uses_only_build_tools(self):
        operations = json.loads((EXAMPLE / "machine.json").read_text(encoding="utf-8"))
        self.assertEqual({item["op"] for item in operations}, {
            "start", "attach_block_to", "connect_blocks", "rescale_block", "shift_block", "twist_block", "remove_block", "place_camera"})


class FailedStartTests(unittest.TestCase):
    """The controller recognises a start that cannot fly, so that the runner can start again."""

    @classmethod
    def setUpClass(cls):
        source = (EXAMPLE / "controller.py").read_text(encoding="utf-8")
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


class PayloadLiftTests(unittest.TestCase):
    """The payload lift must survive long control steps.

    The two links of the lifting arm are almost straight at both ends of the travel. When a slow computer made a control step
    long, the height profile ran past its goal, the inverse kinematics had no solution there and the controller stopped in the
    middle of the deployment.
    """

    @classmethod
    def setUpClass(cls):
        before = set(sys.modules)
        sys.path.insert(0, str(EXAMPLE))
        try:
            import dispenser
        finally:
            sys.path.remove(str(EXAMPLE))
        cls.module = dispenser
        for name in set(sys.modules) - before:
            if getattr(sys.modules[name], "__file__", None) and str(EXAMPLE) in str(sys.modules[name].__file__):
                del sys.modules[name]

    def lift(self):
        class Rig:
            g = {}
            P = {}

        lift = self.module.Dispenser(Rig())
        lift.turn = lambda *args: None
        lift.q = [0.0, 0.0, 0.0]
        lift.tilt = 0.0
        return lift

    def test_every_layer_is_reached_with_long_steps(self):
        for longest in (0.05, 0.12, 0.2, 0.5):
            for seed in range(10):
                steps = random.Random(seed)
                lift = self.lift()
                t = 0.0
                for layer in range(8):
                    goal = layer * self.module.PITCH + 0.10
                    start = t
                    while t - start < 12.0:
                        t += steps.uniform(0.02, longest)
                        lift.lift(None, goal, t)
                        self.assertLessEqual(lift.h, goal + 1e-9)
                    self.assertAlmostEqual(lift.h, goal)
                    self.assertEqual(lift.v, 0.0)


if __name__ == "__main__":
    unittest.main()

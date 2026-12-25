"""The payload lift of the Starship example must survive long control steps.

The two links of the lifting arm are almost straight at both ends of the travel. When a slow computer made a control step long, the
height profile ran past its goal, the inverse kinematics had no solution there and the controller stopped in the middle of the
deployment.
"""

import random
import sys
import unittest
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[1] / "control" / "examples" / "starship_flight16"


class PayloadLiftTests(unittest.TestCase):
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

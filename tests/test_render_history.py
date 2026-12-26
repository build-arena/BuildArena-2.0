"""The build film replays every recorded operation, including scaling and cameras."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from buildarena.build import Machine
from buildarena.rendering.history import prepare
from buildarena.rendering.timelapse import glide, jump_frames, shown_steps, split_shots

CONFIG = {"fps": 30, "step_frames": 1, "intro_frames": 1, "hero_frames": 1, "tail_frames": 1}


class RenderHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def recorded(self, build):
        """Operations as they are read back from a saved history file."""
        with contextlib.redirect_stdout(io.StringIO()):
            machine = Machine(name="film", save_dir=str(self.folder / "source"), write_full_history=False)
            machine.start()
            build(machine)
        return json.loads(json.dumps(machine.operation_history))

    @staticmethod
    def free_face(machine):
        return next(key for key, face in machine.blocks["1"].faces.items() if face.sticky)

    def test_rescale_gives_a_new_geometry_state(self):
        def build(machine):
            machine.attach_block_to("1", self.free_face(machine), "Ballast")
            machine.rescale_block("2", [1, 1, 2])

        timeline = prepare(self.recorded(build), self.folder, CONFIG)
        self.assertEqual([step["op"] for step in timeline["steps"]], ["start", "attach_block_to", "rescale_block"])
        attached, rescaled = (set(step["active"]) for step in timeline["steps"][1:])
        self.assertEqual(len(attached - rescaled), 1)
        self.assertEqual(len(rescaled - attached), 1)

    def test_camera_operations_are_steps_without_geometry(self):
        def build(machine):
            machine.place_camera(name="chase", block_id="1", face=self.free_face(machine), look=[0, 1, 0])
            machine.remove_camera("chase")

        timeline = prepare(self.recorded(build), self.folder, CONFIG)
        self.assertEqual([step["op"] for step in timeline["steps"]], ["start", "place_camera", "remove_camera"])
        self.assertEqual([step["block_count"] for step in timeline["steps"]], [1, 1, 1])

    def test_timelapse_shows_some_states_and_always_the_finished_machine(self):
        def build(machine):
            for _ in range(4):
                last = max(machine.blocks, key=int)
                face = next(key for key, face in machine.blocks[last].faces.items() if face.sticky)
                machine.attach_block_to(last, face, "Ballast")
            machine.place_camera(name="chase", block_id="1", face="A", look=[0, 1, 0])

        history = self.recorded(build)
        config = dict(CONFIG, timelapse_jumps=3, timelapse_shots=1, timelapse_shot_frames=30)
        timeline = prepare(history, self.folder, config)
        self.assertEqual([step["step"] for step in timeline["steps"]], shown_steps(history, 3))
        self.assertEqual(timeline["steps"][-1]["step"], len(history))
        self.assertEqual(timeline["steps"][-1]["block_count"], timeline["final_block_count"])
        self.assertEqual(timeline["timelapse"]["operations"], len(history))

    def test_shots_change_where_the_work_moves(self):
        places = np.concatenate([np.full((30, 3), 0.), np.full((50, 3), 9.), np.full((20, 3), 4.)])
        cuts = split_shots(places, 3, balance=.01)
        self.assertEqual(cuts, [0, 30, 80])
        frames = jump_frames(cuts, len(places), 60)
        self.assertEqual([frames[i] for i in cuts], [1, 61, 121])
        self.assertEqual(frames, sorted(frames))
        self.assertLessEqual(frames[-1], 180)

    def test_shots_share_the_build_when_the_work_stays_in_one_place(self):
        cuts = split_shots(np.zeros((90, 3)), 3)
        self.assertEqual(cuts, [0, 30, 60])

    def test_camera_follows_the_work_and_otherwise_glides_down(self):
        a, b = glide(np.linspace(0, 40, 50), 0, 40, 20)
        self.assertLess(a, b)
        self.assertGreaterEqual(a, 20 * .33 - 1e-6)
        self.assertLessEqual(b, 40 - 20 * .33 + 1e-6)
        a, b = glide(np.full(50, 5.), 0, 10, 20)
        self.assertGreater(a, b)


if __name__ == "__main__":
    unittest.main()

"""The build film replays every recorded operation, including scaling and cameras."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from buildarena.build import Machine
from buildarena.rendering.history import prepare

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


if __name__ == "__main__":
    unittest.main()

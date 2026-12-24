"""Cameras: placement, export, preview, and switching from a control script.

Building needs the collider dump. Run with:
uv run python -m unittest discover -s tests
"""

import json
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "control"))

from besiege_cli.cameras import cameras_are_last, named_cameras, resolve_camera_events
from besiege_cli.control_bindings import build_control_bindings
from besiege_cli.mac_display import view_fractions
from besiege_cli.machine import BlockInstance, parse_bsg
from buildarena.build import Machine
from buildarena.camera import CAMERA_KEYS, CAMERA_NAME_KEY
from buildarena.camera_preview import describe_views, render_views
from buildarena.collider_loader import has_real_colliders
from controller_sdk.action_codec import decode_action
from controller_sdk.client import ControllerClient
from controller_sdk.protocol import BLOCK_TABLE_FILE, BLOCK_TABLE_SCHEMA, action_file_name


def game_view(node, *, upright=False):
    """Camera pose computed from saved data alone, the way the game does it at spawn."""
    transform = node.find("Transform")
    vector = lambda tag, axes: np.array([float(transform.find(tag).get(a)) for a in axes])
    mount = Rotation.from_quat(vector("Rotation", "xyzw")).as_matrix()
    data = {item.get("key"): item.text for item in node.find("Data")}
    value = lambda key: float(data[f"bmt-{key}"])
    forward, up = -mount[:, 2], np.array([0.0, 1.0, 0.0])
    if abs(forward[1]) > np.cos(np.pi / 4):
        forward = -mount[:, 1]
    right = np.cross(up, forward) / np.linalg.norm(np.cross(up, forward))
    up = np.cross(forward, right)
    turn = lambda axis, degrees: Rotation.from_rotvec(np.radians(degrees) * axis).as_matrix()
    direction = turn(up, value("rotation")) @ turn(right, value("height")) @ forward
    return vector("Position", "xyz") - value("distance") * direction, direction


@unittest.skipUnless(has_real_colliders(), "requires the collider dump")
class CameraBuildTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.m = Machine(name="t", save_dir=self.dir.name, write_full_history=False)
        self.m.start()

    def face(self, key, direction):
        faces = self.m.blocks[key].faces
        return max((k for k, f in faces.items() if f.sticky),
                   key=lambda k: faces[k].normal.vec_abs.virtual @ np.array(direction, float))

    def place(self, name="cam", face=(0, 1, 0), look=(0, 1, -0.4), block="1", **kwargs):
        self.m.place_camera(name, block, self.face(block, face), list(look), **kwargs)
        self.assertIn(name, self.m.cameras, self.m.prompt)
        return self.m.cameras[name]

    def camera_nodes(self):
        return [n for n in ET.fromstring(self.m.to_xml()).iter("Block") if n.get("id") == "58"]

    def test_saved_sliders_give_the_requested_view_from_every_face(self):
        looks = [(0, 1, -0.4), (1, 0, 0), (-1, -1, 0.3), (0.2, -1, -2)]
        faces = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, -1)]
        for i, face in enumerate(faces):
            for j, look in enumerate(looks):
                name = f"c{i}_{j}"
                camera = self.place(name, face, look, distance=12)
                position, direction = game_view(self.camera_nodes()[-1])
                want = np.array(look, float)[[0, 2, 1]]
                np.testing.assert_allclose(direction, want / np.linalg.norm(want), atol=1e-5)
                np.testing.assert_allclose(position, camera.pose(self.m.blocks["1"])[0], atol=1e-4)
                self.m.remove_camera(name)

    def test_pan_and_tilt_move_the_view_right_and_up(self):
        self.place(look=(0, 1, 0))
        pose = lambda: self.m.cameras["cam"].pose(self.m.blocks["1"])[1][:, 2]
        self.m.place_camera("cam", pan=20)
        self.assertGreater(pose()[0], 0.3)        # east is right of north
        self.m.place_camera("cam", pan=0, tilt=20)
        self.assertGreater(pose()[1], 0.3)

    def test_camera_changes_nothing_else_and_comes_last(self):
        blocks = lambda: [ET.tostring(n).strip() for n in ET.fromstring(self.m.to_xml()).iter("Block") if n.get("id") != "58"]
        before, count = blocks(), len(self.m.blocks)
        self.place("a")
        self.place("b")
        self.assertEqual(blocks(), before)
        self.assertEqual(len(self.m.blocks), count)
        self.assertTrue(self.m.blocks["1"].faces[self.m.cameras["a"].face].sticky)
        ids = [n.get("id") for n in ET.fromstring(self.m.to_xml()).iter("Block")]
        self.assertEqual(ids[-2:], ["58", "58"])

    def test_keys_are_unique_and_limited(self):
        for i in range(len(CAMERA_KEYS)):
            self.place(f"c{i}")
        self.assertEqual(len({c.key for c in self.m.cameras.values()}), len(CAMERA_KEYS))
        self.m.place_camera("extra", "1", self.face("1", (0, 1, 0)), [0, 1, 0])
        self.assertNotIn("extra", self.m.cameras)

    def test_size_scales_the_body_and_leaves_the_view(self):
        full = self.place("full", distance=12)
        small = self.place("small", distance=12, size=0.15)
        scales = [[float(n.find("Transform/Scale").get(axis)) for axis in "xyz"] for n in self.camera_nodes()]
        np.testing.assert_allclose(scales, [[1, 1, 1], [0.15, 0.15, 0.15]])
        block = self.m.blocks["1"]
        for a, b in zip(full.pose(block), small.pose(block)):
            np.testing.assert_allclose(a, b)
        # Too big, and too small for the trigger that fixes the camera to its block.
        for size in (2, 0.05):
            self.m.place_camera("small", size=size)
            self.assertEqual(self.m.cameras["small"].size, 0.15)

    def test_bad_input_is_refused_and_changes_nothing(self):
        face = self.face("1", (0, 1, 0))
        for kwargs in (
            dict(look=None), dict(look=[0, 0, 0]), dict(look=[0, 1]), dict(face="nope"), dict(block_id="99"),
            dict(fov=50), dict(mode="orbit"), dict(distance=0), dict(name="1 bad"), dict(smooth=2),
        ):
            call = {"name": "x", "block_id": "1", "face": face, "look": [0, 1, 0], **kwargs}
            self.m.place_camera(**call)
            self.assertEqual(self.m.cameras, {}, kwargs)
        self.assertEqual(len(self.m.operation_history), 1)

    def test_change_keeps_the_rest(self):
        self.place(distance=30, smooth=0.1)
        self.m.place_camera("cam", tilt=5)
        camera = self.m.cameras["cam"]
        self.assertEqual((camera.distance, camera.smooth, camera.tilt), (30, 0.1, 5))
        self.m.place_camera("cam", mode="first_person", fov=70)
        self.assertEqual((camera := self.m.cameras["cam"]).setting("distance"), 0.1)
        self.assertEqual(camera.vertical_fov, 70)

    def test_camera_follows_its_block_and_goes_with_it(self):
        self.m.attach_block_to("1", self.face("1", (0, 1, 0)), "Ballast")
        self.place("ride", block="2")
        self.place("core", face=(1, 0, 0))
        before = self.m.cameras["ride"].target(self.m.blocks["2"]).copy()
        self.m.rescale_block("2", 3)
        self.assertGreater(self.m.cameras["ride"].target(self.m.blocks["2"])[1], before[1] + 0.5)
        self.m.remove_block("2")
        self.assertEqual(list(self.m.cameras), ["core"])

    def test_history_replay_restores_the_cameras(self):
        self.place("a", mode="custom", fov=30, pan=10)
        self.place("b")
        self.m.remove_camera("b")
        path = Path(self.dir.name) / "h.json"
        path.write_text(json.dumps(self.m.operation_history))
        copy = Machine(name="copy", save_dir=self.dir.name, write_full_history=False)
        copy.rebuild_from_history(json.loads(path.read_text()))
        plain = lambda c: {k: v for k, v in vars(c).items() if k != "guid"}
        self.assertEqual({k: plain(c) for k, c in copy.cameras.items()}, {"a": plain(self.m.cameras["a"])})

    def test_preview_shows_the_machine_where_the_camera_points(self):
        self.place("at", look=(0, 1, -0.3), distance=10)
        self.place("away", look=(0, 1, 0), distance=10, pan=180)
        self.place("right", look=(0, 1, -0.3), distance=10, pan=12)
        at, away, right = render_views(self.m, self.m.cameras.values(), width=160, height=90)
        self.assertIn("1 Starting Block (camera is mounted here)", at.text)
        self.assertIn("all of it is inside the frame", at.text)
        self.assertAlmostEqual(sum(self.span(at.text)) / 2, 50, delta=2)
        self.assertIn("No part of the machine can be seen", away.text)
        self.assertIn("behind the camera: Starting Block 1", away.text)
        self.assertLess(self.span(right.text)[1], 50)     # looking right puts the machine on the left

    def span(self, text):
        """Left and right end of the machine in the image, percent."""
        return [int(v) for v in re.search(r"The machine fills .*? x (\d+)%-(\d+)%", text).groups()]

    def test_text_tells_what_is_in_front_hidden_cut_and_outside(self):
        near = self.attach((0, 0, -1), "Ballast")      # south of the core, toward the camera
        self.place("south", look=(0, 1, 0), distance=12)
        text = self.m.prompt                           # the reply of place_camera itself
        self.assertRegex(text, rf"\n\s+{near} Ballast: ")
        self.assertRegex(text, rf"mostly behind {near} Ballast: Starting Block 1|1 Starting Block .*hidden behind Ballast {near}"
                               rf"|Barely visible.*Starting Block 1")
        self.m.place_camera("south", look=[0, -1, 0])  # from the north the core is in front
        self.assertRegex(self.m.prompt, r"1 Starting Block \(camera is mounted here\): ")
        self.assertNotRegex(self.m.prompt, r"1 Starting Block [^\n]*hidden")
        self.m.place_camera("south", look=[0, 1, 0], distance=2.5, pan=-16)
        self.assertRegex(self.m.prompt, r"goes beyond the right\b")
        self.assertRegex(self.m.prompt, r"cut by the right\b")
        self.m.place_camera("south", look=[0, 1, 0.5], distance=60, pan=0)
        self.assertIn("below the ground", self.m.prompt)

    def attach(self, direction, name):
        key = str(self.m.uid)
        self.m.attach_block_to("1", self.face("1", direction), name)
        self.assertIn(key, self.m.blocks, self.m.prompt)
        return key

    def test_suggested_settings_frame_the_whole_machine(self):
        for direction in ((1, 0, 0), (0, 1, 0), (0, 0, -1)):
            self.attach(direction, "Log")
        for look, kwargs in (((0, 1, -0.4), {}), ((-1, 1, -0.3), {"roll": 25}), ((1, 0.2, -1), {"mode": "custom", "fov": 25})):
            self.place("fit", look=look, distance=3, **kwargs)
            found = re.search(r"distance=([\d.]+), pan=(-?[\d.]+), tilt=(-?\d+(?:\.\d+)?)", self.m.prompt)
            self.assertIsNotNone(found, self.m.prompt)
            distance, pan, tilt = map(float, found.groups())
            self.m.place_camera("fit", distance=distance, pan=pan, tilt=tilt)
            self.assertIn("all of it is inside the frame", self.m.prompt)
            self.assertNotIn("To center the whole machine", self.m.prompt)
            box = [int(v) for v in re.search(r"The machine fills .*? x (\d+)%-(\d+)%, y (\d+)%-(\d+)%", self.m.prompt).groups()]
            self.assertAlmostEqual(max(box[1] - box[0], box[3] - box[2]), 90, delta=2)
            self.assertAlmostEqual(box[0] + box[1], 100, delta=3)
            self.assertAlmostEqual(box[2] + box[3], 100, delta=3)
            self.m.remove_camera("fit")

    def test_text_alone_matches_the_text_of_the_preview(self):
        self.place()
        cameras = list(self.m.cameras.values())
        self.assertEqual(describe_views(self.m, cameras), [v.text for v in render_views(self.m, cameras, width=64, height=36)])

    def test_control_side_reads_the_names(self):
        self.place("chase")
        path = Path(self.dir.name) / "m.bsg"
        path.write_text(self.m.to_xml())
        blocks = parse_bsg(path)[1]
        self.assertTrue(cameras_are_last(blocks))
        self.assertEqual(named_cameras(blocks)["chase"].guid, self.m.cameras["chase"].guid)


def block(index, block_id="58", name=None):
    return BlockInstance(index, block_id, f"g{index}", "Camera Block", {CAMERA_NAME_KEY: name} if name else {})


class CameraSwitchTests(unittest.TestCase):
    BLOCKS = [block(0, "0"), block(1, name="chase"), block(2, name="side"), block(3)]

    def test_names_and_order(self):
        self.assertEqual(list(named_cameras(self.BLOCKS)), ["chase", "side", "camera_3"])
        self.assertFalse(cameras_are_last([block(0), block(1, "0")]))
        self.assertFalse(cameras_are_last([block(0, "0")]))
        self.assertEqual(list(named_cameras([block(0, name="a"), block(1, name="a")])), ["a", "a_2"])

    def test_timeline(self):
        rows = resolve_camera_events([
            {"time": 0, "camera": "chase"}, {"time": 2, "camera": "chase"},
            {"time": 3, "camera": "side"}, {"time": 5, "camera": None}, {"time": 6, "camera": None},
        ], self.BLOCKS, offset_seconds=3)
        presses = [(r["time"], r["block_guid"]) for r in rows if r["value"] == 1.0]
        # Time 0 is not delayed by the hold; the free view presses the active key again
        self.assertEqual(presses, [(0.0, "g1"), (6.0, "g2"), (8.0, "g2")])
        self.assertEqual(len(rows), 2 * len(presses))
        with self.assertRaisesRegex(ValueError, "unknown camera"):
            resolve_camera_events([{"time": 0, "camera": "x"}], self.BLOCKS)
        with self.assertRaisesRegex(ValueError, "apart"):
            resolve_camera_events([{"time": 1, "camera": "chase"}, {"time": 1.1, "camera": "side"}], self.BLOCKS)

    def client(self, folder):
        bindings = Path(folder) / "bindings.json"
        payload = build_control_bindings(self.BLOCKS, [], run_id="r")
        payload["blocks"][0].update(ignored_keylist_indices=[], channels=[dict(keylist_index=0, name="Go", aliases=[])])
        bindings.write_text(json.dumps(payload))
        (Path(folder) / BLOCK_TABLE_FILE).write_text(json.dumps({
            "schema": BLOCK_TABLE_SCHEMA, "run_id": "r",
            "targets": [{"index": 0, "guid": "g0"}],
            "channels": [
                {"index": i, "block_guid": f"g{i}", "channel": "keylist_0", "keys": [f"K{i}"],
                 "keylist_index": 0, "local_index": i} for i in range(4)],
        }))
        client = ControllerClient(Path(folder), run_id="r", bindings_path=bindings)
        client.wait_until_applied = lambda sequence, **kwargs: None
        return client

    def test_client(self):
        with tempfile.TemporaryDirectory() as folder:
            client = self.client(folder)
            sent = lambda n: [(r.channel_index, r.value) if hasattr(r, "channel_index") else tuple(r)
                              for r in decode_action((Path(folder) / action_file_name(n)).read_bytes()).records]
            self.assertEqual(client.cameras, ("chase", "side", "camera_3"))
            with self.assertRaises(ValueError):
                client.send_channels(channels=[("g1", "keylist_0")])   # not an ordinary channel
            client.send_channels(channels=[("g0", "Go")])
            self.assertEqual(sent(client.switch_camera("chase")), [(0, 1.0), (1, 1.0)])
            self.assertEqual(sent(client.send_channels(channels=[])), [(1, 1.0)])   # the press is not repeated
            count = client.sequence
            client.switch_camera("chase")
            self.assertEqual(client.sequence, count)
            self.assertEqual(sent(client.switch_camera("side")), [(2, 1.0)])
            last = client.switch_camera(None)
            self.assertEqual((sent(last - 1), sent(last)), ([], [(2, 1.0)]))        # released, pressed again
            self.assertIsNone(client.active_camera)
            last = client.switch_camera("side")
            self.assertEqual((sent(last - 1), sent(last)), ([], [(2, 1.0)]))
            with self.assertRaisesRegex(ValueError, "Unknown camera"):
                client.switch_camera("nope")
            client.close()
            self.assertEqual(sent(client.sequence), [])


class RecorderCropTests(unittest.TestCase):
    def test_title_bar_and_overhang_are_left_out(self):
        self.assertEqual(view_fractions((0, 0, 1000, 500), (1000, 500)), (0, 0, 1, 1))
        np.testing.assert_allclose(view_fractions((-100, 20, 700, 228), (1000, 500)), (0, .096, .6, .4))
        with self.assertRaises(RuntimeError):
            view_fractions((1500, 0, 800, 400), (1000, 500))


if __name__ == "__main__":
    unittest.main()

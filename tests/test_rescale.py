"""Scale lives in the block geometry: colliders, faces, neighbours and connectors follow it.

Needs the collider dump, like building any machine. Run with:
uv run python -m unittest discover -s tests
"""

import tempfile
import unittest

import numpy as np
import quaternion

from buildarena.build import Machine, _runtime_blocks, parse_scale
from buildarena.collider_loader import get_colliders_for_block, has_real_colliders
from buildarena.mcp_server import _machine_operation_proxy


@unittest.skipUnless(has_real_colliders(), "requires the collider dump")
class RescaleTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def machine(self, **kwargs):
        machine = Machine(name="t", save_dir=self.dir.name, write_full_history=False, **kwargs)
        machine.start()
        return machine

    def face(self, block, direction):
        """Label of the attachable face pointing most toward a virtual direction."""
        faces = {k: f for k, f in block.faces.items() if f.sticky}
        return max(faces, key=lambda k: faces[k].normal.vec_abs.virtual @ np.array(direction)
                   + 1e-3 * faces[k].center.virtual @ np.array(direction))

    def attach(self, machine, base, direction, name, **kwargs):
        before = set(machine.blocks)
        machine.attach_block_to(base, self.face(machine.blocks[base], direction), name, **kwargs)
        added = set(machine.blocks) - before
        self.assertEqual(len(added), 1, machine.prompt)
        return added.pop()

    def assert_seated(self, machine):
        for block in machine.blocks.values():
            if block.start_point is not None:
                np.testing.assert_allclose(block.geo.position.virtual, block.mounted_position().virtual, atol=1e-9)

    def test_plate_moves_faces_collider_and_children(self):
        m = self.machine()
        cube = self.attach(m, "1", (0, 1, 0), "Ballast")
        side = self.attach(m, cube, (1, 0, 0), "Single Wooden Block")
        top = self.attach(m, cube, (0, 1, 0), "Single Wooden Block")
        tip = self.attach(m, side, (1, 0, 0), "Spike")
        collider = m.blocks[cube].collider.extents.copy()
        base_y = m.blocks[cube].geo.position.virtual[1]
        tip_x = m.blocks[tip].geo.position.virtual[0]

        reply = m.rescale_block(cube, [5, 5, 0.5])

        plate = m.blocks[cube]
        np.testing.assert_allclose(plate.collider.extents, collider * [5, 0.5, 5], atol=1e-6)
        self.assertAlmostEqual(plate.geo.position.virtual[1], base_y)
        self.assertAlmostEqual(m.blocks[top].geo.position.virtual[1], base_y + 0.5, places=5)
        # The surface goes from 0.475 to 2.375; the 0.025 grid clearance stays.
        self.assertAlmostEqual(m.blocks[side].geo.position.virtual[0], 2.4, places=5)
        self.assertAlmostEqual(m.blocks[tip].geo.position.virtual[0] - tip_x, 1.9, places=5)
        self.assert_seated(m)
        self.assertIn("4.75", reply)
        self.assertIn(f"{side} (Single Wooden Block)", reply)
        self.assertIn(f"{tip} (Spike)", reply)

    def test_order_of_scaling_and_attaching_does_not_matter(self):
        first, second = self.machine(), self.machine()
        a = self.attach(first, "1", (0, 0, 1), "Single Wooden Block")
        b = self.attach(first, a, (1, 0, 0), "Wheel")
        first.rescale_block(a, [2, 1.5, 3])
        first.rescale_block(b, 0.5)
        a2 = self.attach(second, "1", (0, 0, 1), "Single Wooden Block", scale=[2, 1.5, 3])
        b2 = self.attach(second, a2, (1, 0, 0), "Wheel", scale=0.5)
        for one, two in ((a, a2), (b, b2)):
            x, y = first.blocks[one], second.blocks[two]
            np.testing.assert_allclose(x.geo.position.virtual, y.geo.position.virtual, atol=1e-9)
            np.testing.assert_allclose(x.collider.bounds, y.collider.bounds, atol=1e-9)
            for label, face in x.faces.items():
                np.testing.assert_allclose(face.center.virtual, y.faces[label].center.virtual, atol=1e-9)

    def test_scale_is_absolute_and_reversible(self):
        m = self.machine()
        a = self.attach(m, "1", (0, 1, 0), "Log")
        b = self.attach(m, a, (0, 1, 0), "Booster")
        before = m.blocks[b].geo.position.virtual.copy()
        for scale in (2, 2, [0.5, 3, 1.7], 1):
            m.rescale_block(a, scale)
        np.testing.assert_allclose(m.blocks[b].geo.position.virtual, before, atol=1e-9)

    def test_twist_and_shift_survive_parent_scaling(self):
        m = self.machine()
        a = self.attach(m, "1", (0, 1, 0), "Ballast")
        b = self.attach(m, a, (1, 0, 0), "Cannon")
        m.twist_block(b, 90)
        m.shift_block(b, [0.1, 0.2, 0])
        rotation = m.blocks[b].geo.rotation.rot_mat.copy()
        gap = m.blocks[b].geo.position.virtual - m.blocks[b].mounted_position().virtual
        m.rescale_block(a, [3, 3, 1])
        np.testing.assert_allclose(m.blocks[b].geo.rotation.rot_mat, rotation)
        np.testing.assert_allclose(
            m.blocks[b].geo.position.virtual - m.blocks[b].mounted_position().virtual, gap, atol=1e-9)

    def test_overlap_restores_everything(self):
        m = self.machine()
        a = self.attach(m, "1", (1, 0, 0), "Ballast")
        post = self.attach(m, "1", (0, 1, 0), "Log")
        self.attach(m, post, (1, 0, 0), "Ballast")
        child = self.attach(m, a, (1, 0, 0), "Spike")
        state = {k: (b.geo.position.virtual.copy(), b.collider.bounds.copy()) for k, b in m.blocks.items()}
        reply = m.rescale_block(a, [6, 6, 2])
        self.assertIn("overlaps", reply)
        self.assertEqual(m.blocks[a].geo.scale.virtual.tolist(), [1, 1, 1])
        self.assertNotIn("rescale_block", [op["op"] for op in m.operation_history])
        self.assertIn(child, m.blocks)
        for key, (position, bounds) in state.items():
            np.testing.assert_allclose(m.blocks[key].geo.position.virtual, position, atol=1e-9)
            np.testing.assert_allclose(m.blocks[key].collider.bounds, bounds, atol=1e-9)

    def bridge(self):
        """Two posts on the core joined by a brace between their tops."""
        m = self.machine()
        a = self.attach(m, "1", (1, 0, 0), "Ballast")
        b = self.attach(m, "1", (-1, 0, 0), "Ballast")
        m.connect_blocks(a, self.face(m.blocks[a], (0, 1, 0)), b, self.face(m.blocks[b], (0, 1, 0)), "Brace")
        return m, a, b, next(k for k, v in m.blocks.items() if v.name == "Brace")

    def exported_ends(self, brace):
        """Both ends as the game computes them: TransformPoint of the stored vectors."""
        node = brace.to_xml_node()
        text = brace._render_connection_payload().split('key="end-position"')[1]
        local = np.array([float(text.split(f"<{c}>")[1].split("<")[0]) for c in "XYZ"])
        geo = brace.geo
        self.assertIsNotNone(node)
        start = geo.position.virtual
        return start, start + quaternion.as_rotation_matrix(geo.rotation.quat) @ (geo.scale.virtual * local)

    def test_connector_follows_faces_and_keeps_ends_when_thickened(self):
        m, a, b, brace = self.bridge()
        m.compute_spawn_height()
        m.rescale_block(a, [1, 1, 3])
        m.rescale_block(b, [2, 2, 1])
        for thickness in (1, 2, 0.4):
            m.rescale_block(brace, thickness)
            block = m.blocks[brace]
            self.assertAlmostEqual(
                block.outline.volume / np.linalg.norm(block.projection.virtual), 0.0078 * thickness ** 2, delta=1e-4)
            start, end = self.exported_ends(block)
            np.testing.assert_allclose(start, block.start_point.seat(block.geo).virtual, atol=1e-6)
            np.testing.assert_allclose(end, block.end_point.seat(block.geo).virtual, atol=1e-6)
        self.assertIn("thickness", m.rescale_block(brace, [1, 2, 1]))
        self.assertEqual(m.blocks[brace].geo.scale.virtual.tolist(), [0.4] * 3)

    def test_connector_end_caps_sit_flush(self):
        """Rebuilt the way Unity does (Ry Rx Rz), each cap faces out of its own face."""
        def turn(axis, degrees):
            return quaternion.as_rotation_matrix(quaternion.from_rotation_vector(np.radians(degrees) * np.eye(3)[axis]))

        for angles in ([0, 0, 0], [0, 0, 90], [30, 20, 50]):
            m = Machine(name="caps", save_dir=self.dir.name, write_full_history=False)
            m.start(init_rotation=angles)
            core = m.blocks["1"]
            for name, face in core.faces.items():
                key = str(m.uid)
                m.attach_block_to("1", name, "Ballast")
                arm = m.blocks[key]
                for cap in [f for f in arm.faces.values() if f.sticky]:
                    x, y, z = cap.normal.euler.virtual
                    matrix = turn(1, y) @ turn(0, x) @ turn(2, z)
                    np.testing.assert_allclose(matrix[:, 2], cap.normal.vec_abs.virtual, atol=1e-6)
                    # square to the block as well: every cap edge runs along a block edge
                    edges = np.abs(arm.geo.rotation.rot_mat.T @ matrix)
                    np.testing.assert_allclose(np.sort(edges, axis=0), [[0] * 3, [0] * 3, [1] * 3], atol=1e-6)

    def test_beams_are_exported_at_full_length(self):
        """Without a stated length the game cuts a beam short when anything is within a unit of its end."""
        for name, length in (("Log", 3), ("Double Wooden Block", 2), ("Wooden Pole", 2)):
            machine = self.machine()
            beam = self.attach(machine, min(machine.blocks), (0, 1, 0), name, scale=[.2, .2, .2])
            node = machine.blocks[beam].to_xml_node()
            data = next(child for child in node.children if child.tag == "Data")
            self.assertIn(f'<Integer key="length">{length}</Integer>', data.text)

    def test_history_replay(self):
        m, a, _, brace = self.bridge()
        m.rescale_block(a, [1, 1, 3])
        m.rescale_block(brace, 1.5)
        self.attach(m, a, (1, 0, 0), "Rocket", scale=[1, 2, 1])
        copy = Machine(name="copy", save_dir=self.dir.name, write_full_history=False)
        copy.rebuild_from_history(m.operation_history)
        for key, block in m.blocks.items():
            np.testing.assert_array_equal(copy.blocks[key].geo.scale.virtual, block.geo.scale.virtual)
            np.testing.assert_allclose(copy.blocks[key].geo.position.virtual, block.geo.position.virtual, atol=1e-9)

    def test_bad_scale_is_refused(self):
        for bad in (0, -1, float("nan"), float("inf"), [1, 2], "2", True, [1, 1, "x"], 1000):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_scale(bad)
        m = self.machine()
        self.assertIn("between", m.rescale_block("1", 0))
        self.assertIn("not found", m.rescale_block("99", 2))
        self.assertIn("between", m.attach_block_to("1", self.face(m.blocks["1"], (0, 1, 0)), "Log", scale=-1))
        self.assertEqual(list(m.blocks), ["1"])

    def test_every_block_scales_and_reports_its_axes(self):
        scale = np.array([1.5, 0.75, 2.0])
        for name, data in _runtime_blocks().items():
            if data["disable"] or data["type"] == "connection" or name == "Starting Block":
                continue
            with self.subTest(block=name):
                self.assertNotEqual(data["scale_axes"][0], "local X")
                m = self.machine(do_collision=False)
                key = self.attach(m, "1", (0, 1, 0), name)
                block = m.blocks[key]
                local = lambda p: block.geo.rotation.rot_mat.T @ (p - block.geo.position.virtual)
                before = {k: local(f.center.virtual) for k, f in block.faces.items()}
                m.rescale_block(key, scale.tolist())
                self.assertIn(data["scale_axes"][2], m.get_block_details(key))
                self.assertIn(data["scale_axes"][1], m.get_block_description(name))
                for label, face in block.faces.items():
                    normal, clearance = face.face_normal.virtual, face.clearance
                    surface = before[label] - clearance * normal
                    np.testing.assert_allclose(
                        local(face.center.virtual), scale * surface + clearance * normal, atol=1e-6)
                self.assert_seated(m)
                boxes_only = all(c["type"] == "box" and np.isclose(np.abs(c["local_rotation"]).max(), 1)
                                 for c in get_colliders_for_block(block_id=data["id"]) if not c.get("is_trigger"))
                if boxes_only:
                    original = Machine(name="o", save_dir=self.dir.name, write_full_history=False, do_collision=False)
                    original.start()
                    other = original.blocks[self.attach(original, "1", (0, 1, 0), name)]
                    np.testing.assert_allclose(block.solid_size, other.solid_size * scale, rtol=1e-3)

    def test_scaling_can_be_hidden_from_a_tool_session(self):
        proxy = _machine_operation_proxy(
            operation_name="attach_block_to", operation_fn=Machine.attach_block_to, hidden=frozenset({"scale"}))
        self.assertNotIn("scale", proxy.__signature__.parameters)
        self.assertNotIn("scale", proxy.__doc__)


if __name__ == "__main__":
    unittest.main()

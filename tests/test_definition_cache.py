"""Block definitions are parsed once for the faces of all blocks, and again when a definition file changes."""

import os
import unittest
from unittest import mock

from buildarena import collider_loader, definitions_loader
from buildarena.paths import get_block_roles_path


class DefinitionCacheTest(unittest.TestCase):
    def setUp(self):
        collider_loader._enabled_by_name.cache_clear()

    tearDown = setUp

    def test_flags_match_the_definitions(self):
        blocks = definitions_loader.load_runtime_blocks()
        for name, block in blocks.items():
            if "unused" in name.lower():
                continue
            self.assertEqual(collider_loader._block_is_enabled(block_id=0, block_name=name), bool(block["enabled"]), name)
        self.assertTrue(collider_loader._block_is_enabled(block_id=0, block_name="no such block"))

    def test_read_again_only_after_a_change(self):
        real = definitions_loader.load_runtime_blocks
        with mock.patch.object(definitions_loader, "load_runtime_blocks", side_effect=real) as load:
            for _ in range(5):
                collider_loader._block_is_enabled(block_id=1, block_name="Small Wooden Block")
            self.assertEqual(load.call_count, 1)
            path = get_block_roles_path()
            stat = os.stat(path)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            try:
                collider_loader._block_is_enabled(block_id=1, block_name="Small Wooden Block")
            finally:
                os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertEqual(load.call_count, 2)

    def test_a_failing_loader_is_not_remembered(self):
        with mock.patch.object(definitions_loader, "load_runtime_blocks", side_effect=ValueError("broken")):
            self.assertTrue(collider_loader._block_is_enabled(block_id=1, block_name="Small Wooden Block"))
        self.assertEqual(collider_loader._enabled_by_name.cache_info().currsize, 0)


if __name__ == "__main__":
    unittest.main()

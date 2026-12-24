"""The full history file is extended operation by operation."""
import json
import tempfile
import unittest
from pathlib import Path

from buildarena.build import Machine


class FullHistoryFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.machine = Machine(name="history", save_dir=folder.name)
        self.path = Path(self.machine.full_op_history_path)

    def expected(self):
        return json.dumps(self.machine.operation_history_full, indent=2)

    def test_file_equals_a_complete_dump_after_every_operation(self):
        self.machine.start()
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.expected())
        for text in ("first", "zwei\nZeilen", 'quote " and \\ and 塔'):
            self.machine.log_failed_operation("attach_block_to", text)
            self.assertEqual(self.path.read_text(encoding="utf-8"), self.expected())

    def test_file_changed_by_somebody_else_is_written_again(self):
        self.machine.start()
        self.path.write_text("[]", encoding="utf-8")
        self.machine.log_failed_operation("attach_block_to", "again")
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.expected())

    def test_history_continues_after_a_reset(self):
        self.machine.start()
        self.machine.reset()
        self.machine.start()
        entries = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(entries, json.loads(self.expected()))
        self.assertGreaterEqual(sum(entry["op"] == "start" for entry in entries), 2)


if __name__ == "__main__":
    unittest.main()

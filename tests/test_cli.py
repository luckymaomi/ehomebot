import tempfile
import threading
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.cli import CliApp
from nanhang_history.models import ConversationRef
from nanhang_history.xlsx import write_conversation_template


class FakeCapture:
    def __init__(self, _path):
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def wait(self, _stop, _online):
        return {"status": "captured", "authentication": {"username": "account", "token": "memory"}}

    def stop(self):
        self.stopped = True


class FakeDirectory:
    refs = [ConversationRef("personal", "0012", "张三"), ConversationRef("group", "g-01", "项目群")]

    def load(self):
        return "account", 99, list(self.refs)


class FakeCloud:
    def export(self, query, stream, _emit, _stop, _authentication, seen_ids):
        seen_ids.add(query.targets[0].conversation_id)
        stream.write("{}\n")
        return {"status": "completed", "messages": 1, "pages": 1, "missing_details": 0}


class CliTests(unittest.TestCase):
    def test_enter_workflow_generates_template_reads_rows_and_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = root / "directory.xlsx"
            write_conversation_template(template, FakeDirectory.refs)
            from openpyxl import load_workbook
            workbook = load_workbook(template)
            sheet = workbook["导入数据"]
            sheet["C2"] = "2026-01-01"
            sheet["D2"] = "2026-01-01"
            workbook.save(template)
            workbook.close()
            output = root / "history.ndjson"
            generated = root / "generated.xlsx"
            answers = iter(["", "", "", "", str(generated), str(template), "", "", str(output)])
            messages = []
            app = CliApp(directory=FakeDirectory(), cloud=FakeCloud(), capture_factory=FakeCapture,
                         input_fn=lambda _prompt: next(answers), output_fn=messages.append, run_root=root / "runs")
            self.assertEqual(app.run(), 0)
            self.assertTrue(generated.is_file())
            self.assertTrue(output.is_file())
            self.assertTrue(output.with_name("history.summary.json").is_file())


if __name__ == "__main__":
    unittest.main()

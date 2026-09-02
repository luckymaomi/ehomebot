import tempfile
import unittest
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.models import ConversationRef
from nanhang_history.xlsx import read_import_instructions, read_import_rows, write_conversation_template


class XlsxTests(unittest.TestCase):
    def test_blank_dates_mean_all_available_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "directory.xlsx"
            write_conversation_template(path, [ConversationRef("group", "g-01", "项目群")])
            instructions = read_import_instructions(path)
            self.assertEqual(len(instructions), 1)
            self.assertIsNone(instructions[0].date_range.start_date)
            self.assertIsNone(instructions[0].date_range.end_date)

    def test_generated_directory_uses_text_ids_and_round_trips_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "directory.xlsx"
            refs = [ConversationRef("personal", "0012", "张三"), ConversationRef("group", "g-01", "项目群")]
            write_conversation_template(path, refs)

            workbook = load_workbook(path, data_only=True)
            sheet = workbook["导入数据"]
            self.assertEqual(sheet["A2"].value, "0012")
            self.assertEqual(sheet["A2"].number_format, "@")
            sheet["C2"] = date(2026, 1, 1)
            sheet["D2"] = date(2026, 1, 2)
            workbook.save(path)
            workbook.close()

            rows = read_import_rows(path)
            self.assertEqual(rows[0]["会话ID"], "0012")
            instructions = read_import_instructions(path)
            self.assertEqual(instructions[0].date_range.start_date.isoformat(), "2026-01-01")
            self.assertEqual(len(instructions), 2)
            self.assertIsNone(instructions[1].date_range.start_date)
            self.assertIsNone(instructions[1].date_range.end_date)


if __name__ == "__main__":
    unittest.main()

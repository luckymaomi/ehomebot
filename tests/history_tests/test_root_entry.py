import tempfile
import unittest
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from history.eim.models import ConversationRef
from history_export.xlsx import DateRange, read_import_instructions, write_conversation_template


class RootHistoryEntryTests(unittest.TestCase):
    def test_date_boundaries_are_local_midnight_and_end_is_exclusive(self):
        date_range = DateRange(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(date_range.start_datetime.isoformat(), "2026-01-01T00:00:00+08:00")
        self.assertEqual(date_range.end_datetime.isoformat(), "2026-02-01T00:00:00+08:00")

    def test_session_workbook_round_trips_dates_and_categories(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_conversation_template(Path(directory) / "sessions.xlsx", [
                ConversationRef("personal", "0012", "张三"),
                ConversationRef("group", "g-01", "项目群"),
            ])
            workbook = load_workbook(path, data_only=True)
            sheet = workbook["会话目录"]
            sheet["C2"] = date(2026, 1, 1)
            sheet["D2"] = date(2026, 1, 31)
            workbook.save(path)
            workbook.close()
            instructions = read_import_instructions(path)
        self.assertEqual(len(instructions), 2)
        self.assertEqual(instructions[0].conversation_id, "0012")
        self.assertEqual(instructions[0].date_range.start_date, date(2026, 1, 1))
        self.assertEqual(instructions[0].date_range.end_date, date(2026, 1, 31))
        self.assertIsNone(instructions[1].date_range.start_date)

    def test_runtime_still_exposes_both_history_tools(self):
        from tests.support.runtime_factory import make_runtime

        runtime, _provider, _sender = make_runtime(self, runtime_options={"history_enabled": True})
        names = [item["function"]["name"] for item in runtime.tools.definitions]
        self.assertIn("history_query", names)
        self.assertIn("history_export", names)

    def test_runtime_hides_history_tools_when_history_is_disabled(self):
        from tests.support.runtime_factory import make_runtime

        runtime, _provider, _sender = make_runtime(self, runtime_options={"history_enabled": False})
        names = [item["function"]["name"] for item in runtime.tools.definitions]
        self.assertNotIn("history_query", names)
        self.assertNotIn("history_export", names)


if __name__ == "__main__":
    unittest.main()

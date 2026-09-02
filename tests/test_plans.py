import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.plans import read_plan
from nanhang_history.ui import EventSink
from nanhang_history.xlsx import WorkbookFormatError


class PlanTests(unittest.TestCase):
    def test_json_plan_blank_dates_mean_all_available_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"schema_version": "1.0", "sessions": [{
                "conversation_type": "group", "conversation_id": "g-01"
            }]}), encoding="utf-8")
            instructions = read_plan(path)
            self.assertIsNone(instructions[0].date_range.start_date)
            self.assertIsNone(instructions[0].date_range.end_date)
            self.assertTrue(instructions[0].date_range.contains(0))

    def test_reads_json_plan_and_preserves_text_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"schema_version": "1.0", "sessions": [{
                "conversation_type": "personal", "conversation_id": "0012",
                "start_date": "2026-01-01", "end_date": "2026-01-02"
            }]}), encoding="utf-8")
            instructions = read_plan(path)
            self.assertEqual(instructions[0].conversation_id, "0012")
            self.assertEqual(instructions[0].date_range.end_date.isoformat(), "2026-01-02")

    def test_rejects_unknown_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps({"schema_version": "2.0", "sessions": []}), encoding="utf-8")
            with self.assertRaises(WorkbookFormatError):
                read_plan(path)


class EventTests(unittest.TestCase):
    def test_ndjson_event_has_stable_fields_without_authentication(self):
        stream = io.StringIO()
        EventSink("ndjson", stream, run_id="run-1").emit("stage", "auth", "captured", authenticated=True)
        event = json.loads(stream.getvalue())
        self.assertEqual(event["schema_version"], "1.0")
        self.assertEqual(event["run_id"], "run-1")
        self.assertNotIn("token", event)
        self.assertNotIn("ssotoken", event)


if __name__ == "__main__":
    unittest.main()

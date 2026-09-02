import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.history_tools import derive, search_events, sessions, statistics


def write_export(root: Path):
    path = root / "群聊" / "项目群__g-01.ndjson"
    path.parent.mkdir(parents=True)
    rows = [
        {"conversation_type": "group", "conversation_id": "g-01", "conversation_title": "项目群",
         "sender_id": "u-1", "sender_name": "张三", "sent_at": "2026-01-01T09:00:00+08:00",
         "message_id": "m-1", "message_type": 0, "text": "部署成功"},
        {"conversation_type": "group", "conversation_id": "g-01", "conversation_title": "项目群",
         "sender_id": "u-2", "sender_name": "李四", "sent_at": "2026-01-01T09:01:00+08:00",
         "message_id": "m-2", "message_type": 1, "text": ""},
    ]
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")


class HistoryToolsTests(unittest.TestCase):
    def test_search_and_statistics_mark_non_text_without_creating_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_export(root)
            events = search_events(root, text="部署")
            self.assertEqual([event.record.message_id for event in events], ["m-1"])
            self.assertEqual(len(search_events(root, start="2026-01-01", end="2026-01-01")), 2)
            all_events = search_events(root)
            self.assertEqual(all_events[1].payload_status, "non_text")
            self.assertEqual(all_events[0].message_kind, "text")
            self.assertEqual(all_events[1].message_kind, "image")
            self.assertEqual(all_events[0].source, "cloud")
            self.assertEqual([item.record.message_id for item in search_events(root, message_kind_filter="image")], ["m-2"])
            with self.assertRaises(ValueError):
                search_events(root, offset=-1)
            self.assertEqual(statistics(root)["messages"], 2)
            self.assertEqual(sessions(root)[0]["messages"], 2)

    def test_derive_adds_tags_and_traceable_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_export(root)
            rules = root / "rules.json"
            rules.write_text(json.dumps({"schema_version": "1.0", "rules": [{
                "contains": ["部署"], "start": "2026-01-01T09:00:00+08:00",
                "end": "2026-01-01T09:00:30+08:00", "tags": ["release"]
            }]}), encoding="utf-8")
            result = derive(root, root, rules, chunk_size=1)
            derived = json.loads((root / "derived" / "messages.ndjson").read_text(encoding="utf-8").splitlines()[0])
            chunk = json.loads((root / "derived" / "chunks.ndjson").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(derived["tags"], ["release"])
            self.assertEqual(derived["message_kind"], "text")
            self.assertEqual(derived["source"], "cloud")
            self.assertEqual(chunk["message_ids"], ["m-1"])
            self.assertEqual(chunk["message_count"], 1)
            self.assertEqual(chunk["message_kinds"], ["text"])
            self.assertEqual(result["messages"], 2)


if __name__ == "__main__":
    unittest.main()

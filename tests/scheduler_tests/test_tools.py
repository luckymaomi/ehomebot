import json
import unittest

from ai.tools.registry import ToolRegistry
from core.contracts import ConversationKey
from scheduler.service import Scheduler
from scheduler.tools import ScheduleToolset


class SchedulerToolTests(unittest.TestCase):
    def setUp(self):
        self.scheduler = Scheduler()
        self.registry = ToolRegistry(ScheduleToolset(self.scheduler).definitions)
        self.key = ConversationKey("personal", "p")

    def tearDown(self):
        self.scheduler.close()

    def test_create_list_and_delete_are_scoped_to_current_conversation(self):
        created = json.loads(self.registry.execute(
            "schedule_create",
            json.dumps({
                "name": "开会",
                "reminder_text": "该开会了",
                "schedule_type": "once",
                "run_at": "2099-01-01T10:00:00+08:00",
            }, ensure_ascii=False),
            conversation=self.key,
        ))
        listed = json.loads(self.registry.execute("schedule_list", "{}", conversation=self.key))
        other = json.loads(self.registry.execute(
            "schedule_list",
            "{}",
            conversation=ConversationKey("personal", "other"),
        ))
        self.assertEqual(listed["tasks"][0]["task_id"], created["task_id"])
        self.assertEqual(other["count"], 0)
        with self.assertRaisesRegex(ValueError, "当前会话"):
            self.registry.execute(
                "schedule_delete",
                json.dumps({"task_id": created["task_id"]}),
                conversation=ConversationKey("personal", "other"),
            )
        deleted = json.loads(self.registry.execute(
            "schedule_delete",
            json.dumps({"task_id": created["task_id"]}),
            conversation=self.key,
        ))
        self.assertTrue(deleted["deleted"])


if __name__ == "__main__":
    unittest.main()

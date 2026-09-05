import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.presentation.tool_projection import tool_call_detail, tool_failure_detail, tool_label, tool_result_detail


class ToolProjectionTests(unittest.TestCase):
    def test_known_tools_have_user_facing_labels(self):
        self.assertEqual(tool_label("history_query"), "历史查询")
        self.assertEqual(tool_label("schedule_create"), "创建提醒")
        self.assertEqual(tool_label("knowledge_search"), "知识库检索")

    def test_history_and_schedule_facts_are_summarized_without_raw_json(self):
        self.assertEqual(tool_call_detail("history_query", '{"days":30}'), "最近 30 天")
        self.assertEqual(tool_result_detail("history_query", '{"count":42,"messages":[]}'), "找到 42 条消息")
        self.assertEqual(tool_result_detail("schedule_create", '{"task_id":"task-1"}'), "已创建任务 task-1")

    def test_unknown_tool_does_not_leak_arguments(self):
        self.assertEqual(tool_label("internal_tool"), "工具")
        self.assertEqual(tool_call_detail("internal_tool", '{"secret":"value"}'), "")
        self.assertEqual(tool_failure_detail("internal_tool"), "工具执行失败")

    def test_tool_failure_projection_hides_implementation_error(self):
        self.assertEqual(tool_failure_detail("history_query"), "历史查询未完成")
        self.assertEqual(tool_failure_detail("schedule_create"), "日程操作未完成")


if __name__ == "__main__":
    unittest.main()

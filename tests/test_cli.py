import json
import tempfile
import threading
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.cli import CliApp, build_parser
from nanhang_history.models import ConversationRef
from nanhang_history.ui import TerminalUI
from nanhang_history.xlsx import write_conversation_template


class FakeCapture:
    instances = 0

    def __init__(self, _path):
        type(self).instances += 1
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
    def test_history_query_json_has_paging_envelope(self):
        args = build_parser().parse_args(["messages", "search", "--input", "out", "--offset", "2", "--limit", "5"])
        self.assertEqual(args.offset, 2)
        self.assertEqual(args.limit, 5)

    def test_rich_directory_progress_stays_on_one_line(self):
        calls = []

        class FakeConsole:
            def print(self, message="", **options):
                calls.append((message, options))

        ui = TerminalUI(rich=False)
        ui._console = FakeConsole()
        ui("单聊 1/2：甲 [1]")
        ui("单聊 2/2：乙 [2]")
        ui("单聊列表获取完毕，共 2 个。")

        self.assertEqual(calls[0][1]["end"], " ")
        self.assertEqual(calls[1][1]["end"], " ")
        self.assertEqual(calls[2], ("", {}))
        self.assertEqual(calls[3][0], "单聊列表获取完毕，共 2 个。")

    def test_history_subcommands_parse_for_agents(self):
        args = build_parser().parse_args(["messages", "search", "--input", "out", "--text", "错误", "--message-kind", "text", "--format", "ndjson"])
        self.assertEqual(args.command, "messages")
        self.assertEqual(args.action, "search")
        self.assertEqual(args.format, "ndjson")
        self.assertEqual(args.message_kind, "text")

    def test_keyboard_interrupt_returns_clean_cancel_status(self):
        messages = []
        app = CliApp(directory=FakeDirectory(), cloud=FakeCloud(), capture_factory=FakeCapture,
                     input_fn=lambda _prompt: (_ for _ in ()).throw(KeyboardInterrupt()),
                     output_fn=messages.append, online_check=lambda: True)
        self.assertEqual(app.run(), 130)
        self.assertIn("已取消操作。", messages)

    def test_enter_workflow_generates_template_reads_rows_and_exports(self):
        FakeCapture.instances = 0
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = root / "directory.xlsx"
            write_conversation_template(template, FakeDirectory.refs)
            from openpyxl import load_workbook
            workbook = load_workbook(template)
            sheet = workbook["导入数据"]
            sheet["C2"] = "2026-01-01"
            sheet["D2"] = "2026-01-01"
            sheet["C3"] = "2026-01-01"
            sheet["D3"] = "2026-01-01"
            sheet.title = "Sheet1"
            workbook.save(template)
            workbook.close()
            output = root / "history-export"
            generated = root / "generated.xlsx"
            answers = iter([str(generated), f'"{template}"', "", str(output)])
            messages = []
            app = CliApp(directory=FakeDirectory(), cloud=FakeCloud(), capture_factory=FakeCapture,
                         input_fn=lambda _prompt: next(answers), output_fn=messages.append, run_root=root / "runs",
                         online_check=lambda: True)
            self.assertEqual(app.run(), 0)
            self.assertTrue(generated.is_file())
            self.assertTrue((output / "个人" / "张三__0012.ndjson").is_file())
            self.assertTrue((output / "群聊" / "项目群__g-01.ndjson").is_file())
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "completed")
            self.assertEqual(summary["selected_sessions"], 2)
            self.assertEqual({item["file"] for item in summary["sessions"]},
                             {"个人/张三__0012.ndjson", "群聊/项目群__g-01.ndjson"})
            self.assertEqual(FakeCapture.instances, 1)


if __name__ == "__main__":
    unittest.main()

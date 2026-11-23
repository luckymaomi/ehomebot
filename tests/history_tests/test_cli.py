import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from history.authentication import CloudAuthenticationService, CloudAuthenticationStore
from history.contracts import HistoryPage, HistoryRecord
from history.eim.models import ConversationRef, LOCAL_ZONE
from history_export.paths import default_session_workbook_path, parse_user_path
from history_export.xlsx import DateRange, ImportInstruction
from history_export.workflow import HistoryExportWorkflow, format_history_txt_line


AUTHENTICATION = {
    "deviceId": "device",
    "ssotoken": "token",
    "type": "pc",
    "username": "account",
}


class FakeCapture:
    instances = []

    def __init__(self, path):
        self.path = path
        self.started = False
        self.stopped = False
        type(self).instances.append(self)

    def start(self):
        self.started = True

    def wait(self, _stop):
        return {"status": "captured", "authentication": AUTHENTICATION}

    def stop(self):
        self.stopped = True


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        FakeCapture.instances.clear()

    def test_existing_authentication_is_reused_without_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cloud-authentication.json"
            path.write_text(json.dumps(AUTHENTICATION), encoding="utf-8")
            service = CloudAuthenticationService(
                CloudAuthenticationStore(path, "account"),
                capture_factory=FakeCapture,
            )
            first = service.acquire()
            second = service.acquire()
        self.assertFalse(first.captured)
        self.assertFalse(second.captured)
        self.assertEqual(FakeCapture.instances, [])

    def test_missing_authentication_is_captured_once_saved_and_fully_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cloud-authentication.json"
            service = CloudAuthenticationService(
                CloudAuthenticationStore(path, "account"),
                capture_factory=FakeCapture,
            )
            first = service.acquire()
            second = service.acquire()
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(first.captured)
        self.assertFalse(second.captured)
        self.assertEqual(saved, AUTHENTICATION)
        self.assertEqual(len(FakeCapture.instances), 1)
        self.assertTrue(FakeCapture.instances[0].started)
        self.assertTrue(FakeCapture.instances[0].stopped)

    def test_forced_acquire_replaces_current_session_authentication(self):
        replacement = {**AUTHENTICATION, "deviceId": "new-device"}

        class RefreshCapture(FakeCapture):
            def wait(self, _stop):
                return {"status": "captured", "authentication": replacement}

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cloud-authentication.json"
            path.write_text(json.dumps(AUTHENTICATION), encoding="utf-8")
            service = CloudAuthenticationService(
                CloudAuthenticationStore(path, "account"),
                capture_factory=RefreshCapture,
            )
            result = service.acquire(force=True)
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(result.captured)
        self.assertEqual(result.authentication["deviceId"], "new-device")
        self.assertEqual(saved["deviceId"], "new-device")

    def test_capture_failure_still_closes_resources(self):
        class FailingCapture(FakeCapture):
            def wait(self, _stop):
                raise RuntimeError("capture failed")

        with tempfile.TemporaryDirectory() as directory:
            service = CloudAuthenticationService(
                CloudAuthenticationStore(Path(directory) / "auth.json", "account"),
                capture_factory=FailingCapture,
            )
            with self.assertRaisesRegex(RuntimeError, "capture failed"):
                service.acquire()
        self.assertTrue(FakeCapture.instances[0].stopped)


class _InteractiveStdin:
    def isatty(self):
        return True


class _FakeHistoryWorkflow:
    instances = []

    def __init__(self, **_kwargs):
        self.template_calls = []
        self.match_calls = []
        self.export_calls = []
        type(self).instances.append(self)

    def prepare(self):
        return "identity", [ConversationRef("personal", "001", "测试会话")], [], {}, "authentication"

    def write_session_template(self, path, conversations):
        self.template_calls.append((Path(path), conversations))
        Path(path).write_text("template", encoding="utf-8")
        return Path(path)

    def match(self, instructions, conversations):
        self.match_calls.append((instructions, conversations))
        return [(
            conversations[0],
            ImportInstruction("001", "测试会话", "personal", DateRange(None, None)),
        )]

    def export(self, **kwargs):
        self.export_calls.append(kwargs)
        return Path(kwargs["output_root"])


class PathHelperTests(unittest.TestCase):
    def test_default_session_workbook_path_includes_stamp_and_unique_suffix(self):
        with tempfile.TemporaryDirectory() as directory:
            path = default_session_workbook_path(Path(directory))
        self.assertEqual(path.parent, Path(directory))
        self.assertRegex(
            path.name,
            r"^会话目录-\d{8}-\d{4}-[0-9a-f]{12}\.xlsx$",
        )

    def test_parse_user_path_strips_quotes_and_backticks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "会话目录.xlsx"
            target.write_text("x", encoding="utf-8")
            for raw in (
                f'"{target}"',
                f"'{target}'",
                f"`{target}`",
                f'  "{target}"  ',
                str(target),
            ):
                self.assertEqual(parse_user_path(raw), target)

    def test_parse_user_path_rejects_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "而不是目录"):
                parse_user_path(directory)


class HistoryCliInteractionTests(unittest.TestCase):
    def setUp(self):
        _FakeHistoryWorkflow.instances.clear()

    def test_interactive_mode_generates_plan_then_confirms_export(self):
        from history_export import cli

        with tempfile.TemporaryDirectory() as directory:
            workbook = Path(directory) / "会话目录.xlsx"
            output = Path(directory) / "历史消息导出"
            with patch.object(cli, "HistoryExportWorkflow", _FakeHistoryWorkflow), \
                    patch.object(cli, "read_import_instructions", return_value=["instruction"]) as read_plan, \
                    patch("history_export.cli.sys.stdin", _InteractiveStdin()), \
                    patch("builtins.input", side_effect=["", "", ""]):
                result = cli.main([
                    "--session-workbook", str(workbook),
                    "--output", str(output),
                ])

        self.assertEqual(result, 0)
        workflow = _FakeHistoryWorkflow.instances[0]
        self.assertEqual(workflow.template_calls[0][0], workbook)
        read_plan.assert_called_once_with(workbook)
        self.assertEqual(workflow.match_calls[0][0], ["instruction"])
        self.assertEqual(workflow.export_calls[0]["output_root"], output)

    def test_interactive_mode_accepts_quoted_plan_path(self):
        from history_export import cli

        with tempfile.TemporaryDirectory() as directory:
            workbook = Path(directory) / "会话目录.xlsx"
            quoted = Path(directory) / "quoted-plan.xlsx"
            quoted.write_text("plan", encoding="utf-8")
            output = Path(directory) / "历史消息导出"
            with patch.object(cli, "HistoryExportWorkflow", _FakeHistoryWorkflow), \
                    patch.object(cli, "read_import_instructions", return_value=["instruction"]) as read_plan, \
                    patch("history_export.cli.sys.stdin", _InteractiveStdin()), \
                    patch("builtins.input", side_effect=["", f'"{quoted}"', ""]):
                result = cli.main([
                    "--session-workbook", str(workbook),
                    "--output", str(output),
                ])

        self.assertEqual(result, 0)
        read_plan.assert_called_once_with(quoted)

    def test_interactive_default_workbook_name_uses_timestamp_suffix(self):
        from history_export import cli

        with tempfile.TemporaryDirectory() as directory:
            cwd = Path(directory)
            output = cwd / "历史消息导出"
            expected = cwd / "会话目录-20261123-1050-abcdef123456.xlsx"
            with patch.object(cli, "HistoryExportWorkflow", _FakeHistoryWorkflow), \
                    patch.object(cli, "read_import_instructions", return_value=["instruction"]), \
                    patch("history_export.cli.sys.stdin", _InteractiveStdin()), \
                    patch("history_export.cli.default_session_workbook_path", return_value=expected), \
                    patch("builtins.input", side_effect=["", "", ""]):
                result = cli.main(["--output", str(output)])

        self.assertEqual(result, 0)
        workbook = _FakeHistoryWorkflow.instances[0].template_calls[0][0]
        self.assertEqual(workbook, expected)
        self.assertRegex(workbook.name, r"^会话目录-\d{8}-\d{4}-[0-9a-f]{12}\.xlsx$")

    def test_non_interactive_mode_requires_explicit_plan(self):
        from history_export import cli

        with patch.object(cli, "HistoryExportWorkflow", _FakeHistoryWorkflow):
            result = cli.main(["--non-interactive"])

        self.assertEqual(result, 2)
        self.assertEqual(_FakeHistoryWorkflow.instances, [])


class DualExportTests(unittest.TestCase):
    def test_format_history_txt_line_matches_agent_style(self):
        record = HistoryRecord(
            conversation_type="personal",
            conversation_id="001",
            conversation_title="测试会话",
            sender_id="u1",
            sender_name="张三",
            sent_at=datetime(2026, 11, 23, 10, 50, tzinfo=LOCAL_ZONE),
            message_id="m1",
            message_type=0,
            text="你好",
        )
        self.assertEqual(
            format_history_txt_line(record),
            f"[{record.sent_at.isoformat()}] 张三: 你好\n",
        )

    def test_export_writes_ndjson_and_txt_together(self):
        record = HistoryRecord(
            conversation_type="personal",
            conversation_id="001",
            conversation_title="测试会话",
            sender_id="u1",
            sender_name="张三",
            sent_at=datetime(2026, 11, 23, 10, 50, tzinfo=LOCAL_ZONE),
            message_id="m1",
            message_type=0,
            text="你好",
        )
        page = HistoryPage(records=(record,), has_more=False, continuation_args={})
        ref = ConversationRef("personal", "001", "测试会话")
        instruction = ImportInstruction("001", "测试会话", "personal", DateRange(None, None))

        class FakeProvider:
            def __init__(self, *_args, **_kwargs):
                pass

            def query(self, *_args, **_kwargs):
                return page

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            workflow = HistoryExportWorkflow(account_root=None, home=Path(directory), output_fn=lambda _msg: None)
            with patch("history_export.workflow.EimCloudHistoryProvider", FakeProvider):
                workflow.export(
                    identity="identity",
                    conversations=[ref],
                    employees=[],
                    member_names={},
                    authentication={"deviceId": "d"},
                    matched=[(ref, instruction)],
                    output_root=output,
                )
            ndjson_path = output / "个人" / "测试会话__001.ndjson"
            txt_path = output / "个人" / "测试会话__001.txt"
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertTrue(ndjson_path.exists())
            self.assertTrue(txt_path.exists())
            self.assertIn('"message_id":"m1"', ndjson_path.read_text(encoding="utf-8"))
            self.assertEqual(
                txt_path.read_text(encoding="utf-8"),
                f"[{record.sent_at.isoformat()}] 张三: 你好\n",
            )
            self.assertEqual(summary["sessions"][0]["txt_file"], "个人/测试会话__001.txt")


if __name__ == "__main__":
    unittest.main()

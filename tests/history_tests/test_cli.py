import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from history.authentication import CloudAuthenticationService, CloudAuthenticationStore
from history.eim.models import ConversationRef
from history_export.xlsx import DateRange, ImportInstruction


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

    def test_non_interactive_mode_requires_explicit_plan(self):
        from history_export import cli

        with patch.object(cli, "HistoryExportWorkflow", _FakeHistoryWorkflow):
            result = cli.main(["--non-interactive"])

        self.assertEqual(result, 2)
        self.assertEqual(_FakeHistoryWorkflow.instances, [])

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


if __name__ == "__main__":
    unittest.main()

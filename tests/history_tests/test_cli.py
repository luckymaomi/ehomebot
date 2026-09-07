import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from history.authentication import CloudAuthenticationService, CloudAuthenticationStore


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


if __name__ == "__main__":
    unittest.main()

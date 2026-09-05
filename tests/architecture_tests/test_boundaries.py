import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.skills.capabilities import CapabilityRegistry
from ai.models.catalog import ModelCatalog
from ai.agent.service import AIService
from ai.providers.fake import FakeAIProvider
from app.application import build_application
from app.lifecycle import LifecycleState
from app.config.schema import AppConfig, RuntimeSettings
from app.config.loader import load_config
from app.config.models import default_models
from channels.fake import CallbackInboundSource
from core.contracts import ConversationKey, HistoryMessage
from history.feature import HistoryFeature, HistoryFilter
from history.providers import InMemoryHistoryProvider
from policy.config import PolicyConfig
from features.phrases import LoveDiaryProvider
from app.launcher import _session_stop_reason
from channels.eim.client import EimClient


class ArchitectureTests(unittest.TestCase):
    def test_packages_are_domain_declarations_only(self):
        root = Path(__file__).resolve().parents[2] / "src"
        expected = {"ai", "app", "channels", "core", "delivery", "features", "history", "observability", "policy", "scheduler"}
        self.assertTrue(all((root / name).is_dir() for name in expected))
        for path in root.rglob("__init__.py"):
            self.assertEqual(path.read_text(encoding="utf-8").strip(), "")

    def test_lifecycle_waits_for_channel_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(), models=ModelCatalog())
            app = build_application(config, inbound_source=CallbackInboundSource())
            app.start()
            self.assertEqual(app.lifecycle.state, LifecycleState.ONLINE)
            app.close()
            self.assertEqual(app.lifecycle.state, LifecycleState.STOPPED)

    def test_lifecycle_moves_online_after_channel_ready(self):
        class DeferredSource:
            def __init__(self):
                self.is_ready = False

            def subscribe(self, _handler):
                return None

            def online(self):
                return True

            def ready(self):
                return self.is_ready

            def close(self):
                return None

        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(), models=ModelCatalog())
            source = DeferredSource()
            app = build_application(config, inbound_source=source)
            app.start()
            self.assertEqual(app.lifecycle.state, LifecycleState.WAITING_FOR_EIM)
            source.is_ready = True
            self.assertEqual(app.refresh(), LifecycleState.ONLINE)
            app.close()

    def test_application_owns_exactly_one_channel_session_lifecycle(self):
        class ResidentSession:
            def __init__(self):
                self.start_count = 0
                self.close_count = 0

            def start(self):
                self.start_count += 1

            def close(self):
                self.close_count += 1

            def online(self):
                return True

            def ready(self):
                return True

            @property
            def stop_reason(self):
                return ""

        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(), models=ModelCatalog())
            session = ResidentSession()
            app = build_application(
                config,
                inbound_source=CallbackInboundSource(),
                channel_session=session,
            )
            app.start()
            app.close("收到终端停止信号")
            app.close("不应覆盖")

        self.assertEqual((session.start_count, session.close_count), (1, 1))
        self.assertEqual(app.lifecycle.state, LifecycleState.STOPPED)
        self.assertEqual(app.lifecycle.stop_reason, "收到终端停止信号")

    def test_production_channel_path_has_no_message_subprocess(self):
        root = Path(__file__).resolve().parents[2]
        stream = (root / "src" / "channels" / "eim" / "stream.py").read_text(encoding="utf-8")
        sender = (root / "src" / "channels" / "outbound" / "sender.py").read_text(encoding="utf-8")
        launcher = (root / "src" / "app" / "launcher.py").read_text(encoding="utf-8")

        self.assertNotIn("subprocess", stream)
        self.assertNotIn("listener.py", stream)
        self.assertNotIn("subprocess", sender)
        self.assertNotIn("protocol.py", sender)
        self.assertEqual(launcher.count("EimSession("), 1)

    def test_capability_registry_is_pluggable(self):
        registry = CapabilityRegistry()
        registry.register(type("Knowledge", (), {"name": "knowledge"})())
        self.assertEqual(registry.names(), ("knowledge",))

    def test_deepseek_catalog_uses_current_official_model_ids(self):
        models = default_models()
        self.assertEqual(models["deepseek-v4-flash"].model, "deepseek-v4-flash")
        self.assertEqual(models["deepseek-v4-pro"].model, "deepseek-v4-pro")
        self.assertEqual(models["deepseek-v4-flash-vision-exp"].model, "deepseek-v4-flash-vision-exp")

    def test_model_credentials_are_loaded_from_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"models":{"active_model":"siliconflow-deepseek","definitions":{"siliconflow-deepseek":{"api_key":"json-key"}}}}', encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.models.definitions["siliconflow-deepseek"].api_key, "json-key")

    def test_history_feature_filters_sender_and_time(self):
        key = ConversationKey("group", "g")
        now = datetime.now(timezone.utc)
        provider = InMemoryHistoryProvider([
            HistoryMessage(key, "old", "u1", "甲", "旧", now - timedelta(days=2)),
            HistoryMessage(key, "new", "u2", "乙", "新", now - timedelta(hours=1)),
        ])
        feature = HistoryFeature(provider)
        values = feature.query(HistoryFilter(key, sender_id="u2", start=now - timedelta(days=1), end=now))
        self.assertEqual([item.message_id for item in values], ["new"])

    def test_love_diary_provider_uses_plain_text_get(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return "测试情话".encode("utf-8")

        with patch("features.phrases.urllib.request.urlopen", return_value=Response()) as request:
            self.assertEqual(LoveDiaryProvider().fetch(), "测试情话")
            self.assertEqual(request.call_args.args[0].method, "GET")

    def test_session_health_maps_logout_restart_and_account_change_to_stop_reasons(self):
        initial = EimClient(100, Path("eIM.exe"), "8.16.020")
        directory = SimpleNamespace(identity=lambda: ("机器人", "account-1"))
        with patch("app.launcher.active_client", side_effect=OSError("logged out")):
            self.assertEqual(_session_stop_reason(initial.pid, "account-1", directory), "检测到南航 E 家已退出登录")
        with patch("app.launcher.active_client", return_value=EimClient(101, Path("eIM.exe"), "8.16.020")):
            self.assertEqual(_session_stop_reason(initial.pid, "account-1", directory), "检测到南航 E 家客户端已重新启动")
        changed = SimpleNamespace(identity=lambda: ("另一个账号", "account-2"))
        with patch("app.launcher.active_client", return_value=initial):
            self.assertEqual(_session_stop_reason(initial.pid, "account-1", changed), "检测到南航 E 家账号已切换")


if __name__ == "__main__":
    unittest.main()

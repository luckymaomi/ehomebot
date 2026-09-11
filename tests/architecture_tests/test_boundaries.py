import ast
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.models.catalog import ModelCatalog
from ai.agent.service import AIService
from ai.providers.fake import FakeAIProvider
from app.application import RuntimeApplication, build_application
from app.lifecycle import LifecycleState
from app.config.schema import AppConfig, RuntimeSettings
from app.config.loader import load_config
from app.config.models import default_models
from app.state.account import AccountWorkspace
from channels.fake import CallbackInboundSource
from core.contracts import ConversationKey
from policy.config import PolicyConfig
from features.tiangou import LoveDiaryProvider
from features.countdown_day import CountdownDayProvider
from features.food import FoodProvider
from features.kfc_thursday import KfcThursdayProvider
from app.launcher import (
    _retry_startup,
    _session_stop_reason,
    _wait_for_client_session,
    _wait_for_supported_client,
)
from channels.eim.client import EimClient
from channels.eim.identity import EimIdentity


class ArchitectureTests(unittest.TestCase):
    def test_eim_startup_retry_is_only_enter_after_failure(self):
        with patch("builtins.input", return_value=""), patch("builtins.print"):
            self.assertTrue(_retry_startup("E 家收发通道", "暂未 ready", interactive=True))
        with patch("builtins.input", return_value="q"), patch("builtins.print"):
            self.assertFalse(_retry_startup("E 家收发通道", "暂未 ready", interactive=True))
        with patch("builtins.print"):
            self.assertFalse(_retry_startup("E 家收发通道", "暂未 ready", interactive=False))

    def test_eim_client_detection_retries_after_version_failure(self):
        clients = [
            EimClient(1, Path("eIM.exe"), "8.15.000"),
            EimClient(2, Path("eIM.exe"), "8.16.020"),
        ]
        with patch("app.launcher.detect_client", side_effect=clients), patch("builtins.input", return_value=""), patch("builtins.print"):
            result = _wait_for_supported_client(interactive=True)
        self.assertEqual(result.pid, 2)

    def test_eim_session_detection_accepts_a_generic_window_title(self):
        clients = [EimClient(1, Path("eIM.exe"), "8.16.020", window_title="南航e家")]
        with patch("app.launcher.detect_client", side_effect=clients), patch("builtins.input", return_value=""), patch("builtins.print"):
            process = _wait_for_supported_client(interactive=True)
            logged_in = _wait_for_client_session(process, interactive=True)
        self.assertEqual(process.pid, 1)
        self.assertEqual(logged_in.pid, 1)
        self.assertTrue(logged_in.logged_in)

    def test_cloud_authentication_path_is_isolated_by_eim_session(self):
        workspace = AccountWorkspace("account", "账号", Path(".ehomebot") / "accounts" / "account")
        first = workspace.cloud_authentication_path("session-one")
        second = workspace.cloud_authentication_path("session-two")
        self.assertNotEqual(first, second)
        self.assertEqual(first.parts[-3:], ("sessions", "session-one", "cloud-authentication.json"))

    def test_root_page_is_self_contained(self):
        root = Path(__file__).resolve().parents[2]
        page = (root / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('href="./styles.css"', page)
        self.assertNotIn('src="./app.js"', page)
        self.assertIn("<style>", page)
        self.assertIn("<script>", page)
        self.assertFalse((root / "styles.css").exists())
        self.assertFalse((root / "app.js").exists())

    def test_packages_are_domain_declarations_only(self):
        root = Path(__file__).resolve().parents[2] / "src"
        expected = {"ai", "app", "channels", "core", "delivery", "features", "history", "observability", "policy"}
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
                self.subscribe_count = 0

            def subscribe(self, _handler):
                self.subscribe_count += 1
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
            self.assertEqual(source.subscribe_count, 0)
            source.is_ready = True
            self.assertEqual(app.refresh(), LifecycleState.ONLINE)
            self.assertEqual(source.subscribe_count, 1)
            app.close()

    def test_explicit_start_gate_delays_runtime_subscription(self):
        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(), models=ModelCatalog())
            source = CallbackInboundSource()
            app = build_application(config, inbound_source=source)
            app.start(activate=False)
            self.assertIsNone(source.handler)
            self.assertEqual(app.lifecycle.state, LifecycleState.WAITING_FOR_EIM)
            self.assertEqual(app.refresh(), LifecycleState.WAITING_FOR_EIM)
            self.assertIsNone(source.handler)
            self.assertTrue(app.activate())
            self.assertIsNotNone(source.handler)
            self.assertEqual(app.lifecycle.state, LifecycleState.ONLINE)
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

    def test_shutdown_stops_new_events_before_detaching_the_resident_session(self):
        events = []

        class Runtime:
            def cancel_active(self):
                events.append("cancel-active")

            def close(self):
                events.append("runtime-close")

        class Source:
            def close(self):
                events.append("source-close")

        class Session:
            def close(self):
                events.append("session-close")

        application = RuntimeApplication(Runtime(), Source(), Session())
        application.close("收到终端停止信号")

        self.assertEqual(
            events,
            ["cancel-active", "source-close", "session-close", "runtime-close"],
        )
        self.assertEqual(application.lifecycle.state, LifecycleState.STOPPED)
        self.assertEqual(application.lifecycle.stop_reason, "收到终端停止信号")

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

    def test_entertainment_sources_are_independent_and_legacy_phrase_api_is_removed(self):
        root = Path(__file__).resolve().parents[2] / "src"
        feature_root = root / "features"
        provider_modules = {"features.tiangou", "features.countdown_day", "features.food", "features.kfc_thursday"}

        for module in provider_modules:
            path = root / Path(*module.split(".")).with_suffix(".py")
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imports = {
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module is not None
            }
            imports.update(
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            )
            self.assertFalse(provider_modules.intersection(imports), module)

        self.assertFalse((feature_root / "phrases.py").exists())
        product_source = "\n".join(path.read_text(encoding="utf-8") for path in root.rglob("*.py"))
        for legacy_name in ("features.phrases", "phrase_provider", "phrase_keywords"):
            self.assertNotIn(legacy_name, product_source)

    def test_default_catalog_uses_vendor_level_model_ids(self):
        models = default_models()
        self.assertEqual(set(models), {"siliconflow", "zhipu", "deepseek", "xfai"})
        self.assertEqual(models["siliconflow"].provider, "siliconflow")
        self.assertEqual(models["zhipu"].provider, "zhipu")
        self.assertEqual(models["deepseek"].provider, "deepseek")
        self.assertEqual(models["xfai"].provider, "xfai")

    def test_model_credentials_are_loaded_from_toml(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "settings.toml"
            path.write_text('[features]\nai_enabled = true\n', encoding="utf-8")
            (root / "models.toml").write_text(
                'active_model = "siliconflow"\n\n[definitions.siliconflow]\napi_key = "toml-key"\n',
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.models.definitions["siliconflow"].api_key, "toml-key")

    def test_ai_execution_mode_is_loaded_and_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "settings.toml"
            path.write_text("[ai]\nexecution_mode = \"agent\"\n", encoding="utf-8")
            (root / "models.toml").write_text(
                'active_model = "siliconflow"\n',
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.runtime.ai_execution_mode, "agent")

            path.write_text(
                '[ai]\nexecution_mode = "unsupported"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "ai.execution_mode"):
                load_config(path)

    def test_settings_and_model_configuration_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "settings.toml").write_text(
                '[history]\nrecent_history_messages = 0\n\n[prompt]\npersonality = "温和"\n',
                encoding="utf-8",
            )
            (root / "models.toml").write_text(
                'active_model = "siliconflow"\n\n[definitions.siliconflow]\napi_key = "toml-key"\n',
                encoding="utf-8",
            )
            config = load_config(root / "settings.toml")
            self.assertEqual(config.runtime.recent_history_messages, 0)
            self.assertEqual(config.models.prompt.personality, "温和")
            self.assertEqual(config.models.definitions["siliconflow"].api_key, "toml-key")

    def test_cloud_history_feature_settings_are_loaded_with_safe_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.toml"
            path.write_text(
                '[features]\nanti_recall_enabled = true\nuniversal_query_enabled = false\n\n[entertainment]\ntimeout_seconds = 37\n\n[history]\ngroup_stats_days = 30\n',
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertTrue(config.runtime.anti_recall_enabled)
            self.assertFalse(config.runtime.universal_query_enabled)
            self.assertEqual(config.runtime.group_stats_days, 30)
            self.assertFalse(config.runtime.history_enabled)
            self.assertTrue(config.runtime.entertainment_enabled)
            self.assertEqual(config.runtime.entertainment_timeout_seconds, 37)
            self.assertEqual(
                config.runtime.anti_recall_notice,
                "检测到 {sender} 撤回了一条消息，内容为：{source_text}。撤回无效，已截图保存",
            )

            path.write_text(
                '[features]\nanti_recall_enabled = false\nhistory_enabled = true\nentertainment_enabled = false\nuniversal_query_enabled = true\n',
                encoding="utf-8",
            )
            toggled = load_config(path)
            self.assertTrue(toggled.runtime.history_enabled)
            self.assertTrue(toggled.runtime.universal_query_enabled)
            self.assertFalse(toggled.runtime.entertainment_enabled)

            path.write_text('[history]\ngroup_stats_days = 999\n', encoding="utf-8")
            defaults = load_config(path)
            self.assertTrue(defaults.runtime.anti_recall_enabled)
            self.assertEqual(defaults.runtime.group_stats_days, 180)

            path.write_text(
                '[messages]\nanti_recall_notice = "{sender}：{source_text}"\n',
                encoding="utf-8",
            )
            customized = load_config(path)
            self.assertEqual(customized.runtime.anti_recall_notice, "{sender}：{source_text}")

            path.write_text(
                '[messages]\nanti_recall_notice = "{unknown}"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "anti_recall_notice"):
                load_config(path)

    def test_configuration_examples_are_same_level_and_templates_are_removed(self):
        root = Path(__file__).resolve().parents[2] / "config"
        self.assertTrue((root / "settings.toml.example").is_file())
        self.assertTrue((root / "models.toml.example").is_file())
        self.assertTrue((root / "allowlist.toml.example").is_file())
        runtime_root = Path(__file__).resolve().parents[2] / ".ehomebot"
        self.assertFalse((runtime_root / "settings.toml.example").exists())
        self.assertFalse((runtime_root / "models.toml.example").exists())
        self.assertFalse((runtime_root / "allowlist.toml.example").exists())

    def test_ai_reply_prefix_is_loaded_from_toml(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.toml"
            path.write_text(
                '[messages]\nai_reply_prefix = "本条消息来自自动回复"\n',
                encoding="utf-8",
            )
            config = load_config(path)
            self.assertEqual(config.runtime.ai_reply_prefix, "本条消息来自自动回复")

    def test_ai_progress_messages_and_skill_names_are_loaded_from_toml(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.toml"
            path.write_text(
                '[messages]\n'
                'ai_thinking_notice = "收到，正在思考。"\n'
                'skill_loading_notice = "正在加载skill：{skill}"\n'
                '[messages.skill_names]\n'
                'flight-manual = "《飞行技术管理手册》和《飞行人员训练大纲》"\n',
                encoding="utf-8",
            )
            config = load_config(path)

        self.assertEqual(config.runtime.ai_thinking_notice, "收到，正在思考。")
        self.assertEqual(config.runtime.skill_loading_notice, "正在加载skill：{skill}")
        self.assertEqual(
            config.runtime.skill_display_names,
            {"flight-manual": "《飞行技术管理手册》和《飞行人员训练大纲》"},
        )

    def test_love_diary_provider_uses_xxapi_json_get(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return '{"code":200,"data":"测试舔狗日记"}'.encode("utf-8")

        with patch("features.tiangou.urllib.request.urlopen", return_value=Response()) as request:
            self.assertEqual(LoveDiaryProvider().fetch(), "测试舔狗日记")
            self.assertEqual(request.call_args.args[0].method, "GET")
            self.assertEqual(request.call_args.args[0].full_url, "https://v2.xxapi.cn/api/dog")

    def test_food_provider_uses_food_json_field(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return '{"code":200,"food":"测试美食"}'.encode("utf-8")

        with patch("features.food.urllib.request.urlopen", return_value=Response()) as request:
            self.assertEqual(FoodProvider().fetch(), "测试美食")
            self.assertEqual(request.call_args.args[0].method, "GET")
            self.assertEqual(request.call_args.args[0].full_url, "https://api.pearapi.ai/api/today/food.php")

    def test_countdown_day_provider_normalizes_the_real_array_response(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return '{"code":200,"data":["教师节 5天","中秋节 20天"]}'.encode("utf-8")

        with patch("features.countdown_day.urllib.request.urlopen", return_value=Response()) as request:
            self.assertEqual(CountdownDayProvider().fetch(), "教师节 5天\n中秋节 20天")
            self.assertEqual(request.call_args.args[0].method, "GET")

    def test_kfc_provider_accepts_the_real_success_code_and_text_field(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return '{"code":200,"text":"疯狂星期四文案"}'.encode("utf-8")

        with patch("features.kfc_thursday.urllib.request.urlopen", return_value=Response()) as request:
            self.assertEqual(KfcThursdayProvider().fetch(), "疯狂星期四文案")
            self.assertEqual(request.call_args.args[0].full_url, "https://api.pearapi.ai/api/kfc?type=json")

    def test_session_health_uses_process_signal_without_periodic_database_identity_reads(self):
        initial = EimClient(100, Path("eIM.exe"), "8.16.020")
        with patch("app.launcher.active_client", side_effect=OSError("logged out")):
            self.assertEqual(_session_stop_reason(initial.pid), "检测到南航 E 家已退出登录")
        with patch("app.launcher.active_client", return_value=EimClient(101, Path("eIM.exe"), "8.16.020")):
            self.assertEqual(_session_stop_reason(initial.pid), "检测到南航 E 家客户端已重新启动")
        with patch("app.launcher.active_client", return_value=initial):
            self.assertEqual(_session_stop_reason(initial.pid), "")

    def test_eim_identity_keeps_workspace_and_protocol_user_ids_distinct(self):
        identity = EimIdentity("workspace-295494", "protocol-42", "机器人")
        self.assertEqual(identity.workspace_id, "workspace-295494")
        self.assertEqual(identity.protocol_user_id, "protocol-42")


if __name__ == "__main__":
    unittest.main()

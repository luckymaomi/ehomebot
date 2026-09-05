import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.config.loader import load_config
from app.state.account import AccountStore
from core.contracts import ConversationKey
from scheduler.service import Scheduler


class AccountStateTests(unittest.TestCase):
    def test_each_login_account_owns_profile_allowlist_and_outbox(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "settings.json").write_text(
                '{"models":{"active_model":"siliconflow-deepseek","definitions":{}}}',
                encoding="utf-8",
            )
            store = AccountStore(home)
            first = store.bind("1001", "账号一", client_version="8.16.020")
            second = store.bind("1002", "账号二", client_version="8.16.020")
            first.allowlist_path.write_text('{"personal":[{"id":"p1","enabled":true}]}', encoding="utf-8")
            second.allowlist_path.write_text('{"personal":[{"id":"p2","enabled":true}]}', encoding="utf-8")

            first_config = load_config(home=home, account_id="1001")
            second_config = load_config(home=home, account_id="1002")
            profile = json.loads(first.profile_path.read_text(encoding="utf-8"))

            self.assertEqual(profile["account_name"], "账号一")
            self.assertEqual(first_config.policy.personal_ids, frozenset({"p1"}))
            self.assertEqual(second_config.policy.personal_ids, frozenset({"p2"}))
            self.assertEqual(first_config.database_path, first.database_path)
            self.assertEqual(second_config.database_path, second.database_path)

    def test_each_account_owns_a_durable_schedule_table(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "settings.json").write_text(
                '{"models":{"active_model":"siliconflow-deepseek","definitions":{}}}',
                encoding="utf-8",
            )
            store = AccountStore(home)
            first = store.bind("1001", "账号一", client_version="8.16.020")
            second = store.bind("1002", "账号二", client_version="8.16.020")
            key = ConversationKey("personal", "p1")
            scheduler = Scheduler(first.database_path)
            task = scheduler.create(
                key,
                name="提交报告",
                reminder_text="记得提交报告",
                schedule_type="once",
                run_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            scheduler.close()

            restored = Scheduler(first.database_path)
            isolated = Scheduler(second.database_path)
            self.assertEqual(restored.list(key)[0].task_id, task.task_id)
            self.assertEqual(isolated.list(key), ())
            restored.close()
            isolated.close()


if __name__ == "__main__":
    unittest.main()

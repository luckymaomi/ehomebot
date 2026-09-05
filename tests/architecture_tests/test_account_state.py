import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.config.loader import load_config
from app.state.account import AccountStore
from app.schedule_setup import build_scheduler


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

    def test_scheduler_configuration_builds_an_explicit_job(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "settings.json").write_text(json.dumps({
                "models": {"active_model": "siliconflow-deepseek", "definitions": {}},
                "scheduler": {"jobs": [{
                    "id": "daily",
                    "conversation_type": "group",
                    "conversation_id": "g1",
                    "text": "每日提醒",
                    "run_at": "2026-09-06T09:00:00+08:00",
                    "repeat_seconds": 86400,
                    "enabled": True,
                }]},
            }, ensure_ascii=False), encoding="utf-8")
            scheduler = build_scheduler(load_config(home=home).scheduler)
            job = scheduler.list()[0]
            self.assertEqual(job.job_id, "daily")
            self.assertEqual(job.conversation.conversation_id, "g1")
            self.assertEqual(job.repeat_seconds, 86400)


if __name__ == "__main__":
    unittest.main()

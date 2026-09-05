import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.contracts import ConversationKey
from scheduler.service import Scheduler, calculate_next_run


class SchedulerServiceTests(unittest.TestCase):
    def test_task_persists_across_service_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runtime.sqlite3"
            key = ConversationKey("personal", "p")
            now = datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)
            scheduler = Scheduler(database)
            created = scheduler.create(
                key,
                name="提交报告",
                reminder_text="记得提交报告",
                schedule_type="once",
                run_at=now + timedelta(hours=1),
                now=now,
            )
            scheduler.close()

            restored = Scheduler(database)
            loaded = restored.list(key)[0]
            self.assertEqual(loaded.task_id, created.task_id)
            self.assertEqual(loaded.reminder_text, "记得提交报告")
            restored.close()

    def test_daily_schedule_uses_iana_timezone(self):
        now = datetime(2026, 9, 5, 8, 0, tzinfo=timezone.utc)
        next_run = calculate_next_run(
            "daily",
            now,
            daily_time="17:00",
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual(next_run, datetime(2026, 9, 5, 9, 0, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "时区"):
            calculate_next_run("daily", now, daily_time="17:00", timezone_name="Mars/Olympus")
        with self.assertRaisesRegex(ValueError, "日程类型"):
            calculate_next_run("weekly", now)

    def test_interval_skips_missed_runs_and_advances_to_future(self):
        current = [datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)]
        scheduler = Scheduler(clock=lambda: current[0])
        key = ConversationKey("personal", "p")
        task = scheduler.create(
            key,
            name="喝水",
            reminder_text="该喝水了",
            schedule_type="interval",
            interval_minutes=1,
            now=current[0],
        )
        current[0] += timedelta(minutes=5)
        claimed = scheduler.claim_due()
        loaded = scheduler.repository.load_task(task.task_id)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(loaded.next_run_at, current[0] + timedelta(minutes=1))
        scheduler.close()

    def test_one_deadline_creates_one_trigger_across_contenders(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runtime.sqlite3"
            now = datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)
            key = ConversationKey("personal", "p")
            first = Scheduler(database, clock=lambda: now)
            first.create(
                key,
                name="唯一提醒",
                reminder_text="只发送一次",
                schedule_type="once",
                run_at=now,
                now=now,
            )
            second = Scheduler(database, clock=lambda: now)
            claimed = first.claim_due() + second.claim_due()
            self.assertEqual(len(claimed), 1)
            self.assertEqual(len(first.repository.list_triggers()), 1)
            first.close()
            second.close()


if __name__ == "__main__":
    unittest.main()

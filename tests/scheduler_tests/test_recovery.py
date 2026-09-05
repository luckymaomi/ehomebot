import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ai.models.catalog import ModelCatalog
from app.config.schema import AppConfig, RuntimeSettings
from channels.fake import CallbackOutboundSender
from core.contracts import ConversationKey
from core.errors import DeliveryError
from core.runtime import BotRuntime
from policy.config import PolicyConfig
from scheduler.service import Scheduler


class SchedulerRecoveryTests(unittest.TestCase):
    def test_pending_trigger_recovers_to_one_outbox_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runtime.sqlite3"
            now = datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)
            key = ConversationKey("personal", "p")
            interrupted = Scheduler(database, clock=lambda: now)
            interrupted.create(
                key,
                name="恢复提醒",
                reminder_text="恢复后发送",
                schedule_type="once",
                run_at=now,
                now=now,
            )
            interrupted.claim_due()
            self.assertEqual(len(interrupted.pending_triggers()), 1)
            interrupted.close()

            sender = CallbackOutboundSender()
            config = AppConfig(
                runtime=RuntimeSettings(database_path=database),
                policy=PolicyConfig(),
                models=ModelCatalog(definitions={}, active_model="fake"),
            )
            runtime = BotRuntime(
                config,
                sender=sender,
                scheduler=Scheduler(database, clock=lambda: now),
            )
            self.assertEqual(len(runtime.run_scheduled()), 1)
            self.assertEqual(runtime.run_scheduled(), [])
            self.assertEqual([request.text for request in sender.requests], ["EHOMEBOT 定时任务（p）：恢复后发送"])
            self.assertEqual(runtime.delivery.list_deliveries()[0]["scheduled"], 1)
            self.assertEqual(runtime.scheduler.repository.list_triggers()[0].status, "enqueued")
            runtime.close()

    def test_scheduled_delivery_failure_stays_in_outbox_for_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "runtime.sqlite3"
            now = datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)
            key = ConversationKey("personal", "p")
            attempts = {"count": 0}

            def fail_once(_request):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise DeliveryError("temporary", "临时发送失败", retryable=True)
                return "remote-message"

            config = AppConfig(
                runtime=RuntimeSettings(
                    database_path=database,
                    retry_base_seconds=0,
                    max_attempts=2,
                ),
                policy=PolicyConfig(),
                models=ModelCatalog(definitions={}, active_model="fake"),
            )
            scheduler = Scheduler(database, clock=lambda: now)
            scheduler.create(
                key,
                name="重试提醒",
                reminder_text="发送失败后重试",
                schedule_type="once",
                run_at=now,
                now=now,
            )
            sender = CallbackOutboundSender(fail_once)
            runtime = BotRuntime(config, sender=sender, scheduler=scheduler)
            self.assertEqual(len(runtime.run_scheduled()), 1)
            self.assertEqual(runtime.delivery.list_deliveries()[0]["status"], "queued")
            settled = runtime.flush()
            self.assertEqual(settled[0].status, "sent")
            self.assertEqual(runtime.delivery.list_deliveries()[0]["status"], "sent")
            runtime.close()


if __name__ == "__main__":
    unittest.main()

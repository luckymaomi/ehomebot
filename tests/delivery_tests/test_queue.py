import tempfile
import unittest
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from core.contracts import ConversationKey
from delivery.queue import DeliveryQueue, split_reply


class DeliveryTests(unittest.TestCase):
    def test_retry_and_restart_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "outbox.db"
            queue = DeliveryQueue(db, max_attempts=2, retry_base_seconds=0)
            key = ConversationKey("personal", "p")
            queue.enqueue_text(key, "x" * 220, source_message_id="m", max_chars=100)
            attempts = {"count": 0}

            def fail_once(request):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise RuntimeError("temporary")
                return {"remote": request.delivery_id}

            sender = CallbackOutboundSender(fail_once)
            first = queue.flush(sender)
            self.assertEqual(first[0].status, "retrying")
            second = queue.flush(sender)
            self.assertTrue(all(item.status == "sent" for item in second))
            queue.close()
            restarted = DeliveryQueue(db, max_attempts=2, retry_base_seconds=0)
            self.assertEqual(restarted.pending(), [])
            restarted.close()

    def test_split_reply_preserves_content(self):
        value = "第一段\n" + "字" * 250
        chunks = split_reply(value, 100)
        self.assertGreater(len(chunks), 2)
        self.assertEqual("".join(chunks).replace("\n", ""), value.replace("\n", ""))

    def test_split_reply_prefers_sentence_and_whitespace_boundaries(self):
        value = "第一句很长很长很长很长很长很长很长很长很长。第二句继续说明细节。"
        chunks = split_reply(value, 100)
        self.assertEqual("".join(chunks), value)
        self.assertTrue(chunks[0].endswith("。"))

        spaced = "word " * 40
        spaced_chunks = split_reply(spaced, 100)
        self.assertEqual("".join(spaced_chunks), spaced.strip())
        self.assertFalse(any(chunk.endswith("wo") for chunk in spaced_chunks))

    def test_restart_recovers_a_delivery_interrupted_while_sending(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "outbox.db"
            key = ConversationKey("personal", "p")
            queue = DeliveryQueue(db, retry_base_seconds=0)
            delivery_id = queue.enqueue_text(key, "待恢复", source_message_id="recover")[0]
            queue.close()
            connection = sqlite3.connect(db)
            connection.execute("UPDATE deliveries SET status='sending' WHERE delivery_id=?", (delivery_id,))
            connection.commit()
            connection.close()

            restarted = DeliveryQueue(db, retry_base_seconds=0)
            try:
                self.assertEqual([row["delivery_id"] for row in restarted.pending()], [delivery_id])
            finally:
                restarted.close()

    def test_backlog_clear_removes_all_queued_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            queue = DeliveryQueue(Path(directory) / "outbox.db")
            key = ConversationKey("personal", "p")
            queue.enqueue_text(key, "第一条积压", source_message_id="first")
            queue.enqueue_text(key, "第二条积压", source_message_id="second")
            self.assertEqual(len(queue.backlog()), 2)
            self.assertEqual(queue.clear_backlog(), 2)
            self.assertEqual(queue.list_deliveries(), [])
            queue.close()

    def test_opening_the_outbox_removes_retired_scheduler_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "outbox.db"
            connection = sqlite3.connect(database)
            connection.executescript("""
            CREATE TABLE deliveries(delivery_id TEXT PRIMARY KEY, conversation_key TEXT NOT NULL, source_message_id TEXT, text TEXT NOT NULL, chunk_index INTEGER NOT NULL, chunk_count INTEGER NOT NULL, scheduled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL, remote_message_id TEXT, error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE scheduled_tasks(task_id TEXT PRIMARY KEY);
            CREATE TABLE scheduled_triggers(trigger_id TEXT PRIMARY KEY);
            INSERT INTO deliveries VALUES('reply','personal:p','m','保留',0,1,0,'queued',0,0,NULL,NULL,0,0);
            INSERT INTO deliveries VALUES('retired','personal:p','m','删除',0,1,1,'queued',0,0,NULL,NULL,0,0);
            """)
            connection.commit()
            connection.close()

            queue = DeliveryQueue(database)
            columns = {row["name"] for row in queue._db.execute("PRAGMA table_info(deliveries)")}
            tables = {row["name"] for row in queue._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("scheduled", columns)
            self.assertNotIn("scheduled_tasks", tables)
            self.assertNotIn("scheduled_triggers", tables)
            self.assertEqual([row["delivery_id"] for row in queue.list_deliveries()], ["reply"])
            queue.close()


if __name__ == "__main__":
    unittest.main()

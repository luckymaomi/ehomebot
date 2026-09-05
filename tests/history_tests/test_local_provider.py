import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.contracts import ConversationKey
from history.eim.models import LOCAL_ZONE
from history.eim.provider import EimLocalHistoryProvider


def connect_plain(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


class LocalHistoryProviderTests(unittest.TestCase):
    def test_reads_text_and_direction_from_local_snapshot_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            account = base / "account"
            (account / "db").mkdir(parents=True)
            (base / "userdb").mkdir()
            message = connect_plain(account / "db" / "msg.db")
            contact = connect_plain(account / "db" / "contact.db")
            user = connect_plain(base / "userdb" / "user.db")
            now = int(datetime.now(LOCAL_ZONE).timestamp())
            message.execute("CREATE TABLE t_msg_records(msgid_, sid_, sessionType, msgType, msgTime, senderID, searchText, msgContent)")
            message.executemany(
                "INSERT INTO t_msg_records VALUES(?,?,?,?,?,?,?,?)",
                [("1", "p", 0, 0, now - 10, "u", "旧消息", "[]"), ("2", "p", 0, 0, now, "bot", "", '[{"content":"我的回复"}]')],
            )
            contact.execute("CREATE TABLE t_emps(eid_, name)")
            contact.execute("CREATE TABLE t_session_emp(sid_, eid_, nick_name)")
            contact.executemany("INSERT INTO t_emps VALUES(?,?)", [("u", "联系人"), ("bot", "机器人")])
            user.execute("CREATE TABLE t_login_user(eid_, timestamp)")
            user.execute("INSERT INTO t_login_user VALUES(?,?)", ("bot", now))
            message.commit(); contact.commit(); user.commit()
            message.close(); contact.close(); user.close()

            provider = EimLocalHistoryProvider(account, connector=connect_plain)
            values = provider.load_recent(ConversationKey("personal", "p"), 10)
            self.assertEqual([item.text for item in values], ["旧消息", "我的回复"])
            self.assertEqual([item.role for item in values], ["user", "assistant"])
            ranged = provider.load_range(
                ConversationKey("personal", "p"),
                datetime.fromtimestamp(now - 5, LOCAL_ZONE),
                datetime.fromtimestamp(now + 5, LOCAL_ZONE),
            )
            self.assertEqual([item.message_id for item in ranged], ["2"])


if __name__ == "__main__":
    unittest.main()

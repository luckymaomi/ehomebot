import json
import tomllib
import tomli_w
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.config.allowlist import export_conversations
from app.config.loader import load_config


class AllowlistTests(unittest.TestCase):
    def test_export_merges_names_and_preserves_manual_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "allowlist.toml"
            path.write_text(tomli_w.dumps({
                "personal": [{"id": "p1", "name": "旧名", "enabled": True, "note": "保留备注"}],
                "groups": [],
            }, ensure_ascii=False), encoding="utf-8")
            refs = [
                SimpleNamespace(conversation_type="personal", conversation_id="p1", conversation_title="刘玉琨"),
                SimpleNamespace(conversation_type="group", conversation_id="g1", conversation_title="测试群"),
            ]
            output, personal_count, group_count = export_conversations(path, refs)
            with output.open("rb") as stream:
                raw = tomllib.load(stream)
            self.assertEqual((personal_count, group_count), (1, 1))
            self.assertEqual(set(raw), {"personal", "groups"})
            self.assertEqual(raw["personal"][0]["name"], "刘玉琨")
            self.assertTrue(raw["personal"][0]["enabled"])
            self.assertEqual(raw["personal"][0]["note"], "保留备注")
            self.assertFalse(raw["groups"][0]["enabled"])

    def test_loader_reads_allowlist_from_separate_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "ehomebot.toml").write_text('[features]\nai_enabled = true\n', encoding="utf-8")
            account_root = root / "accounts" / "1001"
            account_root.mkdir(parents=True)
            (account_root / "allowlist.toml").write_text(tomli_w.dumps({
                "personal": [{"id": "p1", "name": "刘玉琨", "enabled": True}],
                "groups": [{"id": "g1", "name": "测试群", "enabled": False}],
            }, ensure_ascii=False), encoding="utf-8")
            config = load_config(root / "ehomebot.toml", home=root, account_id="1001")
            self.assertEqual(config.policy.personal_ids, frozenset({"p1"}))
            self.assertEqual(config.policy.group_ids, frozenset())


if __name__ == "__main__":
    unittest.main()

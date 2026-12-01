"""Offline CAXA fixture bridge contract."""

from __future__ import annotations

import json
import os
import unittest

import _support
from caxa.fixture_bridge import FixtureBridge


class FixtureBridgeTests(unittest.TestCase):
    def make_snapshot(self, root):
        snapshot = os.path.join(root, "snapshot")
        os.makedirs(os.path.join(snapshot, "templates"))
        files = {
            "product-folders.jsonl": [
                {"object_id": 1, "name": "通用件", "path": "通用件"}
            ],
            "products.jsonl": [
                {
                    "object_id": 10,
                    "identity": "01",
                    "name": "通用件",
                    "folder_paths": ["通用件"],
                }
            ],
            "product-part-links.jsonl": [
                {"link_id": 1, "product_id": 10, "part_id": 100}
            ],
            "parts.jsonl": [
                {
                    "object_id": 100,
                    "identity": "SYN.01.ROOT",
                    "name": "合成总装",
                    "class_id": 1019,
                },
                {
                    "object_id": 101,
                    "identity": "SYN.01.P01",
                    "name": "合成子件",
                    "class_id": 1019,
                },
            ],
            "part-part-links.jsonl": [
                {
                    "link_id": 2,
                    "parent_id": 100,
                    "child_id": 101,
                    "reference": False,
                }
            ],
            "documents.jsonl": [
                {
                    "object_id": 200,
                    "part_id": 100,
                    "class_id": 1002,
                    "class_name": "Drawing",
                    "name": "SYN.01.ROOT 合成图纸.pdf",
                    "file_name": "SYN.01.ROOT 合成图纸.pdf",
                    "file_type": "PDF",
                    "file_state": "设计",
                    "creator": "夹具用户A",
                    "creation_date": "2025-01-01",
                    "iterator_no": "a.1",
                    "template_file": "templates/drawing.pdf",
                }
            ],
            "drawing-history.jsonl": [
                {
                    "object_id": 300,
                    "drawing_id": 200,
                    "iterator_no": "a.1",
                    "creator": "夹具用户A",
                    "creation_date": "2025-01-01",
                    "description": "",
                    "file_type": "PDF",
                    "template_file": "templates/drawing.pdf",
                    "file_name": "SYN.01.ROOT 合成图纸.pdf",
                }
            ],
            "workflows.jsonl": [
                {
                    "process_instance_id": 400,
                    "document_id": 200,
                    "state": "2",
                    "creator": "夹具用户A",
                    "creation_date": "2025-01-01",
                    "description": "合成流程",
                    "template_id": "1",
                }
            ],
        }
        for name, rows in files.items():
            with open(os.path.join(snapshot, name), "w", encoding="utf-8") as stream:
                for row in rows:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        with open(
            os.path.join(snapshot, "templates", "drawing.pdf"),
            "wb",
        ) as stream:
            stream.write(b"%PDF-1.4 synthetic")
        with open(os.path.join(snapshot, "manifest.json"), "w", encoding="utf-8") as stream:
            json.dump({"schema_version": 1}, stream)
        for name, value in (
            ("class-info.json", {"classes": []}),
            ("class-attributes.json", {"1002": ["name"]}),
        ):
            with open(os.path.join(snapshot, name), "w", encoding="utf-8") as stream:
                json.dump(value, stream)
        return snapshot

    def test_query_navigation_documents_history_and_workflows(self):
        with _support.temp_dir("fixture_bridge_") as root:
            bridge = FixtureBridge(self.make_snapshot(root))
            bridge.login()
            parts = bridge.call({"cmd": "query_parts", "keyword": "SYN.01"})
            self.assertEqual(len(parts["items"]), 2)
            navigation = bridge.call(
                {
                    "cmd": "query_part_navigation",
                    "identity": "SYN.01.ROOT",
                }
            )
            self.assertEqual(navigation["part"]["object_id"], 100)
            self.assertEqual(navigation["children"][0]["child_id"], 101)
            child_page = bridge.call(
                {
                    "cmd": "part_children_page",
                    "part_id": 100,
                    "start": 0,
                    "limit": 20,
                }
            )
            self.assertEqual(child_page["children"][0]["child_id"], 101)
            self.assertFalse(child_page["has_more"])
            self.assertIsInstance(child_page["children"][0]["quantity"], str)
            self.assertNotIn("has_children", child_page["children"][0])
            self.assertNotIn("serial_no", child_page["children"][0])
            child_sql = bridge.call(
                {
                    "cmd": "part_children_sql",
                    "part_id": 100,
                }
            )
            self.assertEqual(child_sql["children"][0]["child_id"], 101)
            self.assertIn("has_children", child_sql["children"][0])
            self.assertIn("serial_no", child_sql["children"][0])
            self.assertFalse(child_sql["children"][0]["has_children"])
            self.assertEqual(child_sql["source"], "fixture_readonly")
            missing_sql = bridge.call(
                {"cmd": "part_children_sql", "part_id": 999999}
            )
            self.assertEqual(missing_sql["children"], [])
            self.assertEqual(missing_sql["count"], 0)
            documents = bridge.call(
                {"cmd": "query_part_documents", "part_id": 100}
            )
            self.assertEqual(len(documents["documents"]), 1)
            history = bridge.call(
                {
                    "cmd": "drawing_history",
                    "part_id": 100,
                    "drawing_id": 200,
                }
            )
            self.assertEqual(len(history["history"]), 1)
            workflows = bridge.call(
                {
                    "cmd": "drawing_workflows",
                    "class_id": 1002,
                    "object_id": 200,
                }
            )
            self.assertEqual(workflows["items"][0]["template_id"], "1")
            self.assertTrue(bridge.ensure_plm_com_registration()["registered"])
            bridge.ensure_logged_in()
            bridge.abort()
            from caxa.bridge import CaxaError
            with self.assertRaises(CaxaError) as caught:
                bridge.call({"cmd": "query_parts", "keyword": "SYN"})
            self.assertTrue(caught.exception.cancelled)


if __name__ == "__main__":
    unittest.main()

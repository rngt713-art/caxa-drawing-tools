"""Offline CAXA fixture bridge contract."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

import _support
from caxa.fixture_bridge import FixtureBridge
from caxa.uploader import CaxaUploader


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

    def make_draw_no_fallback_snapshot(self, root):
        snapshot = Path(root) / "draw_no_fallback"
        snapshot.mkdir()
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
                {"link_id": 1, "product_id": 10, "part_id": 44305}
            ],
            "parts.jsonl": [
                {
                    "object_id": 44305,
                    "identity": "01.21.01.SFD2-17",
                    "name": "防爆箱主体",
                    "class_id": 1019,
                }
            ],
            "part-part-links.jsonl": [],
            "documents.jsonl": [
                {
                    "object_id": 35759,
                    "part_id": 44305,
                    "class_id": 1002,
                    "class_name": "Drawing",
                    "draw_no": "",
                    "drawno": "01.21.01.SFD2-17",
                    "name": "01.21.01.SFD2-17 钣金（二潜水瓶防爆箱） .pdf",
                    "iterator_no": "c.2",
                    "file_type": "PDF",
                },
                {
                    "object_id": 36221,
                    "part_id": 44305,
                    "class_id": 1002,
                    "class_name": "Drawing",
                    "draw_no": "",
                    "drawno": "01.21.01.SFD2-17",
                    "name": "01.21.01.SFD2-17 钣金 (二潜水瓶防爆箱).pdf",
                    "iterator_no": "a.1",
                    "file_type": "PDF",
                },
            ],
            "drawing-history.jsonl": [],
            "workflows.jsonl": [],
        }
        for name, rows in files.items():
            (snapshot / name).write_text(
                "".join(
                    json.dumps(row, ensure_ascii=False) + "\n"
                    for row in rows
                ),
                encoding="utf-8",
            )
        (snapshot / "manifest.json").write_text(
            json.dumps({"schema_version": 1}),
            encoding="utf-8",
        )
        for name, value in (
            ("class-info.json", {"classes": []}),
            ("class-attributes.json", {"1002": ["drawno"]}),
        ):
            (snapshot / name).write_text(
                json.dumps(value),
                encoding="utf-8",
            )
        timeline = {
            "expected_drawing_count": 2,
            "tasks": [
                {
                    "task_id": "T20261209094140-78d193",
                    "created_drawing_id": 36221,
                    "retry_allowed": False,
                },
                {
                    "task_id": "T20261209094456-b3c51a",
                    "created_drawing": False,
                    "retry_allowed": False,
                },
                {
                    "task_id": "T20261209095922-e7dc0d",
                    "created_drawing": False,
                    "retry_allowed": False,
                },
            ],
        }
        (snapshot / "task-timeline.json").write_text(
            json.dumps(timeline),
            encoding="utf-8",
        )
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

    def test_private_draw_no_fallback_fixture_contract(self):
        with _support.temp_dir("draw_no_fallback_") as root:
            snapshot = self.make_draw_no_fallback_snapshot(root)
            bridge = FixtureBridge(snapshot)
            bridge.login()
            result = bridge.call(
                {"cmd": "query_part_documents", "part_id": 44305}
            )
            documents = result["documents"]
            self.assertEqual(len(documents), 2)
            self.assertEqual(
                [row["draw_no"] for row in documents],
                ["01.21.01.SFD2-17", "01.21.01.SFD2-17"],
            )
            self.assertEqual(
                [row["object_id"] for row in documents],
                [35759, 36221],
            )

            matched = CaxaUploader(None)._find_matching_drawing(
                documents,
                "01.21.01.SFD2-17 钣金 (二潜水瓶防爆箱).pdf",
                "01.21.01.SFD2-17",
            )
            self.assertEqual(matched["object_id"], 35759)

            timeline = json.loads(
                (snapshot / "task-timeline.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                timeline["expected_drawing_count"],
                len(documents),
            )
            tasks = {row["task_id"]: row for row in timeline["tasks"]}
            self.assertEqual(
                tasks["T20261209094140-78d193"]["created_drawing_id"],
                36221,
            )
            for task_id in (
                "T20261209094456-b3c51a",
                "T20261209095922-e7dc0d",
            ):
                self.assertFalse(tasks[task_id]["created_drawing"])
                self.assertFalse(tasks[task_id]["retry_allowed"])

    def test_phase_a_read_commands_envelopes_and_nullable_reference(self):
        with _support.temp_dir("fixture_phase_a_") as root:
            snap = Path(self.make_snapshot(root))
            # Add extra part, product, unknown reference link, and multi-product root link
            with (snap / "products.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "object_id": 11,
                            "identity": "03.TEST",
                            "name": "测试产品B",
                            "folder_paths": ["通用件"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            with (snap / "product-part-links.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "link_id": 12,
                            "link_class_id": 1036,
                            "product_id": 11,
                            "part_id": 100,
                            "reference": False,
                        }
                    )
                    + "\n"
                )
            with (snap / "parts.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "object_id": 102,
                            "identity": "SYN.01.P02",
                            "name": "合成子件2",
                            "class_id": 1019,
                            "MaterialNo": "MAT-102",
                            "description": "描述102",
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            with (snap / "part-part-links.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "link_id": 9,
                            "link_class_id": 1037,
                            "parent_id": 100,
                            "child_id": 102,
                            "reference": "maybe",
                            "serial_no": 2,
                        }
                    )
                    + "\n"
                )

            bridge = FixtureBridge(snap)
            self.assertEqual(bridge.session_generation, 0)
            login_resp = bridge.login()
            self.assertEqual(bridge.session_generation, 1)
            self.assertEqual(login_resp["session_generation"], 1)

            basic = bridge.call({"cmd": "part_basic_by_id", "part_id": 102})
            self.assertEqual(basic["part"]["identity"], "SYN.01.P02")
            self.assertEqual(basic["part"]["MaterialNo"], "MAT-102")
            self.assertTrue(basic["complete"])
            self.assertEqual(basic["protocol_version"], 2)

            parents = bridge.call({"cmd": "part_parents_sql", "part_id": 102})
            self.assertTrue(parents["complete"])
            self.assertEqual(parents["parents"][0]["parent_id"], 100)
            self.assertEqual(parents["parents"][0]["link_class_id"], 1037)
            self.assertIsNone(parents["parents"][0]["reference"])
            self.assertTrue(parents["warnings"])

            roots_sql = bridge.call({"cmd": "product_root_parts_sql", "product_id": 11})
            self.assertTrue(roots_sql["complete"])
            self.assertEqual(roots_sql["items"][0]["link_id"], 12)
            self.assertEqual(roots_sql["items"][0]["link_class_id"], 1036)
            self.assertIs(roots_sql["items"][0]["reference"], False)

            roots_eap = bridge.call({"cmd": "product_root_parts", "product_id": 11})
            self.assertEqual(roots_eap["items"][0]["root_parts"][0]["link_id"], 12)
            self.assertEqual(roots_eap["items"][0]["root_parts"][0]["link_class_id"], 1036)

            qprod = bridge.call({"cmd": "query_product", "keyword": "测试产品B"})
            self.assertEqual([item["object_id"] for item in qprod["items"]], [11])

            search_trunc = bridge.call(
                {"cmd": "search_parts_sql", "keyword": "SYN.01", "limit": 1}
            )
            self.assertEqual(len(search_trunc["items"]), 1)
            self.assertTrue(search_trunc["truncated"])
            self.assertTrue(search_trunc["has_more"])
            self.assertTrue(search_trunc["complete"])

            search_full = bridge.call(
                {"cmd": "search_parts_sql", "keyword": "SYN.01", "limit": 10}
            )
            self.assertEqual(len(search_full["items"]), 3)
            self.assertFalse(search_full["truncated"])
            self.assertFalse(search_full["has_more"])

            f1 = bridge.call({"cmd": "product_folder_index"})
            self.assertEqual(f1["session_generation"], 1)
            self.assertGreater(f1["built_at"], 0)
            self.assertTrue(f1["complete"])
            f2 = bridge.call({"cmd": "product_folder_index"})
            self.assertEqual(f1["built_at"], f2["built_at"])
            f3 = bridge.call({"cmd": "product_folder_index", "force_refresh": True})
            self.assertGreaterEqual(f3["built_at"], f2["built_at"])

            fp = bridge.call({"cmd": "product_folder_paths", "product_id": 11})
            self.assertEqual(fp["paths"], ["通用件"])
            self.assertEqual(fp["session_generation"], 1)
            self.assertGreater(fp["built_at"], 0)

            relation = bridge.call(
                {
                    "cmd": "find_part_relation",
                    "parent_id": 100,
                    "child_id": 101,
                }
            )
            self.assertEqual(relation["contract"], "part_relation_v1")
            self.assertTrue(relation["complete"])
            self.assertTrue(relation["exists"])
            self.assertIs(relation["reference"], False)
            self.assertEqual(relation["link_id"], 2)
            missing_relation = bridge.call(
                {
                    "cmd": "find_part_relation",
                    "parent_id": 101,
                    "child_id": 100,
                }
            )
            self.assertFalse(missing_relation["exists"])
            self.assertIsNone(missing_relation["reference"])

            rel_prods = bridge.call(
                {"cmd": "related_objects", "class_id": 1019, "object_id": 100, "role_name": "TopAssemblyInProd"}
            )
            self.assertEqual({item["object_id"] for item in rel_prods["items"]}, {10, 11})
            found_prods = bridge.call({"cmd": "find_products_by_part", "part_id": 100})
            self.assertEqual({item["object_id"] for item in found_prods["items"]}, {10, 11})


if __name__ == "__main__":
    unittest.main()

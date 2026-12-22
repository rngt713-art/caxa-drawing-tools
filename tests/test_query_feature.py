"""Read-only drawing query presentation, cache, and session boundaries."""

from __future__ import annotations

import importlib.util
import json
import os
import unittest

import _support

import clipboard_files
import query_logic
from caxa.bridge import CaxaError
from caxa.fixture_bridge import FixtureBridge
from query_service import (
    CaxaQueryService,
    QueryCancelledError,
    QueryServiceError,
    default_bridge_factory,
    display_filename,
    fixture_root,
    fixture_settings,
)


class QueryLogicTests(unittest.TestCase):
    def test_query_filename_extracts_code_before_space_and_chinese(self):
        parsed = query_logic.normalize_query_input(
            "  01.21.01.SFD2-17-01 防爆箱主体.pdf "
        )
        self.assertEqual(parsed["code"], "01.21.01.SFD2-17-01")
        self.assertEqual(parsed["name_query"], "")
        self.assertTrue(parsed["has_display_name"])
        self.assertEqual(
            query_logic.normalize_query_input(
                "01.21.01.SFD2-17-01.PDF"
            )["code"],
            "01.21.01.SFD2-17-01",
        )
        self.assertFalse(
            query_logic.normalize_query_input(
                "01.21.01.SFD2-17-01.PDF"
            )["has_display_name"]
        )
        self.assertEqual(
            query_logic.normalize_query_input("防爆箱主体")["name_query"],
            "防爆箱主体",
        )

    def test_cache_filename_uses_display_name_and_sanitizes_windows_chars(self):
        self.assertEqual(
            display_filename({"name": "正式 图纸.PDF"}, ".pdf"),
            "正式 图纸.PDF",
        )
        self.assertEqual(
            display_filename({"name": "A:B/图纸"}, ".pdf"),
            "A_B_图纸.pdf",
        )

    def test_owner_chain_stops_at_product_root_without_querying_above(self):
        queried = []

        def parents(part_id):
            queried.append(part_id)
            return {
                22565: [{
                    "parent_id": 22000,
                    "parent_identity": "05.05.10",
                    "reference": False,
                }],
                22000: [{
                    "parent_id": 20000,
                    "parent_identity": "05",
                    "reference": False,
                }],
            }.get(part_id, [])

        chain = query_logic.build_owner_chain_to_roots(
            22565,
            "05.05.10.000101",
            {20000},
            parents,
        )

        self.assertEqual(
            chain,
            [
                (20000, "05"),
                (22000, "05.05.10"),
                (22565, "05.05.10.000101"),
            ],
        )
        self.assertEqual(queried, [22565, 22000])

    def navigation(self):
        return {
            "part": {
                "object_id": 31911,
                "identity": "04.22.HX18E20H-01",
                "name": "排气组件",
            },
            "own_parents": [
                {
                    "parent_id": 300,
                    "parent_identity": "04.22.HX18E20H",
                    "parent_name": "一级组件",
                    "reference": False,
                }
            ],
            "products": [
                {
                    "product_id": 1377,
                    "product_identity": "03.HX21.E20H-01",
                    "product_name": "HX21 产品",
                    "folder_paths": ["HX系列"],
                }
            ],
            "children": [
                {
                    "child_id": 400,
                    "child_identity": "04.22.HX18E20H-02",
                    "child_name": "归属子件",
                    "reference": False,
                },
                {
                    "child_id": 401,
                    "child_identity": "04.22.HX18E20H-03",
                    "child_name": "借用子件",
                    "reference": True,
                },
            ],
        }

    def test_navigation_shows_only_direct_owned_context_and_both_child_types(self):
        rows = query_logic.build_navigation_rows(self.navigation())
        texts = [row["text"] for row in rows]
        self.assertTrue(any("HX系列" in text for text in texts))
        self.assertTrue(any("03.HX21.E20H-01" in text for text in texts))
        self.assertTrue(any("04.22.HX18E20H 一级组件" in text for text in texts))
        self.assertTrue(any("[归属] 04.22.HX18E20H-02" in text for text in texts))
        self.assertTrue(any("[借用] 04.22.HX18E20H-03" in text for text in texts))
        self.assertFalse(any(row["kind"] == "borrow_parent" for row in rows))
        borrow_row = next(row for row in rows if row["kind"] == "child_borrow")
        self.assertEqual(borrow_row["data"]["parent_id"], 31911)
        self.assertEqual(
            borrow_row["data"]["parent_identity"],
            "04.22.HX18E20H-01",
        )

    def test_document_categories_and_columns(self):
        documents = query_logic.normalize_documents(
            {
                "documents": [
                    {
                        "object_id": 1,
                        "class_id": 1002,
                        "name": "A.PDF",
                        "file_type": "PDF",
                        "file_size": 2048,
                    },
                    {
                        "object_id": 2,
                        "class_id": 1003,
                        "name": "Z03.01.pdf",
                        "reference": True,
                        "link_object_id": 501,
                        "link_class_id": 1068,
                    },
                    {
                        "object_id": 3,
                        "class_id": 9001,
                        "class_name": "Drawing3D",
                        "name": "model.3d",
                    },
                    {
                        "object_id": 4,
                        "class_id": 9002,
                        "class_name": "Other",
                        "name": "other.bin",
                    },
                ]
            }
        )
        grouped = query_logic.documents_by_category(documents)
        self.assertEqual(len(grouped["drawing"]), 1)
        self.assertEqual(len(grouped["process"]), 1)
        self.assertEqual(len(grouped["model_3d"]), 1)
        self.assertEqual(len(grouped["other"]), 1)
        self.assertTrue(grouped["process"][0]["reference"])
        self.assertEqual(grouped["process"][0]["link_object_id"], 501)
        self.assertTrue(query_logic.is_process_document(grouped["process"][0]))
        self.assertEqual(
            query_logic.document_relation_color(grouped["process"][0]),
            "#9a5b13",
        )
        self.assertEqual(
            query_logic.document_relation_color(grouped["drawing"][0]),
            "#1d6f42",
        )
        self.assertTrue(
            query_logic.is_03_machine_part({"identity": "03.TEST.TARGET"})
        )
        self.assertTrue(
            query_logic.is_process_borrow_target_part(
                {"identity": "02.TEST.HALF"}
            )
        )
        self.assertTrue(
            query_logic.is_process_borrow_target_part(
                {"identity": "03.TEST.TARGET"}
            )
        )
        self.assertFalse(
            query_logic.is_process_borrow_target_part(
                {"identity": "01.TEST.PART"}
            )
        )
        self.assertEqual(query_logic.format_file_size(2048), "2.0 KB")
        self.assertTrue(query_logic.is_pdf_document(grouped["drawing"][0]))

    def test_workflow_filters_non_process_objects_and_maps_template(self):
        workflows = query_logic.normalize_workflows(
            {
                "items": [
                    {
                        "class_name": "WFProcessInst",
                        "object_id": 10990,
                        "name": "",
                        "state": "2",
                        "template_id": "1",
                    },
                    {
                        "class_name": "WFWorkitem",
                        "object_id": 55,
                    },
                ]
            }
        )
        self.assertEqual(len(workflows), 1)
        self.assertEqual(workflows[0]["process_instance_id"], 10990)
        self.assertEqual(workflows[0]["template"], "审核打印")

    def test_export_filter_and_unique_filename(self):
        pdf_released = {
            "object_id": 1,
            "class_id": 1002,
            "name": "01.01 零件.pdf",
            "file_type": "PDF",
            "file_state": "发布",
        }
        pdf_design = {
            "object_id": 2,
            "class_id": 1002,
            "name": "01.02 草稿.pdf",
            "file_type": "PDF",
            "file_state": "设计",
        }
        exb_released = {
            "object_id": 3,
            "class_id": 1002,
            "name": "01.03 模型.EXB",
            "file_type": "EXB",
            "file_state": "发布",
        }
        capp_released = {
            "object_id": 4,
            "class_id": 1003,
            "name": "Z03.01.pdf",
            "file_type": "PDF",
            "file_state": "发布",
        }
        self.assertTrue(
            query_logic.document_matches_export_filter(
                pdf_released,
                categories=("drawing",),
                file_type_mode="pdf_only",
                state_filter="released_only",
            )
        )
        self.assertFalse(
            query_logic.document_matches_export_filter(
                pdf_design,
                categories=("drawing",),
                file_type_mode="pdf_only",
                state_filter="released_only",
            )
        )
        self.assertFalse(
            query_logic.document_matches_export_filter(
                exb_released,
                categories=("drawing",),
                file_type_mode="pdf_only",
                state_filter="all",
            )
        )
        self.assertTrue(
            query_logic.document_matches_export_filter(
                exb_released,
                categories=("drawing",),
                file_type_mode="pdf_and_cad",
                state_filter="released_only",
            )
        )
        self.assertTrue(
            query_logic.document_matches_export_filter(
                capp_released,
                categories=("drawing", "process"),
                file_type_mode="pdf_only",
                state_filter="released_only",
            )
        )
        used = set()
        self.assertEqual(
            query_logic.unique_export_filename("A:B/图.pdf", used),
            "A_B_图.pdf",
        )
        self.assertEqual(
            query_logic.unique_export_filename("a_b_图.pdf", used),
            "a_b_图_(2).pdf",
        )

    def test_export_latest_only_keeps_newest_logical_document(self):
        part = {"identity": "03.TEST"}
        old = {
            "object_id": 10,
            "class_id": 1003,
            "draw_no": "Z03.TEST",
            "name": "Z03.TEST.pdf",
            "iterator_no": "b.2",
            "creation_date": "2026-12-01 09:00:00",
        }
        new = {
            "object_id": 11,
            "class_id": 1003,
            "draw_no": "Z03.TEST",
            "name": "Z03.TEST.pdf",
            "iterator_no": "b.3",
            "creation_date": "2026-12-04 09:00:00",
        }
        selected, removed = query_logic.select_latest_export_documents(
            [(part, old), (part, new)]
        )
        self.assertEqual(removed, 1)
        self.assertEqual(selected[0][1]["object_id"], 11)


class FakeBridge:
    def __init__(self):
        self.login_calls = []
        self.calls = []
        self.stopped = False
        self.pdf_body = b"%PDF-query"

    def login(self, server_ip, server_port, user, password):
        self.login_calls.append((server_ip, server_port, user, password))
        return {"ok": True}

    def call(self, command, timeout=0, idempotent=None):
        self.calls.append((dict(command), timeout, idempotent))
        if command["cmd"] == "search_parts_sql":
            keyword = str(command["keyword"]).casefold()
            rows = [
                {
                    "object_id": 44308,
                    "identity": "01.21.01.SFD2-17-01",
                    "name": "防爆箱主体",
                },
                {
                    "object_id": 44309,
                    "identity": "01.21.01.SFD2-17-01-01",
                    "name": "左侧板",
                },
            ]
            return {
                "ok": True,
                "items": [
                    row
                    for row in rows
                    if keyword in row["identity"].casefold()
                    or keyword in row["name"].casefold()
                ],
            }
        if command["cmd"] == "query_parts":
            return {
                "ok": True,
                "items": [
                    {
                        "object_id": 44308,
                        "identity": "01.21.01.SFD2-17-01",
                        "name": "防爆箱主体",
                    },
                    {
                        "object_id": 44309,
                        "identity": "01.21.01.SFD2-17-01-01",
                        "name": "左侧板",
                    },
                    {
                        "object_id": 99999,
                        "identity": "99.99.OTHER",
                        "name": "无关零件",
                    },
                ],
            }
        if command["cmd"] == "part_parents_sql":
            return {
                "ok": True,
                "parents": [
                    {
                        "parent_id": 22000,
                        "parent_identity": "05.05.10",
                        "parent_name": "模具",
                        "reference": False,
                    }
                ],
            }
        if command["cmd"] == "product_root_parts_sql":
            return {
                "ok": True,
                "items": [
                    {
                        "object_id": 10000,
                        "identity": "05",
                        "name": "模具",
                    }
                ],
            }
        if command["cmd"] == "download_document_version":
            output = command["output_dir"]
            path = os.path.join(output, "测试图纸.PDF")
            with open(path, "wb") as handle:
                handle.write(self.pdf_body)
            return {
                "ok": True,
                "file_path": path,
                "file_size": 10,
            }
        if command["cmd"] == "borrow_process_document":
            return {
                "ok": True,
                "borrowed": True,
                "already_present": False,
                "target_identity": "03.TEST.TARGET",
                "link_id": 501,
            }
        raise AssertionError("unexpected command: %r" % command)

    def stop(self):
        self.stopped = True


class QueryServiceTests(unittest.TestCase):
    def test_fixture_mode_has_offline_configuration(self):
        previous = os.environ.get("CAXA_FIXTURE_ROOT")
        with _support.temp_dir("query_fixture_mode_") as snapshot:
            with open(
                os.path.join(snapshot, "manifest.json"),
                "w",
                encoding="utf-8",
            ) as stream:
                stream.write('{"schema_version": 1}')
            try:
                os.environ["CAXA_FIXTURE_ROOT"] = snapshot
                self.assertEqual(
                    str(fixture_root()),
                    os.path.abspath(snapshot),
                )
                self.assertEqual(
                    fixture_settings(),
                    {
                        "server_ip": "offline-fixture",
                        "server_port": 1,
                        "user": "offline-fixture",
                        "password": "",
                    },
                )
                bridge = default_bridge_factory()
                self.assertEqual(
                    bridge.__class__.__name__,
                    "FixtureBridge",
                )
                self.assertEqual(
                    str(bridge.snapshot_root),
                    os.path.abspath(snapshot),
                )
            finally:
                if previous is None:
                    os.environ.pop("CAXA_FIXTURE_ROOT", None)
                else:
                    os.environ["CAXA_FIXTURE_ROOT"] = previous

    @unittest.skipUnless(os.name == "nt", "requires Windows clipboard")
    def test_file_clipboard_contains_real_file_drop(self):
        with _support.temp_dir("clipboard_file_") as root:
            path = os.path.join(
                root, "01.21.01.SFD2-17-01 防爆箱主体.pdf"
            )
            with open(path, "wb") as handle:
                handle.write(b"%PDF-clipboard")
            copied = clipboard_files.set_file_clipboard([path])
            self.assertEqual(copied, [os.path.abspath(path)])
            self.assertEqual(
                clipboard_files.get_file_clipboard(),
                [os.path.abspath(path)],
            )

    def test_partial_code_search_accepts_displayed_filename(self):
        with _support.temp_dir("query_search_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            result = service.search_parts(
                "01.21.01.SFD2-17 防爆箱主体.pdf"
            )
            service.close()
        self.assertEqual(
            result["query"]["code"],
            "01.21.01.SFD2-17",
        )
        self.assertTrue(result["query"]["has_display_name"])
        self.assertEqual(
            [row["identity"] for row in result["matches"]],
            [
                "01.21.01.SFD2-17-01",
                "01.21.01.SFD2-17-01-01",
            ],
        )

    def test_chinese_name_search_uses_readonly_substring_match(self):
        with _support.temp_dir("query_name_search_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            result = service.search_parts("防爆箱主体")
            service.close()
        self.assertEqual(result["query"]["name_query"], "防爆箱主体")
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(
            result["matches"][0]["identity"],
            "01.21.01.SFD2-17-01",
        )
        self.assertEqual(bridge.calls[0][0]["cmd"], "search_parts_sql")

    def test_part_parents_sql_normalizes_fixed_readonly_result(self):
        with _support.temp_dir("query_parents_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            parents = service.part_parents_sql(22565)
            service.close()
        self.assertEqual(
            parents,
            [{
                "parent_id": 22000,
                "parent_identity": "05.05.10",
                "parent_name": "模具",
                "reference": False,
                "reference_state": "owner",
            }],
        )
        self.assertEqual(bridge.calls[-1][0]["cmd"], "part_parents_sql")

    def test_product_root_parts_sql_normalizes_fixed_readonly_result(self):
        with _support.temp_dir("query_roots_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            roots = service.product_root_parts_sql(1)
            service.close()
        self.assertEqual(
            roots,
            [{
                "object_id": 10000,
                "identity": "05",
                "name": "模具",
            }],
        )
        self.assertEqual(
            bridge.calls[-1][0]["cmd"],
            "product_root_parts_sql",
        )

    def test_query_session_is_independent_and_download_uses_explicit_cache(self):
        with _support.temp_dir("query_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
                log=lambda _message: None,
            )
            settings = {
                "server_ip": "offline.invalid",
                "server_port": 8900,
                "user": "query-user",
                "password": "",
            }
            service.connect(settings)
            service.connect(settings)
            self.assertEqual(
                bridge.login_calls,
                [("offline.invalid", 8900, "query-user", "")],
            )
            path = service.download_version(
                {"object_id": 22869, "class_id": 1002, "name": "A.PDF"}
            )
            self.assertTrue(os.path.isfile(path))
            self.assertTrue(path.lower().endswith(".pdf"))
            self.assertEqual(os.path.basename(path), "A.PDF")
            self.assertIn(
                os.path.join("documents", "1002_22869", "vcurrent", "10"),
                path,
            )
            self.assertEqual(
                bridge.calls[0][0]["cmd"], "download_document_version"
            )
            self.assertFalse(
                any(
                    os.path.basename(name).startswith(".download-")
                    for name in os.listdir(service.cache_root)
                )
            )
            service.close()
            self.assertTrue(bridge.stopped)

    def test_current_download_refreshes_when_new_pdf_has_same_size(self):
        with _support.temp_dir("query_replaced_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge, cache_root=cache_root
            )
            service.connect(
                {"server_ip": "offline.invalid", "server_port": 8900, "user": "tester"}
            )
            doc = {"object_id": 22869, "class_id": 1002, "name": "A.PDF"}
            old_path = service.download_version(doc)
            old_body = bridge.pdf_body
            bridge.pdf_body = b"%PDF-fresh"
            new_path = service.download_version(doc)
            self.assertEqual(len(old_body), len(bridge.pdf_body))
            self.assertNotEqual(old_path, new_path)
            self.assertEqual(service.download_version(doc), new_path)
            with open(old_path, "rb") as old_file:
                self.assertEqual(old_file.read(), old_body)
            with open(new_path, "rb") as new_file:
                self.assertEqual(new_file.read(), bridge.pdf_body)
            service.close()

    def test_borrow_process_document_is_non_idempotent_eap_write(self):
        with _support.temp_dir("query_borrow_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            result = service.borrow_process_document(
                100,
                {"object_id": 202, "class_id": 1003, "name": "Z03.TEST.pdf"},
                200,
            )
            service.close()
        self.assertTrue(result["borrowed"])
        command, _timeout, idempotent = bridge.calls[0]
        self.assertEqual(command["cmd"], "borrow_process_document")
        self.assertEqual(command["source_part_id"], 100)
        self.assertEqual(command["target_part_id"], 200)
        self.assertEqual(command["document_id"], 202)
        self.assertIs(idempotent, False)

    def test_query_cancel_stops_in_flight_bridge(self):
        with _support.temp_dir("query_cancel_") as cache_root:
            bridge = FakeBridge()
            service = CaxaQueryService(
                bridge_factory=lambda: bridge,
                cache_root=cache_root,
            )
            service.connect(
                {
                    "server_ip": "offline.invalid",
                    "server_port": 8900,
                    "user": "query-user",
                    "password": "",
                }
            )
            service.abort()
            self.assertTrue(bridge.stopped)
            with self.assertRaises(QueryServiceError):
                service.search_parts("测试")

    @unittest.skipUnless(
        importlib.util.find_spec("pypdfium2") is not None,
        "requires optional pypdfium2 PDF renderer",
    )
    def test_pdf_first_page_renders_to_png(self):
        from PIL import Image

        with _support.temp_dir("query_render_") as root:
            pdf_path = os.path.join(root, "one-page.pdf")
            Image.new("RGB", (160, 100), "white").save(
                pdf_path, "PDF"
            )
            service = CaxaQueryService(
                cache_root=root,
                log=lambda _message: None,
            )
            preview = service.render_pdf_preview(
                pdf_path, max_width=400, max_height=300
            )
            self.assertTrue(os.path.isfile(preview))
            with Image.open(preview) as image:
                self.assertGreater(image.width, 0)
                self.assertGreater(image.height, 0)

    def test_render_pdf_page_multipage_with_stub(self):
        import sys
        from types import SimpleNamespace
        from PIL import Image

        class FakeBitmap:
            def __init__(self, color):
                self.color = color

            def to_pil(self):
                return Image.new("RGB", (200, 120), self.color)

        class FakePage:
            def __init__(self, color):
                self.color = color
                self.closed = False

            def get_size(self):
                return (200.0, 120.0)

            def render(self, scale=1.0):
                return FakeBitmap(self.color)

            def close(self):
                self.closed = True

        class FakePdfDoc:
            def __init__(self, _path):
                self.colors = ["white", "red", "blue"]

            def __len__(self):
                return len(self.colors)

            def __getitem__(self, idx):
                return FakePage(self.colors[idx])

            def close(self):
                pass

        with _support.temp_dir("query_multipage_") as root:
            pdf_path = os.path.join(root, "multi.pdf")
            with open(pdf_path, "wb") as handle:
                handle.write(b"%PDF-1.4 fake-multipage")
            service = CaxaQueryService(cache_root=root)
            fake_mod = SimpleNamespace(PdfDocument=FakePdfDoc)
            previous = sys.modules.get("pypdfium2")
            sys.modules["pypdfium2"] = fake_mod
            try:
                self.assertEqual(service.pdf_page_count(pdf_path), 3)
                p0, idx0, total0 = service.render_pdf_page(
                    pdf_path, page_index=0
                )
                p2, idx2, total2 = service.render_pdf_page(
                    pdf_path, page_index=99
                )
                self.assertEqual((idx0, total0), (0, 3))
                self.assertEqual((idx2, total2), (2, 3))
                self.assertNotEqual(p0, p2)
                self.assertTrue(os.path.isfile(p0))
                self.assertTrue(os.path.isfile(p2))
                with Image.open(p2) as img:
                    self.assertEqual(img.getpixel((10, 10)), (0, 0, 255))
                with self.assertRaises(QueryServiceError):
                    service.render_pdf_preview(pdf_path, page_index=5)
            finally:
                if previous is None:
                    sys.modules.pop("pypdfium2", None)
                else:
                    sys.modules["pypdfium2"] = previous

    def test_export_drawings_package_scopes_filters_manifest_and_zip(self):
        import csv
        import json
        import threading
        import zipfile
        from caxa.fixture_bridge import FixtureBridge

        with _support.temp_dir("query_export_") as root:
            snap = os.path.join(root, "snap")
            out_base = os.path.join(root, "exports")
            cache_dir = os.path.join(root, "cache")
            os.makedirs(os.path.join(snap, "templates"))
            os.makedirs(out_base)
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
                        "identity": "03.TEST.ROOT",
                        "name": "总装",
                        "class_id": 1019,
                    },
                    {
                        "object_id": 101,
                        "identity": "01.TEST.CHILD",
                        "name": "一级组件",
                        "class_id": 1019,
                    },
                    {
                        "object_id": 102,
                        "identity": "01.TEST.GRAND",
                        "name": "二级零件",
                        "class_id": 1019,
                    },
                ],
                "part-part-links.jsonl": [
                    {
                        "link_id": 2,
                        "parent_id": 100,
                        "child_id": 101,
                        "reference": True,
                    },
                    {
                        "link_id": 3,
                        "parent_id": 101,
                        "child_id": 102,
                        "reference": False,
                    },
                    {
                        "link_id": 4,
                        "parent_id": 102,
                        "child_id": 100,
                        "reference": True,
                    },
                ],
                "documents.jsonl": [
                    {
                        "object_id": 200,
                        "part_id": 100,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "03.TEST.ROOT 总装.pdf",
                        "file_name": "03.TEST.ROOT 总装.pdf",
                        "file_type": "PDF",
                        "file_state": "发布",
                        "template_file": "templates/drawing.pdf",
                    },
                    {
                        "object_id": 201,
                        "part_id": 101,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "01.TEST.CHILD 草稿.pdf",
                        "file_name": "01.TEST.CHILD 草稿.pdf",
                        "file_type": "PDF",
                        "file_state": "设计",
                        "template_file": "templates/drawing.pdf",
                    },
                    {
                        "object_id": 202,
                        "part_id": 102,
                        "class_id": 1003,
                        "class_name": "CappDocument",
                        "name": "Z01.TEST.GRAND.pdf",
                        "file_name": "Z01.TEST.GRAND.pdf",
                        "file_type": "PDF",
                        "file_state": "发布",
                        "template_file": "templates/drawing.pdf",
                    },
                    {
                        "object_id": 203,
                        "part_id": 102,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "01.TEST.GRAND.EXB",
                        "file_name": "01.TEST.GRAND.EXB",
                        "file_type": "EXB",
                        "file_state": "发布",
                        "template_file": "templates/drawing.exb",
                    },
                ],
                "drawing-history.jsonl": [],
                "workflows.jsonl": [],
            }
            for name, rows in files.items():
                with open(os.path.join(snap, name), "w", encoding="utf-8") as fh:
                    for row in rows:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            with open(os.path.join(snap, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema_version": 1}, fh)
            with open(os.path.join(snap, "templates", "drawing.pdf"), "wb") as fh:
                fh.write(b"%PDF-1.4 sample")
            with open(os.path.join(snap, "templates", "drawing.exb"), "wb") as fh:
                fh.write(b"EXB-SAMPLE")

            service = CaxaQueryService(
                bridge_factory=lambda: FixtureBridge(snap),
                cache_root=cache_dir,
            )
            service.connect(fixture_settings())
            try:
                summary = service.export_drawings_package(
                    "03.TEST.ROOT",
                    out_base,
                    scope="recursive",
                    categories=("drawing", "process"),
                    file_type_mode="pdf_only",
                    state_filter="released_only",
                    layout="by_part",
                    write_manifest=True,
                    create_zip=True,
                )
                self.assertEqual(summary["parts_scanned"], 3)
                self.assertEqual(summary["exported_count"], 2)
                self.assertEqual(summary["skipped_count"], 2)
                self.assertEqual(summary["failed_count"], 0)
                self.assertFalse(summary["cancelled"])
                self.assertTrue(os.path.isfile(summary["manifest_path"]))
                self.assertTrue(os.path.isfile(summary["zip_path"]))
                with open(summary["manifest_path"], "r", encoding="utf-8-sig") as mf:
                    csv_rows = list(csv.reader(mf))
                self.assertEqual(len(csv_rows), 3)
                with zipfile.ZipFile(summary["zip_path"], "r") as zf:
                    names = zf.namelist()
                self.assertIn("export_manifest.csv", names)
                self.assertEqual(len(names), 3)

                cancel_event = threading.Event()
                cancel_event.set()
                cancelled_summary = service.export_drawings_package(
                    "03.TEST.ROOT",
                    out_base,
                    scope="direct_children",
                    cancel_event=cancel_event,
                )
                self.assertTrue(cancelled_summary["cancelled"])
                self.assertEqual(cancelled_summary["exported_count"], 0)
            finally:
                service.close()

    def test_search_parts_preserves_six_tier_relevance_and_glued_alnum_name(self):
        self.assertEqual(
            query_logic.normalize_query_input("M8螺栓"),
            {
                "raw": "M8螺栓",
                "code": "",
                "name_query": "m8螺栓",
                "has_display_name": False,
            },
        )
        self.assertEqual(
            query_logic.normalize_query_input("304不锈钢"),
            {
                "raw": "304不锈钢",
                "code": "",
                "name_query": "304不锈钢",
                "has_display_name": False,
            },
        )

        class RankedBridge:
            def login(self, *_args):
                return {"ok": True}

            def stop(self):
                pass

            def call(self, command, timeout=0, idempotent=None):
                if command["cmd"] == "search_parts_sql":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 1,
                                "identity": "01.A",
                                "name": "右侧加强支架",
                            },
                            {
                                "object_id": 2,
                                "identity": "99.LONG.CODE.001",
                                "name": "支架",
                            },
                            {
                                "object_id": 3,
                                "identity": "02.B",
                                "name": "支架底座",
                            },
                        ],
                    }
                raise AssertionError(f"unexpected cmd {command}")

        with _support.temp_dir("query_rank_") as cache_root:
            service = CaxaQueryService(
                bridge_factory=RankedBridge,
                cache_root=cache_root,
            )
            service.connect(fixture_settings())
            try:
                res = service.search_parts("支架")
                self.assertEqual(
                    [m["object_id"] for m in res["matches"]],
                    [2, 3, 1],
                )
            finally:
                service.close()

    def test_search_parts_fallback_skips_cancel_and_timeout_and_fixture_multi_root(self):
        class CancelOrTimeoutBridge:
            def __init__(self, exc):
                self.exc = exc
                self.calls = []

            def login(self, *_args):
                return {"ok": True}

            def stop(self):
                pass

            def abort(self):
                pass

            def call(self, command, timeout=0, idempotent=None):
                self.calls.append(command["cmd"])
                raise self.exc

        with _support.temp_dir("query_fallback_") as cache_root:
            svc_cancel = CaxaQueryService(
                bridge_factory=lambda: CancelOrTimeoutBridge(
                    CaxaError("cancelled", stage="search_parts_sql", cancelled=True)
                ),
                cache_root=cache_root,
            )
            svc_cancel.connect(fixture_settings())
            with self.assertRaises(QueryCancelledError):
                svc_cancel.search_parts("防爆箱")
            self.assertEqual(svc_cancel._bridge.calls, ["search_parts_sql"])

            svc_timeout = CaxaQueryService(
                bridge_factory=lambda: CancelOrTimeoutBridge(
                    CaxaError("timeout", stage="search_parts_sql", timed_out=True)
                ),
                cache_root=cache_root,
            )
            svc_timeout.connect(fixture_settings())
            with self.assertRaises(CaxaError):
                svc_timeout.search_parts("防爆箱")
            self.assertEqual(svc_timeout._bridge.calls, ["search_parts_sql"])

        with _support.temp_dir("fixture_multi_root_") as root:
            snap = os.path.join(root, "snap")
            os.makedirs(os.path.join(snap, "templates"), exist_ok=True)
            files = {
                "product-folders.jsonl": [
                    {"object_id": 1, "name": "F1", "path": "F1"}
                ],
                "products.jsonl": [
                    {"object_id": 10, "identity": "P10", "name": "Prod", "folder_paths": ["F1"]}
                ],
                "product-part-links.jsonl": [
                    {"link_id": 1, "product_id": 10, "part_id": 100},
                    {"link_id": 2, "product_id": 10, "part_id": 101},
                ],
                "parts.jsonl": [
                    {"object_id": 100, "identity": "01.R1", "name": "根1"},
                    {"object_id": 101, "identity": "01.R2", "name": "根2"},
                ],
                "part-part-links.jsonl": [],
                "documents.jsonl": [],
                "drawing-history.jsonl": [],
                "workflows.jsonl": [],
            }
            for name, rows in files.items():
                with open(os.path.join(snap, name), "w", encoding="utf-8") as fh:
                    for row in rows:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            with open(os.path.join(snap, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema_version": 1}, fh)
            svc = CaxaQueryService(
                bridge_factory=lambda: FixtureBridge(snap),
                cache_root=root,
            )
            svc.connect(fixture_settings())
            try:
                roots = svc.product_root_parts(10)
                self.assertEqual([r["object_id"] for r in roots], [100, 101])
                self.assertEqual(svc.part_children_sql(999999), [])
                with self.assertRaises(CaxaError):
                    svc.part_children_sql(0)
            finally:
                svc.close()

    def test_parse_export_code_list_and_export_by_code_list(self):
        raw_pasted = (
            "01.TEST.ROOT\t总装图\n"
            "01.TEST.CHILD\n"
            "01.TEST.MISSING, 01.test.child；01.TEST.NODOC\n"
        )
        codes = query_logic.parse_export_code_list(raw_pasted)
        self.assertEqual(
            codes,
            ["01.TEST.ROOT", "01.TEST.CHILD", "01.TEST.MISSING", "01.TEST.NODOC"],
        )

        with _support.temp_dir("code_list_export_") as root:
            snap = os.path.join(root, "snap")
            out_dir = os.path.join(root, "out")
            os.makedirs(out_dir, exist_ok=True)
            os.makedirs(os.path.join(snap, "templates"), exist_ok=True)
            files = {
                "product-folders.jsonl": [
                    {"object_id": 1, "name": "F", "path": "F"}
                ],
                "products.jsonl": [
                    {"object_id": 10, "identity": "P", "name": "P", "folder_paths": ["F"]}
                ],
                "product-part-links.jsonl": [
                    {"link_id": 1, "product_id": 10, "part_id": 100}
                ],
                "parts.jsonl": [
                    {"object_id": 100, "identity": "01.TEST.ROOT", "name": "根"},
                    {"object_id": 101, "identity": "01.TEST.CHILD", "name": "子"},
                    {"object_id": 102, "identity": "01.TEST.NODOC", "name": "无图"},
                ],
                "part-part-links.jsonl": [],
                "documents.jsonl": [
                    {
                        "object_id": 200,
                        "part_id": 100,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "01.TEST.ROOT.pdf",
                        "file_name": "01.TEST.ROOT.pdf",
                        "file_type": "PDF",
                        "file_state": "发布",
                        "template_file": "templates/a.pdf",
                    },
                    {
                        "object_id": 201,
                        "part_id": 101,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "01.TEST.CHILD.pdf",
                        "file_name": "01.TEST.CHILD.pdf",
                        "file_type": "PDF",
                        "file_state": "设计",
                        "template_file": "templates/a.pdf",
                    },
                ],
                "drawing-history.jsonl": [],
                "workflows.jsonl": [],
            }
            for name, rows in files.items():
                with open(os.path.join(snap, name), "w", encoding="utf-8") as fh:
                    for row in rows:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            with open(os.path.join(snap, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema_version": 1}, fh)
            with open(os.path.join(snap, "templates", "a.pdf"), "wb") as fh:
                fh.write(b"%PDF-1.4 list")

            svc = CaxaQueryService(
                bridge_factory=lambda: FixtureBridge(snap),
                cache_root=os.path.join(root, "cache"),
            )
            svc.connect(fixture_settings())
            try:
                summary = svc.export_drawings_by_code_list(
                    codes,
                    out_dir,
                    categories=("drawing", "process"),
                    file_type_mode="pdf_only",
                    state_filter="released_only",
                    write_manifest=True,
                    create_zip=True,
                )
                self.assertEqual(summary["exported_count"], 1)
                self.assertEqual(summary["missing_codes"], ["01.TEST.MISSING"])
                self.assertIn("01.TEST.CHILD", summary["no_doc_codes"])
                self.assertIn("01.TEST.NODOC", summary["no_doc_codes"])
                self.assertTrue(os.path.isfile(summary["manifest_path"]))
                self.assertTrue(os.path.isfile(summary["zip_path"]))
            finally:
                svc.close()

    def test_parse_export_code_list_skips_excel_serial_column(self):
        raw_pasted = (
            "1\t01.02.003\t底座\n"
            "2\t端盖\tM03.NA.030250-T01EX\n"
            "10\t1001\t法兰\n"
        )
        self.assertEqual(
            query_logic.parse_export_code_list(raw_pasted),
            ["01.02.003", "M03.NA.030250-T01EX", "1001"],
        )

    def test_code_list_export_propagates_cancel_and_shared_doc_and_transport_error(self):
        with _support.temp_dir("code_list_edge_") as root:
            cache_root = os.path.join(root, "cache")
            out_dir = os.path.join(root, "out")
            os.makedirs(out_dir, exist_ok=True)
            pdf_src = os.path.join(root, "shared.pdf")
            with open(pdf_src, "wb") as fh:
                fh.write(b"%PDF-1.4 shared")

            class SharedAndTimeoutService(CaxaQueryService):
                def __init__(self):
                    super().__init__(cache_root=cache_root)
                    self._bridge = object()

                def navigate(self, identity: str) -> dict:
                    ident = str(identity).upper()
                    if ident == "01.TIMEOUT":
                        raise CaxaError("timed out", stage="query_part_navigation", timed_out=True)
                    if ident == "01.CANCEL":
                        raise QueryCancelledError("cancelled")
                    oid = 1 if ident == "01.A" else 2
                    return {
                        "part": {"object_id": oid, "identity": ident, "name": ident},
                        "own_parents": [],
                        "children": [],
                        "products": [],
                    }

                def documents(self, part_id: int) -> list[dict]:
                    return [
                        {
                            "object_id": 900,
                            "class_id": 1002,
                            "class_name": "Drawing",
                            "category": "drawing",
                            "name": "shared.pdf",
                            "file_name": "shared.pdf",
                            "file_type": "PDF",
                            "file_state": "发布",
                        }
                    ]

                def download_version(self, document: dict, *, version_object_id=None) -> str:
                    return pdf_src

            svc = SharedAndTimeoutService()
            with self.assertRaises(QueryCancelledError):
                svc.export_drawings_by_code_list(["01.A", "01.CANCEL"], out_dir)

            summary = svc.export_drawings_by_code_list(["01.A", "01.B", "01.TIMEOUT"], out_dir)
            self.assertEqual(summary["exported_count"], 1)
            self.assertEqual(summary["no_doc_codes"], [])
            self.assertEqual(summary["missing_codes"], [])
            statuses = {r["part_identity"]: r["status"] for r in summary["records"]}
            self.assertEqual(statuses["01.TIMEOUT"], "查询失败")

            summary_str = svc.export_drawings_by_code_list("01.A", out_dir)
            self.assertEqual(summary_str["exported_count"], 1)


if __name__ == "__main__":
    unittest.main()

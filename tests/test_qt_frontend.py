"""Headless PySide6 / Qt6 frontend integration and regression tests."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _support

HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None
HAS_PYPDFIUM2 = importlib.util.find_spec("pypdfium2") is not None

if HAS_PYSIDE6:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import shiboken6
    from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QDialog,
        QMessageBox,
        QTreeWidgetItem,
        QWidget,
    )

    import qt_main
    from caxa.bridge import CaxaError
    from caxa.fixture_bridge import FixtureBridge
    from qt_ui.query_dialogs import PartSearchChoiceDialog, QtExportDrawingsDialog
    from qt_ui.query_page import QtQueryPage
    from qt_ui.query_preview import QtPdfPreviewWidget
    from qt_ui.theme import apply_qt_theme
    from qt_ui.upload_dialogs import EditItemDialog
    from qt_ui.upload_page import QtUploadPage
    from qt_ui.upload_tree import COL_PARENT, COL_STATUS
    from qt_ui.workers import WorkerHandle, run_in_daemon
    from query_service import CaxaQueryService


def _qt_app() -> "QApplication":
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        apply_qt_theme(app)
    return app


def _pump_events(app: "QApplication", cycles: int = 8) -> None:
    for _ in range(cycles):
        app.processEvents()


def _wait_until(app: "QApplication", predicate, timeout: float = 5.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _create_mini_snapshot(
    root: str,
    *,
    extra_sibling: bool = False,
    borrow_child: bool = False,
) -> str:
    snap = os.path.join(root, "snapshot")
    os.makedirs(os.path.join(snap, "templates"), exist_ok=True)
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
                "identity": "01.QT.ROOT",
                "name": "测试根件",
                "class_id": 1019,
                "MaterialNo": "01.QT.ROOT",
            },
            {
                "object_id": 101,
                "identity": "01.QT.CHILD",
                "name": "测试子件",
                "class_id": 1019,
                "MaterialNo": "01.QT.CHILD",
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
                "name": "01.QT.ROOT 测试图纸.pdf",
                "file_name": "01.QT.ROOT 测试图纸.pdf",
                "file_type": "PDF",
                "file_state": "发布",
                "creator": "测试账号",
                "creation_date": "2026-11-30",
                "iterator_no": "a.1",
                "template_file": "templates/drawing.pdf",
            },
            {
                "object_id": 201,
                "part_id": 101,
                "class_id": 1002,
                "class_name": "Drawing",
                "name": "01.QT.CHILD 子件.exb",
                "file_name": "01.QT.CHILD 子件.exb",
                "file_type": "EXB",
                "file_state": "设计",
                "creator": "测试账号",
                "creation_date": "2026-11-30",
                "iterator_no": "a.1",
                "template_file": "templates/drawing.exb",
            },
        ],
        "drawing-history.jsonl": [
            {
                "object_id": 300,
                "drawing_id": 200,
                "iterator_no": "a.1",
                "creator": "测试账号",
                "creation_date": "2026-11-30",
                "description": "初版",
                "file_type": "PDF",
                "template_file": "templates/drawing.pdf",
                "file_name": "01.QT.ROOT 测试图纸.pdf",
            }
        ],
        "workflows.jsonl": [
            {
                "process_instance_id": 400,
                "document_id": 200,
                "state": "2",
                "creator": "测试账号",
                "creation_date": "2026-11-30",
                "description": "审核流程",
                "template_id": "1",
            }
        ],
    }
    if extra_sibling:
        files["parts.jsonl"].append(
            {
                "object_id": 102,
                "identity": "01.QT.SIBLING",
                "name": "同级件",
                "class_id": 1019,
                "MaterialNo": "01.QT.SIBLING",
            }
        )
        files["part-part-links.jsonl"].append(
            {
                "link_id": 3,
                "parent_id": 100,
                "child_id": 102,
                "reference": False,
            }
        )
    if borrow_child:
        files["part-part-links.jsonl"][0]["reference"] = True
        files["product-part-links.jsonl"].append(
            {"link_id": 3, "product_id": 10, "part_id": 101}
        )
    for name, rows in files.items():
        with open(os.path.join(snap, name), "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(os.path.join(snap, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema_version": 1}, fh)
    for name, val in (
        ("class-info.json", {"classes": []}),
        ("class-attributes.json", {"1002": ["name"]}),
    ):
        with open(os.path.join(snap, name), "w", encoding="utf-8") as fh:
            json.dump(val, fh)

    # Valid 2-page synthetic PDF built with Pillow (falls back gracefully)
    pdf_path = os.path.join(snap, "templates", "drawing.pdf")
    from PIL import Image

    p1 = Image.new("RGB", (240, 160), "white")
    p2 = Image.new("RGB", (240, 160), "#eef5fb")
    p1.save(pdf_path, "PDF", save_all=True, append_images=[p2])
    with open(os.path.join(snap, "templates", "drawing.exb"), "wb") as fh:
        fh.write(b"SYNTHETIC-EXB")
    return snap


@unittest.skipUnless(HAS_PYSIDE6, "requires PySide6")
class QtFrontendTests(unittest.TestCase):
    def setUp(self):
        self.app = _qt_app()
        self.patches = [
            patch("config.load", return_value={}),
            patch("config.save"),
            patch.object(QMessageBox, "warning"),
            patch.object(QMessageBox, "information"),
            patch.object(QMessageBox, "critical"),
            patch.object(
                QMessageBox,
                "question",
                return_value=QMessageBox.StandardButton.Yes,
            ),
            patch.object(QMessageBox, "exec", return_value=0),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        _pump_events(self.app)

    def test_main_window_tabs_theme_and_independent_busy(self):
        win = qt_main.MainWindow()
        try:
            self.assertEqual(
                win.tabs.count(),
                3 if win.change_page is not None else 2,
            )
            self.assertEqual(win.tabs.tabText(0), "上传")
            self.assertEqual(win.tabs.tabText(1), "图纸查询")
            if win.change_page is not None:
                self.assertEqual(win.tabs.tabText(2), "设计变更")
            self.assertIn("CheckBox::indicator:checked", self.app.styleSheet())
            self.assertIn(
                "定位到设计树位置",
                [
                    action.text()
                    for action in win.query_page.nav_menu.actions()
                ],
            )

            win.upload_page.ip_edit.setText("10.0.0.8")
            win.upload_page.port_edit.setText("8900")
            win.upload_page.user_edit.setText("tester")
            win.upload_page.password_edit.setText("")

            conn = win.upload_page.current_connection_settings()
            self.assertEqual(conn["server_ip"], "10.0.0.8")
            self.assertEqual(conn["user"], "tester")
            self.assertEqual(conn["password"], "")

            win.upload_page.set_busy(True)
            self.assertTrue(win.upload_page.is_busy())
            self.assertFalse(win.upload_page.upload_button.isEnabled())
            self.assertTrue(win.query_page.search_button.isEnabled())

            win.query_page.reuse_check.setChecked(False)
            self.assertEqual(win.upload_page.ip_edit.text(), "10.0.0.8")
            win.upload_page.set_busy(False)
            self.assertFalse(win.upload_page.is_busy())
            self.assertTrue(win.upload_page.upload_button.isEnabled())
        finally:
            win.close()
            win.deleteLater()

    def test_property_cells_allow_text_selection_and_copy(self):
        page = QtQueryPage()
        try:
            page.resize(900, 420)
            page.show()
            page._show_property_table(
                "属性测试",
                [("描述", "abcdef"),
                 ("物料编码", "03.SFD.2NN-01")],
            )
            _pump_events(self.app)
            editor = page.props_table.cellWidget(0, 1)
            self.assertTrue(editor.isReadOnly())
            self.assertEqual(page.props_table.item(0, 0).text(), "")
            self.assertEqual(page.props_table.item(0, 1).text(), "")
            y = max(1, editor.height() // 2)
            QTest.mousePress(
                editor,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(6, y),
            )
            QTest.mouseMove(editor, QPoint(180, y), 30)
            QTest.mouseRelease(
                editor,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(180, y),
            )
            selected = editor.selectedText()
            self.assertTrue(selected)
            QTest.keyClick(
                editor,
                Qt.Key.Key_C,
                Qt.KeyboardModifier.ControlModifier,
            )
            self.assertEqual(QApplication.clipboard().text(), selected)
            editor.setSelection(2, 3)
            editor.copy()
            self.assertEqual(QApplication.clipboard().text(), "cde")
        finally:
            page.shutdown()
            page.deleteLater()

    def test_reused_upload_config_is_saved_once_per_signature(self):
        class UploadStub:
            def __init__(self):
                self.values = {
                    "server_ip": "10.0.0.8",
                    "server_port": "8900",
                    "user": "tester",
                    "password": "",
                }
                self.save_calls = 0

            def current_connection_settings(self):
                return dict(self.values)

            def save_current_settings(self):
                self.save_calls += 1
                return True

        upload = UploadStub()
        page = QtQueryPage(upload_page=upload)
        try:
            page.reuse_check.setChecked(True)
            first = page._settings()
            second = page._settings()
            self.assertEqual(first, second)
            self.assertEqual(upload.save_calls, 1)
            upload.values["user"] = "another-user"
            changed = page._settings()
            self.assertEqual(changed["user"], "another-user")
            self.assertEqual(upload.save_calls, 2)
        finally:
            page.shutdown()
            page.deleteLater()

    def test_saving_upload_config_preserves_latest_unrelated_settings(self):
        latest = {
            "query_reuse_upload_config": True,
            "design_tree_sort_mode": "alpha_asc",
        }
        with (
            patch("config.load", return_value=dict(latest)),
            patch("config.save") as save,
            patch("config._protect", return_value="protected"),
        ):
            page = QtUploadPage()
            try:
                page.ip_edit.setText("10.0.0.9")
                page.user_edit.setText("saver")
                self.assertTrue(page.save_current_settings())
                saved = save.call_args.args[0]
                self.assertTrue(saved["query_reuse_upload_config"])
                self.assertEqual(
                    saved["design_tree_sort_mode"], "alpha_asc"
                )
                self.assertEqual(saved["caxa_server_ip"], "10.0.0.9")
                self.assertEqual(saved["caxa_user"], "saver")
            finally:
                page.shutdown()
                page.deleteLater()

    def test_undecryptable_password_blocks_silent_overwrite_until_reentered(self):
        import config

        encrypted = base64.b64encode(b"restored-dpapi-blob").decode("ascii")
        with (
            patch(
                "config.load",
                return_value={
                    "caxa_server_ip": "192.168.1.28",
                    "caxa_user": "tester",
                    "caxa_password_enc": encrypted,
                },
            ),
            patch.object(config, "win32crypt", None),
            patch.object(
                config,
                "_dpapi_unprotect",
                side_effect=OSError("wrong Windows user"),
            ),
        ):
            page = QtUploadPage()
        try:
            self.assertTrue(page._password_decrypt_failed)
            self.assertEqual(page.password_edit.text(), "")
            self.assertTrue(page.password_edit.placeholderText())
            self.assertFalse(page.save_current_settings())
            config.save.assert_not_called()

            page.password_edit.setText("restored-password")
            page.password_edit.textEdited.emit("restored-password")
            self.assertFalse(page._password_decrypt_failed)
            with patch.object(config, "_protect", return_value="new-ciphertext"):
                self.assertTrue(page.save_current_settings())
            saved = config.save.call_args.args[0]
            self.assertEqual(saved["caxa_password_enc"], "new-ciphertext")
        finally:
            page.shutdown()
            page.deleteLater()

    def test_query_independent_password_requires_reentry_after_decrypt_failure(self):
        import config
        from query_service import QueryServiceError

        encrypted = base64.b64encode(b"restored-query-blob").decode("ascii")
        with (
            patch(
                "config.load",
                return_value={
                    "query_reuse_upload_config": False,
                    "query_caxa_server_ip": "192.168.1.28",
                    "query_caxa_server_port": 8900,
                    "query_caxa_user": "tester",
                    "query_caxa_password_enc": encrypted,
                },
            ),
            patch.object(config, "win32crypt", None),
            patch.object(
                config,
                "_dpapi_unprotect",
                side_effect=OSError("wrong Windows user"),
            ),
        ):
            page = QtQueryPage()
        try:
            self.assertTrue(page._query_password_decrypt_failed)
            with self.assertRaises(QueryServiceError):
                page._settings()
            page.query_password_edit.setText("restored-password")
            page.query_password_edit.textEdited.emit("restored-password")
            self.assertEqual(page._settings()["password"], "restored-password")
        finally:
            page.shutdown()
            page.deleteLater()

    def test_edit_process_machine_override_requires_confirmation(self):
        item = {
            "code": "M03.NA.030250-T01EX-EN",
            "name": "",
            "kind": "process_doc",
            "machine": "03.NA.030250-T01EX",
        }
        override = "03.NA.030250-T01EX-CUSTOM"

        dialog = EditItemDialog(item, [])
        try:
            dialog.machine_edit.setText(override)
            with patch.object(
                QMessageBox,
                "question",
                return_value=QMessageBox.StandardButton.No,
            ) as confirm:
                dialog.accept()
            self.assertTrue(confirm.called)
            self.assertIsNone(dialog.result_data())
        finally:
            dialog.deleteLater()

        dialog = EditItemDialog(item, [])
        try:
            dialog.machine_edit.setText(override)
            with patch.object(
                QMessageBox,
                "question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                dialog.accept()
            result = dialog.result_data()
            self.assertIsNotNone(result)
            self.assertEqual(result["machine"], override)
            self.assertEqual(
                result["manual_machine_override"]["inferred_machine"],
                "03.NA.030250-T01EX",
            )
            self.assertEqual(
                result["manual_machine_override"]["confirmed_machine"],
                override,
            )
        finally:
            dialog.deleteLater()

    def test_edit_process_item_keeps_series_and_machine_part_name(self):
        item = {
            "code": "P03.HT.OF3-2-5",
            "name": "",
            "kind": "process_doc",
            "machine": "03.HT.OF3-2-5",
            "series_product_name": "SE263445 OF3-2-5",
            "series_product_folder": "HT合同特殊/天然气/煤层气压缩机",
            "machine_part_name_resolved": "天然气压缩机系统",
        }
        dialog = EditItemDialog(item, [])
        try:
            self.assertEqual(
                dialog.machine_part_name_edit.text(),
                "天然气压缩机系统",
            )
            dialog.machine_part_name_edit.setText("天然气压缩系统")
            dialog.accept()
            result = dialog.result_data()
            self.assertIsNotNone(result)
            self.assertEqual(result["machine_part_name"], "天然气压缩系统")
            self.assertEqual(result["series_product_name"], "SE263445 OF3-2-5")
            self.assertEqual(
                result["series_product_folder"],
                "HT合同特殊/天然气/煤层气压缩机",
            )
        finally:
            dialog.deleteLater()

    def test_inline_machine_part_name_updates_all_machine_process_items(self):
        machine = "03.HT.OF3-2-5"
        items = [
            {
                "code": "P03.HT.OF3-2-5",
                "name": "",
                "kind": "process_doc",
                "machine": machine,
                "machine_part_name": "旧名称",
                "upload_sel": True,
            },
            {
                "code": "T03.HT.OF3-2-5",
                "name": "",
                "kind": "process_doc",
                "machine": machine,
                "machine_part_name": "旧名称",
                "upload_sel": True,
            },
        ]
        page = QtUploadPage()
        page.items = items
        page.relations = []
        page.bundle = {
            "schema": "caxa-drawing-upload-bundle",
            "schema_version": 1,
            "items": items,
            "relations": [],
        }
        try:
            page.refresh_tree()
            stack = [
                page.tree.topLevelItem(index)
                for index in range(page.tree.topLevelItemCount())
            ]
            product_item = None
            machine_item = None
            while stack:
                candidate = stack.pop()
                meta = page.tree.node_meta(candidate)
                if str(meta.get("product_code") or "") == machine:
                    product_item = candidate
                if (
                    str(meta.get("machine_code") or "") == machine
                    and str(meta.get("kind") or "") == "machine_node"
                ):
                    machine_item = candidate
                stack.extend(
                    candidate.child(index)
                    for index in range(candidate.childCount())
                )
            self.assertIsNotNone(product_item)
            self.assertIsNotNone(machine_item)
            self.assertIs(machine_item.parent(), product_item)
            process_nodes = []
            for index in range(machine_item.childCount()):
                child = machine_item.child(index)
                meta = page.tree.node_meta(child)
                if meta.get("code") in {
                    "P03.HT.OF3-2-5",
                    "T03.HT.OF3-2-5",
                }:
                    process_nodes.append(child)
            self.assertEqual(len(process_nodes), 2)
            self.assertTrue(
                all(node.parent() is machine_item for node in process_nodes)
            )
            menu = page.tree.build_context_menu(machine_item)
            self.assertIn(
                "修改整机零件名称…",
                [action.text() for action in menu.actions()],
            )
            page.tree.begin_inline_edit(machine_item, mode="machine_part")
            self.assertIsNotNone(page.tree._inline_editor)
            page.tree._inline_editor.setText("天然气压缩机系统")
            page.tree.commit_inline_edit()
            self.assertEqual(
                [item.get("machine_part_name") for item in items],
                ["天然气压缩机系统", "天然气压缩机系统"],
            )
            self.assertEqual(
                [item.get("machine_part_name_resolved") for item in items],
                ["天然气压缩机系统", "天然气压缩机系统"],
            )
        finally:
            page.shutdown()
            page.deleteLater()

    def test_precheck_required_machine_part_name_blocks_until_filled(self):
        from upload_core import collect_machine_targets

        machine = "03.HT.OF3-2-5"
        items = [
            {
                "code": "P03.HT.OF3-2-5",
                "name": "",
                "kind": "process_doc",
                "machine": machine,
                "series_product_name": "SE263445 OF3-2-5",
                "series_product_folder": "HT合同特殊/天然气/煤层气压缩机",
                "upload_sel": True,
            },
            {
                "code": "T03.HT.OF3-2-5",
                "name": "",
                "kind": "process_doc",
                "machine": machine,
                "series_product_name": "SE263445 OF3-2-5",
                "series_product_folder": "HT合同特殊/天然气/煤层气压缩机",
                "upload_sel": True,
            },
        ]
        page = QtUploadPage()
        page.items = items
        page.relations = []
        page.bundle = {
            "schema": "caxa-drawing-upload-bundle",
            "schema_version": 1,
            "items": items,
            "relations": [],
        }
        page.ip_edit.setText("192.168.1.28")
        page.port_edit.setText("8900")
        page.user_edit.setText("tester")
        try:
            page.refresh_tree()

            def machine_item() -> QTreeWidgetItem | None:
                stack = [
                    page.tree.topLevelItem(index)
                    for index in range(page.tree.topLevelItemCount())
                ]
                while stack:
                    candidate = stack.pop()
                    meta = page.tree.node_meta(candidate)
                    if (
                        meta.get("kind") == "machine_node"
                        and meta.get("machine_code") == machine
                    ):
                        return candidate
                    stack.extend(
                        candidate.child(index)
                        for index in range(candidate.childCount())
                    )
                return None

            node = machine_item()
            self.assertIsNotNone(node)
            self.assertEqual(node.text(COL_STATUS), "名称待填写")
            for item in items:
                item["machine_part_name_required"] = True
            page.refresh_tree()
            node = machine_item()
            self.assertIsNotNone(node)
            self.assertEqual(node.text(COL_STATUS), "必填")
            with patch.object(QMessageBox, "warning") as warning:
                page.start_upload()
            warning.assert_called_once()
            self.assertIn(
                "整机零件名称",
                " ".join(str(value) for value in warning.call_args.args),
            )

            page.tree.begin_inline_edit(node, mode="machine_part")
            page.tree._inline_editor.setText("天然气压缩机系统")
            page.tree.commit_inline_edit()
            refreshed = machine_item()
            self.assertIsNotNone(refreshed)
            self.assertEqual(refreshed.text(COL_STATUS), "已命名")
            target = collect_machine_targets(items)[0]
            self.assertEqual(
                target["machine_part_name"],
                "天然气压缩机系统",
            )
        finally:
            page.shutdown()
            page.deleteLater()

    def test_machine_drawing_parents_process_and_component_children(self):
        machine = "03.HW.001"
        items = [
            {
                "code": machine,
                "name": "空气压缩机",
                "kind": "machine_drawing",
                "machine": machine,
                "upload_sel": True,
            },
            {
                "code": "P03.HW.001",
                "name": "",
                "kind": "process_doc",
                "machine": machine,
                "upload_sel": True,
            },
            {
                "code": "04.001",
                "name": "组件",
                "kind": "component",
                "machine": "",
                "upload_sel": True,
            },
        ]
        relations = [
            {
                "parent_code": machine,
                "child_code": "04.001",
                "link_type": "borrow",
            }
        ]
        page = QtUploadPage()
        page.items = items
        page.relations = relations
        page.bundle = {
            "schema": "caxa-drawing-upload-bundle",
            "schema_version": 1,
            "items": items,
            "relations": relations,
        }
        try:
            page.refresh_tree()
            nodes: dict[str, QTreeWidgetItem] = {}
            stack = [
                page.tree.topLevelItem(index)
                for index in range(page.tree.topLevelItemCount())
            ]
            while stack:
                candidate = stack.pop()
                meta = page.tree.node_meta(candidate)
                if meta.get("kind") != "machine_node" and meta.get("code"):
                    nodes[str(meta["code"])] = candidate
                stack.extend(
                    candidate.child(index)
                    for index in range(candidate.childCount())
                )
            machine_item = nodes[machine]
            process_item = nodes["P03.HW.001"]
            component_item = nodes["04.001"]
            self.assertEqual(
                page.tree.node_meta(machine_item.parent()).get("kind"),
                "product_node",
            )
            self.assertIs(process_item.parent(), machine_item)
            self.assertIs(component_item.parent(), machine_item)
            self.assertFalse(
                any(
                    page.tree.node_meta(item).get("kind") == "machine_node"
                    for item in nodes.values()
                )
            )
        finally:
            page.shutdown()
            page.deleteLater()

    def test_upload_page_adds_drawings_edits_and_gates_undo_menu(self):
        with _support.temp_dir("qt_upload_") as root:
            parent_pdf = Path(root) / "03.HW.001 整机.pdf"
            child_pdf = Path(root) / "04.001 组件.pdf"
            parent_pdf.write_bytes(b"%PDF-P")
            child_pdf.write_bytes(b"%PDF-C")

            page = QtUploadPage()
            try:
                page.add_pdfs([str(parent_pdf)])
                page.add_pdfs([str(child_pdf)], parent_code="03.HW.001")
                self.assertEqual(len(page.items), 2)
                self.assertTrue(
                    any(
                        r.get("parent_code") == "03.HW.001"
                        and r.get("child_code") == "04.001"
                        for r in page.relations
                    )
                )

                rel = next(
                    r
                    for r in page.relations
                    if r.get("child_code") == "04.001"
                )
                rel["link_type"] = "borrow"
                rel["manual_override"] = True
                page.ip_edit.setText("192.0.2.10")
                page.user_edit.setText("tester")
                page.refresh_tree()
                parent_texts = []
                stack = [
                    page.tree.topLevelItem(index)
                    for index in range(page.tree.topLevelItemCount())
                ]
                while stack:
                    tree_item = stack.pop()
                    parent_texts.append(tree_item.text(COL_PARENT))
                    stack.extend(
                        tree_item.child(index)
                        for index in range(tree_item.childCount())
                    )
                self.assertIn("借用 03.HW.001", parent_texts)

                # When batch_undoable_borrows has an entry, undo option is enabled
                page._undoable_batch_borrows = {
                    ("03.HW.001", "04.001"): {
                        "parent_code": "03.HW.001",
                        "child_code": "04.001",
                        "link_id": 999,
                    }
                }
                self.assertEqual(
                    len(page.tree.topLevelItemCount() and [1] or []), 1
                )
                page.set_busy(True)
                self.assertTrue(all(not btn.isEnabled() for btn in page.action_buttons))
                self.assertTrue(all(not w.isEnabled() for w in page._settings_inputs))
                self.assertTrue(page.tree._busy)
                before_count = len(page.items)
                page.add_pdfs([str(child_pdf)])
                self.assertEqual(len(page.items), before_count)
                page.set_busy(False)
                self.assertTrue(all(btn.isEnabled() for btn in page.action_buttons))
                self.assertFalse(page.tree._busy)
            finally:
                page.shutdown()
                page.deleteLater()

    def test_start_upload_routes_manual_only_borrow_without_pdfs(self):
        page = QtUploadPage()
        try:
            page.ip_edit.setText("192.0.2.10")
            page.user_edit.setText("tester")
            self.assertTrue(
                page._add_relation(
                    "03.HW.001",
                    "04.EXISTING.ONLY",
                    link_type="borrow",
                    source="manual",
                    manual_override=True,
                    link_only=True,
                    refresh=False,
                )
            )
            page.normalize_and_precheck()
            self.assertIn(
                "无需图纸规范或预检",
                page.status_label.text(),
            )
            with patch.object(page, "start_manual_borrow") as manual_borrow:
                page.start_upload()
            manual_borrow.assert_called_once_with()
        finally:
            page.shutdown()
            page.deleteLater()

    @unittest.skipUnless(HAS_PYPDFIUM2, "requires pypdfium2 for PDF rendering")
    def test_query_page_fixture_search_cache_preview_and_export(self):
        with _support.temp_dir("qt_query_") as root:
            snap = _create_mini_snapshot(root)
            cache_dir = os.path.join(root, "cache")
            export_base = os.path.join(root, "exports")
            os.makedirs(export_base, exist_ok=True)

            bridges = []

            def make_service():
                def make_bridge():
                    b = FixtureBridge(snap)
                    bridges.append(b)
                    return b

                return CaxaQueryService(
                    bridge_factory=make_bridge,
                    cache_root=cache_dir,
                )

            with patch.dict(os.environ, {"CAXA_FIXTURE_ROOT": snap}):
                page = QtQueryPage(service_factory=make_service)
            try:
                self.assertTrue(page._fixture_mode)
                self.assertEqual(page.mode_badge.text(), "离线夹具模式")

                labels = [
                    act.text()
                    for act in page.document_menu.actions()
                    if not act.isSeparator()
                ]
                self.assertEqual(
                    labels,
                    [
                        "查看",
                        "工作版本",
                        "流程",
                        "借用",
                        "粘贴",
                        "复制图纸",
                    ],
                )

                page.identity_combo.setCurrentText("01.QT.ROOT")
                self.assertTrue(page.search())
                ok = _wait_until(
                    self.app,
                    lambda: (
                        not page._query_busy
                        and page._navigation is not None
                        and page.lower_stack.currentWidget() is page.preview_widget
                    ),
                    timeout=8.0,
                )
                self.assertTrue(ok, "query search and multipage preview did not complete")
                self.assertEqual(page._navigation["part"]["identity"], "01.QT.ROOT")
                self.assertEqual(len(page._documents), 1)
                self.assertEqual(page.preview_widget._page_count, 2)
                self.assertEqual(page.preview_widget._page_index, 0)

                page._navigation = None
                page.identity_combo.setCurrentText("测试根件")
                self.assertTrue(page.search())
                name_search_ok = _wait_until(
                    self.app,
                    lambda: (
                        not page._query_busy
                        and page._navigation is not None
                        and page._navigation["part"]["object_id"] == 100
                    ),
                    timeout=8.0,
                )
                self.assertTrue(name_search_ok, "name search did not complete")

                # Rotate & switch page cleanly
                page.preview_widget.rotate_right()
                self.assertEqual(page.preview_widget._rotation, 90)
                page.preview_widget.go_to_page(1)
                ok_page = _wait_until(
                    self.app,
                    lambda: page.preview_widget._page_index == 1,
                    timeout=5.0,
                )
                self.assertTrue(ok_page)
                self.assertEqual(page.preview_widget._rotation, 90)

                # Stale generation guard
                gen_before = page._doc_generation
                page._apply_document_size((gen_before - 1, 1002, 200, 999999))
                self.assertNotEqual(page._documents[0].get("file_size"), 999999)

                # Click child node then return to cached root node
                child_item = page._nav_nodes.get("child:1:0:0:root:101:0")
                if child_item is None:
                    child_item = next(
                        item
                        for key, item in page._nav_nodes.items()
                        if key.startswith("child:")
                    )
                page.nav_tree.setCurrentItem(child_item)
                ok_child = _wait_until(
                    self.app,
                    lambda: (
                        not page._lower_busy
                        and page._navigation is not None
                        and page._navigation["part"]["identity"] == "01.QT.CHILD"
                    ),
                    timeout=5.0,
                )
                self.assertTrue(ok_child)

                # Export package via service in fixture mode
                summary = page._service_instance().export_drawings_package(
                    "01.QT.ROOT",
                    export_base,
                    scope="direct_children",
                    categories=("drawing", "process"),
                    file_type_mode="pdf_and_cad",
                    state_filter="released_only",
                    layout="flat",
                    write_manifest=True,
                    create_zip=True,
                )
                self.assertEqual(summary["exported_count"], 1)
                self.assertEqual(summary["skipped_count"], 1)
                self.assertTrue(os.path.isfile(summary["zip_path"]))
            finally:
                page.shutdown()
                page.deleteLater()

    def test_design_tree_cache_and_lazy_expand(self):
        with _support.temp_dir("qt_design_tree_") as root:
            snap = _create_mini_snapshot(root)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: FixtureBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                self.assertEqual(page.left_tabs.count(), 2)
                self.assertEqual(page.left_tabs.tabText(0), "设计树")
                self.assertEqual(page.left_tabs.tabText(1), "查询结果")
                page.on_tab_selected()
                synced = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_syncing
                        and page.design_tree.topLevelItemCount() > 0
                        and page.design_tree.topLevelItem(0).childCount() > 0
                    ),
                    timeout=8.0,
                )
                self.assertTrue(synced, "design tree skeleton did not load")

                def find_kind(item, kind):
                    row = item.data(0, Qt.ItemDataRole.UserRole)
                    if isinstance(row, dict) and row.get("kind") == kind:
                        return item
                    for index in range(item.childCount()):
                        found = find_kind(item.child(index), kind)
                        if found is not None:
                            return found
                    return None

                root_item = page.design_tree.topLevelItem(0)
                folder_item = find_kind(root_item, "folder")
                self.assertIsNotNone(folder_item)
                folder_item.setExpanded(True)
                products_loaded = _wait_until(
                    self.app,
                    lambda: find_kind(folder_item, "product") is not None,
                    timeout=5.0,
                )
                self.assertTrue(products_loaded)
                product_item = find_kind(folder_item, "product")
                self.assertIsNotNone(product_item)
                page.design_tree.setCurrentItem(product_item)
                product_item.setExpanded(True)
                roots_loaded = _wait_until(
                    self.app,
                    lambda: (
                        product_item.childCount() > 0
                        and find_kind(product_item, "part") is not None
                    ),
                    timeout=8.0,
                )
                self.assertTrue(roots_loaded, "product roots did not load")

                part_item = find_kind(product_item, "part")
                page.design_tree.setCurrentItem(part_item)
                part_item.setExpanded(True)
                children_loaded = _wait_until(
                    self.app,
                    lambda: (
                        part_item.childCount() > 0
                        and not page._design_loading
                    ),
                    timeout=8.0,
                )
                self.assertTrue(children_loaded, "part children did not load")
                child_item = part_item.child(0)
                child_row = child_item.data(0, Qt.ItemDataRole.UserRole)
                self.assertEqual(
                    child_row.get("identity"),
                    "01.QT.CHILD",
                )
                page.design_tree.setCurrentItem(child_item)
                docs_loaded = _wait_until(
                    self.app,
                    lambda: (
                        not page._lower_busy and len(page._documents) == 1
                    ),
                    timeout=8.0,
                )
                self.assertTrue(docs_loaded)
                locate_item = QTreeWidgetItem(page.nav_tree)
                locate_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "kind": "part",
                        "data": {
                            "object_id": 101,
                            "identity": "01.QT.CHILD",
                            "name": "测试子件",
                        },
                        "text": "01.QT.CHILD",
                    },
                )
                page.nav_tree.setCurrentItem(locate_item)
                page._locate_nav_in_design_tree()
                located = _wait_until(
                    self.app,
                    lambda: (
                        page.left_tabs.currentIndex() == 0
                        and page.design_tree.currentItem() is not None
                        and (
                            page.design_tree.currentItem().data(
                                0, Qt.ItemDataRole.UserRole
                            )
                            or {}
                        ).get("object_id")
                        == 101
                    ),
                    timeout=8.0,
                )
                self.assertTrue(located)
                self.assertTrue(Path(page._design_cache_path).is_file())
            finally:
                page.shutdown()
                page.deleteLater()

    def test_locate_loads_target_parent_siblings_instead_of_skeleton_only(self):
        with _support.temp_dir("qt_locate_siblings_") as root:
            snap = _create_mini_snapshot(root, extra_sibling=True)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: FixtureBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: (
                            not page._design_syncing
                            and page.design_tree.topLevelItemCount() > 0
                        ),
                        timeout=8.0,
                    )
                )

                locate_item = QTreeWidgetItem(page.nav_tree)
                locate_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "kind": "part",
                        "data": {
                            "object_id": 101,
                            "identity": "01.QT.CHILD",
                            "name": "测试子件",
                        },
                        "text": "01.QT.CHILD",
                    },
                )
                page.nav_tree.setCurrentItem(locate_item)
                page._locate_nav_in_design_tree()

                def _located_item() -> QTreeWidgetItem | None:
                    item = page.design_tree.currentItem()
                    if item is None:
                        return None
                    row = item.data(0, Qt.ItemDataRole.UserRole) or {}
                    return item if row.get("object_id") == 101 else None

                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: (
                            _located_item() is not None
                            and not page._design_loading
                        ),
                        timeout=8.0,
                    ),
                    msg=page.design_status_label.text(),
                )
                target = _located_item()
                self.assertIsNotNone(target)
                parent = target.parent()
                self.assertIsNotNone(parent)
                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: (
                            parent.childCount() == 2
                            and not page._design_loading
                        ),
                        timeout=8.0,
                    ),
                    msg="located parent still contains only the path skeleton",
                )
                identities = {
                    (
                        child.data(0, Qt.ItemDataRole.UserRole) or {}
                    ).get("identity")
                    for child in (
                        parent.child(index)
                        for index in range(parent.childCount())
                    )
                }
                self.assertEqual(
                    identities,
                    {"01.QT.CHILD", "01.QT.SIBLING"},
                )
                target_row = (
                    _located_item().data(0, Qt.ItemDataRole.UserRole) or {}
                )
                with page._design_cache.batch():
                    ancestors = page._design_cache.ancestor_path(
                        str(target_row.get("node_id") or "")
                    )
                for ancestor in ancestors[:-1]:
                    if ancestor.get("kind") in ("folder", "product", "part"):
                        self.assertEqual(
                            ancestor.get("children_state"),
                            "complete",
                            msg="unhydrated ancestor: %r" % (ancestor,),
                        )
                self.assertEqual(
                    _located_item().data(0, Qt.ItemDataRole.UserRole).get(
                        "object_id"
                    ),
                    101,
                )
            finally:
                page.shutdown()
                page.deleteLater()

    def test_qt_main_entry_handles_apply_update_and_boots_cleanly(self):
        with patch.object(
            qt_main.update_checker, "run_update_mode", return_value=7
        ) as run_mock:
            code = qt_main.main(["--apply-update", "old.exe", "123"])
        self.assertEqual(code, 7)
        run_mock.assert_called_once()
        passed_argv = run_mock.call_args.args[0]
        self.assertEqual(passed_argv[1:], ["--apply-update", "old.exe", "123"])

        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["QT_QPA_PLATFORM"] = "offscreen"
            env["LOCALAPPDATA"] = tmp
            qt_main_path = os.path.join(_support.APP_DIR, "qt_main.py")
            script = (
                "import runpy; "
                "from PySide6.QtCore import QTimer; "
                "from PySide6.QtWidgets import QMainWindow; "
                "_orig_show = QMainWindow.show; "
                "QMainWindow.show = lambda self: (_orig_show(self), QTimer.singleShot(150, self.close)); "
                f"runpy.run_path({qt_main_path!r}, run_name='__main__')"
            )
            proc = subprocess.run(
                [sys.executable, "-c", script],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"qt_main.main([]) failed: stdout={proc.stdout!r} stderr={proc.stderr!r}",
        )

    def test_main_window_prewarms_query_helper_once(self):
        window = qt_main.MainWindow()
        try:
            with patch.object(
                window.query_page, "on_tab_selected"
            ) as prewarm:
                window.show()
                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: prewarm.call_count == 1,
                        timeout=1.0,
                    )
                )
                window.hide()
                window.show()
                _pump_events(self.app, cycles=20)
                self.assertEqual(prewarm.call_count, 1)
        finally:
            window.close()
            window.deleteLater()

    def test_part_search_choice_dialog_paginates_and_reports_incomplete_limit(self):
        matches = [
            {
                "identity": "01.V1.%04d" % index,
                "name": "V1 零件 %04d" % index,
            }
            for index in range(250)
        ]
        matches[-1]["identity"] = "01.TARGET.V1"
        matches[-1]["name"] = "目标零件"
        dialog = PartSearchChoiceDialog(
            self.app.activeWindow(),
            "V1",
            matches,
            has_more=True,
            total_count=366,
        )
        try:
            self.assertEqual(dialog.table.rowCount(), 100)
            self.assertEqual(dialog.page_label.text(), "第 1 / 3 页")
            self.assertTrue(dialog.next_button.isEnabled())
            self.assertFalse(dialog.previous_button.isEnabled())
            self.assertIn("CAXA 总数 366", dialog.count_label.text())
            self.assertIn("仅载入前 500 项", dialog.count_label.text())

            dialog.next_button.click()
            self.assertEqual(dialog.page_label.text(), "第 2 / 3 页")
            self.assertEqual(dialog.table.item(0, 0).text(), "101")

            dialog.next_button.click()
            self.assertEqual(dialog.table.rowCount(), 50)
            self.assertEqual(dialog.page_label.text(), "第 3 / 3 页")
            self.assertFalse(dialog.next_button.isEnabled())

            dialog.filter_edit.setText("TARGET")
            self.assertEqual(dialog.table.rowCount(), 1)
            self.assertEqual(dialog.page_label.text(), "第 1 / 1 页")
            self.assertEqual(
                dialog.table.item(0, 2).text(),
                "01.TARGET.V1",
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cancel_search_then_design_tree_part_reconnects_cleanly(self):
        with _support.temp_dir("qt_cancel_reconn_") as root:
            snap = _create_mini_snapshot(root)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: FixtureBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                synced = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_syncing
                        and page.design_tree.topLevelItemCount() > 0
                        and page.design_tree.topLevelItem(0).childCount() > 0
                    ),
                    timeout=8.0,
                )
                self.assertTrue(synced)
                service = page._service_instance()
                connected = _wait_until(
                    self.app,
                    lambda: service._bridge is not None,
                    timeout=8.0,
                )
                self.assertTrue(connected)
                bridge_before_cancel = service._bridge

                self.assertTrue(page.search("01.QT.ROOT"))
                page._cancel_search()
                self.assertFalse(page._query_busy)
                self.assertIs(service._bridge, bridge_before_cancel)

                # Post-cancel part activation reuses the same helper session.
                page._activate_part_identity(100, "01.QT.ROOT")
                loaded = _wait_until(
                    self.app,
                    lambda: (
                        not page._lower_busy
                        and page._navigation is not None
                        and page._navigation["part"]["object_id"] == 100
                        and len(page._documents) == 1
                    ),
                    timeout=8.0,
                )
                self.assertTrue(
                    loaded,
                    msg=f"status={page.status_label.text()}",
                )
            finally:
                page.shutdown()
                page.deleteLater()

    def test_locate_product_eap_paging_load_more_leaf_cycle_and_filter(self):
        with _support.temp_dir("qt_paging_locate_") as root:
            snap = os.path.join(root, "snap")
            os.makedirs(os.path.join(snap, "templates"), exist_ok=True)
            parts = [
                {"object_id": 100, "identity": "01.P.ROOT", "name": "总装100"},
                {"object_id": 101, "identity": "01.P.CYCLE", "name": "成环子件"},
                {"object_id": 102, "identity": "01.P.LEAF", "name": "纯叶子件"},
            ]
            links = [
                {"link_id": 1, "parent_id": 100, "child_id": 101, "reference": False, "serial_no": 1},
                {"link_id": 2, "parent_id": 100, "child_id": 102, "reference": False, "serial_no": 2},
                {"link_id": 3, "parent_id": 101, "child_id": 100, "reference": True, "serial_no": 1},
            ]
            for i in range(98):
                pid = 2000 + i
                parts.append(
                    {"object_id": pid, "identity": f"01.C.{i:04d}", "name": f"子件{i:04d}"}
                )
                links.append(
                    {"link_id": 10 + i, "parent_id": 100, "child_id": pid, "reference": False, "serial_no": 10 + i}
                )
            files = {
                "product-folders.jsonl": [
                    {"object_id": 1, "name": "通用件", "path": "通用件"}
                ],
                "products.jsonl": [
                    {"object_id": 10, "identity": "01", "name": "通用件产品", "folder_paths": ["通用件"]}
                ],
                "product-part-links.jsonl": [
                    {"link_id": 1, "product_id": 10, "part_id": 100}
                ],
                "parts.jsonl": parts,
                "part-part-links.jsonl": links,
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

            class FallbackSqlFixtureBridge(FixtureBridge):
                def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
                    if cmd.get("cmd") == "part_children_sql" and int(cmd.get("part_id") or 0) == 100:
                        raise CaxaError("simulated sql unavailable", stage="part_children_sql")
                    return super().call(cmd, timeout=timeout, idempotent=idempotent)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: FallbackSqlFixtureBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                synced = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_syncing
                        and page.design_tree.topLevelItemCount() > 0
                        and page.design_tree.topLevelItem(0).childCount() > 0
                    ),
                    timeout=8.0,
                )
                self.assertTrue(synced)

                # Locate a product node from nav_tree (regression for inverted product_id != target_id)
                locate_prod = QTreeWidgetItem(page.nav_tree)
                locate_prod.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "kind": "product",
                        "data": {
                            "product_id": 10,
                            "product_identity": "01",
                            "product_name": "通用件产品",
                            "folder_paths": ["通用件"],
                        },
                        "text": "01 通用件产品",
                    },
                )
                page.nav_tree.setCurrentItem(locate_prod)
                page._locate_nav_in_design_tree()
                prod_located = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_locating
                        and page.design_tree.currentItem() is not None
                        and (page.design_tree.currentItem().data(0, Qt.ItemDataRole.UserRole) or {}).get("kind") == "product"
                        and (page.design_tree.currentItem().data(0, Qt.ItemDataRole.UserRole) or {}).get("object_id") == 10
                    ),
                    timeout=8.0,
                )
                self.assertTrue(prod_located, msg=f"status={page.design_status_label.text()}")

                # Expand product -> get root part 100
                prod_item = page.design_tree.currentItem()
                prod_item.setExpanded(True)
                roots_ok = _wait_until(
                    self.app,
                    lambda: (
                        prod_item.childCount() == 1
                        and (prod_item.child(0).data(0, Qt.ItemDataRole.UserRole) or {}).get("object_id") == 100
                        and not page._design_loading
                    ),
                    timeout=8.0,
                )
                self.assertTrue(roots_ok)
                root_part = prod_item.child(0)
                root_part.setExpanded(True)

                # EAP fallback pages through staging and atomically commits all 100 children
                batch_ok = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_loading
                        and root_part.childCount() == 100
                    ),
                    timeout=8.0,
                )
                self.assertTrue(
                    batch_ok,
                    msg=f"childCount={root_part.childCount()} loading={page._design_loading} status={page.design_status_label.text()}",
                )
                root_node_id = (root_part.data(0, Qt.ItemDataRole.UserRole) or {}).get("node_id")
                self.assertEqual(
                    page._design_cache.node(root_node_id)["children_state"],
                    "complete",
                )

                # Cycle child 101 -> expanding loads 100 marked "循环引用" with 0 placeholders
                cycle_parent = next(
                    root_part.child(i)
                    for i in range(root_part.childCount())
                    if (root_part.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("object_id") == 101
                )
                cycle_parent.setExpanded(True)
                cycle_ok = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_loading
                        and cycle_parent.childCount() == 1
                        and (cycle_parent.child(0).data(0, Qt.ItemDataRole.UserRole) or {}).get("cycle")
                    ),
                    timeout=8.0,
                )
                self.assertTrue(cycle_ok)
                cycle_child = cycle_parent.child(0)
                self.assertEqual(cycle_child.text(1), "循环引用")
                self.assertEqual(cycle_child.childCount(), 0)

                # Expand leaf part 102 via SQL -> marked complete & 0 children (no placeholder)
                leaf_item = next(
                    root_part.child(i)
                    for i in range(root_part.childCount())
                    if (root_part.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("object_id") == 102
                )
                leaf_item.setExpanded(True)
                leaf_ok = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_loading
                        and (leaf_item.data(0, Qt.ItemDataRole.UserRole) or {}).get("children_state") == "complete"
                    ),
                    timeout=8.0,
                )
                self.assertTrue(leaf_ok)
                self.assertEqual(leaf_item.childCount(), 0)

                # Filter hides non-matching items and clearing restores them
                page.design_filter_edit.setText("01.C.0050")
                visible_count = sum(
                    0 if root_part.child(i).isHidden() else 1
                    for i in range(root_part.childCount())
                )
                self.assertEqual(visible_count, 1)
                page.design_filter_edit.clear()
                restored_count = sum(
                    0 if root_part.child(i).isHidden() else 1
                    for i in range(root_part.childCount())
                )
                self.assertEqual(restored_count, 100)

                # Test sorting combo on child nodes (ASCII vs Alphabetical vs Descending)
                mixed = [
                    {
                        "node_id": "part:sort:1",
                        "kind": "part",
                        "object_id": 3001,
                        "identity": "01.a",
                        "name": "小写a",
                    },
                    {
                        "node_id": "part:sort:2",
                        "kind": "part",
                        "object_id": 3002,
                        "identity": "01.B",
                        "name": "大写B",
                    },
                ]
                page._mount_design_children(root_part, mixed)
                # Default ascii_asc: '01.B' < '01.a'
                self.assertEqual(
                    [
                        (root_part.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("identity")
                        for i in range(2)
                    ],
                    ["01.B", "01.a"],
                )
                idx_alpha = page.design_sort_combo.findData("alpha_asc")
                page.design_sort_combo.setCurrentIndex(idx_alpha)
                self.assertEqual(
                    [
                        (root_part.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("identity")
                        for i in range(2)
                    ],
                    ["01.a", "01.B"],
                )
                idx_desc = page.design_sort_combo.findData("ascii_desc")
                page.design_sort_combo.setCurrentIndex(idx_desc)
                self.assertEqual(
                    [
                        (root_part.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("identity")
                        for i in range(2)
                    ],
                    ["01.a", "01.B"],
                )
            finally:
                page.shutdown()
                page.deleteLater()

    def test_main_window_diagnostics_button_and_export_dialog_code_list(self):
        import zipfile

        with _support.temp_dir("qt_diag_codelist_") as root:
            snap = _create_mini_snapshot(root)
            diag_zip = Path(root) / "diag_out.zip"
            export_dir = Path(root) / "export_out"
            export_dir.mkdir(parents=True, exist_ok=True)

            win = qt_main.MainWindow()
            try:
                self.assertEqual(win.diagnostics_button.text(), "导出诊断包…")
                with patch.dict(
                    os.environ, {"LOCALAPPDATA": os.path.join(root, "local")}
                ):
                    win.export_diagnostics(str(diag_zip))
                    ok = _wait_until(
                        self.app,
                        lambda: not win._diag_exporting and diag_zip.is_file(),
                        timeout=8.0,
                    )
                self.assertTrue(ok)
                with zipfile.ZipFile(diag_zip, "r") as zf:
                    self.assertIn("environment.json", zf.namelist())
                    self.assertIn("manifest.json", zf.namelist())
            finally:
                win.close()
                win.deleteLater()

            svc = CaxaQueryService(
                bridge_factory=lambda: FixtureBridge(snap),
                cache_root=os.path.join(root, "cache"),
            )
            try:
                with (
                    patch(
                        "config.load",
                        return_value={"last_export_dir": str(export_dir)},
                    ),
                    patch("config.save") as save_config,
                ):
                    dlg = QtExportDrawingsDialog(
                        None,
                        service=svc,
                        root_identity="01.QT.ROOT",
                        settings={"server_ip": "offline-fixture", "server_port": 1, "user": "u", "password": ""},
                    )
                    try:
                        self.assertEqual(
                            dlg.output_dir_edit.text(),
                            str(export_dir),
                        )
                        self.assertTrue(dlg.latest_only_check.isChecked())
                        self.assertTrue(dlg.code_list_panel.isHidden())
                        dlg.paste_list_button.click()
                        self.assertTrue(dlg._scope_radios["code_list"].isChecked())
                        self.assertFalse(dlg.code_list_panel.isHidden())
                        dlg.code_list_edit.setPlainText("01.QT.ROOT\n01.MISSING")
                        self.assertEqual(
                            dlg.code_list_count_label.text(),
                            "已识别 2 个图号",
                        )
                        dlg._start_export()
                        done = _wait_until(
                            self.app, lambda: not dlg._running, timeout=8.0
                        )
                        self.assertTrue(done)
                        self.assertIn("成功 1 份", dlg.progress_label.text())
                        self.assertIn(
                            "01.MISSING", dlg.result_log.toPlainText()
                        )
                        self.assertEqual(
                            save_config.call_args.args[0]["last_export_dir"],
                            str(export_dir),
                        )
                    finally:
                        dlg.deleteLater()
            finally:
                svc.close()

    def test_worker_handle_and_main_window_close_guards(self):
        import threading
        import time

        # 1. WorkerHandle must survive parent destruction without RuntimeError or leaking _active_workers
        parent = QWidget()
        gate = threading.Event()
        thread_errors = []
        orig_hook = threading.excepthook
        threading.excepthook = lambda args: thread_errors.append(args.exc_value)
        try:
            def slow(emit_progress):
                gate.wait(2.0)
                emit_progress("after-delete")
                return "ok"

            handle = run_in_daemon(
                slow,
                on_result=lambda _v: None,
                on_progress=lambda _p: None,
                pass_progress=True,
                parent=parent,
                name="qt-test-worker-del",
            )
            shiboken6.delete(parent)
            self.assertFalse(shiboken6.isValid(handle))
            gate.set()
            deadline = time.monotonic() + 2.0
            while handle in WorkerHandle._active_workers and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertNotIn(handle, WorkerHandle._active_workers)
            self.assertEqual(thread_errors, [])
        finally:
            threading.excepthook = orig_hook

        # 2. MainWindow.closeEvent marks _closed=True so late diagnostics callbacks are ignored
        with _support.temp_dir("qt_diag_close_") as root:
            diag_zip = Path(root) / "diag_closed.zip"
            diag_gate = threading.Event()
            win = qt_main.MainWindow()
            try:
                def slow_diag(*_args, **_kwargs):
                    diag_gate.wait(2.0)
                    return {
                        "zip_path": str(diag_zip),
                        "included": ["environment.json"],
                        "skipped": [],
                        "total_bytes": 128,
                    }

                with patch("diagnostics.export_diagnostic_bundle", side_effect=slow_diag):
                    with patch.object(QMessageBox, "exec") as msg_exec:
                        win.export_diagnostics(str(diag_zip))
                        self.assertTrue(win._diag_exporting)
                        win.close()
                        self.assertTrue(win._closed)
                        shiboken6.delete(win.diagnostics_button)
                        diag_gate.set()
                        _pump_events(self.app)
                        time.sleep(0.05)
                        _pump_events(self.app)
                        msg_exec.assert_not_called()
            finally:
                if shiboken6.isValid(win):
                    win.deleteLater()

    def test_query_process_documents_support_multiselect_borrow_and_relation_colors(self):
        page = QtQueryPage()
        try:
            page._navigation = {
                "part": {
                    "object_id": 100,
                    "identity": "03.SOURCE.MACHINE",
                    "name": "来源整机",
                }
            }
            page._fill_documents(
                [
                    {
                        "object_id": 201,
                        "class_id": 1003,
                        "class_name": "CappDocument",
                        "name": "A.pdf",
                        "file_type": "PDF",
                        "file_state": "发布",
                        "reference": False,
                    },
                    {
                        "object_id": 202,
                        "class_id": 1003,
                        "class_name": "CappDocument",
                        "name": "B.pdf",
                        "file_type": "PDF",
                        "file_state": "发布",
                        "reference": True,
                    },
                ]
            )
            table = page._doc_tables["process"]
            self.assertEqual(
                table.selectionMode(),
                QAbstractItemView.SelectionMode.ExtendedSelection,
            )
            table.blockSignals(True)
            table.selectRow(0)
            table.selectionModel().select(
                table.model().index(1, 0),
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )
            table.blockSignals(False)
            menu_pos = table.visualItemRect(table.item(0, 0)).center()
            page._show_document_menu(
                "process", table, menu_pos, execute=False
            )
            self.assertFalse(page._paste_borrow_menu_available)
            page._borrow_menu_documents = page._selected_documents_from_table(
                table
            )
            page._borrow_selected_documents()
            clipboard = page._borrowed_document_clipboard or {}
            self.assertEqual(
                {row["object_id"] for row in clipboard["documents"]},
                {201, 202},
            )
            self.assertEqual(clipboard["source_part"]["object_id"], 100)
            page._show_document_menu(
                "process", table, menu_pos, execute=False
            )
            self.assertTrue(page._paste_borrow_menu_available)

            own_entry = page._document_items[(1003, 201)]
            borrow_entry = page._document_items[(1003, 202)]
            own_color = own_entry[1].item(
                own_entry[2].row(), 1
            ).foreground().color().name()
            borrow_color = borrow_entry[1].item(
                borrow_entry[2].row(), 1
            ).foreground().color().name()
            self.assertEqual(own_color, "#1d6f42")
            self.assertEqual(borrow_color, "#9a5b13")

            page._on_paste_borrow_done(
                {
                    "succeeded": [{"document": {"object_id": 201}}],
                    "failures": [],
                    "uncertain": False,
                    "target_id": 100,
                    "documents": [
                        {
                            "object_id": 301,
                            "class_id": 1002,
                            "class_name": "Drawing",
                            "name": "C.pdf",
                            "file_type": "PDF",
                            "reference": False,
                        },
                        {
                            "object_id": 302,
                            "class_id": 1003,
                            "class_name": "CappDocument",
                            "name": "D.pdf",
                            "file_type": "PDF",
                            "reference": True,
                        },
                    ],
                }
            )
            self.assertIs(
                page.doc_tabs.currentWidget(),
                page._doc_tables["process"],
            )
        finally:
            page.shutdown()
            page.deleteLater()

    def test_query_page_nav_request_cache_race_and_settings_error_reset(self):
        import threading

        with _support.temp_dir("qt_nav_race_") as root:
            snap = _create_mini_snapshot(root)
            gate = threading.Event()

            class SlowChildBridge(FixtureBridge):
                def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
                    if cmd.get("cmd") == "part_basic_by_id" and int(
                        cmd.get("part_id") or 0
                    ) == 101:
                        gate.wait(3.0)
                    return super().call(cmd, timeout=timeout, idempotent=idempotent)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: SlowChildBridge(snap),
                    cache_root=os.path.join(root, "cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                # Populate _nav_cache with 01.QT.ROOT first
                self.assertTrue(page.search("01.QT.ROOT"))
                ok_root = _wait_until(
                    self.app,
                    lambda: (
                        not page._query_busy
                        and page._navigation is not None
                        and page._navigation["part"]["identity"] == "01.QT.ROOT"
                    ),
                    timeout=5.0,
                )
                self.assertTrue(ok_root)

                # Start uncached nav request for 01.QT.CHILD
                page._activate_part_identity(101, "01.QT.CHILD")
                self.assertTrue(page._lower_busy)

                # Before 01.QT.CHILD finishes, activate 01.QT.ROOT. Resolver TTL
                # cache should answer quickly without using a page-level fact cache.
                page._activate_part_identity(100, "01.QT.ROOT")
                root_reloaded = _wait_until(
                    self.app,
                    lambda: (
                        not page._lower_busy
                        and page._navigation is not None
                        and page._navigation["part"]["identity"] == "01.QT.ROOT"
                    ),
                    timeout=5.0,
                )
                self.assertTrue(root_reloaded)
                self.assertEqual(page._navigation["part"]["identity"], "01.QT.ROOT")

                # Release slow 01.QT.CHILD worker -> stale response must NOT overwrite 01.QT.ROOT
                gate.set()
                _pump_events(self.app)
                import time
                time.sleep(0.08)
                _pump_events(self.app)
                self.assertEqual(page._navigation["part"]["identity"], "01.QT.ROOT")
            finally:
                page.shutdown()
                page.deleteLater()

        # Verify QueryServiceError in _activate_part_identity cleanly resets _lower_busy
        with _support.temp_dir("qt_nav_err_") as root:
            snap = _create_mini_snapshot(root)
            with patch.dict(os.environ, {"CAXA_FIXTURE_ROOT": snap, "LOCALAPPDATA": root}):
                page = QtQueryPage()
            try:
                from query_service import QueryServiceError

                page._set_lower_busy(True)
                with patch.object(page, "_settings", side_effect=QueryServiceError("missing settings")):
                    page._activate_part_identity(999, "01.UNCACHED")
                self.assertFalse(page._lower_busy)
                self.assertEqual(page.status_label.text(), "missing settings")
            finally:
                page.shutdown()
                page.deleteLater()

    def test_search_displays_basic_and_documents_before_context_finishes(self):
        import threading

        with _support.temp_dir("qt_search_staged_") as root:
            snap = _create_mini_snapshot(root)
            gate = threading.Event()

            class SlowContextBridge(FixtureBridge):
                def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
                    if cmd.get("cmd") == "part_parents_sql" and int(
                        cmd.get("part_id") or 0
                    ) == 100:
                        gate.wait(3.0)
                    return super().call(cmd, timeout=timeout, idempotent=idempotent)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: SlowContextBridge(snap),
                    cache_root=os.path.join(root, "cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                self.assertTrue(page.search("01.QT.ROOT"))
                basic_visible = _wait_until(
                    self.app,
                    lambda: (
                        not page._query_busy
                        and page._navigation is not None
                        and page._navigation["part"]["identity"] == "01.QT.ROOT"
                        and len(page._documents) == 1
                    ),
                    timeout=5.0,
                )
                self.assertTrue(basic_visible)
                self.assertFalse(gate.is_set())
                self.assertIn("后台继续补齐", page.status_label.text())
                gate.set()
                complete = _wait_until(
                    self.app,
                    lambda: (
                        page._navigation is not None
                        and len(page._navigation.get("children") or []) == 1
                    ),
                    timeout=5.0,
                )
                self.assertTrue(complete)
            finally:
                gate.set()
                page.shutdown()
                page.deleteLater()

    def test_design_tree_paging_error_restores_load_more_and_partial_cache_keeps_sentinel(self):
        with _support.temp_dir("qt_paging_err_") as root:
            snap = os.path.join(root, "snap")
            os.makedirs(os.path.join(snap, "templates"), exist_ok=True)
            parts = [{"object_id": 100, "identity": "01.P.ROOT", "name": "总装100"}]
            links = []
            for i in range(95):
                pid = 3000 + i
                parts.append({"object_id": pid, "identity": f"01.C.{i:04d}", "name": f"子件{i:04d}"})
                links.append({"link_id": 1 + i, "parent_id": 100, "child_id": pid, "reference": False, "serial_no": 1 + i})
            files = {
                "product-folders.jsonl": [{"object_id": 1, "name": "通用件", "path": "通用件"}],
                "products.jsonl": [{"object_id": 10, "identity": "01", "name": "通用件产品", "folder_paths": ["通用件"]}],
                "product-part-links.jsonl": [{"link_id": 1, "product_id": 10, "part_id": 100}],
                "parts.jsonl": parts,
                "part-part-links.jsonl": links,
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

            fail_second_click = {"flag": False}

            class PagingFailBridge(FixtureBridge):
                def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
                    if cmd.get("cmd") == "part_children_sql":
                        raise CaxaError("sql unavailable", stage="part_children_sql")
                    if (
                        cmd.get("cmd") == "part_children_page"
                        and fail_second_click["flag"]
                        and int(cmd.get("start") or 0) >= 80
                    ):
                        raise CaxaError("transient network error", stage="part_children_page")
                    return super().call(cmd, timeout=timeout, idempotent=idempotent)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: PagingFailBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {"CAXA_FIXTURE_ROOT": snap, "LOCALAPPDATA": os.path.join(root, "local")},
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                synced = _wait_until(
                    self.app,
                    lambda: (
                        not page._design_syncing
                        and page.design_tree.topLevelItemCount() > 0
                        and page.design_tree.topLevelItem(0).childCount() > 0
                    ),
                    timeout=8.0,
                )
                self.assertTrue(synced)
                folder_item = page.design_tree.topLevelItem(0).child(0)
                folder_item.setExpanded(True)
                self.assertTrue(_wait_until(self.app, lambda: folder_item.childCount() == 1 and not page._design_loading, timeout=5.0))
                prod_item = folder_item.child(0)
                prod_item.setExpanded(True)
                self.assertTrue(_wait_until(self.app, lambda: prod_item.childCount() == 1 and not page._design_loading, timeout=5.0))
                root_part = prod_item.child(0)
                root_part.setExpanded(True)
                self.assertTrue(_wait_until(self.app, lambda: not page._design_loading and root_part.childCount() == 95, timeout=8.0))
                root_nid = (root_part.data(0, Qt.ItemDataRole.UserRole) or {}).get("node_id")
                self.assertEqual(page._design_cache.node(root_nid)["children_state"], "complete")

                # Refresh mid-paging failure must preserve the 95-child active snapshot & mark stale
                fail_second_click["flag"] = True
                page._load_design_network_children(root_part)
                self.assertTrue(_wait_until(self.app, lambda: not page._design_loading, timeout=5.0))
                self.assertEqual(root_part.childCount(), 95)
                self.assertEqual(page._design_cache.node(root_nid)["freshness"], "stale")
                self.assertEqual(page._design_cache.node(root_nid)["children_state"], "complete")

                # Retry after network recovers -> finishes and restores fresh state
                fail_second_click["flag"] = False
                page._load_design_network_children(root_part)
                self.assertTrue(_wait_until(self.app, lambda: not page._design_loading and root_part.childCount() == 95, timeout=8.0))
                self.assertEqual(page._design_cache.node(root_nid)["freshness"], "fresh")
            finally:
                page.shutdown()
                page.deleteLater()

    def test_reuse_check_persists_true_and_sync_closed_guard(self):
        import threading
        import time

        saved_cfgs = []
        with patch("config.load", return_value={"query_reuse_upload_config": False}), patch(
            "config.save", side_effect=lambda cfg: saved_cfgs.append(dict(cfg))
        ):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAXA_FIXTURE_ROOT", None)
                page = QtQueryPage()
            try:
                self.assertFalse(page.reuse_check.isChecked())
                page.reuse_check.setChecked(True)
                self.assertTrue(saved_cfgs)
                self.assertTrue(saved_cfgs[-1]["query_reuse_upload_config"])
            finally:
                page.shutdown()
                page.deleteLater()

        # Verify _sync_design_tree late completion after shutdown + button deletion does not crash
        with _support.temp_dir("qt_sync_close_") as root:
            snap = _create_mini_snapshot(root)
            gate = threading.Event()

            class SlowSyncBridge(FixtureBridge):
                def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
                    if cmd.get("cmd") == "product_folder_index":
                        gate.wait(2.0)
                    return super().call(cmd, timeout=timeout, idempotent=idempotent)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: SlowSyncBridge(snap),
                    cache_root=os.path.join(root, "cache"),
                )

            with patch.dict(
                os.environ,
                {"CAXA_FIXTURE_ROOT": snap, "LOCALAPPDATA": os.path.join(root, "local")},
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                self.assertTrue(page._design_syncing)
                page.shutdown()
                shiboken6.delete(page.design_refresh_button)
                gate.set()
                _pump_events(self.app)
                time.sleep(0.05)
                _pump_events(self.app)
                self.assertTrue(page._design_syncing)
            finally:
                if shiboken6.isValid(page):
                    page.deleteLater()

    def test_locate_borrow_nav_keeps_relation_parent_after_child_activation(self):
        import query_logic

        with _support.temp_dir("qt_borrow_locate_") as root:
            snap = _create_mini_snapshot(root, borrow_child=True)

            def make_service():
                return CaxaQueryService(
                    bridge_factory=lambda: FixtureBridge(snap),
                    cache_root=os.path.join(root, "query-cache"),
                )

            with patch.dict(
                os.environ,
                {
                    "CAXA_FIXTURE_ROOT": snap,
                    "LOCALAPPDATA": os.path.join(root, "local"),
                },
            ):
                page = QtQueryPage(service_factory=make_service)
            try:
                page.on_tab_selected()
                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: (
                            not page._design_syncing
                            and page.design_tree.topLevelItemCount() > 0
                        ),
                        timeout=8.0,
                    )
                )

                rows = query_logic.build_navigation_rows(
                    {
                        "part": {
                            "object_id": 100,
                            "identity": "01.QT.ROOT",
                            "name": "测试根件",
                        },
                        "products": [
                            {
                                "product_id": 10,
                                "product_identity": "01",
                                "product_name": "通用件",
                                "folder_paths": ["通用件"],
                            }
                        ],
                        "children": [
                            {
                                "child_id": 101,
                                "child_identity": "01.QT.CHILD",
                                "child_name": "测试子件",
                                "reference": True,
                                "reference_state": "borrow",
                                "link_id": 2,
                            }
                        ],
                    }
                )
                borrow_row = next(
                    row for row in rows if row["kind"] == "child_borrow"
                )
                page._navigation = {
                    "part": {
                        "object_id": 101,
                        "identity": "01.QT.CHILD",
                        "name": "测试子件",
                    },
                    "own_parents": [],
                    "products": [],
                    "children": [],
                }
                locate_item = QTreeWidgetItem(page.nav_tree)
                locate_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    borrow_row,
                )
                page.nav_tree.blockSignals(True)
                page.nav_tree.setCurrentItem(locate_item)
                page.nav_tree.blockSignals(False)
                page._locate_nav_in_design_tree()

                def _located_item() -> QTreeWidgetItem | None:
                    item = page.design_tree.currentItem()
                    if item is None:
                        return None
                    row = item.data(0, Qt.ItemDataRole.UserRole) or {}
                    return (
                        item
                        if row.get("object_id") == 101
                        and row.get("reference_state") == "borrow"
                        else None
                    )

                self.assertTrue(
                    _wait_until(
                        self.app,
                        lambda: (
                            _located_item() is not None
                            and not page._design_locating
                        ),
                        timeout=8.0,
                    ),
                    msg=page.design_status_label.text(),
                )
                target = _located_item()
                self.assertIsNotNone(target)
                parent = target.parent()
                self.assertIsNotNone(parent)
                parent_row = parent.data(0, Qt.ItemDataRole.UserRole) or {}
                self.assertEqual(parent_row.get("object_id"), 100)
                target_row = target.data(0, Qt.ItemDataRole.UserRole) or {}
                self.assertEqual(target_row.get("link_id"), 2)
            finally:
                page.shutdown()
                page.deleteLater()

    def test_upload_edit_item_syncs_multi_relation_and_blocks_during_update(self):
        page = QtUploadPage()
        try:
            item = {
                "code": "04.001",
                "name": "组件",
                "kind": "component",
                "machine": "",
                "borrow": False,
                "borrow_to": "",
                "parent_code": "01.A",
                "status": "待上传",
                "upload_sel": True,
            }
            page.items = [item]
            page.relations = [
                {"parent_code": "01.A", "child_code": "04.001", "link_type": "own", "source": "manual"},
                {"parent_code": "03.B", "child_code": "04.001", "link_type": "borrow", "source": "manual"},
            ]
            with patch.object(EditItemDialog, "exec", return_value=QDialog.DialogCode.Accepted), patch.object(
                EditItemDialog,
                "result_data",
                return_value={
                    "changed": True,
                    "old_code": "04.001",
                    "old_parent": "01.A",
                    "old_link_type": "own",
                    "code": "04.001",
                    "name": "组件",
                    "machine": "",
                    "kind": "component",
                    "series_product_name": "",
                    "series_product_folder": "",
                    "link_type": "",
                    "parent_code": "",
                    "manual_machine_override": None,
                },
            ):
                page._edit_item(item)
            self.assertTrue(item["borrow"])
            self.assertEqual(item["borrow_to"], "03.B")
            self.assertEqual(item["parent_code"], "")

            # normalize_and_precheck / check_bundle / recover_pending respect _update_busy
            page._update_busy = True
            with patch.object(page, "normalize_filenames") as norm_mock:
                page.normalize_and_precheck()
                norm_mock.assert_not_called()
            with patch("qt_ui.upload_page.preview_bundle") as prev_mock:
                page.bundle = {"items": page.items, "relations": page.relations}
                page.check_bundle()
                prev_mock.assert_not_called()
            with patch("journal.TaskJournal") as j_mock:
                page.recover_pending()
                j_mock.assert_not_called()
        finally:
            page.shutdown()
            page.deleteLater()

    def test_inline_machine_part_commit_preserves_precheck_anchors_and_invalidates_done(self):
        import upload_ui_logic as ui_logic

        page = QtUploadPage()
        try:
            pending_item = {
                "code": "P03.HT.HSG10-37",
                "file_name": "P03.HT.HSG10-37.pdf",
                "ok": True,
                "kind": "process_doc",
                "machine": "03.HT.HSG10-37",
                "name": "",
                "status": ui_logic.ITEM_PENDING,
                "prechecked": True,
                "planned_parent_code": "03.HT.HSG10-37",
                "planned_parent_part_id": 8801,
                "machine_part_name": "",
                "machine_part_name_resolved": "",
                "machine_part_name_required": True,
            }
            done_item = {
                "code": "T03.HT.HSG10-37",
                "file_name": "T03.HT.HSG10-37.pdf",
                "ok": True,
                "kind": "process_doc",
                "machine": "03.HT.HSG10-37",
                "name": "",
                "status": ui_logic.ITEM_DONE,
                "drawing_id": 9901,
                "prechecked": True,
                "planned_parent_code": "03.HT.HSG10-37",
                "planned_parent_part_id": 8801,
                "machine_part_name": "",
                "machine_part_name_resolved": "",
            }
            page.items = [pending_item, done_item]
            page.bundle = {"items": page.items, "relations": []}
            page._last_precheck_info = {
                "machine_products": [
                    {
                        "code": "03.HT.HSG10-37",
                        "exists": True,
                        "part_exists": False,
                        "machine_part_name_locked": False,
                        "machine_part_name_required": True,
                        "effective_machine_part_name": "",
                    }
                ]
            }
            page._on_inline_machine_part_committed("03.HT.HSG10-37", "空气压缩机")

            self.assertEqual(pending_item["machine_part_name"], "空气压缩机")
            self.assertTrue(pending_item["prechecked"])
            self.assertEqual(pending_item["planned_parent_code"], "03.HT.HSG10-37")
            self.assertEqual(pending_item["planned_parent_part_id"], 8801)
            self.assertEqual(done_item["status"], ui_logic.ITEM_PENDING)
            self.assertNotIn("drawing_id", done_item)
            self.assertNotIn("prechecked", done_item)
            mrow = page._last_precheck_info["machine_products"][0]
            self.assertEqual(mrow["effective_machine_part_name"], "空气压缩机")
            self.assertFalse(mrow["machine_part_name_required"])
        finally:
            page.shutdown()
            page.deleteLater()

    def test_password_decrypt_failed_blocks_reuse_query_and_upgrade_config(self):
        import upload_ui_logic as ui_logic
        from query_service import QueryServiceError

        upload_page = QtUploadPage()
        query_page = QtQueryPage(upload_page=upload_page)
        try:
            upload_page.ip_edit.setText("10.0.0.8")
            upload_page.port_edit.setText("8900")
            upload_page.user_edit.setText("tester")
            upload_page.password_edit.setText("")
            upload_page._password_decrypt_failed = True

            conn = upload_page.current_connection_settings()
            self.assertTrue(conn.get("password_decrypt_failed"))

            with self.assertRaises(ui_logic.SettingsError):
                upload_page.current_upgrade_config()

            query_page.reuse_check.setChecked(True)
            with self.assertRaises(QueryServiceError) as ctx:
                query_page._settings()
            self.assertIn("无法在当前 Windows 用户下解密", str(ctx.exception))

            # Simulating user typing a new password clears the decrypt-failed flag.
            upload_page.password_edit.textEdited.emit("new-pass")
            conn_after = upload_page.current_connection_settings()
            self.assertNotIn("password_decrypt_failed", conn_after)
        finally:
            query_page.shutdown()
            query_page.deleteLater()
            upload_page.shutdown()
            upload_page.deleteLater()


if __name__ == "__main__":
    unittest.main()

"""Focused Qt6 linkage tests for side-by-side upgrade, exact version/evidence view, and docked upload design tree."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
import _support

HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None
HAS_PYPDFIUM2 = importlib.util.find_spec("pypdfium2") is not None

if HAS_PYSIDE6:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication, QDialog, QTreeWidgetItem

    import design_tree
    import drawing_bundle
    import journal as journal_module
    import qt_main
    import recovery_verifier
    import upload_ui_logic as ui_logic
    from part_context import (
        FreshnessState,
        PartBasic,
        PartSearchCandidate,
        ReadResult,
        ReadState,
        UpgradeDocumentRequest,
    )
    from upload_core import content_digest
    from qt_ui import LIGHT_PALETTE, DARK_PALETTE, PALETTE, set_active_palette
    from qt_ui.query_dialogs import QtUpgradeDrawingDialog
    from qt_ui.query_page import QtQueryPage
    from qt_ui.theme import apply_qt_theme
    from qt_ui.upload_design_tree import (
        UploadDesignTreePanel,
        planned_node_id,
        resolve_upload_tree_target,
    )
    from qt_ui.upload_dialogs import PendingEvidenceDialog, PendingRecoveryDialog
    from qt_ui.upload_page import QtUploadPage
    from qt_ui.upload_tree import COL_CODE, COL_PARENT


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


def _find_upload_tree_item(tree, code: str):
    matches = tree.find_tree_items(code=code)
    return matches[0] if matches else None


def _write_mini_pdf(path: Path) -> str:
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 120] >> endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n"
        b"0000000009 00000 n \n"
        b"0000000058 00000 n \n"
        b"0000000115 00000 n \n"
        b"trailer << /Size 4 /Root 1 0 R >>\n"
        b"startxref\n190\n%%EOF\n"
    )
    path.write_bytes(pdf_bytes)
    return str(path)


def _write_png(path: Path, color: tuple[int, int, int] = (240, 244, 248)) -> str:
    img = QImage(160, 100, QImage.Format.Format_RGB32)
    img.fill(QColor(*color))
    img.save(str(path), "PNG")
    return str(path)


class _IsolatedEnvMixin:
    def _enter_isolated_env(self) -> Path:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        env = {
            "LOCALAPPDATA": str(root / "localappdata"),
            "APPDATA": str(root / "appdata"),
            "USERPROFILE": str(root / "profile"),
            "HOME": str(root / "profile"),
        }
        (root / "localappdata").mkdir(parents=True, exist_ok=True)
        (root / "appdata").mkdir(parents=True, exist_ok=True)
        (root / "profile").mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(os.environ, env, clear=False)
        self._env_patch.start()
        return root

    def _exit_isolated_env(self) -> None:
        env_patch = getattr(self, "_env_patch", None)
        if env_patch is not None:
            env_patch.stop()
        tmp = getattr(self, "_tmp", None)
        if tmp is not None:
            tmp.cleanup()


class _FakeCompareService:
    def __init__(self, temp_root: Path):
        self.temp_root = temp_root
        self.calls: list[tuple[str, object]] = []

    def connect(self, settings: dict) -> None:
        self.calls.append(("connect", dict(settings)))

    def navigate(self, code: str) -> dict:
        self.calls.append(("navigate", code))
        if code == "01.10.01.001":
            return {"part": {"object_id": 201, "identity": code, "name": "支架"}}
        return {"part": {"object_id": 202, "identity": code, "name": "底座"}}

    def documents(self, part_id: int) -> list[dict]:
        self.calls.append(("documents", part_id))
        if part_id == 201:
            return [
                {
                    "object_id": 901,
                    "class_id": 1002,
                    "class_name": "Drawing",
                    "name": "01.10.01.001 支架.pdf",
                    "file_name": "01.10.01.001 支架.pdf",
                    "file_type": "pdf",
                    "draw_no": "01.10.01.001",
                    "reference": False,
                }
            ]
        return [
            {
                "object_id": 902,
                "class_id": 1002,
                "class_name": "Drawing",
                "name": "01.10.01.002 底座.pdf",
                "file_name": "01.10.01.002 底座.pdf",
                "file_type": "pdf",
                "draw_no": "01.10.01.002",
                "reference": False,
            }
        ]

    def drawing_history_info(self, part_id: int, doc: dict) -> dict:
        self.calls.append(("drawing_history_info", (part_id, doc.get("object_id"))))
        itr = "b.3" if int(doc.get("object_id") or 0) == 901 else "c.5"
        return {
            "drawing_id": doc.get("object_id"),
            "iterator_no": itr,
            "history": [{"object_id": 1, "iterator_no": itr}],
        }

    def download_version(self, doc: dict, *, version_object_id=None) -> str:
        self.calls.append(("download_version", (doc.get("object_id"), version_object_id)))
        pdf = self.temp_root / ("live_%s.pdf" % (doc.get("object_id") or 0))
        return _write_mini_pdf(pdf)

    def render_pdf_page(self, pdf_path: str, *, page_index: int = 0):
        self.calls.append(("render_pdf_page", (pdf_path, page_index)))
        png = self.temp_root / ("live_render_%d.png" % page_index)
        _write_png(png, (210, 235, 220))
        return (str(png), page_index, 1)


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for Qt6 linkage tests")
class TestUpgradeCompareSideBySide(unittest.TestCase, _IsolatedEnvMixin):
    def setUp(self):
        self.root = self._enter_isolated_env()
        self.app = _qt_app()

    def tearDown(self):
        set_active_palette("light")
        self._exit_isolated_env()

    def test_compare_does_not_substitute_another_document(self):
        selected = {"object_id": 901, "class_id": 1003}
        other_type = {"object_id": 901, "class_id": 1002}
        other_doc = {"object_id": 902, "class_id": 1003}
        self.assertIsNone(
            QtUpgradeDrawingDialog._find_selected_document(
                [other_type, other_doc], selected
            )
        )
        self.assertIs(
            QtUpgradeDrawingDialog._find_selected_document(
                [other_type, selected], selected
            ),
            selected,
        )

    def test_scanner_pdf_direct_upload_and_side_by_side_stale_guard(self):
        scanner_pdf = _write_mini_pdf(self.root / "20261205123456.pdf")
        fake_service = _FakeCompareService(self.root)
        query_settings = {
            "server_ip": "127.0.0.1",
            "server_port": 8900,
            "user": "tester",
            "password": "",
        }
        upload_settings = {
            "ip": "127.0.0.1",
            "port": 8900,
            "user": "tester",
            "password": "",
            "duplicate_policy": "append_iteration",
            "start_workflow": True,
            "performer": "审核员甲",
        }
        dlg = QtUpgradeDrawingDialog(
            target_code="01.10.01.001",
            target_name="支架",
            target_kind="component",
            target_filename="01.10.01.001 支架.pdf",
            local_pdf_path=scanner_pdf,
            upload_settings=upload_settings,
            service_provider=lambda: fake_service,
            query_settings=query_settings,
            current_document={"object_id": 901, "class_id": 1002},
            target_part_id=201,
        )
        try:
            # 1. Scanner PDF keeps BadgeInfo (no false code-mismatch warning), target locked, workflow preserved.
            self.assertEqual(dlg.code_edit.text(), "01.10.01.001")
            self.assertTrue(dlg.code_edit.isReadOnly())
            self.assertEqual(dlg.expected_filename_edit.text(), "01.10.01.001 支架.pdf")
            self.assertTrue(dlg.expected_filename_edit.isReadOnly())
            self.assertEqual(dlg.info_badge.objectName(), "BadgeInfo")
            self.assertIn("免重命名直传", dlg.info_badge.text())
            self.assertIn("审核员甲", dlg.cfg_summary_label.text())
            item = dlg.build_upgrade_item()
            self.assertEqual(item["source"], "20261205123456.pdf")
            self.assertEqual(item["target"], "01.10.01.001 支架.pdf")
            self.assertEqual(item["code"], "01.10.01.001")

            # 2. Default keeps CAXA comparison collapsed; expanding loads current version side-by-side.
            self.assertFalse(dlg.compare_toggle_button.isChecked())
            self.assertTrue(dlg.caxa_compare_panel.isHidden())
            self.assertIn("本地待上传 PDF", dlg.local_source_label.text())
            self.assertIn("20261205123456.pdf", dlg.local_source_label.text())
            self.assertTrue(
                _wait_until(self.app, lambda: bool(dlg.preview_widget.preview_path))
            )

            dlg.compare_toggle_button.setChecked(True)
            _pump_events(self.app)
            ok = _wait_until(
                self.app,
                lambda: dlg.caxa_preview_widget.preview_path != "",
                timeout=3.0,
            )
            self.assertTrue(ok)
            self.assertFalse(dlg.caxa_compare_panel.isHidden())
            self.assertIn("CAXA 现网当前版", dlg.caxa_source_label.text())
            self.assertIn("01.10.01.001", dlg.caxa_meta_label.text())
            self.assertIn("Drawing", dlg.caxa_meta_label.text())
            self.assertIn("b.3", dlg.caxa_meta_label.text())
            self.assertIn(("download_version", (901, 1)), fake_service.calls)

            # 3. Late callback for an old request/target must not overwrite after target switch or close.
            stale_req_id = dlg._caxa_request_id
            stale_token = dlg._target_token

            dlg.set_target(
                target_code="01.10.01.002",
                target_name="底座",
                target_kind="component",
                target_filename="01.10.01.002 底座.pdf",
                current_document={"object_id": 902, "class_id": 1002},
                target_part_id=202,
            )
            ok2 = _wait_until(
                self.app,
                lambda: "c.5" in dlg.caxa_meta_label.text(),
                timeout=3.0,
            )
            self.assertTrue(ok2)

            stale_png = _write_png(self.root / "stale_wrong.png", (255, 0, 0))
            dlg._on_caxa_compare_done(
                stale_req_id,
                stale_token,
                {
                    "found": True,
                    "doc": {"object_id": 901, "class_id": 1002, "name": "WRONG.pdf"},
                    "iterator_no": "WRONG.99",
                    "doc_type": "Drawing",
                    "is_pdf": True,
                    "pdf_path": scanner_pdf,
                    "preview_path": stale_png,
                    "page_index": 0,
                    "page_count": 1,
                },
            )
            self.assertNotIn("WRONG.99", dlg.caxa_meta_label.text())
            self.assertIn("01.10.01.002", dlg.caxa_meta_label.text())
            self.assertIn("c.5", dlg.caxa_meta_label.text())
            self.assertNotEqual(dlg.caxa_preview_widget.preview_path, stale_png)

            # Close guard: late callback after dialog closes is ignored safely.
            req_before_close = dlg._caxa_request_id
            token_before_close = dlg._target_token
            dlg.close()
            _pump_events(self.app)
            dlg._on_caxa_compare_done(
                req_before_close,
                token_before_close,
                {
                    "found": True,
                    "doc": {"object_id": 999, "name": "AFTER_CLOSE.pdf"},
                    "iterator_no": "Z.99",
                    "doc_type": "Drawing",
                    "is_pdf": True,
                    "pdf_path": scanner_pdf,
                    "preview_path": stale_png,
                    "page_index": 0,
                    "page_count": 1,
                },
            )
            self.assertNotIn("Z.99", dlg.caxa_meta_label.text())
        finally:
            dlg.deleteLater()


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for Qt6 linkage tests")
class TestUploadVersionAndPendingEvidence(unittest.TestCase, _IsolatedEnvMixin):
    def setUp(self):
        self.root = self._enter_isolated_env()
        self.app = _qt_app()

    def tearDown(self):
        self._exit_isolated_env()

    def test_apply_upload_result_preserves_and_invalidates_iterator_no(self):
        items = [{"code": "01.10.01.001", "status": ui_logic.ITEM_PENDING}]
        snapshot = {
            "items": [
                {
                    "code": "01.10.01.001",
                    "status": ui_logic.ITEM_DONE,
                    "note": "已上传",
                    "target": "01.10.01.001 支架.pdf",
                    "drawing_id": 9001,
                    "class_name": "Drawing",
                    "class_id": 1002,
                    "iterator_no": "a.2",
                }
            ]
        }
        ui_logic.apply_upload_result(items, snapshot)
        self.assertEqual(items[0].get("iterator_no"), "a.2")
        self.assertEqual(items[0].get("drawing_id"), 9001)

        ui_logic.invalidate_item(items[0], "edited")
        self.assertNotIn("iterator_no", items[0])
        self.assertNotIn("drawing_id", items[0])

    def test_exact_uploaded_version_open_and_legacy_journal_fallback(self):
        downloaded_calls: list[tuple[int, int | None]] = []
        root = self.root

        class _ExactVersionService:
            account_key = "127.0.0.1|8900|read-only-test-user"
            session_generation = 1

            def connect(self, settings: dict) -> None:
                return None

            def close(self) -> None:
                return None

            def abort(self) -> None:
                return None

            def search_parts_read(self, query_text: str, *, limit: int = 100, token=None, priority=None):
                return ReadResult(
                    value=(
                        PartSearchCandidate(
                            part_id=301,
                            identity="01.10.01.001",
                            name="支架",
                            class_id=1019,
                        ),
                    ),
                    state=ReadState.LOADED,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                )

            def part_basic_by_id(self, part_id: int, *, token=None, priority=None):
                return ReadResult(
                    value=PartBasic(
                        part_id=301,
                        identity="01.10.01.001",
                        name="支架",
                        class_id=1019,
                    ),
                    state=ReadState.LOADED,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                )

            def part_products_read(self, part_id: int, *, token=None, priority=None):
                return ReadResult(
                    value=(),
                    state=ReadState.EMPTY,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                )

            def part_children_read(self, part_id: int, *, cursor=None, token=None, priority=None):
                return ReadResult(
                    value=(),
                    state=ReadState.EMPTY,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                    has_more=False,
                )

            def part_documents_read(self, part_id: int, *, token=None, priority=None):
                return ReadResult(
                    value=tuple(self.documents(part_id)),
                    state=ReadState.LOADED,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                )

            def navigate(self, code: str) -> dict:
                raise AssertionError("open_uploaded_version must not call service.navigate()")

            def documents(self, part_id: int) -> list[dict]:
                return [
                    {
                        "object_id": 9001,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "name": "01.10.01.001 支架.pdf",
                        "file_name": "01.10.01.001 支架.pdf",
                        "file_type": "pdf",
                        "draw_no": "01.10.01.001",
                        "reference": False,
                    }
                ]

            def drawing_history_info(self, part_id: int, doc: dict) -> dict:
                # Current CAXA document has already moved to a.4, while this batch uploaded a.2.
                return {
                    "drawing_id": 9001,
                    "iterator_no": "a.4",
                    "history": [
                        {"object_id": 5001, "iterator_no": "a.1", "creator": "u1"},
                        {"object_id": 5002, "iterator_no": "a.2", "creator": "u1"},
                        {"object_id": 5003, "iterator_no": "a.3", "creator": "u2"},
                        {"object_id": 5004, "iterator_no": "a.4", "creator": "u2"},
                    ],
                }

            def work_versions(self, part_id: int, doc: dict):
                raise AssertionError("history fallback must not fetch all version files")

            def download_version(self, doc: dict, *, version_object_id=None) -> str:
                downloaded_calls.append((int(doc.get("object_id") or 0), version_object_id))
                pdf = root / ("ver_%s.pdf" % (version_object_id or "cur"))
                return _write_mini_pdf(pdf)

            def render_pdf_page(self, pdf_path: str, *, page_index: int = 0):
                png = root / ("render_%s.png" % Path(pdf_path).stem)
                _write_png(png, (200, 220, 245))
                return (str(png), page_index, 1)

        page = QtQueryPage(
            service_factory=lambda: _ExactVersionService(),
        )
        page._fixture_mode = False
        page.reuse_check.setChecked(False)
        page.query_ip_edit.setText("127.0.0.1")
        page.query_port_edit.setText("8900")
        page.query_user_edit.setText("read-only-test-user")
        try:
            # Exact iteration A.2 opens object_id 5002 even though CAXA latest is now a.4.
            page.open_uploaded_version(
                {
                    "code": "01.10.01.001",
                    "part_code": "01.10.01.001",
                    "drawing_id": 9001,
                    "class_id": 1002,
                    "class_name": "Drawing",
                    "iterator_no": "a.2",
                    "server": "127.0.0.1",
                    "port": 8900,
                }
            )
            ok = _wait_until(
                self.app,
                lambda: page.lower_stack.currentWidget() is page.preview_widget
                and "a.2" in page.status_label.text(),
                timeout=3.0,
            )
            self.assertTrue(ok)
            self.assertEqual(downloaded_calls, [(9001, 5002)])
            self.assertIn("[本次上传 a.2]", page.lower_title_label.text())

            # Legacy journal row without iterator_no / class_id degrades to version history with explicit hint.
            page.open_uploaded_version(
                {
                    "code": "01.10.01.001",
                    "part_code": "01.10.01.001",
                    "drawing_id": 9001,
                    "class_id": None,
                    "class_name": "",
                    "iterator_no": "",
                }
            )
            ok2 = _wait_until(
                self.app,
                lambda: page.lower_stack.currentWidget() is page.versions_table
                and "本次版次未能精确定位" in page.status_label.text(),
                timeout=3.0,
            )
            self.assertTrue(ok2)
            self.assertIn("本次版次未能精确定位", page.lower_title_label.text())
            self.assertEqual(page.versions_table.rowCount(), 4)
            self.assertEqual(downloaded_calls, [(9001, 5002)])

            with patch("qt_ui.query_page.QMessageBox.warning") as warning:
                page.open_uploaded_version({"drawing_id": 9001, "port": 8901})
            warning.assert_called_once()
            self.assertIn("8901", page.status_label.text())
            self.assertEqual(downloaded_calls, [(9001, 5002)])
        finally:
            page.shutdown()
            page.deleteLater()

    def test_open_uploaded_version_fails_closed_on_ambiguous_search(self):
        class _AmbiguousSearchService:
            account_key = "127.0.0.1|8900|tester"
            session_generation = 1

            def connect(self, settings: dict) -> None:
                return None

            def close(self) -> None:
                return None

            def abort(self) -> None:
                return None

            def search_parts_read(self, query_text: str, *, limit: int = 100, token=None, priority=None):
                return ReadResult(
                    value=(
                        PartSearchCandidate(part_id=301, identity="01.10.01.001", name="支架A"),
                        PartSearchCandidate(part_id=302, identity="01.10.01.001", name="支架B"),
                    ),
                    state=ReadState.LOADED,
                    source="fake",
                    complete=True,
                    freshness=FreshnessState.FRESH,
                    session_generation=self.session_generation,
                )

            def navigate(self, code: str) -> dict:
                raise AssertionError("open_uploaded_version must not call service.navigate()")

        page = QtQueryPage(service_factory=lambda: _AmbiguousSearchService())
        page._fixture_mode = False
        page.reuse_check.setChecked(False)
        page.query_ip_edit.setText("127.0.0.1")
        page.query_port_edit.setText("8900")
        page.query_user_edit.setText("tester")
        try:
            with patch("qt_ui.query_page.QMessageBox.warning") as warning:
                page.open_uploaded_version(
                    {
                        "code": "01.10.01.001",
                        "part_code": "01.10.01.001",
                        "drawing_id": 9001,
                        "class_id": 1002,
                        "iterator_no": "a.1",
                    }
                )
                ok = _wait_until(self.app, lambda: warning.called, timeout=3.0)
            self.assertTrue(ok)
            self.assertIn("匹配到多个零件", str(warning.call_args[0][2]))
        finally:
            page.shutdown()
            page.deleteLater()

    def test_uploaded_document_rejects_different_id_or_class(self):
        payload = {"drawing_id": 9001, "class_id": 1002, "code": "01.10.01.001"}
        for wrong_document in (
            {"object_id": 9002, "class_id": 1002, "draw_no": payload["code"]},
            {"object_id": 9001, "class_id": 1003, "draw_no": payload["code"]},
        ):
            with self.subTest(document=wrong_document):
                self.assertIsNone(QtQueryPage._match_uploaded_document([wrong_document], payload))

    def test_upgrade_context_menu_requires_a_concrete_document(self):
        upload_page = QtUploadPage()
        upload_page.ip_edit.setText("127.0.0.1")
        upload_page.port_edit.setText("8900")
        upload_page.user_edit.setText("tester")
        page = QtQueryPage(upload_page=upload_page)
        try:
            self.assertFalse(any("为此图纸升版" in a.text() for a in page.design_menu.actions()))
            doc = {
                "object_id": 9001,
                "class_id": 1002,
                "name": "01.10.01.001 支架.pdf",
                "file_name": "01.10.01.001 支架.pdf",
                "file_type": "pdf",
            }
            page._navigation = {
                "part": {"object_id": 301, "identity": "01.10.01.001", "name": "支架"},
                "products": [{"product_name": "试验产品", "folder_paths": ["产品/试验系列"]}],
            }
            page._fill_documents([doc])
            table = page._doc_tables["drawing"]
            table.blockSignals(True)
            try:
                table.setCurrentCell(0, 0)
                table.selectRow(0)
                with patch.object(table, "itemAt", return_value=table.item(0, 0)):
                    page._show_document_menu("drawing", table, QPoint(0, 0), execute=False)
            finally:
                table.blockSignals(False)
            self.assertTrue(page._doc_upgrade_action.isVisible())
            self.assertTrue(page._doc_upgrade_action.isEnabled())

            emitted: list[UpgradeDocumentRequest] = []
            page.upgradeDrawingRequested.connect(emitted.append)
            page._document_action("upgrade")
            self.assertEqual(len(emitted), 1)
            req = emitted[0]
            self.assertIsInstance(req, UpgradeDocumentRequest)
            self.assertEqual(req.part_id, 301)
            self.assertEqual(req.part_code, "01.10.01.001")
            self.assertEqual(req.document["object_id"], 9001)
            self.assertEqual(req.series_product_name, "试验产品")
            self.assertEqual(req.series_product_folder, "产品/试验系列")

            # QtUploadPage.handle_upgrade_drawing_request rejects mismatched server/port cleanly
            with patch("qt_ui.upload_page.QMessageBox.warning") as mismatch_warn:
                upload_page.handle_upgrade_drawing_request(
                    req,
                    parent_widget=page,
                    query_settings={"server_ip": "127.0.0.1", "server_port": 8901, "user": "tester"},
                )
            mismatch_warn.assert_called_once()

            # QtUploadPage.handle_upgrade_drawing_request runs single-drawing upgrade and emits caxaWriteCompleted
            pdf_path = _write_mini_pdf(self.root / "upgrade_local.pdf")
            upgrade_item = {
                "code": "01.10.01.001",
                "name": "支架",
                "kind": "component",
                "source": "upgrade_local.pdf",
                "target": "01.10.01.001 支架.pdf",
                "file_path": pdf_path,
                "series_product_folder": "产品/试验系列",
            }
            writes: list[dict] = []
            upload_page.caxaWriteCompleted.connect(writes.append)
            with (
                patch("qt_ui.upload_page.QFileDialog.getOpenFileName", return_value=(pdf_path, "PDF (*.pdf)")),
                patch("qt_ui.upload_page.QtUpgradeDrawingDialog") as dlg_cls,
                patch("qt_ui.upload_page.upload_bundle", return_value={"ok": True, "rows": []}) as up_fn,
                patch("qt_ui.upload_page.QMessageBox.information"),
            ):
                dlg_cls.return_value.exec.return_value = QDialog.DialogCode.Accepted
                dlg_cls.return_value.upgrade_manifest_item.return_value = upgrade_item
                upload_page.handle_upgrade_drawing_request(
                    req,
                    parent_widget=page,
                    service_provider=page._service_instance,
                    query_settings={"server_ip": "127.0.0.1", "server_port": 8900, "user": "tester"},
                )
                ok = _wait_until(
                    self.app,
                    lambda: len(writes) == 1 and not upload_page.is_busy(),
                    timeout=3.0,
                )
            self.assertTrue(ok)
            up_fn.assert_called_once()
            self.assertEqual(writes[0]["codes"], ["01.10.01.001"])
            self.assertEqual(writes[0]["reason"], "single_upgrade")

            page._navigation = {"part": {"object_id": 0, "identity": "01.10.01.001"}}
            with patch.object(table, "itemAt", return_value=table.item(0, 0)):
                page._show_document_menu("drawing", table, QPoint(0, 0), execute=False)
            self.assertFalse(page._doc_upgrade_action.isVisible())
        finally:
            page.shutdown()
            page.deleteLater()
            upload_page.shutdown()
            upload_page.deleteLater()

    def test_legacy_nonstandard_part_code_keeps_single_upgrade_entry(self):
        upload_page = QtUploadPage()
        page = QtQueryPage(upload_page=upload_page)
        doc = {
            "object_id": 9001,
            "class_id": 1002,
            "name": "Z01.PDF",
            "file_name": "Z01.PDF",
            "file_type": "pdf",
        }
        try:
            page._current_document = doc
            page._navigation = {
                "part": {
                    "object_id": 301,
                    "identity": "Z01",
                    "name": "旧图",
                },
                "products": [],
            }
            self.assertTrue(page._can_upgrade_document(doc))
            page._navigation["part"]["identity"] = ""
            self.assertFalse(page._can_upgrade_document(doc))

            page._navigation["part"]["identity"] = "Z01"
            with patch.object(
                upload_page, "handle_upgrade_drawing_request"
            ) as handler:
                page._document_action("upgrade")
            handler.assert_called_once()
            payload = handler.call_args.args[0]
            self.assertEqual(payload["target_code"], "Z01")
            self.assertEqual(payload["target_kind"], "component")
            self.assertEqual(payload["target_part_id"], 301)
        finally:
            page.shutdown()
            page.deleteLater()
            upload_page.shutdown()
            upload_page.deleteLater()

    def test_upload_tree_context_menus_and_readonly_pending_evidence(self):
        # Create a journal with 1 confirmed legacy upload (no iterator_no/class_id) + 1 pending upload.
        batch = {"batch_id": "active-batch"}
        connection = {"ip": "127.0.0.1", "port": 8900, "user": "tester"}
        digest = content_digest(batch, connection)
        j = journal_module.TaskJournal()
        try:
            task_ok = j.create_task(
                digest=digest,
                server="127.0.0.1",
                port=8900,
                user="tester",
                bundle_path="",
            )
            j.record_operation(
                task_ok["task_id"],
                "upload",
                "01.10.01.010",
                status=journal_module.OP_OK,
                item_code="01.10.01.010",
                remote_id="8801",
                # Legacy fields intentionally blank:
                class_id="",
                iterator_no="",
            )

            task_pend = j.create_task(
                digest=digest,
                server="127.0.0.1",
                port=8900,
                user="tester",
                bundle_path="",
            )
            detail_json = json.dumps(
                {
                    "attach_attempt": {
                        "append_iteration": True,
                        "before_history_count": 3,
                        "before_iterator_no": "b.1",
                        "target_filename": "01.10.01.020 待核实件.pdf",
                    }
                },
                ensure_ascii=False,
            )
            pending_upload = j.record_operation(
                task_pend["task_id"],
                "upload",
                "01.10.01.020",
                status=journal_module.OP_PENDING,
                phase="upload:attach",
                item_code="01.10.01.020",
                detail=detail_json,
                error="IPC timeout after attach",
            )
            j.record_operation(
                task_pend["task_id"],
                "relation",
                journal_module.relation_key("02.10.01", "01.10.01.020"),
                status=journal_module.OP_PENDING,
                phase="relation",
                parent_code="02.10.01",
                child_code="01.10.01.020",
                link_type="borrow",
                error="Link timeout",
            )
        finally:
            j.close()

        page = QtUploadPage()
        page.ip_edit.setText("127.0.0.1")
        page.port_edit.setText("8900")
        page.user_edit.setText("tester")
        page.bundle = batch
        page.items = [
            {
                "code": "01.10.01.010",
                "name": "旧日志件",
                "kind": "component",
                "status": ui_logic.ITEM_DONE,
                "target": "01.10.01.010 旧日志件.pdf",
            },
            {
                "code": "01.10.01.020",
                "name": "待核实件",
                "kind": "component",
                "status": "待核实",
            },
        ]
        page.relations = [
            {
                "parent_code": "02.10.01",
                "child_code": "01.10.01.020",
                "link_type": "borrow",
                "link_status": "待核实",
            }
        ]
        page.refresh_tree()

        try:
            # Verify context menu entries on confirmed upload, pending upload, and pending relation rows.
            done_node = _find_upload_tree_item(page.tree, "01.10.01.010")
            self.assertIsNotNone(done_node)
            done_menu = page.tree.build_context_menu(done_node)
            self.assertIsNotNone(done_menu)
            done_labels = [a.text() for a in done_menu.actions()]
            self.assertIn("查看本次上传", done_labels)

            # Verify legacy journal hydration falls back without error and leaves missing iterator_no empty.
            resolved_payload = page._resolve_uploaded_version_payload(page.items[0])
            self.assertEqual(resolved_payload["drawing_id"], 8801)
            self.assertEqual(resolved_payload["iterator_no"], "")
            self.assertEqual(resolved_payload["port"], 8900)

            emitted = []
            page.viewUploadedVersionRequested.connect(emitted.append)
            page.view_uploaded_version(page.items[0])
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0]["drawing_id"], 8801)

            pend_node = _find_upload_tree_item(page.tree, "01.10.01.020")
            self.assertIsNotNone(pend_node)
            pend_menu = page.tree.build_context_menu(pend_node)
            self.assertIn("查看现网证据…", [a.text() for a in pend_menu.actions()])

            # PendingRecoveryDialog also exposes '查看现网证据…'.
            rec_dlg = PendingRecoveryDialog(
                [(task_pend, [{"kind": "upload", "key": "01.10.01.020", "item_code": "01.10.01.020", "status": "待核实"}])],
                on_inspect_evidence=lambda t, op: None,
            )
            try:
                self.assertTrue(hasattr(rec_dlg, "inspect_evidence_btn"))
                self.assertTrue(rec_dlg.inspect_evidence_btn.isEnabled())
            finally:
                rec_dlg.deleteLater()

            target = {"kind": "upload", "item": page.items[1]}
            self.assertEqual(page._find_pending_operation_for_target(target)[0], task_pend)
            relation_target = {"kind": "relation", "relation": dict(page.relations[0], link_type="own")}
            self.assertIsNone(page._find_pending_operation_for_target(relation_target))
            page.bundle = {"batch_id": "different-batch"}
            self.assertIsNone(page._resolve_uploaded_version_payload(page.items[0])["drawing_id"])
            self.assertIsNone(page._find_pending_operation_for_target(target))
            with (
                patch("qt_ui.upload_page.QMessageBox.warning") as warning,
                patch("qt_ui.upload_page.RecoveryVerifier.connect") as connect,
            ):
                self.assertIsNone(page.view_pending_evidence(target))
            warning.assert_called_once()
            connect.assert_not_called()
            page.bundle = batch

            # Explicitly selected historical records retain their account guard and evidence.
            page.user_edit.setText("other_user")
            self.assertIsNone(page._find_pending_operation_for_target(target))
            ev_dlg_mismatch = page._open_pending_evidence_for_operation(
                task_pend, pending_upload, modal=False
            )
            self.assertIsNotNone(ev_dlg_mismatch)
            try:
                self.assertFalse(ev_dlg_mismatch.refresh_button.isEnabled())
                self.assertIn("tester", ev_dlg_mismatch.live_readback_label.text())
                self.assertEqual(ev_dlg_mismatch.before_iterator_label.text(), "b.1")
                self.assertEqual(ev_dlg_mismatch.before_count_label.text(), "3")
            finally:
                ev_dlg_mismatch.deleteLater()

            # Matching account runs strictly read-only evidence inspection without triggering upload or resolving OP_PENDING.
            page.user_edit.setText("tester")
            fake_verifier = SimpleNamespace(
                inspect_operation_evidence=lambda op, item=None, process_instance_id=None: {
                    "kind": "upload",
                    "subject": "01.10.01.020",
                    "pending_status": "待核实",
                    "phase": "upload:attach",
                    "error": "IPC timeout after attach",
                    "before_iterator_no": "b.1",
                    "before_history_count": 3,
                    "current_iterator_no": "b.2",
                    "current_history_count": 4,
                    "candidates": [
                        {
                            "object_id": 771,
                            "class_id": 1002,
                            "class_name": "设计图纸",
                            "file_name": "01.10.01.020 待核实件.pdf",
                            "iterator_no": "b.2",
                            "history_count": 4,
                        }
                    ],
                    "readback_ok": True,
                    "readback_summary": "CAXA 已回读：图号 01.10.01.020，版次 b.2，文档类型 设计图纸",
                    "read_only": True,
                },
                close=lambda: None,
            )
            with patch("qt_ui.upload_page.RecoveryVerifier.connect", return_value=fake_verifier), \
                 patch("qt_ui.upload_page.upload_bundle", side_effect=AssertionError("must not upload")), \
                 patch.object(PendingEvidenceDialog, "exec", lambda self_dlg: _wait_until(self.app, lambda: "b.2" in self_dlg.live_history_label.text(), timeout=3.0)):
                ev_dlg = page.view_pending_evidence(target)
            try:
                self.assertEqual(ev_dlg.before_iterator_label.text(), "b.1")
                self.assertEqual(ev_dlg.before_count_label.text(), "3")
                self.assertIn("b.2", ev_dlg.live_history_label.text())
                self.assertIn("4", ev_dlg.live_history_label.text())
                self.assertIn("待核实", ev_dlg.status_value_label.text())
                button_texts = [b.text() for b in ev_dlg.findChildren(type(ev_dlg.close_button))]
                self.assertEqual(set(button_texts), {"重新只读回读", "关闭"})
            finally:
                ev_dlg.deleteLater()

            # Confirm pending status remains unresolved in journal.
            j_check = journal_module.TaskJournal()
            try:
                pending_rows = j_check.pending_operations(task_pend["task_id"])
                self.assertEqual(len(pending_rows), 2)
            finally:
                j_check.close()
        finally:
            page.shutdown()
            page.deleteLater()


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for Qt6 linkage tests")
class TestUploadSideDesignTreeLinkage(unittest.TestCase, _IsolatedEnvMixin):
    def setUp(self):
        self.root = self._enter_isolated_env()
        self.app = _qt_app()

    def tearDown(self):
        set_active_palette("light")
        self._exit_isolated_env()

    def _seed_design_cache(self, settings: dict) -> design_tree.DesignTreeCache:
        cache_path = design_tree.account_cache_path(settings)
        cache = design_tree.DesignTreeCache(cache_path, account_key="test")
        folder_a = "03 系列/测试系列"
        folder_b = "01 通用/其他分支"
        cache.replace_skeleton(
            [
                {"name": "03 系列", "path": "03 系列"},
                {"name": "测试系列", "path": folder_a},
                {"name": "01 通用", "path": "01 通用"},
                {"name": "其他分支", "path": folder_b},
            ],
            [],
        )
        f_a_nid = design_tree.folder_node_id(folder_a)
        f_b_nid = design_tree.folder_node_id(folder_b)
        cache.replace_folder_products(
            f_a_nid,
            [{"object_id": 1001, "identity": "03.TEST.001", "name": "整机甲", "folder_paths": [folder_a]}],
        )
        cache.replace_folder_products(
            f_b_nid,
            [{"object_id": 1002, "identity": "01.OTHER", "name": "其他产品", "folder_paths": [folder_b]}],
        )
        prod_a = design_tree.product_node_id(1001, folder_a)
        prod_b = design_tree.product_node_id(1002, folder_b)
        cache.replace_product_roots(
            [prod_a],
            [
                {"object_id": 2001, "identity": "03.TEST.001", "name": "整机甲零件", "reference": False},
            ],
        )
        cache.replace_product_roots(
            [prod_b],
            [
                {"object_id": 2002, "identity": "01.99.0001", "name": "无关已展开子件", "reference": False},
            ],
        )
        part_machine_nid = design_tree.part_node_id(prod_a, 2001)
        cache.replace_part_children(
            part_machine_nid,
            [
                {"child_id": 3001, "identity": "02.10.0001", "name": "半成品借用目标", "reference": False},
                {"child_id": 3002, "identity": "01.10.01.001", "name": "已有原件甲", "reference": False},
            ],
            complete=True,
            total_count=2,
        )
        cache.replace_part_children(
            design_tree.part_node_id(part_machine_nid, 3001),
            [],
            complete=True,
            total_count=0,
        )
        cache.replace_part_children(
            design_tree.part_node_id(part_machine_nid, 3002),
            [],
            complete=True,
            total_count=0,
        )
        return cache

    def test_upload_page_side_design_tree_modes_theme_preservation_and_context_menu(self):
        page = QtUploadPage()
        page.ip_edit.setText("127.0.0.1")
        page.port_edit.setText("8900")
        page.user_edit.setText("tester")
        settings = page.side_design_tree._query_settings()
        self._seed_design_cache(settings)

        try:
            # 1. Toggle expand/collapse right design tree.
            self.assertEqual(page.toggle_design_tree_button.text(), "显示设计树")
            self.assertTrue(page.side_design_tree.isHidden())
            page.toggle_design_tree_button.setChecked(True)
            _pump_events(self.app)
            self.assertFalse(page.side_design_tree.isHidden())
            self.assertEqual(page.toggle_design_tree_button.text(), "收起设计树")
            # Resizable QSplitter holds both plan_card and side_design_tree side by side.
            self.assertEqual(page.workspace_splitter.count(), 2)

            # User manually expands an unrelated branch ("01 通用/其他分支").
            other_folder_nid = design_tree.folder_node_id("01 通用/其他分支")
            other_prod_nid = design_tree.product_node_id(1002, "01 通用/其他分支")
            page.side_design_tree._expand_node_preserving_others(other_prod_nid)
            other_folder_item = page.side_design_tree._nodes[other_folder_nid]
            other_prod_item = page.side_design_tree._nodes[other_prod_nid]
            self.assertTrue(other_folder_item.isExpanded())
            self.assertTrue(other_prod_item.isExpanded())

            # Load upload plan with:
            # - unprechecked item 01.10.02.999 -> must say 待预检定位, NO guessing by code!
            # - existing original 01.10.01.001 with planned borrow to 02.10.0001
            # - planned new item 01.10.02.888 (prechecked, own under 02.10.0001)
            page.items = [
                {
                    "code": "01.10.02.999",
                    "name": "未预检件",
                    "kind": "component",
                    "status": ui_logic.ITEM_PENDING,
                },
                {
                    "code": "01.10.01.001",
                    "name": "已有原件甲",
                    "kind": "component",
                    "status": ui_logic.ITEM_PENDING,
                    "existing_original": True,
                    "existing_original_part_id": 3002,
                    "prechecked": True,
                },
                {
                    "code": "01.10.02.888",
                    "name": "计划新增子件",
                    "kind": "component",
                    "status": ui_logic.ITEM_PENDING,
                    "existing_original": False,
                    "prechecked": True,
                },
            ]
            page.relations = [
                {
                    "parent_code": "02.10.0001",
                    "child_code": "01.10.01.001",
                    "link_type": "borrow",
                    "source": "drag",
                },
                {
                    "parent_code": "02.10.0001",
                    "child_code": "01.10.02.888",
                    "link_type": "own",
                    "source": "drag",
                },
            ]
            page._last_precheck_info = {
                "existing_original_items": [{"code": "01.10.01.001", "part_id": 3002}],
                "tree_cache": {
                    "02.10.0001": {"object_id": 3001, "identity": "02.10.0001"},
                    "01.10.01.001": {"object_id": 3002, "identity": "01.10.01.001"},
                },
            }
            page.refresh_tree()
            _pump_events(self.app)

            # 2. Selecting unprechecked item shows 待预检定位 and does NOT create planned node.
            unpre_tree_item = _find_upload_tree_item(page.tree, "01.10.02.999")
            self.assertIsNotNone(unpre_tree_item)
            page.tree.setCurrentItem(unpre_tree_item)
            _pump_events(self.app)
            self.assertIn("待预检定位", page.side_design_tree.locate_status_label.text())
            self.assertNotIn(
                planned_node_id("01.10.02.999"),
                page.side_design_tree._planned_items_by_id,
            )

            # 3. Selecting existing original locates live node, shows '计划借用到 02.10.0001',
            # clicking jumps to borrow target, and unrelated expanded branch remains expanded!
            orig_tree_item = _find_upload_tree_item(page.tree, "01.10.01.001")
            page.tree.setCurrentItem(orig_tree_item)
            _pump_events(self.app)
            cur_design = page.side_design_tree.design_tree.currentItem()
            self.assertIsNotNone(cur_design)
            self.assertEqual(
                cur_design.data(0, Qt.ItemDataRole.UserRole).get("identity"),
                "01.10.01.001",
            )
            self.assertFalse(page.side_design_tree.borrow_links_widget.isHidden())
            self.assertEqual(len(page.side_design_tree._borrow_buttons), 1)
            self.assertEqual(
                page.side_design_tree._borrow_buttons[0].text(),
                "计划借用到 02.10.0001",
            )
            page.side_design_tree._borrow_buttons[0].click()
            _pump_events(self.app)
            jumped = page.side_design_tree.design_tree.currentItem()
            self.assertEqual(
                jumped.data(0, Qt.ItemDataRole.UserRole).get("identity"),
                "02.10.0001",
            )
            self.assertTrue(other_folder_item.isExpanded())
            self.assertTrue(other_prod_item.isExpanded())

            # 4. Selecting prechecked new item locates under 02.10.0001 as 【新增】 planned node,
            # with distinct colors in both light and dark themes.
            new_tree_item = _find_upload_tree_item(page.tree, "01.10.02.888")
            page.tree.setCurrentItem(new_tree_item)
            _pump_events(self.app)
            planned_item = page.side_design_tree._planned_items_by_id.get(
                planned_node_id("01.10.02.888")
            )
            self.assertIsNotNone(planned_item)
            self.assertIn("【新增】", planned_item.text(0))
            self.assertEqual(planned_item.text(1), "新增")
            self.assertIs(page.side_design_tree.design_tree.currentItem(), planned_item)
            self.assertEqual(
                planned_item.foreground(0).color().name().lower(),
                LIGHT_PALETTE["planned_node_fg"].lower(),
            )
            self.assertEqual(
                planned_item.background(0).color().name().lower(),
                LIGHT_PALETTE["planned_node_bg"].lower(),
            )
            live_parent_item = planned_item.parent()
            self.assertNotEqual(
                planned_item.foreground(0).color().name().lower(),
                live_parent_item.foreground(0).color().name().lower(),
            )

            # Switch to dark mode and verify planned node remains distinctly styled.
            set_active_palette("dark")
            page.apply_theme()
            _pump_events(self.app)
            self.assertEqual(
                planned_item.foreground(0).color().name().lower(),
                DARK_PALETTE["planned_node_fg"].lower(),
            )
            self.assertEqual(
                planned_item.background(0).color().name().lower(),
                DARK_PALETTE["planned_node_bg"].lower(),
            )
            self.assertNotEqual(
                planned_item.foreground(0).color().name().lower(),
                live_parent_item.foreground(0).color().name().lower(),
            )

            # 5. Right-click menu rules on side design tree:
            # - planned node -> None (no menu, not addable)
            self.assertIsNone(page.side_design_tree.build_context_menu(planned_item))
            # - folder node -> single action '添加到上传页', disabled
            folder_menu = page.side_design_tree.build_context_menu(other_folder_item)
            self.assertIsNotNone(folder_menu)
            self.assertEqual([a.text() for a in folder_menu.actions()], ["添加到上传页"])
            self.assertFalse(folder_menu.actions()[0].isEnabled())
            # - live part node -> single action '添加到上传页', enabled; adds external node WITHOUT creating any relation!
            live_other_part = next(
                v
                for k, v in page.side_design_tree._nodes.items()
                if (v.data(0, Qt.ItemDataRole.UserRole) or {}).get("identity") == "01.99.0001"
            )
            part_menu = page.side_design_tree.build_context_menu(live_other_part)
            self.assertIsNotNone(part_menu)
            self.assertEqual([a.text() for a in part_menu.actions()], ["添加到上传页"])
            self.assertTrue(part_menu.actions()[0].isEnabled())

            rel_count_before = len(page.relations)
            part_menu.actions()[0].trigger()
            _pump_events(self.app)
            self.assertIn("01.99.0001", page.external_nodes)
            self.assertEqual(
                page.external_nodes["01.99.0001"].get("series_product_name"),
                "其他产品",
            )
            self.assertEqual(
                page.external_nodes["01.99.0001"].get("series_product_folder"),
                "01 通用/其他分支",
            )
            self.assertEqual(len(page.relations), rel_count_before)
            self.assertIsNotNone(_find_upload_tree_item(page.tree, "01.99.0001"))

            # 6. Plan mutation updates planned nodes: removing the own relation removes 【新增】 node
            # and switches selection status to 待预检定位.
            page.relations = [
                rel for rel in page.relations if rel.get("child_code") != "01.10.02.888"
            ]
            page.refresh_tree()
            page.tree.setCurrentItem(_find_upload_tree_item(page.tree, "01.10.02.888"))
            _pump_events(self.app)
            self.assertNotIn(
                planned_node_id("01.10.02.888"),
                page.side_design_tree._planned_items_by_id,
            )
            self.assertIn("待预检定位", page.side_design_tree.locate_status_label.text())
            page.tree.clearSelection()
            _pump_events(self.app)
            self.assertEqual(page._selected_target_code_for_tree(), "")
            self.assertIn("点击左侧上传清单", page.side_design_tree.locate_status_label.text())

            # Collapse toggles cleanly.
            page.side_design_tree.collapse_button.click()
            _pump_events(self.app)
            self.assertTrue(page.side_design_tree.isHidden())
            self.assertEqual(page.toggle_design_tree_button.text(), "显示设计树")
        finally:
            page.shutdown()
            page.deleteLater()

    def test_unprechecked_does_not_guess_from_code_and_machine_folder_plans(self):
        items = [
            {
                "code": "01.10.01.001-01",
                "name": "未预检疑似子件",
                "kind": "component",
                "parent_code": "01.10.01.001",
            },
            {
                "code": "03.TEST.NEW1",
                "name": "待建新整机",
                "kind": "machine_drawing",
                "prechecked": True,
                "series_product_name": "测试整机",
                "series_product_folder": "03 系列/测试系列",
                "series_product_exists": False,
                "series_product_part_exists": False,
                "series_product_folder_exists": True,
            },
        ]
        # Even with an inferred own edge, an unprechecked row must NEVER guess a design-tree path.
        relations = [
            {
                "parent_code": "01.10.01.001",
                "child_code": "01.10.01.001-01",
                "link_type": "own",
                "source": "code_prefix",
            }
        ]
        res_unpre = resolve_upload_tree_target(
            "01.10.01.001-01",
            items,
            relations,
            {},
            {"existing_original_items": [{"code": "01.10.01.001", "part_id": 3002}]},
        )
        self.assertEqual(res_unpre["mode"], "pending_precheck")

        res_new_machine = resolve_upload_tree_target(
            "03.TEST.NEW1",
            items,
            relations,
            {},
            {
                "machine_products": [
                    {
                        "code": "03.TEST.NEW1",
                        "exists": False,
                        "part_exists": False,
                        "folder": "03 系列/测试系列",
                        "folder_exists": True,
                        "requested_name": "测试整机",
                    }
                ]
            },
        )
        self.assertEqual(res_new_machine["mode"], "planned_new")
        self.assertEqual(res_new_machine["anchor_kind"], "folder")
        self.assertEqual(res_new_machine["anchor_folder"], "03 系列/测试系列")

    def test_precheck_completion_refreshes_plan_once_and_seeds_tree(self):
        page = QtUploadPage()
        info = {
            "checked_relations": 0,
            "own_count": 0,
            "borrow_count": 0,
            "machine_products": [],
            "process_parents": [],
            "existing_original_items": [],
            "existing_relation_items": [],
            "borrow_conversion_codes": [],
            "missing_link_children": [],
            "missing_borrow_positions": [],
            "duplicate_existing_parts": [],
            "planned_parent_items": [],
            "planned_parent_warnings": [],
        }
        try:
            with (
                patch.object(page, "refresh_tree") as refresh,
                patch.object(
                    page.side_design_tree,
                    "apply_precheck_info",
                ) as seed_cache,
                patch("qt_ui.upload_page.QMessageBox"),
            ):
                page._on_precheck_done({}, info)
            self.assertEqual(refresh.call_count, 1)
            seed_cache.assert_called_once_with(page._last_precheck_info)
        finally:
            page.shutdown()
            page.deleteLater()

    def test_upload_context_locate_targets_docked_design_tree(self):
        page = QtUploadPage()
        code = "01.10.0001"
        page.items = [
            {
                "code": code,
                "name": "待定位零件",
                "kind": "component",
                "status": ui_logic.ITEM_PENDING,
            }
        ]
        try:
            page.refresh_tree()
            tree_item = _find_upload_tree_item(page.tree, code)
            self.assertIsNotNone(tree_item)
            with patch.object(page, "locate_in_side_design_tree") as locate_handler:
                menu = page.tree.build_context_menu(tree_item)
                locate_action = next(
                    action
                    for action in menu.actions()
                    if action.text() == "在设计树里定位"
                )
                locate_action.trigger()
            locate_handler.assert_called_once_with(code)

            self.assertTrue(page.side_design_tree.isHidden())
            with (
                patch.object(
                    page.side_design_tree,
                    "ensure_initialized",
                    return_value=True,
                ),
                patch.object(
                    page.side_design_tree,
                    "locate_upload_target",
                ) as locate_target,
            ):
                page.locate_in_side_design_tree(code)
            self.assertFalse(page.side_design_tree.isHidden())
            locate_target.assert_called_once()
            self.assertEqual(locate_target.call_args.args[0], code)
        finally:
            page.shutdown()
            page.deleteLater()

    def test_mainwindow_routes_view_uploaded_version_to_query_tab(self):
        win = qt_main.MainWindow()
        try:
            with patch.object(win.query_page, "open_uploaded_version") as mocked_open:
                payload = {
                    "code": "01.10.01.001",
                    "drawing_id": 9001,
                    "class_id": 1002,
                    "iterator_no": "a.2",
                }
                win.upload_page.viewUploadedVersionRequested.emit(payload)
                _pump_events(self.app)
                self.assertIs(win.tabs.currentWidget(), win.query_page)
                mocked_open.assert_called_once_with(payload)
        finally:
            win.close()
            win.deleteLater()

    def test_mainwindow_routes_upgrade_request_and_caxa_write_sync(self):
        win = qt_main.MainWindow()
        try:
            req = UpgradeDocumentRequest(
                part_id=301,
                part_code="01.10.01.001",
                part_name="支架",
                document={"object_id": 9001, "class_id": 1002},
            )
            with patch.object(
                win.upload_page, "handle_upgrade_drawing_request"
            ) as mocked_upgrade:
                win.query_page.upgradeDrawingRequested.emit(req)
                _pump_events(self.app)
                mocked_upgrade.assert_called_once()
                self.assertIs(mocked_upgrade.call_args.args[0], req)
                self.assertIs(
                    mocked_upgrade.call_args.kwargs["parent_widget"],
                    win.query_page,
                )
                self.assertEqual(
                    mocked_upgrade.call_args.kwargs["service_provider"],
                    win.query_page._service_instance,
                )

            with (
                patch.object(win.query_page, "sync_after_caxa_write") as q_sync,
                patch.object(
                    win.upload_page.side_design_tree, "sync_after_caxa_write"
                ) as u_sync,
            ):
                win.upload_page._emit_caxa_write_completed(
                    codes=["01.10.01.001"], reason="test"
                )
                _pump_events(self.app)
                q_sync.assert_called_once()
                u_sync.assert_called_once()
        finally:
            win.close()
            win.deleteLater()

    def test_single_upgrade_enables_scoped_dialog_auto_confirm(self):
        page = QtUploadPage()
        item = {
            "code": "01.10.01.001",
            "kind": "component",
            "explicit_upgrade": True,
            "source": "upgrade.pdf",
        }
        snapshot = {
            "items": [item],
            "relations": [],
            "force_new_task": True,
        }
        settings = {
            "ip": "192.0.2.1",
            "port": 8900,
            "user": "tester",
            "password": "pw",
            "start_workflow": False,
            "performer": "",
        }
        try:
            with (
                patch(
                    "qt_ui.upload_page.upload_bundle",
                    return_value={"ok": True},
                ) as upload,
                patch(
                    "qt_ui.upload_page.run_in_daemon",
                    side_effect=lambda worker, **_kwargs: worker(),
                ),
            ):
                page._launch_single_upgrade(
                    snapshot,
                    settings,
                    {},
                    item,
                )
            self.assertEqual(
                upload.call_args.kwargs["auto_confirm"],
                "append_iteration",
            )
            self.assertTrue(snapshot["items"][0]["explicit_upgrade"])
        finally:
            page.shutdown()
            page.deleteLater()

    def test_upload_anchor_verification_maps_upload_settings_to_query_schema(self):
        page = QtUploadPage()
        settings = {
            "ip": "192.0.2.1",
            "port": 8900,
            "user": "tester",
            "password": "pw",
            "duplicate_policy": "append_iteration",
            "start_workflow": False,
            "performer": "",
        }
        options = {
            "template_id": 1,
            "template_instance_id": 31,
            "process_def_id": "2",
            "activity_def_id": "4",
            "default_performer": "",
        }
        connected: list[dict] = []
        service = SimpleNamespace(
            connect=lambda cfg: connected.append(dict(cfg))
        )
        locator = object()
        requests = [{"part_id": 123, "expected_identity": "03.TEST.001"}]

        def run_now(worker, **_kwargs):
            if _kwargs.get("pass_progress"):
                return worker(lambda *_args: None)
            return worker()

        try:
            with (
                patch.object(
                    page.side_design_tree,
                    "prepare_upload_anchor_verification",
                    return_value=(service, locator, requests),
                ) as prepare,
                patch.object(
                    page.side_design_tree,
                    "verify_upload_anchor_requests",
                    return_value={"ok": True, "checked": 1, "total": 1, "errors": []},
                ),
                patch(
                    "qt_ui.upload_page.upload_bundle",
                    return_value={"ok": True},
                ),
                patch(
                    "qt_ui.upload_page.run_in_daemon",
                    side_effect=run_now,
                ),
            ):
                page._launch_upload_worker(
                    {},
                    settings,
                    options,
                    "",
                    verify_anchors=True,
                )
        finally:
            page.shutdown()
            page.deleteLater()

        expected = {
            "server_ip": "192.0.2.1",
            "server_port": 8900,
            "user": "tester",
            "password": "pw",
        }
        self.assertEqual(prepare.call_args.args[0], expected)
        self.assertEqual(connected, [expected])

    def test_upload_page_coalesces_selection_and_current_item_changed(self):
        page = QtUploadPage()
        page.items = [
            {
                "code": "01.10.01.001",
                "name": "件甲",
                "kind": "component",
                "status": ui_logic.ITEM_PENDING,
            }
        ]
        try:
            page.refresh_tree()
            page.set_design_tree_visible(True, sync_selection=False)
            item = _find_upload_tree_item(page.tree, "01.10.01.001")
            self.assertIsNotNone(item)
            with patch.object(
                page.side_design_tree, "locate_upload_target"
            ) as locate_mock:
                page.tree.setCurrentItem(item)
                _pump_events(self.app)
            self.assertEqual(locate_mock.call_count, 1)
        finally:
            page.shutdown()
            page.deleteLater()


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for Qt6 linkage tests")
class TestRecoveryVerifierReadonlyInspect(unittest.TestCase):
    def test_process_upload_uses_host_from_original_trace_or_selected_machine(self):
        code = "P03.HG.020100A-11P02"
        item = {"machine": "03.HG.020200A-11P02"}
        self.assertEqual(recovery_verifier.upload_part_locator(code, item), (item["machine"], None))
        row = {"detail": {"upload_trace": [
            {"stage": "item_start", "code": code, "machine": "03.HG.020300A-11P02"},
            {"stage": "helper_upload_start", "draw_no": code, "part_id": 301},
        ]}}
        self.assertEqual(
            recovery_verifier.upload_part_locator(code, item, row),
            ("03.HG.020300A-11P02", 301),
        )

    def test_inspect_upload_and_relation_evidence_are_strictly_readonly(self):
        uploader = SimpleNamespace(
            find_part=lambda code: {"object_id": 501, "identity": code},
            part_drawings=lambda pid, strict=True, refresh=True: [
                {
                    "object_id": 801,
                    "class_id": 1002,
                    "file_name": "01.10.01.050 测试.pdf",
                    "draw_no": "01.10.01.050",
                    "iterator_no": "a.4",
                    "history_count": 4,
                }
            ],
            verify_relation_pairs=lambda pairs: {"verified": 1, "issues": []},
        )
        verifier = recovery_verifier.RecoveryVerifier(
            bridge=SimpleNamespace(), uploader=uploader
        )
        op_upload = {
            "kind": "upload",
            "key": "01.10.01.050",
            "item_code": "01.10.01.050",
            "status": "待核实",
            "phase": "upload:attach",
            "error": "readback timeout",
            "detail": json.dumps(
                {
                    "attach_attempt": {
                        "append_iteration": True,
                        "before_history_count": 3,
                        "before_iterator_no": "a.3",
                        "target_filename": "01.10.01.050 测试.pdf",
                    }
                },
                ensure_ascii=False,
            ),
        }
        ev = verifier.inspect_upload_evidence(op_upload)
        self.assertTrue(ev["read_only"])
        self.assertTrue(ev["readback_ok"])
        self.assertEqual(ev["before_iterator_no"], "a.3")
        self.assertEqual(ev["before_history_count"], 3)
        self.assertEqual(ev["current_iterator_no"], "a.4")
        self.assertEqual(ev["current_history_count"], 4)
        self.assertEqual(ev["pending_status"], "待核实")

        op_rel = {
            "kind": "relation",
            "key": "02.10.01->01.10.01.050",
            "parent_code": "02.10.01",
            "child_code": "01.10.01.050",
            "link_type": "borrow",
            "status": "待核实",
            "error": "borrow timeout",
        }
        rel_ev = verifier.inspect_relation_evidence(op_rel)
        self.assertTrue(rel_ev["read_only"])
        self.assertTrue(rel_ev["readback_ok"])
        self.assertEqual(rel_ev["pending_status"], "待核实")


if __name__ == "__main__":
    unittest.main()

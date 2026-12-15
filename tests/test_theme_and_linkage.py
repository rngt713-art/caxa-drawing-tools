"""Tests for Dark Mode, SQLite precheck cache optimization, and Query<->Upload linkage."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _support  # noqa: F401
import config
import design_tree
import drawing_bundle
import upload_core
from caxa.bridge import CaxaError
from qt_ui import DARK_PALETTE, LIGHT_PALETTE, PALETTE, current_theme_name
from qt_ui import theme as theme_module

HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None
HAS_PYPDFIUM2 = importlib.util.find_spec("pypdfium2") is not None

if HAS_PYSIDE6:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from design_tree_loader import DesignTreeLoader
    from design_tree_locator import DesignTreeLocator
    from part_context import (
        PartContextResolver,
        PathIntent,
        PathState,
        ProductRef,
        ReadResult,
        ReadState,
    )
    import qt_main
    from qt_ui.query_dialogs import QtExportDrawingsDialog, QtUpgradeDrawingDialog
    from qt_ui.query_page import QtQueryPage
    from qt_ui.theme import (
        _colorref,
        _ensure_checkbox_assets,
        apply_qt_theme,
        apply_window_titlebar_theme,
    )
    from qt_ui.upload_page import QtUploadPage


_MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n"
    b"0000000009 00000 n \n"
    b"0000000052 00000 n \n"
    b"0000000101 00000 n \n"
    b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF\n"
)


def _qt_app() -> "QApplication":
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        apply_qt_theme(app)
    return app


def _pump(app: "QApplication", cycles: int = 8) -> None:
    for _ in range(cycles):
        app.processEvents()


def _wait_until(app: "QApplication", predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _sample_cache(root: str) -> design_tree.DesignTreeCache:
    cache = design_tree.DesignTreeCache(Path(root) / "design_tree.sqlite3")
    cache.replace_skeleton(
        [{"object_id": 10, "path": "HX系列", "name": "HX系列"}],
        [
            {
                "object_id": 200,
                "identity": "03.HX21.E20H-01",
                "name": "HX 测试整机",
                "folder_paths": ["HX系列"],
                "folder_path": "HX系列",
            }
        ],
    )
    pnode = design_tree.product_node_id(200, "HX系列")
    cache.replace_product_roots(
        [pnode],
        [
            {
                "object_id": 300,
                "identity": "03.HX21.E20H-01",
                "name": "HX 整机零件",
            }
        ],
    )
    part_node = design_tree.part_node_id(pnode, 300)
    cache.replace_part_children(
        part_node,
        [
            {
                "child_id": 401,
                "identity": "01.HX21.E20H-01",
                "name": "部件A",
                "reference": True,
                "has_children": False,
            },
            {
                "child_id": 402,
                "identity": "04.01.001",
                "name": "借用标准件",
                "reference": True,
                "has_children": False,
            },
        ],
        complete=True,
    )
    part_401 = design_tree.part_node_id(part_node, 401)
    cache.replace_part_children(
        part_401,
        [
            {
                "child_id": 403,
                "identity": "01.HX21.E20H-01-01",
                "name": "子零件",
                "reference": False,
                "has_children": False,
            }
        ],
        complete=True,
    )
    return cache


class DesignTreeCacheLookupAndPrecheckTests(unittest.TestCase):
    def test_config_ui_theme_default_and_persistence(self) -> None:
        self.assertEqual(config.DEFAULTS.get("ui_theme"), "light")
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            with patch.object(config, "CONFIG_PATH", cfg_path):
                cfg = config.load()
                self.assertEqual(cfg["ui_theme"], "light")
                cfg["ui_theme"] = "dark"
                config.save(cfg)
                reloaded = config.load()
                self.assertEqual(reloaded["ui_theme"], "dark")

    def test_design_tree_new_lookup_and_stale_marking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = _sample_cache(tmp)
            parts = cache.find_parts_by_identity("01.hx21.e20h-01")
            self.assertEqual(len(parts), 1)
            self.assertEqual(parts[0]["object_id"], 401)

            folders = cache.all_folders()
            self.assertEqual(len(folders), 1)
            self.assertEqual(folders[0]["path"], "HX系列")

            ctx = cache.find_product_context_for_node(parts[0]["node_id"])
            self.assertEqual(ctx["folder_path"], "HX系列")
            self.assertEqual(ctx["product_id"], 200)
            self.assertEqual(ctx["product_name"], "HX 测试整机")
            self.assertEqual(ctx["machine_code"], "03.HX21.E20H-01")

            rel_borrow = cache.cached_direct_relation(
                "03.HX21.E20H-01", "01.HX21.E20H-01"
            )
            self.assertIsNotNone(rel_borrow)
            self.assertEqual(rel_borrow["link_type"], "borrow")
            self.assertEqual(rel_borrow["parent_id"], 300)
            self.assertEqual(rel_borrow["child_id"], 401)

            rel_own = cache.cached_direct_relation(
                "01.HX21.E20H-01", "01.HX21.E20H-01-01"
            )
            self.assertIsNotNone(rel_own)
            self.assertEqual(rel_own["link_type"], "own")

            prod_ctx = cache.find_cached_product_for_machine("03.HX21.E20H-01")
            self.assertIsNotNone(prod_ctx)
            self.assertEqual(prod_ctx["product_id"], 200)
            self.assertEqual(prod_ctx["part_id"], 300)

            fid = design_tree.folder_node_id("HX系列")
            cache.set_meta("folder_products_loaded:" + fid, "12345")
            affected = cache.mark_stale_for_write(
                part_identities=["03.HX21.E20H-01"],
                folder_paths=["HX系列"],
            )
            self.assertTrue(affected)
            self.assertEqual(cache.meta("folder_products_loaded:" + fid), "")
            pnode_300 = design_tree.part_node_id(
                design_tree.product_node_id(200, "HX系列"), 300
            )
            self.assertEqual(cache.node(pnode_300)["children_state"], "unknown")
            self.assertEqual(cache.node(fid)["children_state"], "unknown")

    def test_product_folder_locator_ignores_unrooted_short_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = design_tree.DesignTreeCache(Path(tmp) / "tree.sqlite3")
            cache.replace_skeleton(
                [
                    {"path": "W6系列", "name": "W6系列"},
                    {"path": "W6系列/W30", "name": "W30"},
                ],
                [],
            )

            class Port:
                account_key = "offline"
                session_generation = 1

                def __init__(self):
                    self.calls = []

                def product_folders_read(self, **_kw):
                    return ReadResult(
                        value=(
                            {"path": "W6系列", "name": "W6系列"},
                            {"path": "W6系列/W30", "name": "W30"},
                        ),
                        state=ReadState.LOADED,
                        source="eap",
                        complete=True,
                    )

                def product_folder_paths_read(self, product_id, **_kw):
                    return ReadResult(
                        value=("W30", "W6系列/W30"),
                        state=ReadState.LOADED,
                        source="eap",
                        complete=True,
                    )

                def products_in_folder_read(self, path, **_kw):
                    self.calls.append(path)
                    if path == "W6系列/W30":
                        return ReadResult(
                            value=(
                                ProductRef(
                                    product_id=1403,
                                    identity="",
                                    name="W30",
                                    folder_paths=("W6系列/W30",),
                                ),
                            ),
                            state=ReadState.LOADED,
                            source="eap",
                            complete=True,
                        )
                    raise AssertionError("short folder path must not be queried")

            port = Port()
            locator = DesignTreeLocator(
                PartContextResolver(port),
                DesignTreeLoader(port, cache),
                cache,
            )
            res = locator.locate(
                intent=PathIntent.PRODUCT,
                product_id=1403,
                hints={"folder_paths": ["W30", "W6系列/W30"]},
                prefer_cache=False,
            )
            self.assertEqual(res.state, PathState.RESOLVED)
            self.assertEqual(res.design_path.folder_path, "W6系列/W30")
            self.assertEqual(port.calls, ["W6系列/W30"])
            self.assertTrue(cache.folder_path_exists("W6系列/W30"))
            self.assertFalse(cache.folder_path_exists("W30"))

    def test_precheck_uses_sqlite_cache_and_verifies_exact_live_state(self) -> None:
        class FakeBridge:
            def __init__(self, *, stale: bool = False):
                self.calls: list[dict] = []
                self.stale = stale

            def login(self, *args, **kwargs):
                return {"ok": True}

            def stop(self):
                return None

            def call(self, cmd: dict, **_kw):
                self.calls.append(dict(cmd))
                name = cmd.get("cmd")
                if name == "find_product_folder":
                    if self.stale:
                        return {"found": []}
                    return {"found": [{"object_id": 10, "name": "HX系列", "path": "HX系列"}]}
                if name == "product_folder_index":
                    return {
                        "items": [{"object_id": 10, "name": "HX系列", "path": "HX系列"}],
                        "complete": True,
                        "errors": [],
                    }
                if name == "query_parts":
                    kw = str(cmd.get("keyword") or "").upper()
                    if kw == "01.HX21.E20H-01":
                        return {"items": [{"object_id": 401, "identity": kw, "name": "部件A"}]}
                    if kw == "03.HX21.E20H-01":
                        return {"items": [{"object_id": 300, "identity": kw, "name": "HX 整机零件"}]}
                    return {"items": []}
                if name == "part_info":
                    pid = int(cmd["part_id"])
                    if pid == 300:
                        if self.stale:
                            return {"part_id": 300, "identity": "99.OTHER", "children": [], "link_endpoints": []}
                        return {
                            "part_id": 300,
                            "identity": "03.HX21.E20H-01",
                            "name": "HX 整机零件",
                            "children": [{"sub_id": 401, "reference": True}],
                            "link_endpoints": [
                                {
                                    "reference": True,
                                    "roleA": {"object_id": 300},
                                    "roleB": {"object_id": 401},
                                }
                            ],
                        }
                    if pid == 401:
                        return {
                            "part_id": 401,
                            "identity": "01.HX21.E20H-01",
                            "name": "部件A",
                            "children": [],
                            "link_endpoints": [],
                        }
                    raise CaxaError("part not found")
                if name == "product_folder_paths":
                    return {"paths": ["HX系列"], "complete": True, "errors": []}
                if name == "product_root_part":
                    return {"object_id": 300, "identity": "03.HX21.E20H-01"}
                return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp:
            cache = _sample_cache(tmp)
            pdf_path = Path(tmp) / "01.HX21.E20H-01 部件A.pdf"
            pdf_path.write_bytes(_MINIMAL_PDF)
            digest, size = drawing_bundle.compute_fingerprint(str(pdf_path))
            proc_pdf = Path(tmp) / "M03.HX21.E20H-01.pdf"
            proc_pdf.write_bytes(_MINIMAL_PDF)
            proc_digest, proc_size = drawing_bundle.compute_fingerprint(str(proc_pdf))
            manifest = {
                "schema": "caxa-drawing-upload-bundle",
                "schema_version": 1,
                "items": [
                    {
                        "source": proc_pdf.name,
                        "file_path": str(proc_pdf),
                        "code": "M03.HX21.E20H-01",
                        "name": "",
                        "kind": "process_doc",
                        "machine": "03.HX21.E20H-01",
                        "series_product_name": "HX 测试整机",
                        "target": proc_pdf.name,
                        "ok": True,
                        "upload_sel": True,
                        "sha256": proc_digest,
                        "size": proc_size,
                    },
                    {
                        "source": pdf_path.name,
                        "file_path": str(pdf_path),
                        "code": "01.HX21.E20H-01",
                        "name": "部件A",
                        "kind": "component",
                        "machine": "03.HX21.E20H-01",
                        "target": pdf_path.name,
                        "ok": True,
                        "upload_sel": True,
                        "sha256": digest,
                        "size": size,
                    },
                ],
                "relations": [
                    {
                        "parent_code": "03.HX21.E20H-01",
                        "child_code": "01.HX21.E20H-01",
                        "link_type": "borrow",
                    }
                ],
            }
            account = {"ip": "127.0.0.1", "port": 8900, "user": "tester", "password": "pw"}

            # Cache-hit path: skips full product_folder_index and verifies via exact find_product_folder + part_info
            bridge_hit = FakeBridge(stale=False)
            with patch.object(upload_core, "CaxaBridge", return_value=bridge_hit), patch.object(
                upload_core, "prepare_device_plm_com_registration", return_value={}
            ):
                res_hit = upload_core.precheck_with_caxa(
                    manifest,
                    account,
                    log=lambda _m: None,
                    journal_path=os.path.join(tmp, "journal.sqlite3"),
                    design_cache=cache,
                )
            self.assertGreaterEqual(res_hit["cache_stats"]["folder_hits"], 1)
            self.assertGreaterEqual(res_hit["cache_stats"]["relation_hits"], 1)
            cmds_called = [c.get("cmd") for c in bridge_hit.calls]
            self.assertIn("find_product_folder", cmds_called)
            self.assertNotIn("product_folder_index", cmds_called)

            # Stale cache path: falls back cleanly without failing precheck
            bridge_stale = FakeBridge(stale=True)
            with patch.object(upload_core, "CaxaBridge", return_value=bridge_stale), patch.object(
                upload_core, "prepare_device_plm_com_registration", return_value={}
            ):
                res_stale = upload_core.precheck_with_caxa(
                    manifest,
                    account,
                    log=lambda _m: None,
                    journal_path=os.path.join(tmp, "journal2.sqlite3"),
                    design_cache=cache,
                )
            self.assertGreaterEqual(res_stale["cache_stats"]["fallbacks"], 1)
            cmds_stale = [c.get("cmd") for c in bridge_stale.calls]
            self.assertIn("product_folder_index", cmds_stale)


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 not installed")
class QtThemeAndLinkageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _qt_app()

    def tearDown(self) -> None:
        apply_qt_theme(self.app, "light")

    def test_windows_titlebar_sets_dark_and_restores_light_colors(self) -> None:
        class FakeDwm:
            def __init__(self) -> None:
                self.calls = []

            def DwmSetWindowAttribute(self, _hwnd, attr, _value, _size):
                self.calls.append(attr.value)
                return 0

        class FakeUser32:
            def __init__(self) -> None:
                self.calls = 0

            def SetWindowPos(self, *_args):
                self.calls += 1
                return 1

        class FakeWindow:
            @staticmethod
            def winId():
                return 12345

        fake_dwm = FakeDwm()
        fake_user32 = FakeUser32()
        fake_windll = SimpleNamespace(dwmapi=fake_dwm, user32=fake_user32)
        with patch.object(sys, "platform", "win32"), patch.object(
            theme_module.ctypes, "windll", fake_windll
        ):
            self.assertTrue(apply_window_titlebar_theme(FakeWindow(), True))
            self.assertEqual(fake_dwm.calls, [20, 19, 35, 36, 34])
            self.assertEqual(
                _colorref(DARK_PALETTE["workspace_bg"]), 0x1D1611
            )
            self.assertEqual(
                _colorref(DARK_PALETTE["text_primary"]), 0xF0E8E2
            )

            fake_dwm.calls.clear()
            self.assertTrue(apply_window_titlebar_theme(FakeWindow(), False))
            self.assertEqual(fake_dwm.calls, [20, 19, 35, 36, 34])

        self.assertEqual(fake_user32.calls, 2)

    def test_dark_theme_hot_switch_and_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            with patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(tmp, "local")}), patch.object(
                config, "CONFIG_PATH", cfg_path
            ):
                light_assets = _ensure_checkbox_assets("light")
                dark_assets = _ensure_checkbox_assets("dark")
                self.assertIn("light_checked.png", light_assets["checked"])
                self.assertIn("dark_checked.png", dark_assets["checked"])
                self.assertNotEqual(light_assets["checked"], dark_assets["checked"])
                self.assertTrue(os.path.isfile(light_assets["checked"]))
                self.assertTrue(os.path.isfile(dark_assets["checked"]))

                win = qt_main.MainWindow()
                try:
                    resolved_dark = win.set_theme_mode("dark", persist=True)
                    self.assertEqual(resolved_dark, "dark")
                    self.assertEqual(current_theme_name(), "dark")
                    self.assertEqual(PALETTE["workspace_bg"], DARK_PALETTE["workspace_bg"])
                    self.assertEqual(
                        win.query_page.preview_widget.view.backgroundBrush().color().name().lower(),
                        DARK_PALETTE["preview_canvas_bg"].lower(),
                    )
                    self.assertIn("暗色", win.theme_button.text())
                    self.assertEqual(config.load()["ui_theme"], "dark")

                    resolved_light = win.set_theme_mode("light", persist=True)
                    self.assertEqual(resolved_light, "light")
                    self.assertEqual(current_theme_name(), "light")
                    self.assertEqual(PALETTE["workspace_bg"], LIGHT_PALETTE["workspace_bg"])
                finally:
                    win.close()
                    win.deleteLater()
                    _pump(self.app)

    def test_bidirectional_linkage_external_nodes_drag_locate_and_cache_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_dir = os.path.join(tmp, "local")
            cfg_path = os.path.join(tmp, "config.json")
            pdf_path = Path(tmp) / "01.HX21.E20H-02 新零件.pdf"
            pdf_path.write_bytes(_MINIMAL_PDF)

            with patch.dict(os.environ, {"LOCALAPPDATA": local_dir}), patch.object(
                config, "CONFIG_PATH", cfg_path
            ):
                win = qt_main.MainWindow()
                try:
                    # 1) Add local PDF + add CAXA existing object from design tree
                    win.upload_page.add_pdfs([str(pdf_path)])
                    ext_res = win.upload_page.add_external_nodes(
                        [
                            {
                                "code": "04.01.001",
                                "name": "借用标准件",
                                "object_id": 402,
                                "series_product_name": "",
                                "series_product_folder": "",
                            },
                            {
                                "code": "03.HX21.E20H-01",
                                "name": "HX 整机零件",
                                "object_id": 300,
                                "series_product_name": "HX 测试整机",
                                "series_product_folder": "HX系列",
                            },
                        ]
                    )
                    self.assertEqual(ext_res["added"], 2)
                    self.assertIn("04.01.001", win.upload_page.external_nodes)
                    self.assertIn("03.HX21.E20H-01", win.upload_page.external_nodes)

                    # Drag external node onto local PDF -> link_only borrow
                    win.upload_page._on_rows_reparented(["04.01.001"], "01.HX21.E20H-02")
                    rel_child = next(
                        r
                        for r in win.upload_page.relations
                        if r["parent_code"] == "01.HX21.E20H-02" and r["child_code"] == "04.01.001"
                    )
                    self.assertTrue(rel_child["link_only"])
                    self.assertEqual(rel_child["link_type"], "borrow")

                    # Drag local PDF onto external 03 node -> inherits product context & forms relation
                    win.upload_page._on_rows_reparented(["01.HX21.E20H-02"], "03.HX21.E20H-01")
                    rel_parent = next(
                        r
                        for r in win.upload_page.relations
                        if r["parent_code"] == "03.HX21.E20H-01" and r["child_code"] == "01.HX21.E20H-02"
                    )
                    self.assertEqual(rel_parent["link_type"], "borrow")

                    # External rows in tree carry local design-tree locate + remove actions.
                    ext_items = win.upload_page.tree.find_tree_items(code="04.01.001")
                    self.assertTrue(ext_items)
                    menu = win.upload_page.tree.build_context_menu(ext_items[0])
                    self.assertIsNotNone(menu)
                    menu_texts = [a.text() for a in menu.actions() if not a.isSeparator()]
                    self.assertIn("在设计树里定位", menu_texts)
                    self.assertNotIn("查看现网图纸", " ".join(menu_texts))
                    self.assertIn("从列表移除此外部对象", menu_texts)

                    # Removing external node cleans external_nodes and its relations
                    win.upload_page.remove_external_node("04.01.001")
                    self.assertNotIn("04.01.001", win.upload_page.external_nodes)
                    self.assertFalse(
                        any(r["child_code"] == "04.01.001" for r in win.upload_page.relations)
                    )

                    # 2) Reverse locate + auto cache stale sync
                    win.query_page.ip_edit if hasattr(win.query_page, "ip_edit") else None
                    win.query_page.reuse_check.setChecked(False)
                    win.query_page.query_ip_edit.setText("127.0.0.1")
                    win.query_page.query_port_edit.setText("8900")
                    win.query_page.query_user_edit.setText("tester")
                    win.query_page.query_password_edit.setText("pw")

                    settings = win.query_page._settings()
                    cache_path = design_tree.account_cache_path(settings)
                    cache = design_tree.DesignTreeCache(
                        cache_path,
                        account_key=win.query_page._design_account_key(settings),
                    )
                    cache.replace_skeleton(
                        [{"object_id": 10, "path": "HX系列", "name": "HX系列"}],
                        [
                            {
                                "object_id": 200,
                                "identity": "03.HX21.E20H-01",
                                "name": "HX 测试整机",
                                "folder_paths": ["HX系列"],
                            }
                        ],
                    )
                    pnode = design_tree.product_node_id(200, "HX系列")
                    cache.replace_product_roots(
                        [pnode],
                        [{"object_id": 300, "identity": "03.HX21.E20H-01", "name": "HX 整机零件"}],
                    )
                    part_300 = design_tree.part_node_id(pnode, 300)
                    cache.replace_part_children(
                        part_300,
                        [{"child_id": 401, "identity": "01.HX21.E20H-01", "name": "部件A", "reference": False}],
                        complete=True,
                    )
                    cache.set_meta("last_sync", str(int(time.time())))

                    win.query_page._design_cache = cache
                    win.query_page._design_cache_path = str(cache_path)
                    win.query_page._render_design_tree()

                    # Locate switches to Query tab & expands cached design node without needing live network for tree expand
                    with patch.object(win.query_page, "_activate_part_identity") as act_mock:
                        win.upload_page.locateCodeRequested.emit("01.HX21.E20H-01")
                        _pump(self.app)
                        self.assertIs(win.tabs.currentWidget(), win.query_page)
                        act_mock.assert_called_once()
                        cur = win.query_page.design_tree.currentItem()
                        self.assertIsNotNone(cur)
                        self.assertEqual(
                            cur.data(0, Qt.ItemDataRole.UserRole).get("identity"),
                            "01.HX21.E20H-01",
                        )

                    # Write sync marks cached node stale cleanly
                    win.upload_page._emit_caxa_write_completed(
                        codes=["03.HX21.E20H-01"],
                        folder_paths=["HX系列"],
                        reason="test",
                    )
                    _pump(self.app)
                    self.assertEqual(cache.node(part_300)["children_state"], "unknown")
                finally:
                    win.close()
                    win.deleteLater()
                    _pump(self.app)

    def test_single_upgrade_dialog_and_staged_export_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Typical scanner filename (raw digits) -> calm BadgeInfo, no warning!
            scanner_pdf = Path(tmp) / "20261204193055_001.pdf"
            scanner_pdf.write_bytes(_MINIMAL_PDF)

            dlg = QtUpgradeDrawingDialog(
                target_code="01.HX21.E20H-01",
                target_name="部件A",
                target_kind="component",
                local_pdf_path=str(scanner_pdf),
                upload_settings={
                    "ip": "127.0.0.1",
                    "port": 8900,
                    "user": "tester",
                    "start_workflow": True,
                    "performer": "张工",
                },
            )
            try:
                _pump(self.app)
                self.assertEqual(dlg.code_edit.text(), "01.HX21.E20H-01")
                self.assertTrue(dlg.name_edit.isReadOnly())
                self.assertEqual(
                    dlg.expected_filename_edit.text(),
                    "01.HX21.E20H-01 部件A.pdf",
                )
                self.assertEqual(dlg.info_badge.objectName(), "BadgeInfo")
                self.assertIn("免重命名直传", dlg.info_badge.text())
                if HAS_PYPDFIUM2:
                    rendered = _wait_until(
                        self.app,
                        lambda: "预览就绪" in dlg.preview_status_label.text()
                        or "失败" in dlg.preview_status_label.text(),
                        timeout=4.0,
                    )
                    self.assertTrue(rendered)

                # 2) Switching to another valid CAXA code triggers gentle BadgeWarn reminder
                other_pdf = Path(tmp) / "01.99.999 另一个零件.pdf"
                other_pdf.write_bytes(_MINIMAL_PDF)
                dlg._local_pdf_path = str(other_pdf)
                dlg._refresh_target_summary()
                self.assertEqual(dlg.info_badge.objectName(), "BadgeWarn")
                self.assertIn("01.99.999", dlg.info_badge.text())

                # Back to scanner PDF and confirm upgrade item
                dlg._local_pdf_path = str(scanner_pdf)
                dlg._refresh_target_summary()
                self.assertEqual(dlg.info_badge.objectName(), "BadgeInfo")
                dlg._confirm_upgrade()
                item = dlg.upgrade_manifest_item()
                self.assertIsNotNone(item)
                self.assertEqual(item["code"], "01.HX21.E20H-01")
                self.assertEqual(item["target"], "01.HX21.E20H-01 部件A.pdf")
                self.assertTrue(item["existing_original"])
                self.assertTrue(item["explicit_upgrade"])
                self.assertTrue(item["upgrade_only"])
                self.assertEqual(
                    drawing_bundle.item_problems(item, check_content=True), []
                )
            finally:
                dlg.close()
                dlg.deleteLater()
                _pump(self.app)

            export_dlg = QtExportDrawingsDialog(
                root_identity="",
                settings={"server_ip": "127.0.0.1", "server_port": 8900, "user": "tester"},
                initial_code_list=["01.HX21.E20H-01", "01.HX21.E20H-02"],
                activate_code_list=True,
            )
            try:
                self.assertTrue(export_dlg._scope_radios["code_list"].isChecked())
                self.assertIn("01.HX21.E20H-01", export_dlg.code_list_edit.toPlainText())
                self.assertIn("01.HX21.E20H-02", export_dlg.code_list_edit.toPlainText())
            finally:
                export_dlg.close()
                export_dlg.deleteLater()
                _pump(self.app)

    def test_single_upgrade_process_document_strips_pdf_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_pdf = Path(tmp) / "Z03.HEW.008030-21S01.pdf"
            local_pdf.write_bytes(_MINIMAL_PDF)
            dlg = QtUpgradeDrawingDialog(
                target_code="Z03.HEW.008030-21S01.PDF",
                target_kind="process_doc",
                target_machine="03.HEW.008030-21S01",
                local_pdf_path=str(local_pdf),
                upload_settings={
                    "ip": "127.0.0.1",
                    "port": 8900,
                    "user": "tester",
                    "start_workflow": False,
                },
            )
            try:
                self.assertEqual(
                    dlg.code_edit.text(),
                    "Z03.HEW.008030-21S01",
                )
                item = dlg.build_upgrade_item()
                self.assertEqual(item["code"], "Z03.HEW.008030-21S01")
                self.assertEqual(item["machine"], "03.HEW.008030-21S01")
                self.assertEqual(
                    drawing_bundle.item_problems(item, check_content=True),
                    [],
                )
            finally:
                dlg.close()
                dlg.deleteLater()
                _pump(self.app)

    def test_single_upgrade_allows_legacy_nonstandard_part_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_pdf = Path(tmp) / "legacy-replacement.pdf"
            local_pdf.write_bytes(_MINIMAL_PDF)
            dlg = QtUpgradeDrawingDialog(
                target_code="Z01",
                target_kind="component",
                target_part_id=99,
                current_document={"object_id": 901, "class_id": 1002},
                local_pdf_path=str(local_pdf),
                upload_settings={
                    "ip": "127.0.0.1",
                    "port": 8900,
                    "user": "tester",
                    "start_workflow": False,
                },
            )
            try:
                dlg._confirm_upgrade()
                item = dlg.upgrade_manifest_item()
                self.assertIsNotNone(item)
                self.assertEqual(item["code"], "Z01")
                self.assertEqual(item["target"], "Z01.pdf")
                self.assertEqual(item["target_part_id"], 99)
                self.assertTrue(item["single_document_upgrade"])
                self.assertEqual(
                    drawing_bundle.item_problems(item, check_content=True),
                    [],
                )

                ordinary = dict(item)
                ordinary.pop("single_document_upgrade")
                self.assertTrue(
                    drawing_bundle.item_problems(ordinary, check_content=False)
                )
            finally:
                dlg.close()
                dlg.deleteLater()
                _pump(self.app)

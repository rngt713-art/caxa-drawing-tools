"""Offline Qt regression tests for the upload page's right-hand design tree."""

import importlib.util
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import _support


HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None
if HAS_PYSIDE6:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog

    import design_tree
    from part_context import (
        FreshnessState,
        PartBasic,
        PartSearchCandidate,
        PartSearchResult,
        PathEdge,
        PathState,
        ProductRef,
        ReadResult,
        ReadState,
        ReferenceState,
        canonical_account_key,
    )
    from qt_ui import upload_design_tree
    from query_service import QueryCancelledError, QueryServiceError


if HAS_PYSIDE6:
    class _FakePartReadPortService:
        """Offline PartReadPort test double for UploadDesignTreePanel."""

        def __init__(self, folders: list[dict] | None = None):
            self._account_key = ""
            self._session_generation = 0
            self.connect_calls: list[dict] = []
            self.calls: list[tuple[str, object]] = []
            self.folders = list(folders or [])
            self.products_by_folder: dict[str, list[ProductRef]] = {}
            self.folder_paths_by_product: dict[int, tuple[str, ...]] = {}
            self.root_parts_by_product: dict[int, list[PathEdge]] = {}
            self.basics_by_id: dict[int, PartBasic] = {}
            self.parents_by_id: dict[int, list[PathEdge]] = {}
            self.products_by_part: dict[int, list[ProductRef]] = {}
            self.query_products_by_keyword: dict[str, list[ProductRef]] = {}
            self.children_by_id: dict[int, list[PathEdge]] = {}
            self.children_error_by_id: dict[int, Exception | ReadResult] = {}
            self.search_handler = None

        @property
        def session_generation(self) -> int:
            return self._session_generation

        @property
        def account_key(self) -> str:
            return self._account_key

        def connect(self, settings: dict) -> dict:
            self.connect_calls.append(dict(settings))
            new_key = canonical_account_key(settings)
            if new_key != self._account_key or self._session_generation == 0:
                self._account_key = new_key
                self._session_generation += 1
            return {"reused_session": False}

        def close(self) -> None:
            return None

        def abort(self) -> None:
            raise AssertionError("Ordinary switch must NOT call service.abort()")

        def _ok(self, value, *, state=ReadState.LOADED):
            return ReadResult(
                value=value,
                state=state,
                source="fake_port",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
                session_generation=self._session_generation,
            )

        def search_parts_read(self, query_text: str, *, limit: int = 100, token=None, priority=None):
            self.calls.append(("search_parts_read", query_text))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            if callable(self.search_handler):
                return self.search_handler(query_text, limit=limit)
            return ReadResult(
                value=PartSearchResult(
                    query_text=query_text,
                    candidates=(),
                    state=ReadState.EMPTY,
                    complete=True,
                    session_generation=self._session_generation,
                ),
                state=ReadState.EMPTY,
                complete=True,
                session_generation=self._session_generation,
            )

        def part_basic_by_id(self, part_id: int, *, token=None, priority=None):
            self.calls.append(("part_basic_by_id", part_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            basic = self.basics_by_id.get(int(part_id))
            if isinstance(basic, ReadResult):
                return basic
            if basic is None:
                return ReadResult(
                    state=ReadState.ERROR,
                    complete=False,
                    errors=("Part(%d) 不存在" % int(part_id),),
                    session_generation=self._session_generation,
                )
            return self._ok(basic)

        def part_parents_read(
            self,
            part_id: int,
            *,
            expected_identity: str = "",
            allow_navigation_fallback: bool = False,
            token=None,
            priority=None,
        ):
            self.calls.append(("part_parents_read", part_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            edges = tuple(self.parents_by_id.get(int(part_id), ()))
            return self._ok(
                edges, state=ReadState.LOADED if edges else ReadState.EMPTY
            )

        def part_children_read(self, part_id: int, *, cursor=None, token=None, priority=None):
            self.calls.append(("part_children_read", part_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            override = self.children_error_by_id.get(int(part_id))
            if isinstance(override, Exception):
                raise override
            if isinstance(override, ReadResult):
                return override
            edges = tuple(self.children_by_id.get(int(part_id), ()))
            return self._ok(
                edges, state=ReadState.LOADED if edges else ReadState.EMPTY
            )

        def product_folders_read(self, *, force_refresh: bool = False, token=None, priority=None):
            self.calls.append(("product_folders_read", force_refresh))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            return self._ok(
                tuple(self.folders),
                state=ReadState.LOADED if self.folders else ReadState.EMPTY,
            )

        def products_in_folder_read(self, folder_path: str, *, token=None, priority=None):
            self.calls.append(("products_in_folder_read", folder_path))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            prods = tuple(self.products_by_folder.get(folder_path, ()))
            return self._ok(
                prods, state=ReadState.LOADED if prods else ReadState.EMPTY
            )

        def product_folder_paths_read(
            self, product_id: int, *, force_refresh: bool = False, token=None, priority=None
        ):
            self.calls.append(("product_folder_paths_read", product_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            paths = tuple(self.folder_paths_by_product.get(int(product_id), ()))
            return self._ok(
                paths, state=ReadState.LOADED if paths else ReadState.EMPTY
            )

        def product_root_parts_read(
            self, product_id: int, *, prefer_sql: bool = True, token=None, priority=None
        ):
            self.calls.append(("product_root_parts_read", product_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            edges = tuple(self.root_parts_by_product.get(int(product_id), ()))
            return self._ok(
                edges, state=ReadState.LOADED if edges else ReadState.EMPTY
            )

        def part_products_read(self, part_id: int, *, token=None, priority=None):
            self.calls.append(("part_products_read", part_id))
            if token is not None and token.is_cancelled:
                return ReadResult(state=ReadState.CANCELLED, errors=("请求已取消",))
            prods = tuple(self.products_by_part.get(int(part_id), ()))
            return self._ok(
                prods, state=ReadState.LOADED if prods else ReadState.EMPTY
            )

        def part_documents_read(self, part_id: int, *, token=None, priority=None):
            return self._ok((), state=ReadState.EMPTY)

        def query_product_read(self, keyword: str, *, token=None, priority=None):
            self.calls.append(("query_product_read", keyword))
            prods = tuple(self.query_products_by_keyword.get(keyword, ()))
            return self._ok(prods, state=ReadState.LOADED if prods else ReadState.EMPTY)

        def document_sizes_read(self, documents, *, token=None, priority=None):
            return self._ok({}, state=ReadState.EMPTY)


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for design tree tests")
class UploadDesignTreeRegressionTests(unittest.TestCase):
    def test_persisted_planned_parent_controls_planned_overlay(self):
        code = "04.13.V132-01"
        items = [
            {
                "code": code,
                "kind": "component",
                "prechecked": True,
                "planned_parent_code": "04.13",
                "planned_parent_part_id": 14369,
                "planned_parent_name": "传动部件",
                "planned_parent_source": "design_cache",
            }
        ]
        model = upload_design_tree.collect_planned_tree_nodes(
            items, [], {}, {}
        )
        placement = model["placements"][code]
        self.assertEqual(placement["anchor_kind"], "part")
        self.assertEqual(placement["anchor_code"], "04.13")
        self.assertEqual(placement["anchor_part_id"], 14369)
        self.assertEqual(model["change_types"][code], "新增")

    folder = "产品/试验系列"
    other_folder = "其他系列"
    machine = "03.TEST.001"
    other_code = "01.10.0002"
    root_part_id = 51

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.temp_root = Path(self.enterContext(_support.temp_dir("upload_design_tree_")))
        self.enterContext(
            patch.object(
                design_tree,
                "account_cache_path",
                side_effect=lambda s: self.temp_root
                / ("%s_%s.sqlite3" % (s.get("server_port"), str(s.get("user") or "").casefold())),
            )
        )
        self.settings = {"server_ip": "offline-fixture", "server_port": 8900, "user": "Test"}
        self.folders = [
            {"path": "产品", "name": "产品"},
            {"path": self.folder, "name": "试验系列"},
            {"path": self.other_folder, "name": self.other_folder},
        ]
        self.service = _FakePartReadPortService(self.folders)
        self.panel = upload_design_tree.UploadDesignTreePanel(
            settings_provider=lambda: self.settings,
            service_factory=lambda: self.service,
        )
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.shutdown)
        self.panel.ensure_initialized()
        self.cache = self.panel._cache
        self.cache.replace_skeleton(self.folders, [])
        self.panel._render_tree()

    def _seed_parts(self):
        for folder, product_id, part_id, code in (
            (self.folder, 101, self.root_part_id, self.machine),
            (self.other_folder, 102, 52, self.other_code),
        ):
            self.cache.replace_folder_products(
                design_tree.folder_node_id(folder),
                [{"object_id": product_id, "identity": "PRODUCT-%d" % product_id}],
            )
            product_node = design_tree.product_node_id(product_id, folder)
            self.cache.replace_product_roots(
                [product_node],
                [{"object_id": part_id, "identity": code}],
            )
        self.panel._render_tree()

    @staticmethod
    def _run_inline(worker, *, on_result, on_error, **_kwargs):
        try:
            result = worker()
        except Exception as exc:
            on_error(exc)
        else:
            on_result(result)

    def _wait_for(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        self.app.processEvents()
        return bool(predicate())

    def _part_id(self, product_id, folder, part_id):
        return design_tree.part_node_id(design_tree.product_node_id(product_id, folder), part_id)

    def test_account_switch_uses_canonical_key_and_rebuilds_pipeline(self):
        self.assertEqual(self.cache.account_key, "offline-fixture|8900|test")
        _r1, _l1, _loc1 = self.panel._ensure_pipeline(self.settings)
        self.settings = {"server_ip": "offline-fixture", "server_port": 8900, "user": "OtherUser"}
        self.panel.ensure_initialized()
        r2, l2, loc2 = self.panel._ensure_pipeline(self.settings)
        self.assertIsNot(r2, _r1)
        self.assertIsNot(l2, _l1)
        self.assertIsNot(loc2, _loc1)
        self.assertEqual(self.panel._cache.account_key, "offline-fixture|8900|otheruser")

    def test_repeated_locates_never_duplicate_the_plan_or_leave_ghosts(self):
        self._seed_parts()
        parent_id = self._part_id(101, self.folder, self.root_part_id)
        other_id = self._part_id(102, self.other_folder, 52)
        self.cache.replace_part_children(
            other_id,
            [{"child_id": self.root_part_id, "identity": self.machine, "reference": True}],
        )
        borrowed_id = design_tree.part_node_id(other_id, self.root_part_id)
        borrowed = self.panel._expand_node_preserving_others(borrowed_id)
        parent = self.panel._expand_node_preserving_others(parent_id)
        new_code = "01.10.0003"
        new_id = upload_design_tree.planned_node_id(new_code)
        items = [{"code": new_code, "kind": "component", "prechecked": True}]
        relations = [{"parent_code": self.machine, "child_code": new_code, "link_type": "own"}]
        external = {self.machine: {"object_id": self.root_part_id}}
        self.panel.sync_planned_nodes(items, relations, external)
        for _ in range(2):
            selected = self.panel._expand_node_preserving_others(
                parent_id, select_planned_id=new_id
            )
            self.assertIs(selected.parent(), parent)
            self.assertEqual(parent.childCount(), 1)
        self.assertFalse(
            any(
                (borrowed.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("planned")
                for i in range(borrowed.childCount())
            )
        )

        self.panel.sync_planned_nodes(items, [], external)
        self.assertNotIn(new_id, self.panel._planned_items_by_id)
        self.assertFalse(
            any(
                (parent.child(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("planned")
                for i in range(parent.childCount())
            )
        )

    def test_change_types_cover_new_and_existing_documents(self):
        new_code = "01.10.0003"
        upgrade_code = "01.10.0004"
        add_code = "01.10.0005"
        process_upgrade = "Z03.TEST.001"
        process_add = "M03.TEST.001"
        items = [
            {
                "code": new_code,
                "name": "计划新增子件",
                "kind": "component",
                "prechecked": True,
            },
            {
                "code": upgrade_code,
                "name": "已有图纸甲",
                "kind": "component",
                "prechecked": True,
                "existing_original": True,
            },
            {
                "code": add_code,
                "name": "已有宿主新增图纸",
                "kind": "component",
                "prechecked": True,
                "existing_original": True,
            },
            {
                "code": process_upgrade,
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
            },
            {
                "code": process_add,
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
            },
        ]
        relations = [
            {
                "parent_code": self.machine,
                "child_code": new_code,
                "link_type": "own",
            }
        ]
        external = {
            self.machine: {"object_id": self.root_part_id},
            upgrade_code: {"object_id": 61},
            add_code: {"object_id": 62},
        }
        precheck = {
            "document_states": {
                upgrade_code: {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 401,
                },
                add_code: {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 0,
                },
                process_upgrade: {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 501,
                },
                process_add: {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 0,
                },
            }
        }
        model = upload_design_tree.collect_planned_tree_nodes(
            items, relations, external, precheck
        )
        self.assertEqual(
            model["change_types"],
            {
                new_code: "新增",
                upgrade_code: "图纸升版",
                add_code: "图纸新增",
                process_upgrade: "工艺文档升版",
                process_add: "工艺文档新增",
            },
        )
        self.assertEqual(
            model["change_node_id_by_code"][new_code],
            upload_design_tree.planned_node_id(new_code),
        )
        self.assertEqual(
            model["change_node_id_by_code"][process_upgrade],
            upload_design_tree.document_change_node_id(process_upgrade),
        )
        machine_overlays = model["document_overlays_by_parent"][
            ("part", self.machine)
        ]
        self.assertEqual(
            {row["change_type"] for row in machine_overlays},
            {"工艺文档升版", "工艺文档新增"},
        )

    def test_document_change_overlays_attach_under_live_parts(self):
        self._seed_parts()
        parent_id = self._part_id(101, self.folder, self.root_part_id)
        existing_code = "01.10.0004"
        self.cache.replace_part_children(
            parent_id,
            [
                {
                    "child_id": 61,
                    "identity": existing_code,
                    "name": "已有图纸甲",
                    "reference": False,
                }
            ],
        )
        self.panel._expand_node_preserving_others(parent_id)
        items = [
            {
                "code": existing_code,
                "name": "已有图纸甲",
                "kind": "component",
                "prechecked": True,
                "existing_original": True,
            },
            {
                "code": "Z03.TEST.001",
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
            },
        ]
        precheck = {
            "document_states": {
                existing_code: {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 401,
                },
                "Z03.TEST.001": {
                    "known": True,
                    "host_has_documents": True,
                    "matching_document_id": 0,
                },
            }
        }
        self.panel.sync_planned_nodes(
            items,
            [],
            {self.machine: {"object_id": self.root_part_id}},
            precheck,
        )
        upgrade_item = self.panel._planned_items_by_id[
            upload_design_tree.document_change_node_id(existing_code)
        ]
        process_item = self.panel._planned_items_by_id[
            upload_design_tree.document_change_node_id("Z03.TEST.001")
        ]
        self.assertIn("【图纸升版】", upgrade_item.text(0))
        self.assertEqual(upgrade_item.text(1), "图纸升版")
        self.assertIn("【工艺文档新增】", process_item.text(0))
        self.assertEqual(process_item.text(1), "工艺文档新增")

    def test_cached_and_idle_selections_reject_late_locate_results(self):
        self._seed_parts()
        offline = {"01.10.9999": {"object_id": 1000}, self.machine: {"object_id": self.root_part_id}}
        queued = []
        with patch.object(
            upload_design_tree,
            "run_in_daemon",
            side_effect=lambda _worker, **kwargs: queued.append(kwargs),
        ):
            self.panel.locate_upload_target("01.10.9999", [], [], offline)
            self.panel.locate_upload_target(self.machine)
            current = self.panel.design_tree.currentItem()
            status = self.panel.locate_status_label.text()
            queued[0]["on_result"](self._part_id(102, self.other_folder, 52))
            self.assertIs(self.panel.design_tree.currentItem(), current)
            self.assertEqual(self.panel.locate_status_label.text(), status)

            self.panel.locate_upload_target("01.10.9999")
            self.panel.locate_upload_target("")
            idle_status = self.panel.locate_status_label.text()
            queued[1]["on_error"](RuntimeError("late locate"))
            self.assertEqual(self.panel.locate_status_label.text(), idle_status)

    def test_cold_product_anchor_uses_prechecked_id_and_folder(self):
        self.service.folder_paths_by_product[101] = (self.folder,)
        self.service.products_by_folder[self.folder] = [
            ProductRef(100, self.machine, "", folder_paths=(self.folder,)),
            ProductRef(101, "LEGACY-PRODUCT", "现有产品", folder_paths=(self.folder,)),
        ]
        item = {"code": self.machine, "kind": "machine_drawing", "prechecked": True}
        precheck = {
            "machine_products": [{
                "code": self.machine,
                "exists": True,
                "part_exists": False,
                "product_id": 101,
                "folder": self.folder,
            }],
        }
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            target = self.panel.locate_upload_target(self.machine, [item], [], {}, precheck)

        self.assertEqual(target["intent"].value, "product")
        self.assertIn(("products_in_folder_read", self.folder), self.service.calls)
        self.assertFalse(any(name == "search_parts_read" for name, _ in self.service.calls))
        self.assertIs(
            self.panel.design_tree.currentItem(),
            self.panel._planned_items_by_id[upload_design_tree.planned_node_id(self.machine)],
        )
        parent = self.panel.design_tree.currentItem().parent()
        data = parent.data(0, Qt.ItemDataRole.UserRole)
        self.assertEqual((data["object_id"], data["identity"]), (101, "LEGACY-PRODUCT"))

    def test_process_only_precheck_plans_machine_part_under_existing_product(self):
        process_code = "Z03.TEST.001"
        items = [
            {
                "code": process_code,
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
                "series_product_name": "试验产品",
                "series_product_exists": True,
                "series_product_part_exists": False,
                "series_product_folder": self.folder,
                "series_product_folder_exists": True,
                "machine_part_name": "试验整机零件",
            }
        ]
        precheck = {
            "machine_products": [
                {
                    "code": self.machine,
                    "exists": True,
                    "product_exists": True,
                    "product_id": 101,
                    "product_name": "试验产品",
                    "part_exists": False,
                    "part_id": 0,
                    "part_name": "",
                    "effective_machine_part_name": "试验整机零件",
                    "folder": self.folder,
                    "folder_exists": True,
                    "requested_name": "试验产品",
                }
            ],
            "document_states": {
                process_code: {
                    "known": True,
                    "matching_document_id": 0,
                }
            },
        }

        target = upload_design_tree.resolve_upload_tree_target(
            process_code, items, [], {}, precheck
        )
        self.assertEqual(target["mode"], "planned_new")
        self.assertEqual(target["anchor_kind"], "product")
        self.assertEqual(target["anchor_code"], self.machine)
        self.assertEqual(target["anchor_part_id"], 101)
        self.assertEqual(
            target["change_node_id"],
            upload_design_tree.document_change_node_id(process_code),
        )
        machine_target = upload_design_tree.resolve_upload_tree_target(
            self.machine, items, [], {}, precheck
        )
        self.assertEqual(machine_target["mode"], "planned_new")
        self.assertEqual(machine_target["anchor_kind"], "product")
        self.assertEqual(machine_target["anchor_code"], self.machine)
        self.assertEqual(machine_target["anchor_part_id"], 101)
        self.assertEqual(
            machine_target["planned_node_id"],
            upload_design_tree.planned_node_id(self.machine),
        )

        model = upload_design_tree.collect_planned_tree_nodes(
            items, [], {}, precheck
        )
        machine_place = model["placements"][self.machine]
        self.assertEqual(machine_place["anchor_kind"], "product")
        self.assertEqual(machine_place["anchor_part_id"], 101)
        self.assertEqual(machine_place["parent_kind"], "product")
        product_key = upload_design_tree._planned_product_key(
            101, self.folder
        )
        machine_rows = model["children_by_parent"][
            ("product", product_key)
        ]
        self.assertEqual(len(machine_rows), 1)
        self.assertEqual(machine_rows[0]["kind"], "part")
        self.assertEqual(machine_rows[0]["identity"], self.machine)
        self.assertEqual(machine_rows[0]["name"], "试验整机零件")
        self.assertFalse(machine_rows[0]["creates_product"])
        process_place = model["placements"][process_code]
        self.assertEqual(process_place["anchor_kind"], "product")
        self.assertEqual(process_place["anchor_part_id"], 101)
        self.assertEqual(process_place["parent_kind"], "planned_part")
        self.assertEqual(process_place["parent_key"], self.machine)
        overlay = model["document_overlays_by_parent"][
            ("planned_part", self.machine)
        ]
        self.assertEqual(
            [row["identity"] for row in overlay],
            [process_code],
        )

    def test_process_only_precheck_plans_machine_product_under_folder(self):
        process_code = "Z03.TEST.002"
        items = [
            {
                "code": process_code,
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
            }
        ]
        precheck = {
            "machine_products": [
                {
                    "code": self.machine,
                    "exists": False,
                    "product_exists": False,
                    "product_id": 0,
                    "product_name": "",
                    "part_exists": False,
                    "part_id": 0,
                    "part_name": "",
                    "effective_machine_part_name": "空气压缩机",
                    "folder": self.folder,
                    "folder_exists": True,
                    "requested_name": "试验产品",
                }
            ],
            "document_states": {
                process_code: {
                    "known": True,
                    "matching_document_id": 0,
                }
            },
        }

        target = upload_design_tree.resolve_upload_tree_target(
            process_code, items, [], {}, precheck
        )
        self.assertEqual(target["mode"], "planned_new")
        self.assertEqual(target["anchor_kind"], "folder")
        self.assertEqual(target["anchor_folder"], self.folder)
        self.assertEqual(target["anchor_part_id"], 0)
        machine_target = upload_design_tree.resolve_upload_tree_target(
            self.machine, items, [], {}, precheck
        )
        self.assertEqual(machine_target["mode"], "planned_new")
        self.assertEqual(machine_target["anchor_kind"], "folder")
        self.assertEqual(machine_target["anchor_folder"], self.folder)

        model = upload_design_tree.collect_planned_tree_nodes(
            items, [], {}, precheck
        )
        machine_place = model["placements"][self.machine]
        self.assertEqual(machine_place["anchor_kind"], "folder")
        self.assertTrue(machine_place["creates_product"])
        self.assertEqual(machine_place["product_name"], "试验产品")
        product_rows = model["children_by_parent"][
            ("folder", self.folder.casefold())
        ]
        self.assertEqual(len(product_rows), 1)
        self.assertEqual(product_rows[0]["kind"], "product")
        self.assertEqual(product_rows[0]["identity"], self.machine)
        self.assertEqual(product_rows[0]["name"], "试验产品")
        self.assertTrue(product_rows[0]["creates_product"])
        self.assertIn(
            ("planned_part", self.machine),
            model["document_overlays_by_parent"],
        )

    def test_process_only_prechecked_machine_part_renders_in_design_tree(self):
        process_code = "Z03.TEST.001"
        items = [
            {
                "code": process_code,
                "name": "",
                "kind": "process_doc",
                "machine": self.machine,
                "prechecked": True,
            }
        ]
        precheck = {
            "machine_products": [
                {
                    "code": self.machine,
                    "exists": True,
                    "product_exists": True,
                    "product_id": 101,
                    "product_name": "试验产品",
                    "part_exists": False,
                    "part_id": 0,
                    "part_name": "",
                    "effective_machine_part_name": "试验整机零件",
                    "folder": self.folder,
                    "folder_exists": True,
                    "requested_name": "试验产品",
                }
            ],
            "document_states": {
                process_code: {
                    "known": True,
                    "matching_document_id": 0,
                }
            },
        }
        self.cache.merge_precheck_machine_nodes(
            precheck["machine_products"]
        )
        self.panel._render_tree(preserve_expanded=True)
        self.panel.sync_planned_nodes(items, [], {}, precheck)
        product_node = self.panel._expand_node_preserving_others(
            design_tree.product_node_id(101, self.folder)
        )
        self.assertIsNotNone(product_node)
        self.panel._apply_planned_overlay()
        planned = self.panel._planned_items_by_id.get(
            upload_design_tree.planned_node_id(self.machine)
        )
        self.assertIsNotNone(planned)
        row = planned.data(0, Qt.ItemDataRole.UserRole)
        self.assertEqual(row["kind"], "part")
        self.assertEqual(row["identity"], self.machine)
        self.assertEqual(row["name"], "试验整机零件")
        self.assertIs(planned.parent(), product_node)

    def test_missing_product_precheck_item_locates_folder_without_live_info(self):
        code = "03.HT.HSG10-37"
        item = {
            "code": code,
            "kind": "machine_drawing",
            "prechecked": True,
            "series_product_name": "电驱螺杆天然气压缩机组",
            "series_product_folder": "HT合同特殊",
            "series_product_exists": False,
            "series_product_part_exists": False,
            "series_product_folder_exists": True,
        }

        target = upload_design_tree.resolve_upload_tree_target(
            code,
            [item],
            [],
            {},
            None,
        )

        self.assertEqual(target["mode"], "planned_new")
        self.assertEqual(target["anchor_kind"], "folder")
        self.assertEqual(target["anchor_folder"], "HT合同特殊")
        self.assertEqual(
            target["hints"]["folder_path"],
            "HT合同特殊",
        )

    def test_precheck_machine_seed_preserves_existing_siblings(self):
        self._seed_parts()
        folder_node = design_tree.folder_node_id(self.folder)
        product_node = design_tree.product_node_id(101, self.folder)
        root_part_node = design_tree.part_node_id(product_node, self.root_part_id)

        seeded = self.cache.merge_precheck_machine_nodes([
            {
                "code": "03.TEST.002",
                "identity": "03.TEST.002",
                "product_id": 202,
                "product_name": "新增确认产品",
                "part_id": 62,
                "part_exists": True,
                "folder": self.folder,
            }
        ])

        self.assertEqual(seeded, {"folders": 0, "products": 1, "parts": 1})
        product_ids = {
            int(row.get("object_id") or 0)
            for row in self.cache.children(folder_node)
            if row.get("kind") == "product"
        }
        self.assertEqual(product_ids, {101, 202})
        self.assertIsNotNone(self.cache.node(root_part_node))
        seeded_product = design_tree.product_node_id(202, self.folder)
        self.assertIsNotNone(
            self.cache.node(design_tree.part_node_id(seeded_product, 62))
        )

    def test_apply_precheck_info_seeds_cache_and_warms_helper(self):
        info = {
            "machine_products": [
                {
                    "code": self.machine,
                    "identity": self.machine,
                    "product_id": 303,
                    "product_name": "预检产品",
                    "part_id": 73,
                    "part_exists": True,
                    "folder": self.folder,
                }
            ]
        }
        with patch.object(
            upload_design_tree,
            "run_in_daemon",
            side_effect=self._run_inline,
        ):
            seeded = self.panel.apply_precheck_info(info)

        self.assertEqual(seeded["products"], 1)
        self.assertEqual(seeded["parts"], 1)
        self.assertIsNotNone(
            self.cache.node(
                design_tree.part_node_id(
                    design_tree.product_node_id(303, self.folder),
                    73,
                )
            )
        )
        self.assertEqual(len(self.service.connect_calls), 1)
        connected = self.service.connect_calls[0]
        self.assertEqual(connected["server_ip"], self.settings["server_ip"])
        self.assertEqual(connected["server_port"], self.settings["server_port"])
        self.assertEqual(connected["user"], self.settings["user"])

    def test_search_prefers_exact_code_and_blocks_truncated_or_duplicate(self):
        self._seed_parts()
        other = self.panel._expand_node_preserving_others(
            design_tree.product_node_id(102, self.other_folder)
        )
        self.service.search_handler = lambda q, limit=100: ReadResult(
            value=PartSearchResult(
                query_text=q,
                parsed_code=self.machine if q == self.machine else "",
                candidates=(
                    PartSearchCandidate(self.root_part_id, self.machine, "试验整机"),
                    PartSearchCandidate(52, self.other_code, "试验子件"),
                ),
                state=ReadState.LOADED,
                complete=True,
                truncated=False,
            ),
            state=ReadState.LOADED,
            complete=True,
        )
        with (
            patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline),
            patch.object(upload_design_tree, "PartSearchChoiceDialog") as picker,
        ):
            self.panel.search_edit.setText(self.machine)
            self.panel.search_edit.returnPressed.emit()
            picker.assert_not_called()
            self.assertEqual(
                self.panel.design_tree.currentItem().data(0, Qt.ItemDataRole.UserRole)["identity"],
                self.machine,
            )
            self.assertTrue(other.isExpanded())

            picker.return_value.exec.return_value = QDialog.DialogCode.Accepted
            picker.return_value.selected_identity = self.other_code
            self.panel.search_edit.setText("试验")
            self.panel.search_button.click()
            picker.assert_called_once()
            self.assertEqual(
                self.panel.design_tree.currentItem().data(0, Qt.ItemDataRole.UserRole)["identity"],
                self.other_code,
            )
            self.assertTrue(other.isExpanded())

            # Truncated exact result must refuse auto-pick and open picker
            picker.reset_mock()
            self.service.search_handler = lambda q, limit=100: ReadResult(
                value=PartSearchResult(
                    query_text=q,
                    parsed_code=self.machine,
                    candidates=(
                        PartSearchCandidate(self.root_part_id, self.machine, "试验整机"),
                    ),
                    state=ReadState.LOADED,
                    complete=True,
                    truncated=True,
                    has_more=True,
                ),
                state=ReadState.LOADED,
                complete=True,
                truncated=True,
                has_more=True,
            )
            picker.return_value.exec.return_value = QDialog.DialogCode.Rejected
            self.panel.search_edit.setText(self.machine)
            self.panel.search_button.click()
            picker.assert_called_once()

            # Duplicate identity blocks auto-pick cleanly
            picker.reset_mock()
            self.service.search_handler = lambda q, limit=100: ReadResult(
                value=PartSearchResult(
                    query_text=q,
                    parsed_code=self.machine,
                    candidates=(
                        PartSearchCandidate(self.root_part_id, self.machine, "甲"),
                        PartSearchCandidate(99, self.machine, "乙"),
                    ),
                    state=ReadState.LOADED,
                    complete=True,
                ),
                state=ReadState.LOADED,
                complete=True,
            )
            self.panel.search_edit.setText(self.machine)
            self.panel.search_button.click()
            picker.assert_not_called()
            self.assertIn("对应多个 Part", self.panel.locate_status_label.text())

    def test_late_search_cannot_override_a_newer_input(self):
        queued = []
        with patch.object(
            upload_design_tree,
            "run_in_daemon",
            side_effect=lambda _worker, **kwargs: queued.append(kwargs),
        ):
            self.panel.search_edit.setText(self.machine)
            self.panel.search_button.click()
            self.panel.search_edit.setText(self.other_code)
            self.panel.search_button.click()
            status = self.panel.locate_status_label.text()
            queued[0]["on_result"](
                PartSearchResult(
                    query_text=self.machine,
                    parsed_code=self.machine,
                    candidates=(PartSearchCandidate(51, self.machine, "试验整机"),),
                    state=ReadState.LOADED,
                    complete=True,
                )
            )
            self.assertEqual(self.panel.locate_status_label.text(), status)
            self.assertIsNone(self.panel.design_tree.currentItem())

    def test_cold_part_locate_loads_remote_chain_with_stable_link_ids(self):
        child_code = "01.10.0007"
        child_id = 77
        prod_ref = ProductRef(
            101, "PRODUCT-101", "试验产品", folder_paths=(self.folder,)
        )
        self.service.basics_by_id[child_id] = PartBasic(
            part_id=child_id, identity=child_code, name="冷缓存子件"
        )
        self.service.products_by_part[child_id] = [prod_ref]
        self.service.parents_by_id[child_id] = [
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=child_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1037,
                link_id=901,
                parent_identity=self.machine,
                parent_name="试验整机",
                child_identity=child_code,
                child_name="冷缓存子件",
            )
        ]
        self.service.parents_by_id[self.root_part_id] = []
        self.service.products_by_part[self.root_part_id] = [prod_ref]
        self.service.root_parts_by_product[101] = [
            PathEdge(
                parent_kind="product",
                parent_id=101,
                child_kind="part",
                child_id=self.root_part_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1012,
                link_id=801,
                parent_identity="PRODUCT-101",
                parent_name="试验产品",
                child_identity=self.machine,
                child_name="试验整机",
            )
        ]
        self.service.products_by_folder[self.folder] = [prod_ref]
        items = [
            {
                "code": child_code,
                "name": "冷缓存子件",
                "kind": "component",
                "prechecked": True,
                "existing_original": True,
            }
        ]
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            self.panel.locate_upload_target(
                child_code,
                items,
                [],
                {child_code: {"object_id": child_id}},
            )

        current = self.panel.design_tree.currentItem()
        self.assertIsNotNone(current)
        data = current.data(0, Qt.ItemDataRole.UserRole) or {}
        self.assertTrue(data.get("planned"))
        self.assertEqual(data.get("identity"), child_code)
        self.assertIsNotNone(current.parent())
        parent_data = current.parent().data(0, Qt.ItemDataRole.UserRole) or {}
        self.assertEqual(
            (parent_data.get("object_id"), parent_data.get("identity")),
            (child_id, child_code),
        )
        part_nodes = self.cache.find_part_nodes(child_id)
        self.assertEqual(len(part_nodes), 1)
        expected_prod_nid = design_tree.product_node_id(101, self.folder)
        expected_root_nid = design_tree.product_root_node_id(
            expected_prod_nid, self.root_part_id, link_id=801, link_class_id=1012
        )
        expected_child_nid = design_tree.part_edge_node_id(expected_root_nid, 1037, 901)
        self.assertEqual(part_nodes[0]["node_id"], expected_child_nid)
        self.assertIn(child_code, self.panel.locate_status_label.text())
        self.assertNotIn("定位失败", self.panel.locate_status_label.text())
        self.assertIn(("part_basic_by_id", child_id), self.service.calls)
        self.assertIn(("part_parents_read", child_id), self.service.calls)
        self.assertIn(("product_root_parts_read", 101), self.service.calls)
        self.assertTrue(
            any(
                name == "products_in_folder_read"
                for name, _value in self.service.calls
            )
        )
        self.assertNotIn(
            "product_folder_paths_read",
            {name for name, _value in self.service.calls},
        )

    def test_locate_hydrates_target_parent_siblings_and_keeps_selection(self):
        child_code = "01.10.0007"
        sibling_code = "01.10.0008"
        child_id = 77
        sibling_id = 78
        prod_ref = ProductRef(
            101, "PRODUCT-101", "试验产品", folder_paths=(self.folder,)
        )
        self.service.basics_by_id[child_id] = PartBasic(
            part_id=child_id, identity=child_code, name="冷缓存子件"
        )
        self.service.products_by_part[child_id] = [prod_ref]
        self.service.parents_by_id[child_id] = [
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=child_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1037,
                link_id=901,
                parent_identity=self.machine,
                parent_name="试验整机",
                child_identity=child_code,
                child_name="冷缓存子件",
            )
        ]
        self.service.children_by_id[self.root_part_id] = [
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=child_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1037,
                link_id=901,
                child_identity=child_code,
                child_name="冷缓存子件",
            ),
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=sibling_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1037,
                link_id=902,
                child_identity=sibling_code,
                child_name="同级子件",
            ),
        ]
        self.service.parents_by_id[self.root_part_id] = []
        self.service.products_by_part[self.root_part_id] = [prod_ref]
        self.service.root_parts_by_product[101] = [
            PathEdge(
                parent_kind="product",
                parent_id=101,
                child_kind="part",
                child_id=self.root_part_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1012,
                link_id=801,
                parent_identity="PRODUCT-101",
                parent_name="试验产品",
                child_identity=self.machine,
                child_name="试验整机",
            )
        ]
        self.service.products_by_folder[self.folder] = [prod_ref]
        item = {
            "code": child_code,
            "name": "冷缓存子件",
            "kind": "component",
            "prechecked": True,
            "existing_original": True,
        }
        with patch.object(
            upload_design_tree, "run_in_daemon", side_effect=self._run_inline
        ):
            self.panel.locate_upload_target(
                child_code,
                [item],
                [],
                {child_code: {"object_id": child_id}},
            )

        target_current = self.panel.design_tree.currentItem()
        self.assertIsNotNone(target_current)
        target_identity_at_capture = (
            target_current.data(0, Qt.ItemDataRole.UserRole) or {}
        ).get("identity")
        self.assertTrue(
            any(
                (row.data(0, Qt.ItemDataRole.UserRole) or {}).get("object_id")
                == child_id
                for row in (
                    target_current,
                    target_current.parent(),
                )
                if row is not None
            )
        )
        def _ancestors_complete():
            target_nodes = self.cache.find_part_nodes(child_id)
            if len(target_nodes) != 1:
                return False
            root_nodes = self.cache.find_part_nodes(self.root_part_id)
            if len(root_nodes) != 1:
                return False
            with self.cache.batch():
                path = self.cache.ancestor_path(target_nodes[0]["node_id"])
                root_children = self.cache.children(root_nodes[0]["node_id"])
            root_item = self.panel._nodes.get(root_nodes[0]["node_id"])
            ui_identities = (
                {
                    (
                        root_item.child(index).data(
                            0, Qt.ItemDataRole.UserRole
                        )
                        or {}
                    ).get("identity")
                    for index in range(root_item.childCount())
                }
                if root_item is not None
                else set()
            )
            return (
                len(path) >= 4
                and len(root_children) >= 2
                and not self.panel._loading
                and {child_code, sibling_code}.issubset(ui_identities)
                and all(
                ancestor.get("children_state") == "complete"
                for ancestor in path[:-1]
                if ancestor.get("kind") in ("folder", "product", "part")
                )
            )

        self.assertTrue(
            self._wait_for(_ancestors_complete),
            msg=self.panel.locate_status_label.text(),
        )
        root_items = self.cache.find_part_nodes(self.root_part_id)
        self.assertTrue(root_items)
        root_item = self.panel._nodes.get(root_items[0]["node_id"])
        self.assertIsNotNone(root_item)
        sibling_identities = {
            (
                root_item.child(index).data(0, Qt.ItemDataRole.UserRole)
                or {}
            ).get("identity")
            for index in range(root_item.childCount())
        }
        self.assertTrue(
            {child_code, sibling_code}.issubset(sibling_identities),
            msg=(
                "root_children="
                + repr(sorted(str(v) for v in sibling_identities))
                + " current="
                + repr(target_identity_at_capture)
                + " status="
                + self.panel.locate_status_label.text()
                + " load_status="
                + self.panel.status_label.text()
                + " db_root_children="
                + repr(
                    [
                        child.get("identity")
                        for child in self.cache.children(
                            root_items[0]["node_id"]
                        )
                    ]
                )
            ),
        )
        self.assertIn(("part_children_read", self.root_part_id), self.service.calls)

    def test_ambiguous_multi_folder_never_blindly_picks_first(self):
        target_code = "01.10.0099"
        target_id = 99
        prod_ref = ProductRef(
            101,
            "PRODUCT-101",
            "试验产品",
            folder_paths=(self.folder, self.other_folder),
        )
        self.service.basics_by_id[target_id] = PartBasic(
            part_id=target_id, identity=target_code, name="多目录子件"
        )
        self.service.products_by_part[target_id] = [prod_ref]
        self.service.parents_by_id[target_id] = []
        self.service.root_parts_by_product[101] = [
            PathEdge(
                parent_kind="product",
                parent_id=101,
                child_kind="part",
                child_id=target_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1012,
                link_id=802,
                child_identity=target_code,
                child_name="多目录子件",
            )
        ]
        self.service.products_by_folder[self.folder] = [prod_ref]
        self.service.products_by_folder[self.other_folder] = [prod_ref]

        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            self.panel.locate_upload_target(
                target_code,
                [{"code": target_code, "kind": "component", "prechecked": True, "existing_original": True}],
                [],
                {target_code: {"object_id": target_id}},
            )

        self.assertIsNone(self.panel.design_tree.currentItem())
        status = self.panel.locate_status_label.text()
        self.assertIn("多个有效路径", status)
        self.assertIn(self.folder, status)
        self.assertIn(self.other_folder, status)

    def test_children_lazy_load_uses_loader_handles_stable_links_and_errors(self):
        self._seed_parts()
        parent_nid = self._part_id(101, self.folder, self.root_part_id)
        parent_item = self.panel._expand_node_preserving_others(parent_nid)
        self.assertIsNotNone(parent_item)

        # Two distinct links between the same parent and child must both mount cleanly
        self.service.children_by_id[self.root_part_id] = [
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=88,
                reference_state=ReferenceState.OWNER,
                link_class_id=1037,
                link_id=1001,
                serial_no=1,
                child_identity="01.10.0088",
                child_name="双关系件",
            ),
            PathEdge(
                parent_kind="part",
                parent_id=self.root_part_id,
                child_kind="part",
                child_id=88,
                reference_state=ReferenceState.BORROW,
                link_class_id=1037,
                link_id=1002,
                serial_no=2,
                child_identity="01.10.0088",
                child_name="双关系件",
            ),
        ]
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            self.panel._load_network_children(parent_item)

        self.assertEqual(parent_item.childCount(), 2)
        node_ids = {
            parent_item.child(i).data(0, Qt.ItemDataRole.UserRole)["node_id"]
            for i in range(parent_item.childCount())
        }
        self.assertEqual(
            node_ids,
            {
                design_tree.part_edge_node_id(parent_nid, 1037, 1001),
                design_tree.part_edge_node_id(parent_nid, 1037, 1002),
            },
        )

        # Error must NOT be swallowed as empty
        other_nid = self._part_id(102, self.other_folder, 52)
        other_item = self.panel._expand_node_preserving_others(other_nid)
        self.service.children_error_by_id[52] = ReadResult(
            state=ReadState.ERROR,
            complete=False,
            errors=("SQL与EAP均不可用",),
        )
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            self.panel._load_network_children(other_item)
        self.assertIn("失败", self.panel.status_label.text())
        self.assertIn("SQL与EAP均不可用", self.panel.status_label.text())

        # QueryCancelledError must be handled without treating as empty or calling abort()
        self.service.children_error_by_id[52] = QueryCancelledError("已取消")
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            self.panel._load_network_children(other_item)
        self.assertIn("取消", self.panel.status_label.text())

    def test_verify_upload_anchor_enforces_live_session_validation(self):
        self._seed_parts()
        # Even though cache has root_part_id, live port returns ERROR -> verify_upload_anchor must reject
        self.service.basics_by_id[self.root_part_id] = ReadResult(
            state=ReadState.ERROR,
            complete=False,
            errors=("会话校验失败",),
        )
        bad_res = self.panel.verify_upload_anchor(
            part_id=self.root_part_id,
            expected_identity=self.machine,
        )
        self.assertNotEqual(bad_res.state, PathState.RESOLVED)

        # When live session returns fresh data, verify_upload_anchor succeeds
        prod_ref = ProductRef(101, "PRODUCT-101", "试验产品", folder_paths=(self.folder,))
        self.service.basics_by_id[self.root_part_id] = PartBasic(
            part_id=self.root_part_id, identity=self.machine, name="试验整机"
        )
        self.service.parents_by_id[self.root_part_id] = []
        self.service.products_by_part[self.root_part_id] = [prod_ref]
        self.service.root_parts_by_product[101] = [
            PathEdge(
                parent_kind="product",
                parent_id=101,
                child_kind="part",
                child_id=self.root_part_id,
                reference_state=ReferenceState.OWNER,
                link_class_id=1012,
                link_id=801,
                child_identity=self.machine,
                child_name="试验整机",
            )
        ]
        self.service.products_by_folder[self.folder] = [prod_ref]
        ok_res = self.panel.verify_upload_anchor(
            part_id=self.root_part_id,
            expected_identity=self.machine,
            product_id=101,
            folder_path=self.folder,
        )
        self.assertEqual(ok_res.state, PathState.RESOLVED)
        self.assertEqual(ok_res.design_path.folder_path, self.folder)

        requests = upload_design_tree.build_upload_anchor_requests(
            {
                "machine_products": [
                    {
                        "code": self.machine,
                        "part_exists": True,
                        "part_id": self.root_part_id,
                        "product_exists": True,
                        "product_id": 101,
                        "folder": self.folder,
                    }
                ],
                "existing_original_items": [
                    {"code": self.machine, "part_id": self.root_part_id},
                    {"code": "01.EXISTING", "part_id": 77},
                ],
            }
        )
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["part_id"], self.root_part_id)
        self.assertEqual(requests[1]["part_id"], 77)

        service, locator, prepared = (
            self.panel.prepare_upload_anchor_verification(
                self.settings,
                {
                    "machine_products": [
                        {
                            "code": self.machine,
                            "part_exists": True,
                            "part_id": self.root_part_id,
                            "product_exists": True,
                            "product_id": 101,
                            "folder": self.folder,
                        }
                    ]
                },
            )
        )
        verified = self.panel.verify_upload_anchor_requests(
            service,
            locator,
            prepared,
        )
        self.assertTrue(verified["ok"], verified)
        self.assertEqual(verified["checked"], 1)

    def test_sync_after_caxa_write_marks_stale_and_preserves_expanded_branches(self):
        self._seed_parts()
        other_prod_nid = design_tree.product_node_id(102, self.other_folder)
        self.panel._expand_node_preserving_others(other_prod_nid)
        other_folder_nid = design_tree.folder_node_id(self.other_folder)
        self.assertTrue(self.panel._nodes[other_folder_nid].isExpanded())
        self.assertTrue(self.panel._nodes[other_prod_nid].isExpanded())

        self.panel.sync_after_caxa_write({"codes": [self.machine], "reason": "upload"})
        self.assertTrue(self.panel._nodes[other_folder_nid].isExpanded())
        self.assertTrue(self.panel._nodes[other_prod_nid].isExpanded())
        machine_nodes = self.cache.find_parts_by_identity(self.machine)
        self.assertTrue(machine_nodes)
        self.assertEqual(machine_nodes[0]["freshness"], "stale")
        self.assertIn("已同步 CAXA 变更", self.panel.status_label.text())

    def test_upload_panel_product_locate_without_hint_returns_ambiguous_never_picks_first_folder(self):
        # Product exists under BOTH self.folder and self.other_folder; without folder hint,
        # the full UploadDesignTreePanel flow must return AMBIGUOUS rather than auto-picking folder_paths[0].
        multi_prod = ProductRef(
            205,
            "03.MULTI.01",
            "多目录产品",
            folder_paths=(self.folder, self.other_folder),
        )
        self.service.query_products_by_keyword["03.MULTI.01"] = [multi_prod]
        self.service.folder_paths_by_product[205] = (self.folder, self.other_folder)
        self.service.products_by_folder[self.folder] = [multi_prod]
        self.service.products_by_folder[self.other_folder] = [multi_prod]

        item = {
            "code": "03.MULTI.01",
            "kind": "machine_drawing",
            "prechecked": True,
            "series_product_exists": True,
            "series_product_part_exists": False,
        }
        with patch.object(upload_design_tree, "run_in_daemon", side_effect=self._run_inline):
            res = self.panel.locate_upload_target("03.MULTI.01", [item], [], {}, None)

        self.assertEqual(res["intent"].value, "product")
        self.assertIn("多个", self.panel.locate_status_label.text())
        self.assertIsNone(
            self.panel._planned_items_by_id.get(
                upload_design_tree.planned_node_id("03.MULTI.01")
            )
        )

    def test_planned_machine_child_attaches_without_product_node_id_and_cache_rejects_borrow_unknown(self):
        self._seed_parts()
        other_prod_nid = design_tree.product_node_id(102, self.other_folder)
        self.panel.sync_planned_nodes(
            [
                {
                    "code": "03.OTHER.NEW",
                    "name": "整机新品",
                    "kind": "machine_drawing",
                    "prechecked": True,
                    "series_product_exists": True,
                    "series_product_part_exists": False,
                }
            ],
            [],
            None,
            {
                "machine_products": [
                    {
                        "code": "03.OTHER.NEW",
                        "exists": True,
                        "part_exists": False,
                        "product_id": 102,
                        "folder": self.other_folder,
                        "folder_exists": True,
                    }
                ]
            },
        )
        self.panel._expand_node_preserving_others(other_prod_nid)
        prod_item = self.panel._nodes.get(other_prod_nid)
        self.assertIsNotNone(prod_item)
        child_rows = [
            prod_item.child(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(prod_item.childCount())
        ]
        self.assertTrue(
            any(
                isinstance(r, dict)
                and r.get("planned")
                and r.get("identity") == "03.OTHER.NEW"
                for r in child_rows
            )
        )

        # BORROW and UNKNOWN ancestors must be rejected by check_fresh_cached_target / find_unique_owner_part_node
        prod_nid = design_tree.product_node_id(101, self.folder)
        self.cache.upsert_path_skeleton(
            folder_path=self.folder,
            product={
                "product_id": 101,
                "identity": "03.P101",
                "name": "测试产品",
            },
            chain_nodes=[
                {"object_id": self.root_part_id, "identity": self.machine, "name": "整机", "link_id": 1, "link_class_id": 1012},
                {"object_id": 9901, "identity": "01.BRW.1", "name": "借用节点"},
                {"object_id": 9902, "identity": "01.UNK.1", "name": "未知节点"},
            ],
            edges=[
                PathEdge("product", 101, "part", self.root_part_id, ReferenceState.OWNER, link_id=1, link_class_id=1012),
                PathEdge("part", self.root_part_id, "part", 9901, ReferenceState.BORROW, link_id=91, link_class_id=1037),
                PathEdge("part", self.root_part_id, "part", 9902, ReferenceState.UNKNOWN, link_id=92, link_class_id=1037),
            ],
            account_key=self.cache.account_key,
            cache_path=str(self.cache.path),
        )
        self.assertIsNone(self.cache.find_unique_owner_part_node("01.BRW.1"))
        self.assertIsNone(self.cache.find_unique_owner_part_node("01.UNK.1"))
        ok_b, *_ = self.cache.check_fresh_cached_target(intent="owner", part_id=9901, code="01.BRW.1")
        ok_u, *_ = self.cache.check_fresh_cached_target(intent="owner", part_id=9902, code="01.UNK.1")
        self.assertFalse(ok_b)
        self.assertFalse(ok_u)

    def test_process_only_overlay_prefers_latest_inline_machine_part_name(self):
        items = [
            {
                "code": "P03.HE.001",
                "kind": "process_doc",
                "machine": "03.HE.001",
                "name": "工艺规程",
                "machine_part_name": "空气压缩机",
                "machine_part_name_resolved": "空气压缩机",
                "prechecked": True,
            }
        ]
        precheck_info = {
            "machine_products": [
                {
                    "code": "03.HE.001",
                    "exists": True,
                    "part_exists": False,
                    "product_id": 201,
                    "folder": self.folder,
                    "folder_exists": True,
                    "effective_machine_part_name": "",
                    "machine_part_name_required": True,
                }
            ]
        }
        overlay = upload_design_tree.collect_planned_tree_nodes(
            items, [], {}, precheck_info
        )
        planned_part = overlay["placements"]["03.HE.001"]
        self.assertEqual(planned_part["name"], "空气压缩机")
        child_rows = [
            row
            for rows in overlay["children_by_parent"].values()
            for row in rows
            if row.get("identity") == "03.HE.001"
        ]
        self.assertEqual(len(child_rows), 1)
        self.assertEqual(child_rows[0]["name"], "空气压缩机")

    def test_query_settings_blocks_password_decrypt_failure(self):
        fresh_service = _FakePartReadPortService()
        panel = upload_design_tree.UploadDesignTreePanel(
            settings_provider=lambda: {
                "server_ip": "10.0.0.1",
                "server_port": "8900",
                "user": "tester",
                "password": "",
                "password_decrypt_failed": True,
            },
            service_factory=lambda: fresh_service,
        )
        try:
            with self.assertRaises(QueryServiceError) as ctx:
                panel._query_settings()
            self.assertIn("无法在当前 Windows 用户下解密", str(ctx.exception))
            self.assertEqual(fresh_service.connect_calls, [])
        finally:
            panel.shutdown()
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()

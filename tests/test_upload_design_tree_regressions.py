"""Offline Qt regression tests for the upload page's right-hand design tree."""

import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import _support


HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None
if HAS_PYSIDE6:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog

    import design_tree
    from qt_ui import upload_design_tree


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 is required for design tree tests")
class UploadDesignTreeRegressionTests(unittest.TestCase):
    folder = "产品/试验系列"
    other_folder = "其他系列"
    machine = "03.TEST.001"
    other_code = "01.10.0002"
    root_part_id = 51

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        root = self.enterContext(_support.temp_dir("upload_design_tree_"))
        self.enterContext(
            patch.object(design_tree, "account_cache_path", return_value=Path(root) / "tree.sqlite3")
        )
        self.settings = {"server_ip": "offline-fixture", "server_port": 8900, "user": "test"}
        self.service = Mock()
        self.panel = upload_design_tree.UploadDesignTreePanel(
            settings_provider=lambda: self.settings,
            service_factory=lambda: self.service,
        )
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.shutdown)
        self.panel.ensure_initialized()
        self.cache = self.panel._cache
        self.folders = [
            {"path": "产品", "name": "产品"},
            {"path": self.folder, "name": "试验系列"},
            {"path": self.other_folder, "name": self.other_folder},
        ]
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

    def _part_id(self, product_id, folder, part_id):
        return design_tree.part_node_id(design_tree.product_node_id(product_id, folder), part_id)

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
        self.service.products_in_folder.return_value = [
            {"object_id": 100, "identity": self.machine},
            {"object_id": 101, "identity": "LEGACY-PRODUCT", "name": "现有产品"},
        ]
        self.service.navigate.side_effect = AssertionError("The host Part does not yet exist")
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
            self.panel.locate_upload_target(self.machine, [item], [], {}, precheck)

        self.service.products_in_folder.assert_called_once_with(self.folder)
        self.service.navigate.assert_not_called()
        self.assertIs(
            self.panel.design_tree.currentItem(),
            self.panel._planned_items_by_id[upload_design_tree.planned_node_id(self.machine)],
        )
        parent = self.panel.design_tree.currentItem().parent()
        data = parent.data(0, Qt.ItemDataRole.UserRole)
        self.assertEqual((data["object_id"], data["identity"]), (101, "LEGACY-PRODUCT"))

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
        self.assertEqual(self.service.connect.call_count, 1)
        connected = self.service.connect.call_args.args[0]
        self.assertEqual(connected["server_ip"], self.settings["server_ip"])
        self.assertEqual(connected["server_port"], self.settings["server_port"])
        self.assertEqual(connected["user"], self.settings["user"])

    def test_search_prefers_exact_code_and_prompts_for_ambiguous_name(self):
        self._seed_parts()
        other = self.panel._expand_node_preserving_others(
            design_tree.product_node_id(102, self.other_folder)
        )
        self.service.search_parts.return_value = {
            "matches": [
                {"identity": self.machine, "object_id": self.root_part_id, "name": "试验整机"},
                {"identity": self.other_code, "object_id": 52, "name": "试验子件"},
            ],
        }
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
            queued[0]["on_result"]({"matches": [{"identity": self.machine, "object_id": 51}]})
            self.assertEqual(self.panel.locate_status_label.text(), status)
            self.assertIsNone(self.panel.design_tree.currentItem())

    def test_cold_part_locate_loads_remote_chain_without_unbound_local_error(self):
        child_code = "01.10.0007"
        child_id = 77
        self.service.navigate.return_value = {
            "part": {"object_id": child_id, "identity": child_code, "name": "冷缓存子件"},
            "products": [
                {
                    "product_id": 101,
                    "product_identity": "PRODUCT-101",
                    "folder_paths": [self.folder],
                }
            ],
        }
        self.service.products_in_folder.return_value = [
            {"object_id": 101, "identity": "PRODUCT-101", "name": "试验产品"}
        ]
        self.service.product_root_parts_sql.return_value = [
            {"object_id": self.root_part_id, "identity": self.machine, "name": "试验整机"}
        ]
        self.service.part_parents_sql.return_value = [
            {
                "parent_id": self.root_part_id,
                "parent_identity": self.machine,
                "parent_name": "试验整机",
                "reference": False,
            }
        ]
        self.service.part_children_sql.return_value = [
            {
                "child_id": child_id,
                "identity": child_code,
                "name": "冷缓存子件",
                "reference": False,
            }
        ]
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
        self.assertTrue(self.cache.find_part_nodes(child_id))
        self.assertIn(child_code, self.panel.locate_status_label.text())
        self.assertNotIn("定位失败", self.panel.locate_status_label.text())
        self.service.navigate.assert_called_once_with(child_code)
        self.service.product_root_parts_sql.assert_called_once_with(101)
        self.service.part_parents_sql.assert_called_once_with(child_id)
        self.service.part_children_sql.assert_called_once_with(self.root_part_id)


if __name__ == "__main__":
    unittest.main()

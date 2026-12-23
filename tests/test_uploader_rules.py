"""Upload/link rules: explicit parent, own vs borrow, partial completion, class."""

import json
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import _support
import drawing_bundle
import journal
import staging
import upload_core
from caxa.bridge import CaxaError
from caxa.uploader import (
    DRAWING_2D,
    CaxaUploader,
    UnverifiedResult,
    own_part_parent_ids,
)
from reference_state import ReferenceState, parse_optional_bool, parse_reference_state


class DrawingNameMatchTests(unittest.TestCase):
    def test_matching_normalizes_punctuation_and_whitespace(self):
        uploader = CaxaUploader(None)
        existing = {
            "object_id": 35759,
            "name": "01.21.01.SFD2-17 钣金（二潜水瓶防爆箱） .pdf",
        }
        matched = uploader._find_matching_drawing(
            [existing],
            "01.21.01.SFD2-17 钣金 (二潜水瓶防爆箱).pdf",
            "",
        )
        self.assertIs(matched, existing)

    def test_matching_does_not_ignore_changed_chinese_name(self):
        uploader = CaxaUploader(None)
        existing = {
            "object_id": 35759,
            "name": "01.21.01.SFD2-17 钣金（二潜水防爆箱）.pdf",
        }
        matched = uploader._find_matching_drawing(
            [existing],
            "01.21.01.SFD2-17 钣金（二潜水瓶防爆箱）.pdf",
            "",
        )
        self.assertIsNone(matched)

    def test_matching_falls_back_to_code_from_drawing_name(self):
        uploader = CaxaUploader(None)
        existing = {
            "object_id": 35759,
            "name": "01.21.01.SFD2-17 旧名称（二潜水瓶防爆箱）.pdf",
            "draw_no": "",
        }
        matched = uploader._find_matching_drawing(
            [existing],
            "01.21.01.SFD2-17 新名称 (二潜水瓶防爆箱).pdf",
            "01.21.01.SFD2-17",
        )
        self.assertIs(matched, existing)


class HelperProductQueryGuardTests(unittest.TestCase):
    def test_query_product_uses_fixed_readonly_sql(self):
        source = _support.read_helper_source()
        method = source.split(
            "static Dictionary<string, object> CmdQueryProduct",
            1,
        )[1].split(
            "static Dictionary<string, object> CmdFindProductByPart",
            1,
        )[0]
        self.assertIn("FROM T_Product", method)
        self.assertNotIn("_svc.QueryProduct", method)


class HelperDrawingCodeFallbackTests(unittest.TestCase):
    def test_drawing_draw_no_falls_back_to_instance_property(self):
        source = _support.read_helper_source()
        method = source.split(
            "static string DrawingDrawNo(IEAPDrawingEntity drawing)",
            1,
        )[1].split(
            "static string DrawingNameMatchKey(string value)",
            1,
        )[0]
        self.assertIn("drawing.DrawNo", method)
        self.assertIn('"drawno", "DrawNo"', method)
        self.assertIn("GetValueAsString(propertyName)", method)
        self.assertIn("DrawingDrawNo(de)", source)
        self.assertIn("DrawingDrawNo(drawing)", source)


class ExistingDocumentStateTests(unittest.TestCase):
    def test_document_tab_states_distinguish_upgrade_and_addition(self):
        uploader = CaxaUploader(None)
        uploader.part_drawings = lambda part_id, **kwargs: [
            {
                "object_id": 401,
                "class_id": 1002,
                "class_name": "Drawing",
                "draw_no": "01.10.0004",
                "name": "01.10.0004 已有图纸甲.pdf",
                "iterator_no": "b.2",
            },
            {
                "object_id": 501,
                "class_id": 1003,
                "class_name": "CappDocument",
                "draw_no": "Z03.TEST.001",
                "name": "Z03.TEST.001.pdf",
                "iterator_no": "a.3",
            },
        ]
        states = upload_core.collect_existing_document_states(
            uploader,
            [
                {
                    "code": "01.10.0004",
                    "name": "已有图纸甲",
                    "kind": "component",
                },
                {
                    "code": "01.10.0005",
                    "name": "新增图纸乙",
                    "kind": "component",
                },
                {
                    "code": "Z03.TEST.001",
                    "name": "",
                    "kind": "process_doc",
                    "machine": "03.TEST.001",
                },
            ],
            {
                "01.10.0004": {"object_id": 61},
                "01.10.0005": {"object_id": 62},
            },
            [{"code": "03.TEST.001", "part_exists": True, "part_id": 51}],
            [],
        )
        self.assertEqual(states["01.10.0004"]["matching_document_id"], 401)
        self.assertEqual(states["01.10.0004"]["matching_iterator_no"], "b.2")
        self.assertTrue(states["01.10.0005"]["host_has_documents"])
        self.assertEqual(states["01.10.0005"]["matching_document_id"], 0)
        self.assertEqual(states["Z03.TEST.001"]["matching_document_id"], 501)
        self.assertTrue(states["Z03.TEST.001"]["host_has_capp_documents"])
        self.assertEqual(states["Z03.TEST.001"]["host_part_id"], 51)


class RuleBridge:
    def __init__(self, upload_result=None, children=None, fail_product_link=False):
        self.calls = []
        self.link_calls = []
        self.upload_result = upload_result or {
            "ok": True,
            "attached": True,
            "object_id": 50,
            "class_name": "Drawing",
            "class_id": 1002,
            "method": "attach",
        }
        self.children = children if children is not None else []
        self.fail_product_link = fail_product_link
        # Simulate the read-back after a successful link.
        self.record_links = True
        self.reference_override = None

    def call(self, cmd, timeout=240.0, idempotent=None):
        self.calls.append(cmd)
        name = cmd.get("cmd")
        if name == "upload":
            return dict(self.upload_result)
        if name == "part_info":
            return {"ok": True, "children": list(self.children), "link_endpoints": []}
        if name == "link_part":
            self.link_calls.append(dict(cmd))
            if cmd.get("product_link") and self.fail_product_link:
                raise CaxaError("product link denied")
            if self.record_links and not cmd.get("product_link"):
                reference = cmd.get("reference")
                if self.reference_override is not None:
                    reference = self.reference_override
                self.children.append(
                    {"sub_id": cmd.get("child_id"), "reference": reference}
                )
            return {"ok": True}
        if name == "part_drawings":
            return {"ok": True, "drawings": []}
        if name == "query_parts":
            return {"ok": True, "items": []}
        if name in ("find_product", "find_product_in_folder"):
            return {"ok": True, "found": []}
        if name == "list_products":
            return {"ok": True, "products": [], "complete": True, "errors": []}
        if name == "product_root_parts":
            return {
                "ok": True,
                "items": [
                    {
                        "product_id": int(product_id),
                        "root_parts": [],
                        "root_parts_error": None,
                    }
                    for product_id in cmd.get("product_ids") or []
                ],
            }
        if name == "product_folder_index":
            return {"ok": True, "items": [], "complete": True, "errors": []}
        if name == "find_product_folder":
            keyword = cmd.get("keyword")
            return {
                "ok": True,
                "found": [
                    {
                        "object_id": 401,
                        "identity": keyword,
                        "name": keyword.rsplit("/", 1)[-1],
                        "path": keyword,
                    }
                ],
            }
        if name == "ensure_product_folder":
            keyword = cmd.get("keyword")
            return {
                "ok": True,
                "object_id": 401,
                "identity": keyword,
                "name": keyword.rsplit("/", 1)[-1],
                "path": keyword,
                "existing": True,
                "created": False,
                "created_paths": [],
            }
        if name == "create_product":
            return {
                "ok": True,
                "object_id": 501,
                "identity": cmd.get("identity_no"),
                "name": cmd.get("name"),
                "product_folder": cmd.get("product_folder"),
                "product_folder_id": 401,
            }
        if name == "link_product_to_folder":
            return {
                "ok": True,
                "product_id": cmd.get("product_id"),
                "product_folder": cmd.get("product_folder"),
                "product_folder_id": 401,
                "already_linked": False,
            }
        return {"ok": True}


class RuleUploader(CaxaUploader):
    def __init__(self, bridge, parts=None, log=lambda *a: None,
                 staging_root=None, **kwargs):
        if staging_root is None:
            staging_root = os.path.join(
                _support.BASE_TMP, "staging_" + uuid.uuid4().hex[:8]
            )
        kwargs["staging_dir"] = staging.TaskStaging(root=staging_root, log=log)
        super().__init__(bridge, log=log, **kwargs)
        self.parts = parts or {}
        self.created = []
        self.created_products = []
        self.links = []

    def find_part(self, code):
        value = self.parts.get(str(code).upper())
        if value is None:
            return None
        return {"object_id": value, "identity": str(code)}

    def find_product(self, identity):
        return {"object_id": 1, "identity": str(identity), "name": "product"}

    def create_part(self, identity, name=""):
        self.created.append(str(identity).upper())
        part = {"object_id": 70, "identity": identity}
        self._part_cache[str(identity).upper()] = dict(part)
        return part

    def create_product(self, identity, name, folder_name=""):
        self.created_products.append((str(identity).upper(), name))
        return {
            "object_id": 1,
            "identity": str(identity),
            "name": name,
            "created_new_product": True,
        }

    def link_part(self, parent, child, reference, product_link=False):
        self.links.append((parent, child, reference, product_link))
        return self.bridge.call(
            {
                "cmd": "link_part",
                "parent_id": parent,
                "child_id": child,
                "reference": reference,
                "product_link": product_link,
            }
        )


def component(code="01.01", name="零件", machine="", **extra):
    item = {"code": code, "name": name, "kind": "component", "machine": machine}
    item.update(extra)
    return item


class OwnBorrowTests(unittest.TestCase):
    def setUp(self):
        self.td = _support.temp_dir()
        self.dir = self.td.__enter__()

    def tearDown(self):
        self.td.__exit__(None, None, None)

    def make_file(self, name="01.01 零件.pdf", content=b"PDF"):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def test_borrow_missing_child_never_creates_a_part(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        item = component(file_path=self.make_file("01.01 零件.pdf"))
        with self.assertRaises(CaxaError) as caught:
            uploader.upload_item(
                item, {"01.01"}, None, explicit_parent="01.02",
                relation_type="borrow",
            )
        self.assertIn("借用", str(caught.exception))
        self.assertEqual(uploader.created, [])
        self.assertEqual(bridge.link_calls, [])

    def test_new_own_child_keeps_selected_parent(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        uploader.upload_item(
            item, {"01.02-01"}, None, explicit_parent="01.02", relation_type="own"
        )
        self.assertEqual(uploader.created, ["01.02-01"])
        self.assertEqual(uploader.links, [(12, 70, False, False)])
        material_calls = [
            call for call in bridge.calls
            if call.get("cmd") == "ensure_part_material_code"
        ]
        self.assertEqual(
            [
                (call.get("part_id"), call.get("identity"))
                for call in material_calls
            ],
            [(70, "01.02-01")],
        )
        self.assertEqual(bridge.link_calls[0]["reference"], False)

    def test_same_01_series_cross_code_owner_is_allowed(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={"01.22.01.V202.Z3": 12},
        )
        item = component(
            code="01.22.01.V202.1001",
            file_path=self.make_file("01.22.01.V202.1001 电机底座.pdf"),
        )
        uploader.upload_item(
            item,
            {"01.22.01.V202.1001"},
            None,
            explicit_parent="01.22.01.V202.Z3",
            relation_type="own",
        )
        self.assertEqual(
            uploader.created,
            ["01.22.01.V202.1001"],
        )
        self.assertEqual(uploader.links, [(12, 70, False, False)])

    def test_unmatched_code_part_is_created_under_general_product(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        item = component(
            code="04.06",
            file_path=self.make_file("04.06 分离器组件.pdf"),
        )
        uploader.upload_item(item, {"04.06"}, None, relation_type="own")
        self.assertEqual(uploader.created, ["04.06"])
        self.assertEqual(uploader.links, [(1, 70, False, True)])

    def test_04_part_uses_nearest_existing_code_prefix_as_owner(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"04.06": 8496})
        item = component(
            code="04.06.OV855-01",
            file_path=self.make_file("04.06.OV855-01 组件.pdf"),
        )
        uploader.upload_item(
            item, {"04.06.OV855-01"}, None, relation_type=""
        )
        self.assertEqual(uploader.created, ["04.06.OV855-01"])
        self.assertEqual(uploader.links, [(8496, 70, False, False)])

    def test_explicit_missing_parent_is_not_replaced(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.01": 11})
        item = component(code="01.01-02", file_path=self.make_file("01.01-02 零件.pdf"))
        with self.assertRaises(CaxaError) as caught:
            uploader.upload_item(item, {"01.01-02"}, None, explicit_parent="01.09")
        self.assertIn("01.09", str(caught.exception))
        self.assertEqual(uploader.links, [])

    def test_without_explicit_parent_prefix_candidate_is_used(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.01": 11})
        item = component(code="01.01-02", file_path=self.make_file("01.01-02 零件.pdf"))
        uploader.upload_item(item, {"01.01-02"}, None)
        self.assertEqual(uploader.links[0][:3], (11, 70, False))

    def test_link_relation_missing_child_is_reported_not_created(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        row = uploader.link_relation("01.02", "01.99", "borrow")
        self.assertEqual(row["status"], "缺子")
        self.assertEqual(bridge.link_calls, [])
        self.assertEqual(uploader.created, [])

    def test_link_relation_missing_parent_is_reported(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        row = uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(row["status"], "缺父")

    def test_link_relation_verifies_reference_flag(self):
        bridge = RuleBridge(children=[])
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        row = uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(row["status"], "已借用")
        self.assertEqual(bridge.link_calls[0]["reference"], True)

    def test_link_relation_reports_unconfirmed_link(self):
        # Write succeeds but the read-back cannot see the link.
        bridge = RuleBridge(children=[])
        bridge.record_links = False
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        row = uploader.link_relation("01.02", "01.03", "own")
        self.assertEqual(row["status"], "待核实")
        self.assertIn("回读", row["note"])

    def test_link_relation_reports_reference_mismatch(self):
        bridge = RuleBridge(children=[])
        bridge.reference_override = True
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        row = uploader.link_relation("01.02", "01.03", "own")
        self.assertEqual(row["status"], "待核实")
        self.assertIn("回读为借用，计划为归属", row["note"])

    def test_link_relation_existing_wrong_type_is_conflict(self):
        bridge = RuleBridge(children=[{"sub_id": 13, "reference": False}])
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        row = uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(row["status"], "冲突")
        self.assertEqual(bridge.link_calls, [])

    def test_link_relation_unknown_existing_type_is_pending(self):
        bridge = RuleBridge(children=[{"sub_id": 13, "reference": None}])
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        row = uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(row["status"], "待核实")
        self.assertEqual(bridge.link_calls, [])

    def test_link_relation_uses_narrow_relation_query_when_available(self):
        class NarrowRelationBridge(RuleBridge):
            def __init__(self):
                super().__init__()
                self.relation_exists = False
                self.relation_reference = False
                self.relation_queries = 0

            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                if name == "find_part_relation":
                    self.calls.append(cmd)
                    self.relation_queries += 1
                    return {
                        "ok": True,
                        "contract": "part_relation_v1",
                        "complete": True,
                        "exists": self.relation_exists,
                        "reference": (
                            self.relation_reference
                            if self.relation_exists
                            else None
                        ),
                        "link_id": 98 if self.relation_exists else 0,
                        "link_class_id": 1037,
                    }
                if name == "part_info":
                    self.fail("narrow relation path must not call part_info")
                if name == "link_part":
                    self.calls.append(cmd)
                    self.relation_exists = True
                    self.relation_reference = bool(cmd.get("reference"))
                    return {
                        "ok": True,
                        "link_id": 98,
                        "link_class_id": 1037,
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = NarrowRelationBridge()
        uploader = RuleUploader(
            bridge, parts={"01.02": 12, "01.03": 13}
        )
        row = uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(row["status"], "已借用")
        self.assertEqual(bridge.relation_queries, 2)
        self.assertFalse(
            any(call.get("cmd") == "part_info" for call in bridge.calls)
        )

    def test_part_info_error_blocks_relation_write(self):
        class ErrorBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_info":
                    self.calls.append(cmd)
                    return {"ok": True, "children": [], "children_error": "SDK error"}
                return super().call(cmd, timeout, idempotent)

        bridge = ErrorBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.03": 13})
        with self.assertRaises(CaxaError):
            uploader.link_relation("01.02", "01.03", "borrow")
        self.assertEqual(bridge.link_calls, [])

    def test_newly_created_machine_part_is_reused_without_product_requery(self):
        bridge = RuleBridge()
        uploader = CaxaUploader(
            bridge,
            staging_dir=staging.TaskStaging(
                root=os.path.join(_support.BASE_TMP, "product_" + uuid.uuid4().hex[:8])
            ),
        )
        uploader.machine_part = lambda product_id, identity: {"object_id": 700}
        first = uploader.ensure_machine(
            "03.HW.015350-46P01",
            part_name="空气压缩机",
            product_name="HW1.5-35(直连/水冷)",
        )
        second = uploader.ensure_machine(
            "03.HW.015350-46P01",
            part_name="",
            create_part=False,
        )
        self.assertEqual(second[0], {})
        self.assertEqual(first[1]["object_id"], second[1]["object_id"])
        self.assertEqual(
            sum(1 for call in bridge.calls if call.get("cmd") == "query_objects"),
            1,
        )
        self.assertEqual(
            sum(1 for call in bridge.calls if call.get("cmd") == "create_product"),
            1,
        )
        create_call = next(
            call for call in bridge.calls if call.get("cmd") == "create_product"
        )
        self.assertEqual(create_call["product_folder"], "HW系列")

    def test_ensure_machine_new_product_does_not_build_full_product_index(self):
        class NoFullIndexBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "list_products":
                    self.fail(
                        "ensure_machine must not build the full Product index"
                    )
                return super().call(cmd, timeout, idempotent)

        bridge = NoFullIndexBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.find_product = lambda identity: None
        uploader.machine_part = lambda product_id, identity: {
            "object_id": 700
        }
        product, part = uploader.ensure_machine(
            "03.HW.015350-46P01",
            part_name="空气压缩机",
            product_name="HW1.5-35(直连/水冷)",
            product_folder="HW系列",
        )
        self.assertEqual(product["object_id"], 1)
        self.assertEqual(part["object_id"], 700)
        self.assertFalse(
            any(call.get("cmd") == "list_products" for call in bridge.calls)
        )

    def test_resolve_planned_parent_anchor_prefers_verified_part_id(self):
        class Cache:
            def find_parts_by_identity(self, identity):
                return (
                    [{"object_id": 14369, "identity": "04.13"}]
                    if identity == "04.13"
                    else []
                )

        class AnchorUploader:
            def verify_cached_part(self, part_id, identity):
                return {
                    "object_id": int(part_id),
                    "identity": str(identity),
                    "name": "传动部件",
                }

            def find_part(self, identity):
                raise AssertionError(
                    "cached planned anchor must not trigger an EAP search"
                )

        item = {
            "code": "04.13.V132-01",
            "kind": "component",
        }
        anchors = upload_core.resolve_planned_parent_anchors(
            AnchorUploader(),
            Cache(),
            [item],
            [],
            set(),
        )
        self.assertEqual(
            anchors,
            [
                {
                    "code": "04.13.V132-01",
                    "parent_code": "04.13",
                    "parent_part_id": 14369,
                    "parent_name": "传动部件",
                    "source": "design_cache",
                }
            ],
        )
        self.assertEqual(item["planned_parent_code"], "04.13")
        self.assertEqual(item["planned_parent_part_id"], 14369)

    def test_upload_item_uses_verified_explicit_parent_id(self):
        uploader = CaxaUploader(RuleBridge())
        verified = {
            "object_id": 14369,
            "identity": "04.13",
            "name": "传动部件",
        }
        uploader.verify_cached_part = lambda part_id, identity: (
            verified if int(part_id) == 14369 and identity == "04.13" else None
        )
        uploader.find_part = lambda identity: (
            (_ for _ in ()).throw(
                AssertionError("verified parent must not be searched again")
            )
        )
        parent_id, parent_in_batch, parent_identity = (
            uploader.resolve_parent_part(
                "04.13.V132-01",
                {"04.13.V132-01"},
                explicit_parent="04.13",
                explicit_parent_id=14369,
            )
        )
        self.assertEqual(
            (parent_id, parent_in_batch, parent_identity),
            (14369, False, "04.13"),
        )

    def test_upload_bundle_passes_prechecked_parent_anchor(self):
        class RecordingUploader(_support.FakeUploader):
            def upload_item(
                self,
                item,
                batch_codes,
                on_machine_missing=None,
                explicit_parent="",
                relation_type="",
                explicit_parent_id=0,
                staged=None,
                series_product_name="",
                series_product_folder="",
            ):
                self.parent_anchor = (
                    explicit_parent,
                    int(explicit_parent_id or 0),
                    str(item.get("planned_parent_code") or ""),
                )
                return super().upload_item(
                    item,
                    batch_codes,
                    on_machine_missing=on_machine_missing,
                    explicit_parent=explicit_parent,
                    relation_type=relation_type,
                    staged=staged,
                    series_product_name=series_product_name,
                    series_product_folder=series_product_folder,
                )

        with _support.temp_dir("prechecked_parent_upload_") as root:
            item = _support.make_item(
                root, "04.13.V132-01", "传动部件"
            )
            item.update(
                {
                    "planned_parent_code": "04.13",
                    "planned_parent_part_id": 14369,
                    "planned_parent_name": "传动部件",
                    "planned_parent_source": "design_cache",
                    "prechecked": True,
                }
            )
            result, _bridge = _support.run_upload(
                _support.make_manifest([item]),
                os.path.join(root, "journal.sqlite3"),
                uploader_cls=RecordingUploader,
            )
        self.assertTrue(result["ok"], result)
        instance = RecordingUploader.instances[-1]
        self.assertEqual(
            instance.parent_anchor,
            ("04.13", 14369, "04.13"),
        )

    def test_product_is_found_by_exact_identity_before_tree_scan(self):
        class HiddenProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "find_product":
                    self.calls.append(cmd)
                    return {"ok": True, "found": []}
                if cmd.get("cmd") == "query_objects":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 2033,
                                "IdentityNo": cmd.get("where_value"),
                                "name": "HW1.5-35(直连/水冷)",
                            }
                        ],
                    }
                if cmd.get("cmd") == "dump_product_by_id":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "product": {
                            "object_id": 2033,
                            "identity": "03.HW.015350-46P01",
                            "name": "HW1.5-35(直连/水冷)",
                        },
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = HiddenProductBridge()
        uploader = CaxaUploader(
            bridge,
            staging_dir=staging.TaskStaging(
                root=os.path.join(_support.BASE_TMP, "hidden_" + uuid.uuid4().hex[:8])
            ),
        )
        product = uploader.find_product("03.HW.015350-46P01")
        self.assertEqual(product["object_id"], 2033)
        self.assertTrue(product["found_by_identity"])
        self.assertFalse(
            any(call.get("cmd") == "find_product" for call in bridge.calls)
        )

    def test_verify_cached_part_uses_part_basic_by_id(self):
        class BasicPartBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                if name == "part_basic_by_id":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "part": {
                            "object_id": 42,
                            "identity": "01.42",
                            "name": "标准件",
                        },
                    }
                if name == "part_info":
                    self.fail("verify_cached_part must not enumerate part_info")
                return super().call(cmd, timeout, idempotent)

        bridge = BasicPartBridge()
        uploader = CaxaUploader(bridge)
        part = uploader.verify_cached_part(42, "01.42")
        self.assertEqual(part["object_id"], 42)
        self.assertEqual(part["identity"], "01.42")
        self.assertEqual(part["name"], "标准件")
        self.assertFalse(
            any(call.get("cmd") == "part_info" for call in bridge.calls)
        )

    def test_exact_query_miss_uses_folder_scoped_product_search(self):
        class NestedProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "query_objects":
                    self.calls.append(cmd)
                    return {"ok": True, "items": []}
                if cmd.get("cmd") == "find_product_in_folder":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "found": [
                            {
                                "object_id": 90350,
                                "identity": "03.HT.HGB01-06350G",
                                "name": "氩气压缩机",
                            }
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = NestedProductBridge()
        uploader = CaxaUploader(
            bridge,
            staging_dir=staging.TaskStaging(
                root=os.path.join(_support.BASE_TMP, "nested_" + uuid.uuid4().hex[:8])
            ),
        )
        product = uploader.find_product_for_machine(
            "03.HT.HGB01-06350G",
            product_folder="HT合同特殊/HGB系列",
        )
        self.assertEqual(product["object_id"], 90350)
        self.assertTrue(product["found_in_folder"])
        self.assertIn(
            {
                "cmd": "find_product_in_folder",
                "identity": "03.HT.HGB01-06350G",
                "folder_path": "HT合同特殊/HGB系列",
            },
            bridge.calls,
        )
        self.assertFalse(any(call.get("cmd") == "find_product" for call in bridge.calls))

    def test_nested_product_incomplete_read_cannot_trigger_creation(self):
        class NestedProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd["cmd"] == "find_product_in_folder":
                    self.calls.append(cmd)
                    return {"ok": True}  # invalid reply, not an empty result
                return super().call(cmd, timeout, idempotent)

        bridge = NestedProductBridge()
        uploader = CaxaUploader(bridge)
        with self.assertRaises(CaxaError) as error:
            uploader.ensure_machine(
                "03.HT.HGB01-06350G", product_name="有效产品名",
                product_folder="HT合同特殊/HGB系列",
            )
        self.assertEqual(error.exception.stage, "product_folder_read")
        self.assertFalse(any(call["cmd"] == "create_product" for call in bridge.calls))

    def test_missing_product_folder_blocks_product_creation(self):
        class MissingFolderBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "find_product_folder":
                    self.calls.append(cmd)
                    return {"ok": True, "found": []}
                return super().call(cmd, timeout, idempotent)

        bridge = MissingFolderBridge()
        uploader = CaxaUploader(
            bridge,
            staging_dir=staging.TaskStaging(
                root=os.path.join(_support.BASE_TMP, "folder_" + uuid.uuid4().hex[:8])
            ),
        )
        uploader.machine_part = lambda product_id, identity: {"object_id": 700}
        with self.assertRaises(CaxaError) as caught:
            uploader.ensure_machine(
                "03.HT.HGB.001",
                part_name="HGB压缩机",
                product_name="HT 1.5-35",
            )
        self.assertIn("不允许创建系列目录", str(caught.exception))
        self.assertFalse(
            any(call.get("cmd") == "create_product" for call in bridge.calls)
        )
        self.assertFalse(
            any(call.get("cmd") == "ensure_product_folder" for call in bridge.calls)
        )

    def test_existing_product_is_never_relinked_from_inferred_folder(self):
        class ExistingProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "query_objects":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 501,
                                "IdentityNo": cmd.get("where_value"),
                                "name": "HW1.5-35",
                            }
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = ExistingProductBridge()
        uploader = CaxaUploader(
            bridge,
            staging_dir=staging.TaskStaging(
                root=os.path.join(_support.BASE_TMP, "existing_" + uuid.uuid4().hex[:8])
            ),
        )
        uploader.machine_part = lambda product_id, identity: {"object_id": 700}
        product, part = uploader.ensure_machine(
            "03.HW.015350-46P01",
            part_name="空气压缩机",
            product_name="HW1.5-35",
        )
        self.assertEqual(product["object_id"], 501)
        self.assertEqual(part["object_id"], 700)
        uploader.ensure_machine(
            "03.HW.015350-46P01",
            part_name="空气压缩机",
            product_name="HW1.5-35",
        )
        link_calls = [
            call for call in bridge.calls
            if call.get("cmd") == "link_product_to_folder"
        ]
        self.assertEqual(link_calls, [])

    def test_product_index_reuses_nested_products_with_actual_folders_once(self):
        class NestedIndexBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "query_parts":
                    self.calls.append(cmd)
                    keyword = str(cmd.get("keyword") or "").upper()
                    parts = {
                        "03.HT.HGB05-05025B": 44135,
                        "03.HX21.E20H-03L": 44510,
                    }
                    object_id = parts.get(keyword)
                    return {
                        "ok": True,
                        "items": (
                            [
                                {
                                    "object_id": object_id,
                                    "identity": keyword,
                                    "name": "整机",
                                }
                            ]
                            if object_id is not None
                            else []
                        ),
                    }
                if cmd.get("cmd") == "query_objects":
                    self.calls.append(cmd)
                    return {"ok": True, "items": []}
                if cmd.get("cmd") == "list_products":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "complete": True,
                        "errors": [],
                        "products": [
                            {
                                "object_id": 8101,
                                "class_id": 1012,
                                "identity": "03.HT.HGB05-05025",
                                "name": "HGB5-5/25",
                                "folder_path": "HT合同特殊/HGB系列",
                                "folder_paths": ["HT合同特殊/HGB系列"],
                                "root_parts": [
                                    {
                                        "object_id": 44135,
                                        "identity": "03.HT.HGB05-05025B",
                                        "name": "氮气增压机",
                                        "reference": False,
                                    }
                                ],
                            },
                            {
                                "object_id": 8102,
                                "class_id": 1012,
                                "identity": "03.HX21.E20H-01",
                                "name": "HX345E(标准型)",
                                "folder_path": "HX系列",
                                "folder_paths": ["HX系列"],
                                "root_parts": [
                                    {
                                        "object_id": 44510,
                                        "identity": "03.HX21.E20H-03L",
                                        "name": "呼吸空气压缩机",
                                        "reference": False,
                                    }
                                ],
                            },
                            {
                                "object_id": 8999,
                                "class_id": 1012,
                                "identity": "03.ZZ.OTHER-01",
                                "name": "无关产品",
                                "folder_path": "ZZ系列",
                                "folder_paths": ["ZZ系列"],
                            },
                        ],
                    }
                if cmd.get("cmd") == "product_root_parts":
                    self.calls.append(cmd)
                    parts = {
                        8101: [
                            {
                                "object_id": 44135,
                                "identity": "03.HT.HGB05-05025B",
                                "name": "氮气增压机",
                                "reference": False,
                            }
                        ],
                        8102: [
                            {
                                "object_id": 44510,
                                "identity": "03.HX21.E20H-03L",
                                "name": "呼吸空气压缩机",
                                "reference": False,
                            }
                        ],
                    }
                    return {
                        "ok": True,
                        "items": [
                            {
                                "product_id": int(product_id),
                                "root_parts": parts.get(
                                    int(product_id), []
                                ),
                                "root_parts_error": None,
                            }
                            for product_id in cmd.get("product_ids") or []
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = NestedIndexBridge()
        uploader = CaxaUploader(bridge)
        hgb = uploader.find_product_for_machine(
            "03.HT.HGB05-05025B",
            product_folder="HT合同特殊/HGB系列",
        )
        hx = uploader.find_product_for_machine(
            "03.HX21.E20H-03L",
            product_folder="HX21系列",
        )
        self.assertEqual(hgb["object_id"], 8101)
        self.assertEqual(hgb["found_machine_part"]["object_id"], 44135)
        self.assertEqual(hgb["folder_path"], "HT合同特殊/HGB系列")
        self.assertTrue(hgb["found_by_root_part"])
        self.assertEqual(
            hgb["matched_product_part"]["object_id"], 44135
        )
        self.assertEqual(hx["object_id"], 8102)
        self.assertEqual(hx["found_machine_part"]["object_id"], 44510)
        self.assertEqual(hx["folder_path"], "HX系列")
        self.assertTrue(hx["found_by_root_part"])
        self.assertEqual(
            hx["matched_product_part"]["object_id"], 44510
        )
        self.assertEqual(
            sum(1 for call in bridge.calls if call.get("cmd") == "list_products"),
            1,
        )
        list_call = next(
            call for call in bridge.calls
            if call.get("cmd") == "list_products"
        )
        self.assertFalse(list_call["include_root_parts"])
        requested_root_part_ids = {
            int(product_id)
            for call in bridge.calls
            if call.get("cmd") == "product_root_parts"
            for product_id in call.get("product_ids") or []
        }
        self.assertEqual(requested_root_part_ids, {8101, 8102})
        self.assertFalse(
            any(call.get("cmd") == "find_product_in_folder" for call in bridge.calls)
        )
        self.assertEqual(bridge.calls[0]["cmd"], "query_parts")

    def test_advanced_part_query_returns_product_and_folder_without_index(self):
        class AdvancedProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                self.calls.append(cmd)
                if name == "query_parts":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 44510,
                                "identity": "03.HX21.E20H-03L",
                                "name": "呼吸空气压缩机",
                            }
                        ],
                    }
                if name == "find_product_by_part":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 1377,
                                "class_id": 1012,
                                "class_name": "Product",
                                "IdentityNo": "03.HX21.E20H-01",
                                "name": "HX345E(标准型)",
                            }
                        ],
                    }
                if name == "product_folder_paths":
                    return {
                        "ok": True,
                        "product_id": 1377,
                        "paths": ["HX系列"],
                        "complete": True,
                        "errors": [],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = AdvancedProductBridge()
        uploader = CaxaUploader(bridge)
        product = uploader.find_product_for_machine(
            "03.HX21.E20H-03L",
            product_folder="HX21系列",
        )
        self.assertEqual(product["object_id"], 1377)
        self.assertEqual(product["identity"], "03.HX21.E20H-01")
        self.assertEqual(product["folder_path"], "HX系列")
        self.assertTrue(product["found_by_part_query"])
        self.assertFalse(
            any(call.get("cmd") == "list_products" for call in bridge.calls)
        )
        self.assertEqual(
            [call["cmd"] for call in bridge.calls[:3]],
            ["query_parts", "find_product_by_part", "product_folder_paths"],
        )

    def test_missing_part_reuses_typed_product_name_without_full_index(self):
        class NamedProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                self.calls.append(cmd)
                if name == "query_parts":
                    return {"ok": True, "items": []}
                if name == "query_objects":
                    return {"ok": True, "items": []}
                if name == "query_product":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 1435,
                                "identity": "03.HT.HG8-100AD",
                                "name": "SE230900 HG8-100AD",
                            }
                        ],
                    }
                if name == "product_folder_paths":
                    return {
                        "ok": True,
                        "product_id": 1435,
                        "paths": ["HT合同特殊"],
                        "complete": True,
                        "errors": [],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = NamedProductBridge()
        uploader = CaxaUploader(bridge)
        product = uploader.find_product_for_machine(
            "03.HT.HG8-100AD",
            product_name="SE230900 HG8-100AD",
            product_folder="HT合同特殊",
        )
        self.assertEqual(product["object_id"], 1435)
        self.assertEqual(product["folder_path"], "HT合同特殊")
        self.assertTrue(product["found_by_name_query"])
        self.assertFalse(
            any(call.get("cmd") == "list_products" for call in bridge.calls)
        )

    def test_missing_part_and_product_name_miss_never_scans_full_index(self):
        class NewProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                self.calls.append(cmd)
                if name == "query_parts":
                    return {"ok": True, "items": []}
                if name == "query_objects":
                    return {"ok": True, "items": []}
                if name == "query_product":
                    return {"ok": True, "items": []}
                if name == "find_product_in_folder":
                    return {"ok": True, "found": []}
                if name == "list_products":
                    self.fail(
                        "a product to be created must not trigger the full index"
                    )
                return super().call(cmd, timeout, idempotent)

        bridge = NewProductBridge()
        uploader = CaxaUploader(bridge)
        product = uploader.find_product_for_machine(
            "03.HT.HSG10-37",
            product_name="HSG10-37",
            product_folder="HT合同特殊",
            allow_full_index=False,
        )
        self.assertIsNone(product)
        self.assertFalse(
            any(call.get("cmd") == "list_products" for call in bridge.calls)
        )
        self.assertNotIn(
            "find_product_in_folder",
            [call.get("cmd") for call in bridge.calls],
        )

    def test_existing_machine_part_skips_product_resolution(self):
        class ExistingPartBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                self.calls.append(cmd)
                if name == "query_parts":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 44510,
                                "identity": "03.HX21.E20H-03L",
                                "name": "呼吸空气压缩机",
                            }
                        ],
                    }
                if name in (
                    "query_objects",
                    "find_product_by_part",
                    "query_product",
                    "list_products",
                    "find_product_in_folder",
                ):
                    self.fail("existing Part must not resolve Product")
                return super().call(cmd, timeout, idempotent)

        bridge = ExistingPartBridge()
        uploader = CaxaUploader(bridge)
        product, part = uploader.ensure_machine(
            "03.HX21.E20H-03L",
            product_folder="HX21系列",
        )
        self.assertEqual(product, {})
        self.assertEqual(part["object_id"], 44510)
        self.assertFalse(part["created_new_part"])

    def test_series_folder_index_is_cached_and_matches_letter_aliases(self):
        class SeriesFolderBridge(RuleBridge):
            def __init__(self):
                super().__init__()
                self.index_calls = 0

            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "product_folder_index":
                    self.index_calls += 1
                    return {
                        "ok": True,
                        "complete": True,
                        "errors": [],
                        "items": [
                            {
                                "path": "LSYZ两室一站",
                                "path_parts": ["LSYZ两室一站"],
                            },
                            {
                                "path": "GPZ钢瓶组",
                                "path_parts": ["GPZ钢瓶组"],
                            },
                            {
                                "path": "QT其他成品",
                                "path_parts": ["QT其他成品"],
                            },
                            {
                                "name": "NS",
                                "path": "NS",
                                "path_parts": ["NS"],
                            },
                            {
                                "name": "NS防爆箱",
                                "path": "NS防爆箱",
                                "path_parts": ["NS防爆箱"],
                            },
                            {
                                "path": "SFC防爆箱",
                                "path_parts": ["SFC防爆箱"],
                            },
                            {
                                "path": "SFD防爆箱",
                                "path_parts": ["SFD防爆箱"],
                            },
                            {
                                "path": "OW系列",
                                "path_parts": ["OW系列"],
                            },
                            {
                                "path": "HT合同特殊",
                                "path_parts": ["HT合同特殊"],
                            },
                            {
                                "path": "HT合同特殊/HGB系列",
                                "path_parts": [
                                    "HT合同特殊", "HGB系列",
                                ],
                            },
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = SeriesFolderBridge()
        uploader = CaxaUploader(bridge)
        expected = {
            "03.LSYZ.001": "LSYZ两室一站",
            "03.GPZ.L34040-T01": "GPZ钢瓶组",
            "03.QT.001": "QT其他成品",
            "03.NS.13.ETB20-01": "NS",
            "03.SFC.001": "SFC防爆箱",
            "03.SFD.001": "SFD防爆箱",
            "03.OM.001": "OW系列",
            "03.OV.001": "OW系列",
            "03.OW.001": "OW系列",
            "03.HT.HGB01-06350G": "HT合同特殊/HGB系列",
        }
        for machine, folder in expected.items():
            resolved = uploader.resolve_series_product_folder(machine)
            self.assertEqual(resolved["path"], folder)
            self.assertEqual(resolved["source"], "caxa_index")
        self.assertEqual(
            uploader.resolve_series_product_folder(
                "03.CFS.2NG-01", "NS防爆箱"
            )["source"],
            "manual",
        )
        self.assertEqual(
            uploader.resolve_series_product_folder("03.W6.001")["path"],
            "",
        )
        self.assertEqual(bridge.index_calls, 1)

    def test_partial_product_index_cannot_report_an_authoritative_miss(self):
        class PartialIndexBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "query_parts":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "object_id": 44510,
                                "identity": "03.HX21.E20H-03L",
                                "name": "呼吸空气压缩机",
                            }
                        ],
                    }
                if cmd.get("cmd") == "query_objects":
                    return {"ok": True, "items": []}
                if cmd.get("cmd") == "list_products":
                    return {
                        "ok": True,
                        "complete": False,
                        "errors": [
                            {
                                "folder_path": "HX系列",
                                "area": "products",
                                "detail": "权限不足",
                            }
                        ],
                        "products": [],
                    }
                return super().call(cmd, timeout, idempotent)

        uploader = CaxaUploader(PartialIndexBridge())
        with self.assertRaises(CaxaError) as caught:
            uploader.find_product_for_machine(
                "03.HX21.E20H-03L",
                product_folder="HX21系列",
            )
        self.assertEqual(caught.exception.stage, "product_index_read")

    def test_root_part_full_fallback_finds_product_with_unrelated_identity(self):
        class UnrelatedIdentityBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "query_objects":
                    return {"ok": True, "items": []}
                if cmd.get("cmd") == "list_products":
                    return {
                        "ok": True,
                        "products_complete": True,
                        "parts_complete": True,
                        "root_parts_included": False,
                        "errors": [],
                        "products": [
                            {
                                "object_id": 9100,
                                "identity": "UNRELATED-PRODUCT",
                                "name": "无关产品",
                                "folder_path": "特殊目录",
                            }
                        ],
                    }
                if cmd.get("cmd") == "product_root_parts":
                    return {
                        "ok": True,
                        "items": [
                            {
                                "product_id": 9100,
                                "root_parts": [
                                    {
                                        "object_id": 44510,
                                        "identity": "03.HX21.E20H-03L",
                                        "name": "呼吸空气压缩机",
                                        "reference": False,
                                    }
                                ],
                                "root_parts_error": None,
                            }
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        uploader = CaxaUploader(UnrelatedIdentityBridge())
        product = uploader.find_product_for_machine(
            "03.HX21.E20H-03L",
            product_folder="HX21系列",
        )
        self.assertEqual(product["object_id"], 9100)
        self.assertEqual(product["folder_path"], "特殊目录")
        self.assertTrue(product["found_by_root_part"])


class MachineAndClassTests(unittest.TestCase):
    def test_append_iteration_retries_after_delay_when_entity_is_stale(self):
        class StaleSessionBridge(RuleBridge):
            def __init__(self):
                super().__init__(
                    upload_result={
                        "ok": True,
                        "attached": True,
                        "object_id": 17,
                        "class_id": 1002,
                        "class_name": "Drawing",
                        "method": "attach",
                        "diag": {"append_iteration_requested": True},
                    }
                )
                self.read_count = 0

            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_drawings":
                    self.calls.append(cmd)
                    self.read_count += 1
                    fresh = self.read_count >= 3
                    iterator = "b.2" if fresh else "b.1"
                    count = 3 if fresh else 2
                    return {
                        "ok": True,
                        "drawings": [
                            {
                                "object_id": 17,
                                "name": "drawing.pdf",
                                "draw_no": "01.01",
                                "iterator_no": iterator,
                                "history_count": count,
                            }
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        uploader = RuleUploader(StaleSessionBridge(), parts={})
        item = self.make_file("drawing.pdf")
        with patch("caxa.uploader.time.sleep") as sleep:
            result = uploader.attach_file(
                20,
                item,
                DRAWING_2D,
                "drawing.pdf",
                draw_no="01.01",
                kind="component",
            )
        self.assertTrue(result["new_version"])
        self.assertEqual(result["iterator_no"], "b.2")
        sleep.assert_called_once_with(3.0)
        self.assertEqual(result["diag"]["readback_retry_delay_seconds"], 3.0)

    def test_collect_machine_targets_accepts_02_and_03_process_documents(self):
        items = [
            {
                "code": "J03.HW.025400-11T01",
                "kind": "process_doc",
                "machine": "03.HW.025400-11T01",
                "series_product_name": "",
                "machine_part_name": "天然气压缩机系统",
            },
            {
                "code": "M03.HW.025400-11T01",
                "kind": "process_doc",
                "machine": "03.HW.025400-11T01",
                "series_product_name": "HW2.5-40",
            },
            {
                "code": "Z03.HW.025400-11T01",
                "kind": "process_doc",
                "machine": "03.HW.025400-11T01",
            },
            {
                "code": "Z02.A36.02.ARF25C",
                "kind": "process_doc",
                "machine": "02.A36.02.ARF25C",
            },
        ]
        targets = upload_core.collect_machine_targets(items)
        self.assertEqual(
            [target["machine"] for target in targets],
            ["03.HW.025400-11T01", "02.A36.02.ARF25C"],
        )
        machine = targets[0]
        self.assertEqual(machine["family"], "03")
        self.assertFalse(machine["has_machine_drawing"])
        self.assertEqual(machine["series_product_name"], "HW2.5-40")
        self.assertEqual(machine["series_product_folder"], "HW系列")
        self.assertEqual(
            machine["machine_part_name"],
            "天然气压缩机系统",
        )
        self.assertEqual(
            machine["item_codes"],
            [
                "J03.HW.025400-11T01",
                "M03.HW.025400-11T01",
                "Z03.HW.025400-11T01",
            ],
        )
        self.assertTrue(all(
            item.get("series_product_name") == "HW2.5-40"
            for item in items[:3]
        ))
        self.assertTrue(all(
            item.get("machine_part_name_resolved") == "天然气压缩机系统"
            for item in items[:3]
        ))
        half = targets[1]
        self.assertEqual(half["family"], "02")
        self.assertEqual(half["series_product_name"], "")
        self.assertEqual(half["machine_part_name"], "")

    def test_machine_part_name_source_priority(self):
        process = {
            "code": "P03.HE.001",
            "kind": "process_doc",
            "machine": "03.HE.001",
            "display_name": "工艺文档标题",
        }
        drawing = {
            "code": "03.HE.001",
            "kind": "machine_drawing",
            "machine": "03.HE.001",
            "name": "整机图名称",
        }
        self.assertEqual(
            upload_core.collect_machine_targets(
                [process, drawing]
            )[0]["machine_part_name"],
            "整机图名称",
        )
        drawing["name"] = ""
        self.assertEqual(
            upload_core.collect_machine_targets(
                [process, drawing]
            )[0]["machine_part_name"],
            "",
        )
        drawing["name"] = "整机图名称"
        process["machine_part_name"] = "人工指定名称"
        self.assertEqual(
            upload_core.collect_machine_targets(
                [process, drawing]
            )[0]["machine_part_name"],
            "人工指定名称",
        )

    def test_precheck_machine_part_name_marks_missing_as_required(self):
        items = [
            {
                "code": "P03.HE.001",
                "kind": "process_doc",
                "machine": "03.HE.001",
                "machine_part_name": "",
            }
        ]
        inferred = upload_core._apply_machine_part_name_state(
            items,
            existing_name="CAXA 已有名称",
            requested_name="",
        )
        self.assertEqual(inferred["effective_machine_part_name"], "CAXA 已有名称")
        self.assertFalse(inferred["machine_part_name_required"])
        self.assertTrue(inferred["machine_part_name_locked"])
        self.assertEqual(
            drawing_bundle.machine_part_name_for_items(
                items, "03.HE.001"
            ),
            "CAXA 已有名称",
        )

        required = upload_core._apply_machine_part_name_state(
            items,
            existing_name="",
            requested_name="",
        )
        self.assertEqual(required["effective_machine_part_name"], "")
        self.assertTrue(required["machine_part_name_required"])
        self.assertFalse(required["machine_part_name_locked"])
        self.assertTrue(items[0]["machine_part_name_required"])

    def test_upload_bundle_blocks_required_machine_part_name(self):
        with _support.temp_dir("required_machine_name_") as root:
            path, digest, size = _support.write_pdf(
                root,
                "P03.HT.OF3-2-5.pdf",
                b"%PDF-required-name",
            )
            manifest = _support.make_manifest(
                [
                    {
                        "code": "P03.HT.OF3-2-5",
                        "name": "",
                        "kind": "process_doc",
                        "machine": "03.HT.OF3-2-5",
                        "file": os.path.basename(path),
                        "file_path": path,
                        "sha256": digest,
                        "size": size,
                        "machine_part_name": "",
                        "machine_part_name_required": True,
                        "series_product_name": "SE263445 OF3-2-5",
                        "series_product_folder": (
                            "HT合同特殊/天然气/煤层气压缩机"
                        ),
                        "upload_sel": True,
                    }
                ]
            )
            with self.assertRaises(CaxaError) as caught:
                upload_core.upload_bundle(
                    manifest,
                    _support.ACCOUNT,
                    log=lambda *args: None,
                    journal_path=os.path.join(root, "journal.sqlite3"),
                )
        self.assertEqual(
            caught.exception.stage,
            "machine_part_name_required",
        )
        self.assertIn("03.HT.OF3-2-5", str(caught.exception))

    def test_precheck_finds_03_product_and_part_from_process_document_only(self):
        class ProcessPrecheckUploader:
            def __init__(self, bridge, log=print, **kwargs):
                self.bridge = bridge

            def find_product(self, identity):
                return None

            def find_product_folder(self, name):
                return {"object_id": 401, "identity": name}

            def machine_part(self, product_id, identity):
                return None

            def find_part(self, identity):
                return None

            def close(self):
                return None

        manifest = {
            "items": [
                {
                    "code": "J03.HW.025400-11T01",
                    "kind": "process_doc",
                    "machine": "03.HW.025400-11T01",
                    "upload_sel": True,
                    "machine_part_name": "天然气压缩机系统",
                },
                {
                    "code": "M03.HW.025400-11T01",
                    "kind": "process_doc",
                    "machine": "03.HW.025400-11T01",
                    "upload_sel": True,
                },
                {
                    "code": "Z03.HW.025400-11T01",
                    "kind": "process_doc",
                    "machine": "03.HW.025400-11T01",
                    "upload_sel": True,
                    "series_product_name": "HW2.5-40",
                },
            ]
        }
        with _support.patch_core(fake_uploader_cls=ProcessPrecheckUploader):
            info = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path("precheck_com.sqlite3"),
            )
        self.assertEqual(len(info["machine_products"]), 1)
        row = info["machine_products"][0]
        self.assertEqual(row["code"], "03.HW.025400-11T01")
        self.assertFalse(row["product_exists"])
        self.assertFalse(row["part_exists"])
        self.assertFalse(row["requires_product_name"])
        self.assertFalse(row["has_machine_drawing"])
        self.assertEqual(row["requested_name"], "HW2.5-40")
        self.assertEqual(
            row["requested_machine_part_name"],
            "天然气压缩机系统",
        )
        self.assertTrue(row["part_name_will_create"])
        self.assertFalse(row["part_name_will_update"])
        self.assertFalse(row["machine_part_name_required"])
        self.assertEqual(
            row["effective_machine_part_name"],
            "天然气压缩机系统",
        )
        self.assertEqual(info["missing_product_parts"], [])
        self.assertEqual(
            row["item_codes"],
            [
                "J03.HW.025400-11T01",
                "M03.HW.025400-11T01",
                "Z03.HW.025400-11T01",
            ],
        )
        manifest["items"][0].pop("machine_part_name", None)
        with _support.patch_core(fake_uploader_cls=ProcessPrecheckUploader):
            required_info = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path(
                    "precheck_missing_machine_name.sqlite3"
                ),
            )
        required_row = required_info["machine_products"][0]
        self.assertTrue(required_row["machine_part_name_required"])
        self.assertEqual(required_row["effective_machine_part_name"], "")
        self.assertTrue(
            all(
                item.get("machine_part_name_required")
                for item in manifest["items"]
            )
        )

    def test_precheck_uses_actual_product_folders_without_full_index(self):
        class NestedFolderPrecheckUploader:
            products = {
                "03.HT.HGB05-05025B": {
                    "object_id": 8101,
                    "identity": "03.HT.HGB05-05025B",
                    "name": "HGB 5.0",
                    "folder_path": "HT合同特殊/HGB系列",
                    "folder_paths": ["HT合同特殊/HGB系列"],
                },
                "03.HX21.E20H-03L": {
                    "object_id": 8102,
                    "identity": "03.HX21.E20H-03L",
                    "name": "HX21 2.0",
                    "folder_path": "HX系列",
                    "folder_paths": ["HX系列"],
                },
            }
            load_calls = 0
            resolve_calls = 0

            def __init__(self, bridge, log=print, **kwargs):
                self.bridge = bridge

            def load_product_index(self):
                type(self).load_calls += 1
                return {"products": list(self.products.values()), "complete": True}

            def find_product_for_machine(
                self, machine, product_name="", product_folder=""
            ):
                return dict(self.products.get(str(machine).upper()) or {})

            def find_product_folder(self, name):
                return {"object_id": 401, "identity": name, "path": name}

            def resolve_series_product_folder(
                self, machine, requested_folder=""
            ):
                type(self).resolve_calls += 1
                product = self.products.get(str(machine).upper()) or {}
                return {
                    "path": product.get("folder_path") or requested_folder,
                    "source": "caxa_index",
                }

            def machine_part(self, product_id, identity):
                return {"object_id": 700 + int(product_id)}

            def find_part_candidates(self, identity):
                return []

            def find_part(self, identity):
                return None

            def close(self):
                return None

        NestedFolderPrecheckUploader.load_calls = 0
        NestedFolderPrecheckUploader.resolve_calls = 0
        manifest = {
            "items": [
                {
                    "code": "03.HT.HGB05-05025B",
                    "kind": "machine_drawing",
                    "machine": "03.HT.HGB05-05025B",
                    "series_product_folder": "HT合同特殊/HGB系列",
                    "series_product_name": "HGB 5.0",
                    "upload_sel": True,
                },
                {
                    "code": "03.HX21.E20H-03L",
                    "kind": "machine_drawing",
                    "machine": "03.HX21.E20H-03L",
                    "series_product_folder": "HX21系列",
                    "series_product_name": "HX21 2.0",
                    "upload_sel": True,
                },
            ]
        }
        with _support.patch_core(
            fake_uploader_cls=NestedFolderPrecheckUploader
        ):
            info = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path(
                    "product_index_precheck.sqlite3"
                ),
            )
        self.assertEqual(NestedFolderPrecheckUploader.load_calls, 0)
        self.assertEqual(NestedFolderPrecheckUploader.resolve_calls, 2)
        rows = {row["code"]: row for row in info["machine_products"]}
        self.assertEqual(rows["03.HT.HGB05-05025B"]["folder"], "HT合同特殊/HGB系列")
        self.assertEqual(rows["03.HX21.E20H-03L"]["folder"], "HX系列")
        self.assertEqual(
            rows["03.HX21.E20H-03L"]["requested_folder"],
            "HX系列",
        )
        self.assertEqual(rows["03.HX21.E20H-03L"]["product_name"], "HX21 2.0")
        self.assertEqual(manifest["items"][1]["series_product_folder"], "HX系列")
        self.assertEqual(manifest["items"][1]["series_product_name"], "HX21 2.0")

    def test_precheck_existing_machine_part_skips_product_lookup(self):
        class ExistingMachinePartUploader:
            def __init__(self, bridge, log=print, **kwargs):
                self.bridge = bridge

            def find_part_candidates(self, identity):
                return [
                    {
                        "object_id": 44510,
                        "identity": identity,
                        "name": "呼吸空气压缩机",
                    }
                ]

            def find_product_for_machine(self, *args, **kwargs):
                self.fail("existing machine Part must not resolve Product")

            def find_product_folder(self, name):
                self.fail("existing machine Part must not require a folder")

            def close(self):
                return None

        manifest = {
            "items": [
                {
                    "code": "03.HX21.E20H-03L",
                    "kind": "machine_drawing",
                    "machine": "03.HX21.E20H-03L",
                    "series_product_folder": "HX21系列",
                    "upload_sel": True,
                }
            ]
        }
        with _support.patch_core(
            fake_uploader_cls=ExistingMachinePartUploader
        ):
            info = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path(
                    "existing_machine_part.sqlite3"
                ),
            )
        row = info["machine_products"][0]
        self.assertTrue(row["exists"])
        self.assertFalse(row["product_exists"])
        self.assertTrue(row["part_exists"])
        self.assertFalse(row["requires_product_name"])
        self.assertEqual(row["folder"], "HX21系列")
        self.assertEqual(info["missing_product_folders"], [])
        self.assertEqual(info["missing_product_parts"], [])

    def test_precheck_02_leaf_is_creatable_only_when_group_exists(self):
        class HalfPrecheckUploader:
            def __init__(self, bridge, log=print, **kwargs):
                self.bridge = bridge
                self.parts = {"02.A36": 12}

            def find_product(self, identity):
                return {"object_id": 1, "identity": identity, "name": "半成品"}

            def find_part(self, identity):
                object_id = self.parts.get(str(identity).upper())
                if object_id is None:
                    return None
                return {"object_id": object_id, "identity": identity}

            def find_part_candidates(self, identity):
                part = self.find_part(identity)
                return [part] if part is not None else []

            def close(self):
                return None

        class HalfMissingGroupUploader(HalfPrecheckUploader):
            def __init__(self, bridge, log=print, **kwargs):
                super().__init__(bridge, log=log, **kwargs)
                self.parts = {}

        class HalfDuplicateLinksUploader(HalfPrecheckUploader):
            def __init__(self, bridge, log=print, **kwargs):
                super().__init__(bridge, log=log, **kwargs)
                self.parts = {
                    "02.A36.02": 11,
                    "02.A36.02.AR02": 13,
                }

            def part_info(self, part_id):
                return {
                    "part_id": part_id,
                    "parents": [
                        {"parent_id": 10, "reference": False},
                        {"parent_id": 11, "reference": False},
                    ],
                    "products": [],
                }

        class HalfBorrowProductLinksUploader(HalfPrecheckUploader):
            def __init__(self, bridge, log=print, **kwargs):
                super().__init__(bridge, log=log, **kwargs)
                self.parts = {
                    "02.A36.02": 11,
                    "02.A36.02.AR02": 13,
                }

            def part_info(self, part_id):
                return {
                    "part_id": part_id,
                    "parents": [
                        {"parent_id": 11, "reference": False},
                    ],
                    "products": [
                        {"product_id": 1, "reference": True},
                        {"product_id": 1, "reference": True},
                    ],
                }

        manifest = {
            "items": [
                {
                    "code": "Z02.A36.02.AR02",
                    "kind": "process_doc",
                    "machine": "02.A36.02.AR02",
                    "upload_sel": True,
                }
            ]
        }
        with _support.patch_core(fake_uploader_cls=HalfPrecheckUploader):
            info = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path("half_precheck.sqlite3"),
            )
        self.assertEqual(info["missing_process_parts"], [])
        self.assertEqual(
            [row["code"] for row in info["process_parts_will_create"]],
            ["02.A36.02.AR02"],
        )

        with _support.patch_core(fake_uploader_cls=HalfMissingGroupUploader):
            blocked = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path("half_precheck_missing.sqlite3"),
            )
        self.assertEqual(blocked["process_parts_will_create"], [])
        self.assertEqual(len(blocked["missing_process_parts"]), 1)
        self.assertIn("02.A36", blocked["missing_process_parts"][0]["blocked_reason"])

        with _support.patch_core(fake_uploader_cls=HalfDuplicateLinksUploader):
            duplicates = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path(
                    "half_precheck_duplicate_links.sqlite3"
                ),
            )
        self.assertEqual(len(duplicates["missing_process_parts"]), 1)
        self.assertIn(
            "多个非借用归属",
            duplicates["missing_process_parts"][0]["blocked_reason"],
        )

        with _support.patch_core(
            fake_uploader_cls=HalfBorrowProductLinksUploader
        ):
            borrowed = upload_core.precheck_with_caxa(
                manifest,
                _support.ACCOUNT,
                log=lambda *args: None,
                journal_path=_support.journal_path(
                    "half_precheck_borrow_product_links.sqlite3"
                ),
            )
        self.assertEqual(borrowed["missing_process_parts"], [])

    def test_workflow_includes_drawings_and_capp_documents(self):
        documents = upload_core._confirmed_workflow_documents(
            {
                "03.HW.025400-11T01": {
                    "remote_id": "101",
                    "class_id": "1002",
                    "class_name": "Drawing",
                },
                "J03.HW.025400-11T01": {
                    "remote_id": "201",
                    "class_id": "1003",
                    "class_name": "CappDocument",
                },
                "Z03.HW.025400-11T01": {
                    "remote_id": "202",
                    "class_name": "CappDocument",
                },
            },
            {
                "03.HW.025400-11T01",
                "J03.HW.025400-11T01",
                "Z03.HW.025400-11T01",
            },
        )
        self.assertEqual(
            documents,
            [
                {"object_id": 101, "class_id": 1002, "class_name": "Drawing"},
                {"object_id": 201, "class_id": 1003, "class_name": "CappDocument"},
                {"object_id": 202, "class_id": 1003, "class_name": "CappDocument"},
            ],
        )

    def setUp(self):
        self.td = _support.temp_dir()
        self.dir = self.td.__enter__()

    def tearDown(self):
        self.td.__exit__(None, None, None)

    def make_file(self, name, content=b"PDF"):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def test_machine_part_link_failure_is_partial_not_success(self):
        bridge = RuleBridge(fail_product_link=True)
        uploader = RuleUploader(bridge, parts={})
        uploader.machine_part = lambda *a, **k: None
        uploader.create_part = lambda identity, name="": {"object_id": 77}
        item = {
            "code": "03.MACH",
            "name": "整机",
            "kind": "machine_drawing",
            "machine": "03.MACH",
            "file_path": self.make_file("03.MACH 整机.pdf"),
        }
        with self.assertRaises(CaxaError) as caught:
            uploader.upload_item(
                item,
                {"03.MACH"},
                None,
                series_product_name="整机",
            )
        self.assertTrue(getattr(caught.exception, "partial", False))
        self.assertIn("未能挂接", str(caught.exception))

    def test_missing_series_product_is_created_with_machine_code(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.find_product = lambda identity: None
        uploader.machine_part = lambda *a, **k: None
        item = {
            "code": "03.HE.002035A-21B01",
            "name": "氦气压缩机",
            "kind": "machine_drawing",
            "machine": "03.HE.002035A-21B01",
            "series_product_name": "HEM0.2-35(标准型)",
            "file_path": self.make_file("03.HE.002035A-21B01 氦气压缩机.pdf"),
        }
        uploader.upload_item(
            item,
            {item["code"]},
            None,
            series_product_name=item["series_product_name"],
        )
        self.assertEqual(
            uploader.created_products,
            [("03.HE.002035A-21B01", "HEM0.2-35(标准型)")],
        )
        self.assertEqual(uploader.created, ["03.HE.002035A-21B01"])
        self.assertEqual(
            uploader.links,
            [(1, 70, False, True)],
        )

    def test_series_product_name_reuses_product_in_expected_folder(self):
        class SeriesProductBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                if name == "query_objects":
                    self.calls.append(cmd)
                    return {"ok": True, "items": []}
                if name == "list_products":
                    self.calls.append(cmd)
                    return {
                        "ok": True,
                        "complete": True,
                        "errors": [],
                        "products": [
                            {
                                "object_id": 1467,
                                "identity": "OT312100",
                                "name": "OFT312",
                                "folder_path": "其他目录",
                                "folder_paths": ["其他目录"],
                            },
                            {
                                "object_id": 1693,
                                "identity": "",
                                "name": "OFT312",
                                "folder_path": "OF系列",
                                "folder_paths": ["OF系列"],
                            },
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        uploader = CaxaUploader(
            SeriesProductBridge(),
            staging_dir=staging.TaskStaging(
                root=os.path.join(
                    _support.BASE_TMP,
                    "series_name_" + uuid.uuid4().hex[:8],
                )
            ),
        )
        uploader.find_product = lambda identity: None
        product = uploader.find_product_for_machine(
            "03.OF.045-06016S",
            product_name="OFT312",
            product_folder="OF系列",
        )
        self.assertEqual(product["object_id"], 1693)
        self.assertEqual(product["name"], "OFT312")
        self.assertEqual(product["folder_path"], "OF系列")

    def test_ambiguous_series_name_in_same_folder_is_blocked(self):
        class DuplicateSeriesBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                if name == "query_objects":
                    return {"ok": True, "items": []}
                if name == "list_products":
                    return {
                        "ok": True,
                        "complete": True,
                        "errors": [],
                        "products": [
                            {
                                "object_id": 1,
                                "identity": "",
                                "name": "OFT312",
                                "folder_path": "OF系列",
                            },
                            {
                                "object_id": 2,
                                "identity": "",
                                "name": "OFT312",
                                "folder_path": "OF系列",
                            },
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        uploader = CaxaUploader(
            DuplicateSeriesBridge(),
            staging_dir=staging.TaskStaging(
                root=os.path.join(
                    _support.BASE_TMP,
                    "series_duplicate_" + uuid.uuid4().hex[:8],
                )
            ),
        )
        uploader.find_product = lambda identity: None
        with self.assertRaises(CaxaError) as caught:
            uploader.find_product_for_machine(
                "03.OF.045-06016S",
                product_name="OFT312",
                product_folder="OF系列",
            )
        self.assertEqual(
            caught.exception.stage,
            "product_series_duplicate",
        )

    def test_process_document_keeps_machine_material_code_without_z(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.machine_part = lambda *args, **kwargs: {"object_id": 77}
        uploader.attach_file = lambda *args, **kwargs: {
            "attached": True,
            "object_id": 88,
            "class_id": 1003,
            "class_name": "CappDocument",
        }
        item = {
            "code": "Z03.HG.020100A-11P02",
            "name": "",
            "kind": "process_doc",
            "machine": "03.HG.020100A-11P02",
            "file_path": self.make_file("Z03.HG.020100A-11P02.pdf"),
        }
        uploader.upload_item(
            item,
            {item["code"]},
            None,
            series_product_name="existing",
        )
        material_calls = [
            call for call in bridge.calls
            if call.get("cmd") == "ensure_part_material_code"
        ]
        self.assertEqual(
            [
                (call.get("part_id"), call.get("identity"))
                for call in material_calls
            ],
            [(77, "03.HG.020100A-11P02")],
        )

    def test_03_process_document_creates_missing_product_and_machine_part(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.find_product = lambda identity: None
        uploader.machine_part = lambda *args, **kwargs: None
        attached = {}

        def attach(part_id, *args, **kwargs):
            attached["part_id"] = part_id
            attached["args"] = args
            attached["kwargs"] = kwargs
            return {
                "attached": True,
                "object_id": 88,
                "class_id": 1003,
                "class_name": "CappDocument",
            }

        uploader.attach_file = attach
        item = {
            "code": "J03.HW.025400-11T01",
            "name": "",
            "kind": "process_doc",
            "machine": "03.HW.025400-11T01",
            "machine_part_name_resolved": "天然气压缩机系统",
            "file_path": self.make_file("J03.HW.025400-11T01.pdf"),
        }
        result = uploader.upload_item(
            item,
            {item["code"]},
            None,
            series_product_name="HW2.5-40",
            series_product_folder="HW系列",
        )
        self.assertEqual(
            uploader.created_products,
            [("03.HW.025400-11T01", "HW2.5-40")],
        )
        self.assertEqual(uploader.created, ["03.HW.025400-11T01"])
        self.assertEqual(uploader.links, [(1, 70, False, True)])
        self.assertEqual(attached["part_id"], 70)
        self.assertEqual(
            result["machine_part_name"],
            "天然气压缩机系统",
        )
        name_calls = [
            call for call in bridge.calls
            if call.get("cmd") == "ensure_part_name"
        ]
        self.assertEqual(
            [(call["part_id"], call["name"]) for call in name_calls],
            [(70, "天然气压缩机系统")],
        )

    def test_existing_blank_machine_part_name_is_filled_and_verified(self):
        class NameBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "ensure_part_name":
                    self.calls.append(dict(cmd))
                    return {
                        "ok": True,
                        "part_id": cmd.get("part_id"),
                        "name": cmd.get("name"),
                        "changed": True,
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = NameBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader._part_cache["03.HE.001"] = {
            "object_id": 700,
            "identity": "03.HE.001",
            "name": "",
        }
        _, part = uploader.ensure_machine(
            "03.HE.001",
            part_name="天然气压缩机系统",
            product_name="HE5-10",
        )
        self.assertEqual(part["name"], "天然气压缩机系统")
        self.assertTrue(part["machine_part_name_changed"])
        self.assertEqual(
            [
                (call["part_id"], call["name"])
                for call in bridge.calls
                if call.get("cmd") == "ensure_part_name"
            ],
            [(700, "天然气压缩机系统")],
        )

    def test_existing_named_machine_part_is_not_overwritten(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader._part_cache["03.HE.001"] = {
            "object_id": 700,
            "identity": "03.HE.001",
            "name": "既有名称",
        }
        _, part = uploader.ensure_machine(
            "03.HE.001",
            part_name="不应写入",
            product_name="HE5-10",
        )
        self.assertEqual(part["name"], "既有名称")
        self.assertFalse(
            any(
                call.get("cmd") == "ensure_part_name"
                for call in bridge.calls
            )
        )

    def test_ensure_part_name_preserves_uncertain_result_on_write_error(self):
        class UncertainBridge(RuleBridge):
            def call(self, cmd):
                self.calls.append(cmd)
                if cmd.get("cmd") == "ensure_part_name":
                    raise CaxaError(
                        "part name could not be verified: ",
                        stage="ensure_part_name:verify",
                        result={
                            "ok": False,
                            "uncertain": True,
                            "stage": "ensure_part_name:verify",
                        },
                    )
                return super().call(cmd)

        bridge = UncertainBridge()
        uploader = RuleUploader(bridge, parts={})
        with self.assertRaises(CaxaError) as ctx:
            uploader.ensure_part_name(700, "空气压缩机")
        self.assertTrue(ctx.exception.uncertain)
        self.assertTrue(ctx.exception.result.get("uncertain"))
        self.assertEqual(ctx.exception.stage, "ensure_part_name:verify")

    def test_03_process_document_reuses_existing_product_and_creates_only_part(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.find_product = lambda identity: {
            "object_id": 501,
            "identity": identity,
            "name": "existing",
        }
        uploader.machine_part = lambda *args, **kwargs: None
        uploader.attach_file = lambda *args, **kwargs: {
            "attached": True,
            "object_id": 89,
            "class_id": 1003,
            "class_name": "CappDocument",
        }
        item = {
            "code": "Z03.HW.025400-11T01",
            "kind": "process_doc",
            "machine": "03.HW.025400-11T01",
            "file_path": self.make_file("Z03.HW.025400-11T01.pdf"),
        }
        uploader.upload_item(
            item,
            {item["code"]},
            None,
            series_product_name="existing",
        )
        self.assertEqual(uploader.created_products, [])
        self.assertEqual(uploader.created, ["03.HW.025400-11T01"])
        self.assertEqual(uploader.links, [(501, 70, False, True)])

    def test_03_process_document_without_product_name_blocks_creation(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.find_product = lambda identity: None
        uploader.machine_part = lambda *args, **kwargs: None
        item = {
            "code": "M03.HW.025400-11T01",
            "kind": "process_doc",
            "machine": "03.HW.025400-11T01",
            "file_path": self.make_file("M03.HW.025400-11T01.pdf"),
        }
        with self.assertRaises(upload_core.MachineMissing):
            uploader.upload_item(item, {item["code"]}, None)
        self.assertEqual(uploader.created_products, [])
        self.assertEqual(uploader.created, [])

    def test_02_process_document_attaches_to_existing_half_product_part(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={
                "02.A36.02": 11,
                "02.A36.02.ARF25C": 12,
            },
        )
        uploader.machine_part = lambda *args, **kwargs: {
            "object_id": 12,
            "identity": "02.A36.02.ARF25C",
        }
        uploader.part_info = lambda part_id: {
            "part_id": part_id,
            "products": [],
            "parents": [
                {"parent_id": 11, "reference": False},
            ],
        }
        attached = {}

        def attach(part_id, *args, **kwargs):
            attached["part_id"] = part_id
            attached["args"] = args
            attached["kwargs"] = kwargs
            return {
                "attached": True,
                "object_id": 88,
                "class_id": 1003,
                "class_name": "CappDocument",
            }

        uploader.attach_file = attach
        item = {
            "code": "Z02.A36.02.ARF25C",
            "name": "",
            "kind": "process_doc",
            "machine": "02.A36.02.ARF25C",
            "file_path": self.make_file("Z02.A36.02.ARF25C.pdf"),
        }
        uploader.upload_item(item, {item["code"]}, None)
        self.assertEqual(attached["part_id"], 12)
        self.assertEqual(
            uploader.links,
            [],
        )
        material_calls = [
            call for call in bridge.calls
            if call.get("cmd") == "ensure_part_material_code"
        ]
        self.assertEqual(
            [
                (call.get("part_id"), call.get("identity"))
                for call in material_calls
            ],
            [(12, "02.A36.02.ARF25C")],
        )

    def test_02_process_document_creates_missing_leaf_under_existing_group(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={"02.A36": 12},
        )
        uploader.part_info = lambda part_id: {
            "part_id": part_id,
            "products": [],
        }
        attached = {}

        def attach(part_id, *args, **kwargs):
            attached["part_id"] = part_id
            return {
                "attached": True,
                "object_id": 88,
                "class_id": 1003,
                "class_name": "CappDocument",
            }

        uploader.attach_file = attach
        item = {
            "code": "Z02.A36.02.AR02",
            "kind": "process_doc",
            "machine": "02.A36.02.AR02",
            "file_path": self.make_file("Z02.A36.02.AR02.pdf"),
        }
        result = uploader.upload_item(item, {item["code"]}, None)
        self.assertEqual(uploader.created, ["02.A36.02.AR02"])
        self.assertEqual(uploader.links, [(12, 70, False, False)])
        self.assertEqual(attached["part_id"], 70)
        self.assertTrue(result["created_new_part"])

    def test_02_process_document_never_creates_missing_group(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={})
        item = {
            "code": "Z02.A36.02.AR02",
            "kind": "process_doc",
            "machine": "02.A36.02.AR02",
            "file_path": self.make_file("Z02.A36.02.AR02.pdf"),
        }
        with self.assertRaises(CaxaError) as caught:
            uploader.upload_item(item, {item["code"]}, None)
        self.assertIn("02.A36", str(caught.exception))
        self.assertEqual(uploader.created, [])
        self.assertEqual(uploader.links, [])

    def test_02_component_drawing_creates_only_missing_leaf(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={"02.A36": 12},
        )
        uploader.part_info = lambda part_id: {
            "part_id": part_id,
            "products": [],
        }
        uploader.attach_file = lambda *args, **kwargs: {
            "attached": True,
            "object_id": 90,
            "class_id": 1002,
            "class_name": "Drawing",
        }
        item = {
            "code": "02.A36.02.AR02",
            "name": "氩气过滤干燥撬",
            "kind": "component",
            "machine": "",
            "file_path": self.make_file("02.A36.02.AR02 氩气过滤干燥撬.pdf"),
        }
        result = uploader.upload_item(item, {item["code"]}, None)
        self.assertEqual(uploader.created, ["02.A36.02.AR02"])
        self.assertEqual(uploader.links, [(12, 70, False, False)])
        self.assertTrue(result["created_new_part"])

    def test_02_multiple_non_borrow_links_block_before_upload(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={"02.A36.02": 11, "02.A36.02.AR02": 13},
        )
        uploader.part_info = lambda part_id: {
            "part_id": part_id,
            "parents": [
                {"parent_id": 10, "reference": False},
                {"parent_id": 11, "reference": False},
            ],
            "products": [],
        }
        uploader.attach_file = lambda *args, **kwargs: self.fail(
            "multiple non-borrow links must block before attach"
        )
        item = {
            "code": "Z02.A36.02.AR02",
            "kind": "process_doc",
            "machine": "02.A36.02.AR02",
            "file_path": self.make_file("Z02.A36.02.AR02.pdf"),
        }
        with self.assertRaises(CaxaError) as caught:
            uploader.upload_item(item, {item["code"]}, None)
        self.assertIn("多个非借用归属", str(caught.exception))
        self.assertEqual(uploader.links, [])

    def test_02_multiple_borrow_product_links_are_legal(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={"02.A36.02": 11, "02.A36.02.AR02": 13},
        )
        uploader.part_info = lambda part_id: {
            "part_id": part_id,
            "parents": [
                {"parent_id": 11, "reference": False},
            ],
            "products": [
                {"product_id": 1, "reference": True},
                {"product_id": 2, "reference": True},
            ],
        }
        uploader.attach_file = lambda *args, **kwargs: {
            "attached": True,
            "object_id": 91,
            "class_id": 1003,
            "class_name": "CappDocument",
        }
        item = {
            "code": "Z02.A36.02.AR02",
            "kind": "process_doc",
            "machine": "02.A36.02.AR02",
            "file_path": self.make_file("Z02.A36.02.AR02.pdf"),
        }
        uploader.upload_item(item, {item["code"]}, None)
        self.assertEqual(uploader.links, [])

    def test_final_verification_detects_missing_shared_child_borrow(self):
        bridge = RuleBridge()
        uploader = RuleUploader(
            bridge,
            parts={
                "03.PARENT-A": 11,
                "03.PARENT-B": 12,
                "01.SHARED": 21,
            },
        )
        links_by_parent = {
            11: [
                {
                    "reference": True,
                    "roleA": {"object_id": 11},
                    "roleB": {"object_id": 21},
                }
            ],
            12: [],
        }
        uploader.part_info = lambda parent_id: {
            "part_id": parent_id,
            "children": [],
            "link_endpoints": links_by_parent[parent_id],
        }
        relations = [
            {
                "parent_code": "03.PARENT-A",
                "child_code": "01.SHARED",
                "link_type": "borrow",
            },
            {
                "parent_code": "03.PARENT-B",
                "child_code": "01.SHARED",
                "link_type": "borrow",
            },
        ]
        result = uploader.verify_relation_pairs(relations)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0]["parent_code"], "03.PARENT-B")
        self.assertEqual(result["issues"][0]["reason"], "missing_link")

        links_by_parent[12] = [
            {
                "reference": True,
                "roleA": {"object_id": 12},
                "roleB": {"object_id": 21},
            }
        ]
        result = uploader.verify_relation_pairs(relations)
        self.assertEqual(result["verified"], 2)
        self.assertEqual(result["issues"], [])

    def test_verify_relation_pairs_uses_narrow_relation_queries(self):
        class NarrowPairsBridge(RuleBridge):
            def __init__(self, present):
                super().__init__()
                self.present = set(present)
                self.relation_queries = []

            def call(self, cmd, timeout=240.0, idempotent=None):
                name = cmd.get("cmd")
                if name == "find_part_relation":
                    pair = (
                        int(cmd.get("parent_id") or 0),
                        int(cmd.get("child_id") or 0),
                    )
                    self.relation_queries.append(pair)
                    exists = pair in self.present
                    return {
                        "ok": True,
                        "contract": "part_relation_v1",
                        "complete": True,
                        "exists": exists,
                        "reference": True if exists else None,
                        "link_id": 90 if exists else 0,
                        "link_class_id": 1037,
                    }
                if name == "part_info":
                    self.fail(
                        "narrow relation verification must not call part_info"
                    )
                return super().call(cmd, timeout, idempotent)

        bridge = NarrowPairsBridge({(11, 21)})
        uploader = RuleUploader(
            bridge,
            parts={
                "03.PARENT-A": 11,
                "03.PARENT-B": 12,
                "01.SHARED": 21,
            },
        )
        relations = [
            {
                "parent_code": "03.PARENT-A",
                "child_code": "01.SHARED",
                "link_type": "borrow",
            },
            {
                "parent_code": "03.PARENT-B",
                "child_code": "01.SHARED",
                "link_type": "borrow",
            },
        ]
        result = uploader.verify_relation_pairs(relations)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(
            [issue["reason"] for issue in result["issues"]],
            ["missing_link"],
        )
        self.assertEqual(bridge.relation_queries, [(11, 21), (12, 21)])
        self.assertFalse(
            any(call.get("cmd") == "part_info" for call in bridge.calls)
        )

    def test_wrong_document_class_is_unverified(self):
        bridge = RuleBridge(
            upload_result={
                "ok": True,
                "attached": True,
                "object_id": 60,
                "class_name": "CappDocument",
                "class_id": 1003,
                "method": "low:CappDocument",
            }
        )
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        with self.assertRaises(UnverifiedResult):
            uploader.upload_item(
                item,
                {"01.02-01"},
                None,
                explicit_parent="01.02",
                relation_type="own",
            )

    def test_helper_attached_false_is_never_treated_as_success(self):
        class ExistingDrawingBridge(RuleBridge):
            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_drawings":
                    return {
                        "ok": True,
                        "drawings": [
                            {
                                "object_id": 60,
                                "class_id": 1002,
                                "class_name": "Drawing",
                                "name": "01.02-01 零件.pdf",
                                "draw_no": "01.02-01",
                                "iterator_no": "b.1",
                                "history_count": 2,
                            }
                        ],
                    }
                return super().call(cmd, timeout, idempotent)

        bridge = ExistingDrawingBridge(
            upload_result={
                "ok": True,
                "attached": False,
                "object_id": 60,
                "class_name": "Drawing",
                "class_id": 1002,
                "method": "append_iteration_unverified",
                "stage": "upload_verify",
                "partial": True,
                "uncertain": True,
                "diag": {
                    "append_iteration_requested": True,
                    "before_iterator_no": "b.1",
                    "before_history_count": 2,
                    "attach": "null",
                    "attach_as_child": "null",
                    "attach_doc": "null",
                },
            }
        )
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        with self.assertRaisesRegex(
            UnverifiedResult,
            "CAXA 未确认文档挂接结果",
        ) as caught:
            uploader.upload_item(
                item,
                {"01.02-01"},
                None,
                explicit_parent="01.02",
                relation_type="own",
            )
        self.assertEqual(caught.exception.result["object_id"], 60)
        self.assertTrue(caught.exception.result["uncertain"])

    def test_upload_diagnostics_trace_records_full_timeline(self):
        with _support.temp_dir("upload_trace_") as root:
            path = os.path.join(root, "01.02-01 零件.pdf")
            with open(path, "wb") as handle:
                handle.write(b"%PDF-trace")
            bridge = RuleBridge()
            uploader = RuleUploader(bridge, parts={"01.02": 12})
            item = component(code="01.02-01", file_path=path)
            result = uploader.upload_item(
                item,
                {"01.02-01"},
                None,
                explicit_parent="01.02",
                relation_type="own",
            )
        trace = result["diag"]["upload_trace"]
        stages = [event["stage"] for event in trace]
        for expected in (
            "item_start",
            "staged",
            "attach_start",
            "pre_read_start",
            "pre_read_done",
            "helper_upload_start",
            "helper_upload_response",
            "class_verify",
            "attach_complete",
        ):
            self.assertIn(expected, stages)
        response = next(
            event
            for event in trace
            if event["stage"] == "helper_upload_response"
        )
        self.assertTrue(response["attached"])
        self.assertEqual(response["class_id"], 1002)
        self.assertIn("time", trace[0])

    def test_matching_class_is_verified(self):
        bridge = RuleBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        result = uploader.upload_item(
            item,
            {"01.02-01"},
            None,
            explicit_parent="01.02",
            relation_type="own",
        )
        self.assertTrue(result["class_verified"])
        self.assertEqual(result["class_id"], 1002)

    def test_brand_new_upload_disallows_duplicate_append_auto_confirm(self):
        class AutoConfirmBridge(RuleBridge):
            def __init__(self):
                super().__init__()
                self.auto_confirm_details = []

            def set_auto_confirm(
                self,
                enabled,
                mode="",
                request_id="",
                target_name="",
                allow_duplicate_append=True,
            ):
                self.auto_confirm_details.append(
                    {
                        "enabled": enabled,
                        "mode": mode,
                        "request_id": request_id,
                        "target_name": target_name,
                        "allow_duplicate_append": bool(allow_duplicate_append),
                    }
                )
                return {"ok": True, "enabled": enabled}

        bridge = AutoConfirmBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12})
        uploader.auto_confirm = "append_iteration"
        uploader.on_duplicate = "append_iteration"
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        uploader.upload_item(
            item,
            {"01.02-01"},
            None,
            explicit_parent="01.02",
            relation_type="own",
        )
        enable_call = bridge.auto_confirm_details[0]
        self.assertTrue(enable_call["enabled"])
        self.assertFalse(enable_call["allow_duplicate_append"])

    def test_existing_drawing_upgrade_allows_duplicate_append_auto_confirm(self):
        class UpgradeAutoConfirmBridge(RuleBridge):
            def __init__(self):
                super().__init__(
                    upload_result={
                        "ok": True,
                        "attached": True,
                        "new_version": True,
                        "object_id": 801,
                        "class_name": "Drawing",
                        "class_id": 1002,
                        "iterator_no": "a.2",
                        "method": "append_iteration",
                    }
                )
                self.auto_confirm_details = []
                self.drawings_calls = 0

            def set_auto_confirm(
                self,
                enabled,
                mode="",
                request_id="",
                target_name="",
                allow_duplicate_append=True,
            ):
                self.auto_confirm_details.append(
                    {
                        "enabled": enabled,
                        "mode": mode,
                        "request_id": request_id,
                        "target_name": target_name,
                        "allow_duplicate_append": bool(allow_duplicate_append),
                    }
                )
                return {"ok": True, "enabled": enabled}

            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_drawings":
                    self.calls.append(cmd)
                    self.drawings_calls += 1
                    itr = "a.1" if self.drawings_calls == 1 else "a.2"
                    cnt = 1 if self.drawings_calls == 1 else 2
                    return {
                        "ok": True,
                        "drawings": [
                            {
                                "object_id": 801,
                                "name": "01.02-01 零件.pdf",
                                "file_name": "01.02-01 零件.pdf",
                                "draw_no": "01.02-01",
                                "class_id": 1002,
                                "class_name": "Drawing",
                                "iterator_no": itr,
                                "history_count": cnt,
                                "state": "设计",
                            }
                        ],
                    }
                return super().call(cmd, timeout=timeout, idempotent=idempotent)

        bridge = UpgradeAutoConfirmBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.02-01": 99})
        uploader.auto_confirm = "append_iteration"
        uploader.on_duplicate = "append_iteration"
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        uploader.upload_item(
            item,
            {"01.02-01"},
            None,
            explicit_parent="01.02",
            relation_type="own",
        )
        enable_call = bridge.auto_confirm_details[0]
        self.assertTrue(enable_call["enabled"])
        self.assertTrue(enable_call["allow_duplicate_append"])

    def test_explicit_single_upgrade_allows_duplicate_append_when_pre_read_misses(self):
        class ExplicitUpgradeBridge(RuleBridge):
            def __init__(self):
                super().__init__(
                    upload_result={
                        "ok": True,
                        "attached": True,
                        "new_version": True,
                        "object_id": 801,
                        "class_name": "Drawing",
                        "class_id": 1002,
                        "iterator_no": "b.2",
                        "method": "append_iteration",
                    }
                )
                self.auto_confirm_details = []
                self.drawings_calls = 0

            def set_auto_confirm(
                self,
                enabled,
                mode="",
                request_id="",
                target_name="",
                allow_duplicate_append=True,
            ):
                self.auto_confirm_details.append(
                    {
                        "enabled": enabled,
                        "mode": mode,
                        "allow_duplicate_append": bool(
                            allow_duplicate_append
                        ),
                    }
                )
                return {"ok": True, "enabled": enabled}

            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_drawings":
                    self.calls.append(cmd)
                    self.drawings_calls += 1
                    if self.drawings_calls == 1:
                        return {"ok": True, "drawings": []}
                    return {
                        "ok": True,
                        "drawings": [
                            {
                                "object_id": 801,
                                "name": "01.02-01 零件.pdf",
                                "file_name": "01.02-01 零件.pdf",
                                "draw_no": "01.02-01",
                                "class_id": 1002,
                                "class_name": "Drawing",
                                "iterator_no": "b.2",
                                "history_count": 2,
                                "state": "设计",
                            }
                        ],
                    }
                return super().call(cmd, timeout=timeout, idempotent=idempotent)

        bridge = ExplicitUpgradeBridge()
        uploader = RuleUploader(bridge, parts={"01.02": 12, "01.02-01": 99})
        uploader.auto_confirm = "append_iteration"
        uploader.on_duplicate = "append_iteration"
        item = component(
            code="01.02-01",
            file_path=self.make_file("01.02-01 零件.pdf"),
        )
        item["explicit_upgrade"] = True

        uploader.upload_item(
            item,
            {"01.02-01"},
            None,
            explicit_parent="01.02",
            relation_type="own",
        )

        enable_call = bridge.auto_confirm_details[0]
        self.assertTrue(enable_call["enabled"])
        self.assertEqual(enable_call["mode"], "append_iteration")
        self.assertTrue(enable_call["allow_duplicate_append"])

    def test_single_upgrade_attaches_to_confirmed_part_without_creating(self):
        class LegacyUpgradeBridge(RuleBridge):
            def __init__(self):
                super().__init__(
                    upload_result={
                        "ok": True,
                        "attached": True,
                        "new_version": True,
                        "object_id": 801,
                        "class_name": "Drawing",
                        "class_id": 1002,
                        "iterator_no": "b.2",
                        "method": "append_iteration",
                    }
                )
                self.drawings_calls = 0

            def call(self, cmd, timeout=240.0, idempotent=None):
                if cmd.get("cmd") == "part_drawings":
                    self.calls.append(cmd)
                    self.drawings_calls += 1
                    if self.drawings_calls == 1:
                        return {"ok": True, "drawings": []}
                    return {
                        "ok": True,
                        "drawings": [
                            {
                                "object_id": 801,
                                "name": "Z01.PDF",
                                "file_name": "Z01.PDF",
                                "draw_no": "Z01",
                                "class_id": 1002,
                                "class_name": "Drawing",
                                "iterator_no": "b.2",
                                "history_count": 2,
                                "state": "设计",
                            }
                        ],
                    }
                return super().call(cmd, timeout=timeout, idempotent=idempotent)

        bridge = LegacyUpgradeBridge()
        uploader = RuleUploader(bridge, parts={})
        uploader.auto_confirm = "append_iteration"
        uploader.on_duplicate = "append_iteration"
        item = component(
            code="Z01",
            name="",
            file_path=self.make_file("legacy.pdf"),
            target="Z01.PDF",
            target_part_id=77,
            existing_original=True,
            explicit_upgrade=True,
            single_document_upgrade=True,
        )

        result = uploader.upload_item(item, {"Z01"}, None)

        self.assertEqual(result["object_id"], 801)
        self.assertEqual(result["iterator_no"], "b.2")
        self.assertEqual(uploader.created, [])
        upload_calls = [
            call for call in bridge.calls if call.get("cmd") == "upload"
        ]
        self.assertEqual(len(upload_calls), 1)
        self.assertEqual(upload_calls[0]["parent_id"], 77)
        self.assertEqual(upload_calls[0]["name"], "Z01.pdf")
        self.assertFalse(
            any(
                call.get("cmd") in ("query_parts", "create_part")
                for call in bridge.calls
            )
        )
        self.assertEqual(
            upload_core.collect_machine_targets(
                [
                    {
                        "code": "Z01",
                        "kind": "process_doc",
                        "machine": "03.TEST",
                        "single_document_upgrade": True,
                    }
                ]
            ),
            [],
        )

    def test_safe_json_dumps_breaks_cycles_without_marking_shared_refs(self):
        shared = {"tag": "shared"}
        cyclic = {"ok": True, "shared_a": shared, "shared_b": shared}
        cyclic["self"] = cyclic
        raw = upload_core._safe_json_dumps(cyclic)
        parsed = json.loads(raw)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["shared_a"], {"tag": "shared"})
        self.assertEqual(parsed["shared_b"], {"tag": "shared"})
        self.assertEqual(parsed["self"], "<circular-ref>")

    def test_upload_bundle_with_real_diag_trace_succeeds_without_circular_ref(self):
        for upgrade in (False, True):
            with self.subTest(upgrade=upgrade), _support.temp_dir("diag_bundle_") as root:
                item = _support.make_item(root, "01.02-01", "零件")
                manifest = _support.make_manifest(
                    [item],
                    [_support.relation("01.02", "01.02-01", "own", manual_override=True)],
                )
                journal_file = os.path.join(root, "journal.sqlite3")
                staging_root = os.path.join(root, "staging")

                class DiagBridge(_support.FakeBridge):
                    def __init__(self):
                        super().__init__()
                        self.drawing_reads = 0
                        self.parent_children = []
                        self.child_parents = []
                        self.endpoints = []

                    def call(self, cmd, timeout=240.0, idempotent=None):
                        self.calls.append((cmd.get("cmd"), dict(cmd)))
                        name = cmd.get("cmd")
                        if name == "query_parts":
                            kw = str(cmd.get("keyword") or "").strip().upper()
                            if kw == "01.02":
                                return {"ok": True, "items": [{"object_id": 12, "identity": "01.02", "name": "部件"}]}
                            if kw == "01.02-01":
                                return {"ok": True, "items": [{"object_id": 99, "identity": "01.02-01", "name": "零件"}]}
                            return {"ok": True, "items": []}
                        if name == "part_info":
                            pid = int(cmd.get("part_id") or 0)
                            if pid == 99:
                                return {
                                    "ok": True,
                                    "children": [],
                                    "parents": list(self.child_parents),
                                    "link_endpoints": list(self.endpoints),
                                }
                            return {
                                "ok": True,
                                "children": list(self.parent_children),
                                "link_endpoints": list(self.endpoints),
                            }
                        if name == "link_part":
                            ref = bool(cmd.get("reference"))
                            self.parent_children.append({"sub_id": 99, "reference": ref})
                            self.child_parents.append({"parent_id": 12, "reference": ref})
                            self.endpoints.append(
                                {
                                    "reference": ref,
                                    "roleA": {"object_id": 12},
                                    "roleB": {"object_id": 99},
                                }
                            )
                            return {"ok": True, "link_id": 777, "link_class_id": 1037}
                        if name == "part_drawings":
                            if not upgrade:
                                return {"ok": True, "drawings": []}
                            self.drawing_reads += 1
                            itr = "a.1" if self.drawing_reads == 1 else "a.2"
                            cnt = 1 if self.drawing_reads == 1 else 2
                            return {
                                "ok": True,
                                "drawings": [
                                    {
                                        "object_id": 801,
                                        "name": "01.02-01 零件.pdf",
                                        "file_name": "01.02-01 零件.pdf",
                                        "draw_no": "01.02-01",
                                        "class_id": 1002,
                                        "class_name": "Drawing",
                                        "iterator_no": itr,
                                        "history_count": cnt,
                                        "state": "设计",
                                    }
                                ],
                            }
                        if name == "upload":
                            return {
                                "ok": True,
                                "attached": True,
                                "new_version": upgrade,
                                "object_id": 801 if upgrade else 501,
                                "class_name": "Drawing",
                                "class_id": 1002,
                                "iterator_no": "a.2" if upgrade else "a.1",
                                "method": "append_iteration" if upgrade else "attach",
                                "diag": {
                                    "path": "attach_file",
                                    "append_iteration_requested": upgrade,
                                    "low_attempt_count": 0,
                                },
                            }
                        return super().call(cmd, timeout=timeout, idempotent=idempotent)

                bridge = DiagBridge()
                with _support.patch_core(fake_bridge=bridge, fake_uploader_cls=CaxaUploader):
                    res = upload_core.upload_bundle(
                        manifest,
                        _support.ACCOUNT,
                        on_duplicate="append_iteration",
                        start_workflow=False,
                        log=lambda *a: None,
                        journal_path=journal_file,
                        staging_root=staging_root,
                    )

                self.assertTrue(res["ok"], res)
                self.assertEqual(res.get("relation_failures", 0), 0)
                self.assertEqual(res.get("relation_pending", 0), 0)
                # Ensure result itself can be serialized without circular reference errors.
                json.dumps(res, ensure_ascii=False)

                with journal.TaskJournal(journal_file) as state:
                    op = state.get_operation(res["task_id"], "upload", "01.02-01")
                    self.assertIsNotNone(op)
                    self.assertEqual(op["status"], journal.OP_OK)
                    detail = json.loads(op["detail"])
                self.assertTrue(detail["upload_diag"])
                self.assertTrue(detail["upload_trace"])
                pre_done = next(
                    event for event in detail["upload_trace"]
                    if event.get("stage") == "pre_read_done"
                )
                self.assertIn("existing_drawings", pre_done)
                if upgrade:
                    self.assertEqual(pre_done["existing_drawings"][0]["object_id"], 801)
                else:
                    self.assertEqual(pre_done["existing_drawings"], [])


class StrictReferenceParsingTests(unittest.TestCase):
    def test_as_bool_and_reference_parser_reject_unknown_values(self):
        unknown_values = (
            None,
            "",
            "maybe",
            "unknown",
            2,
            -1,
            float("nan"),
            float("inf"),
            float("-inf"),
            {},
            [],
        )
        for value in unknown_values:
            with self.subTest(value=value):
                self.assertEqual(parse_reference_state(value), ReferenceState.UNKNOWN)
                self.assertIsNone(parse_optional_bool(value))
                self.assertIsNone(CaxaUploader._as_bool(value))

        for raw in (False, 0, 0.0, "0", "false", "FALSE", "no", "否", "owner"):
            with self.subTest(owner_raw=raw):
                self.assertEqual(parse_reference_state(raw), ReferenceState.OWNER)
                self.assertIs(parse_optional_bool(raw), False)
                self.assertIs(CaxaUploader._as_bool(raw), False)

        for raw in (True, 1, 1.0, "1", "true", "TRUE", "yes", "是", "borrow"):
            with self.subTest(borrow_raw=raw):
                self.assertEqual(parse_reference_state(raw), ReferenceState.BORROW)
                self.assertIs(parse_optional_bool(raw), True)
                self.assertIs(CaxaUploader._as_bool(raw), True)

    def test_own_part_parent_ids_fails_closed_on_unknown_reference(self):
        for bad_ref in (None, "", "invalid", 2):
            with self.subTest(bad_ref=bad_ref):
                with self.assertRaises(CaxaError):
                    own_part_parent_ids(
                        20,
                        {
                            "link_endpoints": [
                                {
                                    "roleA": {"object_id": 10},
                                    "roleB": {"object_id": 20},
                                    "reference": bad_ref,
                                }
                            ]
                        },
                    )
                with self.assertRaises(CaxaError):
                    own_part_parent_ids(
                        20,
                        {
                            "link_endpoints": [],
                            "parents": [
                                {"parent_id": 10, "reference": bad_ref}
                            ],
                        },
                    )

    def test_load_product_root_parts_preserves_unknown_and_blocks_silent_disambiguation(self):
        class _RootBridge:
            def call(self, cmd, timeout=30.0, idempotent=False):
                name = cmd.get("cmd")
                if name == "product_root_parts":
                    return {
                        "items": [
                            {
                                "product_id": 101,
                                "root_parts": [
                                    {
                                        "object_id": 500,
                                        "identity": "03.X.001",
                                        "name": "整机A",
                                        "reference": None,
                                    }
                                ],
                            },
                            {
                                "product_id": 102,
                                "root_parts": [
                                    {
                                        "object_id": 500,
                                        "identity": "03.X.001",
                                        "name": "整机B",
                                        "reference": True,
                                    }
                                ],
                            },
                        ]
                    }
                if name == "list_products":
                    return {
                        "products": [
                            {
                                "object_id": 101,
                                "identity": "P1",
                                "name": "产品1",
                                "folder_path": "X系列",
                                "folder_paths": ["X系列"],
                            },
                            {
                                "object_id": 102,
                                "identity": "P2",
                                "name": "产品2",
                                "folder_path": "X系列",
                                "folder_paths": ["X系列"],
                            },
                        ],
                        "complete": True,
                        "products_complete": True,
                        "parts_complete": True,
                        "root_parts_included": False,
                        "errors": [],
                    }
                if name == "find_parts":
                    return {"parts": []}
                return {}

        uploader = CaxaUploader(_RootBridge(), log=lambda *_a: None)
        uploader.load_product_root_parts([101, 102])
        self.assertIsNone(uploader._product_root_parts[101][0]["reference"])
        self.assertEqual(uploader._product_root_parts[101][0]["reference_state"], "unknown")
        self.assertIs(uploader._product_root_parts[102][0]["reference"], True)
        self.assertEqual(uploader._product_root_parts[102][0]["reference_state"], "borrow")

        with self.assertRaises(CaxaError) as ctx:
            uploader.find_product_for_machine("03.X.001")
        self.assertEqual(ctx.exception.stage, "product_root_part_duplicate")

    def test_ensure_half_product_and_target_state_fail_closed_on_unknown_reference(self):
        class _HalfBridge:
            def __init__(self, target_info):
                self.target_info = target_info

            def call(self, cmd, timeout=30.0, idempotent=False):
                name = cmd.get("cmd")
                if name == "query_parts":
                    code = str(cmd.get("keyword") or "")
                    if code == "02.01.001":
                        return {"items": [{"object_id": 200, "identity": "02.01.001", "name": "半成品"}]}
                    if code == "02.01":
                        return {"items": [{"object_id": 100, "identity": "02.01", "name": "半成品组"}]}
                    return {"items": []}
                if name == "query_objects" and int(cmd.get("class_id") or 0) == 1012:
                    return {
                        "items": [
                            {
                                "object_id": 2,
                                "IdentityNo": "02",
                                "name": "02 半成品",
                                "folder_path": "半成品",
                                "folder_paths": ["半成品"],
                            }
                        ]
                    }
                if name == "list_products":
                    return {
                        "products": [
                            {
                                "object_id": 2,
                                "identity": "02",
                                "name": "02 半成品",
                                "folder_path": "半成品",
                                "folder_paths": ["半成品"],
                                "root_parts": [],
                            }
                        ],
                        "complete": True,
                        "products_complete": True,
                        "parts_complete": True,
                        "root_parts_included": True,
                        "errors": [],
                    }
                if name == "part_info":
                    pid = int(cmd.get("part_id") or 0)
                    if pid == 200:
                        return self.target_info
                    if pid == 100:
                        return {
                            "link_endpoints": [
                                {
                                    "roleA": {"object_id": 100},
                                    "roleB": {"object_id": 200},
                                    "reference": 2,
                                }
                            ]
                        }
                return {}

        for label, bad_info in (
            (
                "parents_unknown",
                {
                    "parents": [{"parent_id": 100, "reference": None}],
                    "products": [],
                    "link_endpoints": [],
                },
            ),
            (
                "products_unknown",
                {
                    "parents": [],
                    "products": [{"product_id": 2, "reference": ""}],
                    "link_endpoints": [],
                },
            ),
            (
                "parent_endpoint_unknown",
                {
                    "parents": [],
                    "products": [],
                    "link_endpoints": [],
                },
            ),
        ):
            with self.subTest(case=label):
                uploader = CaxaUploader(_HalfBridge(bad_info), log=lambda *_a: None)
                state = upload_core.half_product_target_state(uploader, "02.01.001")
                self.assertIn("读取半成品零件关系失败", state["blocked_reason"])
                with self.assertRaises(CaxaError) as ctx:
                    uploader.ensure_half_product_part("02.01.001")
                self.assertEqual(ctx.exception.stage, "half_product_reference_unknown")


if __name__ == "__main__":
    unittest.main()

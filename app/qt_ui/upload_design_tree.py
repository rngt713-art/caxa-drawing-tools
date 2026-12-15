"""Collapsible read-only design tree panel docked on the right side of QtUploadPage."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import design_tree
import drawing_bundle
from design_tree_loader import DesignTreeLoader
from design_tree_locator import DesignTreeLocator
from part_context import (
    CancellationToken,
    LocateResult,
    PartContextResolver,
    PartSearchCandidate,
    PartSearchResult,
    PathIntent,
    PathState,
    ReadState,
    RequestPriority,
    canonical_account_key,
)
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qt_ui import PALETTE
from qt_ui.design_tree_presenter import expand_target_chain_preserving_others
from qt_ui.query_dialogs import PartSearchChoiceDialog
from qt_ui.workers import run_in_daemon
from query_service import CaxaQueryService, QueryCancelledError, QueryServiceError


def planned_node_id(code: str) -> str:
    return "planned:" + (drawing_bundle.normalize_code(code) or str(code or "").strip())


def document_change_node_id(code: str) -> str:
    return "change-document:" + (
        drawing_bundle.normalize_code(code) or str(code or "").strip()
    )


def _item_has_existing_original(
    code: str,
    item: dict[str, Any] | None,
    external_nodes: dict[str, dict] | None,
    precheck_info: dict[str, Any] | None,
) -> tuple[bool, int]:
    """Return (has_existing_original, known_part_id) from confirmed metadata only."""
    norm = drawing_bundle.normalize_code(code)
    if not norm:
        return False, 0
    ext = (external_nodes or {}).get(norm)
    if isinstance(ext, dict):
        return True, int(ext.get("part_id") or ext.get("object_id") or 0)
    if isinstance(item, dict):
        if item.get("source") == "caxa_existing" or bool(item.get("existing_original")):
            return True, int(item.get("existing_original_part_id") or 0)
        if bool(item.get("series_product_exists")) and bool(
            item.get("series_product_part_exists")
        ):
            return True, int(item.get("existing_original_part_id") or 0)

    info = precheck_info if isinstance(precheck_info, dict) else {}
    tree_cache = info.get("tree_cache")
    if isinstance(tree_cache, dict):
        cached_part = tree_cache.get(norm)
        if isinstance(cached_part, dict) and int(cached_part.get("object_id") or 0) > 0:
            return True, int(cached_part.get("object_id") or 0)

    for row in info.get("existing_original_items") or ():
        if drawing_bundle.normalize_code((row or {}).get("code")) == norm:
            return True, int((row or {}).get("part_id") or 0)

    for row in info.get("process_parents") or ():
        row_machine = drawing_bundle.normalize_code(row.get("machine"))
        if row_machine == norm and int(row.get("part_id") or 0) > 0 and not row.get("blocked_reason"):
            return True, int(row.get("part_id") or 0)

    for row in info.get("machine_products") or ():
        if (
            drawing_bundle.normalize_code(row.get("code")) == norm
            and bool(row.get("exists"))
            and bool(row.get("part_exists"))
        ):
            return True, int(row.get("part_id") or 0)
    return False, 0


def collect_planned_tree_nodes(
    items: list[dict],
    relations: list[dict],
    external_nodes: dict[str, dict] | None = None,
    precheck_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute every affected drawing node anchored at precheck-confirmed locations.

    New Parts remain synthetic Part nodes. Existing Parts receive synthetic
    document children for drawing/process-document additions and upgrades, so
    the design tree reflects every planned document change rather than only
    newly created Part nodes.
    """
    info = precheck_info if isinstance(precheck_info, dict) else {}
    document_states = info.get("document_states") or {}
    by_code: dict[str, dict] = {}
    for item in items or ():
        code = drawing_bundle.normalize_code(item.get("code"))
        if code:
            by_code[code] = item

    # Process parent map & machine product map from precheck_info and items.
    process_parent_map: dict[str, dict] = {}
    for row in info.get("process_parents") or ():
        machine = drawing_bundle.normalize_code(row.get("machine"))
        if machine:
            process_parent_map[machine] = dict(row)

    machine_product_map: dict[str, dict] = {}
    for row in info.get("machine_products") or ():
        mcode = drawing_bundle.normalize_code(row.get("code"))
        if mcode:
            machine_product_map[mcode] = dict(row)

    own_parent_of: dict[str, str] = {}
    for rel in relations or ():
        if str(rel.get("link_type") or "borrow") != "own":
            continue
        p = drawing_bundle.normalize_code(rel.get("parent_code"))
        c = drawing_bundle.normalize_code(rel.get("child_code"))
        if p and c and c not in own_parent_of:
            own_parent_of[c] = p

    def _is_prechecked(code: str, item: dict | None) -> bool:
        if isinstance(item, dict) and bool(item.get("prechecked")):
            return True
        if code in machine_product_map:
            return True
        if code in process_parent_map:
            return True
        return False

    def _existing_anchor(code: str) -> tuple[str, int]:
        ok, pid = _item_has_existing_original(
            code, by_code.get(code), external_nodes, precheck_info
        )
        return ("part", pid) if ok else ("", 0)

    # First identify confirmed placement for each non-existing prechecked item.
    placements: dict[str, dict[str, Any]] = {}
    resolving: set[str] = set()

    def _resolve_placement(code: str) -> dict[str, Any] | None:
        if code in placements:
            return placements[code]
        if code in resolving:
            return None
        item = by_code.get(code)
        if item is None:
            return None
        has_orig, _orig_id = _item_has_existing_original(
            code, item, external_nodes, precheck_info
        )
        if has_orig:
            return None
        if not _is_prechecked(code, item):
            return None

        resolving.add(code)
        try:
            kind = str(item.get("kind") or "")
            if kind == "process_doc":
                machine = drawing_bundle.normalize_code(item.get("machine"))
                if not machine:
                    return None
                m_exists, m_pid = _item_has_existing_original(
                    machine, by_code.get(machine), external_nodes, precheck_info
                )
                if m_exists:
                    placements[code] = {
                        "code": code,
                        "name": str(item.get("name") or "").strip(),
                        "anchor_kind": "part",
                        "anchor_code": machine,
                        "anchor_part_id": m_pid,
                        "parent_kind": "part",
                        "parent_key": machine,
                        "is_process_doc": True,
                    }
                    return placements[code]
                m_place = _resolve_placement(machine)
                if m_place is not None:
                    placements[code] = {
                        "code": code,
                        "name": str(item.get("name") or "").strip(),
                        "anchor_kind": m_place["anchor_kind"],
                        "anchor_code": m_place["anchor_code"],
                        "anchor_part_id": m_place["anchor_part_id"],
                        "anchor_folder": m_place.get("anchor_folder", ""),
                        "parent_kind": "planned_part",
                        "parent_key": machine,
                        "is_process_doc": True,
                    }
                    return placements[code]
                return None

            parent_code = own_parent_of.get(code, "")
            if parent_code:
                p_kind, p_pid = _existing_anchor(parent_code)
                if p_kind:
                    placements[code] = {
                        "code": code,
                        "name": str(item.get("name") or "").strip(),
                        "anchor_kind": "part",
                        "anchor_code": parent_code,
                        "anchor_part_id": p_pid,
                        "parent_kind": "part",
                        "parent_key": parent_code,
                    }
                    return placements[code]
                p_place = _resolve_placement(parent_code)
                if p_place is not None:
                    placements[code] = {
                        "code": code,
                        "name": str(item.get("name") or "").strip(),
                        "anchor_kind": p_place["anchor_kind"],
                        "anchor_code": p_place["anchor_code"],
                        "anchor_part_id": p_place["anchor_part_id"],
                        "anchor_folder": p_place.get("anchor_folder", ""),
                        "parent_kind": "planned_part",
                        "parent_key": parent_code,
                    }
                    return placements[code]

            planned_parent = drawing_bundle.normalize_code(
                item.get("planned_parent_code")
            )
            planned_parent_id = int(
                item.get("planned_parent_part_id") or 0
            )
            if planned_parent and planned_parent_id > 0:
                placements[code] = {
                    "code": code,
                    "name": str(item.get("name") or "").strip(),
                    "anchor_kind": "part",
                    "anchor_code": planned_parent,
                    "anchor_part_id": planned_parent_id,
                    "anchor_name": str(
                        item.get("planned_parent_name") or ""
                    ).strip(),
                    "parent_kind": "part",
                    "parent_key": planned_parent,
                    "anchor_source": str(
                        item.get("planned_parent_source") or "precheck"
                    ),
                }
                return placements[code]

            if code.startswith("02."):
                prow = process_parent_map.get(code)
                if (
                    isinstance(prow, dict)
                    and not prow.get("blocked_reason")
                    and bool(prow.get("can_create_part"))
                ):
                    p_code = drawing_bundle.normalize_code(prow.get("parent_code"))
                    p_id = int(prow.get("parent_id") or 0)
                    if p_code and p_id > 0:
                        placements[code] = {
                            "code": code,
                            "name": str(item.get("name") or "").strip(),
                            "anchor_kind": "part",
                            "anchor_code": p_code,
                            "anchor_part_id": p_id,
                            "parent_kind": "part",
                            "parent_key": p_code,
                        }
                        return placements[code]

            if code.startswith("03.") and kind == "machine_drawing":
                mrow = machine_product_map.get(code)
                if isinstance(mrow, dict):
                    prod_exists = bool(mrow.get("exists"))
                    part_exists = bool(mrow.get("part_exists"))
                    folder_path = str(mrow.get("folder") or "").strip()
                    folder_exists = bool(mrow.get("folder_exists", False))
                    product_id = int(mrow.get("product_id") or 0)
                    if prod_exists and not part_exists and product_id > 0 and folder_path:
                        placements[code] = {
                            "code": code,
                            "name": str(item.get("name") or "").strip(),
                            "anchor_kind": "product",
                            "anchor_code": code,
                            "anchor_part_id": product_id,
                            "anchor_folder": folder_path,
                            "parent_kind": "product",
                            "parent_key": design_tree.product_node_id(product_id, folder_path),
                        }
                        return placements[code]
                    if (not prod_exists) and folder_exists and folder_path:
                        placements[code] = {
                            "code": code,
                            "name": str(item.get("name") or "").strip(),
                            "anchor_kind": "folder",
                            "anchor_code": "",
                            "anchor_part_id": 0,
                            "anchor_folder": folder_path,
                            "parent_kind": "folder",
                            "parent_key": folder_path,
                            "creates_product": True,
                            "product_name": str(
                                mrow.get("requested_name")
                                or item.get("series_product_name")
                                or ""
                            ).strip(),
                        }
                        return placements[code]
                else:
                    folder_path = str(item.get("series_product_folder") or "").strip()
                    prod_exists = bool(item.get("series_product_exists"))
                    part_exists = bool(item.get("series_product_part_exists"))
                    folder_exists = bool(item.get("series_product_folder_exists"))
                    if prod_exists and not part_exists:
                        placements[code] = {
                            "code": code,
                            "name": str(item.get("name") or "").strip(),
                            "anchor_kind": "product",
                            "anchor_code": code,
                            "anchor_part_id": 0,
                            "anchor_folder": folder_path,
                            "parent_kind": "product",
                            "parent_key": code,
                        }
                        return placements[code]
                    if (not prod_exists) and folder_exists and folder_path:
                        placements[code] = {
                            "code": code,
                            "name": str(item.get("name") or "").strip(),
                            "anchor_kind": "folder",
                            "anchor_code": "",
                            "anchor_part_id": 0,
                            "anchor_folder": folder_path,
                            "parent_kind": "folder",
                            "parent_key": folder_path,
                            "creates_product": True,
                            "product_name": str(item.get("series_product_name") or "").strip(),
                        }
                        return placements[code]
            return None
        finally:
            resolving.discard(code)

    for code in by_code:
        _resolve_placement(code)

    change_type_by_code: dict[str, str] = {}
    change_node_id_by_code: dict[str, str] = {}
    document_overlays_by_parent: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def _change_type(
        code: str,
        item: dict,
        has_original: bool,
        place: dict[str, Any] | None,
    ) -> str:
        kind = str(item.get("kind") or "")
        state = document_states.get(code)
        state = state if isinstance(state, dict) else {}
        matched = bool(state.get("matching_document_id"))
        if kind == "process_doc":
            machine = drawing_bundle.normalize_code(item.get("machine"))
            host_exists, _host_pid = _item_has_existing_original(
                machine,
                by_code.get(machine),
                external_nodes,
                precheck_info,
            )
            if matched:
                return "工艺文档升版"
            if host_exists or machine in placements or bool(state.get("known")):
                return "工艺文档新增"
            return ""
        if has_original:
            if matched:
                return "图纸升版"
            if "known" in state:
                return "图纸新增" if state.get("host_has_documents") else "新增"
            # Older callers did not persist document state. Keep the previous
            # conservative upgrade label instead of claiming a new Drawing.
            return "图纸升版"
        if place is not None:
            return "新增"
        return ""

    for code, item in by_code.items():
        kind = str(item.get("kind") or "")
        has_original, _part_id = _item_has_existing_original(
            code, item, external_nodes, precheck_info
        )
        place = placements.get(code)
        change_type = _change_type(code, item, has_original, place)
        if not change_type:
            continue
        change_type_by_code[code] = change_type
        if kind != "process_doc" and place is not None and not has_original:
            change_node_id_by_code[code] = planned_node_id(code)
            continue

        if kind == "process_doc":
            host_code = drawing_bundle.normalize_code(item.get("machine"))
        else:
            host_code = code
        if not host_code:
            continue
        host_exists, _host_pid = _item_has_existing_original(
            host_code,
            by_code.get(host_code),
            external_nodes,
            precheck_info,
        )
        if host_code in placements:
            parent_kind, parent_key = "planned_part", host_code
        elif host_exists:
            parent_kind, parent_key = "part", host_code
        else:
            continue
        node_id = document_change_node_id(code)
        change_node_id_by_code[code] = node_id
        row = {
            "node_id": node_id,
            "kind": "document",
            "identity": code,
            "name": str(item.get("name") or "").strip(),
            "reference": False,
            "planned": True,
            "change_type": change_type,
            "document_overlay": True,
            "children_state": "complete",
            "children_total": 0,
            "data": {
                "planned": True,
                "document_overlay": True,
                "change_type": change_type,
                "code": code,
            },
        }
        document_overlays_by_parent.setdefault(
            (parent_kind, parent_key), []
        ).append(row)

    children_by_parent_kind: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for code, place in placements.items():
        if place.get("is_process_doc"):
            # Process documents are not separate part tree children, but keep them in
            # placements so selecting one locates its host part/planned part.
            continue
        p_kind = str(place["parent_kind"])
        p_key = str(place["parent_key"])
        bucket_key = (
            p_kind,
            p_key.casefold() if p_kind == "folder" else p_key,
        )
        node_kind = "product" if place.get("creates_product") else "part"
        row_data = {
            "node_id": planned_node_id(code),
            "kind": node_kind,
            "identity": code,
            "name": (
                place.get("product_name") or place.get("name") or ""
                if place.get("creates_product")
                else place.get("name") or ""
            ),
            "reference": False,
            "planned": True,
            "change_type": change_type_by_code.get(code, "新增"),
            "creates_product": bool(place.get("creates_product")),
            "children_state": "complete",
            "children_total": 0,
            "data": {"planned": True, "code": code},
        }
        children_by_parent_kind.setdefault(bucket_key, []).append(row_data)

    return {
        "placements": placements,
        "children_by_parent": children_by_parent_kind,
        "document_overlays_by_parent": document_overlays_by_parent,
        "change_types": change_type_by_code,
        "change_node_id_by_code": change_node_id_by_code,
    }


def _precheck_machine_hint(
    code: str,
    item: dict[str, Any] | None,
    precheck_info: dict[str, Any] | None,
) -> dict[str, Any]:
    info = precheck_info if isinstance(precheck_info, dict) else {}
    norm = drawing_bundle.normalize_code(code)
    hints: dict[str, Any] = {}
    if isinstance(item, dict) and str(item.get("name") or "").strip():
        hints["name"] = str(item.get("name") or "").strip()
    for row in info.get("machine_products") or ():
        if (
            isinstance(row, dict)
            and drawing_bundle.normalize_code(row.get("code")) == norm
            and bool(row.get("exists"))
        ):
            pid = int(row.get("product_id") or 0)
            folder = str(row.get("folder") or "").strip()
            if pid > 0:
                hints["product_id"] = pid
            if folder:
                hints["folder_path"] = folder
            if str(row.get("identity") or "").strip():
                hints["product_identity"] = str(row.get("identity") or "").strip()
            if str(row.get("product_name") or row.get("requested_name") or "").strip():
                hints["product_name"] = str(
                    row.get("product_name") or row.get("requested_name") or ""
                ).strip()
            break
    return hints


def resolve_upload_tree_target(
    selected_code: str,
    items: list[dict],
    relations: list[dict],
    external_nodes: dict[str, dict] | None = None,
    precheck_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify the selected upload row into existing_original, planned_new, or pending_precheck."""
    code = drawing_bundle.normalize_code(selected_code)
    if not code:
        return {"mode": "idle", "code": "", "intent": None, "hints": {}}

    by_code: dict[str, dict] = {}
    for item in items or ():
        c = drawing_bundle.normalize_code(item.get("code"))
        if c:
            by_code[c] = item
    item = by_code.get(code)
    kind = str((item or {}).get("kind") or drawing_bundle.infer_kind(code)[0] or "")

    borrow_targets: list[str] = []
    for rel in relations or ():
        if (
            drawing_bundle.normalize_code(rel.get("child_code")) == code
            and str(rel.get("link_type") or "borrow") == "borrow"
        ):
            p = drawing_bundle.normalize_code(rel.get("parent_code"))
            if p and p not in borrow_targets:
                borrow_targets.append(p)

    # Check if the item itself (or host part for process_doc) already exists in CAXA.
    lookup_code = code
    lookup_item = item
    if kind == "process_doc":
        machine = drawing_bundle.normalize_code((item or {}).get("machine")) or (
            code[1:] if len(code) > 1 else ""
        )
        if machine:
            lookup_code = machine
            lookup_item = by_code.get(machine) or item

    has_orig, part_id = _item_has_existing_original(
        lookup_code, lookup_item, external_nodes, precheck_info
    )
    planned = collect_planned_tree_nodes(
        items, relations, external_nodes, precheck_info
    )
    change_node_id = str(
        planned.get("change_node_id_by_code", {}).get(code) or ""
    )
    change_type = str(
        planned.get("change_types", {}).get(code) or ""
    )
    if has_orig:
        hints = _precheck_machine_hint(lookup_code, lookup_item, precheck_info)
        hints["identity"] = lookup_code
        if part_id > 0:
            hints["part_id"] = part_id
        return {
            "mode": "existing_original",
            "code": code,
            "locate_kind": "part",
            "locate_code": lookup_code,
            "locate_part_id": part_id,
            "intent": PathIntent.OWNER,
            "hints": hints,
            "change_node_id": change_node_id,
            "change_type": change_type,
            "borrow_targets": borrow_targets,
        }

    place = planned["placements"].get(code)
    if place is not None:
        anchor_kind = str(place["anchor_kind"])
        anchor_code = str(place.get("anchor_code") or "")
        anchor_part_id = int(place.get("anchor_part_id") or 0)
        anchor_folder = str(place.get("anchor_folder") or "")
        if anchor_kind == "folder":
            intent = PathIntent.FOLDER
            hints = {"folder_path": anchor_folder}
        elif anchor_kind == "product":
            intent = PathIntent.PRODUCT
            hints = {
                "product_id": anchor_part_id,
                "folder_path": anchor_folder,
                "product_identity": anchor_code,
                "product_name": str(place.get("product_name") or "").strip(),
            }
        else:
            intent = PathIntent.OWNER
            hints = {
                "identity": anchor_code,
                "part_id": anchor_part_id,
            }
            if anchor_folder:
                hints["folder_path"] = anchor_folder
        return {
            "mode": "planned_new",
            "code": code,
            "planned_node_id": change_node_id or planned_node_id(code),
            "change_node_id": change_node_id,
            "change_type": change_type,
            "anchor_kind": anchor_kind,
            "anchor_code": anchor_code,
            "anchor_part_id": anchor_part_id,
            "anchor_folder": anchor_folder,
            "parent_key": str(place.get("parent_key") or ""),
            "intent": intent,
            "hints": hints,
            "borrow_targets": borrow_targets,
        }

    return {
        "mode": "pending_precheck",
        "code": code,
        "intent": None,
        "hints": {},
        "borrow_targets": borrow_targets,
    }


def build_upload_anchor_requests(
    precheck_info: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build live-verification requests for existing precheck anchors."""
    info = precheck_info if isinstance(precheck_info, dict) else {}
    requests: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(
        *,
        label: str,
        part_id: int = 0,
        product_id: int = 0,
        folder_path: str = "",
        identity: str = "",
    ) -> None:
        pid = int(part_id or 0)
        prod_id = int(product_id or 0)
        folder = str(folder_path or "").strip()
        expected = drawing_bundle.normalize_code(identity)
        if pid <= 0 and prod_id <= 0 and not folder:
            return
        if pid > 0:
            for existing in requests:
                if int(existing.get("part_id") or 0) != pid:
                    continue
                if prod_id > 0 and not int(existing.get("product_id") or 0):
                    existing["product_id"] = prod_id
                if folder and not str(existing.get("folder_path") or ""):
                    existing["folder_path"] = folder
                if expected and not str(existing.get("expected_identity") or ""):
                    existing["expected_identity"] = expected
                return
        key = (pid, prod_id, folder.casefold(), expected.casefold())
        if key in seen:
            return
        seen.add(key)
        requests.append(
            {
                "label": label or expected or folder or str(pid or prod_id),
                "part_id": pid,
                "product_id": prod_id,
                "folder_path": folder,
                "expected_identity": expected,
            }
        )

    for row in info.get("machine_products") or ():
        if not isinstance(row, dict):
            continue
        code = drawing_bundle.normalize_code(
            row.get("code") or row.get("identity")
        )
        folder = str(row.get("folder") or row.get("folder_path") or "").strip()
        part_id = int(row.get("part_id") or 0)
        product_id = int(row.get("product_id") or 0)
        if bool(row.get("part_exists")) and part_id > 0:
            add(
                label=code,
                part_id=part_id,
                product_id=product_id,
                folder_path=folder,
                identity=code,
            )
        elif bool(row.get("product_exists")) and product_id > 0:
            add(
                label=code,
                product_id=product_id,
                folder_path=folder,
                identity=code,
            )
        elif bool(row.get("folder_exists")) and folder:
            add(label=folder, folder_path=folder)

    for row in info.get("existing_original_items") or ():
        if not isinstance(row, dict):
            continue
        code = drawing_bundle.normalize_code(row.get("code"))
        add(
            label=code,
            part_id=int(row.get("part_id") or 0),
            identity=code,
        )
    return requests


class UploadDesignTreePanel(QFrame):
    """Collapsible right-hand read-only CAXA design tree docked inside QtUploadPage."""

    collapseRequested = Signal()
    addExternalNodesRequested = Signal(list)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        settings_provider: Callable[[], dict[str, Any]] | None = None,
        service_factory: Callable[[], CaxaQueryService] = CaxaQueryService,
    ):
        super().__init__(parent)
        self.setObjectName("CardPanel")
        self.setMinimumWidth(280)

        self._settings_provider = settings_provider
        self._service_factory = service_factory
        self._service: CaxaQueryService | None = None
        self._closed = False

        self._cache: design_tree.DesignTreeCache | None = None
        self._cache_path: Path | None = None
        self._cache_account_key: str = ""
        self._resolver: PartContextResolver | None = None
        self._loader: DesignTreeLoader | None = None
        self._locator: DesignTreeLocator | None = None
        self._nodes: dict[str, QTreeWidgetItem] = {}
        self._planned_items_by_id: dict[str, QTreeWidgetItem] = {}
        self._design_brushes: dict[str, QBrush] = {}
        self._design_fonts: dict[str, QFont] = {}
        self._syncing = False
        self._loading = False
        self._sync_request = 0
        self._child_request = 0
        self._locate_request = 0
        self._active_locate_token: CancellationToken | None = None
        self._active_child_token: CancellationToken | None = None
        self._active_sync_token: CancellationToken | None = None
        self._preconnect_key: tuple[str, int, str, str] | None = None
        self._sort_mode = "ascii_asc"

        self._plan_items: list[dict] = []
        self._plan_relations: list[dict] = []
        self._plan_external: dict[str, dict] = {}
        self._plan_precheck_info: dict[str, Any] | None = None
        self._planned_model: dict[str, Any] = {
            "placements": {},
            "children_by_parent": {},
            "document_overlays_by_parent": {},
            "change_types": {},
            "change_node_id_by_code": {},
        }
        self._borrow_buttons: list[QPushButton] = []

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        self.title_label = QLabel("CAXA 设计树", self)
        self.title_label.setObjectName("SectionLabel")
        header_row.addWidget(self.title_label)
        header_row.addStretch(1)

        self.refresh_button = QPushButton("刷新目录", self)
        self.refresh_button.setProperty("mini", "true")
        self.refresh_button.setToolTip("从 CAXA 刷新设计树产品目录（只读）")
        self.refresh_button.clicked.connect(
            lambda _checked=False: self.refresh_tree(force=True)
        )
        header_row.addWidget(self.refresh_button)

        self.collapse_button = QPushButton("收起", self)
        self.collapse_button.setProperty("mini", "true")
        self.collapse_button.setToolTip("收起右侧设计树")
        self.collapse_button.clicked.connect(
            lambda _checked=False: self.collapseRequested.emit()
        )
        header_row.addWidget(self.collapse_button)
        layout.addLayout(header_row)

        self.locate_bar = QFrame(self)
        self.locate_bar.setObjectName("CardPanel")
        locate_layout = QVBoxLayout(self.locate_bar)
        locate_layout.setContentsMargins(8, 6, 8, 6)
        locate_layout.setSpacing(4)

        self.locate_status_label = QLabel("点击左侧上传清单对象以同步定位", self.locate_bar)
        self.locate_status_label.setObjectName("MutedLabel")
        self.locate_status_label.setWordWrap(True)
        locate_layout.addWidget(self.locate_status_label)

        self.borrow_links_widget = QWidget(self.locate_bar)
        self.borrow_links_layout = QHBoxLayout(self.borrow_links_widget)
        self.borrow_links_layout.setContentsMargins(0, 0, 0, 0)
        self.borrow_links_layout.setSpacing(6)
        self.borrow_links_layout.addStretch(1)
        self.borrow_links_widget.hide()
        locate_layout.addWidget(self.borrow_links_widget)
        layout.addWidget(self.locate_bar)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("搜索 CAXA 图号或名称")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self._start_search)
        self.search_edit.textEdited.connect(self._search_text_edited)
        search_row.addWidget(self.search_edit, 1)
        self.search_button = QPushButton("搜索", self)
        self.search_button.setProperty("mini", "true")
        self.search_button.clicked.connect(self._start_search)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        self.design_tree = QTreeWidget(self)
        self.design_tree.setColumnCount(2)
        self.design_tree.setHeaderLabels(["对象", "类型"])
        self.design_tree.setAlternatingRowColors(True)
        self.design_tree.setUniformRowHeights(True)
        self.design_tree.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.design_tree.header().setStretchLastSection(False)
        self.design_tree.setColumnWidth(0, 230)
        self.design_tree.setColumnWidth(1, 90)
        self.design_tree.itemExpanded.connect(self._on_item_expanded)
        self.design_tree.itemClicked.connect(self._on_item_clicked)
        self.design_tree.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.design_tree, 1)

        self.status_label = QLabel("只读设计树已就绪", self)
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

    # ------------------------------------------------------------------
    # Service & Cache Management
    # ------------------------------------------------------------------

    def _service_instance(self) -> CaxaQueryService:
        if self._service is None:
            self._service = self._service_factory()
        return self._service

    def _query_settings(self) -> dict[str, Any]:
        if not callable(self._settings_provider):
            raise QueryServiceError("未提供 CAXA 连接配置")
        raw = self._settings_provider() or {}
        ip = str(raw.get("server_ip") or raw.get("ip") or "").strip()
        port_raw = str(raw.get("server_port") or raw.get("port") or "").strip()
        user = str(raw.get("user") or "").strip()
        password = str(raw.get("password") or "")
        if not ip:
            raise QueryServiceError("请先在上传页填写 CAXA 服务器地址")
        if not port_raw or not port_raw.isdigit() or int(port_raw) <= 0:
            raise QueryServiceError("CAXA 端口无效")
        if ip != "offline-fixture" and not user:
            raise QueryServiceError("请先填写 CAXA 登录用户名")
        return {
            "server_ip": ip,
            "server_port": int(port_raw),
            "user": user,
            "password": password,
            **({"fixture_root": raw["fixture_root"]} if raw.get("fixture_root") else {}),
        }

    def ensure_initialized(self, *, sync_if_stale: bool = False) -> bool:
        try:
            settings = self._query_settings()
        except QueryServiceError as exc:
            self.status_label.setText(str(exc))
            return False
        self._ensure_cache(settings)
        if sync_if_stale and self._cache is not None and self._cache.is_stale():
            self.refresh_tree(force=True)
        else:
            self.warm_connection(settings)
        return True

    def warm_connection(self, settings: dict[str, Any] | None = None) -> None:
        """Start the read-only helper session before the first expand/select."""
        if self._closed:
            return
        try:
            cfg = settings if settings is not None else self._query_settings()
        except QueryServiceError:
            return
        key = (
            str(cfg.get("server_ip") or ""),
            int(cfg.get("server_port") or 0),
            str(cfg.get("user") or ""),
            str(cfg.get("password") or ""),
        )
        if key == self._preconnect_key:
            return
        self._preconnect_key = key

        def worker():
            service = self._service_instance()
            service.connect(cfg)
            service.product_folders_read(
                priority=RequestPriority.BACKGROUND
            )
            return key

        def done(result):
            if self._closed or result != self._preconnect_key:
                return

        def error(_exc):
            if self._closed or key != self._preconnect_key:
                return
            self._preconnect_key = None

        run_in_daemon(
            worker,
            on_result=done,
            on_error=error,
            parent=self,
            name="caxa-upload-tree-preconnect",
        )

    def apply_precheck_info(self, info: dict[str, Any] | None) -> dict[str, int]:
        """Seed confirmed machine nodes and warm the helper after precheck."""
        if self._closed or not isinstance(info, dict):
            return {"folders": 0, "products": 0, "parts": 0}
        try:
            settings = self._query_settings()
        except QueryServiceError:
            return {"folders": 0, "products": 0, "parts": 0}
        self._ensure_cache(settings)
        cache = self._cache
        if cache is None:
            return {"folders": 0, "products": 0, "parts": 0}
        seeded = cache.merge_precheck_machine_nodes(
            info.get("machine_products") or ()
        )
        if any(int(value or 0) > 0 for value in seeded.values()):
            self._render_tree(preserve_expanded=True)
        self.warm_connection(settings)
        return seeded

    def _ensure_cache(self, settings: dict[str, Any]) -> None:
        target = design_tree.account_cache_path(settings)
        account_key = canonical_account_key(settings)
        if (
            self._cache is not None
            and self._cache_path == target
            and self._cache_account_key == account_key
        ):
            return
        self._cancel_locate_requests()
        if self._active_child_token is not None:
            self._active_child_token.cancel()
            self._active_child_token = None
        if self._active_sync_token is not None:
            self._active_sync_token.cancel()
            self._active_sync_token = None
        self._cache = design_tree.DesignTreeCache(target, account_key=account_key)
        self._cache_path = target
        self._cache_account_key = account_key
        self._resolver = None
        self._loader = None
        self._locator = None
        self._render_tree(preserve_expanded=False)

    def _ensure_pipeline(
        self, settings: dict[str, Any]
    ) -> tuple[PartContextResolver, DesignTreeLoader, DesignTreeLocator]:
        self._ensure_cache(settings)
        service = self._service_instance()
        cache = self._cache
        if cache is None:
            raise QueryServiceError("设计树缓存初始化失败")
        if self._resolver is None or self._resolver.port is not service:
            self._resolver = PartContextResolver(service)
        if (
            self._loader is None
            or self._loader.port is not service
            or self._loader.store is not cache
        ):
            self._loader = DesignTreeLoader(service, cache)
        if (
            self._locator is None
            or self._locator.resolver is not self._resolver
            or self._locator.loader is not self._loader
            or self._locator.store is not cache
        ):
            self._locator = DesignTreeLocator(
                self._resolver, self._loader, cache
            )
        return self._resolver, self._loader, self._locator

    def _new_locate_token(self) -> CancellationToken:
        if self._active_locate_token is not None:
            self._active_locate_token.cancel()
        token = CancellationToken()
        self._active_locate_token = token
        self._locate_request += 1
        return token

    def _cancel_locate_requests(self) -> None:
        if self._active_locate_token is not None:
            self._active_locate_token.cancel()
            self._active_locate_token = None
        self._locate_request += 1

    # ------------------------------------------------------------------
    # Styling & Tree Item Construction
    # ------------------------------------------------------------------

    def _ensure_brushes_and_fonts(self) -> None:
        if not self._design_brushes:
            self._design_brushes = {
                "folder": QBrush(QColor(PALETTE["tree_folder"])),
                "product": QBrush(QColor(PALETTE["tree_product"])),
                "part": QBrush(QColor(PALETTE["tree_part"])),
                "borrow": QBrush(QColor(PALETTE["tree_borrow"])),
                "cycle": QBrush(QColor(PALETTE["tree_cycle"])),
                "muted": QBrush(QColor(PALETTE["tree_muted"])),
                "planned_fg": QBrush(QColor(PALETTE["planned_node_fg"])),
                "planned_bg": QBrush(QColor(PALETTE["planned_node_bg"])),
            }
        if not self._design_fonts:
            base = self.design_tree.font()
            bold = QFont(base)
            bold.setBold(True)
            self._design_fonts = {"regular": base, "bold": bold}

    @staticmethod
    def _row_label(row: dict[str, Any]) -> str:
        kind = str(row.get("kind") or "")
        name = str(row.get("name") or "").strip()
        ident = str(row.get("identity") or "").strip()
        if row.get("planned"):
            base = ("%s %s" % (ident, name)).strip() if ident else (name or "未知对象")
            change_type = str(row.get("change_type") or "新增").strip()
            return "【%s】 %s" % (change_type, base)
        if kind == "root":
            return name or design_tree.ROOT_NODE_LABEL
        if kind == "folder":
            return name or ident
        return ("%s %s" % (ident, name)).strip() if ident else name

    @staticmethod
    def _type_label(row: dict[str, Any], *, cycle: bool = False) -> str:
        if row.get("planned"):
            change_type = str(row.get("change_type") or "新增").strip()
            return (
                "%s（产品）" % change_type
                if row.get("creates_product")
                else change_type
            )
        kind = str(row.get("kind") or "")
        if cycle:
            return "循环引用"
        if kind == "root":
            return ""
        if kind == "folder":
            return "目录"
        if kind == "product":
            return "产品"
        return "借用" if row.get("reference") else "归属"

    def _style_item(
        self, item: QTreeWidgetItem, row: dict[str, Any], *, cycle: bool = False
    ) -> None:
        self._ensure_brushes_and_fonts()
        if row.get("planned"):
            fg = self._design_brushes["planned_fg"]
            bg = self._design_brushes["planned_bg"]
            font = self._design_fonts["bold"]
            item.setForeground(0, fg)
            item.setForeground(1, fg)
            item.setBackground(0, bg)
            item.setBackground(1, bg)
            item.setFont(0, font)
            item.setFont(1, font)
            return

        kind = str(row.get("kind") or "")
        if cycle:
            brush_key = "cycle"
        elif kind == "part" and row.get("reference"):
            brush_key = "borrow"
        else:
            brush_key = kind
        brush = self._design_brushes.get(brush_key)
        if brush is not None:
            item.setForeground(0, brush)
            item.setForeground(1, brush)
        item.setBackground(0, QBrush())
        item.setBackground(1, QBrush())
        font = (
            self._design_fonts["bold"]
            if kind == "product"
            else self._design_fonts["regular"]
        )
        item.setFont(0, font)
        item.setFont(1, font)

    @staticmethod
    def _has_ancestor_part_id(
        parent: QTreeWidgetItem | None, part_id: int
    ) -> bool:
        if parent is None or part_id <= 0:
            return False
        cur = parent
        while cur is not None:
            prow = cur.data(0, Qt.ItemDataRole.UserRole)
            if (
                isinstance(prow, dict)
                and not prow.get("planned")
                and prow.get("kind") == "part"
                and int(prow.get("object_id") or 0) == part_id
            ):
                return True
            cur = cur.parent()
        return False

    def _clear_children(self, item: QTreeWidgetItem) -> None:
        def _drop(node: QTreeWidgetItem) -> None:
            for idx in range(node.childCount()):
                child = node.child(idx)
                crow = child.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(crow, dict):
                    nid = str(crow.get("node_id") or "")
                    if crow.get("planned"):
                        if nid and self._planned_items_by_id.get(nid) is child:
                            self._planned_items_by_id.pop(nid, None)
                    elif nid and self._nodes.get(nid) is child:
                        self._nodes.pop(nid, None)
                _drop(child)

        _drop(item)
        item.takeChildren()

    def _add_placeholder(self, parent: QTreeWidgetItem, text: str = "展开以读取…") -> None:
        self._ensure_brushes_and_fonts()
        ph = QTreeWidgetItem(parent, [text, ""])
        ph.setData(0, Qt.ItemDataRole.UserRole, {"placeholder": True})
        ph.setForeground(0, self._design_brushes["muted"])

    def _add_load_more(
        self,
        parent: QTreeWidgetItem,
        *,
        node_id: str,
        part_id: int,
        next_offset: int,
        total_count: int,
        row: dict[str, Any],
    ) -> None:
        self._ensure_brushes_and_fonts()
        label = (
            "加载更多子项…（已加载 %d / %d，点击继续）" % (next_offset, total_count)
            if total_count > 0
            else "加载更多子项…（已加载 %d 项，点击继续）" % next_offset
        )
        sentinel = QTreeWidgetItem(parent, [label, "更多"])
        sentinel.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {
                "load_more": True,
                "node_id": node_id,
                "part_id": part_id,
                "next_offset": next_offset,
                "row": row,
            },
        )
        sentinel.setForeground(0, self._design_brushes["product"])
        sentinel.setForeground(1, self._design_brushes["muted"])

    def _remove_load_more(self, item: QTreeWidgetItem) -> None:
        for idx in range(item.childCount() - 1, -1, -1):
            child = item.child(idx)
            crow = child.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(crow, dict) and crow.get("load_more"):
                item.takeChild(idx)

    def _item_for_row(
        self,
        row: dict[str, Any],
        parent: QTreeWidgetItem | None,
    ) -> QTreeWidgetItem:
        kind = str(row.get("kind") or "")
        part_id = int(row.get("object_id") or 0)
        is_cycle = (
            not row.get("planned")
            and kind == "part"
            and part_id > 0
            and self._has_ancestor_part_id(parent, part_id)
        )
        stored = dict(row)
        if is_cycle:
            stored["cycle"] = True
        nid = str(stored.get("node_id") or "")
        item = (
            QTreeWidgetItem(parent)
            if parent is not None
            else QTreeWidgetItem(self.design_tree)
        )
        item.setText(0, self._row_label(stored))
        item.setText(1, self._type_label(stored, cycle=is_cycle))
        item.setData(0, Qt.ItemDataRole.UserRole, stored)
        self._style_item(item, stored, cycle=is_cycle)

        if stored.get("planned"):
            if nid:
                self._planned_items_by_id[nid] = item
            return item

        if nid:
            self._nodes[nid] = item
        if is_cycle or kind == "root":
            return item

        children_state = str(stored.get("children_state") or "unknown")
        children_total = int(stored.get("children_total") or 0)
        should_hint = (
            children_total > 0
            if children_state == "complete"
            else kind in ("folder", "product", "part")
        )
        if should_hint:
            self._add_placeholder(item)
        return item

    def _mount_children(
        self, parent_item: QTreeWidgetItem, children: list[dict[str, Any]]
    ) -> None:
        ordered = design_tree.sort_design_rows(children, self._sort_mode)
        self.design_tree.setUpdatesEnabled(False)
        try:
            self._clear_children(parent_item)
            for child in ordered:
                self._item_for_row(child, parent_item)
            self._attach_planned_children_to_parent(parent_item)
        finally:
            self.design_tree.setUpdatesEnabled(True)

    def _load_cached_children(
        self, item: QTreeWidgetItem, *, allow_partial: bool = False
    ) -> bool:
        cache = self._cache
        if cache is None:
            return False
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("cycle") or row.get("planned"):
            return False
        node_id = str(row.get("node_id") or "")
        kind = str(row.get("kind") or "")
        children_state = str(row.get("children_state") or "unknown")
        if kind in ("product", "part") and children_state == "partial" and not allow_partial:
            return False
        with cache.batch():
            children = cache.children(node_id)
        if not children and children_state != "complete":
            return False
        self._mount_children(item, children)
        if kind == "part" and children_state == "partial":
            self._add_load_more(
                item,
                node_id=node_id,
                part_id=int(row.get("object_id") or 0),
                next_offset=len(children),
                total_count=int(row.get("children_total") or 0),
                row=row,
            )
        return True

    def _collect_expanded_ids(self) -> list[str]:
        expanded = []
        for nid, item in list(self._nodes.items()):
            try:
                if item.isExpanded():
                    expanded.append(nid)
            except RuntimeError:
                continue
        return expanded

    def _render_tree(self, *, preserve_expanded: bool = False) -> None:
        cache = self._cache
        expanded_ids = self._collect_expanded_ids() if preserve_expanded else []
        self.design_tree.blockSignals(True)
        self.design_tree.setUpdatesEnabled(False)
        try:
            self.design_tree.clear()
            self._nodes.clear()
            self._planned_items_by_id.clear()
            if cache is None:
                return
            with cache.batch():
                rows = cache.children(None)
                if not rows:
                    rows = [
                        {
                            "node_id": design_tree.ROOT_NODE_ID,
                            "parent_id": None,
                            "kind": "root",
                            "name": design_tree.ROOT_NODE_LABEL,
                            "identity": "",
                            "reference": False,
                            "children_state": "unknown",
                            "children_total": 0,
                            "data": {"kind": "root"},
                        }
                    ]
                for row in rows:
                    item = self._item_for_row(row, None)
                    if row.get("kind") == "root":
                        item.setExpanded(True)
                        self._load_cached_children(item)
                for nid in expanded_ids:
                    if nid == design_tree.ROOT_NODE_ID:
                        continue
                    node_item = self._nodes.get(nid)
                    if node_item is not None and self._load_cached_children(
                        node_item, allow_partial=True
                    ):
                        node_item.setExpanded(True)
        finally:
            self.design_tree.setUpdatesEnabled(True)
            self.design_tree.blockSignals(False)
        self._apply_planned_overlay()

    # ------------------------------------------------------------------
    # Planned Change Overlay
    # ------------------------------------------------------------------

    def sync_planned_nodes(
        self,
        items: list[dict],
        relations: list[dict],
        external_nodes: dict[str, dict] | None = None,
        precheck_info: dict[str, Any] | None = None,
    ) -> None:
        """Refresh synthetic change nodes without collapsing expanded branches."""
        self._plan_items = list(items or ())
        self._plan_relations = list(relations or ())
        self._plan_external = dict(external_nodes or {})
        self._plan_precheck_info = (
            dict(precheck_info) if isinstance(precheck_info, dict) else None
        )
        self._planned_model = collect_planned_tree_nodes(
            self._plan_items,
            self._plan_relations,
            self._plan_external,
            self._plan_precheck_info,
        )
        self._apply_planned_overlay()

    def _remove_all_planned_items(self) -> None:
        for item in list(self._planned_items_by_id.values()):
            try:
                parent = item.parent()
                if parent is not None:
                    parent.removeChild(item)
                    if parent.childCount() == 0:
                        prow = parent.data(0, Qt.ItemDataRole.UserRole)
                        if (
                            isinstance(prow, dict)
                            and prow.get("kind") in ("folder", "product", "part")
                            and str(prow.get("children_state") or "unknown") != "complete"
                        ):
                            self._add_placeholder(parent)
                else:
                    idx = self.design_tree.indexOfTopLevelItem(item)
                    if idx >= 0:
                        self.design_tree.takeTopLevelItem(idx)
            except RuntimeError:
                continue
        self._planned_items_by_id.clear()

    def _attach_planned_subtree(
        self,
        planned_row: dict[str, Any],
        parent_item: QTreeWidgetItem,
    ) -> None:
        node_id = str(planned_row.get("node_id") or "")
        if node_id in self._planned_items_by_id:
            return
        # Replace lazy placeholder when parent is populated with a planned node.
        if parent_item.childCount() == 1:
            only = parent_item.child(0)
            orow = only.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(orow, dict) and orow.get("placeholder"):
                parent_item.takeChild(0)

        p_item = self._item_for_row(planned_row, parent_item)
        child_code = drawing_bundle.normalize_code(planned_row.get("identity"))
        if child_code:
            nested = self._planned_model.get("children_by_parent", {}).get(
                ("planned_part", child_code), []
            )
            for nrow in nested:
                self._attach_planned_subtree(nrow, p_item)
            self._attach_document_overlays(
                p_item, "planned_part", child_code
            )
            if nested:
                p_item.setExpanded(True)

    def _attach_document_overlays(
        self,
        parent_item: QTreeWidgetItem,
        parent_kind: str,
        parent_key: str,
    ) -> None:
        rows = (
            self._planned_model.get("document_overlays_by_parent", {})
            .get((parent_kind, parent_key), [])
        )
        for row in rows:
            node_id = str(row.get("node_id") or "")
            if node_id and node_id not in self._planned_items_by_id:
                self._item_for_row(row, parent_item)
        if rows:
            parent_item.setExpanded(True)

    def _attach_planned_children_to_parent(self, parent_item: QTreeWidgetItem) -> None:
        prow = parent_item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(prow, dict) or prow.get("planned") or prow.get("cycle"):
            return
        kind = str(prow.get("kind") or "")
        children_by_parent = self._planned_model.get("children_by_parent") or {}
        keys: list[tuple[str, str]] = []
        if kind == "folder":
            data = prow.get("data") or {}
            folder_path = design_tree._normalize_folder_path(
                data.get("path") or prow.get("name") or ""
            )
            if folder_path:
                keys.append(("folder", folder_path.casefold()))
        elif kind == "product":
            node_id = str(prow.get("node_id") or "")
            if node_id:
                keys.append(("product", node_id))
            ident = drawing_bundle.normalize_code(prow.get("identity"))
            if ident:
                keys.append(("product", ident))
        elif kind == "part":
            current = parent_item
            while current is not None:
                row = current.data(0, Qt.ItemDataRole.UserRole) or {}
                if row.get("reference"):
                    return
                current = current.parent()
            ident = drawing_bundle.normalize_code(prow.get("identity"))
            if ident:
                keys.append(("part", ident))
        for key in keys:
            for planned_row in children_by_parent.get(key) or []:
                self._attach_planned_subtree(planned_row, parent_item)
        if kind == "part":
            ident = drawing_bundle.normalize_code(prow.get("identity"))
            if ident:
                self._attach_document_overlays(
                    parent_item, "part", ident
                )

    def _apply_planned_overlay(self) -> None:
        self.design_tree.setUpdatesEnabled(False)
        try:
            self._remove_all_planned_items()
            for node_item in list(self._nodes.values()):
                try:
                    self._attach_planned_children_to_parent(node_item)
                except RuntimeError:
                    continue
        finally:
            self.design_tree.setUpdatesEnabled(True)

    # ------------------------------------------------------------------
    # Lazy Network Expansion & Sync Locate
    # ------------------------------------------------------------------

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if (
            not isinstance(row, dict)
            or row.get("placeholder")
            or row.get("load_more")
            or row.get("cycle")
            or row.get("planned")
        ):
            return
        kind = str(row.get("kind") or "")
        if kind == "folder":
            self._load_cached_children(item, allow_partial=True)
            nid = str(row.get("node_id") or "")
            if self._cache is not None and not self._cache.meta(
                "folder_products_loaded:" + nid
            ):
                self._load_network_children(item)
            return
        if self._load_cached_children(item):
            return
        if kind not in ("product", "part"):
            return
        if item.childCount() == 1:
            crow = item.child(0).data(0, Qt.ItemDataRole.UserRole)
            if not isinstance(crow, dict) or not crow.get("placeholder"):
                return
        self._load_network_children(item)

    def _on_item_clicked(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        if item is None:
            return
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or not row.get("load_more"):
            return
        if self._loading:
            return
        parent = item.parent()
        if parent is None:
            return
        self._remove_load_more(parent)
        self._load_network_children(parent)

    def _load_network_children(
        self,
        item: QTreeWidgetItem,
        *,
        select_node_id: str = "",
        select_planned_id: str = "",
        required_child_node_id: str = "",
        update_view: bool = True,
        after_complete: Callable[[], None] | None = None,
    ) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict) or row.get("cycle") or row.get("planned"):
            return
        try:
            settings = self._query_settings()
        except QueryServiceError as exc:
            self.status_label.setText(str(exc))
            return
        _resolver, loader, _locator = self._ensure_pipeline(settings)
        cache = self._cache
        cache_path = self._cache_path
        if cache is None:
            return

        node_id = str(row.get("node_id") or "")
        kind = str(row.get("kind") or "")
        part_id = int(row.get("object_id") or 0)
        if self._active_child_token is not None:
            self._active_child_token.cancel()
        token = CancellationToken()
        self._active_child_token = token
        self._child_request += 1
        request_id = self._child_request
        self._loading = True
        self.status_label.setText(
            "正在读取 %s 的子项…" % (row.get("identity") or row.get("name") or node_id)
        )

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            if kind == "folder":
                data = row.get("data") or {}
                folder_path = str(
                    data.get("path") or row.get("display_path") or row.get("name") or ""
                )
                res = loader.load_folder_products(
                    node_id,
                    folder_path,
                    token=token,
                    priority=RequestPriority.INTERACTIVE,
                )
            elif kind == "product":
                res = loader.load_product_roots(
                    node_id,
                    part_id,
                    token=token,
                    priority=RequestPriority.INTERACTIVE,
                )
            else:
                res = loader.load_part_children(
                    node_id,
                    part_id,
                    required_child_node_id=required_child_node_id,
                    token=token,
                    priority=RequestPriority.INTERACTIVE,
                )
            with cache.batch():
                updated_row = cache.node(node_id)
                cached_children = cache.children(node_id)
            return res, cached_children, updated_row

        def _done(payload):
            if (
                self._closed
                or request_id != self._child_request
                or cache_path != self._cache_path
                or token.is_cancelled
            ):
                return
            res, cached_children, updated_row = payload
            self._loading = False
            if res.state == ReadState.CANCELLED:
                self.status_label.setText("读取子项已取消")
                return
            current = self._nodes.get(node_id)
            if res.state in (ReadState.ERROR, ReadState.PARTIAL) or not res.complete:
                err_msg = "；".join([*res.errors, *res.warnings]) or "读取失败"
                if current is not None and updated_row is not None:
                    current.setData(0, Qt.ItemDataRole.UserRole, updated_row)
                    if cached_children and not self._has_real_children(current):
                        self._mount_children(current, cached_children)
                self.status_label.setText("读取设计树子项失败：%s" % err_msg)
                return
            if current is not None:
                if updated_row is not None:
                    current.setData(0, Qt.ItemDataRole.UserRole, updated_row)
                if required_child_node_id and not any(
                    str(child.get("node_id") or "") == required_child_node_id
                    for child in cached_children
                ):
                    self.status_label.setText(
                        "已定位目标，但父级直接子项中未找到该节点；保留路径骨架。"
                    )
                    return
                if update_view:
                    self._mount_children(current, cached_children)
                    current.setExpanded(True)
                    selected = (
                        self._planned_items_by_id.get(select_planned_id)
                        if select_planned_id
                        else None
                    )
                    if selected is None:
                        selected = self._nodes.get(select_node_id)
                    if selected is not None:
                        self.design_tree.setCurrentItem(selected)
                        self.design_tree.scrollToItem(
                            selected,
                            QAbstractItemView.ScrollHint.PositionAtCenter,
                        )
            if kind == "part":
                self.status_label.setText("已加载 %d 个直接子项。" % len(cached_children))
            else:
                self.status_label.setText("已缓存 %d 个子项。" % len(cached_children))
            if after_complete is not None:
                QTimer.singleShot(0, after_complete)

        def _error(exc):
            if (
                self._closed
                or request_id != self._child_request
                or cache_path != self._cache_path
                or token.is_cancelled
            ):
                return
            self._loading = False
            if isinstance(exc, QueryCancelledError) or getattr(exc, "cancelled", False):
                self.status_label.setText("读取子项已取消")
                return
            self.status_label.setText("读取设计树子项失败：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-upload-tree-children",
        )

    def refresh_tree(self, *, force: bool = True) -> None:
        if self._syncing:
            return
        try:
            settings = self._query_settings()
        except QueryServiceError as exc:
            self.status_label.setText(str(exc))
            return
        _resolver, loader, _locator = self._ensure_pipeline(settings)
        cache = self._cache
        cache_path = self._cache_path
        if cache is None:
            return
        if not force and not cache.is_stale():
            return
        if self._active_sync_token is not None:
            self._active_sync_token.cancel()
        token = CancellationToken()
        self._active_sync_token = token
        self._sync_request += 1
        req_id = self._sync_request
        self._syncing = True
        self.refresh_button.setEnabled(False)
        self.status_label.setText("正在后台刷新 CAXA 产品目录…")

        def _worker():
            service = self._service_instance()
            service.connect(settings)
            return loader.load_folders(
                force_refresh=force,
                token=token,
                priority=RequestPriority.INTERACTIVE,
            )

        def _done(res):
            if (
                self._closed
                or req_id != self._sync_request
                or cache_path != self._cache_path
                or token.is_cancelled
            ):
                return
            self._syncing = False
            self.refresh_button.setEnabled(True)
            if res.state == ReadState.CANCELLED:
                self.status_label.setText("刷新目录已取消")
                return
            if res.state == ReadState.ERROR or not res.is_usable():
                err_msg = "；".join([*res.errors, *res.warnings]) or "未知错误"
                self.status_label.setText("刷新目录失败，保留本地缓存：%s" % err_msg)
                return
            folder_count = len(res.value or ())
            self._render_tree(preserve_expanded=True)
            if res.state == ReadState.PARTIAL or not res.complete or res.errors:
                warn_msg = "；".join([*res.errors, *res.warnings])
                self.status_label.setText(
                    "目录缓存部分更新：%d 个目录（%s）" % (folder_count, warn_msg)
                )
            else:
                self.status_label.setText("目录缓存完成：%d 个目录。" % folder_count)

        def _error(exc):
            if (
                self._closed
                or req_id != self._sync_request
                or cache_path != self._cache_path
                or token.is_cancelled
            ):
                return
            self._syncing = False
            self.refresh_button.setEnabled(True)
            if isinstance(exc, QueryCancelledError) or getattr(exc, "cancelled", False):
                self.status_label.setText("刷新目录已取消")
                return
            self.status_label.setText("刷新目录失败，保留本地缓存：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-upload-tree-sync",
        )

    def sync_after_caxa_write(self, payload: dict[str, Any] | None = None) -> None:
        """Mark affected cached nodes stale after CAXA writes and refresh visible tree."""
        if self._closed:
            return
        info = payload if isinstance(payload, dict) else {}
        all_codes: list[str] = []
        for key in ("codes", "parent_codes"):
            for value in info.get(key) or []:
                norm = drawing_bundle.normalize_code(value)
                if norm and norm not in all_codes:
                    all_codes.append(norm)
        folder_paths = [
            str(p or "").strip()
            for p in (info.get("folder_paths") or [])
            if str(p or "").strip()
        ]
        if self._resolver is not None:
            self._resolver.invalidate()
        affected_ids: list[str] = []
        if self._cache is not None and (all_codes or folder_paths):
            try:
                affected_ids = self._cache.mark_stale_for_write(
                    part_identities=all_codes,
                    folder_paths=folder_paths,
                )
            except Exception:
                affected_ids = []
        if affected_ids:
            self._render_tree(preserve_expanded=True)
            if not self._syncing and not self._loading:
                for nid in affected_ids:
                    tree_item = self._nodes.get(nid)
                    if tree_item is not None and tree_item.isExpanded():
                        row = tree_item.data(0, Qt.ItemDataRole.UserRole)
                        if (
                            isinstance(row, dict)
                            and row.get("kind") in ("folder", "product", "part")
                            and not row.get("cycle")
                        ):
                            self._load_network_children(tree_item)
                            break
            self.status_label.setText(
                "已同步 CAXA 变更：%d 处设计树缓存已刷新/待更新。" % len(affected_ids)
            )

    def verify_upload_anchor(
        self,
        *,
        part_id: int = 0,
        expected_identity: str = "",
        product_id: int = 0,
        folder_path: str = "",
        hints: dict[str, Any] | None = None,
        token: CancellationToken | None = None,
    ) -> LocateResult:
        """Re-verify an upload anchor against the live CAXA session (never stale cache)."""
        try:
            settings = self._query_settings()
            _resolver, _loader, locator = self._ensure_pipeline(settings)
            service = self._service_instance()
            service.connect(settings)
        except QueryCancelledError:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.UPLOAD_ANCHOR,
                errors=("请求已取消",),
            )
        except QueryServiceError as exc:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.UPLOAD_ANCHOR,
                errors=(str(exc),),
            )
        return locator.locate(
            intent=PathIntent.UPLOAD_ANCHOR,
            part_id=int(part_id or 0),
            expected_identity=str(expected_identity or "").strip(),
            product_id=int(product_id or 0),
            folder_path=str(folder_path or "").strip(),
            hints=dict(hints or {}),
            prefer_cache=False,
            token=token,
            priority=RequestPriority.INTERACTIVE,
        )

    def prepare_upload_anchor_verification(
        self,
        settings: dict[str, Any],
        precheck_info: dict[str, Any] | None,
    ) -> tuple[
        CaxaQueryService,
        DesignTreeLocator,
        list[dict[str, Any]],
    ]:
        """Prepare thread-safe live anchor verification inputs on the UI thread."""
        _resolver, _loader, locator = self._ensure_pipeline(settings)
        return (
            self._service_instance(),
            locator,
            build_upload_anchor_requests(precheck_info),
        )

    @staticmethod
    def verify_upload_anchor_requests(
        service: CaxaQueryService,
        locator: DesignTreeLocator,
        requests: list[dict[str, Any]],
        *,
        token: CancellationToken | None = None,
    ) -> dict[str, Any]:
        """Verify prepared upload anchors; safe to call from a worker thread."""
        checked = 0
        errors: list[str] = []
        for request in requests:
            if token is not None and token.is_cancelled:
                return {
                    "ok": False,
                    "checked": checked,
                    "total": len(requests),
                    "errors": ["上传锚点复核已取消"],
                }
            result = locator.locate(
                intent=PathIntent.UPLOAD_ANCHOR,
                part_id=int(request.get("part_id") or 0),
                expected_identity=str(request.get("expected_identity") or ""),
                product_id=int(request.get("product_id") or 0),
                folder_path=str(request.get("folder_path") or ""),
                hints={},
                prefer_cache=False,
                token=token,
                priority=RequestPriority.INTERACTIVE,
            )
            checked += 1
            if result.state == PathState.RESOLVED:
                continue
            detail = "；".join([*result.errors, *result.warnings])
            errors.append(
                "%s：%s%s"
                % (
                    request.get("label") or "上传锚点",
                    result.state.value,
                    ("（%s）" % detail) if detail else "",
                )
            )
        return {
            "ok": not errors,
            "checked": checked,
            "total": len(requests),
            "errors": errors,
        }

    # ------------------------------------------------------------------
    # Path Expansion (Preserving Other Expanded Branches) & Sync Locate
    # ------------------------------------------------------------------

    @staticmethod
    def _has_real_children(item: QTreeWidgetItem) -> bool:
        for index in range(item.childCount()):
            row = item.child(index).data(0, Qt.ItemDataRole.UserRole)
            if isinstance(row, dict) and not any(
                row.get(flag) for flag in ("placeholder", "planned", "load_more")
            ):
                return True
        return False

    def _expand_node_preserving_others(
        self,
        node_id: str,
        *,
        select_planned_id: str = "",
    ) -> QTreeWidgetItem | None:
        """Expand ONLY the ancestors along ``node_id`` without collapsing other branches."""
        cache = self._cache
        if cache is None or not node_id:
            return None
        with cache.batch():
            path = cache.ancestor_path(node_id)
        if not path:
            return None
        if path[0].get("node_id") not in self._nodes:
            self._render_tree(preserve_expanded=True)

        def _item_for_row_with_overlay(
            row: dict[str, Any], parent_item: QTreeWidgetItem
        ) -> QTreeWidgetItem:
            item = self._item_for_row(row, parent_item)
            self._attach_planned_children_to_parent(parent_item)
            return item

        def _resolve_final_target() -> QTreeWidgetItem | None:
            if not select_planned_id:
                return self._nodes.get(node_id)
            target = self._planned_items_by_id.get(select_planned_id)
            if target is None:
                self._apply_planned_overlay()
                target = self._planned_items_by_id.get(select_planned_id)
            return target

        with cache.batch():
            target_item, _missing = expand_target_chain_preserving_others(
                tree=self.design_tree,
                ancestor_rows=path,
                target_node_id=node_id,
                nodes_map=self._nodes,
                has_real_children=self._has_real_children,
                load_cached_children=lambda item: self._load_cached_children(
                    item, allow_partial=True
                ),
                render_tree=lambda: self._render_tree(preserve_expanded=True),
                item_for_row=_item_for_row_with_overlay,
                on_parent_ready=self._attach_planned_children_to_parent,
                resolve_final_target=_resolve_final_target,
                expand_target_if_has_children=True,
                force_expand_target=bool(select_planned_id),
            )
        return target_item

    def _set_borrow_jump_targets(self, parent_codes: list[str]) -> None:
        while self.borrow_links_layout.count() > 0:
            item = self.borrow_links_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._borrow_buttons.clear()

        clean = [
            drawing_bundle.normalize_code(c)
            for c in parent_codes or ()
            if drawing_bundle.normalize_code(c)
        ]
        if not clean:
            self.borrow_links_widget.hide()
            return

        prefix = QLabel("本批同时借用到：", self.borrow_links_widget)
        prefix.setObjectName("MutedLabel")
        self.borrow_links_layout.addWidget(prefix)
        for pcode in clean:
            btn = QPushButton("计划借用到 %s" % pcode, self.borrow_links_widget)
            btn.setProperty("mini", "true")
            btn.setToolTip("在右侧设计树中跳转到计划借用目标父级 %s" % pcode)
            btn.clicked.connect(
                lambda _checked=False, target=pcode: self.jump_to_code(target)
            )
            self.borrow_links_layout.addWidget(btn)
            self._borrow_buttons.append(btn)
        self.borrow_links_layout.addStretch(1)
        self.borrow_links_widget.show()

    def jump_to_code(self, code: str) -> None:
        """Jump to a target code (live node or planned node) preserving expanded branches."""
        norm = drawing_bundle.normalize_code(code)
        if not norm:
            return
        self._locate_and_select(
            kind="part",
            code=norm,
            part_id=0,
            folder_path="",
            select_planned_id="",
            status_prefix="已跳转到借用目标父级：%s" % norm,
            intent=PathIntent.OWNER,
            hints={"identity": norm},
        )

    def locate_upload_target(
        self,
        selected_code: str,
        items: list[dict] | None = None,
        relations: list[dict] | None = None,
        external_nodes: dict[str, dict] | None = None,
        precheck_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Synchronize the right-hand design tree selection with the upload list selection."""
        if items is not None and relations is not None:
            self.sync_planned_nodes(
                items,
                relations,
                external_nodes if external_nodes is not None else self._plan_external,
                precheck_info if precheck_info is not None else self._plan_precheck_info,
            )
        target = resolve_upload_tree_target(
            selected_code,
            self._plan_items,
            self._plan_relations,
            self._plan_external,
            self._plan_precheck_info,
        )
        mode = target["mode"]
        if mode == "idle":
            self._cancel_locate_requests()
            self._set_borrow_jump_targets([])
            self.locate_status_label.setText("点击左侧上传清单对象以同步定位")
            return target

        self._set_borrow_jump_targets(target.get("borrow_targets") or [])
        if mode == "pending_precheck":
            self._cancel_locate_requests()
            self.locate_status_label.setText(
                "待预检定位：%s 尚未在 CAXA 确定位置，请先点击「规范并预检」"
                % target["code"]
            )
            return target

        if mode == "existing_original":
            change_type = str(target.get("change_type") or "").strip()
            hints = dict(target.get("hints") or {})
            self._locate_and_select(
                kind="part",
                code=target["locate_code"],
                part_id=int(target.get("locate_part_id") or 0),
                folder_path=str(hints.get("folder_path") or ""),
                select_planned_id=str(target.get("change_node_id") or ""),
                status_prefix=(
                    "%s：%s" % (change_type, target["code"])
                    if change_type
                    else "已定位现网原件：%s" % target["locate_code"]
                ),
                intent=target.get("intent") or PathIntent.OWNER,
                hints=hints,
            )
            return target

        # mode == "planned_new"
        anchor_kind = target["anchor_kind"]
        anchor_label = target.get("anchor_code") or target.get("anchor_folder") or ""
        self._locate_and_select(
            kind=anchor_kind,
            code=str(target.get("anchor_code") or ""),
            part_id=int(target.get("anchor_part_id") or 0),
            folder_path=str(target.get("anchor_folder") or ""),
            select_planned_id=str(
                target.get("change_node_id")
                or target.get("planned_node_id")
                or ""
            ),
            status_prefix="%s：%s（挂接于 %s）" % (
                target.get("change_type") or "计划变更",
                target["code"],
                anchor_label,
            ),
            intent=target.get("intent"),
            hints=target.get("hints"),
        )
        return target

    def _request_is_current(
        self,
        request_id: int,
        settings: dict[str, Any],
        *,
        token: CancellationToken | None = None,
    ) -> bool:
        if self._closed or request_id != self._locate_request:
            return False
        if token is not None and token.is_cancelled:
            return False
        try:
            return self._query_settings() == settings
        except QueryServiceError:
            return False

    @staticmethod
    def _has_fresh_cached_target(
        cache: design_tree.DesignTreeCache,
        *,
        intent: PathIntent,
        part_id: int,
        code: str,
        product_id: int,
        folder_path: str,
    ) -> tuple[bool, int, int, str]:
        """Return (can_resolve_from_fresh_cache, resolved_part_id, resolved_product_id, resolved_folder)."""
        if intent == PathIntent.FOLDER:
            return (
                bool(folder_path and cache.folder_path_exists(folder_path)),
                0,
                0,
                folder_path,
            )
        if intent == PathIntent.PRODUCT:
            pid = int(product_id or 0)
            fpath = str(folder_path or "").strip()
            if (pid <= 0 or not fpath) and code:
                prod = cache.find_cached_product_for_machine(code)
                if prod:
                    pid = pid or int(prod.get("product_id") or 0)
                    fpath = fpath or str(prod.get("folder_path") or "")
            if pid > 0 and fpath and cache.folder_path_exists(fpath):
                pnid = design_tree.product_node_id(pid, fpath)
                pnode = cache.node(pnid)
                if pnode is not None and pnode.get("freshness") == "fresh":
                    return (True, 0, pid, fpath)
            return (False, 0, pid, fpath)

        target_pid = int(part_id or 0)
        if target_pid <= 0 and code:
            rows = cache.find_parts_by_identity(code)
            fresh_ids: set[int] = set()
            for r in rows:
                if r.get("freshness") != "fresh":
                    continue
                anc = cache.ancestor_path(str(r.get("node_id") or ""))
                if (
                    anc
                    and anc[0].get("node_id") == design_tree.ROOT_NODE_ID
                    and not any(a.get("reference") for a in anc)
                ):
                    oid = int(r.get("object_id") or 0)
                    if oid > 0:
                        fresh_ids.add(oid)
            if len(fresh_ids) == 1:
                target_pid = next(iter(fresh_ids))
        if target_pid > 0:
            for r in cache.find_part_nodes(target_pid):
                if r.get("freshness") != "fresh":
                    continue
                if code and str(r.get("identity") or "").strip().casefold() != code.strip().casefold():
                    continue
                anc = cache.ancestor_path(str(r.get("node_id") or ""))
                if (
                    anc
                    and anc[0].get("node_id") == design_tree.ROOT_NODE_ID
                    and not any(a.get("reference") for a in anc)
                ):
                    return (True, target_pid, product_id, folder_path)
        return (False, target_pid, product_id, folder_path)

    def _apply_locate_result(
        self,
        result: LocateResult,
        *,
        select_planned_id: str,
        status_prefix: str,
        label: str,
    ) -> None:
        if result.state == PathState.CANCELLED:
            self.locate_status_label.setText("定位已取消")
            return
        if result.state == PathState.AMBIGUOUS:
            if result.candidates:
                cand_labels = []
                for dp in result.candidates[:4]:
                    prod_disp = (
                        dp.product_identity
                        or dp.product_name
                        or str(dp.product_id)
                    )
                    cand_labels.append("%s / %s" % (dp.folder_path, prod_disp))
                suffix = (
                    " 等 %d 个候选" % len(result.candidates)
                    if len(result.candidates) > 4
                    else ""
                )
                self.locate_status_label.setText(
                    "存在多个有效路径，无法自动定位（%s）：%s%s"
                    % (label, "；".join(cand_labels), suffix)
                )
            else:
                detail = "；".join([*result.errors, *result.warnings]) or "存在多个归属候选"
                self.locate_status_label.setText(
                    "存在多个有效路径，无法自动定位（%s）：%s" % (label, detail)
                )
            return
        if result.state == PathState.CYCLE:
            detail = "；".join([*result.errors, *result.warnings]) or "检测到循环引用"
            self.locate_status_label.setText(
                "定位阻止（循环引用）：%s（%s）" % (label, detail)
            )
            return
        if result.state == PathState.INCOMPLETE:
            detail = "；".join([*result.errors, *result.warnings]) or "路径证据不完整"
            self.locate_status_label.setText(
                "定位未完成（%s）：%s" % (label, detail)
            )
            return
        if result.state != PathState.RESOLVED:
            detail = "；".join([*result.errors, *result.warnings])
            msg = "未在 CAXA 设计树找到 %s" % label
            if detail:
                msg += "：%s" % detail
            self.locate_status_label.setText(msg)
            return

        resolved_node_id = result.node_id or (
            result.design_path.target_node_id if result.design_path else ""
        )
        selected = self._expand_node_preserving_others(
            resolved_node_id, select_planned_id=select_planned_id
        )
        if selected is not None:
            self.locate_status_label.setText(status_prefix)
            self._hydrate_locate_ancestors(
                resolved_node_id,
                select_planned_id=select_planned_id,
            )
        else:
            self.locate_status_label.setText(
                "已读取 CAXA 路径，但未能在树视图挂载节点：%s" % label
            )

    def _hydrate_locate_ancestors(
        self,
        node_id: str,
        *,
        select_planned_id: str = "",
    ) -> None:
        """Finish a locate by fully loading every folder/product/part level."""
        cache = self._cache
        if cache is None or self._closed or not node_id:
            return
        with cache.batch():
            path = cache.ancestor_path(node_id)
        missing: dict[str, Any] | None = None
        for ancestor in path[:-1]:
            if ancestor.get("kind") not in ("folder", "product", "part"):
                continue
            if str(ancestor.get("children_state") or "unknown") != "complete":
                missing = ancestor
                break
        if missing is None:
            return

        missing_node_id = str(missing.get("node_id") or "")
        item = self._nodes.get(missing_node_id)
        if item is None:
            self._render_tree(preserve_expanded=True)
            item = self._nodes.get(missing_node_id)
        if item is None:
            self.locate_status_label.setText(
                "定位链中的上级节点尚未挂载，无法继续补齐：%s"
                % (missing.get("identity") or missing.get("name") or missing_node_id)
            )
            return
        self._load_network_children(
            item,
            update_view=(
                len(path) >= 2
                and missing_node_id == str(path[-2].get("node_id") or "")
            ),
            select_node_id=(
                node_id
                if len(path) >= 2
                and missing_node_id == str(path[-2].get("node_id") or "")
                else ""
            ),
            select_planned_id=select_planned_id,
            required_child_node_id=(
                node_id
                if len(path) >= 2
                and missing_node_id == str(path[-2].get("node_id") or "")
                else ""
            ),
            after_complete=lambda: self._hydrate_locate_ancestors(
                node_id,
                select_planned_id=select_planned_id,
            ),
        )

    def _locate_and_select(
        self,
        *,
        kind: str,
        code: str,
        part_id: int,
        folder_path: str,
        select_planned_id: str,
        status_prefix: str,
        intent: PathIntent | None = None,
        hints: dict[str, Any] | None = None,
    ) -> None:
        token = self._new_locate_token()
        req_id = self._locate_request
        try:
            settings = self._query_settings()
        except QueryServiceError as exc:
            self.locate_status_label.setText(str(exc))
            return
        resolver, _loader, locator = self._ensure_pipeline(settings)
        cache = self._cache
        cache_path = self._cache_path
        if cache is None:
            return

        resolved_intent = intent
        if resolved_intent is None:
            if kind == "folder":
                resolved_intent = PathIntent.FOLDER
            elif kind == "product":
                resolved_intent = PathIntent.PRODUCT
            else:
                resolved_intent = PathIntent.OWNER

        hint_map = dict(hints or {})
        product_id = int(hint_map.get("product_id") or 0)
        if resolved_intent == PathIntent.PRODUCT and product_id <= 0 and part_id > 0:
            product_id = part_id

        label = code or folder_path or str(part_id or product_id or "")

        with cache.batch():
            can_local, eff_part_id, eff_prod_id, eff_folder = (
                self._has_fresh_cached_target(
                    cache,
                    intent=resolved_intent,
                    part_id=part_id,
                    code=code,
                    product_id=product_id,
                    folder_path=folder_path,
                )
            )
        if can_local:
            local_res = locator.locate(
                intent=resolved_intent,
                part_id=eff_part_id,
                expected_identity=code,
                product_id=eff_prod_id,
                folder_path=eff_folder,
                hints=hint_map,
                prefer_cache=True,
                token=token,
                priority=RequestPriority.INTERACTIVE,
            )
            if local_res.state == PathState.RESOLVED:
                self._apply_locate_result(
                    local_res,
                    select_planned_id=select_planned_id,
                    status_prefix=status_prefix,
                    label=label,
                )
                return
            if local_res.state == PathState.AMBIGUOUS:
                self._apply_locate_result(
                    local_res,
                    select_planned_id=select_planned_id,
                    status_prefix=status_prefix,
                    label=label,
                )
                return

        self.locate_status_label.setText(
            "正在后台读取 CAXA 路径以定位：%s…" % label
        )

        def _worker() -> LocateResult:
            service = self._service_instance()
            service.connect(settings)
            target_part_id = int(eff_part_id or part_id or 0)
            target_prod_id = int(eff_prod_id or product_id or 0)
            target_folder = str(eff_folder or folder_path or "").strip()

            if resolved_intent == PathIntent.OWNER and target_part_id <= 0 and code:
                search_res = resolver.search(
                    code, token=token, priority=RequestPriority.INTERACTIVE
                )
                if search_res.state == ReadState.CANCELLED:
                    return LocateResult(
                        state=PathState.CANCELLED,
                        intent=resolved_intent,
                        errors=("请求已取消",),
                    )
                if search_res.state == ReadState.ERROR:
                    return LocateResult(
                        state=PathState.INCOMPLETE,
                        intent=resolved_intent,
                        errors=search_res.errors or ("搜索零件失败",),
                        warnings=search_res.warnings,
                    )
                exact = search_res.exact_identity_matches()
                if len(exact) > 1:
                    return LocateResult(
                        state=PathState.AMBIGUOUS,
                        intent=resolved_intent,
                        warnings=(
                            "图号 %s 对应多个 Part，请先人工清理重复零件" % code,
                        ),
                    )
                chosen = search_res.unique_candidate
                if (
                    chosen is None
                    and len(exact) == 1
                    and not search_res.truncated
                    and not search_res.has_more
                ):
                    chosen = exact[0]
                if chosen is None:
                    if not search_res.candidates:
                        return LocateResult(
                            state=PathState.NOT_FOUND,
                            intent=resolved_intent,
                            warnings=search_res.warnings,
                        )
                    return LocateResult(
                        state=(
                            PathState.AMBIGUOUS
                            if len(search_res.candidates) > 1
                            else PathState.INCOMPLETE
                        ),
                        intent=resolved_intent,
                        warnings=(
                            "未能唯一确定图号 %s 的零件 ID" % code,
                            *search_res.warnings,
                        ),
                    )
                target_part_id = chosen.part_id

            return locator.locate(
                intent=resolved_intent,
                part_id=target_part_id,
                expected_identity=code,
                product_id=target_prod_id,
                folder_path=target_folder,
                hints=hint_map,
                prefer_cache=True,
                token=token,
                priority=RequestPriority.INTERACTIVE,
            )

        def _done(result: LocateResult | str) -> None:
            if (
                not self._request_is_current(req_id, settings, token=token)
                or cache_path != self._cache_path
            ):
                return
            if isinstance(result, str):
                selected = self._expand_node_preserving_others(
                    result, select_planned_id=select_planned_id
                )
                if selected is not None:
                    self.locate_status_label.setText(status_prefix)
                else:
                    self.locate_status_label.setText(
                        "已读取 CAXA 路径，但未能在树视图挂载节点：%s" % label
                    )
                return
            self._apply_locate_result(
                result,
                select_planned_id=select_planned_id,
                status_prefix=status_prefix,
                label=label,
            )

        def _error(exc: Exception) -> None:
            if (
                not self._request_is_current(req_id, settings, token=token)
                or cache_path != self._cache_path
            ):
                return
            if isinstance(exc, QueryCancelledError) or getattr(exc, "cancelled", False):
                self.locate_status_label.setText("定位已取消")
                return
            self.locate_status_label.setText("定位失败：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-upload-tree-locate",
        )

    # ------------------------------------------------------------------
    # Read-only Search & Strict 1-Action Context Menu
    # ------------------------------------------------------------------

    def _search_text_edited(self, text: str) -> None:
        self._cancel_locate_requests()
        if text.strip():
            self.locate_status_label.setText("按回车或点击「搜索」查询 CAXA")
        else:
            self.locate_status_label.setText("点击左侧上传清单对象以同步定位")

    def _start_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            self._search_text_edited("")
            self.search_edit.setFocus()
            return
        token = self._new_locate_token()
        request_id = self._locate_request
        try:
            settings = self._query_settings()
        except QueryServiceError as exc:
            self.locate_status_label.setText(str(exc))
            return
        resolver, _loader, _locator = self._ensure_pipeline(settings)
        self.locate_status_label.setText("正在搜索 CAXA：%s…" % query)

        def _worker() -> PartSearchResult:
            service = self._service_instance()
            service.connect(settings)
            return resolver.search(
                query, token=token, priority=RequestPriority.INTERACTIVE
            )

        def _is_current() -> bool:
            return (
                self._request_is_current(request_id, settings, token=token)
                and self.search_edit.text().strip() == query
            )

        def _done(result: PartSearchResult) -> None:
            if not _is_current():
                return
            if result.state == ReadState.CANCELLED:
                self.locate_status_label.setText("搜索已取消")
                return
            if result.state == ReadState.ERROR:
                err_msg = "；".join([*result.errors, *result.warnings]) or "搜索失败"
                self.locate_status_label.setText("搜索 CAXA 失败：%s" % err_msg)
                return
            candidates = list(result.candidates or ())
            if not candidates:
                self.locate_status_label.setText("未找到匹配的 CAXA 零件：%s" % query)
                return

            if result.parsed_code:
                exact = result.exact_identity_matches()
                if len(exact) > 1:
                    self.locate_status_label.setText(
                        "图号 %s 对应多个 Part，请先人工清理重复零件"
                        % exact[0].identity
                    )
                    return

            selected: PartSearchCandidate | None = result.unique_candidate
            if selected is None:
                legacy_matches = [c.to_legacy_dict() for c in candidates]
                dialog = PartSearchChoiceDialog(self, query, legacy_matches)
                accepted = dialog.exec() == QDialog.DialogCode.Accepted
                if not _is_current():
                    return
                if not accepted or not dialog.selected_identity:
                    self.locate_status_label.setText("已取消选择 CAXA 零件")
                    return
                chosen_cf = dialog.selected_identity.strip().casefold()
                same_code = [
                    c for c in candidates if c.identity.strip().casefold() == chosen_cf
                ]
                if len(same_code) != 1:
                    self.locate_status_label.setText(
                        "图号 %s 对应多个 Part，请先人工清理重复零件"
                        % dialog.selected_identity
                    )
                    return
                selected = same_code[0]

            code = selected.identity
            self._locate_and_select(
                kind="part",
                code=code,
                part_id=int(selected.part_id or 0),
                folder_path="",
                select_planned_id="",
                status_prefix="已定位 CAXA 零件：%s" % code,
                intent=PathIntent.OWNER,
                hints={
                    "identity": code,
                    "name": selected.name,
                    "part_id": int(selected.part_id or 0),
                },
            )

        def _error(exc: Exception) -> None:
            if not _is_current():
                return
            if isinstance(exc, QueryCancelledError) or getattr(exc, "cancelled", False):
                self.locate_status_label.setText("搜索已取消")
                return
            self.locate_status_label.setText("搜索 CAXA 失败：%s" % exc)

        run_in_daemon(
            _worker,
            on_result=_done,
            on_error=_error,
            parent=self,
            name="caxa-upload-tree-search",
        )

    @staticmethod
    def is_addable_live_node(row: dict[str, Any] | None) -> bool:
        """True only for non-planned, addable live CAXA part/product nodes with a valid code."""
        if not isinstance(row, dict):
            return False
        if row.get("planned") or row.get("placeholder") or row.get("load_more"):
            return False
        kind = str(row.get("kind") or "")
        if kind not in ("part", "product"):
            return False
        code = drawing_bundle.normalize_code(row.get("identity"))
        return drawing_bundle.is_valid_code(code)

    def build_context_menu(self, tree_item: QTreeWidgetItem | None) -> QMenu | None:
        """Build context menu containing ONLY '添加到上传页' for live nodes, none for planned nodes."""
        if tree_item is None:
            return None
        row = tree_item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return None
        if row.get("planned") or row.get("placeholder") or row.get("load_more"):
            return None

        menu = QMenu(self)
        action = menu.addAction("添加到上传页")
        addable = self.is_addable_live_node(row)
        action.setEnabled(addable)
        if addable:
            code = drawing_bundle.normalize_code(row.get("identity"))
            obj_id = int(row.get("object_id") or 0)
            node_id = str(row.get("node_id") or "")
            series_name = ""
            series_folder = ""
            if self._cache is not None and node_id:
                try:
                    prod_ctx = self._cache.find_product_context_for_node(node_id)
                    series_name = str(prod_ctx.get("product_name") or "").strip()
                    series_folder = str(prod_ctx.get("folder_path") or "").strip()
                except Exception:
                    series_name = ""
                    series_folder = ""
            if not series_name or not series_folder:
                data = row.get("data") or {}
                if not series_name:
                    series_name = str(data.get("product_name") or "").strip()
                if not series_folder:
                    paths = data.get("folder_paths") or []
                    if paths:
                        series_folder = str(paths[0] or "").strip()
            payload = {
                "code": code,
                "name": str(row.get("name") or "").strip(),
                "object_id": obj_id,
                "part_id": obj_id,
                "kind": str(row.get("kind") or "part"),
                "series_product_name": series_name,
                "series_product_folder": series_folder,
            }
            action.triggered.connect(
                lambda _checked=False, node=payload: self.addExternalNodesRequested.emit([node])
            )
        return menu

    def _show_context_menu(self, pos) -> None:
        item = self.design_tree.itemAt(pos)
        if item is not None:
            self.design_tree.setCurrentItem(item)
        menu = self.build_context_menu(item)
        if menu is not None:
            menu.exec(self.design_tree.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------
    # Theme & Shutdown
    # ------------------------------------------------------------------

    def apply_theme(self) -> None:
        self._design_brushes = {}
        self._design_fonts = {}
        self._ensure_brushes_and_fonts()

        def _restyle(tree_item: QTreeWidgetItem) -> None:
            row = tree_item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(row, dict):
                if row.get("placeholder") or row.get("load_more"):
                    tree_item.setForeground(0, self._design_brushes["muted"])
                    tree_item.setForeground(1, self._design_brushes["muted"])
                else:
                    self._style_item(tree_item, row, cycle=bool(row.get("cycle")))
            for idx in range(tree_item.childCount()):
                _restyle(tree_item.child(idx))

        for idx in range(self.design_tree.topLevelItemCount()):
            _restyle(self.design_tree.topLevelItem(idx))

    def hideEvent(self, event) -> None:  # noqa: N802
        self._cancel_locate_requests()
        super().hideEvent(event)

    def shutdown(self) -> None:
        self._closed = True
        self._sync_request += 1
        self._child_request += 1
        self._cancel_locate_requests()
        if self._active_child_token is not None:
            self._active_child_token.cancel()
            self._active_child_token = None
        if self._active_sync_token is not None:
            self._active_sync_token.cancel()
            self._active_sync_token = None
        self._resolver = None
        self._loader = None
        self._locator = None
        service = self._service
        self._service = None
        if service is not None:
            closer = threading.Thread(
                target=service.close,
                name="caxa-upload-tree-shutdown",
                daemon=True,
            )
            closer.start()
            closer.join(timeout=0.2)

"""Pure upload-plan overlay computation for the Qt design tree."""

from __future__ import annotations

from typing import Any

import drawing_bundle
from part_context import normalize_folder_path


def planned_node_id(code: str) -> str:
    return "planned:" + (drawing_bundle.normalize_code(code) or str(code or "").strip())


def document_change_node_id(code: str) -> str:
    return "change-document:" + (
        drawing_bundle.normalize_code(code) or str(code or "").strip()
    )


def _planned_product_key(product_id: int, folder_path: str) -> str:
    return "product:%d|%s" % (
        int(product_id or 0),
        normalize_folder_path(folder_path).casefold(),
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
            # A process-document-only plan has no machine drawing item in
            # ``by_code``.  Its confirmed machine target still needs a
            # synthetic placement so the right-hand design tree previews the
            # planned 03 Part under the existing Product (or its folder),
            # instead of falling back to "pending precheck".
            mrow = machine_product_map.get(code)
            if not isinstance(mrow, dict) or bool(mrow.get("part_exists")):
                return None
            member_part_name = ""
            for member in items or ():
                if drawing_bundle.normalize_code(member.get("machine")) == code:
                    candidate = str(
                        member.get("machine_part_name")
                        or member.get("machine_part_name_resolved")
                        or ""
                    ).strip()
                    if candidate:
                        member_part_name = candidate
                        break
            item = {
                "code": code,
                "kind": "machine_drawing",
                "name": member_part_name
                or str(
                    mrow.get("effective_machine_part_name")
                    or mrow.get("part_name")
                    or mrow.get("machine_part_name_resolved")
                    or ""
                ).strip(),
                "prechecked": True,
            }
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
                    prod_exists = bool(
                        mrow.get("exists") or mrow.get("product_exists")
                    )
                    part_exists = bool(mrow.get("part_exists"))
                    folder_path = str(
                        mrow.get("folder")
                        or mrow.get("requested_folder")
                        or ""
                    ).strip()
                    folder_exists = bool(mrow.get("folder_exists", False))
                    product_id = int(mrow.get("product_id") or 0)
                    part_name = str(
                        mrow.get("effective_machine_part_name")
                        or mrow.get("part_name")
                        or item.get("machine_part_name_resolved")
                        or item.get("machine_part_name")
                        or item.get("name")
                        or ""
                    ).strip()
                    product_name = str(
                        mrow.get("product_name")
                        or mrow.get("requested_name")
                        or item.get("series_product_name")
                        or ""
                    ).strip()
                    if (
                        not part_exists
                        and prod_exists
                        and product_id > 0
                        and folder_path
                    ):
                        placements[code] = {
                            "code": code,
                            "name": part_name,
                            "product_name": product_name,
                            "anchor_kind": "product",
                            "anchor_code": code,
                            "anchor_part_id": product_id,
                            "anchor_folder": folder_path,
                            "parent_kind": "product",
                            "parent_key": _planned_product_key(product_id, folder_path),
                        }
                        return placements[code]
                    if (
                        not part_exists
                        and (not prod_exists)
                        and folder_exists
                        and folder_path
                    ):
                        placements[code] = {
                            "code": code,
                            "name": part_name,
                            "anchor_kind": "folder",
                            "anchor_code": "",
                            "anchor_part_id": 0,
                            "anchor_folder": folder_path,
                            "parent_kind": "folder",
                            "parent_key": folder_path,
                            "creates_product": True,
                            "product_name": product_name,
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
    for machine_code in machine_product_map:
        if machine_code not in by_code:
            _resolve_placement(machine_code)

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


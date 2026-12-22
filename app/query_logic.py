"""Pure presentation logic for the read-only CAXA drawing query page."""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Iterable

from part_context import (
    ReferenceState,
    normalize_query_input,
    parse_optional_bool,
    parse_reference_state,
)


DOCUMENT_TABS = (
    ("drawing", "图纸"),
    ("process", "工艺文档"),
    ("model_3d", "3D文档"),
    ("other", "其它"),
)

DOCUMENT_COLUMNS = (
    "index",
    "name",
    "file_state",
    "file_type",
    "file_size",
    "redline",
    "creation_date",
    "creator",
)

VERSION_COLUMNS = (
    "index",
    "iterator_no",
    "creator",
    "creation_date",
    "description",
    "file_size",
    "baseline",
)

WORKFLOW_COLUMNS = (
    "index",
    "name",
    "description",
    "state",
    "creator",
    "creation_date",
    "template",
)

_DRAWING_EXTENSION_RE = re.compile(
    r"\.(?:pdf|exb|dwg|dxf|docx?|xlsx?)$",
    re.IGNORECASE,
)


def _text(value) -> str:
    return str(value or "").strip()


def _int_id(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _dict_rows(values) -> list[dict]:
    if not isinstance(values, Iterable) or isinstance(values, (str, bytes, dict)):
        return []
    return [dict(value) for value in values if isinstance(value, dict)]


def _dedupe(values, *, casefold: bool = False) -> list[str]:
    result = []
    seen = set()
    for value in values:
        text = _text(value)
        if not text:
            continue
        key = text.casefold() if casefold else text
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def normalize_folder_paths(product: dict) -> list[str]:
    paths = []
    for value in list(product.get("folder_paths") or []) + [
        product.get("folder_path")
    ]:
        normalized = "/".join(
            part.strip()
            for part in _text(value).replace("\\", "/").split("/")
            if part.strip()
        )
        if normalized:
            paths.append(normalized)
    return _dedupe(paths, casefold=True)


def normalize_navigation(payload: dict) -> dict:
    """Normalize helper output while preserving all evidence fields."""
    part = dict(payload.get("part") or {})
    part["object_id"] = _int_id(part.get("object_id") or payload.get("part_id"))
    part["identity"] = _text(part.get("identity"))
    part["name"] = _text(part.get("name"))

    own_parents = []
    for raw in _dict_rows(payload.get("own_parents")):
        row = dict(raw)
        ref_state = parse_reference_state(row.get("reference"))
        if ref_state != ReferenceState.OWNER:
            continue
        row["reference"] = False
        row["reference_state"] = ref_state.value
        row["parent_id"] = _int_id(
            row.get("parent_id") or row.get("sub_id") or row.get("object_id")
        )
        row["parent_identity"] = _text(
            row.get("parent_identity") or row.get("identity")
        )
        row["parent_name"] = _text(row.get("parent_name") or row.get("name"))
        own_parents.append(row)

    children = []
    for raw in _dict_rows(payload.get("children")):
        row = dict(raw)
        ref_state = parse_reference_state(row.get("reference"))
        row["child_id"] = _int_id(
            row.get("child_id") or row.get("sub_id") or row.get("object_id")
        )
        row["child_identity"] = _text(
            row.get("child_identity") or row.get("sub_identity")
        )
        row["child_name"] = _text(
            row.get("child_name") or row.get("sub_name")
        )
        row["reference_state"] = ref_state.value
        row["reference"] = parse_optional_bool(ref_state)
        children.append(row)

    products = []
    seen_products = set()
    for raw in _dict_rows(payload.get("products")):
        row = dict(raw)
        product_id = _int_id(row.get("product_id") or row.get("object_id"))
        if product_id <= 0:
            continue
        row["product_id"] = product_id
        row["product_identity"] = _text(
            row.get("product_identity") or row.get("identity")
        )
        row["product_name"] = _text(
            row.get("product_name") or row.get("name")
        )
        row["folder_paths"] = normalize_folder_paths(row)
        key = (product_id, tuple(row["folder_paths"]))
        if key in seen_products:
            continue
        seen_products.add(key)
        products.append(row)

    return {
        "part": part,
        "own_parents": own_parents,
        "children": children,
        "products": products,
        "warnings": [
            _text(value)
            for value in payload.get("warnings") or []
            if _text(value)
        ],
    }


def build_owner_chain_to_roots(
    target_id: int,
    target_identity: str,
    root_ids: Iterable[int],
    parent_rows_provider,
) -> list[tuple[int, str]]:
    """Build a target-to-product-root ownership chain, stopping at a root part."""
    target = _int_id(target_id)
    roots = {
        _int_id(value)
        for value in (root_ids or ())
        if _int_id(value) > 0
    }
    if target <= 0 or not roots:
        return []
    chain = [(target, _text(target_identity))]
    seen = {target}
    while chain[-1][0] not in roots:
        rows = parent_rows_provider(chain[-1][0]) or []
        own_rows = []
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            if parse_reference_state(raw.get("reference")) != ReferenceState.OWNER:
                continue
            parent_id = _int_id(raw.get("parent_id") or raw.get("object_id"))
            if parent_id <= 0 or parent_id in seen:
                continue
            own_rows.append(
                (
                    parent_id,
                    _text(raw.get("parent_identity") or raw.get("identity")),
                )
            )
        unique = {}
        for parent_id, parent_identity in own_rows:
            unique.setdefault(parent_id, parent_identity)
        if len(unique) != 1:
            return []
        parent_id, parent_identity = next(iter(unique.items()))
        chain.append((parent_id, parent_identity))
        seen.add(parent_id)
        if len(chain) > 64:
            return []
    chain.reverse()
    return chain


def _part_label(identity: str, name: str, prefix: str = "") -> str:
    details = " ".join(value for value in (_text(identity), _text(name)) if value)
    return (prefix + " " + details).strip() if prefix else details


def build_navigation_rows(navigation: dict) -> list[dict]:
    """Build the finite ProductFolder/Product/parent/part/children tree."""
    navigation = normalize_navigation(navigation)
    part = navigation["part"]
    part_id = part["object_id"]
    rows = []
    seen_folder_paths = set()

    def add_row(iid, parent, text, kind, data=None, tags=()):
        rows.append(
            {
                "iid": iid,
                "parent": parent,
                "text": text,
                "kind": kind,
                "data": data or {},
                "tags": tuple(tags),
            }
        )

    def add_folder_path(path):
        segments = [value for value in path.split("/") if value]
        parent = ""
        accumulated = []
        for segment in segments:
            accumulated.append(segment)
            key = "/".join(accumulated)
            iid = "folder:" + key.casefold()
            if key.casefold() not in seen_folder_paths:
                add_row(iid, parent, segment, "folder", {"path": key}, ("folder",))
                seen_folder_paths.add(key.casefold())
            parent = iid
        return parent

    inserted_parts = set()

    def add_search_part(parent_iid, suffix):
        search_iid = "part:%s" % suffix
        if search_iid in inserted_parts:
            return
        inserted_parts.add(search_iid)
        add_row(
            search_iid,
            parent_iid,
            _part_label(part["identity"], part["name"], "原件"),
            "part",
            part,
            ("part",),
        )
        for child_index, child in enumerate(navigation["children"]):
            ref_state = parse_reference_state(
                child.get("reference_state")
                if child.get("reference_state") is not None
                else child.get("reference")
            )
            if ref_state == ReferenceState.BORROW:
                relation = "借用"
                child_kind = "child_borrow"
            elif ref_state == ReferenceState.OWNER:
                relation = "归属"
                child_kind = "child_own"
            else:
                relation = "未知"
                child_kind = "child_unknown"
            # Keep the relation parent on the rendered row. Selecting a child
            # activates it as the page's current Part, so looking up the parent
            # from the page later can incorrectly turn a borrowed child into
            # its own parent.
            child_data = dict(child)
            child_data["parent_id"] = part_id
            child_data["parent_identity"] = part["identity"]
            add_row(
                "child:%s:%s:%s" % (suffix, child["child_id"], child_index),
                search_iid,
                _part_label(
                    child["child_identity"],
                    child["child_name"],
                    "[%s]" % relation,
                ),
                child_kind,
                child_data,
                (child_kind,),
            )

    product_contexts = navigation["products"]
    if not product_contexts:
        product_contexts = [
            {
                "product_id": 0,
                "product_identity": "",
                "product_name": "",
                "folder_paths": [],
            }
        ]

    for product_index, product in enumerate(product_contexts):
        product_id = int(product["product_id"])
        paths = product.get("folder_paths") or [""]
        for path_index, path in enumerate(paths):
            folder_parent = add_folder_path(path)
            product_key = "%s:%s:%s" % (product_id, path_index, product_index)
            product_iid = "product:" + product_key
            if product_id:
                product_text = _part_label(
                    product.get("product_identity"),
                    product.get("product_name"),
                    "产品",
                )
                add_row(
                    product_iid,
                    folder_parent,
                    product_text,
                    "product",
                    product,
                    ("product",),
                )
                part_parent = product_iid
            else:
                part_parent = ""

            own_parents = navigation["own_parents"]
            if own_parents:
                for parent_index, parent in enumerate(own_parents):
                    parent_id = parent["parent_id"]
                    parent_iid = "parent:%s:%s" % (
                        product_key,
                        parent_id or parent_index,
                    )
                    add_row(
                        parent_iid,
                        part_parent,
                        _part_label(
                            parent["parent_identity"],
                            parent["parent_name"],
                            "归属上级",
                        ),
                        "parent",
                        parent,
                        ("parent",),
                    )
                    add_search_part(
                        parent_iid,
                        product_key + ":" + str(parent_index),
                    )
            else:
                add_search_part(part_parent, product_key + ":root")

    if not any(row["kind"] == "part" for row in rows):
        add_search_part("", "fallback")

    return rows


def format_file_size(value) -> str:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return ""
    if size < 0:
        return ""
    units = ("B", "KB", "MB", "GB", "TB")
    amount = float(size)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            if unit == "B":
                return "%d B" % size
            return "%.1f %s" % (amount, unit)
        amount /= 1024.0
    return "%d B" % size


def document_category(document: dict) -> str:
    class_id = _int_id(document.get("class_id"))
    class_name = _text(document.get("class_name")).casefold()
    file_type = _text(document.get("file_type")).casefold()
    if class_id == 1003 or "capp" in class_name or "process" in class_name:
        return "process"
    if "3d" in class_name or "三维" in class_name:
        return "model_3d"
    if class_id == 1002 or "drawing" in class_name or file_type in (
        "pdf",
        "exb",
        "dwg",
        "dxf",
    ):
        return "drawing"
    return "other"


def normalize_documents(payload: dict) -> list[dict]:
    documents = []
    seen = set()
    for raw in _dict_rows(payload.get("documents")):
        document = dict(raw)
        object_id = _int_id(document.get("object_id"))
        if object_id <= 0:
            continue
        class_id = _int_id(document.get("class_id"))
        key = (class_id, object_id)
        if key in seen:
            continue
        seen.add(key)
        document["object_id"] = object_id
        document["class_id"] = class_id
        document["name"] = _text(
            document.get("name") or document.get("file_name")
        )
        document["file_name"] = _text(document.get("file_name"))
        document["file_type"] = _text(
            document.get("file_type")
            or os.path.splitext(document["name"])[1].lstrip(".")
        ).upper()
        document["file_state"] = _text(
            document.get("file_state")
            or document.get("state")
            or document.get("WfState")
        )
        document["creator"] = _text(document.get("creator"))
        document["creation_date"] = _text(document.get("creation_date"))
        document["description"] = _text(document.get("description"))
        document["redline"] = _text(
            document.get("redline")
            or document.get("red_line")
            or document.get("annotation")
        )
        document["file_size"] = _int_id(document.get("file_size"))
        has_ref_key = any(
            k in document for k in ("reference", "is_borrowed", "borrowed")
        )
        if has_ref_key:
            raw_ref = None
            for k in ("reference", "is_borrowed", "borrowed"):
                if k in document:
                    raw_ref = document.get(k)
                    if raw_ref is not None:
                        break
            ref_state = parse_reference_state(raw_ref)
            document["reference_state"] = ref_state.value
            document["reference"] = parse_optional_bool(ref_state)
        else:
            document["reference_state"] = ReferenceState.OWNER.value
            document["reference"] = False
        document["link_object_id"] = _int_id(
            document.get("link_object_id")
            or document.get("relation_id")
        )
        document["link_class_id"] = _int_id(
            document.get("link_class_id")
            or document.get("relation_class_id")
        )
        document["category"] = document_category(document)
        documents.append(document)
    documents.sort(
        key=lambda row: (
            DOCUMENT_TABS.index(
                next(
                    item
                    for item in DOCUMENT_TABS
                    if item[0] == row["category"]
                )
            ),
            row["name"].casefold(),
            row["object_id"],
        )
    )
    return documents


def documents_by_category(documents: Iterable[dict]) -> dict[str, list[dict]]:
    result = {key: [] for key, _label in DOCUMENT_TABS}
    for document in documents:
        result.setdefault(document_category(document), []).append(document)
    return result


def is_pdf_document(document: dict) -> bool:
    file_type = _text(document.get("file_type")).casefold()
    name = _text(document.get("name") or document.get("file_name"))
    return file_type == "pdf" or name.casefold().endswith(".pdf")


def is_process_document(document: dict) -> bool:
    """Return True only for CappDocument/process documents."""
    return document_category(document) == "process"


def is_03_machine_part(part: dict) -> bool:
    """Return True when the Part identity belongs to a 03 machine."""
    identity = _text(part.get("identity") or part.get("part_identity"))
    return identity.upper().startswith("03.")


def is_process_borrow_target_part(part: dict) -> bool:
    """Return True for 02 half-product and 03 machine borrow targets."""
    identity = _text(part.get("identity") or part.get("part_identity")).upper()
    return identity.startswith("02.") or identity.startswith("03.")


def document_relation_color(document: dict) -> str:
    """Use the same own/borrow colors as the read-only design tree."""
    return (
        "#9a5b13"
        if parse_reference_state(document.get("reference")) == ReferenceState.BORROW
        else "#1d6f42"
    )


def template_label(value) -> str:
    text = _text(value)
    if text == "1":
        return "审核打印"
    return ("模板 %s" % text) if text else ""


def workflow_state_label(value) -> str:
    text = _text(value)
    return {
        "0": "未启动/已创建",
        "1": "排队中",
        "2": "运行中",
        "3": "已完成",
        "OPEN__RUNNING": "运行中",
        "CLOSED__COMPLETED": "已完成",
    }.get(text.upper(), text)


def history_baseline(row: dict) -> str:
    for key in ("baseline", "Baseline", "is_baseline", "IsBaseline"):
        if key not in row:
            continue
        value = row.get(key)
        if isinstance(value, bool):
            return "是" if value else "否"
        text = _text(value)
        if text:
            return text
    source = _text(row.get("SourceIterator") or row.get("source_iterator"))
    return "源版本 %s" % source if source and source != "-1" else ""


def normalize_versions(payload: dict, downloaded_sizes: dict[int, int]) -> list[dict]:
    versions = []
    for raw in _dict_rows(payload.get("history")):
        row = dict(raw)
        object_id = _int_id(row.get("ObjectID") or row.get("object_id"))
        row["object_id"] = object_id
        row["iterator_no"] = _text(
            row.get("IteratorNo") or row.get("iterator_no")
        )
        row["creator"] = _text(row.get("Creator") or row.get("creator"))
        row["creation_date"] = _text(
            row.get("CreationDate") or row.get("creation_date")
        )
        row["description"] = _text(
            row.get("Description") or row.get("description")
        )
        row["baseline"] = history_baseline(row)
        row["file_size"] = _int_id(downloaded_sizes.get(object_id))
        versions.append(row)
    return versions


def normalize_workflows(payload: dict) -> list[dict]:
    workflows = []
    for raw in _dict_rows(payload.get("items")):
        row = dict(raw)
        if _text(row.get("class_name")).casefold() != "wfprocessinst":
            continue
        process_id = _int_id(
            row.get("process_instance_id")
            or row.get("object_id")
        )
        if process_id <= 0:
            continue
        row["process_instance_id"] = process_id
        row["name"] = _text(row.get("name"))
        row["description"] = _text(row.get("description"))
        row["state"] = workflow_state_label(
            row.get("state") or row.get("process_state")
        )
        row["creator"] = _text(row.get("creator"))
        row["creation_date"] = _text(
            row.get("creation_date")
            or row.get("creationdate")
            or row.get("start_time")
        )
        template_id = row.get("template_id")
        row["template_id"] = _text(template_id)
        row["template"] = template_label(template_id)
        workflows.append(row)
    return workflows


EXPORT_SCOPES = (
    ("part_only", "仅当前零件"),
    ("direct_children", "当前零件 + 全部直接子项"),
    ("recursive", "递归包含全部下级组件"),
)

EXPORT_FILE_TYPES = (
    ("pdf_only", "仅 PDF"),
    ("pdf_and_cad", "PDF + CAD (EXB / DWG / DXF)"),
    ("all", "全部文件类型"),
)

EXPORT_STATE_FILTERS = (
    ("all", "全部状态"),
    ("released_only", "仅“发布”状态（防错发草稿）"),
)

_CAD_OR_PDF_TYPES = frozenset({"pdf", "exb", "dwg", "dxf"})
_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def is_cad_or_pdf_document(document: dict) -> bool:
    file_type = _text(document.get("file_type")).casefold()
    if file_type in _CAD_OR_PDF_TYPES:
        return True
    name = _text(document.get("name") or document.get("file_name")).casefold()
    ext = os.path.splitext(name)[1].lstrip(".")
    return ext in _CAD_OR_PDF_TYPES


def is_released_document(document: dict) -> bool:
    state = _text(
        document.get("file_state")
        or document.get("state")
        or document.get("WfState")
    )
    return "发布" in state


def document_matches_export_filter(
    document: dict,
    *,
    categories: Iterable[str] = ("drawing", "process"),
    file_type_mode: str = "pdf_only",
    state_filter: str = "all",
) -> bool:
    allowed_categories = set(categories or ())
    if allowed_categories and document_category(document) not in allowed_categories:
        return False
    mode = _text(file_type_mode).casefold() or "pdf_only"
    if mode == "pdf_only":
        if not is_pdf_document(document):
            return False
    elif mode == "pdf_and_cad":
        if not is_cad_or_pdf_document(document):
            return False
    elif mode != "all":
        raise ValueError("Unsupported file_type_mode: %s" % file_type_mode)

    sfilter = _text(state_filter).casefold() or "all"
    if sfilter == "released_only":
        if not is_released_document(document):
            return False
    elif sfilter != "all":
        raise ValueError("Unsupported state_filter: %s" % state_filter)
    return True


def sanitize_folder_segment(value: str, *, fallback: str = "part") -> str:
    text = _text(value)
    cleaned = "".join(
        "_" if ch in _INVALID_FILENAME_CHARS or ord(ch) < 32 else ch
        for ch in text
    ).strip(" .")
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip(" .")
    return cleaned or fallback


def unique_export_filename(
    desired_name: str,
    used_names_casefold: set[str],
) -> str:
    base_name = sanitize_folder_segment(desired_name, fallback="drawing")
    stem, ext = os.path.splitext(base_name)
    candidate = base_name
    counter = 2
    while candidate.casefold() in used_names_casefold:
        candidate = "%s_(%d)%s" % (stem, counter, ext)
        counter += 1
    used_names_casefold.add(candidate.casefold())
    return candidate


def export_document_key(document: dict) -> tuple[int, str]:
    code = _text(document.get("draw_no")).upper()
    if not code:
        code = normalize_query_input(
            document.get("name") or document.get("file_name")
        )["code"]
    if not code:
        code = os.path.splitext(
            _text(document.get("name") or document.get("file_name"))
        )[0].casefold()
    return (_int_id(document.get("class_id")), code)


def select_latest_export_documents(
    matched_items: Iterable[tuple[dict, dict]],
) -> tuple[list[tuple[dict, dict]], int]:
    """Keep the newest record for each logical document."""
    latest = {}
    order = []
    total = 0
    for part, document in matched_items:
        total += 1
        key = export_document_key(document)
        iterator_numbers = tuple(
            int(value)
            for value in re.findall(
                r"\d+",
                _text(document.get("iterator_no")),
            )
        )
        rank = (
            _text(document.get("creation_date")),
            iterator_numbers,
            _int_id(document.get("object_id")),
        )
        if key not in latest:
            order.append(key)
            latest[key] = (part, document, rank)
        elif rank > latest[key][2]:
            latest[key] = (part, document, rank)
    selected = [
        (latest[key][0], latest[key][1])
        for key in order
    ]
    return selected, max(0, total - len(selected))


def parse_export_code_list(raw_text: str) -> list[str]:
    """Parse newline/tab/comma/semicolon-separated drawing codes cleanly."""
    tokens: list[str] = []
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "\t" in line:
            cells = [cell.strip() for cell in line.split("\t") if cell.strip()]
            if not cells:
                continue
            candidates = [
                (cell, normalize_query_input(cell)["code"])
                for cell in cells
            ]
            chosen = ""
            for _cell, code in candidates:
                if code and ("." in code or "-" in code or "_" in code):
                    chosen = code
                    break
            if not chosen:
                for _cell, code in candidates:
                    if code and (not code.isdigit() or len(code) >= 4):
                        chosen = code
                        break
            if not chosen:
                for _cell, code in candidates:
                    if code:
                        chosen = code
                        break
            if not chosen:
                chosen = cells[0].upper()
            tokens.append(chosen)
            continue
        for chunk in re.split(r"[,，;；]+", line):
            piece = chunk.strip()
            if not piece:
                continue
            code = normalize_query_input(piece)["code"] or piece.upper()
            if code:
                tokens.append(code)

    result: list[str] = []
    seen: set[str] = set()
    for code in tokens:
        key = code.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(code)
    return result

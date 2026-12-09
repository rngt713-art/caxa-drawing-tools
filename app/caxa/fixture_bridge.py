"""CAXA helper protocol backed by a synthetic, read-only fixture snapshot."""

from __future__ import annotations

import json
import os
import shutil
from collections import defaultdict
from pathlib import Path

from .bridge import CaxaError


def _load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


class FixtureBridge:
    """Small compatible subset of CaxaBridge for offline fixture development."""

    def __init__(self, snapshot_root: str | os.PathLike):
        self.snapshot_root = Path(snapshot_root).resolve()
        self.manifest = json.loads(
            (self.snapshot_root / "manifest.json").read_text(encoding="utf-8")
        )
        self.folders = _load_jsonl(
            self.snapshot_root / "product-folders.jsonl"
        )
        self.products = _load_jsonl(self.snapshot_root / "products.jsonl")
        self.product_part_links = _load_jsonl(
            self.snapshot_root / "product-part-links.jsonl"
        )
        self.parts = _load_jsonl(self.snapshot_root / "parts.jsonl")
        self.part_part_links = _load_jsonl(
            self.snapshot_root / "part-part-links.jsonl"
        )
        self.documents = _load_jsonl(self.snapshot_root / "documents.jsonl")
        self.history = _load_jsonl(
            self.snapshot_root / "drawing-history.jsonl"
        )
        self.workflows = _load_jsonl(self.snapshot_root / "workflows.jsonl")
        self.part_by_id = {
            int(row["object_id"]): row for row in self.parts
        }
        self.product_by_id = {
            int(row["object_id"]): row for row in self.products
        }
        self.documents_by_part = defaultdict(list)
        for row in self.documents:
            self.documents_by_part[int(row["part_id"])].append(row)
        self.children_by_part = defaultdict(list)
        self.parents_by_part = defaultdict(list)
        for link in self.part_part_links:
            self.children_by_part[int(link["parent_id"])].append(link)
            self.parents_by_part[int(link["child_id"])].append(link)
        self.product_by_part = {}
        for link in self.product_part_links:
            self.product_by_part[int(link["part_id"])] = int(
                link["product_id"]
            )
        self.history_by_drawing = defaultdict(list)
        for row in self.history:
            self.history_by_drawing[int(row["drawing_id"])].append(row)
        self.workflows_by_document = defaultdict(list)
        for row in self.workflows:
            self.workflows_by_document[int(row["document_id"])].append(row)
        self.logged_in = False
        self._aborted = False

    def _ok(self, **payload) -> dict:
        return {"ok": True, **payload}

    def start(self):
        return None

    def login(self, *_args, **_kwargs) -> dict:
        self._aborted = False
        self.logged_in = True
        return self._ok(logged_in=True, fixture=True)

    def stop(self):
        self.logged_in = False

    def abort(self):
        self._aborted = True
        self.logged_in = False

    def ensure_logged_in(self):
        if self._aborted:
            raise CaxaError("CAXA 调用已取消", stage="login", cancelled=True)
        if not self.logged_in:
            raise CaxaError("fixture bridge is not logged in", stage="login")

    def ensure_plm_com_registration(self, *, timeout: float = 120.0) -> dict:
        del timeout
        if self._aborted:
            raise CaxaError(
                "CAXA 调用已取消",
                stage="plm_com_registration",
                cancelled=True,
            )
        return self._ok(registered=True, fixture=True)

    def _part_item(self, row: dict) -> dict:
        return {
            "object_id": int(row["object_id"]),
            "class_id": int(row.get("class_id") or 1019),
            "class_name": row.get("class_name") or "Part",
            "identity": str(row.get("identity") or ""),
            "name": str(row.get("name") or ""),
        }

    def _product_item(self, row: dict) -> dict:
        return {
            "object_id": int(row["object_id"]),
            "class_id": int(row.get("class_id") or 1012),
            "identity": str(row.get("identity") or ""),
            "name": str(row.get("name") or ""),
            "folder_path": str(row.get("folder_path") or ""),
            "folder_paths": list(row.get("folder_paths") or []),
        }

    def _part_parents(self, part_id: int) -> list[dict]:
        rows = []
        for link in self.parents_by_part.get(part_id, []):
            parent = self.part_by_id[int(link["parent_id"])]
            rows.append(
                {
                    "parent_id": int(parent["object_id"]),
                    "parent_identity": parent.get("identity") or "",
                    "parent_name": parent.get("name") or "",
                    "reference": bool(link.get("reference")),
                    "link_id": int(link["link_id"]),
                    "link_class_id": 1037,
                }
            )
        return rows

    def _part_children(self, part_id: int) -> list[dict]:
        rows = []
        for index, link in enumerate(self.children_by_part.get(part_id, [])):
            child_id = int(link["child_id"])
            child = self.part_by_id[child_id]
            serial_no = int(link.get("serial_no", link.get("serial", index + 1)) or 0)
            link_id = int(link.get("link_id") or (index + 1))
            raw_qty = link.get("quantity", 1)
            rows.append(
                {
                    "child_id": child_id,
                    "child_identity": child.get("identity") or "",
                    "child_name": child.get("name") or "",
                    "reference": bool(link.get("reference")),
                    "quantity": "" if raw_qty is None else str(raw_qty),
                    "serial": serial_no,
                    "serial_no": serial_no,
                    "link_id": link_id,
                    "link_class_id": 1037,
                    "has_children": bool(self.children_by_part.get(child_id)),
                }
            )
        return rows

    def _part_children_eap(self, part_id: int) -> list[dict]:
        return [
            {
                key: row[key]
                for key in (
                    "child_id",
                    "child_identity",
                    "child_name",
                    "reference",
                    "quantity",
                    "link_id",
                    "link_class_id",
                )
            }
            for row in self._part_children(part_id)
        ]

    def _drawing_draw_no(self, row: dict) -> str:
        for key in ("draw_no", "drawno", "DrawNo"):
            value = str(row.get(key) or "").strip()
            if value:
                return value
        return ""

    def _document_item(self, row: dict) -> dict:
        return {
            "object_id": int(row["object_id"]),
            "class_id": int(row["class_id"]),
            "class_name": row.get("class_name") or "",
            "draw_no": self._drawing_draw_no(row),
            "name": row.get("name") or "",
            "file_name": row.get("file_name") or "",
            "iterator_no": row.get("iterator_no") or "",
            "file_type": row.get("file_type") or "",
            "file_state": row.get("file_state") or "",
            "wf_state": "",
            "creator": row.get("creator") or "",
            "creation_date": row.get("creation_date") or "",
            "description": row.get("description") or "",
            "checker": row.get("checker") or "",
            "verifyman": row.get("verifyman") or "",
            "redline": row.get("redline") or "",
            "file_size": 0,
            "template_file": row.get("template_file") or "",
            "reference": bool(row.get("reference")),
            "link_object_id": int(row.get("link_object_id") or 0),
            "link_class_id": int(row.get("link_class_id") or 0),
        }

    def _find_document(self, drawing_id: int) -> dict | None:
        return next(
            (
                row for row in self.documents
                if int(row["object_id"]) == int(drawing_id)
            ),
            None,
        )

    def call(self, cmd: dict, timeout: float = 0, idempotent=True) -> dict:
        name = str(cmd.get("cmd") or "")
        if self._aborted:
            raise CaxaError(
                "CAXA 调用已取消",
                stage=name or "fixture",
                cancelled=True,
            )
        if not self.logged_in:
            raise CaxaError("fixture bridge is not logged in", stage="login")
        if name in ("logout",):
            self.stop()
            return self._ok()
        if name == "query_parts":
            keyword = str(cmd.get("keyword") or "").casefold()
            limit = int(cmd.get("limit") or 500)
            rows = [
                self._part_item(row)
                for row in self.parts
                if keyword in str(row.get("identity") or "").casefold()
            ][:limit]
            return self._ok(items=rows, count=len(rows))
        if name == "search_parts_sql":
            raw_keyword = str(cmd.get("keyword") or "").strip()
            if not raw_keyword:
                raise CaxaError("keyword is required", stage="search_parts_sql")
            raw_keyword = raw_keyword[:200]
            keyword = raw_keyword.casefold()
            limit = max(1, min(500, int(cmd.get("limit") or 100)))
            mode = str(cmd.get("mode") or "all").strip().lower()
            rows = []
            for row in self.parts:
                item = self._part_item(row)
                id_cf = item["identity"].casefold()
                name_cf = item["name"].casefold()
                if mode == "code":
                    if keyword in id_cf:
                        rows.append(item)
                elif keyword in id_cf or keyword in name_cf:
                    rows.append(item)

            def _fixture_rank(item: dict) -> tuple:
                id_cf = item["identity"].casefold()
                name_cf = item["name"].casefold()
                if id_cf == keyword:
                    rank = 0
                elif id_cf.startswith(keyword):
                    rank = 1
                elif keyword in id_cf:
                    rank = 2
                elif name_cf == keyword:
                    rank = 3
                elif name_cf.startswith(keyword):
                    rank = 4
                else:
                    rank = 5
                return (
                    rank,
                    len(item["identity"]),
                    item["identity"],
                    name_cf,
                    int(item["object_id"]),
                )

            rows.sort(key=_fixture_rank)
            rows = rows[:limit]
            return self._ok(
                keyword=raw_keyword,
                items=rows,
                count=len(rows),
                source="fixture_readonly",
            )
        if name == "find_part":
            keyword = str(cmd.get("keyword") or "").casefold()
            limit = int(cmd.get("limit") or 50)
            rows = [
                {
                    "part_id": int(row["object_id"]),
                    "identity": row.get("identity") or "",
                    "name": row.get("name") or "",
                }
                for row in self.parts
                if (
                    keyword in str(row.get("identity") or "").casefold()
                    or keyword in str(row.get("name") or "").casefold()
                )
            ][:limit]
            return self._ok(found=rows)
        if name == "query_part_navigation":
            identity = str(cmd.get("identity") or "").strip().casefold()
            matches = [
                row for row in self.parts
                if str(row.get("identity") or "").strip().casefold()
                == identity
            ]
            if len(matches) != 1:
                raise CaxaError(
                    "fixture expected one exact Part, got %d" % len(matches),
                    stage="fixture",
                )
            part = matches[0]
            part_id = int(part["object_id"])
            products = []
            product_id = self.product_by_part.get(part_id)
            if product_id is not None:
                product = self.product_by_id[product_id]
                products.append(
                    {
                        "product_id": product_id,
                        "product_identity": product.get("identity") or "",
                        "product_name": product.get("name") or "",
                        "folder_paths": list(product.get("folder_paths") or []),
                    }
                )
            return self._ok(
                part={
                    "object_id": part_id,
                    "identity": part.get("identity") or "",
                    "name": part.get("name") or "",
                    "MaterialNo": part.get("MaterialNo") or "",
                    "description": part.get("description") or "",
                    "creator": part.get("creator") or "",
                    "creationdate": part.get("creationdate") or "",
                    "lastmodifier": "",
                    "lastmodifydate": "",
                },
                own_parents=self._part_parents(part_id),
                children=self._part_children(part_id),
                products=products,
                warnings=[],
            )
        if name == "query_part_documents":
            part_id = int(cmd["part_id"])
            documents = [
                self._document_item(row)
                for row in self.documents_by_part.get(part_id, [])
            ]
            return self._ok(part_id=part_id, documents=documents)
        if name == "drawing_history":
            drawing_id = int(cmd["drawing_id"])
            rows = []
            for row in self.history_by_drawing.get(drawing_id, []):
                rows.append(
                    {
                        "ObjectID": int(row["object_id"]),
                        "IteratorNo": row["iterator_no"],
                        "Creator": row["creator"],
                        "CreationDate": row["creation_date"],
                        "Description": row["description"],
                        "FileType": row["file_type"],
                        "SourceIterator": "-1",
                        "template_file": row["template_file"],
                        "file_name": row["file_name"],
                    }
                )
            return self._ok(history=rows)
        if name == "drawing_workflows":
            object_id = int(cmd["object_id"])
            rows = [
                dict(row, object_id=int(row["process_instance_id"]))
                for row in self.workflows_by_document.get(object_id, [])
            ]
            return self._ok(items=rows, count=len(rows))
        if name == "download_document_version":
            drawing_id = int(cmd["drawing_id"])
            version_id = int(cmd.get("version_object_id") or 0)
            document = self._find_document(drawing_id)
            if document is None:
                raise CaxaError("fixture document not found", stage="fixture")
            source = document
            if version_id:
                source = next(
                    (
                        row for row in self.history_by_drawing.get(
                            drawing_id, []
                        )
                        if int(row["object_id"]) == version_id
                    ),
                    None,
                )
            if source is None:
                raise CaxaError(
                    "fixture drawing version not found", stage="fixture"
                )
            output_dir = Path(str(cmd["output_dir"]))
            output_dir.mkdir(parents=True, exist_ok=True)
            target = output_dir / Path(source["file_name"]).name
            shutil.copy2(
                self.snapshot_root / source["template_file"],
                target,
            )
            return self._ok(
                file_path=str(target),
                file_name=target.name,
                file_size=target.stat().st_size,
                version_object_id=version_id or None,
            )
        if name == "product_folder_index":
            return self._ok(items=self.folders, complete=True, errors=[])
        if name == "product_folder_paths":
            product_id = int(cmd["product_id"])
            product = self.product_by_id.get(product_id, {})
            return self._ok(
                product_id=product_id,
                paths=list(product.get("folder_paths") or []),
                complete=True,
                errors=[],
            )
        if name == "list_products":
            return self._ok(
                products=[
                    self._product_item(row) for row in self.products
                ],
                complete=True,
                products_complete=True,
                root_parts_included=False,
                errors=[],
            )
        if name == "products_in_folder":
            folder_path = str(cmd.get("folder_path") or "").strip()
            rows = []
            for row in self.products:
                paths = list(row.get("folder_paths") or [])
                if row.get("folder_path"):
                    paths.append(row.get("folder_path"))
                if folder_path not in paths:
                    continue
                item = self._product_item(row)
                item["folder_path"] = folder_path
                item["folder_paths"] = [folder_path]
                rows.append(item)
            return self._ok(
                folder_path=folder_path,
                products=rows,
                complete=True,
                errors=[],
            )
        if name == "product_root_parts":
            ids = {int(value) for value in cmd.get("product_ids") or []}
            if cmd.get("product_id") is not None:
                ids.add(int(cmd["product_id"]))
            grouped: dict[int, list[dict]] = {}
            order: list[int] = []
            for link in self.product_part_links:
                product_id = int(link["product_id"])
                if product_id not in ids:
                    continue
                part = self.part_by_id[int(link["part_id"])]
                if product_id not in grouped:
                    grouped[product_id] = []
                    order.append(product_id)
                grouped[product_id].append(self._part_item(part))
            items = [
                {
                    "product_id": product_id,
                    "root_parts": grouped[product_id],
                }
                for product_id in order
            ]
            return self._ok(items=items)
        if name in ("product_root_part", "find_part_in_product"):
            product_id = int(cmd["product_id"])
            identity = str(cmd.get("identity") or cmd.get("keyword") or "")
            for link in self.product_part_links:
                if int(link["product_id"]) != product_id:
                    continue
                part = self.part_by_id[int(link["part_id"])]
                if identity.casefold() in str(part.get("identity") or "").casefold():
                    return self._ok(part=self._part_item(part))
            raise CaxaError("fixture root part not found", stage="fixture")
        if name == "part_info":
            part_id = int(cmd["part_id"])
            part = self.part_by_id[part_id]
            return self._ok(
                **self._part_item(part),
                parents=self._part_parents(part_id),
                children=self._part_children(part_id),
                products=[],
            )
        if name == "part_children":
            part_id = int(cmd["part_id"])
            part = self.part_by_id.get(part_id)
            if part is None:
                raise CaxaError("part not found: %s" % part_id, stage="part_children")
            children = self._part_children_eap(part_id)
            return self._ok(
                part_id=part_id,
                identity=part.get("identity") or "",
                children=children,
                count=len(children),
            )
        if name == "part_children_page":
            part_id = int(cmd["part_id"])
            start = max(0, int(cmd.get("start") or 0))
            raw_limit = cmd.get("limit")
            limit = max(1, min(500, int(raw_limit))) if raw_limit is not None else 100
            part = self.part_by_id.get(part_id)
            if part is None:
                raise CaxaError("part not found: %s" % part_id, stage="part_children_page")
            children = self._part_children_eap(part_id)
            page = children[start : start + limit]
            next_offset = start + len(page)
            return self._ok(
                part_id=part_id,
                identity=part.get("identity") or "",
                children=page,
                start=start,
                next_offset=next_offset,
                has_more=next_offset < len(children),
                total_count=len(children),
            )
        if name == "part_children_sql":
            part_id = int(cmd["part_id"])
            if part_id <= 0:
                raise CaxaError(
                    "part_id must be positive", stage="part_children_sql"
                )
            children = self._part_children(part_id)
            children.sort(key=lambda r: (int(r.get("serial_no", 0)), int(r.get("link_id", 0))))
            limit = cmd.get("limit")
            if limit is not None:
                limit_n = max(1, min(2000, int(limit)))
                after_link_id = cmd.get("after_link_id")
                if after_link_id is not None:
                    after_serial = int(cmd.get("after_serial") if cmd.get("after_serial") is not None else -1)
                    after_link = int(after_link_id)
                    children = [
                        r for r in children
                        if (int(r.get("serial_no", -1)), int(r.get("link_id", 0))) > (after_serial, after_link)
                    ]
                has_more = len(children) > limit_n
                page = children[:limit_n]
                extra = {
                    "part_id": part_id,
                    "children": page,
                    "count": len(page),
                    "source": "fixture_readonly",
                    "elapsed_ms": 0,
                    "has_more": has_more,
                }
                if page:
                    extra["next_serial"] = page[-1]["serial_no"]
                    extra["next_link_id"] = page[-1]["link_id"]
                return self._ok(**extra)
            return self._ok(
                part_id=part_id,
                children=children,
                count=len(children),
                source="fixture_readonly",
                elapsed_ms=0,
            )
        if name == "related_objects":
            object_id = int(cmd["object_id"])
            role = str(cmd.get("role_name") or "")
            if role == "SubAssemblyPart":
                items = [
                    {
                        "class_name": "Part",
                        "object_id": row["parent_id"],
                        "IdentityNo": row["parent_identity"],
                        "name": row["parent_name"],
                    }
                    for row in self._part_parents(object_id)
                ]
            elif role == "ParentAssemblyPart":
                items = [
                    {
                        "class_name": "Part",
                        "object_id": row["child_id"],
                        "IdentityNo": row["child_identity"],
                        "name": row["child_name"],
                    }
                    for row in self._part_children(object_id)
                ]
            elif role == "TopAssemblyInProd":
                product_id = self.product_by_part.get(object_id)
                product = self.product_by_id.get(product_id)
                items = (
                    [
                        {
                            "class_name": "Product",
                            "object_id": product_id,
                            "IdentityNo": product.get("identity") or "",
                            "name": product.get("name") or "",
                        }
                    ]
                    if product
                    else []
                )
            elif role == "DocumentOfWFInstance":
                items = [
                    {
                        "class_name": "WFProcessInst",
                        "object_id": row["process_instance_id"],
                        "state": row["state"],
                        "creator": row["creator"],
                        "creationdate": row["creation_date"],
                        "description": row["description"],
                        "template_id": row["template_id"],
                    }
                    for row in self.workflows_by_document.get(object_id, [])
                ]
            else:
                items = []
            return self._ok(items=items)
        if name == "class_info":
            classes = json.loads(
                (self.snapshot_root / "class-info.json").read_text(
                    encoding="utf-8"
                )
            ).get("classes", [])
            ids = {int(value) for value in cmd.get("class_ids") or []}
            if ids:
                classes = [
                    row for row in classes
                    if int(row.get("id") or 0) in ids
                ]
            return self._ok(classes=classes)
        if name == "class_attributes":
            attrs = json.loads(
                (self.snapshot_root / "class-attributes.json").read_text(
                    encoding="utf-8"
                )
            )
            return self._ok(
                class_id=int(cmd["class_id"]),
                keys=attrs.get(str(cmd["class_id"]), []),
            )
        raise CaxaError(
            "fixture bridge does not implement command: %s" % name,
            stage="fixture",
        )

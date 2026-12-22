"""CAXA helper protocol backed by a synthetic, read-only fixture snapshot."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections import defaultdict
from pathlib import Path

try:
    from part_context import PROTOCOL_VERSION, parse_optional_bool
except ImportError:
    from ..part_context import PROTOCOL_VERSION, parse_optional_bool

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
        self.products_by_part = defaultdict(list)
        for link in self.product_part_links:
            pid = int(link["part_id"])
            prod_id = int(link["product_id"])
            self.product_by_part[pid] = prod_id
            if prod_id not in self.products_by_part[pid]:
                self.products_by_part[pid].append(prod_id)
        self.history_by_drawing = defaultdict(list)
        for row in self.history:
            self.history_by_drawing[int(row["drawing_id"])].append(row)
        self.workflows_by_document = defaultdict(list)
        for row in self.workflows:
            self.workflows_by_document[int(row["document_id"])].append(row)
        self.logged_in = False
        self._aborted = False
        self._session_generation = 0
        self._folder_index_built_at = 0.0
        self._folder_paths_built_at = 0.0

    @property
    def session_generation(self) -> int:
        return int(self._session_generation)

    def _ok(self, **payload) -> dict:
        return {"ok": True, **payload}

    def start(self):
        return None

    def login(self, *_args, **_kwargs) -> dict:
        self._aborted = False
        self.logged_in = True
        self._session_generation += 1
        self._folder_index_built_at = 0.0
        self._folder_paths_built_at = 0.0
        return self._ok(
            logged_in=True,
            fixture=True,
            session_generation=self._session_generation,
        )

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

    def ensure_plm_com_registration(
        self,
        *,
        timeout: float = 120.0,
        force: bool = False,
    ) -> dict:
        del timeout
        if self._aborted:
            raise CaxaError(
                "CAXA 调用已取消",
                stage="plm_com_registration",
                cancelled=True,
            )
        return self._ok(
            registered=True,
            fixture=True,
            forced=bool(force),
            registration_attempted=bool(force),
        )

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

    def _parse_ref(
        self,
        raw: object,
        *,
        present: bool = True,
        default_if_missing: bool | None = None,
        warnings: list[str] | None = None,
        label: str = "",
    ) -> bool | None:
        if not present:
            return default_if_missing
        parsed = parse_optional_bool(raw)
        if parsed is None and warnings is not None:
            warnings.append(
                "%s reference 字段无法解析: %r" % (label or "关系", raw)
            )
        return parsed

    def _part_parents(
        self,
        part_id: int,
        *,
        warnings: list[str] | None = None,
    ) -> list[dict]:
        rows = []
        for index, link in enumerate(self.parents_by_part.get(part_id, [])):
            parent = self.part_by_id[int(link["parent_id"])]
            link_id = int(link.get("link_id") or (index + 1))
            serial_no = int(
                link.get("serial_no", link.get("serial", -1))
                if link.get("serial_no", link.get("serial")) is not None
                else -1
            )
            ref_val = self._parse_ref(
                link.get("reference"),
                present="reference" in link,
                default_if_missing=None,
                warnings=warnings,
                label="父级关系(link_id=%s)" % link_id,
            )
            rows.append(
                {
                    "parent_id": int(parent["object_id"]),
                    "parent_identity": parent.get("identity") or "",
                    "parent_name": parent.get("name") or "",
                    "reference": ref_val,
                    "link_id": link_id,
                    "link_class_id": int(link.get("link_class_id") or 1037),
                    "serial_no": serial_no,
                }
            )
        rows.sort(key=lambda r: (int(r.get("serial_no", -1)), int(r.get("link_id", 0))))
        return rows

    def _part_children(
        self,
        part_id: int,
        *,
        warnings: list[str] | None = None,
    ) -> list[dict]:
        rows = []
        for index, link in enumerate(self.children_by_part.get(part_id, [])):
            child_id = int(link["child_id"])
            child = self.part_by_id[child_id]
            serial_no = int(link.get("serial_no", link.get("serial", index + 1)) or 0)
            link_id = int(link.get("link_id") or (index + 1))
            raw_qty = link.get("quantity", 1)
            ref_val = self._parse_ref(
                link.get("reference"),
                present="reference" in link,
                default_if_missing=None,
                warnings=warnings,
                label="子项关系(link_id=%s)" % link_id,
            )
            rows.append(
                {
                    "child_id": child_id,
                    "child_identity": child.get("identity") or "",
                    "child_name": child.get("name") or "",
                    "reference": ref_val,
                    "quantity": "" if raw_qty is None else str(raw_qty),
                    "serial": serial_no,
                    "serial_no": serial_no,
                    "link_id": link_id,
                    "link_class_id": int(link.get("link_class_id") or 1037),
                    "has_children": bool(self.children_by_part.get(child_id)),
                }
            )
        return rows

    def _part_children_eap(
        self,
        part_id: int,
        *,
        warnings: list[str] | None = None,
    ) -> list[dict]:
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
            for row in self._part_children(part_id, warnings=warnings)
        ]

    def _drawing_draw_no(self, row: dict) -> str:
        for key in ("draw_no", "drawno", "DrawNo"):
            value = str(row.get(key) or "").strip()
            if value:
                return value
        return ""

    def _document_item(
        self,
        row: dict,
        *,
        warnings: list[str] | None = None,
    ) -> dict:
        ref_val = self._parse_ref(
            row.get("reference"),
            present="reference" in row,
            default_if_missing=False,
            warnings=warnings,
            label="文档(%s)" % row.get("object_id"),
        )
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
            "reference": ref_val,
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
            has_more = len(rows) > limit
            rows = rows[:limit]
            return self._ok(
                keyword=raw_keyword,
                items=rows,
                count=len(rows),
                truncated=has_more,
                has_more=has_more,
                complete=True,
                warnings=[],
                errors=[],
                elapsed_ms=0,
                source="fixture_readonly",
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "query_product":
            raw_keyword = str(cmd.get("keyword") or "").strip()
            if not raw_keyword:
                raise CaxaError("keyword is required", stage="query_product")
            raw_keyword = raw_keyword[:200]
            keyword = raw_keyword.casefold()
            matched = []
            for row in self.products:
                pname = str(row.get("name") or "")
                if keyword in pname.casefold():
                    matched.append(
                        {
                            "object_id": int(row["object_id"]),
                            "identity": str(row.get("identity") or ""),
                            "name": pname,
                        }
                    )
            matched.sort(
                key=lambda item: (
                    0 if item["name"].casefold() == keyword else 1,
                    len(item["name"]),
                    item["name"],
                    int(item["object_id"]),
                )
            )
            matched = matched[:500]
            return self._ok(
                keyword=raw_keyword,
                items=matched,
                count=len(matched),
                source="fixture_readonly",
                complete=True,
                warnings=[],
                errors=[],
                elapsed_ms=0,
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "part_basic_by_id":
            part_id = int(cmd.get("part_id") or 0)
            if part_id <= 0:
                raise CaxaError("part_id must be positive", stage="part_basic_by_id")
            part = self.part_by_id.get(part_id)
            if part is None:
                raise CaxaError(
                    "part not found: %s" % part_id, stage="part_basic_by_id"
                )
            class_id = int(part.get("class_id") or 1019)
            identity = str(part.get("identity") or "")
            part_name = str(part.get("name") or "")
            part_dict = {
                "object_id": part_id,
                "class_id": class_id,
                "identity": identity,
                "name": part_name,
                "MaterialNo": str(part.get("MaterialNo") or ""),
                "description": str(part.get("description") or ""),
                "creator": str(part.get("creator") or ""),
                "creationdate": str(part.get("creationdate") or ""),
                "lastmodifier": str(part.get("lastmodifier") or ""),
                "lastmodifydate": str(part.get("lastmodifydate") or ""),
            }
            return self._ok(
                part_id=part_id,
                part=part_dict,
                object_id=part_id,
                class_id=class_id,
                identity=identity,
                name=part_name,
                source="fixture_readonly",
                complete=True,
                warnings=[],
                errors=[],
                elapsed_ms=0,
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "part_parents_sql":
            part_id = int(cmd.get("part_id") or 0)
            if part_id <= 0:
                raise CaxaError("part_id must be positive", stage="part_parents_sql")
            warnings: list[str] = []
            parents = self._part_parents(part_id, warnings=warnings)
            return self._ok(
                part_id=part_id,
                parents=parents,
                count=len(parents),
                source="fixture_readonly",
                complete=True,
                warnings=warnings,
                errors=[],
                elapsed_ms=0,
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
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
            nav_warnings: list[str] = []
            all_parents = self._part_parents(part_id, warnings=nav_warnings)
            own_parents = [
                row for row in all_parents if row.get("reference") is False
            ]
            children = self._part_children(part_id, warnings=nav_warnings)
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
                own_parents=own_parents,
                children=children,
                products=products,
                warnings=nav_warnings,
            )
        if name == "query_part_documents":
            part_id = int(cmd["part_id"])
            doc_warnings: list[str] = []
            documents = [
                self._document_item(row, warnings=doc_warnings)
                for row in self.documents_by_part.get(part_id, [])
            ]
            return self._ok(
                part_id=part_id,
                count=len(documents),
                documents=documents,
                warnings=doc_warnings,
                errors=[],
                complete=True,
                elapsed_ms=0,
                source="fixture_readonly",
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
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
            force_refresh = bool(cmd.get("force_refresh"))
            if force_refresh or self._folder_index_built_at <= 0.0:
                self._folder_index_built_at = time.time()
            return self._ok(
                items=self.folders,
                complete=True,
                errors=[],
                built_at=self._folder_index_built_at,
                elapsed_ms=0,
                session_generation=self._session_generation,
                protocol_version=PROTOCOL_VERSION,
            )
        if name == "product_folder_paths":
            product_id = int(cmd["product_id"])
            force_refresh = bool(cmd.get("force_refresh"))
            if force_refresh or self._folder_paths_built_at <= 0.0:
                self._folder_paths_built_at = time.time()
            product = self.product_by_id.get(product_id, {})
            return self._ok(
                product_id=product_id,
                paths=list(product.get("folder_paths") or []),
                complete=True,
                errors=[],
                built_at=self._folder_paths_built_at,
                elapsed_ms=0,
                session_generation=self._session_generation,
                protocol_version=PROTOCOL_VERSION,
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
            warnings: list[str] = []
            for link in self.product_part_links:
                product_id = int(link["product_id"])
                if product_id not in ids:
                    continue
                part = self.part_by_id[int(link["part_id"])]
                if product_id not in grouped:
                    grouped[product_id] = []
                    order.append(product_id)
                link_id = int(link.get("link_id") or 0)
                link_class_id = int(link.get("link_class_id") or 1036)
                ref_val = self._parse_ref(
                    link.get("reference"),
                    present="reference" in link,
                    default_if_missing=False,
                    warnings=warnings,
                    label="产品根零件关系(link_id=%s)" % link_id,
                )
                row = self._part_item(part)
                row["link_id"] = link_id
                row["link_class_id"] = link_class_id
                row["reference"] = ref_val
                grouped[product_id].append(row)
            items = [
                {
                    "product_id": product_id,
                    "root_parts": grouped[product_id],
                }
                for product_id in order
            ]
            return self._ok(items=items, warnings=warnings)
        if name == "product_root_parts_sql":
            product_id = int(cmd.get("product_id") or 0)
            if product_id <= 0:
                raise CaxaError(
                    "product_id must be positive", stage="product_root_parts_sql"
                )
            warnings = []
            items = []
            for link in self.product_part_links:
                if int(link["product_id"]) != product_id:
                    continue
                part = self.part_by_id.get(int(link["part_id"]))
                if part is None:
                    continue
                link_id = int(link.get("link_id") or 0)
                link_class_id = int(link.get("link_class_id") or 1036)
                ref_val = self._parse_ref(
                    link.get("reference"),
                    present="reference" in link,
                    default_if_missing=False,
                    warnings=warnings,
                    label="根零件关系(link_id=%s)" % link_id,
                )
                items.append(
                    {
                        "object_id": int(part["object_id"]),
                        "identity": str(part.get("identity") or ""),
                        "name": str(part.get("name") or ""),
                        "link_id": link_id,
                        "link_class_id": link_class_id,
                        "reference": ref_val,
                    }
                )
            items.sort(key=lambda r: (r["identity"], int(r["object_id"])))
            return self._ok(
                product_id=product_id,
                items=items,
                count=len(items),
                source="fixture_readonly",
                complete=True,
                warnings=warnings,
                errors=[],
                elapsed_ms=0,
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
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
        if name == "find_part_relation":
            parent_id = int(cmd.get("parent_id") or 0)
            child_id = int(cmd.get("child_id") or 0)
            if parent_id <= 0 or child_id <= 0:
                raise CaxaError(
                    "parent_id and child_id must be positive",
                    stage="find_part_relation",
                )
            if (
                parent_id not in self.part_by_id
                or child_id not in self.part_by_id
            ):
                raise CaxaError(
                    "part not found",
                    stage="find_part_relation",
                )
            match = next(
                (
                    link
                    for link in self.part_part_links
                    if int(link.get("parent_id") or 0) == parent_id
                    and int(link.get("child_id") or 0) == child_id
                ),
                None,
            )
            warnings: list[str] = []
            reference = None
            if match is not None:
                reference = self._parse_ref(
                    match.get("reference"),
                    present="reference" in match,
                    default_if_missing=None,
                    warnings=warnings,
                    label="Part关系(parent_id=%s, child_id=%s)"
                    % (parent_id, child_id),
                )
            return self._ok(
                contract="part_relation_v1",
                parent_id=parent_id,
                child_id=child_id,
                exists=match is not None,
                reference=reference,
                link_id=int(match.get("link_id") or 0) if match else 0,
                link_class_id=(
                    int(match.get("link_class_id") or 1037)
                    if match
                    else 0
                ),
                source="fixture_readonly",
                complete=True,
                warnings=warnings,
                errors=[],
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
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
            warnings: list[str] = []
            children = self._part_children_eap(part_id, warnings=warnings)
            return self._ok(
                part_id=part_id,
                identity=part.get("identity") or "",
                children=children,
                count=len(children),
                warnings=warnings,
                complete=True,
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "part_children_page":
            part_id = int(cmd["part_id"])
            start = max(0, int(cmd.get("start") or 0))
            raw_limit = cmd.get("limit")
            limit = max(1, min(500, int(raw_limit))) if raw_limit is not None else 100
            part = self.part_by_id.get(part_id)
            if part is None:
                raise CaxaError("part not found: %s" % part_id, stage="part_children_page")
            warnings = []
            children = self._part_children_eap(part_id, warnings=warnings)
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
                warnings=warnings,
                complete=True,
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "part_children_sql":
            part_id = int(cmd["part_id"])
            if part_id <= 0:
                raise CaxaError(
                    "part_id must be positive", stage="part_children_sql"
                )
            warnings = []
            children = self._part_children(part_id, warnings=warnings)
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
                    "complete": True,
                    "warnings": warnings,
                    "errors": [],
                    "elapsed_ms": 0,
                    "has_more": has_more,
                    "observed_at": time.time(),
                    "protocol_version": PROTOCOL_VERSION,
                    "session_generation": self._session_generation,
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
                complete=True,
                warnings=warnings,
                errors=[],
                elapsed_ms=0,
                observed_at=time.time(),
                protocol_version=PROTOCOL_VERSION,
                session_generation=self._session_generation,
            )
        if name == "find_products_by_part":
            part_id = int(cmd.get("part_id") or 0)
            identity = str(cmd.get("identity") or "").strip().casefold()
            limit = max(1, int(cmd.get("limit") or 20))
            matched_part_ids = []
            if part_id > 0:
                matched_part_ids.append(part_id)
            elif identity:
                for row in self.parts:
                    if str(row.get("identity") or "").strip().casefold() == identity:
                        matched_part_ids.append(int(row["object_id"]))
            items = []
            seen_prods = set()
            for pid in matched_part_ids:
                for prod_id in self.products_by_part.get(pid, []):
                    if prod_id in seen_prods:
                        continue
                    product = self.product_by_id.get(prod_id)
                    if not product:
                        continue
                    seen_prods.add(prod_id)
                    items.append(
                        {
                            "object_id": prod_id,
                            "class_id": int(product.get("class_id") or 1012),
                            "class_name": "Product",
                            "IdentityNo": product.get("identity") or "",
                            "name": product.get("name") or "",
                            "folder_paths": list(product.get("folder_paths") or []),
                        }
                    )
                    if len(items) >= limit:
                        break
            return self._ok(identity=identity.upper(), items=items)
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
                items = []
                for product_id in self.products_by_part.get(object_id, []):
                    product = self.product_by_id.get(product_id)
                    if not product:
                        continue
                    items.append(
                        {
                            "class_name": "Product",
                            "object_id": product_id,
                            "IdentityNo": product.get("identity") or "",
                            "name": product.get("name") or "",
                            "folder_paths": list(product.get("folder_paths") or []),
                        }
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

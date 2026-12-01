"""Drawing tree construction, relation management, context menu, and inline editing."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import drawing_bundle
import upload_ui_logic as ui_logic
from ui import (
    KIND_LABEL,
    LINK_TYPE_LABEL,
    UPLOAD_COLUMN,
    UPGRADE_ONLY_COLUMN,
    resolve_upload_main_attr,
)
from upload_core import collect_machine_targets


class UploadTreeMixin:
    """Mixin implementing the upload drawing Treeview and inline editors."""

    def _build_drawing_tree(self, parent):
        columns = (
            "source", "page", "kind", "machine", "relation", "filename_state",
            "upload_sel", "upgrade_only", "status", "note",
        )
        tree_frame = ttk.Frame(parent, style="Panel.TFrame")
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            tree_frame, columns=columns, show="tree headings", height=12,
            displaycolumns=(
                "upload_sel", "upgrade_only", "relation", "filename_state", "status",
                "note", "kind", "machine", "source", "page",
            ),
            style="Drawings.Treeview",
        )
        for column, title, width in (
            ("#0", "图纸（图号 名称）", 292),
            ("source", "来源文件", 160),
            ("page", "页", 44),
            ("kind", "文档类型", 112),
            ("machine", "所属图号 / 预计上级", 230),
            ("relation", "关系", 145),
            ("filename_state", "命名", 68),
            ("upload_sel", "上传", 50),
            ("upgrade_only", "借用处理", 102),
            ("status", "状态", 128),
            ("note", "结果 / 备注", 230),
        ):
            self.tree.heading(column, text=title, anchor="w")
            self.tree.column(column, width=width, minwidth=min(width, 100), stretch=False)
        self.tree.tag_configure("invalid", foreground="#a51232")
        self.tree.tag_configure("parent_warning", foreground="#b45309")
        self.tree.tag_configure("drop_target", background="#d4effb")
        self.tree.tag_configure("product_group", font=("Segoe UI", 9, "bold"))
        y_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)
        self.tree.bind("<Button-1>", self._toggle_upload)
        self.tree.bind("<ButtonPress-1>", self._begin_row_drag, add="+")
        self.tree.bind("<B1-Motion>", self._begin_row_drag_motion, add="+")
        self.tree.bind("<ButtonRelease-1>", self._finish_row_drag, add="+")
        self.tree.bind("<Escape>", self._cancel_row_drag, add="+")
        self.tree.bind("<FocusOut>", self._cancel_row_drag, add="+")
        self.tree.bind("<Button-3>", self._show_row_menu)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        ttk.Label(
            parent, style="Source.TLabel",
            text=(
                "拖入 PDF 或 PDF 文件夹 · 图纸命名：图号 名称.pdf｜工艺文档：图号.pdf"
                " · 双击系列产品名称编辑，回车保存"
            ),
        ).pack(anchor="w", pady=(6, 0))

    def _drawing_column_at(self, x: int) -> str:
        display_column = self.tree.identify_column(x)
        if not display_column:
            return ""
        return self.tree.column(display_column, "id")

    def refresh_tree(self):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        logic = resolve_upload_main_attr("ui_logic", ui_logic)
        collect_targets = resolve_upload_main_attr(
            "collect_machine_targets", collect_machine_targets
        )

        selected_rows = self.tree.selection()
        selected_products = {
            self._tree_product_nodes[row] for row in selected_rows
            if row in self._tree_product_nodes
        }
        selected_codes = {
            self._tree_codes.get(row) for row in selected_rows if self._tree_codes.get(row)
        }
        collapsed = {
            code
            for iid, code in self._tree_codes.items()
            if self.tree.parent(iid) and not self.tree.item(iid, "open")
        }
        self.tree.delete(*self.tree.get_children())
        self._tree_items = {}
        self._tree_relations = {}
        self._tree_codes = {}
        self._tree_product_groups = {}
        self._tree_product_nodes = {}

        batch: dict[str, dict] = {}
        for index, item in enumerate(self.items):
            problems = bundle_mod.item_problems(item, check_content=False)
            warnings = bundle_mod.filename_warnings(item)
            item["filename_valid"] = not problems
            item["filename_warnings"] = warnings
            if problems:
                item["filename_error"] = "；".join(problems)
                item["upload_sel"] = False
                if item.get("status") in ("", "待上传", "待上传（次级条目）"):
                    item["status"] = "文件名不符合"
            else:
                item["filename_error"] = "；".join(warnings)
                if item.get("status") == "文件名不符合":
                    item["status"] = "待上传（次级条目）" if item.get("borrow") else "待上传"
                    item["upload_sel"] = True
            item["_tree_problem"], item["_tree_warning"] = problems, warnings
            code = bundle_mod.normalize_code(item.get("code"))
            if code:
                batch.setdefault(code, item)

        machine_targets = {
            target["machine"]: target
            for target in collect_targets(self.items)
            if target.get("family") == "03"
        }

        grouped: dict[str, list[dict]] = {}
        for relation in self.relations:
            parent = bundle_mod.normalize_code(relation.get("parent_code"))
            child = bundle_mod.normalize_code(relation.get("child_code"))
            if parent and child:
                grouped.setdefault(parent, []).append(relation)
        planned_parents = logic.relation_parent_preview_by_code(
            self.items, self.relations
        )

        child_codes = {
            bundle_mod.normalize_code(rel.get("child_code"))
            for rel in self.relations
            if bundle_mod.normalize_code(rel.get("child_code"))
        }
        root_codes = list(
            dict.fromkeys(
                bundle_mod.normalize_code(item.get("code"))
                for item in self.items
                if bundle_mod.normalize_code(item.get("code")) not in child_codes
            )
        )
        root_codes.extend(
            parent for parent in sorted(grouped) if parent not in batch and parent not in child_codes
        )

        row_number = 0
        rendered_codes = set()
        folder_groups: dict[str, str] = {}

        def insert_product_group(
            folder_path: str,
            parent_iid: str = "",
        ) -> str:
            nonlocal row_number
            row_number += 1
            iid = "g%d" % row_number
            folder_name = folder_path.rsplit("/", 1)[-1]
            label = "产品目录 %s" % folder_name
            self.tree.insert(
                parent_iid,
                "end",
                iid=iid,
                text=label,
                values=(
                    "CAXA 产品目录",
                    "",
                    "系列目录",
                    folder_path,
                    "产品父级",
                    "",
                    "—",
                    "",
                    "待关联",
                    "",
                ),
                tags=("product_group",),
                open=True,
            )
            self._tree_items[iid] = None
            self._tree_relations[iid] = None
            self._tree_codes[iid] = ""
            self._tree_product_groups[iid] = folder_path
            return iid

        def insert_product_node(folder_iid: str, code: str, item: dict) -> str:
            nonlocal row_number
            row_number += 1
            iid = "r%d" % row_number
            product_name = str(item.get("series_product_name") or "").strip()
            required = code in self._series_product_required_codes
            label = "系列产品 %s" % (product_name or "（未命名）")
            self.tree.insert(
                folder_iid,
                "end",
                iid=iid,
                text=label,
                values=(
                    "CAXA 产品",
                    "",
                    "系列产品",
                    code,
                    "产品父级",
                    "",
                    "—",
                    "",
                    "必填" if required and not product_name else (
                        "已命名" if product_name else "名称待填写"
                    ),
                    product_name,
                ),
                tags=("product_group",),
                open=True,
            )
            self._tree_items[iid] = None
            self._tree_relations[iid] = None
            self._tree_codes[iid] = ""
            self._tree_product_nodes[iid] = code
            return iid

        product_nodes: dict[str, str] = {}

        def ensure_product_node(code: str) -> str:
            code = bundle_mod.normalize_code(code)
            if code in product_nodes:
                return product_nodes[code]
            target = machine_targets.get(code) or {}
            item = self._series_product_plan_item(code) or {}
            folder_name = (
                str(target.get("series_product_folder") or "").strip()
                or str(item.get("series_product_folder") or "").strip()
                or bundle_mod.series_product_folder(code)
                or "未指定系列"
            )
            item["series_product_folder"] = folder_name
            parent_group = ""
            parts = [
                part.strip()
                for part in folder_name.replace("\\", "/").split("/")
                if part.strip()
            ]
            for index in range(len(parts)):
                folder_path = "/".join(parts[: index + 1])
                group_iid = folder_groups.get(folder_path)
                if group_iid is None:
                    group_iid = insert_product_group(
                        folder_path,
                        parent_group,
                    )
                    folder_groups[folder_path] = group_iid
                parent_group = group_iid
            product_iid = insert_product_node(
                parent_group, code, item
            )
            product_nodes[code] = product_iid
            return product_iid

        def insert_node(
            code: str,
            parent_iid: str = "",
            relation: dict | None = None,
            ancestors: tuple[str, ...] = (),
        ):
            nonlocal row_number
            if not code or code in ancestors:
                return
            item = batch.get(code)
            row_number += 1
            iid = "n%d" % row_number
            name = str(item.get("name") or "") if item else ""
            label = " ".join(value for value in (code, name) if value)
            if item:
                problems = item.pop("_tree_problem", [])
                warnings = item.pop("_tree_warning", [])
                relation_label = ""
                if relation is not None:
                    link_type = str(relation.get("link_type") or "borrow")
                    relation_label = LINK_TYPE_LABEL.get(link_type, link_type)
                    if relation.get("existing_relation"):
                        relation_label += (
                            " [已有归属关系]"
                            if link_type == "own"
                            else " [已有借用关系]"
                        )
                    elif relation.get("existing_original"):
                        relation_label += " [已有原件→借用]"
                    if logic.is_batch_undoable_borrow(relation):
                        relation_label += " [本批新建]"
                    if relation.get("manual_override"):
                        relation_label += " [人工]"
                kind_text = KIND_LABEL.get(
                    item.get("kind"), item.get("kind", "")
                )
                if item.get("existing_relation"):
                    kind_text += (
                        "（已有归属关系）"
                        if item.get("existing_relation_type") == "own"
                        else "（已有借用关系）"
                    )
                elif item.get("existing_original"):
                    kind_text += "（已有原件）"
                upgrade_only_text = ""
                if (
                    item.get("existing_original")
                    and str(item.get("kind") or "") == "component"
                ):
                    if item.get("existing_relation") and item.get("upgrade_only"):
                        upgrade_only_text = "☑ 仅升版"
                    else:
                        upgrade_only_text = (
                            "☑ 不借用"
                            if item.get("upgrade_only")
                            else "☐ 按计划借用"
                        )
                planned_parent = planned_parents.get(code)
                machine_text = str(item.get("machine", ""))
                if planned_parent:
                    machine_text = logic.format_relation_parent_preview(
                        planned_parent
                    )
                values = (
                    item.get("source", ""),
                    item.get("page", ""),
                    kind_text,
                    machine_text,
                    relation_label or ("父级" if grouped.get(code) else ""),
                    "异常" if problems else ("需规范" if warnings else "合规"),
                    "是" if item.get("upload_sel", True) else "否",
                    upgrade_only_text,
                    item.get("status", ""),
                    item.get("note", "") or item.get("filename_error", ""),
                )
                if problems:
                    tags = ("invalid",)
                elif planned_parent and planned_parent.get("warnings"):
                    tags = ("parent_warning",)
                else:
                    tags = ()
            else:
                link_type = str((relation or {}).get("link_type") or "borrow")
                relation_label = LINK_TYPE_LABEL.get(link_type, link_type)
                if (relation or {}).get("manual_override"):
                    relation_label += " [人工]"
                if (relation or {}).get("existing_relation"):
                    relation_label += (
                        " [已有归属关系]"
                        if link_type == "own"
                        else " [已有借用关系]"
                    )
                elif (relation or {}).get("existing_original"):
                    relation_label += " [已有原件→借用]"
                if logic.is_batch_undoable_borrow(relation):
                    relation_label += " [本批新建]"
                values = (
                    "设计树节点",
                    "",
                    "外部节点",
                    code if code.startswith("03.") else "",
                    relation_label,
                    "",
                    "—",
                    "",
                    (relation or {}).get("link_status", "") or "待处理",
                    (relation or {}).get("note", ""),
                )
                tags = ("external",)
            self.tree.insert(
                parent_iid,
                "end",
                iid=iid,
                text=label,
                values=values,
                tags=tags,
                open=code not in collapsed,
            )
            self._tree_items[iid] = item
            self._tree_relations[iid] = relation
            self._tree_codes[iid] = code
            rendered_codes.add(code)
            for child_relation in grouped.get(code, []):
                child = bundle_mod.normalize_code(
                    child_relation.get("child_code")
                )
                insert_node(
                    child,
                    iid,
                    child_relation,
                    ancestors + (code,),
                )

        def insert_root(code: str) -> None:
            if not code or code in rendered_codes:
                return
            item = batch.get(code)
            if code in machine_targets:
                product_iid = ensure_product_node(code)
                insert_node(code, product_iid)
            elif item and str(item.get("kind") or "") == "process_doc":
                machine = bundle_mod.normalize_code(item.get("machine"))
                if machine in machine_targets:
                    insert_node(code, ensure_product_node(machine))
                else:
                    insert_node(code)
            else:
                insert_node(code)

        for code in root_codes:
            insert_root(code)
        for item in self.items:
            code = bundle_mod.normalize_code(item.get("code"))
            if code and code not in rendered_codes:
                insert_root(code)

        restored = [iid for iid, code in self._tree_codes.items() if code in selected_codes]
        restored.extend(
            iid for iid, code in self._tree_product_nodes.items() if code in selected_products
        )
        if restored:
            self.tree.selection_set(*restored)
            self.tree.see(restored[0])

    def _batch_codes(self) -> set[str]:
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        return {
            bundle_mod.normalize_code(it.get("code"))
            for it in self.items
            if bundle_mod.is_valid_code(it.get("code"))
        }

    def _add_relation(
        self,
        parent_code: str,
        child_code: str,
        *,
        link_type: str | None = None,
        source: str = "manual",
        manual_override: bool = False,
        link_only: bool = False,
        refresh: bool = True,
    ) -> bool:
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        parent = bundle_mod.normalize_code(parent_code)
        child = bundle_mod.normalize_code(child_code)
        if (
            not bundle_mod.is_valid_code(parent)
            or not bundle_mod.is_valid_code(child)
            or parent == child
        ):
            return False
        resolved_type = (
            link_type
            if link_type in ("own", "borrow")
            else bundle_mod.default_link_type(parent, child, self._batch_codes())
        )
        for existing in self.relations:
            if (
                bundle_mod.normalize_code(existing.get("parent_code")) == parent
                and bundle_mod.normalize_code(existing.get("child_code")) == child
            ):
                if manual_override or link_type in ("own", "borrow"):
                    existing["link_type"] = resolved_type
                    existing["manual_override"] = bool(manual_override)
                if link_only:
                    existing["link_only"] = True
                self._sync_relation_item_fields()
                if refresh:
                    self.refresh_relations()
                return False

        # A drawing has at most one ownership parent.  Moving its ownership
        # replaces that edge, while borrow references to machines or other
        # assemblies remain valid and may exist in parallel.
        if resolved_type == "own":
            self.relations = [
                existing
                for existing in self.relations
                if not (
                    bundle_mod.normalize_code(existing.get("child_code")) == child
                    and str(existing.get("link_type") or "") == "own"
                )
            ]
        relation = {
            "parent_code": parent,
            "child_code": child,
            "link_type": resolved_type,
            "source": source,
            "manual_override": bool(manual_override),
            "link_only": bool(link_only),
            "link_status": "",
        }
        self.relations.append(relation)
        if self.bundle is None:
            self.bundle = {
                "schema": "caxa-drawing-upload-bundle",
                "schema_version": 1,
                "items": self.items,
                "assemblies": [],
                "manual_borrows": self.manual_borrows,
                "relations": self.relations,
                "warnings": [],
            }
        self._ensure_batch_id()
        self.bundle["relations"] = self.relations
        self._sync_relation_item_fields()
        if refresh:
            self.refresh_relations()
        return True

    def _sync_relation_item_fields(self):
        """Project single-parent relations onto legacy item convenience fields."""
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        own_parent_by_child = {}
        borrow_parent_by_child = {}
        for relation in self.relations:
            child = bundle_mod.normalize_code(relation.get("child_code"))
            parent = bundle_mod.normalize_code(relation.get("parent_code"))
            if child and parent:
                if str(relation.get("link_type") or "") == "own":
                    own_parent_by_child[child] = parent
                elif str(relation.get("link_type") or "") == "borrow":
                    borrow_parent_by_child.setdefault(child, parent)
        for item in self.items:
            code = bundle_mod.normalize_code(item.get("code"))
            own_parent = own_parent_by_child.get(code, "")
            borrow_parent = borrow_parent_by_child.get(code, "")
            item["borrow"] = bool(borrow_parent)
            item["borrow_to"] = borrow_parent
            item["parent_code"] = own_parent
            status = str(item.get("status") or "")
            if item["borrow"] and status in ("", "待上传"):
                item["status"] = "待上传（次级条目）"
            elif not item["borrow"] and status == "待上传（次级条目）":
                item["status"] = "待上传"

    def _code_name_map(self):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        result = {}
        for item in self.items:
            code = bundle_mod.normalize_code(item.get("code"))
            if code:
                result[code] = str(item.get("name") or "")
        return result

    def refresh_relations(self):
        self.refresh_tree()

    def toggle_selected_relation_type(self):
        if self._blocked_by_busy():
            return
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        selection = self.tree.selection()
        if not selection:
            return
        rel = self._tree_relations.get(selection[0])
        if not rel:
            return
        current = str(rel.get("link_type") or "borrow")
        new_type = "borrow" if current == "own" else "own"
        child = bundle_mod.normalize_code(rel.get("child_code"))
        if new_type == "own":
            self.relations = [
                relation
                for relation in self.relations
                if relation is rel
                or not (
                    bundle_mod.normalize_code(relation.get("child_code"))
                    == child
                    and str(relation.get("link_type") or "") == "own"
                )
            ]
        rel["link_type"] = new_type
        rel["manual_override"] = True
        self._sync_relation_item_fields()
        if self.bundle is not None:
            self.bundle["relations"] = self.relations
        self.refresh_tree()
        self.log(
            "关系类型已手动切换：%s ← %s 设为【%s】"
            % (
                rel.get("parent_code"),
                rel.get("child_code"),
                LINK_TYPE_LABEL.get(new_type, new_type),
            )
        )

    def delete_selected_relation(self):
        if self._blocked_by_busy():
            return
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        selection = self.tree.selection()
        if not selection:
            return
        row = selection[0]
        rel = self._tree_relations.get(row)
        if rel:
            self._remove_relations([rel])
            if self.bundle is not None:
                self.bundle["relations"] = self.relations
            self.refresh_tree()
            return
        parent = self._tree_codes.get(row)
        if parent:
            removed = [
                rel for rel in self.relations
                if bundle_mod.normalize_code(rel.get("parent_code")) == parent
            ]
            self._remove_relations(removed)
            if self.bundle is not None:
                self.bundle["relations"] = self.relations
            self.refresh_tree()
            self.log("已删除父级 %s 下的 %d 条关系" % (parent, len(removed)))

    def _remove_relations(self, relations: list[dict]):
        """Canonical removal: relations list and item convenience fields."""
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        pairs = {
            (
                bundle_mod.normalize_code(rel.get("parent_code")),
                bundle_mod.normalize_code(rel.get("child_code")),
            )
            for rel in relations
        }
        self.relations = [
            rel for rel in self.relations
            if (
                bundle_mod.normalize_code(rel.get("parent_code")),
                bundle_mod.normalize_code(rel.get("child_code")),
            )
            not in pairs
        ]
        remaining_own: dict[str, str] = {}
        remaining_borrow: dict[str, str] = {}
        for rel in self.relations:
            child = bundle_mod.normalize_code(rel.get("child_code"))
            parent = bundle_mod.normalize_code(rel.get("parent_code"))
            if child and parent:
                if str(rel.get("link_type") or "") == "own":
                    remaining_own[child] = parent
                elif str(rel.get("link_type") or "") == "borrow":
                    remaining_borrow.setdefault(child, parent)
        removed_children = {child for _, child in pairs}
        for item in self.items:
            code = bundle_mod.normalize_code(item.get("code"))
            if code in removed_children:
                own_parent = remaining_own.get(code, "")
                borrow_parent = remaining_borrow.get(code, "")
                item["borrow"] = bool(borrow_parent)
                item["borrow_to"] = borrow_parent
                item["parent_code"] = own_parent

    def _show_row_menu(self, event):
        tk_mod = resolve_upload_main_attr("tk", tk)
        logic = resolve_upload_main_attr("ui_logic", ui_logic)

        row = self.tree.identify_row(event.y)
        if not row:
            return
        selected = set(self.tree.selection())
        if row not in selected:
            self.tree.selection_set(row)
        item = self._tree_items.get(row)
        product_code = self._tree_product_nodes.get(row, "")
        series_path = self._tree_product_groups.get(row, "")
        relation = self._tree_relations.get(row)
        code = self._tree_codes.get(row, "")
        previous_menu = getattr(self, "_row_menu", None)
        destroy_menu = getattr(previous_menu, "destroy", None)
        if callable(destroy_menu):
            try:
                destroy_menu()
            except tk.TclError:
                pass
        menu = tk_mod.Menu(self, tearoff=False)
        self._row_menu = menu
        if series_path:
            menu.add_command(
                label="修改上传目标系列…",
                command=lambda: self._begin_inline_edit(row, mode="series"),
            )
        elif product_code:
            menu.add_command(
                label="修改/新建计划产品名称…",
                command=lambda: self._begin_inline_edit(row, mode="product"),
            )
            menu.add_command(
                label="修改完整信息…",
                command=self._edit_item,
            )
        elif item is not None:
            menu.add_command(
                label="原地重命名 / 修改文件名…",
                command=lambda: self._begin_inline_edit(row, mode="filename"),
            )
            menu.add_command(
                label="修改完整信息…",
                command=self._edit_item,
            )
        if code:
            menu.add_command(
                label="借用已有零件…",
                command=lambda: self.add_relation_dialog(code),
            )
        if item is not None:
            menu.add_command(
                label="规范文件名",
                command=self.normalize_filenames,
            )
            menu.add_separator()
            menu.add_command(
                label="从列表中删除所选图纸",
                command=self.delete_selected_drawings,
            )
        if relation is not None:
            menu.add_separator()
            menu.add_command(
                label="切换归属 / 借用",
                command=self.toggle_selected_relation_type,
            )
            menu.add_command(
                label="从计划中移除此关系",
                command=self.delete_selected_relation,
            )
            if logic.is_batch_undoable_borrow(relation):
                menu.add_command(
                    label="撤回 CAXA 借用（仅限本批）…",
                    command=lambda rel=relation: self.undo_selected_batch_borrow(rel),
                )
        elif code and any(relation.get("parent_code") == code for relation in self.relations):
            menu.add_separator()
            menu.add_command(
                label="从计划中移除此上级的所有关系",
                command=self.delete_selected_relation,
            )
        menu.tk_popup(event.x_root, event.y_root)

    def delete_selected_drawings(self):
        """Remove selected drawing rows from the upload plan only."""
        if self._blocked_by_busy():
            return
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        logic = resolve_upload_main_attr("ui_logic", ui_logic)

        selected_items = [
            item
            for row in self.tree.selection()
            if (item := self._tree_items.get(row)) is not None
        ]
        if not selected_items:
            msgbox.showinfo("从列表删除图纸", "请先选中要移除的图纸行。")
            return
        removed_codes = {
            bundle_mod.normalize_code(item.get("code"))
            for item in selected_items
            if bundle_mod.normalize_code(item.get("code"))
        }
        answer = msgbox.askyesno(
            "从列表中删除所选图纸",
            "将从当前上传列表移除 %d 项图纸，并清理相关次级/借用关系。\n"
            "仅从列表移除，不改本地 PDF，也不删除 CAXA 远端对象。\n\n"
            "是否继续？" % len(removed_codes),
        )
        if not answer:
            return
        cleaned = logic.remove_planned_drawings(
            self.items,
            self.relations,
            self.manual_borrows,
            removed_codes,
        )
        self.items = cleaned["items"]
        self.relations = cleaned["relations"]
        self.manual_borrows = cleaned["manual_borrows"]
        remaining_products = logic.machine_product_codes(self.items)
        self._series_product_required_codes.intersection_update(
            remaining_products
        )
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
            self.bundle["manual_borrows"] = self.manual_borrows
        self.refresh_tree()
        removed_count = len(removed_codes)
        self.status_var.set("已从列表移除 %d 项图纸" % removed_count)
        self.log(
            "已从上传列表移除 %d 项图纸及关联关系；未修改本地文件或 CAXA"
            % removed_count
        )

    def _show_relation_menu(self, event):
        self._show_row_menu(event)

    def _toggle_upload(self, event):
        if self._blocked_by_busy():
            return
        if self.tree.identify("region", event.x, event.y) != "cell":
            return
        column = self._drawing_column_at(event.x)
        if column not in (UPLOAD_COLUMN, UPGRADE_ONLY_COLUMN):
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        item = self._tree_items.get(row)
        if item is None:
            return
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        if column == UPGRADE_ONLY_COLUMN:
            if not item.get("existing_original"):
                return
            item["upgrade_only"] = not bool(item.get("upgrade_only"))
            item["upgrade_only_user_set"] = True
            item["upgrade_only_defaulted"] = False
            if item["upgrade_only"]:
                self.status_var.set(
                    "%s：处理图纸，跳过归属和借用关系"
                    % bundle_mod.normalize_code(item.get("code"))
                )
            else:
                self.status_var.set(
                    "%s：处理图纸后，按上传计划借用"
                    % bundle_mod.normalize_code(item.get("code"))
                )
            self.refresh_tree()
            return
        if not item.get("filename_valid", True):
            msgbox.showwarning(
                "文件名不符合",
                "请先双击修改或点击“规范并预检”修正后再勾选。",
            )
            return
        item["upload_sel"] = not bool(item.get("upload_sel", True))
        self.refresh_tree()

    def _item_by_code(self, code: str):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        code = bundle_mod.normalize_code(code)
        return next(
            (
                item for item in self.items
                if bundle_mod.normalize_code(item.get("code")) == code
            ),
            None,
        )

    def _series_product_items(self, code: str) -> list[dict]:
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        code = bundle_mod.normalize_code(code)
        if not code.startswith("03."):
            return []
        return [
            item for item in self.items
            if (
                (
                    str(item.get("kind") or "") == "machine_drawing"
                    and bundle_mod.normalize_code(item.get("code")) == code
                )
                or (
                    str(item.get("kind") or "") == "process_doc"
                    and bundle_mod.normalize_code(item.get("machine")) == code
                )
            )
        ]

    def _series_product_plan_item(self, code: str) -> dict | None:
        items = self._series_product_items(code)
        drawing = next(
            (
                item for item in items
                if str(item.get("kind") or "") == "machine_drawing"
            ),
            None,
        )
        return drawing or (items[0] if items else None)

    def _set_series_product_name(self, code: str, name: str):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        code = bundle_mod.normalize_code(code)
        name = str(name or "").strip()
        for item in self._series_product_items(code):
            item["series_product_name"] = name

    def _select_machine_code(self, code: str):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        code = bundle_mod.normalize_code(code)
        iid = next(
            (
                row for row, value in self._tree_product_nodes.items()
                if value == code
            ),
            "",
        )
        if not iid:
            iid = next(
                (
                    row for row, value in self._tree_codes.items()
                    if value == code
                ),
                "",
            )
        if not iid:
            iid = next(
                (
                    row for row, item in self._tree_items.items()
                    if item is not None
                    and str(item.get("kind") or "") == "process_doc"
                    and bundle_mod.normalize_code(item.get("machine")) == code
                ),
                "",
            )
        if iid:
            self.tree.selection_set(iid)
            self.tree.see(iid)
            self.tree.focus(iid)

    def _set_series_product_required(self, codes: set[str]):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        self._series_product_required_codes = {
            bundle_mod.normalize_code(code) for code in codes if code
        }
        self.refresh_tree()

    def _on_tree_double_click(self, event):
        """Edit only when double-clicking the row body, never its tree indicator."""
        try:
            if self.tree.identify("region", event.x, event.y) != "tree":
                return
            element = str(self.tree.identify_element(event.x, event.y) or "").lower()
            if "indicator" in element:
                return
        except tk.TclError:
            return
        row = self.tree.identify_row(event.y)
        if row in self._tree_product_nodes:
            self._begin_inline_edit(row, mode="product")
            return "break"
        self._edit_item(event)

    def _close_inline_editor(self):
        editor = self._inline_editor
        self._inline_editor = None
        self._inline_target = ""
        self._inline_mode = ""
        if editor is not None:
            try:
                editor.destroy()
            except tk.TclError:
                pass

    def _begin_inline_edit(self, row: str, mode: str = "filename"):
        if self._blocked_by_busy():
            return
        tk_mod = resolve_upload_main_attr("tk", tk)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)

        item = self._tree_items.get(row)
        product_code = self._tree_product_nodes.get(row, "")
        series_path = self._tree_product_groups.get(row, "")
        if mode == "product":
            item = self._series_product_plan_item(product_code)
        elif mode == "filename" and item is None:
            item = self._series_product_plan_item(product_code)
        if mode not in ("series", "product", "filename"):
            return
        if mode == "series":
            if not series_path:
                return
            initial = series_path
        else:
            if item is None:
                return
            initial = (
                str(item.get("series_product_name") or "").strip()
                if mode == "product"
                else " ".join(
                    value
                    for value in (
                        bundle_mod.normalize_code(item.get("code")),
                        str(item.get("name") or "").strip(),
                    )
                    if value
                )
            )
        if item is None and mode != "series":
            return
        self._close_inline_editor()
        self.tree.see(row)
        self.tree.update_idletasks()
        bbox = self.tree.bbox(row, "#0")
        if not bbox:
            return
        x, y, width, height = bbox
        editor = tk_mod.Entry(
            self.tree,
            borderwidth=1,
            relief="solid",
            font=("Segoe UI", 9),
        )
        editor.insert(0, initial)
        editor.place(x=x, y=y, width=max(width, 260), height=height)
        editor.selection_range(0, "end")
        editor.bind("<Return>", self._commit_inline_edit)
        editor.bind("<Escape>", self._cancel_inline_edit)
        editor.bind("<FocusOut>", self._commit_inline_edit)
        self._inline_editor = editor
        self._inline_target = product_code if mode == "product" else row
        self._inline_mode = mode
        editor.focus_set()

    def _cancel_inline_edit(self, _event=None):
        self._close_inline_editor()
        return "break"

    def _commit_inline_edit(self, _event=None):
        editor = self._inline_editor
        if editor is None:
            return "break"
        value = editor.get()
        target = self._inline_target
        mode = self._inline_mode
        self._close_inline_editor()
        if mode == "filename":
            self._apply_inline_filename(target, value)
        elif mode == "product":
            self._apply_inline_product(target, value)
        elif mode == "series":
            self._apply_inline_series(target, value)
        return "break"

    def _apply_inline_filename(self, row: str, value: str):
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        logic = resolve_upload_main_attr("ui_logic", ui_logic)

        item = self._tree_items.get(row)
        if item is None and row in self._tree_product_nodes:
            item = self._item_by_code(self._tree_product_nodes[row])
        if item is None:
            return
        text = str(value or "").strip()
        if text.lower().endswith(".pdf"):
            text = text[:-4].rstrip()
        code, name, parse_errors = bundle_mod.parse_drawing_filename(
            (text or "未命名") + ".pdf"
        )
        if parse_errors:
            msgbox.showwarning(
                "文件名不符合",
                "；".join(parse_errors),
            )
            return
        old_code = bundle_mod.normalize_code(item.get("code"))
        old_name = str(item.get("name") or "").strip()
        if code == old_code and name == old_name:
            return
        new_kind, inferred_machine = bundle_mod.infer_kind(code)
        new_machine = (
            inferred_machine
            if inferred_machine
            else (
                bundle_mod.normalize_code(item.get("machine"))
                if new_kind == "component"
                else ""
            )
        )
        candidate = dict(item)
        candidate.update(
            code=code,
            name=name,
            kind=new_kind,
            machine=new_machine,
        )
        if new_kind == "machine_drawing":
            candidate["series_product_folder"] = (
                str(item.get("series_product_folder") or "").strip()
                or bundle_mod.series_product_folder(code)
            )
        problems = bundle_mod.item_problems(candidate, check_content=False)
        if problems:
            msgbox.showwarning("信息不完整", "；".join(problems))
            return
        try:
            fingerprint = self._confirmed_pdf_fingerprint(item)
        except OSError as exc:
            msgbox.showwarning("读取 PDF 失败", str(exc), parent=self)
            return
        if fingerprint is None:
            return
        if old_code and old_code != code:
            for relation in self.relations:
                if bundle_mod.normalize_code(
                    relation.get("child_code")
                ) == old_code:
                    relation["child_code"] = code
                if bundle_mod.normalize_code(
                    relation.get("parent_code")
                ) == old_code:
                    relation["parent_code"] = code
            for other in self.items:
                if other is item:
                    continue
                if bundle_mod.normalize_code(
                    other.get("parent_code")
                ) == old_code:
                    other["parent_code"] = code
                if bundle_mod.normalize_code(
                    other.get("borrow_to")
                ) == old_code:
                    other["borrow_to"] = code
        item.update(candidate)
        item.update(fingerprint)
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
        logic.invalidate_item(item, "文件名已原地修改，需重新上传")
        self.refresh_tree()
        self.status_var.set("已原地修改文件名：%s" % text)
        self.log(self.status_var.get())

    def _apply_inline_product(self, code: str, value: str):
        members = self._series_product_items(code)
        if not members:
            return
        new_name = value.strip()
        if all(str(item.get("series_product_name") or "").strip() == new_name for item in members):
            return
        self._set_series_product_name(code, new_name)
        if self.bundle is not None:
            self.bundle["items"] = self.items
        self.refresh_tree()
        self.status_var.set(
            "已保存到当前上传计划：%s · %s" % (code, new_name or "已清空产品名称")
        )
        self.log(self.status_var.get())

    def _apply_inline_series(self, row: str, value: str):
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        old_path = str(self._tree_product_groups.get(row) or "").strip("/")
        target_path = str(value or "").strip().strip("/")
        if not old_path:
            return
        target_path = target_path.replace("\\", "/")
        if not target_path:
            msgbox.showwarning(
                "目标系列无效",
                "请填写上传时要挂载的系列目录路径。",
            )
            return
        if target_path == old_path:
            return
        for item in self.items:
            folder = str(item.get("series_product_folder") or "").strip("/")
            if folder == old_path:
                item["series_product_folder"] = target_path
            elif folder.startswith(old_path + "/"):
                item["series_product_folder"] = (
                    target_path + folder[len(old_path):]
                )
        if self.bundle is not None:
            self.bundle["items"] = self.items
            self.bundle["relations"] = self.relations
        self.refresh_tree()
        action = (
            "已修改上传计划系列；上传时目录必须已存在，"
            "Product 可在既有目录下复用或新建"
        )
        self.status_var.set(action)
        self.log("%s：%s → %s" % (action, old_path, target_path))

"""Upload-tab modal dialog helpers and item editor mixin."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import drawing_bundle
import upload_ui_logic as ui_logic
from ui import KIND_LABEL, KIND_VALUE, LINK_TYPE_LABEL, resolve_upload_main_attr
from ui.widgets import PlaceholderEntry


class UploadDialogsMixin:
    """Mixin implementing dialog centering, manual borrow dialog, and item edit dialog."""

    def _extract_code_text(self, text):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        value = str(text or "").strip()
        if not value:
            return ""
        return bundle_mod.normalize_code(value.split()[0])

    def add_relation_dialog(self, parent_code=""):
        if self._blocked_by_busy():
            return
        tk_mod = resolve_upload_main_attr("tk", tk)
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)

        selection = self.tree.selection()
        if not parent_code and selection:
            parent_code = self._tree_codes.get(selection[0], "")
        dialog = tk_mod.Toplevel(self)
        dialog.title("借用已有零件")
        dialog.transient(self)
        dialog.grab_set()
        form = ttk.Frame(dialog, padding=12)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="上级图号").grid(
            row=0, column=0, sticky="e", pady=4
        )
        parent_var = tk_mod.StringVar(value=parent_code)
        ttk.Entry(form, textvariable=parent_var, width=52).grid(
            row=0, column=1, sticky="w", pady=4
        )
        ttk.Label(form, text="借用零件图号").grid(
            row=1, column=0, sticky="e", pady=4
        )
        child_var = tk_mod.StringVar()
        child_entry = ttk.Entry(form, textvariable=child_var, width=52)
        child_entry.grid(row=1, column=1, sticky="w", pady=4)

        ttk.Label(
            form,
            text="请填写 CAXA 设计树里已有的零件图号。",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 8))

        def save():
            parent = bundle_mod.normalize_code(parent_var.get())
            child = self._extract_code_text(child_var.get())
            if not bundle_mod.is_valid_code(parent):
                msgbox.showwarning("上级图号无效", "请填写有效的上级图号。")
                return
            if not bundle_mod.is_valid_code(child):
                msgbox.showwarning(
                    "借用零件图号无效", "请输入 CAXA 设计树中已有的零件图号。"
                )
                return
            if not self._add_relation(
                parent,
                child,
                link_type="borrow",
                source="manual",
                manual_override=True,
                link_only=True,
            ):
                msgbox.showinfo("提示", "该借用关系已在上传计划中。")
            self.refresh_tree()
            self.log("已添加借用计划：%s ← %s" % (parent, child))
            dialog.destroy()

        ttk.Button(form, text="加入借用计划", command=save).grid(
            row=3, column=0, columnspan=2, pady=(6, 0)
        )
        self._center_dialog_on_parent(dialog)
        dialog.after(50, child_entry.focus_set)

    def _center_dialog_on_parent(self, dialog):
        dialog.update_idletasks()
        width = max(dialog.winfo_reqwidth(), dialog.winfo_width())
        height = max(dialog.winfo_reqheight(), dialog.winfo_height())
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _edit_item(self, _event=None):
        if self._blocked_by_busy():
            return
        tk_mod = resolve_upload_main_attr("tk", tk)
        msgbox = resolve_upload_main_attr("messagebox", messagebox)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        logic = resolve_upload_main_attr("ui_logic", ui_logic)
        placeholder_cls = resolve_upload_main_attr("PlaceholderEntry", PlaceholderEntry)

        selection = self.tree.selection()
        if not selection:
            return
        row = selection[0]
        item = self._tree_items.get(row)
        if item is None and row in self._tree_product_nodes:
            product_code = self._tree_product_nodes[row]
            item = next(
                (
                    candidate for candidate in self.items
                    if bundle_mod.normalize_code(candidate.get("code"))
                    == product_code
                ),
                None,
            )
        if item is None:
            if self._tree_relations.get(row) is not None:
                self.toggle_selected_relation_type()
            return
        old_code = bundle_mod.normalize_code(item.get("code"))
        old_parent = bundle_mod.normalize_code(
            item.get("parent_code") or item.get("borrow_to")
        )
        dialog = tk_mod.Toplevel(self)
        dialog.title("修改上传信息")
        dialog.transient(self)
        dialog.grab_set()
        form = ttk.Frame(dialog, padding=12)
        form.pack()
        values = {}
        for row, (key, label) in enumerate(
            (("code", "图号"), ("name", "图纸名称"),
             ("machine", bundle_mod.MACHINE_FIELD_LABEL))
        ):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="e", pady=3)
            value = tk_mod.StringVar(value=str(item.get(key) or ""))
            ttk.Entry(form, textvariable=value, width=44).grid(
                row=row, column=1, sticky="w", pady=3
            )
            values[key] = value

        ttk.Label(form, text="文档类型").grid(row=3, column=0, sticky="e", pady=3)
        kind_var = tk_mod.StringVar(value=KIND_LABEL.get(item.get("kind") or "component", "未知"))
        ttk.Combobox(
            form,
            textvariable=kind_var,
            values=tuple(KIND_LABEL.values()),
            state="readonly",
            width=41,
        ).grid(row=3, column=1, sticky="w", pady=3)

        ttk.Label(form, text="系列产品名称").grid(
            row=4, column=0, sticky="e", pady=3
        )
        series_name_var = tk_mod.StringVar(
            value=str(item.get("series_product_name") or "")
        )
        placeholder_cls(
            form,
            textvariable=series_name_var,
            placeholder="HW1.5-35(直连/水冷)",
            width=44,
        ).grid(
            row=4, column=1, sticky="w", pady=3
        )

        ttk.Label(form, text="系列产品目录").grid(
            row=5, column=0, sticky="e", pady=3
        )
        folder_value = (
            str(item.get("series_product_folder") or "").strip()
            or bundle_mod.series_product_folder(old_code)
        )
        series_folder_var = tk_mod.StringVar(value=folder_value)
        placeholder_cls(
            form,
            textvariable=series_folder_var,
            placeholder="HW系列",
            width=44,
        ).grid(
            row=5, column=1, sticky="w", pady=3
        )

        current_relation = next(
            (
                rel for rel in self.relations
                if bundle_mod.normalize_code(rel.get("child_code")) == old_code
            ),
            {},
        )
        current_link_type = str(current_relation.get("link_type") or "")
        if not current_link_type:
            current_link_type = (
                "own" if item.get("parent_code")
                else "borrow" if item.get("borrow")
                else ""
            )
        old_parent = bundle_mod.normalize_code(
            current_relation.get("parent_code")
            or item.get("borrow_to")
            or item.get("parent_code")
            or ""
        )
        link_type_labels = {"": "无上级关系", **LINK_TYPE_LABEL}
        link_type_var = tk_mod.StringVar(
            value=link_type_labels.get(current_link_type, "无上级关系")
        )
        ttk.Label(form, text="上级关系").grid(
            row=6, column=0, sticky="e", pady=3
        )
        ttk.Combobox(
            form,
            textvariable=link_type_var,
            values=tuple(link_type_labels.values()),
            state="readonly",
            width=41,
        ).grid(row=6, column=1, sticky="w", pady=3)
        ttk.Label(form, text="上级图号").grid(
            row=7, column=0, sticky="e", pady=3
        )
        borrow_to_var = tk_mod.StringVar(
            value=str(
                current_relation.get("parent_code")
                or item.get("borrow_to")
                or item.get("parent_code")
                or (item.get("machine") if item.get("borrow") else "")
                or ""
            )
        )
        ttk.Entry(form, textvariable=borrow_to_var, width=44).grid(
            row=7, column=1, sticky="w", pady=3
        )

        def save():
            new_code = bundle_mod.normalize_code(values["code"].get())
            new_name = values["name"].get().strip()
            new_machine = bundle_mod.normalize_code(values["machine"].get())
            new_kind = KIND_VALUE[kind_var.get()]
            new_series_name = series_name_var.get().strip()
            if new_kind != "machine_drawing":
                new_series_name = ""
                new_series_folder = ""
            else:
                new_series_folder = (
                    series_folder_var.get().strip().replace("\\", "/")
                    or bundle_mod.series_product_folder(new_code)
                )
            makes_process = bundle_mod.is_single_letter_process_code(new_code)
            if makes_process:
                new_name = ""
                if not new_machine:
                    new_machine = bundle_mod.process_machine_code(new_code)
                new_kind = "process_doc"
            new_link_type = next(
                (
                    key for key, label in link_type_labels.items()
                    if label == link_type_var.get()
                ),
                "",
            )
            new_borrow = new_link_type == "borrow"
            new_parent = bundle_mod.normalize_code(borrow_to_var.get())

            # Validate everything BEFORE touching the item, so a rejected edit
            # never leaves a half-applied row behind.
            candidate = dict(item)
            candidate.update(
                code=new_code,
                name=new_name,
                machine=new_machine,
                kind=new_kind,
                series_product_name=new_series_name,
                series_product_folder=new_series_folder,
            )
            problems = bundle_mod.item_problems(
                candidate,
                check_content=False,
                allow_unconfirmed_machine_override=True,
            )
            if problems:
                msgbox.showwarning("信息不完整", "；".join(problems))
                return
            if new_link_type and not bundle_mod.is_valid_code(new_parent):
                msgbox.showwarning(
                    "上级图号无效",
                    "选择归属或借用时，请填写有效的上级图号。",
                )
                return
            if new_borrow and new_parent.startswith("03."):
                candidate["machine"] = new_parent

            machine_override = bundle_mod.machine_override_candidate(
                candidate
            )
            if (
                machine_override
                and not bundle_mod.manual_machine_override_active(candidate)
            ):
                confirmed = msgbox.askyesno(
                    "确认人工修改",
                    "按工艺文档图号推导的所属整机或半成品图号：\n"
                    "%s\n\n"
                    "本次人工修改为：\n%s\n\n"
                    "确认按人工修改后的属性上传？"
                    % (
                        machine_override["inferred_machine"],
                        machine_override["confirmed_machine"],
                    ),
                )
                if not confirmed:
                    return
                candidate["manual_machine_override"] = dict(
                    machine_override
                )
            elif not machine_override:
                candidate.pop("manual_machine_override", None)

            problems = bundle_mod.item_problems(
                candidate, check_content=False
            )
            if problems:
                msgbox.showwarning("信息不完整", "；".join(problems))
                return

            old_name = str(item.get("name") or "").strip()
            old_kind = str(item.get("kind") or "")
            old_machine = bundle_mod.normalize_code(item.get("machine"))
            changed = (
                old_code,
                old_name,
                old_kind,
                old_machine,
                old_parent,
                current_link_type,
                str(item.get("series_product_name") or "").strip(),
                str(item.get("series_product_folder") or "").strip(),
            ) != (
                new_code,
                new_name,
                new_kind,
                candidate["machine"],
                new_parent if new_link_type else "",
                new_link_type,
                new_series_name,
                new_series_folder,
            )
            if not changed:
                dialog.destroy()
                return

            # Migrate the canonical graph: incoming (child) and outgoing
            # (parent) edges follow the renamed code; the previous parent edge
            # is dropped when it no longer applies.  Legacy item.parent_code is
            # derived from the canonical edge, never re-imported.
            if new_code and old_code and old_code != new_code:
                for relation in self.relations:
                    if bundle_mod.normalize_code(relation.get("child_code")) == old_code:
                        relation["child_code"] = new_code
                    if bundle_mod.normalize_code(relation.get("parent_code")) == old_code:
                        relation["parent_code"] = new_code
                for other in self.items:
                    if other is item:
                        continue
                    if bundle_mod.normalize_code(other.get("parent_code")) == old_code:
                        other["parent_code"] = new_code
                    if bundle_mod.normalize_code(other.get("borrow_to")) == old_code:
                        other["borrow_to"] = new_code
            if old_parent and (not new_link_type or new_parent != old_parent):
                self.relations = [
                    rel for rel in self.relations
                    if not (
                        bundle_mod.normalize_code(rel.get("parent_code")) == old_parent
                        and bundle_mod.normalize_code(rel.get("child_code")) == new_code
                    )
                ]

            item.update(
                code=new_code,
                name=new_name,
                machine=candidate["machine"],
                kind=new_kind,
                borrow=new_borrow,
                borrow_to=new_parent if new_borrow else "",
                parent_code=new_parent if new_link_type == "own" else "",
                series_product_name=new_series_name,
                series_product_folder=new_series_folder,
            )
            if candidate.get("manual_machine_override"):
                item["manual_machine_override"] = dict(
                    candidate["manual_machine_override"]
                )
            else:
                item.pop("manual_machine_override", None)
            if new_kind == "machine_drawing":
                self._set_series_product_name(new_code, new_series_name)
            if new_link_type and new_parent:
                self._add_relation(
                    new_parent,
                    new_code,
                    link_type=new_link_type,
                    source="manual",
                    manual_override=True,
                    refresh=False,
                )
            if self.bundle is not None:
                self.bundle["relations"] = self.relations
            item["ok"] = bool(item.get("code"))
            logic.invalidate_item(item, "条目已修改，需重新上传")
            self.refresh_tree()
            dialog.destroy()

        ttk.Button(form, text="保存", command=save).grid(
            row=8, column=0, columnspan=2, pady=(10, 0)
        )
        self._center_dialog_on_parent(dialog)

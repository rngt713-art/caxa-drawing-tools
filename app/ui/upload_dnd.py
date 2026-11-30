"""External file drop and internal tree row drag-and-drop mixin."""

from __future__ import annotations

import tkinter as tk

import drawing_bundle
from ui import UPLOAD_COLUMN, UPGRADE_ONLY_COLUMN, resolve_upload_main_attr


class UploadDragDropMixin:
    """Mixin implementing DND_FILES drops and internal tree drag-and-drop."""

    def _on_drop(self, event):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        try:
            if self.notebook.select() != str(self.upload_page):
                self.status_var.set("请切换到“上传”页后再拖入 PDF。")
                return
        except (AttributeError, tk.TclError):
            pass
        try:
            paths = self.tk.splitlist(event.data)
        except Exception:
            paths = [event.data]
        target_code = ""
        target_label = ""
        try:
            y = int(event.y_root) - self.tree.winfo_rooty()
            row = self.tree.identify_row(y)
            if row:
                target_item = self._tree_items.get(row)
                candidate = self._tree_codes.get(row, "")
                if bundle_mod.is_valid_code(candidate):
                    target_code = candidate
                    target_label = " ".join(
                        value
                        for value in (
                            candidate,
                            (target_item or {}).get("name", ""),
                        )
                        if value
                    )
        except Exception:
            target_code = ""
        self._set_drag_target("")
        self.add_pdfs(paths, parent_code=target_code)
        if target_code:
            self.log(
                "拖入的图纸作为 %s 的次级条目" % target_label
            )

    def _on_drop_hover(self, event):
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        try:
            y = int(event.y_root) - self.tree.winfo_rooty()
            row = self.tree.identify_row(y)
            if row and bundle_mod.is_valid_code(self._tree_codes.get(row, "")):
                self._set_drag_target(row)
            else:
                self._set_drag_target("")
        except Exception:
            self._set_drag_target("")

    def _begin_row_drag(self, event):
        row = self.tree.identify_row(event.y)
        if (
            self.busy
            or not row
            or self._drawing_column_at(event.x) in (UPLOAD_COLUMN, UPGRADE_ONLY_COLUMN)
        ):
            self._drag_source_row = ""
            self._drag_source_rows = ()
            return
        current_selection = tuple(self.tree.selection())
        item_rows = tuple(
            selected
            for selected in current_selection
            if self._tree_items.get(selected) is not None
        )
        if row in item_rows:
            self._drag_source_rows = item_rows
        else:
            self._drag_source_rows = (
                (row,) if self._tree_items.get(row) is not None else ()
            )
        self._drag_source_row = row
        self._drag_started = False
        self._drag_origin = (event.x_root, event.y_root)
        # Keep a prepared multi-selection intact when dragging one of its rows.
        # Ctrl/Shift clicks retain the normal Treeview selection behaviour.
        if (
            len(self._drag_source_rows) > 1
            and row in self._drag_source_rows
            and not (int(getattr(event, "state", 0)) & 0x0005)
        ):
            return "break"

    def _begin_row_drag_motion(self, event):
        if not self._drag_source_rows or self.busy:
            return
        if not self._drag_started and self._drag_origin:
            dx = abs(int(event.x_root) - int(self._drag_origin[0]))
            dy = abs(int(event.y_root) - int(self._drag_origin[1]))
            if max(dx, dy) < 6:
                return
            self._drag_started = True
            self._show_drag_ghost(event)
            try:
                self.tree.grab_set()
            except tk.TclError:
                pass
        self._move_drag_ghost(event)
        row = self.tree.identify_row(event.y)
        target_code = self._tree_codes.get(row, "")
        source_codes = {
            self._tree_codes.get(source, "")
            for source in self._drag_source_rows
            if self._tree_codes.get(source, "")
        }
        if (
            row
            and target_code
            and target_code not in source_codes
            and not any(
                self._is_descendant_code(target_code, source)
                for source in source_codes
            )
        ):
            self._set_drag_target(row)
        else:
            self._set_drag_target("")

    def _finish_row_drag(self, event):
        sources = tuple(self._drag_source_rows)
        if not sources and self._drag_source_row:
            sources = (self._drag_source_row,)
        started = self._drag_started
        target = self._drag_target_row or self.tree.identify_row(event.y)
        self._clear_drag_visuals()
        self._drag_source_row = ""
        self._drag_source_rows = ()
        self._drag_started = False
        self._drag_origin = None
        if self.busy or not started or not sources or not target:
            return
        parent_code = self._tree_codes.get(target, "")
        if not parent_code:
            return
        changed_codes = []
        unchanged_codes = []
        for source in sources:
            if source == target or self._tree_items.get(source) is None:
                continue
            child_code = self._tree_codes.get(source, "")
            if (
                not child_code
                or child_code == parent_code
                or self._is_descendant_code(parent_code, child_code)
            ):
                continue
            if self._add_relation(
                parent_code, child_code, source="drag", refresh=False
            ):
                changed_codes.append(child_code)
            else:
                unchanged_codes.append(child_code)
        if changed_codes or unchanged_codes:
            self._sync_relation_item_fields()
            if self.bundle is not None:
                self.bundle["relations"] = self.relations
            self.refresh_tree()
            if len(changed_codes) + len(unchanged_codes) == 1:
                child_code = (changed_codes or unchanged_codes)[0]
                self.status_var.set(
                    "%s：%s ← %s"
                    % (
                        "已建立次级条目" if changed_codes else "关系已存在",
                        parent_code,
                        child_code,
                    )
                )
            else:
                self.status_var.set(
                    "已处理 %d 项到父级 %s：新建/移动 %d 项，已存在 %d 项"
                    % (
                        len(changed_codes) + len(unchanged_codes),
                        parent_code,
                        len(changed_codes),
                        len(unchanged_codes),
                    )
                )
            self.log(self.status_var.get())

    def _show_drag_ghost(self, event):
        if self._drag_ghost is not None:
            return
        tk_mod = resolve_upload_main_attr("tk", tk)
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        source_rows = self._drag_source_rows or (self._drag_source_row,)
        item = self._tree_items.get(source_rows[0]) or {}
        code = bundle_mod.normalize_code(item.get("code"))
        name = str(item.get("name") or "")
        label = " ".join(value for value in (code, name) if value)
        if len(source_rows) > 1:
            text = "PDF × %d  %s 等" % (len(source_rows), label)
        else:
            text = "PDF  " + label
        self._drag_ghost = tk_mod.Label(
            self.tree,
            text=text,
            bg="#eef7ff",
            fg="#17324d",
            relief="solid",
            borderwidth=1,
            padx=10,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        self._drag_ghost.lift()
        self._move_drag_ghost(event)

    def _move_drag_ghost(self, event):
        if self._drag_ghost is None:
            return
        x = int(event.x_root) - self.tree.winfo_rootx() + 14
        y = int(event.y_root) - self.tree.winfo_rooty() + 12
        x = max(0, min(x, max(0, self.tree.winfo_width() - 260)))
        y = max(0, min(y, max(0, self.tree.winfo_height() - 32)))
        self._drag_ghost.place(x=x, y=y, anchor="nw")
        self._drag_ghost.lift()

    def _is_descendant_code(self, code: str, ancestor: str) -> bool:
        bundle_mod = resolve_upload_main_attr("drawing_bundle", drawing_bundle)
        current = bundle_mod.normalize_code(code)
        target = bundle_mod.normalize_code(ancestor)
        if not current or not target:
            return False
        parent_by_child = {
            bundle_mod.normalize_code(relation.get("child_code")): relation
            for relation in self.relations
            if bundle_mod.normalize_code(relation.get("child_code"))
        }
        seen = set()
        while current and current not in seen:
            seen.add(current)
            if current == target:
                return True
            relation = parent_by_child.get(current)
            current = (
                bundle_mod.normalize_code(relation.get("parent_code"))
                if relation
                else ""
            )
        return False

    def _set_drag_target(self, row: str):
        if row == self._drag_target_row:
            return
        if self._drag_target_row:
            try:
                tags = tuple(
                    tag
                    for tag in self.tree.item(self._drag_target_row, "tags")
                    if tag != "drop_target"
                )
                self.tree.item(self._drag_target_row, tags=tags)
            except tk.TclError:
                pass
        self._drag_target_row = row
        if row:
            try:
                tags = tuple(self.tree.item(row, "tags"))
                self.tree.item(row, tags=tags + ("drop_target",))
            except tk.TclError:
                self._drag_target_row = ""

    def _cancel_row_drag(self, _event=None):
        if (
            not self._drag_started
            and not self._drag_source_rows
            and not self._drag_source_row
        ):
            return
        self._clear_drag_visuals()
        self._drag_source_row = ""
        self._drag_source_rows = ()
        self._drag_started = False
        self._drag_origin = None

    def _clear_drag_visuals(self):
        self._set_drag_target("")
        if self._drag_ghost is not None:
            try:
                self._drag_ghost.destroy()
            except tk.TclError:
                pass
            self._drag_ghost = None
        try:
            self.tree.grab_release()
        except tk.TclError:
            pass

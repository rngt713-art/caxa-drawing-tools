"""Qt6 modal dialogs for the CAXA drawing upload workspace."""

from __future__ import annotations

import drawing_bundle
import upload_ui_logic as ui_logic
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from qt_ui import KIND_LABEL, LINK_TYPE_LABEL

KIND_VALUE = {label: kind for kind, label in KIND_LABEL.items()}
LINK_TYPE_LABELS = {"": "无上级关系", **LINK_TYPE_LABEL}


def extract_code_text(text: str) -> str:
    """Extract and normalize the leading drawing code token from user input."""
    value = str(text or "").strip()
    if not value:
        return ""
    return drawing_bundle.normalize_code(value.split()[0])


class AddRelationDialog(QDialog):
    """Modal dialog to add a manual borrow link to an existing CAXA part."""

    def __init__(self, parent=None, *, parent_code: str = ""):
        super().__init__(parent)
        self.setWindowTitle("借用已有零件")
        self.setModal(True)
        self.setMinimumWidth(460)
        self._result: tuple[str, str] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        card = QFrame(self)
        card.setObjectName("CardPanel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(10)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self.parent_edit = QLineEdit(str(parent_code or ""), card)
        self.child_edit = QLineEdit(card)
        self.child_edit.setPlaceholderText("例如：04.13.M3310-09")

        form.addRow("上级图号", self.parent_edit)
        form.addRow("借用零件图号", self.child_edit)
        card_layout.addLayout(form)

        hint = QLabel("请填写 CAXA 设计树里已有的零件图号。", card)
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton("取消", card)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("加入借用计划", card)
        save_btn.setObjectName("PrimaryButton")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        card_layout.addLayout(buttons)

        root.addWidget(card)
        self.child_edit.setFocus()

    def accept(self) -> None:
        parent = drawing_bundle.normalize_code(self.parent_edit.text())
        child = extract_code_text(self.child_edit.text())
        if not drawing_bundle.is_valid_code(parent):
            QMessageBox.warning(self, "上级图号无效", "请填写有效的上级图号。")
            self.parent_edit.setFocus()
            return
        if not drawing_bundle.is_valid_code(child):
            QMessageBox.warning(
                self,
                "借用零件图号无效",
                "请输入 CAXA 设计树中已有的零件图号。",
            )
            self.child_edit.setFocus()
            return
        if parent == child:
            QMessageBox.warning(
                self,
                "借用零件图号无效",
                "借用零件图号不能与上级图号相同。",
            )
            self.child_edit.setFocus()
            return
        self._result = (parent, child)
        super().accept()

    def relation_pair(self) -> tuple[str, str] | None:
        return self._result


class EditItemDialog(QDialog):
    """Full-field drawing and relation editor dialog."""

    def __init__(
        self,
        item: dict,
        relations: list[dict],
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("修改上传信息")
        self.setModal(True)
        self.setMinimumWidth(500)
        self._item = item
        self._relations = relations
        self._result: dict | None = None

        self._old_code = drawing_bundle.normalize_code(item.get("code"))
        self._old_name = str(item.get("name") or "").strip()
        self._old_kind = str(item.get("kind") or "")
        self._old_machine = drawing_bundle.normalize_code(item.get("machine"))
        self._old_series_name = str(item.get("series_product_name") or "").strip()
        self._old_series_folder = str(item.get("series_product_folder") or "").strip()

        current_relation = next(
            (
                rel
                for rel in relations
                if drawing_bundle.normalize_code(rel.get("child_code")) == self._old_code
            ),
            {},
        )
        current_link_type = str(current_relation.get("link_type") or "")
        if not current_link_type:
            current_link_type = (
                "own"
                if item.get("parent_code")
                else "borrow"
                if item.get("borrow")
                else ""
            )
        self._old_link_type = current_link_type
        self._old_parent = drawing_bundle.normalize_code(
            current_relation.get("parent_code")
            or item.get("borrow_to")
            or item.get("parent_code")
            or ""
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        card = QFrame(self)
        card.setObjectName("CardPanel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(10)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self.code_edit = QLineEdit(str(item.get("code") or ""), card)
        self.name_edit = QLineEdit(str(item.get("name") or ""), card)
        self.machine_edit = QLineEdit(str(item.get("machine") or ""), card)

        self.kind_combo = QComboBox(card)
        self.kind_combo.addItems(list(KIND_LABEL.values()))
        initial_kind_label = KIND_LABEL.get(item.get("kind") or "component", "未知")
        kind_idx = self.kind_combo.findText(initial_kind_label)
        if kind_idx >= 0:
            self.kind_combo.setCurrentIndex(kind_idx)

        self.series_name_edit = QLineEdit(
            str(item.get("series_product_name") or ""), card
        )
        self.series_name_edit.setPlaceholderText("HW1.5-35(直连/水冷)")

        folder_value = (
            str(item.get("series_product_folder") or "").strip()
            or drawing_bundle.series_product_folder(self._old_code)
        )
        self.series_folder_edit = QLineEdit(folder_value, card)
        self.series_folder_edit.setPlaceholderText("HW系列")

        self.link_type_combo = QComboBox(card)
        self.link_type_combo.addItems(list(LINK_TYPE_LABELS.values()))
        initial_link_label = LINK_TYPE_LABELS.get(current_link_type, "无上级关系")
        link_idx = self.link_type_combo.findText(initial_link_label)
        if link_idx >= 0:
            self.link_type_combo.setCurrentIndex(link_idx)

        parent_initial = str(
            current_relation.get("parent_code")
            or item.get("borrow_to")
            or item.get("parent_code")
            or (item.get("machine") if item.get("borrow") else "")
            or ""
        )
        self.parent_edit = QLineEdit(parent_initial, card)

        form.addRow("图号", self.code_edit)
        form.addRow("图纸名称", self.name_edit)
        form.addRow(drawing_bundle.MACHINE_FIELD_LABEL, self.machine_edit)
        form.addRow("文档类型", self.kind_combo)
        form.addRow("系列产品名称", self.series_name_edit)
        form.addRow("系列产品目录", self.series_folder_edit)
        form.addRow("上级关系", self.link_type_combo)
        form.addRow("上级图号", self.parent_edit)
        card_layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton("取消", card)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存", card)
        save_btn.setObjectName("PrimaryButton")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        card_layout.addLayout(buttons)

        root.addWidget(card)

    def accept(self) -> None:
        new_code = drawing_bundle.normalize_code(self.code_edit.text())
        new_name = self.name_edit.text().strip()
        new_machine = drawing_bundle.normalize_code(self.machine_edit.text())
        new_kind = KIND_VALUE.get(self.kind_combo.currentText(), "unknown")
        new_series_name = self.series_name_edit.text().strip()
        if new_kind != "machine_drawing":
            new_series_name = ""
            new_series_folder = ""
        else:
            new_series_folder = (
                self.series_folder_edit.text().strip().replace("\\", "/")
                or drawing_bundle.series_product_folder(new_code)
            )

        if drawing_bundle.is_single_letter_process_code(new_code):
            new_name = ""
            if not new_machine:
                new_machine = drawing_bundle.process_machine_code(new_code)
            new_kind = "process_doc"

        selected_link_label = self.link_type_combo.currentText()
        new_link_type = next(
            (
                key
                for key, label in LINK_TYPE_LABELS.items()
                if label == selected_link_label
            ),
            "",
        )
        new_borrow = new_link_type == "borrow"
        new_parent = drawing_bundle.normalize_code(self.parent_edit.text())

        candidate = dict(self._item)
        candidate.update(
            code=new_code,
            name=new_name,
            machine=new_machine,
            kind=new_kind,
            series_product_name=new_series_name,
            series_product_folder=new_series_folder,
        )
        problems = drawing_bundle.item_problems(
            candidate,
            check_content=False,
            allow_unconfirmed_machine_override=True,
        )
        if problems:
            QMessageBox.warning(self, "信息不完整", "；".join(problems))
            return
        if new_link_type and not drawing_bundle.is_valid_code(new_parent):
            QMessageBox.warning(
                self,
                "上级图号无效",
                "选择归属或借用时，请填写有效的上级图号。",
            )
            self.parent_edit.setFocus()
            return
        if new_link_type and new_parent == new_code:
            QMessageBox.warning(
                self,
                "上级图号无效",
                "上级图号不能与当前图号相同。",
            )
            self.parent_edit.setFocus()
            return
        if new_borrow and new_parent.startswith("03."):
            candidate["machine"] = new_parent

        machine_override = drawing_bundle.machine_override_candidate(candidate)
        if (
            machine_override
            and not drawing_bundle.manual_machine_override_active(candidate)
        ):
            answer = QMessageBox.question(
                self,
                "确认人工修改",
                "按工艺文档图号推导的所属整机或半成品图号：\n"
                "%s\n\n"
                "本次人工修改为：\n%s\n\n"
                "确认按人工修改后的属性上传？"
                % (
                    machine_override["inferred_machine"],
                    machine_override["confirmed_machine"],
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.machine_edit.setFocus()
                return
            candidate["manual_machine_override"] = dict(machine_override)
        elif not machine_override:
            candidate.pop("manual_machine_override", None)

        problems = drawing_bundle.item_problems(candidate, check_content=False)
        if problems:
            QMessageBox.warning(self, "信息不完整", "；".join(problems))
            return

        changed = (
            self._old_code,
            self._old_name,
            self._old_kind,
            self._old_machine,
            self._old_parent,
            self._old_link_type,
            self._old_series_name,
            self._old_series_folder,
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
        self._result = {
            "changed": changed,
            "old_code": self._old_code,
            "old_parent": self._old_parent,
            "old_link_type": self._old_link_type,
            "code": new_code,
            "name": new_name,
            "machine": candidate["machine"],
            "kind": new_kind,
            "series_product_name": new_series_name,
            "series_product_folder": new_series_folder,
            "link_type": new_link_type,
            "parent_code": new_parent if new_link_type else "",
            "manual_machine_override": candidate.get(
                "manual_machine_override"
            ),
        }
        super().accept()

    def result_data(self) -> dict | None:
        return self._result


class PendingRecoveryDialog(QDialog):
    """Unified dialog listing all pending operations for readback or reset."""

    def __init__(self, pending_tasks: list[tuple[dict, list[dict]]], parent=None):
        super().__init__(parent)
        total_count = sum(len(rows) for _, rows in pending_tasks)
        self.setWindowTitle("核实待定结果（%d 项）" % total_count)
        self.setModal(True)
        self.resize(780, 520)
        self.setMinimumSize(600, 380)

        self._rows: list[tuple[dict, dict]] = []
        self._action = "cancel"
        self._selected: list[tuple[dict, dict]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        card = QFrame(self)
        card.setObjectName("CardPanel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        intro = QLabel(
            "所有待核实操作已合并到本窗口。可多选后回读 CAXA 或确认未写入；"
            "确认未写入后原操作允许重新执行。",
            card,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tree = QTreeWidget(card)
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setHeaderLabels(["任务", "操作", "业务对象", "阶段", "记录状态"])
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(0, 170)
        self.tree.setColumnWidth(1, 110)
        self.tree.setColumnWidth(2, 220)
        self.tree.setColumnWidth(3, 150)
        self.tree.setColumnWidth(4, 90)

        for task, operations in pending_tasks:
            for operation in operations:
                row_index = len(self._rows)
                self._rows.append((task, operation))
                node = QTreeWidgetItem(
                    [
                        str(task.get("task_id") or ""),
                        ui_logic.recovery_kind_label(operation.get("kind")),
                        ui_logic.recovery_operation_subject(operation),
                        ui_logic.recovery_phase_label(
                            operation.get("kind"), operation.get("phase")
                        ),
                        str(operation.get("status") or "待核实"),
                    ]
                )
                node.setData(0, Qt.ItemDataRole.UserRole, row_index)
                self.tree.addTopLevelItem(node)

        self.tree.itemSelectionChanged.connect(self._show_details)
        layout.addWidget(self.tree, 2)

        self.detail_edit = QPlainTextEdit(card)
        self.detail_edit.setReadOnly(True)
        self.detail_edit.setMaximumBlockCount(1000)
        self.detail_edit.setMinimumHeight(110)
        layout.addWidget(self.detail_edit, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        verify_btn = QPushButton("自动回读所选并确认成功", card)
        verify_btn.setObjectName("PrimaryButton")
        verify_btn.clicked.connect(lambda: self._choose("verify", all_rows=False))

        no_write_btn = QPushButton("确认所选未写入", card)
        no_write_btn.clicked.connect(lambda: self._choose("no_write", all_rows=False))

        no_write_retry_btn = QPushButton("全部确认未写入并重新上传", card)
        no_write_retry_btn.clicked.connect(
            lambda: self._choose("no_write_retry", all_rows=True)
        )

        close_btn = QPushButton("关闭", card)
        close_btn.clicked.connect(self.reject)

        buttons.addWidget(verify_btn)
        buttons.addWidget(no_write_btn)
        buttons.addWidget(no_write_retry_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        root.addWidget(card)

        self.tree.selectAll()
        if self.tree.topLevelItemCount() > 0:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._show_details()

    def _show_details(self) -> None:
        selected = []
        for item in self.tree.selectedItems():
            idx = item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(idx, int) and 0 <= idx < len(self._rows):
                selected.append(self._rows[idx])
        lines = []
        for task, operation in selected[:8]:
            lines.append(
                "任务 %s\n%s\n错误：%s"
                % (
                    task.get("task_id") or "",
                    ui_logic.recovery_operation_text(operation),
                    operation.get("error") or "-",
                )
            )
        if len(selected) > 8:
            lines.append("其余 %d 项请缩小选择范围查看。" % (len(selected) - 8))
        self.detail_edit.setPlainText("\n\n".join(lines))

    def _choose(self, action: str, *, all_rows: bool) -> None:
        if all_rows:
            chosen = list(self._rows)
        else:
            chosen = []
            for item in self.tree.selectedItems():
                idx = item.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(idx, int) and 0 <= idx < len(self._rows):
                    chosen.append(self._rows[idx])
        if not chosen:
            QMessageBox.warning(self, "待核实结果", "请先选择至少一项待核实操作。")
            return
        self._action = action
        self._selected = chosen
        super().accept()

    def outcome(self) -> tuple[str, list[tuple[dict, dict]]]:
        return self._action, self._selected


def choose_pending_recovery_action(
    parent, pending_tasks: list[tuple[dict, list[dict]]]
) -> tuple[str, list[tuple[dict, dict]]]:
    """Open the pending recovery modal dialog and return (action, selected)."""
    dialog = PendingRecoveryDialog(pending_tasks, parent=parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.outcome()
    return "cancel", []


def ask_workflow_process_id(parent) -> str:
    """Prompt the user for a CAXA workflow instance id when not cached locally."""
    text, ok = QInputDialog.getText(
        parent,
        "流程实例 ID",
        "请输入 CAXA 流程列表或属性中可见的流程实例 ID：",
    )
    if not ok:
        return ""
    return str(text or "").strip()

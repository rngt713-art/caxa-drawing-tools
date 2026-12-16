"""Drawing package and code-list export delegated from CaxaQueryService."""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
import os
from pathlib import Path
import shutil
import threading
import zipfile
from typing import Any

import query_logic
from query_errors import QueryCancelledError, QueryServiceError


class DrawingExportService:
    def __init__(self, service: Any):
        self._service = service

    def _export_parts_package(
        self,
        *,
        parts_to_scan: list[dict],
        base_dir: Path,
        folder_prefix: str,
        root_identity: str,
        root_name: str,
        categories: tuple[str, ...],
        file_type_mode: str,
        state_filter: str,
        layout: str,
        write_manifest: bool,
        create_zip: bool,
        latest_only: bool,
        cancel_event: threading.Event | None,
        progress_callback,
        extra_records: list[dict] | None = None,
        extra_errors: list[str] | None = None,
        track_no_doc_parts: bool = False,
    ) -> dict:
        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        seen_docs = set()
        matched_items = []
        total_documents = 0
        skipped_count = 0
        cancelled = is_cancelled()
        no_doc_codes: list[str] = []

        total_parts = len(parts_to_scan)
        for idx, part_entry in enumerate(parts_to_scan, 1):
            if is_cancelled():
                cancelled = True
                break
            notify(
                "scan",
                idx,
                total_parts,
                "正在读取零件文档 (%d/%d)：%s"
                % (idx, total_parts, part_entry["identity"]),
            )
            docs = self._service.documents(part_entry["object_id"])
            matched_for_part = 0
            for doc in docs:
                key = (
                    int(doc.get("class_id") or 0),
                    int(doc.get("object_id") or 0),
                )
                matched_this_doc = query_logic.document_matches_export_filter(
                    doc,
                    categories=categories,
                    file_type_mode=file_type_mode,
                    state_filter=state_filter,
                )
                if key in seen_docs:
                    if matched_this_doc:
                        matched_for_part += 1
                    continue
                seen_docs.add(key)
                total_documents += 1
                if matched_this_doc:
                    matched_items.append((part_entry, doc))
                    matched_for_part += 1
                else:
                    skipped_count += 1
            if track_no_doc_parts and matched_for_part == 0:
                no_doc_codes.append(part_entry["identity"])

        version_duplicates_skipped = 0
        if latest_only:
            matched_items, version_duplicates_skipped = (
                query_logic.select_latest_export_documents(matched_items)
            )
            skipped_count += version_duplicates_skipped

        export_dir = base_dir / folder_prefix
        if export_dir.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            candidate = base_dir / ("%s_%s" % (folder_prefix, stamp))
            seq = 2
            while candidate.exists():
                candidate = base_dir / (
                    "%s_%s_%d" % (folder_prefix, stamp, seq)
                )
                seq += 1
            export_dir = candidate
        export_dir.mkdir(parents=True, exist_ok=True)

        used_names = defaultdict(set)
        records = list(extra_records or [])
        errors = list(extra_errors or [])
        exported_files = []
        category_labels = dict(query_logic.DOCUMENT_TABS)
        total_matched = len(matched_items)

        for idx, (part_entry, doc) in enumerate(matched_items, 1):
            if is_cancelled():
                cancelled = True
                break
            doc_name = str(doc.get("name") or doc.get("file_name") or "").strip()
            notify(
                "download",
                idx,
                total_matched,
                "正在导出 (%d/%d)：%s" % (idx, total_matched, doc_name),
            )
            record = {
                "part_identity": part_entry["identity"],
                "part_name": part_entry["name"],
                "relation": part_entry["relation"],
                "document_name": doc_name,
                "category": category_labels.get(
                    doc.get("category") or "", doc.get("category") or ""
                ),
                "file_state": doc.get("file_state") or "",
                "file_type": doc.get("file_type") or "",
                "file_size": int(doc.get("file_size") or 0),
                "creator": doc.get("creator") or "",
                "creation_date": doc.get("creation_date") or "",
                "relative_path": "",
                "status": "已导出",
                "error": "",
            }
            try:
                cached_path = Path(self._service.download_version(doc))
                if not record["file_size"]:
                    record["file_size"] = cached_path.stat().st_size
                if layout == "by_part":
                    part_dir_name = query_logic.sanitize_folder_segment(
                        ("%s %s" % (part_entry["identity"], part_entry["name"])).strip(),
                        fallback=part_entry["identity"] or "part",
                    )
                    target_subdir = export_dir / part_dir_name
                    target_subdir.mkdir(parents=True, exist_ok=True)
                    bucket_key = part_dir_name.casefold()
                else:
                    target_subdir = export_dir
                    bucket_key = ""
                desired = cached_path.name
                final_name = query_logic.unique_export_filename(
                    desired, used_names[bucket_key]
                )
                dest_path = target_subdir / final_name
                shutil.copy2(cached_path, dest_path)
                rel = dest_path.relative_to(export_dir).as_posix()
                record["relative_path"] = rel
                exported_files.append((dest_path, rel))
            except Exception as exc:
                record["status"] = "失败"
                record["error"] = str(exc)
                errors.append("%s（%s）：%s" % (doc_name, part_entry["identity"], exc))
            records.append(record)

        if track_no_doc_parts:
            part_map = {p["identity"]: p for p in parts_to_scan}
            for empty_code in no_doc_codes:
                p = part_map.get(empty_code, {})
                records.append(
                    {
                        "part_identity": empty_code,
                        "part_name": p.get("name") or "",
                        "relation": p.get("relation") or "清单",
                        "document_name": "",
                        "category": "",
                        "file_state": "",
                        "file_type": "",
                        "file_size": 0,
                        "creator": "",
                        "creation_date": "",
                        "relative_path": "",
                        "status": "无符合条件文档",
                        "error": "",
                    }
                )

        manifest_path = ""
        if write_manifest:
            manifest_file = export_dir / "export_manifest.csv"
            with manifest_file.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "序号",
                        "零件图号",
                        "零件名称",
                        "关系",
                        "文档名称",
                        "分类",
                        "文件状态",
                        "文件类型",
                        "文件大小(B)",
                        "创建人",
                        "创建时间",
                        "导出相对路径",
                        "状态",
                        "错误信息",
                    ]
                )
                for row_idx, rec in enumerate(records, 1):
                    writer.writerow(
                        [
                            row_idx,
                            rec["part_identity"],
                            rec["part_name"],
                            rec["relation"],
                            rec["document_name"],
                            rec["category"],
                            rec["file_state"],
                            rec["file_type"],
                            rec["file_size"],
                            rec["creator"],
                            rec["creation_date"],
                            rec["relative_path"],
                            rec["status"],
                            rec["error"],
                        ]
                    )
            manifest_path = str(manifest_file)

        exported_count = sum(1 for r in records if r["status"] == "已导出")
        failed_count = sum(1 for r in records if r["status"] == "失败")

        zip_path = ""
        if create_zip and not cancelled and (exported_files or manifest_path):
            notify("zip", total_matched, total_matched, "正在生成 ZIP 压缩包…")
            zip_file = export_dir.with_suffix(".zip")
            with zipfile.ZipFile(
                zip_file, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for file_path, rel in exported_files:
                    archive.write(file_path, arcname=rel)
                if manifest_path:
                    archive.write(manifest_path, arcname="export_manifest.csv")
            zip_path = str(zip_file)

        return {
            "export_dir": str(export_dir),
            "zip_path": zip_path,
            "manifest_path": manifest_path,
            "root_identity": root_identity,
            "root_name": root_name,
            "parts_scanned": total_parts,
            "total_documents": total_documents,
            "matched_documents": total_matched,
            "exported_count": exported_count,
            "skipped_count": skipped_count,
            "version_duplicates_skipped": version_duplicates_skipped,
            "failed_count": failed_count,
            "cancelled": cancelled,
            "errors": errors,
            "records": records,
            "no_doc_codes": no_doc_codes,
        }

    def export_drawings_package(
        self,
        root_identity: str,
        output_dir: str | os.PathLike,
        *,
        scope: str = "direct_children",
        categories: Iterable[str] = ("drawing", "process"),
        file_type_mode: str = "pdf_only",
        state_filter: str = "all",
        layout: str = "flat",
        write_manifest: bool = True,
        create_zip: bool = False,
        latest_only: bool = False,
        max_depth: int = 20,
        cancel_event: threading.Event | None = None,
        progress_callback=None,
    ) -> dict:
        identity = str(root_identity or "").strip().upper()
        if not identity:
            raise QueryServiceError("导出目标零件图号不能为空")
        base_text = str(output_dir or "").strip()
        if not base_text:
            raise QueryServiceError("请选择导出目录")
        base_dir = Path(base_text).expanduser().resolve()
        if scope not in ("part_only", "direct_children", "recursive"):
            raise QueryServiceError("不支持的导出范围：%s" % scope)
        if layout not in ("flat", "by_part"):
            raise QueryServiceError("不支持的目录组织方式：%s" % layout)
        selected_categories = tuple(categories or ())
        if not selected_categories:
            raise QueryServiceError("请至少选择一类导出文档")

        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        notify("scan", 0, 0, "正在读取 %s 装配结构…" % identity)
        root_nav = self._service.navigate(identity)
        root_part = dict(root_nav.get("part") or {})
        root_id = int(root_part.get("object_id") or 0)
        root_code = str(root_part.get("identity") or identity).strip()
        root_name = str(root_part.get("name") or "").strip()

        parts_to_scan = [
            {
                "object_id": root_id,
                "identity": root_code,
                "name": root_name,
                "relation": "根零件",
            }
        ]
        visited_ids = {root_id} if root_id > 0 else set()
        visited_codes = {root_code.casefold()}

        if scope == "direct_children":
            for child in root_nav.get("children") or []:
                cid = int(child.get("child_id") or 0)
                c_code = str(child.get("child_identity") or "").strip()
                c_name = str(child.get("child_name") or "").strip()
                if cid <= 0 or cid in visited_ids:
                    continue
                visited_ids.add(cid)
                if c_code:
                    visited_codes.add(c_code.casefold())
                parts_to_scan.append(
                    {
                        "object_id": cid,
                        "identity": c_code or str(cid),
                        "name": c_name,
                        "relation": "借用" if child.get("reference") else "归属",
                    }
                )
        elif scope == "recursive":
            queue_items = [(root_nav, 0)]
            while queue_items:
                if is_cancelled():
                    break
                nav_item, depth = queue_items.pop(0)
                if depth >= max(1, int(max_depth)):
                    continue
                for child in nav_item.get("children") or []:
                    if is_cancelled():
                        break
                    cid = int(child.get("child_id") or 0)
                    c_code = str(child.get("child_identity") or "").strip()
                    c_name = str(child.get("child_name") or "").strip()
                    if cid <= 0 or cid in visited_ids:
                        continue
                    visited_ids.add(cid)
                    if c_code:
                        visited_codes.add(c_code.casefold())
                    parts_to_scan.append(
                        {
                            "object_id": cid,
                            "identity": c_code or str(cid),
                            "name": c_name,
                            "relation": (
                                "借用" if child.get("reference") else "归属"
                            ),
                        }
                    )
                    if c_code and depth + 1 < max(1, int(max_depth)):
                        try:
                            notify(
                                "scan",
                                len(parts_to_scan),
                                0,
                                "正在扫描下级结构：%s…" % c_code,
                            )
                            child_nav = self._service.navigate(c_code)
                            queue_items.append((child_nav, depth + 1))
                        except QueryCancelledError:
                            raise
                        except Exception as exc:
                            if getattr(exc, "cancelled", False):
                                raise QueryCancelledError("查询已取消") from exc
                            if is_cancelled():
                                break
                            if getattr(exc, "timed_out", False) or getattr(
                                exc, "response_lost", False
                            ):
                                raise
                            if self._service._bridge is None:
                                raise QueryServiceError("图纸查询尚未连接 CAXA") from exc

        root_label = query_logic.sanitize_folder_segment(
            ("%s %s" % (root_code, root_name)).strip(),
            fallback=root_code or "part",
        )
        return self._export_parts_package(
            parts_to_scan=parts_to_scan,
            base_dir=base_dir,
            folder_prefix="%s_图纸导出" % root_label,
            root_identity=root_code,
            root_name=root_name,
            categories=selected_categories,
            file_type_mode=file_type_mode,
            state_filter=state_filter,
            layout=layout,
            write_manifest=write_manifest,
            create_zip=create_zip,
            latest_only=latest_only,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def export_drawings_by_code_list(
        self,
        codes: Iterable[str],
        output_dir: str | os.PathLike,
        *,
        categories: Iterable[str] = ("drawing", "process"),
        file_type_mode: str = "pdf_only",
        state_filter: str = "all",
        layout: str = "flat",
        write_manifest: bool = True,
        create_zip: bool = False,
        latest_only: bool = False,
        cancel_event: threading.Event | None = None,
        progress_callback=None,
    ) -> dict:
        raw_codes_iter = [codes] if isinstance(codes, str) else (codes or ())
        normalized_codes = query_logic.parse_export_code_list(
            "\n".join(str(c or "") for c in raw_codes_iter)
        )
        if not normalized_codes:
            raise QueryServiceError("请至少输入一个有效图号")
        base_text = str(output_dir or "").strip()
        if not base_text:
            raise QueryServiceError("请选择导出目录")
        base_dir = Path(base_text).expanduser().resolve()
        if layout not in ("flat", "by_part"):
            raise QueryServiceError("不支持的目录组织方式：%s" % layout)
        selected_categories = tuple(categories or ())
        if not selected_categories:
            raise QueryServiceError("请至少选择一类导出文档")

        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        parts_to_scan: list[dict] = []
        visited_ids: set[int] = set()
        missing_codes: list[str] = []
        extra_records: list[dict] = []
        extra_errors: list[str] = []

        total_codes = len(normalized_codes)
        for idx, code in enumerate(normalized_codes, 1):
            if is_cancelled():
                break
            notify(
                "scan",
                idx,
                total_codes,
                "正在匹配清单图号 (%d/%d)：%s" % (idx, total_codes, code),
            )
            nav = None
            resolve_err = ""
            transport_error = False
            try:
                nav = self._service.navigate(code)
            except QueryCancelledError:
                raise
            except Exception as exc:
                if getattr(exc, "cancelled", False):
                    raise QueryCancelledError("查询已取消") from exc
                if is_cancelled():
                    break
                if self._service._bridge is None:
                    raise QueryServiceError("图纸查询尚未连接 CAXA") from exc
                if getattr(exc, "timed_out", False) or getattr(
                    exc, "response_lost", False
                ):
                    transport_error = True
                    resolve_err = str(exc)
                else:
                    resolve_err = str(exc)
                    try:
                        sr = self._service.search_parts(code, limit=10)
                        for match in sr.get("matches") or []:
                            ident = str(match.get("identity") or "").strip()
                            if ident.casefold() == code.casefold():
                                nav = self._service.navigate(ident)
                                resolve_err = ""
                                break
                    except QueryCancelledError:
                        raise
                    except Exception as exc2:
                        if getattr(exc2, "cancelled", False):
                            raise QueryCancelledError("查询已取消") from exc2
                        if is_cancelled():
                            break
                        if self._service._bridge is None:
                            raise QueryServiceError(
                                "图纸查询尚未连接 CAXA"
                            ) from exc2
                        if getattr(exc2, "timed_out", False) or getattr(
                            exc2, "response_lost", False
                        ):
                            transport_error = True
                        resolve_err = str(exc2)
            if is_cancelled():
                break
            if nav is None:
                if transport_error:
                    extra_errors.append(
                        "查询失败（连接/超时）：%s（%s）"
                        % (code, resolve_err or "通信中断")
                    )
                    extra_records.append(
                        {
                            "part_identity": code,
                            "part_name": "",
                            "relation": "清单",
                            "document_name": "",
                            "category": "",
                            "file_state": "",
                            "file_type": "",
                            "file_size": 0,
                            "creator": "",
                            "creation_date": "",
                            "relative_path": "",
                            "status": "查询失败",
                            "error": resolve_err or "CAXA 连接中断或超时",
                        }
                    )
                    continue
                missing_codes.append(code)
                extra_errors.append("未找到零件：%s（%s）" % (code, resolve_err or "无匹配"))
                extra_records.append(
                    {
                        "part_identity": code,
                        "part_name": "",
                        "relation": "清单",
                        "document_name": "",
                        "category": "",
                        "file_state": "",
                        "file_type": "",
                        "file_size": 0,
                        "creator": "",
                        "creation_date": "",
                        "relative_path": "",
                        "status": "未找到零件",
                        "error": resolve_err or "未在 CAXA 找到匹配原件",
                    }
                )
                continue
            part = dict(nav.get("part") or {})
            pid = int(part.get("object_id") or 0)
            p_code = str(part.get("identity") or code).strip()
            p_name = str(part.get("name") or "").strip()
            if pid <= 0 or pid in visited_ids:
                continue
            visited_ids.add(pid)
            parts_to_scan.append(
                {
                    "object_id": pid,
                    "identity": p_code,
                    "name": p_name,
                    "relation": "清单",
                }
            )

        summary = self._export_parts_package(
            parts_to_scan=parts_to_scan,
            base_dir=base_dir,
            folder_prefix="清单批量导出_%s"
            % datetime.now().strftime("%Y%m%d_%H%M%S"),
            root_identity="清单(%d项)" % total_codes,
            root_name="",
            categories=selected_categories,
            file_type_mode=file_type_mode,
            state_filter=state_filter,
            layout=layout,
            write_manifest=write_manifest,
            create_zip=create_zip,
            latest_only=latest_only,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            extra_records=extra_records,
            extra_errors=extra_errors,
            track_no_doc_parts=True,
        )
        summary["missing_codes"] = missing_codes
        summary["missing_count"] = len(missing_codes)
        return summary

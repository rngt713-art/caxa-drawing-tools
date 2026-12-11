"""Unified lazy loader for folders, products, root parts, and staged children."""

from __future__ import annotations

import time
from typing import Any, Callable

from design_tree import (
    DesignTreeStore,
    ROOT_NODE_ID,
    folder_node_id,
    part_node_id,
    product_node_id,
)
from part_context import (
    CancellationToken,
    CommitStatus,
    FreshnessState,
    PageCursor,
    PartReadPort,
    PathEdge,
    ProductRef,
    ReadResult,
    ReadState,
    ReferenceState,
    RequestPriority,
    parse_optional_bool,
)


def _edge_to_cache_row(edge: PathEdge) -> dict[str, Any]:
    row: dict[str, Any] = {
        "child_id": edge.child_id,
        "object_id": edge.child_id,
        "child_identity": edge.child_identity,
        "identity": edge.child_identity,
        "child_name": edge.child_name,
        "name": edge.child_name,
        "reference": parse_optional_bool(edge.reference_state),
        "reference_state": edge.reference_state.value,
        "link_id": edge.link_id,
        "link_class_id": edge.link_class_id,
        "serial_no": edge.serial_no,
        "quantity": edge.quantity,
    }
    if edge.has_children is not None:
        row["has_children"] = edge.has_children
    return row


class DesignTreeLoader:
    """Loads design tree levels via PartReadPort and commits atomically to DesignTreeStore."""

    def __init__(self, port: PartReadPort, store: DesignTreeStore) -> None:
        self._port = port
        self._store = store

    @property
    def port(self) -> PartReadPort:
        return self._port

    @property
    def store(self) -> DesignTreeStore:
        return self._store

    def load_folders(
        self,
        *,
        force_refresh: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[dict[str, Any], ...]]:
        res = self._port.product_folders_read(
            force_refresh=force_refresh,
            token=token,
            priority=priority,
        )
        if res.state == ReadState.CANCELLED or (
            token is not None and token.is_cancelled
        ):
            return ReadResult(
                state=ReadState.CANCELLED,
                errors=("请求已取消",),
                session_generation=self._port.session_generation,
            )
        if res.state in (ReadState.LOADED, ReadState.EMPTY) and res.complete and res.value is not None:
            folders = tuple(dict(r) for r in res.value)
            err_text = "; ".join(res.errors)
            self._store.replace_skeleton(
                folders,
                error=err_text,
                preserve_products=True,
                source=res.source,
                session_generation=res.session_generation,
                complete=True,
            )
        else:
            err_text = "; ".join(res.errors) or "; ".join(res.warnings) or "目录索引读取不完整"
            self._store.mark_folders_stale(
                error=err_text,
                source=res.source,
                session_generation=res.session_generation,
            )
        return res

    def load_folder_products(
        self,
        folder_node_id_value: str,
        folder_path: str,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[ProductRef, ...]]:
        res = self._port.products_in_folder_read(
            folder_path,
            token=token,
            priority=priority,
        )
        if res.state == ReadState.CANCELLED or (
            token is not None and token.is_cancelled
        ):
            return ReadResult(
                state=ReadState.CANCELLED,
                errors=("请求已取消",),
                session_generation=self._port.session_generation,
            )
        if res.state in (ReadState.LOADED, ReadState.EMPTY) and res.complete:
            rows = [p.to_legacy_dict() for p in (res.value or ())]
            self._store.replace_folder_products(
                folder_node_id_value or folder_node_id(folder_path),
                rows,
                account_key=self._port.account_key,
                cache_path=self._store.path,
                session_generation=res.session_generation,
                source=res.source,
            )
        return res

    def load_product_roots(
        self,
        product_node_id_value: str,
        product_id: int,
        *,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[PathEdge, ...]]:
        res = self._port.product_root_parts_read(
            int(product_id),
            prefer_sql=True,
            token=token,
            priority=priority,
        )
        if res.state == ReadState.CANCELLED or (
            token is not None and token.is_cancelled
        ):
            return ReadResult(
                state=ReadState.CANCELLED,
                errors=("请求已取消",),
                session_generation=self._port.session_generation,
            )
        if res.state in (ReadState.LOADED, ReadState.EMPTY) and res.complete:
            rows = [
                {
                    "object_id": edge.child_id,
                    "identity": edge.child_identity,
                    "name": edge.child_name,
                    "link_id": edge.link_id,
                    "link_class_id": edge.link_class_id,
                    "reference": parse_optional_bool(edge.reference_state),
                }
                for edge in (res.value or ())
            ]
            self._store.replace_product_roots(
                [product_node_id_value],
                rows,
                account_key=self._port.account_key,
                cache_path=self._store.path,
                session_generation=res.session_generation,
                source=res.source,
            )
        return res

    def load_part_children(
        self,
        parent_node_id: str,
        part_id: int,
        *,
        page_limit: int = 200,
        max_pages: int = 500,
        required_child_node_id: str = "",
        on_page: Callable[[int, tuple[PathEdge, ...]], None] | None = None,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> ReadResult[tuple[PathEdge, ...]]:
        started = time.monotonic()
        sess_gen = int(self._port.session_generation or 0)
        acct_key = self._port.account_key

        gen, begin_res = self._store.begin_children_generation(
            parent_node_id,
            account_key=acct_key,
            cache_path=self._store.path,
            session_generation=sess_gen,
        )
        if not begin_res.ok or gen <= 0:
            return ReadResult(
                state=ReadState.ERROR,
                errors=(begin_res.reason or "无法开启 children staging 事务",),
                timing_ms=(time.monotonic() - started) * 1000.0,
                session_generation=sess_gen,
            )

        collected: list[PathEdge] = []
        seen_keys: set[str] = set()
        warnings: list[str] = []
        errors: list[str] = []
        sources: list[str] = []
        first_source = ""
        cursor = PageCursor(limit=max(1, int(page_limit)))
        total_count: int | None = None
        last_gen = sess_gen
        aborted_by_cancel = False
        incomplete = False

        for page_index in range(max_pages):
            if token is not None and token.is_cancelled:
                aborted_by_cancel = True
                break

            res = self._port.part_children_read(
                int(part_id),
                cursor=cursor,
                token=token,
                priority=priority,
            )
            last_gen = res.session_generation or last_gen
            if res.source:
                if not first_source:
                    first_source = res.source
                elif res.source != first_source:
                    sources.append(res.source)
                    warnings.append(
                        "children 分页中途数据源从 %s 切换为 %s，无法证明集合完整"
                        % (first_source, res.source)
                    )
                    incomplete = True
                    break
                sources.append(res.source)
            warnings.extend(res.warnings)
            errors.extend(res.errors)
            if res.total_count is not None:
                total_count = res.total_count

            if res.state == ReadState.CANCELLED or (
                token is not None and token.is_cancelled
            ):
                aborted_by_cancel = True
                break

            if res.state == ReadState.ERROR:
                incomplete = True
                break

            page_edges = tuple(res.value or ())
            next_cursor = PageCursor(
                limit=cursor.limit,
                after_serial=res.next_serial,
                after_link_id=res.next_link_id,
                start=cursor.start + len(page_edges),
            )
            stage_res = self._store.stage_children_page(
                parent_node_id,
                gen,
                [_edge_to_cache_row(edge) for edge in page_edges],
                cursor_token=str(cursor.cursor_key()),
                next_cursor_token=str(next_cursor.cursor_key()),
                has_more=res.has_more,
                account_key=acct_key,
                cache_path=self._store.path,
                session_generation=last_gen,
                source=res.source,
            )
            if stage_res.status != CommitStatus.COMMITTED:
                warnings.append(stage_res.reason or "children staging 提交被拒绝")
                incomplete = True
                break

            for edge in page_edges:
                rkey = (
                    edge.stable_relation_key()
                    or "c:%d:%d" % (edge.child_id, len(collected))
                )
                if rkey not in seen_keys:
                    seen_keys.add(rkey)
                    collected.append(edge)

            if on_page is not None:
                try:
                    on_page(page_index, tuple(collected))
                except Exception:
                    pass

            if res.state == ReadState.PARTIAL or not res.complete:
                incomplete = True
                if not res.has_more:
                    break

            if not res.has_more:
                break

            if next_cursor.cursor_key() == cursor.cursor_key():
                warnings.append("children 分页游标未前进")
                incomplete = True
                break
            cursor = next_cursor
        else:
            warnings.append("children 分页超出最大页数限制")
            incomplete = True

        elapsed = (time.monotonic() - started) * 1000.0
        if aborted_by_cancel:
            self._store.abort_children_generation(
                parent_node_id, gen, mark_stale=True
            )
            return ReadResult(
                value=tuple(collected),
                state=ReadState.CANCELLED,
                source="+".join(dict.fromkeys(sources)),
                complete=False,
                freshness=FreshnessState.STALE,
                warnings=tuple(dict.fromkeys(warnings)),
                errors=tuple(dict.fromkeys(errors or ["请求已取消"])),
                timing_ms=elapsed,
                observed_at=time.time(),
                session_generation=last_gen,
            )

        if incomplete or errors:
            self._store.abort_children_generation(
                parent_node_id, gen, mark_stale=True
            )
            return ReadResult(
                value=tuple(collected),
                state=ReadState.PARTIAL if collected else ReadState.ERROR,
                source="+".join(dict.fromkeys(sources)),
                complete=False,
                freshness=FreshnessState.STALE,
                warnings=tuple(dict.fromkeys(warnings)),
                errors=tuple(dict.fromkeys(errors)),
                timing_ms=elapsed,
                observed_at=time.time(),
                session_generation=last_gen,
                total_count=total_count,
            )

        if required_child_node_id and not any(
            part_node_id(
                parent_node_id,
                edge.child_id,
                link_id=edge.link_id,
                link_class_id=edge.link_class_id,
            )
            == required_child_node_id
            for edge in collected
        ):
            self._store.abort_children_generation(
                parent_node_id, gen, mark_stale=True
            )
            return ReadResult(
                value=tuple(collected),
                state=ReadState.PARTIAL,
                source="+".join(dict.fromkeys(sources)),
                complete=False,
                freshness=FreshnessState.STALE,
                warnings=tuple(dict.fromkeys(warnings)),
                errors=(
                    "父级直接子项结果未包含刚定位的目标节点，已保留旧路径骨架",
                ),
                timing_ms=elapsed,
                observed_at=time.time(),
                session_generation=last_gen,
                total_count=total_count,
            )

        fin_res = self._store.finalize_children_generation(
            parent_node_id,
            gen,
            complete=True,
            total_count=total_count if total_count is not None else len(collected),
            account_key=acct_key,
            cache_path=self._store.path,
            session_generation=last_gen,
            source="+".join(dict.fromkeys(sources)),
        )
        if fin_res.status != CommitStatus.COMMITTED:
            warnings.append(fin_res.reason or "children generation 提交被拒绝")
            return ReadResult(
                value=tuple(collected),
                state=ReadState.PARTIAL if collected else ReadState.ERROR,
                source="+".join(dict.fromkeys(sources)),
                complete=False,
                freshness=FreshnessState.STALE,
                warnings=tuple(dict.fromkeys(warnings)),
                errors=tuple(dict.fromkeys(errors)),
                timing_ms=elapsed,
                observed_at=time.time(),
                session_generation=last_gen,
                total_count=total_count,
            )

        state = ReadState.EMPTY if not collected else ReadState.LOADED
        return ReadResult(
            value=tuple(collected),
            state=state,
            source="+".join(dict.fromkeys(sources)),
            complete=True,
            freshness=FreshnessState.FRESH,
            warnings=tuple(dict.fromkeys(warnings)),
            errors=(),
            timing_ms=elapsed,
            observed_at=time.time(),
            session_generation=last_gen,
            total_count=len(collected),
        )

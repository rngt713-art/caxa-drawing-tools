"""Canonical design-tree path resolution and store-backed location."""

from __future__ import annotations

from typing import Any

from design_tree import (
    DesignTreeStore,
    ROOT_NODE_ID,
    folder_node_id,
    part_node_id,
    product_node_id,
    product_root_node_id,
)
from design_tree_loader import DesignTreeLoader
from part_context import (
    CancellationToken,
    DesignPath,
    FreshnessState,
    LocateResult,
    OwnerChainEvidence,
    PartContext,
    PartContextResolver,
    PathEdge,
    PathIntent,
    PathState,
    ProductRef,
    ReadState,
    ReferenceState,
    RequestPriority,
    ResolveContext,
    folder_path_key,
    normalize_folder_path,
    parse_reference_state,
)


def _int_id(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    return str(value or "").strip()


class DesignTreeLocator:
    """Resolves canonical DesignPaths via PartContextResolver + DesignTreeStore."""

    def __init__(
        self,
        resolver: PartContextResolver,
        loader: DesignTreeLoader,
        store: DesignTreeStore,
    ) -> None:
        self._resolver = resolver
        self._loader = loader
        self._store = store

    @property
    def resolver(self) -> PartContextResolver:
        return self._resolver

    @property
    def loader(self) -> DesignTreeLoader:
        return self._loader

    @property
    def store(self) -> DesignTreeStore:
        return self._store

    def locate(
        self,
        *,
        intent: PathIntent = PathIntent.OWNER,
        part_id: int = 0,
        expected_identity: str = "",
        product_id: int = 0,
        folder_path: str = "",
        hints: dict[str, Any] | None = None,
        context: PartContext | None = None,
        parent_context: PartContext | None = None,
        prefer_cache: bool = True,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> LocateResult:
        hint_map = dict(hints or {})
        if token is not None and token.is_cancelled:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=intent,
                errors=("请求已取消",),
            )

        if intent == PathIntent.FOLDER:
            return self._locate_folder(
                folder_path or hint_map.get("folder_path") or "",
                prefer_cache=prefer_cache,
                token=token,
                priority=priority,
            )
        if intent == PathIntent.PRODUCT:
            return self._locate_product(
                _int_id(product_id or hint_map.get("product_id")),
                expected_identity=expected_identity,
                folder_hint=folder_path or hint_map.get("folder_path") or "",
                hints=hint_map,
                prefer_cache=prefer_cache,
                token=token,
                priority=priority,
            )
        if intent == PathIntent.BORROW_DISPLAY:
            return self._locate_borrow_display(
                _int_id(part_id),
                expected_identity=expected_identity,
                hints=hint_map,
                parent_context=parent_context,
                prefer_cache=prefer_cache,
                token=token,
                priority=priority,
            )
        if intent == PathIntent.UPLOAD_ANCHOR:
            return self._locate_upload_anchor(
                _int_id(part_id),
                expected_identity=expected_identity,
                product_id=_int_id(product_id or hint_map.get("product_id")),
                folder_path=folder_path or hint_map.get("folder_path") or "",
                hints=hint_map,
                token=token,
                priority=priority,
            )
        target_id = _int_id(part_id)
        if (
            context is not None
            and target_id > 0
            and context.ref.part_id == target_id
            and context.owner_chain.is_usable()
        ):
            context_result = self._locate_owner_from_context(
                context,
                part_id=target_id,
                expected_identity=expected_identity,
                folder_path=folder_path or hint_map.get("folder_path") or "",
                hints=hint_map,
                token=token,
            )
            if context_result.state != PathState.INCOMPLETE:
                return context_result
        return self._locate_owner(
            target_id,
            expected_identity=expected_identity,
            product_id=_int_id(product_id or hint_map.get("product_id")),
            folder_path=folder_path or hint_map.get("folder_path") or "",
            hints=hint_map,
            prefer_cache=prefer_cache,
            token=token,
            priority=priority,
        )

    def _locate_owner_from_context(
        self,
        ctx: PartContext,
        *,
        part_id: int = 0,
        expected_identity: str = "",
        folder_path: str = "",
        hints: dict[str, Any] | None = None,
        token: CancellationToken | None = None,
    ) -> LocateResult:
        """Persist a path from an already-resolved search PartContext.

        Search already obtained Product, owner chain and target properties.
        Only the Product-root link is queried here to recover its stable edge ID.
        """
        pid = _int_id(part_id or ctx.ref.part_id)
        expected = _text(expected_identity or ctx.ref.identity)
        if pid <= 0:
            return LocateResult(
                state=PathState.NOT_FOUND,
                intent=PathIntent.OWNER,
                context=ctx,
                errors=("缺少有效的 part_id",),
            )
        basic = ctx.basic.value
        if (
            expected
            and basic is not None
            and basic.identity
            and basic.identity.casefold() != expected.casefold()
        ):
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.OWNER,
                context=ctx,
                errors=(
                    "Part(%d) 实测图号 %s 与定位图号 %s 不一致"
                    % (pid, basic.identity, expected),
                ),
            )
        if (
            ctx.basic.state == ReadState.ERROR
            or ctx.owner_chain.state == ReadState.ERROR
            or not ctx.owner_chain.is_usable()
        ):
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=ctx.owner_chain.warnings,
                errors=ctx.owner_chain.errors or ctx.basic.errors,
            )
        evidence: OwnerChainEvidence | None = ctx.owner_chain.value
        if evidence is None or evidence.path_state != PathState.RESOLVED:
            return LocateResult(
                state=(
                    evidence.path_state
                    if evidence is not None
                    else PathState.INCOMPLETE
                ),
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=evidence.warnings if evidence is not None else (),
                errors=evidence.errors if evidence is not None else (),
                evidence=(
                    {"candidate_chains": evidence.candidate_chains}
                    if evidence is not None
                    else {}
                ),
            )

        products = tuple(ctx.products.value or evidence.products or ())
        matched_ids = set(evidence.matched_product_ids)
        candidates = [
            product
            for product in products
            if not matched_ids or product.product_id in matched_ids
        ]
        hint_map = dict(hints or {})
        product_hint = _int_id(hint_map.get("product_id"))
        if product_hint > 0:
            narrowed = [
                product
                for product in candidates
                if product.product_id == product_hint
            ]
            if narrowed:
                candidates = narrowed
        if len(candidates) != 1:
            return LocateResult(
                state=(
                    PathState.AMBIGUOUS
                    if candidates
                    else PathState.INCOMPLETE
                ),
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=(
                    "搜索上下文包含多个所属 Product，需显式消歧",
                )
                if len(candidates) > 1
                else (),
                errors=(
                    "无法从搜索上下文唯一确定所属 Product",
                )
                if not candidates
                else (),
            )
        product = candidates[0]

        paths = list(
            dict.fromkeys(
                normalized
                for normalized in (
                    normalize_folder_path(value)
                    for value in product.folder_paths
                )
                if normalized
            )
        )
        hint_path = normalize_folder_path(folder_path)
        if hint_path:
            exact = [
                value
                for value in paths
                if folder_path_key(value) == folder_path_key(hint_path)
            ]
            if exact:
                paths = exact
        if len(paths) != 1:
            return LocateResult(
                state=(
                    PathState.AMBIGUOUS
                    if paths
                    else PathState.INCOMPLETE
                ),
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=(
                    "Product 对应多个 ProductFolder，需显式消歧",
                )
                if len(paths) > 1
                else (),
                errors=(
                    "搜索上下文缺少 ProductFolder canonical path",
                )
                if not paths
                else (),
            )
        resolved_folder = paths[0]

        root_edge = next(
            (
                edge
                for edge in evidence.root_edges
                if edge.parent_id == product.product_id
                and edge.child_id == evidence.root_part_id
            ),
            None,
        )
        if root_edge is None:
            root_res = self._resolver.port.product_root_parts_read(
                product.product_id,
                token=token,
                priority=RequestPriority.INTERACTIVE,
            )
            if root_res.state == ReadState.CANCELLED:
                return LocateResult(
                    state=PathState.CANCELLED,
                    intent=PathIntent.OWNER,
                    context=ctx,
                    errors=("请求已取消",),
                )
            if not root_res.is_usable() or not root_res.complete:
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.OWNER,
                    context=ctx,
                    warnings=root_res.warnings,
                    errors=root_res.errors or ("Product 根零件关系读取不完整",),
                )
            root_edge = next(
                (
                    edge
                    for edge in (root_res.value or ())
                    if edge.child_id == evidence.root_part_id
                ),
                None,
            )
        if root_edge is None:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.OWNER,
                context=ctx,
                errors=("Product 根零件关系未包含目标根零件",),
            )

        f_nid = folder_node_id(resolved_folder)
        p_nid = product_node_id(product.product_id, resolved_folder)
        root_nid = product_root_node_id(
            p_nid,
            evidence.root_part_id,
            link_id=root_edge.link_id,
            link_class_id=root_edge.link_class_id,
        )
        target_nid = root_nid
        for edge in evidence.edges:
            target_nid = part_node_id(
                target_nid,
                edge.child_id,
                link_id=edge.link_id,
                link_class_id=edge.link_class_id,
            )
        full_edges = (root_edge, *evidence.edges)
        committed_nid = self._store.upsert_path_skeleton(
            folder_path=resolved_folder,
            product=product.to_legacy_dict(),
            chain_nodes=[
                {
                    "object_id": node_id,
                    "identity": identity,
                    "name": name,
                }
                for node_id, identity, name in evidence.chain_nodes
            ],
            edges=full_edges,
            account_key=self._resolver.port.account_key,
            cache_path=self._store.path,
            session_generation=ctx.session_generation,
            source=ctx.owner_chain.source,
        )
        design_path = DesignPath(
            folder_path=resolved_folder,
            product_id=product.product_id,
            root_part_id=evidence.root_part_id,
            edges=full_edges,
            kind=PathIntent.OWNER,
            product_identity=product.identity,
            product_name=product.name,
            root_identity=evidence.chain_nodes[0][1],
            root_name=evidence.chain_nodes[0][2],
            target_part_id=pid,
            folder_node_id=f_nid,
            product_node_id=p_nid,
            target_node_id=committed_nid or target_nid,
        )
        return LocateResult(
            state=PathState.RESOLVED,
            intent=PathIntent.OWNER,
            design_path=design_path,
            node_id=design_path.target_node_id,
            context=ctx,
            evidence={"source": "resolved_part_context"},
        )

    def _ensure_folders_loaded(
        self,
        *,
        force: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> tuple[bool, tuple[str, ...], tuple[str, ...]]:
        existing = self._store.all_folders()
        root_node = self._store.node(ROOT_NODE_ID)
        root_ready = (
            root_node is not None
            and root_node.get("children_state") == "complete"
            and root_node.get("freshness") == FreshnessState.FRESH.value
        )
        if existing and not force and root_ready:
            return (True, (), ())
        if existing and not force:
            # Display-only locators may use an existing rooted snapshot while a
            # refresh happens elsewhere. Blocking every locate on a full CAXA
            # ProductFolder index adds tens of seconds and is unnecessary for a
            # path whose canonical folder/product membership is still checked.
            return (
                True,
                ("目录缓存已过期，当前使用既有根链定位；应刷新设计树目录",),
                (),
            )
        res = self._loader.load_folders(
            force_refresh=force or (bool(existing) and not root_ready),
            token=token,
            priority=priority,
        )
        if res.state == ReadState.CANCELLED:
            return (False, res.warnings, ("__CANCELLED__", *res.errors))
        if res.state == ReadState.ERROR or not res.complete:
            return (False, res.warnings, res.errors or ("目录索引读取不完整",))
        return (True, res.warnings, ())

    def _resolve_canonical_folder(
        self,
        raw_path: str,
        *,
        product_id: int = 0,
        folder_products_cache: dict[str, Any] | None = None,
        membership_verified: bool = False,
        token: CancellationToken | None = None,
        priority: RequestPriority = RequestPriority.INTERACTIVE,
    ) -> tuple[str | None, bool, tuple[str, ...], tuple[str, ...]]:
        """Validate a candidate folder path against rooted cache & product membership."""
        norm = normalize_folder_path(raw_path)
        if not norm:
            return (None, True, (), ())
        if membership_verified and product_id > 0 and "/" in norm:
            return (norm, True, (), ())
        direct_warnings: list[str] = []
        direct_errors: list[str] = []
        if not self._store.folder_path_exists(norm) and "/" in norm:
            # Resolve a missing/short path directly against one ProductFolder
            # before rebuilding the full ProductFolder catalogue. The helper
            # returns the canonical rooted display path and its direct products.
            direct_res = self._resolver.port.products_in_folder_read(
                norm,
                token=token,
                priority=priority,
            )
            direct_warnings.extend(direct_res.warnings)
            direct_errors.extend(direct_res.errors)
            if direct_res.state == ReadState.CANCELLED:
                return (None, False, tuple(direct_warnings), ("__CANCELLED__",))
            if direct_res.complete and direct_res.state != ReadState.ERROR:
                canonical = normalize_folder_path(
                    direct_res.metadata.get("folder_path") or norm
                )
                products = tuple(direct_res.value or ())
                if product_id <= 0 or any(
                    product.product_id == product_id for product in products
                ):
                    return (
                        canonical or None,
                        True,
                        tuple(direct_warnings),
                        tuple(direct_errors),
                    )
        ok, warnings, errors = self._ensure_folders_loaded(
            token=token, priority=priority
        )
        warnings = (*direct_warnings, *warnings)
        errors = (*direct_errors, *errors)
        if not ok:
            return (None, False, warnings, errors)

        candidates: list[str] = []
        if self._store.folder_path_exists(norm):
            candidates.append(self._canonical_display_for_folder(norm))
        elif "/" not in norm:
            # Match short leaf folder name only to canonical rooted paths
            leaf_cf = norm.casefold()
            for row in self._store.all_folders():
                cpath = normalize_folder_path(row.get("path"))
                if cpath and cpath.rsplit("/", 1)[-1].casefold() == leaf_cf:
                    if self._store.folder_path_exists(cpath):
                        candidates.append(cpath)

        candidates = list(dict.fromkeys(candidates))
        if not candidates:
            return (None, True, warnings, ())
        if product_id <= 0:
            if len(candidates) == 1:
                return (candidates[0], True, warnings, ())
            return (None, True, warnings, ())

        verified: list[str] = []
        incomplete = False
        all_warnings = list(warnings)
        all_errors: list[str] = []
        for cand in candidates:
            if token is not None and token.is_cancelled:
                return (None, False, tuple(all_warnings), ("__CANCELLED__",))
            cand_key = folder_path_key(cand)
            if folder_products_cache is not None and cand_key in folder_products_cache:
                prod_res = folder_products_cache[cand_key]
            else:
                prod_res = self._loader.load_folder_products(
                    folder_node_id(cand), cand, token=token, priority=priority
                )
                if folder_products_cache is not None:
                    folder_products_cache[cand_key] = prod_res
            all_warnings.extend(prod_res.warnings)
            all_errors.extend(prod_res.errors)
            if prod_res.state == ReadState.CANCELLED:
                return (None, False, tuple(all_warnings), ("__CANCELLED__",))
            if not prod_res.complete or prod_res.state == ReadState.ERROR:
                incomplete = True
                continue
            if any(p.product_id == product_id for p in (prod_res.value or ())):
                verified.append(cand)
        if len(verified) == 1:
            return (verified[0], not incomplete, tuple(all_warnings), tuple(all_errors))
        if len(verified) > 1:
            all_warnings.append("目录候选项包含多个有效路径：%s" % ", ".join(verified))
            return (None, False, tuple(all_warnings), tuple(all_errors))
        return (None, not incomplete, tuple(all_warnings), tuple(all_errors))

    def _canonical_display_for_folder(self, path: str) -> str:
        node = self._store.node(folder_node_id(path))
        if node is not None:
            disp = _text(node.get("display_path") or node.get("identity"))
            if disp:
                return disp
        return normalize_folder_path(path)

    def _locate_folder(
        self,
        raw_path: str,
        *,
        prefer_cache: bool,
        token: CancellationToken | None,
        priority: RequestPriority,
    ) -> LocateResult:
        norm = normalize_folder_path(raw_path)
        if not norm:
            return LocateResult(
                state=PathState.NOT_FOUND,
                intent=PathIntent.FOLDER,
                errors=("缺少目录路径",),
            )
        root_node = self._store.node(ROOT_NODE_ID)
        root_ready = (
            root_node is not None
            and root_node.get("children_state") == "complete"
            and root_node.get("freshness") == FreshnessState.FRESH.value
        )
        if prefer_cache and root_ready and self._store.folder_path_exists(norm):
            disp = self._canonical_display_for_folder(norm)
            fid = folder_node_id(disp)
            return LocateResult(
                state=PathState.RESOLVED,
                intent=PathIntent.FOLDER,
                design_path=DesignPath(
                    folder_path=disp,
                    product_id=0,
                    root_part_id=0,
                    kind=PathIntent.FOLDER,
                    folder_node_id=fid,
                ),
                node_id=fid,
            )
        ok, warnings, errors = self._ensure_folders_loaded(
            force=not prefer_cache, token=token, priority=priority
        )
        if "__CANCELLED__" in errors:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.FOLDER,
                errors=("请求已取消",),
            )
        if not ok:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.FOLDER,
                warnings=warnings,
                errors=errors,
            )
        if self._store.folder_path_exists(norm):
            disp = self._canonical_display_for_folder(norm)
            fid = folder_node_id(disp)
            return LocateResult(
                state=PathState.RESOLVED,
                intent=PathIntent.FOLDER,
                design_path=DesignPath(
                    folder_path=disp,
                    product_id=0,
                    root_part_id=0,
                    kind=PathIntent.FOLDER,
                    folder_node_id=fid,
                ),
                node_id=fid,
                warnings=warnings,
            )
        return LocateResult(
            state=PathState.NOT_FOUND,
            intent=PathIntent.FOLDER,
            warnings=warnings,
        )

    def _locate_product(
        self,
        product_id: int,
        *,
        expected_identity: str = "",
        folder_hint: str,
        hints: dict[str, Any],
        prefer_cache: bool,
        token: CancellationToken | None,
        priority: RequestPriority,
    ) -> LocateResult:
        hint_map = dict(hints or {})
        extra_folder_paths: list[str] = []
        query_warnings: list[str] = []
        query_errors: list[str] = []
        if product_id <= 0:
            code = _text(
                expected_identity
                or hint_map.get("product_identity")
                or hint_map.get("code")
            )
            if not code:
                return LocateResult(
                    state=PathState.NOT_FOUND,
                    intent=PathIntent.PRODUCT,
                    errors=("缺少有效 product_id",),
                )
            qprod_res = self._resolver.port.query_product_read(
                code, token=token, priority=priority
            )
            query_warnings.extend(qprod_res.warnings)
            query_errors.extend(qprod_res.errors)
            if qprod_res.state == ReadState.CANCELLED:
                return LocateResult(
                    state=PathState.CANCELLED,
                    intent=PathIntent.PRODUCT,
                    errors=("请求已取消",),
                )
            if qprod_res.state == ReadState.ERROR or not qprod_res.complete:
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.PRODUCT,
                    warnings=tuple(dict.fromkeys(query_warnings)),
                    errors=tuple(
                        dict.fromkeys(query_errors or ["产品查询失败或结果不完整"])
                    ),
                )
            exact_prods = [
                p
                for p in (qprod_res.value or ())
                if _text(p.identity).casefold() == code.casefold()
            ]
            if len(exact_prods) > 1:
                return LocateResult(
                    state=PathState.AMBIGUOUS,
                    intent=PathIntent.PRODUCT,
                    warnings=("存在多个同名或同代号产品：%s" % code,),
                )
            if len(exact_prods) == 0:
                return LocateResult(
                    state=PathState.NOT_FOUND,
                    intent=PathIntent.PRODUCT,
                    warnings=tuple(dict.fromkeys(query_warnings)),
                    errors=("未找到产品：%s" % code,),
                )
            chosen_prod = exact_prods[0]
            product_id = chosen_prod.product_id
            if not hint_map.get("product_identity") and chosen_prod.identity:
                hint_map["product_identity"] = chosen_prod.identity
            if not hint_map.get("product_name") and chosen_prod.name:
                hint_map["product_name"] = chosen_prod.name
            for fp in chosen_prod.folder_paths:
                nfp = normalize_folder_path(fp)
                if nfp and nfp not in extra_folder_paths:
                    extra_folder_paths.append(nfp)

        norm_hint = normalize_folder_path(folder_hint)
        if prefer_cache and norm_hint and self._store.folder_path_exists(norm_hint):
            pnid = product_node_id(product_id, norm_hint)
            node = self._store.node(pnid)
            if node is not None and node.get("freshness") == FreshnessState.FRESH.value:
                return LocateResult(
                    state=PathState.RESOLVED,
                    intent=PathIntent.PRODUCT,
                    design_path=DesignPath(
                        folder_path=self._canonical_display_for_folder(norm_hint),
                        product_id=product_id,
                        root_part_id=0,
                        kind=PathIntent.PRODUCT,
                        product_identity=_text(node.get("identity")),
                        product_name=_text(node.get("name")),
                        folder_node_id=folder_node_id(norm_hint),
                        product_node_id=pnid,
                    ),
                    node_id=pnid,
                )

        ok, warnings, errors = self._ensure_folders_loaded(
            force=not prefer_cache, token=token, priority=priority
        )
        if "__CANCELLED__" in errors:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.PRODUCT,
                errors=("请求已取消",),
            )
        if not ok:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.PRODUCT,
                warnings=warnings,
                errors=errors,
            )

        raw_paths: list[str] = []
        if norm_hint:
            raw_paths.append(norm_hint)
        for p in (*(hint_map.get("folder_paths") or ()), *extra_folder_paths):
            np = normalize_folder_path(p)
            if np and np not in raw_paths:
                raw_paths.append(np)

        paths_res = self._resolver.port.product_folder_paths_read(
            product_id,
            force_refresh=not prefer_cache,
            token=token,
            priority=priority,
        )
        if paths_res.state == ReadState.CANCELLED:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.PRODUCT,
                errors=("请求已取消",),
            )
        all_warnings = [*query_warnings, *warnings, *paths_res.warnings]
        all_errors = [*query_errors, *errors, *paths_res.errors]
        index_incomplete = not paths_res.complete or paths_res.state in (
            ReadState.ERROR,
            ReadState.PARTIAL,
        )
        for p in paths_res.value or ():
            np = normalize_folder_path(p)
            if np and np not in raw_paths:
                raw_paths.append(np)

        if not raw_paths:
            return LocateResult(
                state=PathState.INCOMPLETE
                if index_incomplete
                else PathState.NOT_FOUND,
                intent=PathIntent.PRODUCT,
                warnings=tuple(dict.fromkeys(all_warnings)),
                errors=tuple(dict.fromkeys(all_errors)),
            )

        valid_paths: list[DesignPath] = []
        seen_folder_keys: set[str] = set()
        folder_products_cache: dict[str, Any] = {}
        for raw_p in raw_paths:
            if token is not None and token.is_cancelled:
                return LocateResult(
                    state=PathState.CANCELLED,
                    intent=PathIntent.PRODUCT,
                    errors=("请求已取消",),
                )
            resolved_p, complete_flag, rw, re_errs = self._resolve_canonical_folder(
                raw_p,
                product_id=product_id,
                folder_products_cache=folder_products_cache,
                token=token,
                priority=priority,
            )
            all_warnings.extend(rw)
            all_errors.extend(re_errs)
            if "__CANCELLED__" in re_errs:
                return LocateResult(
                    state=PathState.CANCELLED,
                    intent=PathIntent.PRODUCT,
                    errors=("请求已取消",),
                )
            if not complete_flag:
                index_incomplete = True
            if not resolved_p:
                continue
            fk = folder_path_key(resolved_p)
            if fk in seen_folder_keys:
                continue
            seen_folder_keys.add(fk)
            pnid = product_node_id(product_id, resolved_p)
            pnode = self._store.node(pnid)
            valid_paths.append(
                DesignPath(
                    folder_path=resolved_p,
                    product_id=product_id,
                    root_part_id=0,
                    kind=PathIntent.PRODUCT,
                    product_identity=_text(
                        (pnode or {}).get("identity")
                        or hint_map.get("product_identity")
                    ),
                    product_name=_text(
                        (pnode or {}).get("name") or hint_map.get("product_name")
                    ),
                    folder_node_id=folder_node_id(resolved_p),
                    product_node_id=pnid,
                )
            )

        explicit_hint_matched = False
        if norm_hint and valid_paths:
            hint_key = folder_path_key(norm_hint)
            exact = [
                dp
                for dp in valid_paths
                if folder_path_key(dp.folder_path) == hint_key
            ]
            if len(exact) == 1:
                valid_paths = exact
                explicit_hint_matched = True

        if len(valid_paths) == 1:
            if index_incomplete and not explicit_hint_matched:
                all_warnings.append("目录索引或校验不完整，无法证明产品路径唯一")
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.PRODUCT,
                    candidates=tuple(valid_paths),
                    warnings=tuple(dict.fromkeys(all_warnings)),
                    errors=tuple(dict.fromkeys(all_errors)),
                )
            chosen = valid_paths[0]
            return LocateResult(
                state=PathState.RESOLVED,
                intent=PathIntent.PRODUCT,
                design_path=chosen,
                node_id=chosen.product_node_id,
                warnings=tuple(dict.fromkeys(all_warnings)),
                errors=tuple(dict.fromkeys(all_errors)),
            )
        if len(valid_paths) > 1:
            return LocateResult(
                state=PathState.AMBIGUOUS,
                intent=PathIntent.PRODUCT,
                candidates=tuple(valid_paths),
                warnings=tuple(dict.fromkeys(all_warnings)),
                errors=tuple(dict.fromkeys(all_errors)),
            )
        return LocateResult(
            state=PathState.INCOMPLETE
            if index_incomplete
            else PathState.NOT_FOUND,
            intent=PathIntent.PRODUCT,
            warnings=tuple(dict.fromkeys(all_warnings)),
            errors=tuple(dict.fromkeys(all_errors)),
        )

    def _locate_borrow_display(
        self,
        part_id: int,
        *,
        expected_identity: str,
        hints: dict[str, Any],
        parent_context: PartContext | None = None,
        prefer_cache: bool,
        token: CancellationToken | None,
        priority: RequestPriority,
    ) -> LocateResult:
        parent_node_hint = _text(hints.get("parent_node_id"))
        parent_part_id = _int_id(hints.get("parent_id"))
        link_id_hint = _int_id(hints.get("link_id"))

        if part_id <= 0 or (
            not parent_node_hint and parent_part_id <= 0 and link_id_hint <= 0
        ):
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.BORROW_DISPLAY,
                warnings=("BORROW_DISPLAY 需要明确借用父节点、parent_id 或 link_id",),
            )

        if prefer_cache:
            cached = self._store.find_part_nodes(part_id)
            matches: list[DesignPath] = []
            for row in cached:
                if (
                    parse_reference_state(row.get("reference_state"))
                    != ReferenceState.BORROW
                ):
                    continue
                if parent_node_hint and row.get("parent_id") != parent_node_hint:
                    continue
                if link_id_hint > 0 and int(row.get("link_id") or 0) != link_id_hint:
                    continue
                anc = self._store.ancestor_path(row["node_id"])
                if not anc or anc[0].get("node_id") != ROOT_NODE_ID:
                    continue
                if parent_part_id > 0:
                    direct_parent = anc[-2] if len(anc) >= 2 else None
                    if (
                        direct_parent is None
                        or int(direct_parent.get("object_id") or 0)
                        != parent_part_id
                    ):
                        continue
                dp = self._design_path_from_ancestors(
                    anc, intent=PathIntent.BORROW_DISPLAY
                )
                if dp is not None:
                    matches.append(dp)
            if len(matches) == 1:
                return LocateResult(
                    state=PathState.RESOLVED,
                    intent=PathIntent.BORROW_DISPLAY,
                    design_path=matches[0],
                    node_id=matches[0].target_node_id,
                )
            if len(matches) > 1:
                return LocateResult(
                    state=PathState.AMBIGUOUS,
                    intent=PathIntent.BORROW_DISPLAY,
                    candidates=tuple(matches),
                )

        if (
            parent_context is not None
            and parent_context.children.is_usable()
            and parent_context.children.complete
        ):
            context_parent_id = int(parent_context.ref.part_id or 0)
            if parent_part_id <= 0:
                parent_part_id = context_parent_id
            if context_parent_id == parent_part_id:
                parent_loc = self._locate_owner_from_context(
                    parent_context,
                    expected_identity=parent_context.ref.identity,
                )
                context_edges = tuple(parent_context.children.value or ())
                if (
                    parent_loc.state == PathState.RESOLVED
                    and parent_loc.design_path is not None
                ):
                    context_warnings = list(parent_context.children.warnings)
                    if parent_context.children.freshness != FreshnessState.FRESH:
                        context_warnings.append(
                            "复用已验证的父件借用关系快照，当前标记为 %s"
                            % parent_context.children.freshness.value
                        )
                    matched_edges = [
                        edge
                        for edge in context_edges
                        if edge.child_id == part_id
                        and edge.reference_state == ReferenceState.BORROW
                        and (
                            link_id_hint <= 0
                            or edge.link_id == link_id_hint
                        )
                    ]
                    if len(matched_edges) == 1:
                        chosen_edge = matched_edges[0]
                        if (
                            expected_identity
                            and chosen_edge.child_identity
                            and chosen_edge.child_identity.casefold()
                            != expected_identity.strip().casefold()
                        ):
                            return LocateResult(
                                state=PathState.INCOMPLETE,
                                intent=PathIntent.BORROW_DISPLAY,
                                warnings=tuple(
                                    dict.fromkeys(context_warnings)
                                ),
                                errors=("借用子件图号与预期不一致",),
                            )
                        design_path = self._append_borrow_edge(
                            parent_loc.design_path, chosen_edge
                        )
                        return LocateResult(
                            state=PathState.RESOLVED,
                            intent=PathIntent.BORROW_DISPLAY,
                            design_path=design_path,
                            node_id=design_path.target_node_id,
                            warnings=tuple(
                                dict.fromkeys(context_warnings)
                            ),
                        )
                    if len(matched_edges) > 1:
                        return LocateResult(
                            state=PathState.AMBIGUOUS,
                            intent=PathIntent.BORROW_DISPLAY,
                            candidates=tuple(
                                self._append_borrow_edge(
                                    parent_loc.design_path, edge
                                )
                                for edge in matched_edges
                            ),
                            warnings=tuple(
                                dict.fromkeys(context_warnings)
                            ),
                        )

        # Resolve parent via OWNER first, then inspect/load its children
        if parent_part_id <= 0 and parent_node_hint:
            pnode = self._store.node(parent_node_hint)
            if pnode is not None:
                parent_part_id = int(pnode.get("object_id") or 0)
        if parent_part_id <= 0:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.BORROW_DISPLAY,
                warnings=("缺少可解析的借用父件 part_id",),
            )

        parent_loc = self._locate_owner(
            parent_part_id,
            expected_identity=_text(hints.get("parent_identity")),
            product_id=_int_id(hints.get("product_id")),
            folder_path=_text(hints.get("folder_path")),
            hints={},
            prefer_cache=prefer_cache,
            token=token,
            priority=priority,
        )
        if parent_loc.state != PathState.RESOLVED or parent_loc.design_path is None:
            return LocateResult(
                state=parent_loc.state,
                intent=PathIntent.BORROW_DISPLAY,
                warnings=parent_loc.warnings,
                errors=parent_loc.errors,
            )

        parent_nid = parent_loc.node_id
        children_res = self._loader.load_part_children(
            parent_nid, parent_part_id, token=token, priority=priority
        )
        if children_res.state == ReadState.CANCELLED:
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.BORROW_DISPLAY,
                errors=("请求已取消",),
            )
        if not children_res.is_usable() or not children_res.complete:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.BORROW_DISPLAY,
                warnings=children_res.warnings,
                errors=children_res.errors,
            )

        child_edges = tuple(children_res.value or ())
        matched_edges = [
            e
            for e in child_edges
            if e.child_id == part_id
            and e.reference_state == ReferenceState.BORROW
            and (link_id_hint <= 0 or e.link_id == link_id_hint)
        ]
        if not matched_edges:
            same_child_edges = [
                edge
                for edge in child_edges
                if edge.child_id == part_id
                and (
                    link_id_hint <= 0
                    or edge.link_id == link_id_hint
                )
            ]
            if same_child_edges:
                relations = "、".join(
                    "link_id=%d:%s"
                    % (edge.link_id, edge.reference_state.value)
                    for edge in same_child_edges
                )
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.BORROW_DISPLAY,
                    warnings=children_res.warnings,
                    errors=(
                        "父件 %d 下存在目标子件 %d，但现网关系不是借用"
                        "（%s）"
                        % (parent_part_id, part_id, relations),
                    ),
                )
            return LocateResult(
                state=PathState.NOT_FOUND,
                intent=PathIntent.BORROW_DISPLAY,
                warnings=tuple(
                    dict.fromkeys(
                        [
                            *children_res.warnings,
                            (
                                "未在指定父件 %d 下找到子件 %d 的借用关系"
                                "（link_id=%d，已读取 %d 条子项）"
                            )
                            % (
                                parent_part_id,
                                part_id,
                                link_id_hint,
                                len(child_edges),
                            ),
                        ]
                    )
                ),
            )
        if len(matched_edges) > 1:
            cands = tuple(
                self._append_borrow_edge(parent_loc.design_path, e)
                for e in matched_edges
            )
            return LocateResult(
                state=PathState.AMBIGUOUS,
                intent=PathIntent.BORROW_DISPLAY,
                candidates=cands,
            )
        chosen_edge = matched_edges[0]
        if (
            expected_identity
            and chosen_edge.child_identity
            and chosen_edge.child_identity.casefold()
            != expected_identity.strip().casefold()
        ):
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.BORROW_DISPLAY,
                errors=("借用子件图号与预期不一致",),
            )
        dp = self._append_borrow_edge(parent_loc.design_path, chosen_edge)
        return LocateResult(
            state=PathState.RESOLVED,
            intent=PathIntent.BORROW_DISPLAY,
            design_path=dp,
            node_id=dp.target_node_id,
        )

    def _append_borrow_edge(
        self, base: DesignPath, edge: PathEdge
    ) -> DesignPath:
        parent_nid = base.target_node_id or product_root_node_id(
            base.product_node_id, base.root_part_id
        )
        child_nid = part_node_id(
            parent_nid,
            edge.child_id,
            link_id=edge.link_id,
            link_class_id=edge.link_class_id,
        )
        return DesignPath(
            folder_path=base.folder_path,
            product_id=base.product_id,
            root_part_id=base.root_part_id,
            edges=(*base.edges, edge),
            kind=PathIntent.BORROW_DISPLAY,
            product_identity=base.product_identity,
            product_name=base.product_name,
            root_identity=base.root_identity,
            root_name=base.root_name,
            target_part_id=edge.child_id,
            folder_node_id=base.folder_node_id,
            product_node_id=base.product_node_id,
            target_node_id=child_nid,
        )

    def _locate_upload_anchor(
        self,
        part_id: int,
        *,
        expected_identity: str,
        product_id: int,
        folder_path: str,
        hints: dict[str, Any],
        token: CancellationToken | None,
        priority: RequestPriority,
    ) -> LocateResult:
        # Per §15.2 #16 / U19: anchor MUST re-verify live in current session.
        if part_id <= 0 and product_id <= 0 and not folder_path:
            return LocateResult(
                state=PathState.NOT_FOUND,
                intent=PathIntent.UPLOAD_ANCHOR,
                errors=("缺少有效的上传锚点标识",),
            )
        if part_id <= 0 and product_id > 0:
            res = self._locate_product(
                product_id,
                expected_identity=expected_identity,
                folder_hint=folder_path,
                hints=hints,
                prefer_cache=False,
                token=token,
                priority=priority,
            )
            return LocateResult(
                state=res.state,
                intent=PathIntent.UPLOAD_ANCHOR,
                design_path=res.design_path,
                candidates=res.candidates,
                node_id=res.node_id,
                warnings=res.warnings,
                errors=res.errors,
            )
        if part_id <= 0:
            res = self._locate_folder(
                folder_path, prefer_cache=False, token=token, priority=priority
            )
            return LocateResult(
                state=res.state,
                intent=PathIntent.UPLOAD_ANCHOR,
                design_path=res.design_path,
                node_id=res.node_id,
                warnings=res.warnings,
                errors=res.errors,
            )

        rctx = ResolveContext(
            account_key=self._resolver.port.account_key,
            cache_path=str(self._store.path),
            generation=self._resolver.port.session_generation,
            force_refresh=True,
            cancel_token=token,
        )
        res = self._locate_owner(
            part_id,
            expected_identity=expected_identity,
            product_id=product_id,
            folder_path=folder_path,
            hints=hints,
            prefer_cache=False,
            resolve_ctx=rctx,
            token=token,
            priority=priority,
        )
        if res.state == PathState.RESOLVED and res.context is not None:
            if (
                res.context.basic.freshness != FreshnessState.FRESH
                or not res.context.basic.complete
            ):
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.UPLOAD_ANCHOR,
                    context=res.context,
                    warnings=res.warnings,
                    errors=("锚点基本属性未能在当前会话新鲜验证",),
                )
        return LocateResult(
            state=res.state,
            intent=PathIntent.UPLOAD_ANCHOR,
            design_path=res.design_path,
            candidates=res.candidates,
            node_id=res.node_id,
            context=res.context,
            warnings=res.warnings,
            errors=res.errors,
            evidence=res.evidence,
        )

    def _locate_owner(
        self,
        part_id: int,
        *,
        expected_identity: str,
        product_id: int,
        folder_path: str,
        hints: dict[str, Any],
        prefer_cache: bool,
        token: CancellationToken | None,
        priority: RequestPriority,
        resolve_ctx: ResolveContext | None = None,
    ) -> LocateResult:
        if part_id <= 0:
            return LocateResult(
                state=PathState.NOT_FOUND,
                intent=PathIntent.OWNER,
                errors=("缺少有效的 part_id",),
            )

        norm_folder_hint = normalize_folder_path(folder_path)
        if prefer_cache:
            cached = self._cached_owner_candidates(
                part_id,
                expected_identity=expected_identity,
                product_id=product_id,
                folder_hint=norm_folder_hint,
            )
            if len(cached) == 1:
                dp = cached[0]
                return LocateResult(
                    state=PathState.RESOLVED,
                    intent=PathIntent.OWNER,
                    design_path=dp,
                    node_id=dp.target_node_id,
                    evidence={"source": "cache"},
                )
            if len(cached) > 1:
                return LocateResult(
                    state=PathState.AMBIGUOUS,
                    intent=PathIntent.OWNER,
                    candidates=tuple(cached),
                    warnings=("缓存中存在多个有效归属路径，需显式 hint 消歧",),
                    evidence={"source": "cache"},
                )

        sections = ("basic", "products", "owner_chain")
        ctx = self._resolver.resolve(
            part_id,
            expected_identity=expected_identity,
            hints=hints,
            sections=sections,
            token=token,
            priority=priority,
            resolve_ctx=resolve_ctx,
        )
        if ctx.basic.state == ReadState.CANCELLED or (
            ctx.owner_chain.state == ReadState.CANCELLED
        ):
            return LocateResult(
                state=PathState.CANCELLED,
                intent=PathIntent.OWNER,
                context=ctx,
                errors=("请求已取消",),
            )
        if ctx.basic.state == ReadState.ERROR or not ctx.basic.complete:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=ctx.basic.warnings,
                errors=ctx.basic.errors,
            )

        oc_res = ctx.owner_chain
        evidence: OwnerChainEvidence | None = oc_res.value
        if evidence is None:
            return LocateResult(
                state=PathState.INCOMPLETE,
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=oc_res.warnings,
                errors=oc_res.errors,
            )
        if evidence.path_state in (
            PathState.CANCELLED,
            PathState.CYCLE,
            PathState.INCOMPLETE,
            PathState.NOT_FOUND,
        ):
            return LocateResult(
                state=evidence.path_state,
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=evidence.warnings,
                errors=evidence.errors,
            )
        if evidence.path_state == PathState.AMBIGUOUS:
            return LocateResult(
                state=PathState.AMBIGUOUS,
                intent=PathIntent.OWNER,
                context=ctx,
                warnings=(*evidence.warnings, "检测到多个归属父级，不能静默选择其一"),
                errors=evidence.errors,
                evidence={"candidate_chains": evidence.candidate_chains},
            )

        products_list: tuple[ProductRef, ...] = tuple(
            evidence.products or ctx.products.value or ()
        )
        matched_prod_ids = set(evidence.matched_product_ids)
        candidate_products = [
            p
            for p in products_list
            if not matched_prod_ids or p.product_id in matched_prod_ids
        ]
        if product_id > 0:
            narrowed = [p for p in candidate_products if p.product_id == product_id]
            if narrowed:
                candidate_products = narrowed

        all_warnings = list(evidence.warnings)
        all_errors = list(evidence.errors)
        valid_paths: list[DesignPath] = []
        any_incomplete = False

        owner_folder_products_cache: dict[str, Any] = {}
        cached_product_folder_keys: set[str] = set()
        for prod in candidate_products:
            # Verify Product-Part root link identity & canonical folder path
            root_parts_res = self._resolver.port.product_root_parts_read(
                prod.product_id, token=token, priority=priority
            )
            all_warnings.extend(root_parts_res.warnings)
            all_errors.extend(root_parts_res.errors)
            if root_parts_res.state == ReadState.CANCELLED:
                return LocateResult(
                    state=PathState.CANCELLED,
                    intent=PathIntent.OWNER,
                    context=ctx,
                    errors=("请求已取消",),
                )
            if not root_parts_res.complete or not root_parts_res.is_usable():
                any_incomplete = True
                continue
            root_edge = next(
                (
                    e
                    for e in (root_parts_res.value or ())
                    if e.child_id == evidence.root_part_id
                ),
                None,
            )
            if root_edge is None:
                continue

            raw_folders: list[str] = []
            verified_folder_keys: set[str] = set()
            if norm_folder_hint:
                raw_folders.append(norm_folder_hint)
            for fp in prod.folder_paths:
                nfp = normalize_folder_path(fp)
                if nfp and nfp not in raw_folders:
                    raw_folders.append(nfp)
                if nfp and "/" in nfp:
                    verified_folder_keys.add(folder_path_key(nfp))
            if prefer_cache:
                for product_node in self._store.find_product_nodes(prod.product_id):
                    ancestors = self._store.ancestor_path(
                        str(product_node.get("node_id") or "")
                    )
                    folder_row = next(
                        (
                            row
                            for row in reversed(ancestors)
                            if str(row.get("kind") or "") == "folder"
                        ),
                        None,
                    )
                    if folder_row is None:
                        continue
                    cached_path = self._canonical_display_for_folder(
                        _text(folder_row.get("display_path") or folder_row.get("identity"))
                    )
                    if cached_path and cached_path not in raw_folders:
                        raw_folders.append(cached_path)
                    if cached_path:
                        cached_product_folder_keys.add(
                            folder_path_key(cached_path)
                        )
            if not raw_folders:
                pfp_res = self._resolver.port.product_folder_paths_read(
                    prod.product_id,
                    force_refresh=not prefer_cache,
                    token=token,
                    priority=priority,
                )
                all_warnings.extend(pfp_res.warnings)
                all_errors.extend(pfp_res.errors)
                if pfp_res.state == ReadState.CANCELLED:
                    return LocateResult(
                        state=PathState.CANCELLED,
                        intent=PathIntent.OWNER,
                        context=ctx,
                        errors=("请求已取消",),
                    )
                if not pfp_res.complete:
                    any_incomplete = True
                for fp in pfp_res.value or ():
                    nfp = normalize_folder_path(fp)
                    if nfp and nfp not in raw_folders:
                        raw_folders.append(nfp)

            seen_folder_keys: set[str] = set()
            for candidate_fp in raw_folders:
                candidate_key = folder_path_key(candidate_fp)
                if (
                    prefer_cache
                    and candidate_key in cached_product_folder_keys
                    and self._store.folder_path_exists(candidate_fp)
                ):
                    resolved_fp = self._canonical_display_for_folder(candidate_fp)
                    complete_flag = True
                    rw = ()
                    re_errs = ()
                else:
                    resolved_fp, complete_flag, rw, re_errs = (
                        self._resolve_canonical_folder(
                            candidate_fp,
                            product_id=prod.product_id,
                            folder_products_cache=owner_folder_products_cache,
                            membership_verified=(
                                candidate_key in verified_folder_keys
                            ),
                            token=token,
                            priority=priority,
                        )
                    )
                all_warnings.extend(rw)
                all_errors.extend(re_errs)
                if "__CANCELLED__" in re_errs:
                    return LocateResult(
                        state=PathState.CANCELLED,
                        intent=PathIntent.OWNER,
                        context=ctx,
                        errors=("请求已取消",),
                    )
                if not complete_flag:
                    any_incomplete = True
                if not resolved_fp:
                    continue
                fk = folder_path_key(resolved_fp)
                if fk in seen_folder_keys:
                    continue
                seen_folder_keys.add(fk)

                fnid = folder_node_id(resolved_fp)
                pnid = product_node_id(prod.product_id, resolved_fp)
                root_nid = product_root_node_id(
                    pnid,
                    evidence.root_part_id,
                    link_id=root_edge.link_id,
                    link_class_id=root_edge.link_class_id,
                )
                cur_nid = root_nid
                for edge in evidence.edges:
                    cur_nid = part_node_id(
                        cur_nid,
                        edge.child_id,
                        link_id=edge.link_id,
                        link_class_id=edge.link_class_id,
                    )
                full_edges = (root_edge, *evidence.edges)
                valid_paths.append(
                    DesignPath(
                        folder_path=resolved_fp,
                        product_id=prod.product_id,
                        root_part_id=evidence.root_part_id,
                        edges=full_edges,
                        kind=PathIntent.OWNER,
                        product_identity=prod.identity,
                        product_name=prod.name,
                        root_identity=evidence.chain_nodes[0][1],
                        root_name=evidence.chain_nodes[0][2],
                        target_part_id=part_id,
                        folder_node_id=fnid,
                        product_node_id=pnid,
                        target_node_id=cur_nid,
                    )
                )

        explicit_hint_matched = False
        if norm_folder_hint and valid_paths:
            hkey = folder_path_key(norm_folder_hint)
            exact = [
                dp
                for dp in valid_paths
                if folder_path_key(dp.folder_path) == hkey
            ]
            if len(exact) == 1:
                valid_paths = exact
                explicit_hint_matched = True

        if len(valid_paths) == 1:
            if any_incomplete and not explicit_hint_matched:
                all_warnings.append("目录或产品根零件校验不完整，无法证明归属路径唯一")
                return LocateResult(
                    state=PathState.INCOMPLETE,
                    intent=PathIntent.OWNER,
                    candidates=tuple(valid_paths),
                    context=ctx,
                    warnings=tuple(dict.fromkeys(all_warnings)),
                    errors=tuple(dict.fromkeys(all_errors)),
                )
            dp = valid_paths[0]
            prod_obj = next(
                (p for p in candidate_products if p.product_id == dp.product_id),
                ProductRef(dp.product_id, dp.product_identity, dp.product_name),
            )
            chain_dicts = [
                {
                    "object_id": pid_val,
                    "identity": ident_val,
                    "name": name_val,
                }
                for pid_val, ident_val, name_val in evidence.chain_nodes
            ]
            committed_nid = self._store.upsert_path_skeleton(
                folder_path=dp.folder_path,
                product=prod_obj.to_legacy_dict(),
                chain_nodes=chain_dicts,
                edges=dp.edges,
                account_key=self._resolver.port.account_key,
                cache_path=self._store.path,
                session_generation=ctx.session_generation,
                source=oc_res.source,
            )
            final_dp = DesignPath(
                folder_path=dp.folder_path,
                product_id=dp.product_id,
                root_part_id=dp.root_part_id,
                edges=dp.edges,
                kind=dp.kind,
                product_identity=dp.product_identity,
                product_name=dp.product_name,
                root_identity=dp.root_identity,
                root_name=dp.root_name,
                target_part_id=dp.target_part_id,
                folder_node_id=dp.folder_node_id,
                product_node_id=dp.product_node_id,
                target_node_id=committed_nid or dp.target_node_id,
            )
            return LocateResult(
                state=PathState.RESOLVED,
                intent=PathIntent.OWNER,
                design_path=final_dp,
                node_id=final_dp.target_node_id,
                context=ctx,
                warnings=tuple(dict.fromkeys(all_warnings)),
                errors=tuple(dict.fromkeys(all_errors)),
            )

        if len(valid_paths) > 1:
            return LocateResult(
                state=PathState.AMBIGUOUS,
                intent=PathIntent.OWNER,
                candidates=tuple(valid_paths),
                context=ctx,
                warnings=tuple(dict.fromkeys([*all_warnings, "存在多个有效设计路径，需明确消歧"])),
                errors=tuple(dict.fromkeys(all_errors)),
            )

        return LocateResult(
            state=PathState.INCOMPLETE
            if any_incomplete
            else PathState.NOT_FOUND,
            intent=PathIntent.OWNER,
            context=ctx,
            warnings=tuple(dict.fromkeys(all_warnings)),
            errors=tuple(dict.fromkeys(all_errors)),
        )

    def _cached_owner_candidates(
        self,
        part_id: int,
        *,
        expected_identity: str,
        product_id: int,
        folder_hint: str,
    ) -> list[DesignPath]:
        rows = self._store.find_part_nodes(part_id)
        candidates: list[DesignPath] = []
        hint_key = folder_path_key(folder_hint) if folder_hint else ""
        for row in rows:
            if row.get("freshness") != FreshnessState.FRESH.value:
                continue
            if (
                expected_identity
                and _text(row.get("identity")).casefold()
                != expected_identity.strip().casefold()
            ):
                continue
            anc = self._store.ancestor_path(row["node_id"])
            if not anc or anc[0].get("node_id") != ROOT_NODE_ID:
                continue
            dp = self._design_path_from_ancestors(anc, intent=PathIntent.OWNER)
            if dp is None:
                continue
            if product_id > 0 and dp.product_id != product_id:
                continue
            if hint_key and folder_path_key(dp.folder_path) != hint_key:
                continue
            candidates.append(dp)
        return candidates

    def _design_path_from_ancestors(
        self, ancestors: list[dict], *, intent: PathIntent
    ) -> DesignPath | None:
        if not ancestors or ancestors[0].get("node_id") != ROOT_NODE_ID:
            return None
        folder_path = ""
        folder_nid = ""
        prod_id = 0
        prod_ident = ""
        prod_name = ""
        prod_nid = ""
        part_rows: list[dict] = []
        for anc in ancestors:
            kind = str(anc.get("kind") or "")
            if kind == "folder":
                folder_path = _text(anc.get("display_path") or anc.get("identity"))
                folder_nid = str(anc.get("node_id") or "")
            elif kind == "product":
                prod_id = int(anc.get("object_id") or 0)
                prod_ident = _text(anc.get("identity"))
                prod_name = _text(anc.get("name"))
                prod_nid = str(anc.get("node_id") or "")
            elif kind == "part":
                part_rows.append(anc)
        if not part_rows or prod_id <= 0 or not folder_path:
            return None
        if intent == PathIntent.OWNER:
            for prow in part_rows:
                ref_state = parse_reference_state(prow.get("reference_state"))
                if ref_state != ReferenceState.OWNER:
                    return None
        edges: list[PathEdge] = []
        root_row = part_rows[0]
        root_id = int(root_row.get("object_id") or 0)
        edges.append(
            PathEdge(
                parent_kind="product",
                parent_id=prod_id,
                child_kind="part",
                child_id=root_id,
                reference_state=parse_reference_state(
                    root_row.get("reference_state")
                ),
                link_class_id=int(root_row.get("link_class_id") or 0),
                link_id=int(root_row.get("link_id") or 0),
                parent_identity=prod_ident,
                parent_name=prod_name,
                child_identity=_text(root_row.get("identity")),
                child_name=_text(root_row.get("name")),
            )
        )
        for idx in range(1, len(part_rows)):
            parent_r = part_rows[idx - 1]
            child_r = part_rows[idx]
            edges.append(
                PathEdge(
                    parent_kind="part",
                    parent_id=int(parent_r.get("object_id") or 0),
                    child_kind="part",
                    child_id=int(child_r.get("object_id") or 0),
                    reference_state=parse_reference_state(
                        child_r.get("reference_state")
                    ),
                    link_class_id=int(child_r.get("link_class_id") or 0),
                    link_id=int(child_r.get("link_id") or 0),
                    serial_no=child_r.get("serial_no"),
                    parent_identity=_text(parent_r.get("identity")),
                    parent_name=_text(parent_r.get("name")),
                    child_identity=_text(child_r.get("identity")),
                    child_name=_text(child_r.get("name")),
                )
            )
        last = part_rows[-1]
        return DesignPath(
            folder_path=folder_path,
            product_id=prod_id,
            root_part_id=root_id,
            edges=tuple(edges),
            kind=intent,
            product_identity=prod_ident,
            product_name=prod_name,
            root_identity=_text(root_row.get("identity")),
            root_name=_text(root_row.get("name")),
            target_part_id=int(last.get("object_id") or 0),
            folder_node_id=folder_nid,
            product_node_id=prod_nid,
            target_node_id=str(last.get("node_id") or ""),
        )

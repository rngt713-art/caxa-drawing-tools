"""Domain, resolver, loader, locator, and store contract tests (U0-U20)."""

from __future__ import annotations

import os
import threading
import time
import unittest

import _support

import design_tree
from design_tree_loader import DesignTreeLoader
from design_tree_locator import DesignTreeLocator
from part_context import (
    CancellationToken,
    CommitStatus,
    FreshnessState,
    PageCursor,
    PartBasic,
    PartContextResolver,
    PartSearchCandidate,
    PartSearchResult,
    PathEdge,
    PathIntent,
    PathState,
    ProductRef,
    ReadResult,
    ReadState,
    ReferenceState,
    RequestPriority,
    ResolveContext,
    canonical_account_key,
    parse_reference_state,
)


class FakePort:
    def __init__(self, *, account_key: str = "192.0.2.1|8900|user1") -> None:
        self._account_key = account_key
        self._session_generation = 1
        self.calls: list[tuple[str, tuple]] = []
        self.lock = threading.Lock()
        self.basic_gate: threading.Event | None = None
        self.search_result: ReadResult[PartSearchResult] | None = None
        self.basics: dict[int, ReadResult[PartBasic]] = {}
        self.parents: dict[int, ReadResult[tuple[PathEdge, ...]]] = {}
        self.children_pages: dict[
            tuple[int, tuple], ReadResult[tuple[PathEdge, ...]]
        ] = {}
        self.folders_result: ReadResult[tuple[dict, ...]] = ReadResult(
            value=(), state=ReadState.EMPTY, source="fake", complete=True
        )
        self.folder_products: dict[str, ReadResult[tuple[ProductRef, ...]]] = {}
        self.folder_paths: dict[int, ReadResult[tuple[str, ...]]] = {}
        self.root_parts: dict[int, ReadResult[tuple[PathEdge, ...]]] = {}
        self.part_products: dict[int, ReadResult[tuple[ProductRef, ...]]] = {}
        self.query_products: dict[str, ReadResult[tuple[ProductRef, ...]]] = {}
        self.documents: dict[int, ReadResult[tuple[dict, ...]]] = {}
        self.sizes: ReadResult[dict[tuple[int, int], int]] = ReadResult(
            value={}, state=ReadState.EMPTY, source="fake", complete=True
        )
        self.on_page_call = None

    @property
    def session_generation(self) -> int:
        return self._session_generation

    @property
    def account_key(self) -> str:
        return self._account_key

    def _rec(self, name: str, *args) -> None:
        with self.lock:
            self.calls.append((name, args))

    def search_parts_read(self, query_text, *, limit=100, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("search", query_text, limit)
        if token is not None and token.is_cancelled:
            return ReadResult(state=ReadState.CANCELLED, session_generation=self._session_generation)
        return self.search_result or ReadResult(
            value=PartSearchResult(query_text=query_text, state=ReadState.EMPTY, complete=True),
            state=ReadState.EMPTY,
            complete=True,
            session_generation=self._session_generation,
        )

    def part_basic_by_id(self, part_id, *, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("basic", part_id)
        if self.basic_gate is not None:
            self.basic_gate.wait(2.0)
        if token is not None and token.is_cancelled:
            return ReadResult(state=ReadState.CANCELLED, session_generation=self._session_generation)
        return self.basics.get(
            part_id,
            ReadResult(state=ReadState.ERROR, errors=("not found",), session_generation=self._session_generation),
        )

    def part_parents_read(self, part_id, *, expected_identity="", allow_navigation_fallback=False, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("parents", part_id, allow_navigation_fallback)
        if token is not None and token.is_cancelled:
            return ReadResult(state=ReadState.CANCELLED, session_generation=self._session_generation)
        return self.parents.get(
            part_id,
            ReadResult(value=(), state=ReadState.EMPTY, source="sql", complete=True, session_generation=self._session_generation),
        )

    def part_children_read(self, part_id, *, cursor=None, token=None, priority=RequestPriority.INTERACTIVE):
        cur = cursor or PageCursor()
        self._rec("children", part_id, cur.cursor_key())
        if callable(self.on_page_call):
            self.on_page_call(part_id, cur)
        if token is not None and token.is_cancelled:
            return ReadResult(state=ReadState.CANCELLED, session_generation=self._session_generation)
        return self.children_pages.get(
            (part_id, cur.cursor_key()),
            ReadResult(value=(), state=ReadState.EMPTY, source="sql", complete=True, session_generation=self._session_generation),
        )

    def product_folders_read(self, *, force_refresh=False, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("folders", force_refresh)
        return self.folders_result

    def products_in_folder_read(self, folder_path, *, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("folder_products", folder_path)
        return self.folder_products.get(
            folder_path,
            ReadResult(value=(), state=ReadState.EMPTY, source="eap", complete=True, session_generation=self._session_generation),
        )

    def product_folder_paths_read(self, product_id, *, force_refresh=False, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("folder_paths", product_id, force_refresh)
        return self.folder_paths.get(
            product_id,
            ReadResult(value=(), state=ReadState.EMPTY, source="eap", complete=True, session_generation=self._session_generation),
        )

    def product_root_parts_read(self, product_id, *, prefer_sql=True, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("root_parts", product_id)
        return self.root_parts.get(
            product_id,
            ReadResult(value=(), state=ReadState.EMPTY, source="sql", complete=True, session_generation=self._session_generation),
        )

    def part_products_read(self, part_id, *, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("part_products", part_id)
        return self.part_products.get(
            part_id,
            ReadResult(value=(), state=ReadState.EMPTY, source="eap", complete=True, session_generation=self._session_generation),
        )

    def part_documents_read(self, part_id, *, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("documents", part_id)
        return self.documents.get(
            part_id,
            ReadResult(value=(), state=ReadState.EMPTY, source="eap", complete=True, session_generation=self._session_generation),
        )

    def query_product_read(self, keyword, *, token=None, priority=RequestPriority.INTERACTIVE):
        self._rec("query_product", keyword)
        return self.query_products.get(
            keyword,
            ReadResult(value=(), state=ReadState.EMPTY, source="sql", complete=True, session_generation=self._session_generation),
        )

    def document_sizes_read(self, documents, *, token=None, priority=RequestPriority.BACKGROUND):
        self._rec("sizes", len(list(documents)))
        return self.sizes


class PartContextRefactorTests(unittest.TestCase):
    def test_resolved_context_locator_reuses_known_path_without_folder_queries(self):
        with _support.temp_dir("dt_direct_folder_") as root:
            port = FakePort()
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key=port.account_key,
            )
            resolver = PartContextResolver(port)
            locator = DesignTreeLocator(
                resolver,
                DesignTreeLoader(port, store),
                store,
            )
            product = ProductRef(
                9,
                "V1311000",
                "V131",
                folder_paths=("W6系列/V1",),
            )
            port.basics[500] = ReadResult(
                value=PartBasic(500, "V1311011-02", "一级水套"),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                session_generation=port.session_generation,
            )
            port.parents[500] = ReadResult(
                value=(
                    PathEdge(
                        parent_kind="part",
                        parent_id=400,
                        child_kind="part",
                        child_id=500,
                        reference_state=ReferenceState.OWNER,
                        link_class_id=1037,
                        link_id=77,
                        parent_identity="V1311000",
                        parent_name="主机结构部件",
                    ),
                ),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
                session_generation=port.session_generation,
            )
            port.parents[400] = ReadResult(
                value=(),
                state=ReadState.EMPTY,
                source="sql",
                complete=True,
                session_generation=port.session_generation,
            )
            port.part_products[400] = ReadResult(
                value=(product,),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                session_generation=port.session_generation,
            )
            port.root_parts[9] = ReadResult(
                value=(
                    PathEdge(
                        parent_kind="product",
                        parent_id=9,
                        child_kind="part",
                        child_id=400,
                        reference_state=ReferenceState.OWNER,
                        link_class_id=1036,
                        link_id=12,
                        child_identity="V1311000",
                        child_name="主机结构部件",
                    ),
                ),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
                session_generation=port.session_generation,
            )
            port.folder_products["W6系列/V1"] = ReadResult(
                value=(product,),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                session_generation=port.session_generation,
                metadata={"folder_path": "W6系列/V1"},
            )

            ctx = resolver.resolve(
                500,
                expected_identity="V1311011-02",
                sections=("basic", "products", "owner_chain"),
            )
            result = locator.locate(
                part_id=500,
                expected_identity="V1311011-02",
                context=ctx,
                prefer_cache=True,
            )

            self.assertEqual(result.state, PathState.RESOLVED)
            self.assertEqual(result.design_path.folder_path, "W6系列/V1")
            self.assertNotIn(
                "folder_products",
                {name for name, _args in port.calls},
            )
            self.assertNotIn(
                "folder_paths",
                {name for name, _args in port.calls},
            )
            self.assertNotIn("folders", {name for name, _args in port.calls})
            self.assertEqual(
                [
                    args
                    for name, args in port.calls
                    if name == "root_parts"
                ],
                [(9,)],
            )

    def test_path_skeleton_uses_chain_names_when_parent_edges_lack_child_names(self):
        with _support.temp_dir("dt_path_names_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            target = store.upsert_path_skeleton(
                folder_path="通用件",
                product={"product_id": 1, "product_identity": "01", "product_name": "通用件"},
                chain_nodes=[
                    {"object_id": 41, "identity": "01.62", "name": "标准件"},
                    {"object_id": 6760, "identity": "01.62.15", "name": "全螺纹螺柱"},
                    {
                        "object_id": 6713,
                        "identity": "01.62.15.1690",
                        "name": "全螺纹螺柱",
                    },
                ],
                edges=[
                    PathEdge(
                        "product",
                        1,
                        "part",
                        41,
                        ReferenceState.OWNER,
                        1012,
                        35,
                    ),
                    PathEdge(
                        "part",
                        41,
                        "part",
                        6760,
                        ReferenceState.OWNER,
                        1037,
                        9972,
                    ),
                    PathEdge(
                        "part",
                        6760,
                        "part",
                        6713,
                        ReferenceState.OWNER,
                        1037,
                        9973,
                    ),
                ],
            )
            self.assertTrue(target)
            target_node = store.node(target)
            self.assertEqual(target_node["object_id"], 6713)
            self.assertEqual(target_node["identity"], "01.62.15.1690")
            self.assertEqual(target_node["name"], "全螺纹螺柱")
            ancestor_names = {
                int(row["object_id"]): (row["identity"], row["name"])
                for row in store.ancestor_path(target)
                if row["kind"] == "part"
            }
            self.assertEqual(ancestor_names[6760], ("01.62.15", "全螺纹螺柱"))
            self.assertEqual(ancestor_names[41], ("01.62", "标准件"))

    def test_display_locator_uses_stale_folder_snapshot_without_full_reindex(self):
        with _support.temp_dir("dt_stale_folders_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            store.replace_skeleton(
                [{"object_id": 1, "name": "通用件", "path": "通用件"}],
                [],
            )
            store.mark_folders_stale(error="stale", source="test")
            port = FakePort()
            locator = DesignTreeLocator(
                PartContextResolver(port),
                DesignTreeLoader(port, store),
                store,
            )
            ok, warnings, errors = locator._ensure_folders_loaded()
            self.assertTrue(ok)
            self.assertTrue(warnings)
            self.assertFalse(errors)
            self.assertFalse(any(name == "folders" for name, _ in port.calls))

    def test_owner_chain_discovers_product_into_products_section(self):
        port = FakePort()
        port.basics[100] = ReadResult(
            value=PartBasic(part_id=100, identity="03.P100", name="Root"),
            state=ReadState.LOADED,
            complete=True,
        )
        port.parents[100] = ReadResult(
            value=(),
            state=ReadState.EMPTY,
            source="sql",
            complete=True,
        )
        product = ProductRef(20, "P20", "Product 20", ("Cat",))
        port.part_products[100] = ReadResult(
            value=(product,),
            state=ReadState.LOADED,
            source="eap",
            complete=True,
        )
        port.root_parts[20] = ReadResult(
            value=(
                PathEdge(
                    "product",
                    20,
                    "part",
                    100,
                    ReferenceState.OWNER,
                    1012,
                    901,
                ),
            ),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
        )

        ctx = PartContextResolver(port).resolve(
            100,
            sections=("basic", "products", "owner_chain"),
        )

        self.assertEqual(ctx.owner_chain.value.path_state, PathState.RESOLVED)
        self.assertEqual(ctx.products.state, ReadState.LOADED)
        self.assertEqual([p.product_id for p in ctx.products.value], [20])

    def test_stale_children_abort_does_not_mark_newer_snapshot_stale(self):
        with _support.temp_dir("dt_stale_abort_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            store.replace_skeleton(
                [{"object_id": 1, "name": "Cat", "path": "Cat"}], []
            )
            store.replace_folder_products(
                design_tree.folder_node_id("Cat"),
                [{"object_id": 20, "identity": "P20", "name": "Prod20"}],
            )
            prod_nid = design_tree.product_node_id(20, "Cat")
            store.replace_product_roots(
                [prod_nid],
                [
                    {
                        "object_id": 100,
                        "identity": "03.20",
                        "name": "Root",
                        "link_id": 900,
                        "link_class_id": 1012,
                    }
                ],
            )
            parent_nid = design_tree.product_root_node_id(
                prod_nid, 100, link_id=900, link_class_id=1012
            )
            port = FakePort()
            loader = DesignTreeLoader(port, store)
            loaded = loader.load_part_children(parent_nid, 100, page_limit=10)
            self.assertEqual(loaded.state, ReadState.EMPTY)
            self.assertEqual(store.node(parent_nid)["freshness"], "fresh")

            generation_a, _ = store.begin_children_generation(parent_nid)
            generation_b, _ = store.begin_children_generation(parent_nid)
            store.abort_children_generation(parent_nid, generation_a)
            self.assertEqual(store.node(parent_nid)["freshness"], "fresh")
            store.abort_children_generation(parent_nid, generation_b)
            self.assertEqual(store.node(parent_nid)["freshness"], "stale")

    def test_force_refresh_does_not_join_normal_single_flight(self):
        port = FakePort()
        port.basic_gate = threading.Event()
        port.basics[100] = ReadResult(
            value=PartBasic(part_id=100, identity="P100", name="Part"),
            state=ReadState.LOADED,
            complete=True,
            observed_at=time.time(),
        )
        resolver = PartContextResolver(port)
        normal_done = threading.Event()
        force_done = threading.Event()

        def normal() -> None:
            try:
                resolver.resolve(100, sections=("basic",))
            finally:
                normal_done.set()

        def force() -> None:
            try:
                resolver.resolve(
                    100,
                    sections=("basic",),
                    resolve_ctx=ResolveContext(force_refresh=True),
                )
            finally:
                force_done.set()

        normal_thread = threading.Thread(target=normal)
        normal_thread.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with port.lock:
                if any(call[0] == "basic" for call in port.calls):
                    break
            time.sleep(0.01)
        force_thread = threading.Thread(target=force)
        force_thread.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with port.lock:
                basic_calls = [call for call in port.calls if call[0] == "basic"]
            if len(basic_calls) >= 2:
                break
            time.sleep(0.01)
        port.basic_gate.set()
        normal_thread.join(2.0)
        force_thread.join(2.0)
        self.assertTrue(normal_done.is_set())
        self.assertTrue(force_done.is_set())
        with port.lock:
            self.assertEqual(
                sum(1 for call in port.calls if call[0] == "basic"),
                2,
            )

    def test_resolver_children_page_limit_is_incomplete(self):
        class InfiniteChildrenPort(FakePort):
            def part_children_read(
                self,
                part_id,
                *,
                cursor=None,
                token=None,
                priority=RequestPriority.INTERACTIVE,
            ):
                cur = cursor or PageCursor()
                next_serial = cur.start + 1
                return ReadResult(
                    value=(
                        PathEdge(
                            "part",
                            part_id,
                            "part",
                            part_id + 1,
                            ReferenceState.OWNER,
                            1037,
                            next_serial,
                        ),
                    ),
                    state=ReadState.LOADED,
                    source="sql",
                    complete=True,
                    has_more=True,
                    next_serial=next_serial,
                    next_link_id=next_serial,
                    session_generation=self._session_generation,
                )

        port = InfiniteChildrenPort()
        ctx = PartContextResolver(port).resolve(100, sections=("children",))
        self.assertEqual(ctx.children.state, ReadState.PARTIAL)
        self.assertFalse(ctx.children.complete)
        self.assertIn("最大页数", " ".join(ctx.children.warnings))

    def test_u14_strict_reference_three_state_and_canonical_account_key(self):
        self.assertEqual(parse_reference_state(False), ReferenceState.OWNER)
        self.assertEqual(parse_reference_state(0), ReferenceState.OWNER)
        self.assertEqual(parse_reference_state("false"), ReferenceState.OWNER)
        self.assertEqual(parse_reference_state("NO"), ReferenceState.OWNER)
        self.assertEqual(parse_reference_state("否"), ReferenceState.OWNER)

        self.assertEqual(parse_reference_state(True), ReferenceState.BORROW)
        self.assertEqual(parse_reference_state(1), ReferenceState.BORROW)
        self.assertEqual(parse_reference_state("True"), ReferenceState.BORROW)
        self.assertEqual(parse_reference_state("是"), ReferenceState.BORROW)

        for unknown in (None, "", "maybe", 2, -1, float("nan"), object()):
            self.assertEqual(parse_reference_state(unknown), ReferenceState.UNKNOWN)

        self.assertEqual(
            canonical_account_key({"server_ip": "10.0.0.1", "server_port": 8900, "user": "Alice"}),
            canonical_account_key("10.0.0.1:8900|alice"),
        )

    def test_u2_u8_search_truncation_and_resolve_by_id_without_research(self):
        port = FakePort()
        cands = tuple(
            PartSearchCandidate(part_id=10 + i, identity=f"01.00.{i:02d}", name=f"P{i}")
            for i in range(2)
        )
        port.search_result = ReadResult(
            value=PartSearchResult(
                query_text="01.00",
                parsed_code="01.00",
                candidates=cands,
                state=ReadState.LOADED,
                limit=2,
                truncated=True,
                has_more=True,
                complete=True,
            ),
            state=ReadState.LOADED,
            complete=True,
            truncated=True,
            has_more=True,
        )
        port.basics[10] = ReadResult(
            value=PartBasic(part_id=10, identity="01.00.00", name="P0"),
            state=ReadState.LOADED,
            source="caxa_eap",
            complete=True,
            freshness=FreshnessState.FRESH,
        )

        resolver = PartContextResolver(port)
        sres = resolver.search("01.00", limit=2)
        self.assertTrue(sres.truncated)
        self.assertIsNone(sres.unique_candidate)

        ctx = resolver.resolve(10, expected_identity="01.00.00", sections=("basic",))
        self.assertEqual(ctx.basic.state, ReadState.LOADED)
        self.assertEqual(ctx.basic.value.identity, "01.00.00")
        # Known part_id MUST NOT call search or navigation
        self.assertFalse(any(name == "search" for name, _ in port.calls if _ != ("01.00", 2)))

        mismatch = resolver.resolve(10, expected_identity="99.99.99", sections=("basic", "documents"))
        self.assertEqual(mismatch.basic.state, ReadState.ERROR)
        self.assertEqual(mismatch.documents.state, ReadState.ERROR)

    def test_u17_single_flight_waiter_cancellation_isolation(self):
        port = FakePort()
        port.basic_gate = threading.Event()
        port.basics[42] = ReadResult(
            value=PartBasic(part_id=42, identity="01.42", name="Shared"),
            state=ReadState.LOADED,
            source="caxa_eap",
            complete=True,
            freshness=FreshnessState.FRESH,
        )
        resolver = PartContextResolver(port)
        t1 = CancellationToken()
        t2 = CancellationToken()
        out: dict[str, object] = {}

        def _w1():
            out["w1"] = resolver.resolve(42, sections=("basic",), token=t1)

        def _w2():
            out["w2"] = resolver.resolve(42, sections=("basic",), token=t2)

        th1 = threading.Thread(target=_w1)
        th2 = threading.Thread(target=_w2)
        th1.start()
        th2.start()
        time.sleep(0.05)
        t1.cancel()
        th1.join(1.0)
        port.basic_gate.set()
        th2.join(1.0)

        self.assertEqual(out["w1"].basic.state, ReadState.CANCELLED)
        self.assertEqual(out["w2"].basic.state, ReadState.LOADED)
        self.assertEqual(sum(1 for name, _ in port.calls if name == "basic"), 1)

    def test_u14_u5_owner_chain_rejects_unknown_cycle_and_missing(self):
        port = FakePort()
        resolver = PartContextResolver(port)

        # UNKNOWN reference edge makes chain INCOMPLETE with warning
        port.basics[50] = ReadResult(
            value=PartBasic(part_id=50, identity="01.50", name="BadRef"),
            state=ReadState.LOADED,
            complete=True,
            freshness=FreshnessState.FRESH,
        )
        port.parents[50] = ReadResult(
            value=(
                PathEdge(
                    parent_kind="part",
                    parent_id=51,
                    child_kind="part",
                    child_id=50,
                    reference_state=ReferenceState.UNKNOWN,
                    link_id=501,
                    link_class_id=1037,
                ),
            ),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
        )
        ctx = resolver.resolve(50, sections=("basic", "owner_chain"))
        self.assertEqual(ctx.owner_chain.value.path_state, PathState.INCOMPLETE)
        self.assertTrue(ctx.owner_chain.warnings)

        # Cycle detection -> PathState.CYCLE
        port.basics[60] = ReadResult(
            value=PartBasic(part_id=60, identity="01.60", name="CycleA"),
            state=ReadState.LOADED,
            complete=True,
            freshness=FreshnessState.FRESH,
        )
        port.parents[60] = ReadResult(
            value=(
                PathEdge("part", 61, "part", 60, ReferenceState.OWNER, 1037, 601),
            ),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
        )
        port.parents[61] = ReadResult(
            value=(
                PathEdge("part", 60, "part", 61, ReferenceState.OWNER, 1037, 602),
            ),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
        )
        cycle_ctx = resolver.resolve(60, sections=("basic", "owner_chain"))
        self.assertEqual(cycle_ctx.owner_chain.value.path_state, PathState.CYCLE)

    def test_u15_u16_u18_staging_stable_edge_ids_and_generation_isolation(self):
        with _support.temp_dir("dt_stage_") as root:
            db_path = os.path.join(root, "tree.sqlite3")
            store = design_tree.DesignTreeCache(
                db_path, account_key="192.0.2.1|8900|user1"
            )
            store.replace_skeleton([{"object_id": 1, "name": "Cat", "path": "Cat"}], [])
            store.replace_folder_products(
                design_tree.folder_node_id("Cat"),
                [{"object_id": 20, "identity": "P20", "name": "Prod20"}],
            )
            prod_nid = design_tree.product_node_id(20, "Cat")
            store.replace_product_roots(
                [prod_nid],
                [{"object_id": 100, "identity": "03.20", "name": "Root", "link_id": 900, "link_class_id": 1012}],
            )
            parent_nid = design_tree.product_root_node_id(prod_nid, 100, link_id=900, link_class_id=1012)
            self.assertTrue(parent_nid.startswith("product-root:"))

            # U15: same parent-child with two distinct links keeps deterministic order-independent IDs
            port = FakePort()
            loader = DesignTreeLoader(port, store)
            p1 = PathEdge("part", 100, "part", 101, ReferenceState.OWNER, 1037, 1, serial_no=1, child_identity="01.101", child_name="A")
            p2 = PathEdge("part", 100, "part", 101, ReferenceState.BORROW, 1037, 2, serial_no=2, child_identity="01.101", child_name="A")
            c0 = PageCursor(limit=1)
            c1 = PageCursor(limit=1, after_serial=1, after_link_id=1, start=1)
            port.children_pages[(100, c0.cursor_key())] = ReadResult(
                value=(p1,), state=ReadState.LOADED, source="sql", complete=True, has_more=True, next_serial=1, next_link_id=1
            )
            port.children_pages[(100, c1.cursor_key())] = ReadResult(
                value=(p2,), state=ReadState.LOADED, source="sql", complete=True, has_more=False
            )
            res = loader.load_part_children(parent_nid, 100, page_limit=1)
            self.assertEqual(res.state, ReadState.LOADED)
            kids = store.children(parent_nid)
            self.assertEqual(len(kids), 2)
            self.assertIn(design_tree.part_edge_node_id(parent_nid, 1037, 1), {k["node_id"] for k in kids})
            self.assertIn(design_tree.part_edge_node_id(parent_nid, 1037, 2), {k["node_id"] for k in kids})

            # U16 & U18: failed new generation keeps old active snapshot intact
            port.children_pages[(100, c0.cursor_key())] = ReadResult(
                value=(p2,), state=ReadState.LOADED, source="sql", complete=True, has_more=True, next_serial=2, next_link_id=2
            )
            port.children_pages[(100, PageCursor(limit=1, after_serial=2, after_link_id=2, start=1).cursor_key())] = ReadResult(
                state=ReadState.ERROR, errors=("sql failed mid-page",), complete=False
            )
            fail_res = loader.load_part_children(parent_nid, 100, page_limit=1)
            self.assertEqual(fail_res.state, ReadState.PARTIAL)
            self.assertEqual(len(store.children(parent_nid)), 2)
            self.assertEqual(store.node(parent_nid)["freshness"], "stale")

            # Account mismatch rejected
            gen, _ = store.begin_children_generation(parent_nid, account_key="192.0.2.1|8900|user1")
            bad = store.stage_children_page(parent_nid, gen, [], account_key="192.0.2.1|8900|other")
            self.assertEqual(bad.status, CommitStatus.ACCOUNT_MISMATCH)
            store.abort_children_generation(parent_nid, gen)

    def test_u9_u10_u19_locator_ambiguity_borrow_display_and_anchor_freshness(self):
        with _support.temp_dir("dt_loc_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            port = FakePort()
            port.folders_result = ReadResult(
                value=(
                    {"object_id": 1, "path": "S1", "name": "S1"},
                    {"object_id": 2, "path": "S2", "name": "S2"},
                ),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
            )
            p20 = ProductRef(20, "P20", "Prod20", ("S1", "S2"))
            port.folder_products["S1"] = ReadResult(value=(p20,), state=ReadState.LOADED, complete=True)
            port.folder_products["S2"] = ReadResult(value=(p20,), state=ReadState.LOADED, complete=True)
            port.folder_paths[20] = ReadResult(value=("S1", "S2"), state=ReadState.LOADED, complete=True)
            port.root_parts[20] = ReadResult(
                value=(PathEdge("product", 20, "part", 200, ReferenceState.OWNER, 1012, 901, child_identity="03.20", child_name="M20"),),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
            )
            port.part_products[200] = ReadResult(value=(p20,), state=ReadState.LOADED, complete=True)
            port.basics[200] = ReadResult(
                value=PartBasic(part_id=200, identity="03.20", name="M20"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.FRESH,
            )
            port.basics[201] = ReadResult(
                value=PartBasic(part_id=201, identity="01.201", name="Child"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.FRESH,
            )
            port.parents[201] = ReadResult(
                value=(
                    PathEdge("part", 200, "part", 201, ReferenceState.OWNER, 1037, 902, parent_identity="03.20", parent_name="M20", child_identity="01.201", child_name="Child"),
                ),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
            )

            resolver = PartContextResolver(port)
            loader = DesignTreeLoader(port, store)
            locator = DesignTreeLocator(resolver, loader, store)

            # U9: two valid folders without hint -> AMBIGUOUS (never pick [0])
            amb = locator.locate(intent=PathIntent.OWNER, part_id=201, expected_identity="01.201")
            self.assertEqual(amb.state, PathState.AMBIGUOUS)
            self.assertEqual(len(amb.candidates), 2)

            # With explicit folder hint -> RESOLVED
            res = locator.locate(intent=PathIntent.OWNER, part_id=201, expected_identity="01.201", folder_path="S2")
            self.assertEqual(res.state, PathState.RESOLVED)
            self.assertEqual(res.design_path.folder_path, "S2")

            # U10: BORROW_DISPLAY requires explicit parent/link context
            missing_borrow = locator.locate(intent=PathIntent.BORROW_DISPLAY, part_id=201)
            self.assertEqual(missing_borrow.state, PathState.INCOMPLETE)

            # U19: UPLOAD_ANCHOR refuses stale-only read
            port.basics[201] = ReadResult(
                value=PartBasic(part_id=201, identity="01.201", name="Child"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.STALE,
            )
            stale_anchor = locator.locate(
                intent=PathIntent.UPLOAD_ANCHOR,
                part_id=201,
                expected_identity="01.201",
                folder_path="S2",
            )
            self.assertEqual(stale_anchor.state, PathState.INCOMPLETE)

    def test_locator_re_resolves_borrow_child_with_top_level_canonical_folder(self):
        with _support.temp_dir("dt_borrow_context_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            port = FakePort()
            product = ProductRef(20, "P20", "Prod20", ("S1",))
            port.folders_result = ReadResult(
                value=({"object_id": 1, "path": "S1", "name": "S1"},),
                state=ReadState.LOADED,
                complete=True,
            )
            port.folder_products["S1"] = ReadResult(
                value=(product,),
                state=ReadState.LOADED,
                complete=True,
            )
            port.root_parts[20] = ReadResult(
                value=(
                    PathEdge(
                        "product",
                        20,
                        "part",
                        200,
                        ReferenceState.OWNER,
                        1012,
                        901,
                        child_identity="03.20",
                        child_name="M20",
                    ),
                ),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
            )
            port.part_products[200] = ReadResult(
                value=(product,),
                state=ReadState.LOADED,
                complete=True,
            )
            port.basics[200] = ReadResult(
                value=PartBasic(part_id=200, identity="03.20", name="M20"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.FRESH,
            )
            port.basics[202] = ReadResult(
                value=PartBasic(part_id=202, identity="04.202", name="Borrowed"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.FRESH,
            )
            borrow_edge = PathEdge(
                "part",
                200,
                "part",
                202,
                ReferenceState.BORROW,
                1037,
                903,
                parent_identity="03.20",
                parent_name="M20",
                child_identity="04.202",
                child_name="Borrowed",
            )
            port.children_pages[(200, PageCursor().cursor_key())] = ReadResult(
                value=(borrow_edge,),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
            )

            resolver = PartContextResolver(port)
            loader = DesignTreeLoader(port, store)
            locator = DesignTreeLocator(resolver, loader, store)
            search_context = resolver.resolve(
                200,
                expected_identity="03.20",
                hints={"name": "M20"},
                sections=("basic", "products", "owner_chain", "children"),
            )
            self.assertTrue(search_context.children.complete)
            # Simulate the branch not being materialized in the design tree yet.
            # Canonical Product membership must still make re-resolution work.
            port.folder_products["S1"] = ReadResult(
                state=ReadState.ERROR,
                errors=("folder products unavailable",),
                complete=False,
            )
            folder_calls_before = sum(
                1 for name, _args in port.calls if name == "folder_products"
            )
            located = locator.locate(
                intent=PathIntent.BORROW_DISPLAY,
                part_id=202,
                expected_identity="04.202",
                hints={"parent_id": 200, "link_id": 903},
                context=None,
                prefer_cache=True,
            )

            self.assertEqual(located.state, PathState.RESOLVED)
            self.assertTrue(located.node_id.startswith("part-edge:"))
            self.assertEqual(
                sum(
                    1
                    for name, _args in port.calls
                    if name == "folder_products"
                ),
                folder_calls_before,
            )

    def test_v2_cache_schema_automatically_rebuilt_to_v3(self):
        import sqlite3

        with _support.temp_dir("dt_v2_") as root:
            db = os.path.join(root, "legacy.sqlite3")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT INTO meta VALUES('schema', '2')")
            conn.execute("CREATE TABLE nodes(node_id TEXT PRIMARY KEY)")
            conn.commit()
            conn.close()

            cache = design_tree.DesignTreeCache(db, account_key="user")
            self.assertEqual(cache.meta("schema"), "3")
            self.assertEqual(cache.count(), 0)

    def test_partial_folders_preserve_existing_cache_and_force_recheck(self):
        with _support.temp_dir("dt_partial_folders_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            port = FakePort()
            port.folders_result = ReadResult(
                value=(
                    {"object_id": 1, "path": "S1", "name": "S1"},
                    {"object_id": 2, "path": "S2", "name": "S2"},
                ),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
            )
            resolver = PartContextResolver(port)
            loader = DesignTreeLoader(port, store)
            locator = DesignTreeLocator(resolver, loader, store)

            first = loader.load_folders()
            self.assertEqual(first.state, ReadState.LOADED)
            self.assertEqual(len(store.all_folders()), 2)

            # Simulate a partial folder refresh missing S2 -> must NOT delete S2
            port.folders_result = ReadResult(
                value=({"object_id": 1, "path": "S1", "name": "S1"},),
                state=ReadState.PARTIAL,
                source="eap",
                complete=False,
                warnings=("部分目录异常",),
            )
            partial_res = loader.load_folders(force_refresh=True)
            self.assertEqual(partial_res.state, ReadState.PARTIAL)
            folder_paths = {row["path"] for row in store.all_folders()}
            self.assertEqual(folder_paths, {"S1", "S2"})
            self.assertEqual(store.node(design_tree.ROOT_NODE_ID)["freshness"], "stale")

            # Display locator may use the existing rooted folder snapshot without
            # synchronously rebuilding the full CAXA folder index.
            port.calls.clear()
            port.folders_result = ReadResult(
                value=(
                    {"object_id": 1, "path": "S1", "name": "S1"},
                    {"object_id": 2, "path": "S2", "name": "S2"},
                ),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
            )
            res = locator.locate(intent=PathIntent.FOLDER, folder_path="S2", prefer_cache=True)
            self.assertEqual(res.state, PathState.RESOLVED)
            self.assertFalse(any(name == "folders" for name, _ in port.calls))

            # Explicit/upload-anchor refresh still rebuilds the stale index.
            ok, _warnings, _errors = locator._ensure_folders_loaded(force=True)
            self.assertTrue(ok)
            self.assertTrue(any(name == "folders" for name, _ in port.calls))

    def test_incomplete_index_or_root_verification_refuses_resolved_without_explicit_hint(self):
        with _support.temp_dir("dt_incomplete_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            port = FakePort()
            port.folders_result = ReadResult(
                value=(
                    {"object_id": 1, "path": "S1", "name": "S1"},
                    {"object_id": 2, "path": "S2", "name": "S2"},
                ),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
            )
            p20 = ProductRef(20, "03.P20", "Prod20", ("S1", "S2"))
            p21 = ProductRef(21, "03.P21", "Prod21", ("S2",))
            port.folder_products["S1"] = ReadResult(value=(p20,), state=ReadState.LOADED, complete=True)
            port.folder_products["S2"] = ReadResult(state=ReadState.ERROR, complete=False, errors=("S2 timeout",))
            port.folder_paths[20] = ReadResult(value=("S1", "S2"), state=ReadState.LOADED, complete=True)
            port.root_parts[20] = ReadResult(
                value=(PathEdge("product", 20, "part", 200, ReferenceState.OWNER, 1012, 901, child_identity="03.20", child_name="M20"),),
                state=ReadState.LOADED,
                source="sql",
                complete=True,
            )
            port.root_parts[21] = ReadResult(state=ReadState.ERROR, source="sql", complete=False, errors=("root fail",))
            port.part_products[200] = ReadResult(value=(p20,), state=ReadState.LOADED, complete=True)
            port.basics[200] = ReadResult(
                value=PartBasic(part_id=200, identity="03.20", name="M20"),
                state=ReadState.LOADED,
                complete=True,
                freshness=FreshnessState.FRESH,
            )

            resolver = PartContextResolver(port)
            loader = DesignTreeLoader(port, store)
            locator = DesignTreeLocator(resolver, loader, store)

            # Product intent: S1 verified, S2 failed -> INCOMPLETE (not RESOLVED)
            prod_res = locator.locate(
                intent=PathIntent.PRODUCT,
                product_id=20,
                prefer_cache=False,
            )
            self.assertEqual(prod_res.state, PathState.INCOMPLETE)
            self.assertEqual(len(prod_res.candidates), 1)

            # Owner intent: Product 20 has two canonical folders, so the result
            # must remain AMBIGUOUS rather than choosing one or trusting a
            # partial folder index.
            owner_res = locator.locate(
                intent=PathIntent.OWNER,
                part_id=200,
                expected_identity="03.20",
                prefer_cache=False,
            )
            self.assertEqual(owner_res.state, PathState.AMBIGUOUS)
            self.assertEqual(len(owner_res.candidates), 2)

            # With explicit folder hint on S1, Product locate CAN resolve
            hinted_prod = locator.locate(
                intent=PathIntent.PRODUCT,
                product_id=20,
                folder_path="S1",
                prefer_cache=False,
            )
            self.assertEqual(hinted_prod.state, PathState.RESOLVED)
            self.assertEqual(hinted_prod.design_path.folder_path, "S1")

    def test_user_supplied_short_folder_hint_is_not_treated_as_canonical(self):
        with _support.temp_dir("dt_short_hint_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            port = FakePort()
            port.folders_result = ReadResult(
                value=({"object_id": 1, "path": "S1", "name": "S1"},),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
            )
            port.folder_paths[20] = ReadResult(
                value=(),
                state=ReadState.EMPTY,
                source="eap",
                complete=True,
            )
            product = ProductRef(20, "P20", "Prod20", ())
            port.folder_products["W30"] = ReadResult(
                value=(product,),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
            )

            locator = DesignTreeLocator(
                PartContextResolver(port),
                DesignTreeLoader(port, store),
                store,
            )
            result = locator.locate(
                intent=PathIntent.PRODUCT,
                product_id=20,
                folder_path="W30",
                prefer_cache=False,
            )

            self.assertEqual(result.state, PathState.NOT_FOUND)
            self.assertFalse(
                any(
                    name == "folder_products" and args[0] == "W30"
                    for name, args in port.calls
                ),
                "a user-supplied short name must not be used as unique folder proof",
            )

    def test_section_cache_ttl_expiration_lru_eviction_and_5tuple_invalidate(self):
        port = FakePort()
        for pid in range(1, 22):
            port.basics[pid] = ReadResult(
                value=PartBasic(part_id=pid, identity="01.%02d" % pid, name="N%d" % pid),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time(),
            )
            port.documents[pid] = ReadResult(
                value=({"object_id": 500 + pid, "name": "D%d.pdf" % pid},),
                state=ReadState.LOADED,
                source="eap",
                complete=True,
                freshness=FreshnessState.FRESH,
                observed_at=time.time() - 5.0,
            )
            port.root_parts[pid] = ReadResult(value=(), state=ReadState.EMPTY, complete=True)

        resolver = PartContextResolver(
            port,
            section_ttls={"basic": 300.0, "documents": 2.0},
            max_cache_entries=16,
        )
        # documents observed 5s ago (> 2s TTL) misses on next resolve, while basic hits
        resolver.resolve(1, sections=("basic", "documents"))
        port.documents[1] = ReadResult(
            value=({"object_id": 999, "name": "D1-new.pdf"},),
            state=ReadState.LOADED,
            source="eap",
            complete=True,
            freshness=FreshnessState.FRESH,
            observed_at=time.time(),
        )
        ctx2 = resolver.resolve(1, sections=("basic", "documents"))
        self.assertEqual(ctx2.documents.value[0]["object_id"], 999)
        basic_calls = [c for c in port.calls if c == ("basic", (1,))]
        doc_calls = [c for c in port.calls if c == ("documents", (1,))]
        self.assertEqual(len(basic_calls), 1)
        self.assertEqual(len(doc_calls), 2)

        # LRU eviction keeps cache size <= max_cache_entries (16)
        for pid in range(2, 21):
            resolver.resolve(pid, sections=("basic",))
        self.assertLessEqual(len(resolver._section_cache), 16)

        # 5-tuple owner_chain cache key (with root_ids) must not crash invalidate()
        resolver.resolve(1, sections=("owner_chain",), hints={"root_ids": [10]})
        resolver.invalidate(part_id=1)

    def test_children_pagination_mid_source_switch_refuses_complete_and_preserves_snapshot(self):
        with _support.temp_dir("dt_src_switch_") as root:
            store = design_tree.DesignTreeCache(
                os.path.join(root, "tree.sqlite3"),
                account_key="192.0.2.1|8900|user1",
            )
            parent_nid = store.upsert_path_skeleton(
                folder_path="S1",
                product={"object_id": 1, "identity": "P1", "name": "P1"},
                chain_nodes=[{"object_id": 100, "identity": "01.100", "name": "Root"}],
                edges=(PathEdge("product", 1, "part", 100, ReferenceState.OWNER, 1012, 1),),
                account_key="192.0.2.1|8900|user1",
                cache_path=store.path,
                session_generation=1,
            )
            old_edge = PathEdge("part", 100, "part", 101, ReferenceState.OWNER, 1037, 11, serial_no=1, child_identity="01.101")
            port = FakePort()
            cur0 = PageCursor(limit=1)
            port.children_pages[(100, cur0.cursor_key())] = ReadResult(
                value=(old_edge,), state=ReadState.LOADED, source="caxa_dal_readonly", complete=True, has_more=False
            )
            loader = DesignTreeLoader(port, store)
            ok = loader.load_part_children(parent_nid, 100, page_limit=1)
            self.assertEqual(ok.state, ReadState.LOADED)

            # Now simulate SQL on page 1 switching to EAP mid-pagination on page 2
            cur1 = PageCursor(limit=1, after_serial=1, after_link_id=11, start=1)
            new_e1 = PathEdge("part", 100, "part", 201, ReferenceState.OWNER, 1037, 21, serial_no=1, child_identity="01.201")
            new_e2 = PathEdge("part", 100, "part", 202, ReferenceState.OWNER, 1037, 22, serial_no=2, child_identity="01.202")
            port.children_pages[(100, cur0.cursor_key())] = ReadResult(
                value=(new_e1,),
                state=ReadState.LOADED,
                source="caxa_dal_readonly",
                complete=True,
                has_more=True,
                next_serial=1,
                next_link_id=21,
            )
            port.children_pages[(100, cur1.cursor_key())] = ReadResult(
                value=(new_e2,),
                state=ReadState.LOADED,
                source="caxa_eap",
                complete=True,
                has_more=False,
            )
            mixed = loader.load_part_children(parent_nid, 100, page_limit=1)
            self.assertFalse(mixed.complete)
            self.assertNotEqual(mixed.state, ReadState.LOADED)
            self.assertTrue(any("数据源" in w for w in mixed.warnings))
            # Prior active snapshot (101) remains intact
            rows = store.children(parent_nid)
            self.assertEqual([r["object_id"] for r in rows], [101])

    def test_query_service_navigate_delegates_to_part_context_resolver(self):
        from query_service import CaxaQueryService

        seen_cmds: list[str] = []

        class ResolverOnlyBridge:
            session_generation = 1

            def login(self, ip, port, user, password):
                return {"ok": True}

            def stop(self):
                pass

            def call(self, command, timeout=0, idempotent=None):
                cmd = command["cmd"]
                seen_cmds.append(cmd)
                if cmd == "query_part_navigation":
                    raise AssertionError("navigate() must NOT call legacy query_part_navigation")
                if cmd == "search_parts_sql":
                    return {
                        "ok": True,
                        "source": "caxa_dal_readonly",
                        "items": [{"object_id": 500, "identity": "01.NAV.1", "name": "底座"}],
                    }
                if cmd == "part_basic_by_id":
                    return {
                        "ok": True,
                        "source": "caxa_eap",
                        "part": {
                            "object_id": 500,
                            "class_id": 1019,
                            "identity": "01.NAV.1",
                            "name": "底座",
                            "MaterialNo": "01.NAV.1",
                        },
                    }
                if cmd == "part_parents_sql":
                    pid = int(command["part_id"])
                    if pid == 500:
                        return {
                            "ok": True,
                            "source": "caxa_dal_readonly",
                            "parents": [
                                {
                                    "parent_id": 400,
                                    "parent_identity": "03.NAV",
                                    "parent_name": "整机",
                                    "reference": False,
                                    "link_id": 77,
                                    "link_class_id": 1037,
                                }
                            ],
                        }
                    return {"ok": True, "source": "caxa_dal_readonly", "parents": []}
                if cmd == "find_products_by_part":
                    return {
                        "ok": True,
                        "source": "caxa_dal_readonly",
                        "products": [
                            {
                                "product_id": 9,
                                "identity": "P9",
                                "name": "测试整机",
                                "folder_paths": ["系列/标准"],
                            }
                        ],
                    }
                if cmd == "related_objects":
                    oid = int(command.get("object_id") or 0)
                    if oid == 400:
                        return {
                            "ok": True,
                            "source": "caxa_eap",
                            "items": [
                                {
                                    "object_id": 9,
                                    "class_id": 1012,
                                    "class_name": "Product",
                                    "IdentityNo": "P9",
                                    "name": "测试整机",
                                    "folder_paths": ["系列/标准"],
                                }
                            ],
                        }
                    return {"ok": True, "source": "caxa_eap", "items": []}
                if cmd == "product_root_parts_sql":
                    return {
                        "ok": True,
                        "source": "caxa_dal_readonly",
                        "items": [{"object_id": 400, "identity": "03.NAV", "name": "整机", "link_id": 12, "link_class_id": 1036}],
                    }
                if cmd == "part_children_sql":
                    return {"ok": True, "source": "caxa_dal_readonly", "items": [], "has_more": False}
                raise AssertionError("Unexpected bridge command: %r" % command)

        with _support.temp_dir("qs_nav_delegate_") as root:
            svc = CaxaQueryService(bridge_factory=ResolverOnlyBridge, cache_root=root)
            svc.connect({"server_ip": "127.0.0.1", "server_port": 8900, "user": "tester"})
            nav = svc.navigate("01.NAV.1")
            self.assertEqual(nav["part"]["object_id"], 500)
            self.assertEqual(nav["own_parents"][0]["parent_id"], 400)
            self.assertEqual(nav["products"][0]["product_id"], 9)
            self.assertEqual(nav["products"][0]["folder_paths"], ["系列/标准"])
            self.assertIn("search_parts_sql", seen_cmds)
            self.assertIn("part_basic_by_id", seen_cmds)
            self.assertNotIn("query_part_navigation", seen_cmds)


class RemediatedArchitectureTests(unittest.TestCase):
    def test_design_tree_row_to_node_preserves_none_for_unknown_reference(self):
        with _support.temp_dir("dt_unknown_ref_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.db"),
                account_key="127.0.0.1|8900|u",
            )
            with cache._connection() as conn:
                conn.execute(
                    "INSERT INTO nodes("
                    "node_id,parent_id,kind,object_id,identity,name,display_path,"
                    "reference,reference_state,link_id,link_class_id,serial_no,sort_key,"
                    "data_json,updated_at,loaded_at,last_validated_at,source,freshness,"
                    "node_write_seq,account_key,session_generation,"
                    "children_state,children_total,children_updated_at,children_generation"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        "part:root:555",
                        design_tree.ROOT_NODE_ID,
                        "part",
                        555,
                        "01.UNK.1",
                        "未知边",
                        "",
                        0,
                        "unknown",
                        0,
                        0,
                        None,
                        "01.unk.1",
                        "{}",
                        10,
                        10,
                        10,
                        "test",
                        "fresh",
                        1,
                        cache.account_key,
                        1,
                        "unknown",
                        0,
                        0,
                        0,
                    ),
                )
            node = cache.node("part:root:555")
            self.assertIsNotNone(node)
            self.assertIsNone(node["reference"])
            self.assertEqual(node["reference_state"], "unknown")

    def test_query_service_part_parents_sql_preserves_unknown_reference(self):
        from query_service import CaxaQueryService

        class _ParentSqlBridge:
            def call(self, cmd, timeout=30.0):
                if cmd.get("cmd") == "part_parents_sql":
                    return {
                        "ok": True,
                        "parents": [
                            {"parent_id": 10, "parent_identity": "A", "parent_name": "P1", "reference": None},
                            {"parent_id": 11, "parent_identity": "B", "parent_name": "P2", "reference": 2},
                            {"parent_id": 12, "parent_identity": "C", "parent_name": "P3", "reference": 0},
                            {"parent_id": 13, "parent_identity": "D", "parent_name": "P4", "reference": 1},
                        ],
                    }
                return {"ok": True}

            def login(self, *args):
                return {"ok": True}

            def stop(self):
                return None

        with _support.temp_dir("qs_parents_unk_") as root:
            svc = CaxaQueryService(bridge_factory=_ParentSqlBridge, cache_root=root)
            svc.connect({"server_ip": "127.0.0.1", "server_port": 8900, "user": "u"})
            rows = svc.part_parents_sql(99)
            self.assertIsNone(rows[0]["reference"])
            self.assertEqual(rows[0]["reference_state"], "unknown")
            self.assertIsNone(rows[1]["reference"])
            self.assertEqual(rows[1]["reference_state"], "unknown")
            self.assertIs(rows[2]["reference"], False)
            self.assertEqual(rows[2]["reference_state"], "owner")
            self.assertIs(rows[3]["reference"], True)
            self.assertEqual(rows[3]["reference_state"], "borrow")

    def test_cancellation_token_unsubscribe_and_gate_cleanup(self):
        from query_service import QueryCancelledError, _PriorityCommandGate

        token = CancellationToken()
        fired = []
        unsub = token.on_cancel(lambda: fired.append(True))
        self.assertEqual(token.callback_count, 1)
        unsub()
        unsub()
        self.assertEqual(token.callback_count, 0)
        token.cancel()
        self.assertEqual(fired, [])

        reused_token = CancellationToken()
        gate = _PriorityCommandGate()
        for _ in range(5):
            gate.acquire(RequestPriority.INTERACTIVE, token=reused_token)
            gate.release()
            self.assertEqual(reused_token.callback_count, 0)

        gate.acquire(RequestPriority.INTERACTIVE)
        cancel_tok = CancellationToken()
        errors = []

        def _waiter():
            try:
                gate.acquire(RequestPriority.INTERACTIVE, token=cancel_tok)
            except QueryCancelledError as exc:
                errors.append(exc)

        t = threading.Thread(target=_waiter)
        t.start()
        time.sleep(0.05)
        cancel_tok.cancel()
        t.join(timeout=2.0)
        gate.release()
        self.assertEqual(len(errors), 1)
        self.assertEqual(cancel_tok.callback_count, 0)

    def test_single_flight_leader_normal_completion_and_single_waiter_cancel(self):
        port = FakePort()
        gate = threading.Event()
        page1_ready = threading.Event()
        edge1 = PathEdge("part", 10, "part", 101, ReferenceState.OWNER, link_id=1, link_class_id=1037)

        def _on_page(part_id, cursor):
            if part_id == 10:
                page1_ready.set()
                gate.wait(timeout=2.0)

        port.on_page_call = _on_page
        port.children_pages[(10, PageCursor(limit=200).cursor_key())] = ReadResult(
            value=(edge1,),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
            freshness=FreshnessState.FRESH,
            has_more=False,
        )
        resolver = PartContextResolver(port)

        solo_token = CancellationToken()
        port.children_pages[(11, PageCursor(limit=200).cursor_key())] = ReadResult(
            value=(PathEdge("part", 11, "part", 102, ReferenceState.OWNER, link_id=2, link_class_id=1037),),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
            freshness=FreshnessState.FRESH,
            has_more=False,
        )
        solo_ctx = resolver.resolve(11, sections=("children",), token=solo_token)
        self.assertEqual(solo_ctx.children.state, ReadState.LOADED)
        self.assertEqual(solo_token.callback_count, 0)
        self.assertEqual(resolver._inflight, {})

        tok_a = CancellationToken()
        tok_b = CancellationToken()
        results = {}

        def _run_a():
            results["a"] = resolver.resolve(10, sections=("children",), token=tok_a)

        def _run_b():
            results["b"] = resolver.resolve(10, sections=("children",), token=tok_b)

        ta = threading.Thread(target=_run_a)
        tb = threading.Thread(target=_run_b)
        ta.start()
        self.assertTrue(page1_ready.wait(timeout=2.0))
        tb.start()
        deadline = time.time() + 2.0
        while time.time() < deadline:
            with resolver._lock:
                ent = next(iter(resolver._inflight.values()), None)
                if ent is not None and ent.waiters == 2:
                    break
            time.sleep(0.01)
        tok_a.cancel()
        gate.set()
        ta.join(timeout=2.0)
        tb.join(timeout=2.0)
        self.assertEqual(results["a"].children.state, ReadState.CANCELLED)
        self.assertEqual(results["b"].children.state, ReadState.LOADED)
        self.assertEqual(tok_a.callback_count, 0)
        self.assertEqual(tok_b.callback_count, 0)

    def test_single_flight_zero_subscribers_cancels_after_start_and_rejoin_creates_fresh_entry(self):
        port = FakePort()
        c1 = PageCursor(limit=200)
        c2 = PageCursor(limit=200, after_serial=1, after_link_id=1, start=1)
        edge1 = PathEdge("part", 20, "part", 201, ReferenceState.OWNER, link_id=1, link_class_id=1037)
        edge2 = PathEdge("part", 20, "part", 202, ReferenceState.OWNER, link_id=2, link_class_id=1037)
        port.children_pages[(20, c1.cursor_key())] = ReadResult(
            value=(edge1,),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
            freshness=FreshnessState.FRESH,
            has_more=True,
            next_serial=1,
            next_link_id=1,
        )
        port.children_pages[(20, c2.cursor_key())] = ReadResult(
            value=(edge2,),
            state=ReadState.LOADED,
            source="sql",
            complete=True,
            freshness=FreshnessState.FRESH,
            has_more=False,
        )

        page1_entered = threading.Event()
        allow_page1_exit = threading.Event()
        page_calls: list[tuple[int, tuple]] = []

        def _on_page(part_id, cur):
            page_calls.append((part_id, cur.cursor_key()))
            if len(page_calls) == 1:
                page1_entered.set()
                allow_page1_exit.wait(timeout=2.0)

        port.on_page_call = _on_page
        resolver = PartContextResolver(port)
        tok1 = CancellationToken()
        res_holder = {}

        def _run_first():
            res_holder["first"] = resolver.resolve(20, sections=("children",), token=tok1)

        t1 = threading.Thread(target=_run_first)
        t1.start()
        self.assertTrue(page1_entered.wait(timeout=2.0))
        tok1.cancel()
        allow_page1_exit.set()
        t1.join(timeout=2.0)
        self.assertEqual(res_holder["first"].children.state, ReadState.CANCELLED)
        self.assertEqual(len(page_calls), 1)
        self.assertEqual(tok1.callback_count, 0)

        # New request must create a fresh entry rather than joining abandoned work.
        page_calls.clear()
        tok2 = CancellationToken()
        ctx2 = resolver.resolve(20, sections=("children",), token=tok2)
        self.assertEqual(ctx2.children.state, ReadState.LOADED)
        self.assertEqual(len(ctx2.children.value or ()), 2)
        self.assertEqual(len(page_calls), 2)
        self.assertEqual(tok2.callback_count, 0)

    def test_design_tree_cache_connect_sets_normal_sync_without_weakening_journal(self):
        import journal as journal_module

        with _support.temp_dir("dt_pragma_") as root:
            cache = design_tree.DesignTreeCache(
                os.path.join(root, "tree.db"),
                account_key="127.0.0.1|8900|u",
            )
            conn = cache._connect()
            try:
                sync_val = conn.execute("PRAGMA synchronous").fetchone()[0]
                temp_val = conn.execute("PRAGMA temp_store").fetchone()[0]
                busy_val = conn.execute("PRAGMA busy_timeout").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(sync_val, 1)
            self.assertEqual(temp_val, 2)
            self.assertEqual(busy_val, 15000)

            with journal_module.TaskJournal(os.path.join(root, "journal.db")) as j:
                j_sync = j._conn.execute("PRAGMA synchronous").fetchone()[0]
            self.assertNotEqual(j_sync, 1)


if __name__ == "__main__":
    unittest.main()

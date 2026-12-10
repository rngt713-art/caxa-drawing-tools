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
        return ReadResult(value=(), state=ReadState.EMPTY, source="sql", complete=True, session_generation=self._session_generation)

    def document_sizes_read(self, documents, *, token=None, priority=RequestPriority.BACKGROUND):
        self._rec("sizes", len(list(documents)))
        return self.sizes


class PartContextRefactorTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()

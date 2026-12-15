"""Persistent read-only DesignTreeStore SQLite cache for the CAXA design tree."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterable, Protocol

from part_context import (
    CommitResult,
    CommitStatus,
    FreshnessState,
    PathEdge,
    ReferenceState,
    canonical_account_key,
    folder_path_key,
    normalize_folder_path,
    parse_optional_bool,
    parse_reference_state,
)


ROOT_NODE_ID = "root"
ROOT_NODE_LABEL = "产品大类"
SCHEMA_VERSION = "3"
_SQL_CHUNK_SIZE = 500

SORT_MODES = (
    ("ascii_asc", "ASCII 升序"),
    ("alpha_asc", "字母表 A→Z"),
    ("ascii_desc", "ASCII 降序"),
    ("alpha_desc", "字母表 Z→A"),
    ("caxa_order", "CAXA 原序"),
)
_SORT_MODE_KEYS = {key for key, _label in SORT_MODES}
_KIND_ORDER = {
    "root": 0,
    "folder": 1,
    "product": 2,
    "part": 3,
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalize_folder_path(value: Any) -> str:
    return normalize_folder_path(value)


def _path_key(value: Any) -> str:
    return folder_path_key(value)


def folder_node_id(path: str) -> str:
    return "folder:" + _path_key(path)


def product_node_id(product_id: int, folder_path: str) -> str:
    return "product:%s:%s" % (_path_key(folder_path), int(product_id))


def part_edge_node_id(
    parent_node_id: str, link_class_id: int, link_id: int
) -> str:
    cls = int(link_class_id or 1037)
    return "part-edge:%s:%s:%s" % (parent_node_id, cls, int(link_id))


def product_root_node_id(
    product_node_id_value: str,
    part_id: int,
    *,
    link_id: int = 0,
    link_class_id: int = 0,
) -> str:
    lid = int(link_id or 0)
    if lid > 0:
        cls = int(link_class_id or 1012)
        return "product-root:%s:%s:%s" % (product_node_id_value, cls, lid)
    return "part:%s:%s" % (product_node_id_value, int(part_id))


def part_node_id(
    parent_node_id: str,
    part_id: int,
    *,
    link_id: int = 0,
    link_class_id: int = 0,
) -> str:
    lid = int(link_id or 0)
    if lid > 0:
        return part_edge_node_id(parent_node_id, link_class_id, lid)
    return "part:%s:%s" % (parent_node_id, int(part_id))


def sort_design_rows(rows: Iterable[dict], mode: str = "ascii_asc") -> list[dict]:
    """Sort sibling design-tree rows while keeping folder -> product -> part grouping."""
    items = [row for row in rows if isinstance(row, dict)]
    sort_mode = mode if mode in _SORT_MODE_KEYS else "ascii_asc"
    grouped: dict[int, list] = {}
    for row in items:
        kind = str((row or {}).get("kind") or "")
        kr = _KIND_ORDER.get(kind, 4)
        grouped.setdefault(kr, []).append(row)

    def _entry_key(row: dict):
        kind = str(row.get("kind") or "")
        ident = _text(row.get("identity"))
        name = _text(row.get("name"))
        nid = _text(row.get("node_id"))
        if sort_mode in ("ascii_asc", "ascii_desc"):
            if kind in ("folder", "product"):
                return (name, ident, nid)
            return (ident, name, nid)
        if sort_mode in ("alpha_asc", "alpha_desc"):
            if kind in ("folder", "product"):
                return (name.casefold(), name, ident.casefold(), nid)
            return (ident.casefold(), ident, name.casefold(), name, nid)
        if kind == "part":
            data = row.get("data") if isinstance(row.get("data"), dict) else {}
            raw_serial = data.get("serial_no", row.get("serial_no"))
            try:
                serial_no = int(raw_serial) if raw_serial is not None else 10**9
            except (TypeError, ValueError):
                serial_no = 10**9
            raw_link = data.get("link_id", row.get("link_id"))
            try:
                link_id = int(raw_link) if raw_link is not None else 10**9
            except (TypeError, ValueError):
                link_id = 10**9
            return (serial_no, link_id, ident.casefold(), ident, name.casefold(), nid)
        return (name.casefold(), name, ident.casefold(), nid)

    reverse_within_kind = sort_mode in ("ascii_desc", "alpha_desc")
    ordered: list = []
    for kr in sorted(grouped.keys()):
        bucket = sorted(
            grouped[kr],
            key=_entry_key,
            reverse=reverse_within_kind,
        )
        ordered.extend(bucket)
    return ordered


def default_design_tree_root() -> Path:
    base = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("USERPROFILE")
        or str(Path.home())
    )
    return Path(base) / "caxa_query_cache" / "design_tree"


def account_cache_path(settings: dict, root=None) -> Path:
    server_ip = _text(settings.get("server_ip"))
    fixture_key = ""
    if server_ip == "offline-fixture":
        raw_fixture = _text(
            settings.get("fixture_root")
            or os.environ.get("CAXA_FIXTURE_ROOT")
        )
        if raw_fixture:
            fixture_key = str(Path(raw_fixture).expanduser().resolve()).casefold()
    key = "|".join(
        (
            server_ip,
            str(settings.get("server_port") or ""),
            _text(settings.get("user")).casefold(),
            fixture_key,
        )
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    base = Path(root or default_design_tree_root())
    return base / ("%s.sqlite3" % digest)


class DesignTreeStore(Protocol):
    """Typed store contract behind DesignTreeLoader and DesignTreeLocator."""

    path: Path
    account_key: str

    def batch(self): ...
    def node(self, node_id: str) -> dict | None: ...
    def children(self, parent_id: str | None) -> list[dict]: ...
    def has_children(self, node_id: str) -> bool: ...
    def children_complete(self, node_id: str) -> bool: ...
    def count(self) -> int: ...
    def ancestor_path(self, node_id: str) -> list[dict]: ...
    def folder_path_exists(self, path: str) -> bool: ...
    def find_part_nodes(self, part_id: int) -> list[dict]: ...
    def find_product_nodes(self, product_id: int) -> list[dict]: ...
    def find_parts_by_identity(self, identity: str) -> list[dict]: ...
    def all_folders(self) -> list[dict]: ...
    def find_product_context_for_node(self, node_id: str) -> dict: ...
    def meta(self, key: str, default: str = "") -> str: ...
    def set_meta(self, key: str, value: str) -> None: ...
    def is_stale(self, ttl_seconds: int = 86400) -> bool: ...
    def replace_skeleton(
        self,
        folders: Iterable[dict],
        products: Iterable[dict] | None = None,
        *,
        error: str = "",
        preserve_products: bool | None = None,
        source: str = "",
        session_generation: int = 0,
        complete: bool = True,
    ) -> dict: ...
    def mark_folders_stale(
        self,
        *,
        error: str = "",
        source: str = "",
        session_generation: int = 0,
    ) -> None: ...
    def replace_folder_products(
        self,
        folder_node_id_value: str,
        products: Iterable[dict],
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult: ...
    def replace_product_roots(
        self,
        product_node_ids: Iterable[str],
        parts: Iterable[dict],
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult: ...
    def begin_children_generation(
        self,
        parent_node_id: str,
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        expected_parent_generation: int | None = None,
    ) -> tuple[int, CommitResult]: ...
    def stage_children_page(
        self,
        parent_node_id: str,
        generation: int,
        children: Iterable[dict],
        *,
        cursor_token: str = "",
        next_cursor_token: str = "",
        has_more: bool = False,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult: ...
    def finalize_children_generation(
        self,
        parent_node_id: str,
        generation: int,
        *,
        complete: bool = True,
        total_count: int | None = None,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult: ...
    def abort_children_generation(
        self,
        parent_node_id: str,
        generation: int,
        *,
        mark_stale: bool = True,
    ) -> None: ...
    def upsert_path_skeleton(
        self,
        *,
        folder_path: str,
        product: dict,
        chain_nodes: Iterable[dict],
        edges: Iterable[PathEdge],
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> str: ...
    def find_fresh_product_node(
        self, product_id: int, folder_path: str
    ) -> dict | None: ...
    def find_unique_owner_part_node(
        self, identity: str, *, fresh_only: bool = False
    ) -> dict | None: ...
    def has_fresh_owner_part_node(
        self, part_id: int, *, expected_identity: str = ""
    ) -> bool: ...
    def check_fresh_cached_target(
        self,
        *,
        intent: str,
        part_id: int = 0,
        code: str = "",
        product_id: int = 0,
        folder_path: str = "",
    ) -> tuple[bool, int, int, str]: ...
    def mark_stale_for_write(
        self,
        part_identities: Iterable[str] = (),
        folder_paths: Iterable[str] = (),
    ) -> list[str]: ...


class DesignTreeCache:
    """SQLite implementation of DesignTreeStore; derived read-only cache."""

    def __init__(self, path: str | os.PathLike, *, account_key: str = ""):
        self.path = Path(path)
        self.account_key = canonical_account_key(account_key)
        self._local = threading.local()
        self._next_gen_lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path),
            timeout=15,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=15000")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA temp_store=MEMORY")
        return connection

    @contextmanager
    def batch(self):
        """Reuse one SQLite connection cleanly across a batch of reads/writes."""
        existing = getattr(self._local, "connection", None)
        if existing is not None:
            yield existing
            return
        connection = self._connect()
        self._local.connection = connection
        try:
            yield connection
        finally:
            self._local.connection = None
            connection.close()

    @contextmanager
    def _connection(self):
        existing = getattr(self._local, "connection", None)
        if existing is not None:
            yield existing
            return
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _ensure_schema(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA busy_timeout=15000")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            existing_schema = ""
            try:
                has_meta = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
                ).fetchone()
                if has_meta is not None:
                    row = connection.execute(
                        "SELECT value FROM meta WHERE key='schema'"
                    ).fetchone()
                    existing_schema = str(row["value"]) if row else ""
            except sqlite3.Error:
                existing_schema = ""

            if existing_schema and existing_schema != SCHEMA_VERSION:
                # Derived cache: drop and rebuild cleanly on incompatible schema.
                connection.executescript(
                    """
                    DROP TABLE IF EXISTS children_staging;
                    DROP TABLE IF EXISTS staging_state;
                    DROP TABLE IF EXISTS nodes;
                    DELETE FROM meta;
                    """
                )

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS nodes (
                    node_id TEXT PRIMARY KEY,
                    parent_id TEXT,
                    kind TEXT NOT NULL,
                    object_id INTEGER NOT NULL DEFAULT 0,
                    identity TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    display_path TEXT NOT NULL DEFAULT '',
                    reference INTEGER NOT NULL DEFAULT 0,
                    reference_state TEXT NOT NULL DEFAULT 'owner',
                    link_id INTEGER NOT NULL DEFAULT 0,
                    link_class_id INTEGER NOT NULL DEFAULT 0,
                    serial_no INTEGER,
                    sort_key TEXT NOT NULL DEFAULT '',
                    data_json TEXT NOT NULL DEFAULT '{}',
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    loaded_at INTEGER NOT NULL DEFAULT 0,
                    last_validated_at INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT '',
                    freshness TEXT NOT NULL DEFAULT 'unknown',
                    node_write_seq INTEGER NOT NULL DEFAULT 1,
                    account_key TEXT NOT NULL DEFAULT '',
                    session_generation INTEGER NOT NULL DEFAULT 0,
                    children_state TEXT NOT NULL DEFAULT 'unknown',
                    children_total INTEGER NOT NULL DEFAULT 0,
                    children_updated_at INTEGER NOT NULL DEFAULT 0,
                    children_generation INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_nodes_parent
                    ON nodes(parent_id, kind, sort_key);
                CREATE INDEX IF NOT EXISTS idx_nodes_kind_object
                    ON nodes(kind, object_id);
                CREATE INDEX IF NOT EXISTS idx_nodes_kind_identity
                    ON nodes(kind, identity COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS children_staging (
                    parent_node_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    account_key TEXT NOT NULL DEFAULT '',
                    session_generation INTEGER NOT NULL DEFAULT 0,
                    rel_node_id TEXT NOT NULL,
                    object_id INTEGER NOT NULL,
                    identity TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    reference_state TEXT NOT NULL DEFAULT 'unknown',
                    link_id INTEGER NOT NULL DEFAULT 0,
                    link_class_id INTEGER NOT NULL DEFAULT 0,
                    serial_no INTEGER,
                    data_json TEXT NOT NULL DEFAULT '{}',
                    source TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (parent_node_id, generation, rel_node_id)
                );
                CREATE TABLE IF NOT EXISTS staging_state (
                    parent_node_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL,
                    account_key TEXT NOT NULL DEFAULT '',
                    session_generation INTEGER NOT NULL DEFAULT 0,
                    seen_cursors_json TEXT NOT NULL DEFAULT '[]',
                    row_count INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            connection.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)",
                (SCHEMA_VERSION,),
            )
            if self.account_key:
                connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('account_key', ?)",
                    (self.account_key,),
                )

    def _validate_scope(
        self,
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
    ) -> CommitResult | None:
        norm_acct = canonical_account_key(account_key)
        if norm_acct and self.account_key and norm_acct != self.account_key:
            return CommitResult(
                status=CommitStatus.ACCOUNT_MISMATCH,
                account_key=norm_acct,
                cache_path=str(self.path),
                reason="账号作用域不匹配：%s != %s" % (norm_acct, self.account_key),
            )
        if cache_path is not None:
            try:
                target = Path(cache_path).resolve()
                current = self.path.resolve()
                if target != current:
                    return CommitResult(
                        status=CommitStatus.ACCOUNT_MISMATCH,
                        account_key=norm_acct or self.account_key,
                        cache_path=str(cache_path),
                        reason="缓存路径不匹配",
                    )
            except OSError:
                return CommitResult(
                    status=CommitStatus.ACCOUNT_MISMATCH,
                    account_key=norm_acct or self.account_key,
                    cache_path=str(cache_path),
                    reason="无效缓存路径",
                )
        return None

    @staticmethod
    def _delete_by_ids_chunked(
        connection: sqlite3.Connection, ids: Iterable[str]
    ) -> None:
        id_list = [str(value) for value in ids if value]
        for start in range(0, len(id_list), _SQL_CHUNK_SIZE):
            chunk = id_list[start : start + _SQL_CHUNK_SIZE]
            placeholders = ",".join("?" for _ in chunk)
            connection.execute(
                "DELETE FROM nodes WHERE node_id IN (%s)" % placeholders,
                chunk,
            )

    @staticmethod
    def _delete_orphans_recursive(connection: sqlite3.Connection) -> None:
        while True:
            cursor = connection.execute(
                "DELETE FROM nodes WHERE parent_id IS NOT NULL "
                "AND parent_id NOT IN (SELECT node_id FROM nodes)"
            )
            if not cursor.rowcount:
                break

    @staticmethod
    def _delete_subtree(
        connection: sqlite3.Connection, root_ids: Iterable[str]
    ) -> None:
        roots = [str(value) for value in root_ids if value]
        for start in range(0, len(roots), _SQL_CHUNK_SIZE):
            chunk = roots[start : start + _SQL_CHUNK_SIZE]
            placeholders = ",".join("?" for _ in chunk)
            connection.execute(
                "WITH RECURSIVE subtree(id) AS ("
                "SELECT node_id FROM nodes WHERE node_id IN (%s) "
                "UNION ALL "
                "SELECT n.node_id FROM nodes n INNER JOIN subtree s ON n.parent_id = s.id"
                ") DELETE FROM nodes WHERE node_id IN (SELECT id FROM subtree)"
                % placeholders,
                chunk,
            )

    @staticmethod
    def _row_to_node(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        try:
            data = json.loads(row["data_json"] or "{}")
        except json.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        keys = row.keys()
        ref_state = (
            parse_reference_state(row["reference_state"])
            if "reference_state" in keys
            else parse_reference_state(row["reference"])
        )
        return {
            "node_id": row["node_id"],
            "parent_id": row["parent_id"],
            "kind": row["kind"],
            "object_id": int(row["object_id"] or 0),
            "identity": row["identity"],
            "name": row["name"],
            "display_path": str(row["display_path"] or "")
            if "display_path" in keys
            else "",
            "reference": parse_optional_bool(ref_state),
            "reference_state": ref_state.value,
            "link_id": int(row["link_id"] or 0) if "link_id" in keys else 0,
            "link_class_id": int(row["link_class_id"] or 0)
            if "link_class_id" in keys
            else 0,
            "serial_no": row["serial_no"] if "serial_no" in keys else None,
            "sort_key": row["sort_key"],
            "data": data,
            "updated_at": int(row["updated_at"] or 0),
            "loaded_at": int(row["loaded_at"] or 0)
            if "loaded_at" in keys
            else int(row["updated_at"] or 0),
            "last_validated_at": int(row["last_validated_at"] or 0)
            if "last_validated_at" in keys
            else int(row["updated_at"] or 0),
            "source": str(row["source"] or "") if "source" in keys else "",
            "freshness": str(row["freshness"] or "unknown")
            if "freshness" in keys
            else "unknown",
            "node_write_seq": int(row["node_write_seq"] or 1)
            if "node_write_seq" in keys
            else 1,
            "account_key": str(row["account_key"] or "")
            if "account_key" in keys
            else "",
            "session_generation": int(row["session_generation"] or 0)
            if "session_generation" in keys
            else 0,
            "children_state": (
                str(row["children_state"] or "unknown")
                if "children_state" in keys
                else "unknown"
            ),
            "children_total": (
                int(row["children_total"] or 0)
                if "children_total" in keys
                else 0
            ),
            "children_updated_at": (
                int(row["children_updated_at"] or 0)
                if "children_updated_at" in keys
                else 0
            ),
            "children_generation": (
                int(row["children_generation"] or 0)
                if "children_generation" in keys
                else 0
            ),
        }

    def _upsert_node(
        self,
        connection: sqlite3.Connection,
        *,
        node_id: str,
        parent_id: str | None,
        kind: str,
        object_id: int,
        identity: str,
        name: str,
        display_path: str = "",
        reference_state: ReferenceState = ReferenceState.OWNER,
        link_id: int = 0,
        link_class_id: int = 0,
        serial_no: int | None = None,
        sort_key: str = "",
        data: dict | None = None,
        now: int = 0,
        source: str = "",
        freshness: FreshnessState = FreshnessState.FRESH,
        session_generation: int = 0,
        children_state: str = "unknown",
        children_total: int = 0,
        children_updated_at: int = 0,
        children_generation: int | None = None,
        preserve_children_meta: bool = False,
        min_write_seq: int | None = None,
    ) -> bool:
        ts = now or int(time.time())
        existing = connection.execute(
            "SELECT node_write_seq, children_state, children_total, "
            "children_updated_at, children_generation "
            "FROM nodes WHERE node_id=?",
            (node_id,),
        ).fetchone()
        if existing is not None and min_write_seq is not None:
            if int(existing["node_write_seq"] or 0) > min_write_seq:
                return False
        next_seq = (int(existing["node_write_seq"] or 0) + 1) if existing else 1
        final_cstate = children_state
        final_ctotal = children_total
        final_cupdated = children_updated_at
        final_cgen = (
            int(children_generation)
            if children_generation is not None
            else (int(existing["children_generation"] or 0) if existing else 0)
        )
        if preserve_children_meta and existing is not None:
            final_cstate = str(existing["children_state"] or children_state)
            final_ctotal = int(existing["children_total"] or children_total)
            final_cupdated = int(
                existing["children_updated_at"] or children_updated_at
            )
            final_cgen = int(existing["children_generation"] or final_cgen)
        ref_int = 1 if reference_state == ReferenceState.BORROW else 0
        payload = json.dumps(data or {}, ensure_ascii=False)
        connection.execute(
            "INSERT OR REPLACE INTO nodes("
            "node_id,parent_id,kind,object_id,identity,name,display_path,"
            "reference,reference_state,link_id,link_class_id,serial_no,sort_key,"
            "data_json,updated_at,loaded_at,last_validated_at,source,freshness,"
            "node_write_seq,account_key,session_generation,"
            "children_state,children_total,children_updated_at,children_generation"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                node_id,
                parent_id,
                kind,
                int(object_id or 0),
                identity,
                name,
                display_path,
                ref_int,
                reference_state.value,
                int(link_id or 0),
                int(link_class_id or 0),
                serial_no,
                sort_key,
                payload,
                ts,
                ts,
                ts if freshness == FreshnessState.FRESH else 0,
                source,
                freshness.value,
                next_seq,
                self.account_key,
                int(session_generation or 0),
                final_cstate,
                int(final_ctotal or 0),
                int(final_cupdated or 0),
                final_cgen,
            ),
        )
        return True

    def node(self, node_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM nodes WHERE node_id=?", (node_id,)
            ).fetchone()
        return self._row_to_node(row)

    def children(self, parent_id: str | None) -> list[dict]:
        with self._connection() as connection:
            if parent_id is None:
                rows = connection.execute(
                    "SELECT * FROM nodes WHERE parent_id IS NULL "
                    "ORDER BY kind, sort_key, name"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM nodes WHERE parent_id=? "
                    "ORDER BY kind, sort_key, name",
                    (parent_id,),
                ).fetchall()
        return [
            value
            for value in (self._row_to_node(row) for row in rows)
            if value is not None
        ]

    def has_children(self, node_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM nodes WHERE parent_id=? LIMIT 1", (node_id,)
            ).fetchone()
        return row is not None

    def children_complete(self, node_id: str) -> bool:
        row = self.node(node_id)
        return row is not None and row.get("children_state") == "complete"

    def count(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT COUNT(*) FROM nodes").fetchone()
        return int(row[0] if row else 0)

    def ancestor_path(self, node_id: str) -> list[dict]:
        rows = []
        current_id = str(node_id or "")
        seen = set()
        with self._connection() as connection:
            while current_id and current_id not in seen:
                seen.add(current_id)
                row = connection.execute(
                    "SELECT * FROM nodes WHERE node_id=?", (current_id,)
                ).fetchone()
                value = self._row_to_node(row)
                if value is None:
                    break
                rows.append(value)
                current_id = str(value.get("parent_id") or "")
        rows.reverse()
        return rows

    def folder_path_exists(self, path: str) -> bool:
        """Return true only for a cached ProductFolder rooted at the tree root."""
        key = _normalize_folder_path(path)
        if not key:
            return False
        node_id = folder_node_id(key)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT kind FROM nodes WHERE node_id=?", (node_id,)
            ).fetchone()
        if row is None or row["kind"] != "folder":
            return False
        ancestors = self.ancestor_path(node_id)
        return bool(
            ancestors
            and ancestors[0].get("node_id") == ROOT_NODE_ID
            and ancestors[-1].get("node_id") == node_id
        )

    def find_part_nodes(self, part_id: int) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM nodes WHERE kind='part' AND object_id=? "
                "ORDER BY node_id",
                (int(part_id),),
            ).fetchall()
        return [
            value
            for value in (self._row_to_node(row) for row in rows)
            if value is not None
        ]

    def find_product_nodes(self, product_id: int) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM nodes WHERE kind='product' AND object_id=? "
                "ORDER BY node_id",
                (int(product_id),),
            ).fetchall()
        return [
            value
            for value in (self._row_to_node(row) for row in rows)
            if value is not None
        ]

    def meta(self, key: str, default: str = "") -> str:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key=?", (key,)
            ).fetchone()
        return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                (key, str(value)),
            )

    def last_sync(self) -> int:
        try:
            return int(self.meta("last_sync", "0") or 0)
        except ValueError:
            return 0

    def is_stale(self, ttl_seconds: int = 24 * 60 * 60) -> bool:
        last_sync = self.last_sync()
        return last_sync <= 0 or time.time() - last_sync > ttl_seconds

    def clear(self) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("DELETE FROM children_staging")
                connection.execute("DELETE FROM staging_state")
                connection.execute("DELETE FROM nodes")
                connection.execute(
                    "DELETE FROM meta "
                    "WHERE key IN ('last_sync', 'last_error') "
                    "OR key LIKE 'folder_products_loaded:%'"
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def mark_folders_stale(
        self,
        *,
        error: str = "",
        source: str = "",
        session_generation: int = 0,
    ) -> None:
        now = int(time.time())
        err_text = _text(error)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                root = connection.execute(
                    "SELECT children_total, children_state, children_updated_at "
                    "FROM nodes WHERE node_id=?",
                    (ROOT_NODE_ID,),
                ).fetchone()
                if root is None:
                    self._upsert_node(
                        connection,
                        node_id=ROOT_NODE_ID,
                        parent_id=None,
                        kind="root",
                        object_id=0,
                        identity="",
                        name=ROOT_NODE_LABEL,
                        display_path="",
                        sort_key="",
                        data={"kind": "root"},
                        now=now,
                        source=source,
                        freshness=FreshnessState.STALE,
                        session_generation=session_generation,
                        children_state="unknown",
                        children_total=0,
                        children_updated_at=0,
                        preserve_children_meta=False,
                    )
                else:
                    connection.execute(
                        "UPDATE nodes SET freshness='stale', updated_at=?, "
                        "source=CASE WHEN ?!='' THEN ? ELSE source END, "
                        "session_generation=CASE WHEN ?>0 THEN ? ELSE session_generation END "
                        "WHERE node_id=?",
                        (
                            now,
                            source,
                            source,
                            int(session_generation or 0),
                            int(session_generation or 0),
                            ROOT_NODE_ID,
                        ),
                    )
                if err_text:
                    connection.execute(
                        "INSERT OR REPLACE INTO meta(key, value) "
                        "VALUES('last_error', ?)",
                        (err_text,),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def replace_skeleton(
        self,
        folders: Iterable[dict],
        products: Iterable[dict] | None = None,
        *,
        error: str = "",
        preserve_products: bool | None = None,
        source: str = "",
        session_generation: int = 0,
        complete: bool = True,
    ) -> dict:
        if not complete:
            self.mark_folders_stale(
                error=error or "目录索引读取不完整",
                source=source,
                session_generation=session_generation,
            )
            return {
                "folders": len(self.all_folders()),
                "products": 0,
                "last_sync": int(time.time()),
                "stale": True,
            }
        now = int(time.time())
        folder_rows = [dict(value) for value in folders if isinstance(value, dict)]
        product_rows = (
            [dict(value) for value in products if isinstance(value, dict)]
            if products is not None
            else []
        )
        keep_existing_products = (
            preserve_products
            if preserve_products is not None
            else (products is None or len(product_rows) == 0)
        )
        known_paths = {
            _path_key(value.get("path") or value.get("name"))
            for value in folder_rows
            if _path_key(value.get("path") or value.get("name"))
        }

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._upsert_node(
                    connection,
                    node_id=ROOT_NODE_ID,
                    parent_id=None,
                    kind="root",
                    object_id=0,
                    identity="",
                    name=ROOT_NODE_LABEL,
                    display_path="",
                    sort_key="",
                    data={"kind": "root"},
                    now=now,
                    source=source,
                    freshness=FreshnessState.FRESH
                    if folder_rows and not error
                    else FreshnessState.STALE,
                    session_generation=session_generation,
                    children_state="complete" if folder_rows else "unknown",
                    children_total=len(folder_rows),
                    children_updated_at=now,
                    preserve_children_meta=not folder_rows,
                )
                active_folder_ids = set()
                for value in folder_rows:
                    path = _normalize_folder_path(
                        value.get("path") or value.get("name")
                    )
                    key = _path_key(path)
                    if not key:
                        continue
                    parent_path = path.rsplit("/", 1)[0] if "/" in path else ""
                    parent_id = (
                        folder_node_id(parent_path)
                        if _path_key(parent_path) in known_paths
                        else ROOT_NODE_ID
                    )
                    node_id = folder_node_id(path)
                    active_folder_ids.add(node_id)
                    data = dict(value)
                    data.update({"kind": "folder", "path": path})
                    self._upsert_node(
                        connection,
                        node_id=node_id,
                        parent_id=parent_id,
                        kind="folder",
                        object_id=int(value.get("object_id") or 0),
                        identity=path,
                        name=_text(value.get("name") or path.rsplit("/", 1)[-1]),
                        display_path=path,
                        sort_key=key,
                        data=data,
                        now=now,
                        source=source,
                        freshness=FreshnessState.FRESH,
                        session_generation=session_generation,
                        preserve_children_meta=True,
                    )

                active_product_ids = set()
                for value in product_rows:
                    product_id = int(value.get("object_id") or 0)
                    if product_id <= 0:
                        continue
                    raw_paths = []
                    for raw_path in list(value.get("folder_paths") or []) + [
                        value.get("folder_path")
                    ]:
                        norm = _normalize_folder_path(raw_path)
                        key = _path_key(norm)
                        if (
                            key
                            and key in known_paths
                            and key not in {p[0] for p in raw_paths}
                        ):
                            raw_paths.append((key, norm))
                    if not raw_paths:
                        raw_paths = [("", "")]
                    for path_key, display_path in raw_paths:
                        node_id = product_node_id(product_id, path_key)
                        active_product_ids.add(node_id)
                        data = dict(value)
                        data.update(
                            {
                                "kind": "product",
                                "product_id": product_id,
                                "product_identity": _text(value.get("identity")),
                                "product_name": _text(value.get("name")),
                                "folder_paths": [display_path]
                                if display_path
                                else [],
                            }
                        )
                        self._upsert_node(
                            connection,
                            node_id=node_id,
                            parent_id=folder_node_id(path_key)
                            if path_key
                            else ROOT_NODE_ID,
                            kind="product",
                            object_id=product_id,
                            identity=_text(value.get("identity")),
                            name=_text(value.get("name")),
                            display_path=display_path,
                            sort_key=_text(value.get("identity")).casefold()
                            + "|"
                            + _text(value.get("name")).casefold(),
                            data=data,
                            now=now,
                            source=source,
                            freshness=FreshnessState.FRESH,
                            session_generation=session_generation,
                            preserve_children_meta=True,
                        )

                folder_rows_db = connection.execute(
                    "SELECT node_id FROM nodes WHERE kind='folder'"
                ).fetchall()
                stale_folders = [
                    row["node_id"]
                    for row in folder_rows_db
                    if row["node_id"] not in active_folder_ids
                ]
                delete_ids = list(stale_folders)
                if not keep_existing_products:
                    product_rows_db = connection.execute(
                        "SELECT node_id FROM nodes WHERE kind='product'"
                    ).fetchall()
                    stale_products = [
                        row["node_id"]
                        for row in product_rows_db
                        if row["node_id"] not in active_product_ids
                    ]
                    delete_ids.extend(stale_products)

                if delete_ids:
                    self._delete_by_ids_chunked(connection, delete_ids)
                self._delete_orphans_recursive(connection)
                connection.execute(
                    "UPDATE nodes SET children_total="
                    "(SELECT COUNT(*) FROM nodes c WHERE c.parent_id=nodes.node_id) "
                    "WHERE kind='folder' AND children_state='complete'"
                )

                if not keep_existing_products:
                    connection.execute(
                        "DELETE FROM meta "
                        "WHERE key LIKE 'folder_products_loaded:%'"
                    )
                else:
                    for folder_id in stale_folders:
                        connection.execute(
                            "DELETE FROM meta WHERE key=?",
                            ("folder_products_loaded:" + folder_id,),
                        )

                connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('last_sync', ?)",
                    (str(now),),
                )
                if error:
                    connection.execute(
                        "INSERT OR REPLACE INTO meta(key, value) "
                        "VALUES('last_error', ?)",
                        (error,),
                    )
                else:
                    connection.execute(
                        "DELETE FROM meta WHERE key='last_error'"
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "folders": len(folder_rows),
            "products": len(product_rows),
            "last_sync": now,
        }

    def replace_folder_products(
        self,
        folder_node_id_value: str,
        products: Iterable[dict],
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult:
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return rejected
        now = int(time.time())
        product_rows = [
            dict(value) for value in products if isinstance(value, dict)
        ]
        inserted_count = 0
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                parent_row = connection.execute(
                    "SELECT display_path FROM nodes WHERE node_id=?",
                    (folder_node_id_value,),
                ).fetchone()
                folder_display = (
                    _text(parent_row["display_path"]) if parent_row else ""
                )
                folder_path_key_val = (
                    ""
                    if folder_node_id_value == ROOT_NODE_ID
                    else folder_node_id_value.removeprefix("folder:")
                )
                desired_products: list[tuple[str, int, dict]] = []
                for value in product_rows:
                    product_id = int(value.get("object_id") or 0)
                    if product_id <= 0:
                        continue
                    node_id = product_node_id(
                        product_id,
                        folder_path_key_val,
                    )
                    desired_products.append((node_id, product_id, value))
                desired_node_ids = {node_id for node_id, _pid, _value in desired_products}
                existing_node_ids = {
                    str(row["node_id"])
                    for row in connection.execute(
                        "SELECT node_id FROM nodes "
                        "WHERE parent_id=? AND kind='product'",
                        (folder_node_id_value,),
                    ).fetchall()
                }
                stale_node_ids = existing_node_ids - desired_node_ids
                if stale_node_ids:
                    self._delete_subtree(connection, stale_node_ids)
                    self._delete_orphans_recursive(connection)
                for node_id, product_id, value in desired_products:
                    data = dict(value)
                    paths_list = list(value.get("folder_paths") or [])
                    if folder_display and not paths_list:
                        paths_list = [folder_display]
                    data.update(
                        {
                            "kind": "product",
                            "product_id": product_id,
                            "product_identity": _text(value.get("identity")),
                            "product_name": _text(value.get("name")),
                            "folder_paths": paths_list,
                        }
                    )
                    self._upsert_node(
                        connection,
                        node_id=node_id,
                        parent_id=folder_node_id_value,
                        kind="product",
                        object_id=product_id,
                        identity=_text(value.get("identity")),
                        name=_text(value.get("name")),
                        display_path=folder_display,
                        sort_key=_text(value.get("identity")).casefold()
                        + "|"
                        + _text(value.get("name")).casefold(),
                        data=data,
                        now=now,
                        source=source,
                        freshness=FreshnessState.FRESH,
                        session_generation=session_generation,
                        preserve_children_meta=True,
                    )
                    inserted_count += 1
                subfolders_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM nodes WHERE parent_id=? AND kind='folder'",
                        (folder_node_id_value,),
                    ).fetchone()[0]
                )
                connection.execute(
                    "UPDATE nodes SET children_state='complete', children_total=?, "
                    "children_updated_at=?, freshness='fresh' WHERE node_id=?",
                    (inserted_count + subfolders_count, now, folder_node_id_value),
                )
                connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                    (
                        "folder_products_loaded:" + folder_node_id_value,
                        str(now),
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return CommitResult(
            status=CommitStatus.COMMITTED,
            account_key=self.account_key,
            cache_path=str(self.path),
            written_nodes=inserted_count,
        )

    def replace_product_roots(
        self,
        product_node_ids: Iterable[str],
        parts: Iterable[dict],
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult:
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return rejected
        now = int(time.time())
        product_nodes = [str(value) for value in product_node_ids]
        part_rows = [dict(value) for value in parts if isinstance(value, dict)]
        written = 0
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for product_node in product_nodes:
                    desired_roots: list[tuple[str, dict]] = []
                    for value in part_rows:
                        part_id = int(
                            value.get("object_id")
                            or value.get("part_id")
                            or 0
                        )
                        if part_id <= 0:
                            continue
                        link_id = int(value.get("link_id") or 0)
                        link_class_id = int(value.get("link_class_id") or 1012)
                        ref_state = parse_reference_state(
                            value.get("reference")
                            if "reference" in value
                            else False
                        )
                        node_id = product_root_node_id(
                            product_node,
                            part_id,
                            link_id=link_id,
                            link_class_id=link_class_id,
                        )
                        desired_roots.append((node_id, value))
                    desired_node_ids = {
                        node_id for node_id, _value in desired_roots
                    }
                    existing_node_ids = {
                        str(row["node_id"])
                        for row in connection.execute(
                            "SELECT node_id FROM nodes WHERE parent_id=?",
                            (product_node,),
                        ).fetchall()
                    }
                    stale_node_ids = existing_node_ids - desired_node_ids
                    if stale_node_ids:
                        self._delete_subtree(connection, stale_node_ids)
                        self._delete_orphans_recursive(connection)
                    inserted_count = 0
                    for node_id, value in desired_roots:
                        part_id = int(
                            value.get("object_id")
                            or value.get("part_id")
                            or 0
                        )
                        link_id = int(value.get("link_id") or 0)
                        link_class_id = int(value.get("link_class_id") or 1012)
                        ref_state = parse_reference_state(
                            value.get("reference")
                            if "reference" in value
                            else False
                        )
                        data = dict(value)
                        data.update(
                            {
                                "kind": "part",
                                "object_id": part_id,
                                "identity": _text(value.get("identity")),
                                "name": _text(value.get("name")),
                                "link_id": link_id,
                                "link_class_id": link_class_id if link_id else 0,
                                "reference_state": ref_state.value,
                            }
                        )
                        self._upsert_node(
                            connection,
                            node_id=node_id,
                            parent_id=product_node,
                            kind="part",
                            object_id=part_id,
                            identity=_text(value.get("identity")),
                            name=_text(value.get("name")),
                            reference_state=ref_state,
                            link_id=link_id,
                            link_class_id=link_class_id if link_id else 0,
                            sort_key=_text(value.get("identity")).casefold()
                            + "|"
                            + _text(value.get("name")).casefold(),
                            data=data,
                            now=now,
                            source=source,
                            freshness=FreshnessState.FRESH,
                            session_generation=session_generation,
                            preserve_children_meta=True,
                        )
                        inserted_count += 1
                        written += 1
                    connection.execute(
                        "UPDATE nodes SET children_state='complete', "
                        "children_total=?, children_updated_at=?, freshness='fresh' "
                        "WHERE node_id=?",
                        (inserted_count, now, product_node),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return CommitResult(
            status=CommitStatus.COMMITTED,
            account_key=self.account_key,
            cache_path=str(self.path),
            written_nodes=written,
        )

    def _next_generation_locked(
        self, connection: sqlite3.Connection, parent_node_id: str
    ) -> int:
        row_node = connection.execute(
            "SELECT children_generation FROM nodes WHERE node_id=?",
            (parent_node_id,),
        ).fetchone()
        row_stage = connection.execute(
            "SELECT generation FROM staging_state WHERE parent_node_id=?",
            (parent_node_id,),
        ).fetchone()
        cur_node_gen = int(row_node["children_generation"] or 0) if row_node else 0
        cur_stage_gen = int(row_stage["generation"] or 0) if row_stage else 0
        return max(cur_node_gen, cur_stage_gen) + 1

    def begin_children_generation(
        self,
        parent_node_id: str,
        *,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        expected_parent_generation: int | None = None,
    ) -> tuple[int, CommitResult]:
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return (0, rejected)
        now = int(time.time())
        with self._next_gen_lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    parent = connection.execute(
                        "SELECT children_generation FROM nodes WHERE node_id=?",
                        (parent_node_id,),
                    ).fetchone()
                    if parent is None:
                        connection.rollback()
                        return (
                            0,
                            CommitResult(
                                status=CommitStatus.INCOMPLETE,
                                reason="父节点不存在：%s" % parent_node_id,
                            ),
                        )
                    if (
                        expected_parent_generation is not None
                        and int(parent["children_generation"] or 0)
                        != expected_parent_generation
                    ):
                        connection.rollback()
                        return (
                            0,
                            CommitResult(
                                status=CommitStatus.REJECTED_STALE,
                                reason="父节点 children_generation 已变化",
                            ),
                        )
                    new_gen = self._next_generation_locked(
                        connection, parent_node_id
                    )
                    connection.execute(
                        "DELETE FROM children_staging WHERE parent_node_id=?",
                        (parent_node_id,),
                    )
                    connection.execute(
                        "INSERT OR REPLACE INTO staging_state("
                        "parent_node_id, generation, account_key, session_generation, "
                        "seen_cursors_json, row_count, updated_at"
                        ") VALUES(?,?,?,?,?,?,?)",
                        (
                            parent_node_id,
                            new_gen,
                            canonical_account_key(account_key)
                            or self.account_key,
                            int(session_generation or 0),
                            "[]",
                            0,
                            now,
                        ),
                    )
                    connection.commit()
                    return (
                        new_gen,
                        CommitResult(
                            status=CommitStatus.COMMITTED,
                            account_key=self.account_key,
                            cache_path=str(self.path),
                            generation=new_gen,
                        ),
                    )
                except Exception:
                    connection.rollback()
                    raise

    def stage_children_page(
        self,
        parent_node_id: str,
        generation: int,
        children: Iterable[dict],
        *,
        cursor_token: str = "",
        next_cursor_token: str = "",
        has_more: bool = False,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult:
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return rejected
        if has_more and next_cursor_token and next_cursor_token == cursor_token:
            return CommitResult(
                status=CommitStatus.INCOMPLETE,
                generation=generation,
                reason="分页游标未前进",
            )
        rows = [dict(v) for v in children if isinstance(v, dict)]
        now = int(time.time())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                st = connection.execute(
                    "SELECT generation, account_key, session_generation, seen_cursors_json "
                    "FROM staging_state WHERE parent_node_id=?",
                    (parent_node_id,),
                ).fetchone()
                if st is None or int(st["generation"]) != int(generation):
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.REJECTED_STALE,
                        generation=generation,
                        reason="staging generation 已过期或被新刷新替代",
                    )
                expected_acct = str(st["account_key"] or "")
                given_acct = (
                    canonical_account_key(account_key) or self.account_key
                )
                if expected_acct and given_acct and expected_acct != given_acct:
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.ACCOUNT_MISMATCH,
                        generation=generation,
                        reason="staging account_key 不匹配",
                    )
                if (
                    int(session_generation or 0) > 0
                    and int(st["session_generation"] or 0) > 0
                    and int(session_generation) != int(st["session_generation"])
                ):
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.REJECTED_STALE,
                        generation=generation,
                        reason="session_generation 已变化",
                    )

                seen_cursors = json.loads(st["seen_cursors_json"] or "[]")
                if cursor_token and cursor_token not in seen_cursors:
                    seen_cursors.append(cursor_token)

                written = 0
                for value in rows:
                    child_id = int(
                        value.get("child_id")
                        or value.get("sub_id")
                        or value.get("object_id")
                        or 0
                    )
                    if child_id <= 0:
                        continue
                    link_id = int(value.get("link_id") or 0)
                    link_class_id = int(value.get("link_class_id") or 1037)
                    rel_node_id = part_node_id(
                        parent_node_id,
                        child_id,
                        link_id=link_id,
                        link_class_id=link_class_id,
                    )
                    ref_state = parse_reference_state(
                        value.get("reference_state")
                        if value.get("reference_state") is not None
                        else value.get("reference")
                    )
                    identity = _text(
                        value.get("child_identity") or value.get("identity")
                    )
                    name = _text(value.get("child_name") or value.get("name"))
                    raw_serial = value.get("serial_no", value.get("serial"))
                    try:
                        serial_no = (
                            int(raw_serial) if raw_serial is not None else None
                        )
                    except (TypeError, ValueError):
                        serial_no = None
                    payload = dict(value)
                    payload.update(
                        {
                            "kind": "part",
                            "object_id": child_id,
                            "identity": identity,
                            "name": name,
                            "link_id": link_id,
                            "link_class_id": link_class_id if link_id else 0,
                            "reference_state": ref_state.value,
                            "reference": parse_optional_bool(ref_state)
                            if ref_state != ReferenceState.UNKNOWN
                            else None,
                        }
                    )
                    connection.execute(
                        "INSERT OR REPLACE INTO children_staging("
                        "parent_node_id, generation, account_key, session_generation, "
                        "rel_node_id, object_id, identity, name, reference_state, "
                        "link_id, link_class_id, serial_no, data_json, source, updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            parent_node_id,
                            int(generation),
                            expected_acct,
                            int(st["session_generation"] or 0),
                            rel_node_id,
                            child_id,
                            identity,
                            name,
                            ref_state.value,
                            link_id,
                            link_class_id if link_id else 0,
                            serial_no,
                            json.dumps(payload, ensure_ascii=False),
                            source,
                            now,
                        ),
                    )
                    written += 1

                total_staged = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM children_staging "
                        "WHERE parent_node_id=? AND generation=?",
                        (parent_node_id, int(generation)),
                    ).fetchone()[0]
                )
                connection.execute(
                    "UPDATE staging_state SET seen_cursors_json=?, row_count=?, updated_at=? "
                    "WHERE parent_node_id=? AND generation=?",
                    (
                        json.dumps(seen_cursors),
                        total_staged,
                        now,
                        parent_node_id,
                        int(generation),
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return CommitResult(
            status=CommitStatus.COMMITTED,
            account_key=self.account_key,
            cache_path=str(self.path),
            generation=generation,
            written_nodes=written,
        )

    def finalize_children_generation(
        self,
        parent_node_id: str,
        generation: int,
        *,
        complete: bool = True,
        total_count: int | None = None,
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> CommitResult:
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return rejected
        if not complete:
            self.abort_children_generation(
                parent_node_id, generation, mark_stale=True
            )
            return CommitResult(
                status=CommitStatus.INCOMPLETE,
                generation=generation,
                reason="非完整读取禁止切换 active snapshot",
            )
        now = int(time.time())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                st = connection.execute(
                    "SELECT generation, account_key, session_generation "
                    "FROM staging_state WHERE parent_node_id=?",
                    (parent_node_id,),
                ).fetchone()
                if st is None or int(st["generation"]) != int(generation):
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.REJECTED_STALE,
                        generation=generation,
                        reason="staging generation 不存在或已被 supersede",
                    )
                if (
                    int(session_generation or 0) > 0
                    and int(st["session_generation"] or 0) > 0
                    and int(session_generation) != int(st["session_generation"])
                ):
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.REJECTED_STALE,
                        generation=generation,
                        reason="session_generation 已变化",
                    )
                parent_row = connection.execute(
                    "SELECT children_generation FROM nodes WHERE node_id=?",
                    (parent_node_id,),
                ).fetchone()
                if parent_row is None or int(parent_row["children_generation"] or 0) >= int(generation):
                    connection.rollback()
                    return CommitResult(
                        status=CommitStatus.REJECTED_STALE,
                        generation=generation,
                        reason="已有更新的 active children_generation",
                    )

                staged = connection.execute(
                    "SELECT * FROM children_staging "
                    "WHERE parent_node_id=? AND generation=?",
                    (parent_node_id, int(generation)),
                ).fetchall()
                staged_ids = {str(r["rel_node_id"]) for r in staged}

                existing_children = connection.execute(
                    "SELECT node_id FROM nodes WHERE parent_id=?",
                    (parent_node_id,),
                ).fetchall()
                removed_ids = [
                    str(r["node_id"])
                    for r in existing_children
                    if str(r["node_id"]) not in staged_ids
                ]
                if removed_ids:
                    self._delete_subtree(connection, removed_ids)

                for r in staged:
                    data = json.loads(r["data_json"] or "{}")
                    has_children_hint = data.get("has_children")
                    c_state = "complete" if has_children_hint is False else "unknown"
                    c_updated = now if has_children_hint is False else 0
                    self._upsert_node(
                        connection,
                        node_id=str(r["rel_node_id"]),
                        parent_id=parent_node_id,
                        kind="part",
                        object_id=int(r["object_id"]),
                        identity=str(r["identity"]),
                        name=str(r["name"]),
                        reference_state=parse_reference_state(
                            r["reference_state"]
                        ),
                        link_id=int(r["link_id"] or 0),
                        link_class_id=int(r["link_class_id"] or 0),
                        serial_no=r["serial_no"],
                        sort_key=str(r["identity"]).casefold()
                        + "|"
                        + str(r["name"]).casefold(),
                        data=data,
                        now=now,
                        source=source or str(r["source"] or ""),
                        freshness=FreshnessState.FRESH,
                        session_generation=int(st["session_generation"] or 0),
                        children_state=c_state,
                        children_total=0,
                        children_updated_at=c_updated,
                        preserve_children_meta=(has_children_hint is not False),
                    )

                total = len(staged) if total_count is None else int(total_count)
                connection.execute(
                    "UPDATE nodes SET children_state='complete', children_total=?, "
                    "children_updated_at=?, children_generation=?, freshness='fresh' "
                    "WHERE node_id=?",
                    (total, now, int(generation), parent_node_id),
                )
                connection.execute(
                    "DELETE FROM children_staging WHERE parent_node_id=?",
                    (parent_node_id,),
                )
                connection.execute(
                    "DELETE FROM staging_state WHERE parent_node_id=?",
                    (parent_node_id,),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return CommitResult(
            status=CommitStatus.COMMITTED,
            account_key=self.account_key,
            cache_path=str(self.path),
            generation=generation,
            written_nodes=len(staged),
        )

    def abort_children_generation(
        self,
        parent_node_id: str,
        generation: int,
        *,
        mark_stale: bool = True,
    ) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                aborted_active_generation = False
                st = connection.execute(
                    "SELECT generation FROM staging_state WHERE parent_node_id=?",
                    (parent_node_id,),
                ).fetchone()
                if st is not None and int(st["generation"]) == int(generation):
                    connection.execute(
                        "DELETE FROM children_staging "
                        "WHERE parent_node_id=? AND generation=?",
                        (parent_node_id, int(generation)),
                    )
                    connection.execute(
                        "DELETE FROM staging_state WHERE parent_node_id=?",
                        (parent_node_id,),
                    )
                    aborted_active_generation = True
                if mark_stale and aborted_active_generation:
                    connection.execute(
                        "UPDATE nodes SET freshness='stale' WHERE node_id=?",
                        (parent_node_id,),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def upsert_path_skeleton(
        self,
        *,
        folder_path: str,
        product: dict,
        chain_nodes: Iterable[dict],
        edges: Iterable[PathEdge],
        account_key: str = "",
        cache_path: str | os.PathLike | None = None,
        session_generation: int = 0,
        source: str = "",
    ) -> str:
        """Persist only the nodes needed along a validated DesignPath.

        Ancestors keep ``children_state='unknown'`` or ``'partial'`` unless already
        complete so expanding them later still lazy-loads full sibling sets.
        """
        rejected = self._validate_scope(
            account_key=account_key, cache_path=cache_path
        )
        if rejected is not None:
            return ""
        now = int(time.time())
        norm_folder = _normalize_folder_path(folder_path)
        chain_list = [dict(n) for n in chain_nodes if isinstance(n, dict)]
        chain_by_id = {
            int(node.get("object_id") or 0): (
                _text(node.get("identity")),
                _text(node.get("name")),
            )
            for node in chain_list
            if int(node.get("object_id") or 0) > 0
        }
        edge_list = list(edges)

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if (
                    connection.execute(
                        "SELECT 1 FROM nodes WHERE node_id=?", (ROOT_NODE_ID,)
                    ).fetchone()
                    is None
                ):
                    self._upsert_node(
                        connection,
                        node_id=ROOT_NODE_ID,
                        parent_id=None,
                        kind="root",
                        object_id=0,
                        identity="",
                        name=ROOT_NODE_LABEL,
                        data={"kind": "root"},
                        now=now,
                        source=source,
                        freshness=FreshnessState.STALE,
                        session_generation=session_generation,
                        children_state="partial",
                    )

                parent_nid = ROOT_NODE_ID
                if norm_folder:
                    parts: list[str] = []
                    for seg in norm_folder.split("/"):
                        parts.append(seg)
                        cur_path = "/".join(parts)
                        fid = folder_node_id(cur_path)
                        self._upsert_node(
                            connection,
                            node_id=fid,
                            parent_id=parent_nid,
                            kind="folder",
                            object_id=0,
                            identity=cur_path,
                            name=seg,
                            display_path=cur_path,
                            sort_key=_path_key(cur_path),
                            data={
                                "kind": "folder",
                                "path": cur_path,
                                "name": seg,
                            },
                            now=now,
                            source=source,
                            freshness=FreshnessState.FRESH,
                            session_generation=session_generation,
                            children_state="partial",
                            preserve_children_meta=True,
                        )
                        parent_nid = fid

                product_id = int(
                    product.get("product_id") or product.get("object_id") or 0
                )
                target_nid = parent_nid
                if product_id > 0:
                    prod_ident = _text(
                        product.get("product_identity")
                        or product.get("identity")
                    )
                    prod_name = _text(
                        product.get("product_name") or product.get("name")
                    )
                    prod_nid = product_node_id(product_id, norm_folder)
                    self._upsert_node(
                        connection,
                        node_id=prod_nid,
                        parent_id=parent_nid,
                        kind="product",
                        object_id=product_id,
                        identity=prod_ident,
                        name=prod_name,
                        display_path=norm_folder,
                        sort_key=prod_ident.casefold()
                        + "|"
                        + prod_name.casefold(),
                        data={
                            "kind": "product",
                            "product_id": product_id,
                            "product_identity": prod_ident,
                            "product_name": prod_name,
                            "folder_paths": [norm_folder]
                            if norm_folder
                            else [],
                        },
                        now=now,
                        source=source,
                        freshness=FreshnessState.FRESH,
                        session_generation=session_generation,
                        children_state="partial",
                        preserve_children_meta=True,
                    )
                    target_nid = prod_nid

                if chain_list:
                    root_info = chain_list[0]
                    root_part_id = int(root_info.get("object_id") or 0)
                    root_edge = next(
                        (
                            e
                            for e in edge_list
                            if e.parent_kind == "product"
                            and e.child_id == root_part_id
                        ),
                        None,
                    )
                    root_nid = product_root_node_id(
                        target_nid,
                        root_part_id,
                        link_id=root_edge.link_id if root_edge else int(root_info.get("link_id") or 0),
                        link_class_id=root_edge.link_class_id if root_edge else int(root_info.get("link_class_id") or 1012),
                    )
                    root_ident = _text(root_info.get("identity"))
                    root_name = _text(root_info.get("name"))
                    self._upsert_node(
                        connection,
                        node_id=root_nid,
                        parent_id=target_nid,
                        kind="part",
                        object_id=root_part_id,
                        identity=root_ident,
                        name=root_name,
                        reference_state=root_edge.reference_state
                        if root_edge
                        else ReferenceState.OWNER,
                        link_id=root_edge.link_id if root_edge else int(root_info.get("link_id") or 0),
                        link_class_id=root_edge.link_class_id if root_edge else int(root_info.get("link_class_id") or 0),
                        sort_key=root_ident.casefold() + "|" + root_name.casefold(),
                        data={
                            "kind": "part",
                            "object_id": root_part_id,
                            "identity": root_ident,
                            "name": root_name,
                        },
                        now=now,
                        source=source,
                        freshness=FreshnessState.FRESH,
                        session_generation=session_generation,
                        children_state="unknown",
                        preserve_children_meta=True,
                    )
                    target_nid = root_nid

                    part_edges = [
                        e for e in edge_list if e.parent_kind == "part"
                    ]
                    for edge in part_edges:
                        child_nid = part_node_id(
                            target_nid,
                            edge.child_id,
                            link_id=edge.link_id,
                            link_class_id=edge.link_class_id,
                        )
                        chain_child = chain_by_id.get(edge.child_id, ("", ""))
                        c_ident = _text(edge.child_identity) or chain_child[0]
                        c_name = _text(edge.child_name) or chain_child[1]
                        parent_chain = chain_by_id.get(edge.parent_id, ("", ""))
                        p_ident = _text(edge.parent_identity) or parent_chain[0]
                        p_name = _text(edge.parent_name) or parent_chain[1]
                        self._upsert_node(
                            connection,
                            node_id=child_nid,
                            parent_id=target_nid,
                            kind="part",
                            object_id=edge.child_id,
                            identity=c_ident,
                            name=c_name,
                            reference_state=edge.reference_state,
                            link_id=edge.link_id,
                            link_class_id=edge.link_class_id,
                            serial_no=edge.serial_no,
                            sort_key=c_ident.casefold() + "|" + c_name.casefold(),
                            data={
                                "kind": "part",
                                "object_id": edge.child_id,
                                "identity": c_ident,
                                "name": c_name,
                                "link_id": edge.link_id,
                                "link_class_id": edge.link_class_id,
                                "reference_state": edge.reference_state.value,
                                "reference": parse_optional_bool(
                                    edge.reference_state
                                ),
                                "parent_identity": p_ident,
                                "parent_name": p_name,
                            },
                            now=now,
                            source=source,
                            freshness=FreshnessState.FRESH,
                            session_generation=session_generation,
                            children_state="unknown",
                            preserve_children_meta=True,
                        )
                        target_nid = child_nid

                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return target_nid

    def merge_precheck_machine_nodes(
        self,
        machine_products: Iterable[dict],
    ) -> dict:
        """Merge precheck-confirmed machine folders/products/parts into the cache."""
        rows = [
            dict(value)
            for value in (machine_products or ())
            if isinstance(value, dict)
        ]
        now = int(time.time())
        counts = {"folders": 0, "products": 0, "parts": 0}

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if (
                    connection.execute(
                        "SELECT 1 FROM nodes WHERE node_id=?", (ROOT_NODE_ID,)
                    ).fetchone()
                    is None
                ):
                    self._upsert_node(
                        connection,
                        node_id=ROOT_NODE_ID,
                        parent_id=None,
                        kind="root",
                        object_id=0,
                        identity="",
                        name=ROOT_NODE_LABEL,
                        data={"kind": "root"},
                        now=now,
                        source="precheck",
                        freshness=FreshnessState.STALE,
                        children_state="partial",
                    )

                def ensure_folder_path(raw_path) -> str:
                    path = _normalize_folder_path(raw_path)
                    if not path:
                        return ""
                    parent_id = ROOT_NODE_ID
                    parts: list[str] = []
                    for part in path.split("/"):
                        parts.append(part)
                        current_path = "/".join(parts)
                        node_id = folder_node_id(current_path)
                        if (
                            connection.execute(
                                "SELECT 1 FROM nodes WHERE node_id=?",
                                (node_id,),
                            ).fetchone()
                            is None
                        ):
                            self._upsert_node(
                                connection,
                                node_id=node_id,
                                parent_id=parent_id,
                                kind="folder",
                                object_id=0,
                                identity=current_path,
                                name=part,
                                display_path=current_path,
                                sort_key=current_path.casefold(),
                                data={
                                    "kind": "folder",
                                    "path": current_path,
                                    "name": part,
                                },
                                now=now,
                                source="precheck",
                                freshness=FreshnessState.STALE,
                                children_state="partial",
                            )
                            counts["folders"] += 1
                        parent_id = node_id
                    return parent_id

                for value in rows:
                    candidate_paths = value.get("product_folder_paths") or ()
                    if isinstance(candidate_paths, str):
                        candidate_paths = [candidate_paths]
                    folder_path = _normalize_folder_path(
                        value.get("folder")
                        or value.get("requested_folder")
                        or next(
                            (
                                path
                                for path in candidate_paths
                                if _normalize_folder_path(path)
                            ),
                            "",
                        )
                    )
                    folder_node = ensure_folder_path(folder_path)
                    product_id = int(value.get("product_id") or 0)
                    if product_id <= 0 or not folder_node:
                        continue

                    product_node = product_node_id(product_id, folder_path)
                    product_identity = _text(
                        value.get("identity") or value.get("code")
                    )
                    product_name = _text(
                        value.get("product_name") or value.get("name")
                    )
                    product_data = dict(value)
                    product_data.update(
                        {
                            "kind": "product",
                            "product_id": product_id,
                            "product_identity": product_identity,
                            "product_name": product_name,
                            "folder_paths": [folder_path],
                        }
                    )
                    self._upsert_node(
                        connection,
                        node_id=product_node,
                        parent_id=folder_node,
                        kind="product",
                        object_id=product_id,
                        identity=product_identity,
                        name=product_name,
                        display_path=folder_path,
                        sort_key=product_identity.casefold()
                        + "|"
                        + product_name.casefold(),
                        data=product_data,
                        now=now,
                        source="precheck",
                        freshness=FreshnessState.STALE,
                        children_state="partial",
                        preserve_children_meta=True,
                    )
                    counts["products"] += 1

                    part_id = int(value.get("part_id") or 0)
                    if part_id <= 0 or not bool(value.get("part_exists")):
                        continue
                    part_node = product_root_node_id(
                        product_node,
                        part_id,
                        link_id=int(value.get("link_id") or 0),
                        link_class_id=int(value.get("link_class_id") or 1012),
                    )
                    part_identity = _text(
                        value.get("code") or value.get("identity")
                    )
                    part_name = _text(
                        value.get("part_name") or value.get("name")
                    )
                    part_data = dict(value)
                    part_data.update(
                        {
                            "kind": "part",
                            "object_id": part_id,
                            "identity": part_identity,
                            "name": part_name,
                            "reference": False,
                            "reference_state": ReferenceState.OWNER.value,
                        }
                    )
                    self._upsert_node(
                        connection,
                        node_id=part_node,
                        parent_id=product_node,
                        kind="part",
                        object_id=part_id,
                        identity=part_identity,
                        name=part_name,
                        reference_state=ReferenceState.OWNER,
                        link_id=int(value.get("link_id") or 0),
                        link_class_id=int(value.get("link_class_id") or 0),
                        sort_key=part_identity.casefold()
                        + "|"
                        + part_name.casefold(),
                        data=part_data,
                        now=now,
                        source="precheck",
                        freshness=FreshnessState.STALE,
                        children_state="unknown",
                        preserve_children_meta=True,
                    )
                    counts["parts"] += 1

                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return counts

    def _insert_part_children_rows(
        self,
        connection: sqlite3.Connection,
        parent_node_id: str,
        child_rows: list[dict],
        now: int,
        *,
        existing_node_ids: set[str] | None = None,
    ) -> int:
        used_ids = set(existing_node_ids or ())
        written_ids: set[str] = set()
        for value in child_rows:
            child_id = int(
                value.get("child_id")
                or value.get("sub_id")
                or value.get("object_id")
                or 0
            )
            if child_id <= 0:
                continue
            link_id = int(value.get("link_id") or 0)
            link_class_id = int(value.get("link_class_id") or 1037)
            node_id = part_node_id(
                parent_node_id,
                child_id,
                link_id=link_id,
                link_class_id=link_class_id,
            )
            if link_id <= 0 and node_id in used_ids:
                # Without link_id we only deduplicate rather than inventing order IDs.
                pass
            used_ids.add(node_id)
            ref_state = parse_reference_state(
                value.get("reference_state")
                if value.get("reference_state") is not None
                else (value.get("reference") if "reference" in value else False)
            )
            identity = _text(
                value.get("child_identity") or value.get("identity")
            )
            name = _text(value.get("child_name") or value.get("name"))
            has_children_hint = value.get("has_children")
            child_state = "complete" if has_children_hint is False else "unknown"
            child_updated = now if has_children_hint is False else 0
            raw_serial = value.get("serial_no", value.get("serial"))
            try:
                serial_no = int(raw_serial) if raw_serial is not None else None
            except (TypeError, ValueError):
                serial_no = None
            data = dict(value)
            data.update(
                {
                    "kind": "part",
                    "object_id": child_id,
                    "identity": identity,
                    "name": name,
                    "link_id": link_id,
                    "link_class_id": link_class_id if link_id else 0,
                    "reference": parse_optional_bool(ref_state),
                    "reference_state": ref_state.value,
                }
            )
            self._upsert_node(
                connection,
                node_id=node_id,
                parent_id=parent_node_id,
                kind="part",
                object_id=child_id,
                identity=identity,
                name=name,
                reference_state=ref_state,
                link_id=link_id,
                link_class_id=link_class_id if link_id else 0,
                serial_no=serial_no,
                sort_key=identity.casefold() + "|" + name.casefold(),
                data=data,
                now=now,
                freshness=FreshnessState.FRESH,
                children_state=child_state,
                children_updated_at=child_updated,
            )
            written_ids.add(node_id)
        return len(written_ids)

    def replace_part_children(
        self,
        parent_node_id: str,
        children: Iterable[dict],
        *,
        complete: bool = True,
        total_count: int | None = None,
    ) -> dict:
        now = int(time.time())
        child_rows = [
            dict(value) for value in children if isinstance(value, dict)
        ]
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                old_children = connection.execute(
                    "SELECT node_id FROM nodes WHERE parent_id=?",
                    (parent_node_id,),
                ).fetchall()
                old_ids = [row["node_id"] for row in old_children]
                if old_ids:
                    self._delete_subtree(connection, old_ids)
                inserted = self._insert_part_children_rows(
                    connection,
                    parent_node_id,
                    child_rows,
                    now,
                )
                state = "complete" if complete else "partial"
                total = inserted if total_count is None else int(total_count)
                connection.execute(
                    "UPDATE nodes SET children_state=?, children_total=?, "
                    "children_updated_at=?, freshness='fresh' WHERE node_id=?",
                    (state, total, now, parent_node_id),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"children": len(child_rows)}

    def append_part_children(
        self,
        parent_node_id: str,
        children: Iterable[dict],
        *,
        complete: bool = False,
        total_count: int | None = None,
    ) -> dict:
        now = int(time.time())
        child_rows = [
            dict(value) for value in children if isinstance(value, dict)
        ]
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing_rows = connection.execute(
                    "SELECT node_id FROM nodes WHERE parent_id=?",
                    (parent_node_id,),
                ).fetchall()
                existing_ids = {row["node_id"] for row in existing_rows}
                self._insert_part_children_rows(
                    connection,
                    parent_node_id,
                    child_rows,
                    now,
                    existing_node_ids=existing_ids,
                )
                actual_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM nodes WHERE parent_id=?",
                        (parent_node_id,),
                    ).fetchone()[0]
                )
                state = "complete" if complete else "partial"
                total = (
                    actual_count
                    if total_count is None
                    else max(actual_count, int(total_count))
                )
                connection.execute(
                    "UPDATE nodes SET children_state=?, children_total=?, "
                    "children_updated_at=? WHERE node_id=?",
                    (state, total, now, parent_node_id),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"children": len(child_rows)}

    def find_parts_by_identity(self, identity: str) -> list[dict]:
        """Find cached part nodes matching exact identity (case-insensitive)."""
        code = _text(identity)
        if not code:
            return []
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM nodes WHERE kind='part' AND LOWER(identity)=LOWER(?) "
                "ORDER BY reference ASC, updated_at DESC, node_id ASC",
                (code,),
            ).fetchall()
        return [
            value
            for value in (self._row_to_node(row) for row in rows)
            if value is not None
        ]

    def all_folders(self) -> list[dict]:
        """Return all cached ProductFolder entries for fast offline path matching."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM nodes WHERE kind='folder' ORDER BY sort_key, name"
            ).fetchall()
        folders: list[dict] = []
        for row in rows:
            node = self._row_to_node(row)
            if node is None:
                continue
            data = node.get("data") or {}
            path = _normalize_folder_path(
                node.get("display_path")
                or data.get("path")
                or node.get("identity")
                or node.get("name")
            )
            if not path:
                continue
            folders.append(
                {
                    "node_id": node["node_id"],
                    "object_id": int(node.get("object_id") or 0),
                    "path": path,
                    "name": _text(node.get("name") or path.rsplit("/", 1)[-1]),
                }
            )
        return folders

    def find_product_context_for_node(self, node_id: str) -> dict:
        """Resolve ancestor folder path, product id/name/code for any cached node."""
        ancestors = self.ancestor_path(node_id)
        folder_path = ""
        product_id = 0
        product_identity = ""
        product_name = ""
        machine_code = ""
        for anc in ancestors:
            kind = str(anc.get("kind") or "")
            data = anc.get("data") or {}
            if kind == "folder":
                candidate_path = _normalize_folder_path(
                    anc.get("display_path")
                    or data.get("path")
                    or anc.get("identity")
                    or anc.get("name")
                )
                if candidate_path:
                    folder_path = candidate_path
            elif kind == "product":
                product_id = int(
                    data.get("product_id") or anc.get("object_id") or 0
                )
                product_identity = _text(
                    data.get("product_identity") or anc.get("identity")
                )
                product_name = _text(
                    data.get("product_name") or anc.get("name")
                )
                if not folder_path:
                    paths = data.get("folder_paths") or []
                    if paths:
                        folder_path = _normalize_folder_path(paths[0])
            elif kind == "part":
                ident = _text(anc.get("identity")).upper()
                if ident.startswith("03.") and not machine_code:
                    machine_code = ident
        return {
            "folder_path": folder_path,
            "product_id": product_id,
            "product_identity": product_identity,
            "product_name": product_name,
            "machine_code": machine_code,
        }

    def cached_direct_relation(
        self, parent_identity: str, child_identity: str
    ) -> dict | None:
        """Look up a cached direct parent->child part relation by identity."""
        parent_code = _text(parent_identity)
        child_code = _text(child_identity)
        if not parent_code or not child_code:
            return None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT p.node_id AS parent_node_id, p.object_id AS parent_id, "
                "p.identity AS parent_identity, c.node_id AS child_node_id, "
                "c.object_id AS child_id, c.identity AS child_identity, "
                "c.reference AS reference, c.reference_state AS reference_state "
                "FROM nodes p INNER JOIN nodes c ON c.parent_id = p.node_id "
                "WHERE p.kind='part' AND c.kind='part' "
                "AND LOWER(p.identity)=LOWER(?) AND LOWER(c.identity)=LOWER(?) "
                "ORDER BY c.updated_at DESC LIMIT 1",
                (parent_code, child_code),
            ).fetchone()
        if row is None:
            return None
        parent_id = int(row["parent_id"] or 0)
        child_id = int(row["child_id"] or 0)
        if parent_id <= 0 or child_id <= 0:
            return None
        ref_state = parse_reference_state(row["reference_state"])
        reference = ref_state == ReferenceState.BORROW
        return {
            "parent_node_id": str(row["parent_node_id"] or ""),
            "child_node_id": str(row["child_node_id"] or ""),
            "parent_id": parent_id,
            "child_id": child_id,
            "parent_identity": _text(row["parent_identity"]),
            "child_identity": _text(row["child_identity"]),
            "reference": reference,
            "reference_state": ref_state.value,
            "link_type": "borrow" if reference else "own",
        }

    def find_cached_product_for_machine(
        self, machine_code: str, product_name: str = ""
    ) -> dict | None:
        """Locate cached product metadata for an 03 machine from parts or product nodes."""
        code = _text(machine_code)
        pname = _text(product_name)
        for part in self.find_parts_by_identity(code):
            ctx = self.find_product_context_for_node(part["node_id"])
            if int(ctx.get("product_id") or 0) > 0:
                return {
                    **ctx,
                    "part_id": int(part.get("object_id") or 0),
                    "part_node_id": part["node_id"],
                }
        with self._connection() as connection:
            rows = []
            if code:
                rows = connection.execute(
                    "SELECT * FROM nodes WHERE kind='product' AND LOWER(identity)=LOWER(?) "
                    "ORDER BY updated_at DESC",
                    (code,),
                ).fetchall()
            if not rows and pname:
                rows = connection.execute(
                    "SELECT * FROM nodes WHERE kind='product' AND LOWER(name)=LOWER(?) "
                    "ORDER BY updated_at DESC",
                    (pname,),
                ).fetchall()
        for row in rows:
            node = self._row_to_node(row)
            if node is None:
                continue
            ctx = self.find_product_context_for_node(node["node_id"])
            if int(ctx.get("product_id") or 0) > 0:
                return {
                    **ctx,
                    "part_id": 0,
                    "part_node_id": "",
                }
        return None

    @staticmethod
    def _is_owner_chain_from_root(ancestors: list[dict]) -> bool:
        if not ancestors or ancestors[0].get("node_id") != ROOT_NODE_ID:
            return False
        for ancestor in ancestors:
            if ancestor.get("kind") != "part":
                continue
            ref_state = parse_reference_state(ancestor.get("reference_state"))
            if ref_state != ReferenceState.OWNER:
                return False
        return True

    def _find_owner_part_matches(
        self, identity: str, *, fresh_only: bool = False
    ) -> list[dict]:
        norm = _text(identity)
        if not norm:
            return []
        matches: list[dict] = []
        with self.batch():
            for candidate in self.find_parts_by_identity(norm):
                if fresh_only and candidate.get("freshness") != "fresh":
                    continue
                ancestors = self.ancestor_path(str(candidate.get("node_id") or ""))
                if self._is_owner_chain_from_root(ancestors):
                    matches.append(candidate)
        return matches

    def find_fresh_product_node(
        self, product_id: int, folder_path: str
    ) -> dict | None:
        """Return a fresh cached Product node if reachable under folder_path."""
        pid = int(product_id or 0)
        fpath = _normalize_folder_path(folder_path)
        if pid <= 0 or not fpath:
            return None
        with self.batch():
            if not self.folder_path_exists(fpath):
                return None
            node = self.node(product_node_id(pid, fpath))
            if node is not None and node.get("freshness") == "fresh":
                return node
        return None

    def find_unique_owner_part_node(
        self, identity: str, *, fresh_only: bool = False
    ) -> dict | None:
        """Return the unique cached owner-chain Part node for identity, else None."""
        matches = self._find_owner_part_matches(identity, fresh_only=fresh_only)
        return matches[0] if len(matches) == 1 else None

    def has_fresh_owner_part_node(
        self, part_id: int, *, expected_identity: str = ""
    ) -> bool:
        """Return True if part_id has a fresh cached node reachable via owner edges."""
        pid = int(part_id or 0)
        if pid <= 0:
            return False
        expected_cf = _text(expected_identity).casefold()
        with self.batch():
            for row in self.find_part_nodes(pid):
                if row.get("freshness") != "fresh":
                    continue
                if expected_cf and _text(row.get("identity")).casefold() != expected_cf:
                    continue
                ancestors = self.ancestor_path(str(row.get("node_id") or ""))
                if self._is_owner_chain_from_root(ancestors):
                    return True
        return False

    def check_fresh_cached_target(
        self,
        *,
        intent: str,
        part_id: int = 0,
        code: str = "",
        product_id: int = 0,
        folder_path: str = "",
    ) -> tuple[bool, int, int, str]:
        """Return (can_resolve_from_fresh_cache, part_id, product_id, folder_path)."""
        intent_val = str(intent or "").strip().casefold()
        norm_folder = _normalize_folder_path(folder_path)
        if intent_val == "folder":
            return (
                bool(norm_folder and self.folder_path_exists(norm_folder)),
                0,
                0,
                norm_folder,
            )
        if intent_val == "product":
            pid = int(product_id or 0)
            fpath = norm_folder
            if (pid <= 0 or not fpath) and code:
                prod = self.find_cached_product_for_machine(code)
                if prod:
                    pid = pid or int(prod.get("product_id") or 0)
                    fpath = fpath or _normalize_folder_path(prod.get("folder_path"))
            pnode = self.find_fresh_product_node(pid, fpath)
            if pnode is not None:
                return (True, 0, pid, fpath)
            return (False, 0, pid, fpath)

        target_pid = int(part_id or 0)
        if target_pid <= 0 and code:
            matches = self._find_owner_part_matches(code, fresh_only=True)
            fresh_ids = {
                int(row.get("object_id") or 0)
                for row in matches
                if int(row.get("object_id") or 0) > 0
            }
            if len(fresh_ids) == 1:
                target_pid = next(iter(fresh_ids))
        if target_pid > 0 and self.has_fresh_owner_part_node(
            target_pid, expected_identity=code
        ):
            return (True, target_pid, int(product_id or 0), norm_folder)
        return (False, target_pid, int(product_id or 0), norm_folder)

    def mark_stale_for_write(
        self,
        part_identities: Iterable[str] = (),
        folder_paths: Iterable[str] = (),
    ) -> list[str]:
        """Mark cached subtrees stale after a CAXA write and return affected node IDs."""
        codes = {
            _text(val).upper()
            for val in (part_identities or ())
            if _text(val)
        }
        folders = {
            _normalize_folder_path(val)
            for val in (folder_paths or ())
            if _normalize_folder_path(val)
        }
        if not codes and not folders:
            return []
        affected: list[str] = []
        seen: set[str] = set()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if codes:
                    code_list = sorted(codes)
                    for start in range(0, len(code_list), _SQL_CHUNK_SIZE):
                        chunk = code_list[start : start + _SQL_CHUNK_SIZE]
                        placeholders = ",".join("?" for _ in chunk)
                        rows = connection.execute(
                            "SELECT node_id, parent_id, kind FROM nodes "
                            "WHERE UPPER(identity) IN (%s)" % placeholders,
                            chunk,
                        ).fetchall()
                        for r in rows:
                            nid = str(r["node_id"] or "")
                            pid = str(r["parent_id"] or "")
                            if nid and nid not in seen:
                                seen.add(nid)
                                affected.append(nid)
                            if (
                                pid
                                and str(r["kind"] or "") in ("product", "part")
                                and pid not in seen
                            ):
                                seen.add(pid)
                                affected.append(pid)
                for fpath in folders:
                    fid = folder_node_id(fpath)
                    row = connection.execute(
                        "SELECT node_id FROM nodes WHERE node_id=?",
                        (fid,),
                    ).fetchone()
                    if row is not None and fid not in seen:
                        seen.add(fid)
                        affected.append(fid)
                    connection.execute(
                        "DELETE FROM meta WHERE key=?",
                        ("folder_products_loaded:" + fid,),
                    )
                if affected:
                    for start in range(0, len(affected), _SQL_CHUNK_SIZE):
                        chunk = affected[start : start + _SQL_CHUNK_SIZE]
                        placeholders = ",".join("?" for _ in chunk)
                        connection.execute(
                            "UPDATE nodes SET children_state='unknown', freshness='stale' "
                            "WHERE node_id IN (%s)" % placeholders,
                            chunk,
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return affected

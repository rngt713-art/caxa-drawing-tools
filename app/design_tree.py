"""Persistent read-only cache for the CAXA product design tree."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable


ROOT_NODE_ID = "root"
ROOT_NODE_LABEL = "产品大类"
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
        # caxa_order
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


def _text(value) -> str:
    return str(value or "").strip()


def _normalize_folder_path(value) -> str:
    return "/".join(
        part.strip()
        for part in _text(value).replace("\\", "/").split("/")
        if part.strip()
    )


def _path_key(value) -> str:
    return _normalize_folder_path(value).casefold()


def folder_node_id(path: str) -> str:
    return "folder:" + _path_key(path)


def product_node_id(product_id: int, folder_path: str) -> str:
    return "product:%s:%s" % (_path_key(folder_path), int(product_id))


def part_node_id(parent_node_id: str, part_id: int) -> str:
    return "part:%s:%s" % (parent_node_id, int(part_id))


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


class DesignTreeCache:
    """Small SQLite cache that never writes CAXA objects."""

    def __init__(self, path: str | os.PathLike, *, account_key: str = ""):
        self.path = Path(path)
        self.account_key = account_key
        self._local = threading.local()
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
                    reference INTEGER NOT NULL DEFAULT 0,
                    sort_key TEXT NOT NULL DEFAULT '',
                    data_json TEXT NOT NULL DEFAULT '{}',
                    updated_at INTEGER NOT NULL,
                    children_state TEXT NOT NULL DEFAULT 'unknown',
                    children_total INTEGER NOT NULL DEFAULT 0,
                    children_updated_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_nodes_parent
                    ON nodes(parent_id, kind, sort_key);
                CREATE INDEX IF NOT EXISTS idx_nodes_kind_object
                    ON nodes(kind, object_id);
                CREATE INDEX IF NOT EXISTS idx_nodes_kind_identity
                    ON nodes(kind, identity COLLATE NOCASE);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(nodes)").fetchall()
            }
            for col_name, col_def in (
                ("children_state", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("children_total", "INTEGER NOT NULL DEFAULT 0"),
                ("children_updated_at", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in columns:
                    connection.execute(
                        "ALTER TABLE nodes ADD COLUMN %s %s" % (col_name, col_def)
                    )
            connection.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema', '2')"
            )
            if self.account_key:
                connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                    ("account_key", self.account_key),
                )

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
        return {
            "node_id": row["node_id"],
            "parent_id": row["parent_id"],
            "kind": row["kind"],
            "object_id": int(row["object_id"] or 0),
            "identity": row["identity"],
            "name": row["name"],
            "reference": bool(row["reference"]),
            "sort_key": row["sort_key"],
            "data": data,
            "updated_at": int(row["updated_at"] or 0),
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
        }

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

    def replace_skeleton(
        self,
        folders: Iterable[dict],
        products: Iterable[dict] | None = None,
        *,
        error: str = "",
        preserve_products: bool | None = None,
    ) -> dict:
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
                existing_root = connection.execute(
                    "SELECT children_state, children_total, children_updated_at "
                    "FROM nodes WHERE node_id=?",
                    (ROOT_NODE_ID,),
                ).fetchone()
                connection.execute(
                    "INSERT OR REPLACE INTO nodes("
                    "node_id,parent_id,kind,object_id,identity,name,reference,"
                    "sort_key,data_json,updated_at,children_state,children_total,children_updated_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ROOT_NODE_ID,
                        None,
                        "root",
                        0,
                        "",
                        ROOT_NODE_LABEL,
                        0,
                        "",
                        json.dumps({"kind": "root"}, ensure_ascii=False),
                        now,
                        "complete" if folder_rows else (
                            existing_root["children_state"]
                            if existing_root
                            else "unknown"
                        ),
                        len(folder_rows),
                        now,
                    ),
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
                    existing = connection.execute(
                        "SELECT children_state, children_total, children_updated_at "
                        "FROM nodes WHERE node_id=?",
                        (node_id,),
                    ).fetchone()
                    data = dict(value)
                    data.update({"kind": "folder", "path": path})
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,reference,"
                        "sort_key,data_json,updated_at,children_state,children_total,children_updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            node_id,
                            parent_id,
                            "folder",
                            int(value.get("object_id") or 0),
                            path,
                            _text(value.get("name") or path.rsplit("/", 1)[-1]),
                            0,
                            path.casefold(),
                            json.dumps(data, ensure_ascii=False),
                            now,
                            existing["children_state"] if existing else "unknown",
                            int(existing["children_total"] or 0) if existing else 0,
                            int(existing["children_updated_at"] or 0)
                            if existing
                            else 0,
                        ),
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
                        if key and key in known_paths and key not in {p[0] for p in raw_paths}:
                            raw_paths.append((key, norm))
                    if not raw_paths:
                        raw_paths = [("", "")]
                    for path_key, display_path in raw_paths:
                        node_id = product_node_id(product_id, path_key)
                        active_product_ids.add(node_id)
                        existing = connection.execute(
                            "SELECT children_state, children_total, children_updated_at "
                            "FROM nodes WHERE node_id=?",
                            (node_id,),
                        ).fetchone()
                        data = dict(value)
                        data.update(
                            {
                                "kind": "product",
                                "product_id": product_id,
                                "product_identity": _text(
                                    value.get("identity")
                                ),
                                "product_name": _text(value.get("name")),
                                "folder_paths": (
                                    [display_path] if display_path else []
                                ),
                            }
                        )
                        connection.execute(
                            "INSERT OR REPLACE INTO nodes("
                            "node_id,parent_id,kind,object_id,identity,name,"
                            "reference,sort_key,data_json,updated_at,"
                            "children_state,children_total,children_updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                node_id,
                                folder_node_id(path_key)
                                if path_key
                                else ROOT_NODE_ID,
                                "product",
                                product_id,
                                _text(value.get("identity")),
                                _text(value.get("name")),
                                0,
                                (
                                    _text(value.get("identity")).casefold()
                                    + "|"
                                    + _text(value.get("name")).casefold()
                                ),
                                json.dumps(data, ensure_ascii=False),
                                now,
                                existing["children_state"]
                                if existing
                                else "unknown",
                                int(existing["children_total"] or 0)
                                if existing
                                else 0,
                                int(existing["children_updated_at"] or 0)
                                if existing
                                else 0,
                            ),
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
    ) -> dict:
        now = int(time.time())
        product_rows = [
            dict(value) for value in products if isinstance(value, dict)
        ]
        inserted_count = 0
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM nodes WHERE parent_id=? AND kind='product'",
                    (folder_node_id_value,),
                )
                self._delete_orphans_recursive(connection)
                folder_path_key = (
                    ""
                    if folder_node_id_value == ROOT_NODE_ID
                    else folder_node_id_value.removeprefix("folder:")
                )
                for value in product_rows:
                    product_id = int(value.get("object_id") or 0)
                    if product_id <= 0:
                        continue
                    node_id = product_node_id(
                        product_id,
                        folder_path_key,
                    )
                    data = dict(value)
                    data.update(
                        {
                            "kind": "product",
                            "product_id": product_id,
                            "product_identity": _text(value.get("identity")),
                            "product_name": _text(value.get("name")),
                            "folder_paths": list(value.get("folder_paths") or []),
                        }
                    )
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,"
                        "reference,sort_key,data_json,updated_at,"
                        "children_state,children_total,children_updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            node_id,
                            folder_node_id_value,
                            "product",
                            product_id,
                            _text(value.get("identity")),
                            _text(value.get("name")),
                            0,
                            (
                                _text(value.get("identity")).casefold()
                                + "|"
                                + _text(value.get("name")).casefold()
                            ),
                            json.dumps(data, ensure_ascii=False),
                            now,
                            "unknown",
                            0,
                            0,
                        ),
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
                    "children_updated_at=? WHERE node_id=?",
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
        return {"products": inserted_count}

    def replace_product_roots(
        self,
        product_node_ids: Iterable[str],
        parts: Iterable[dict],
    ) -> dict:
        now = int(time.time())
        product_nodes = [str(value) for value in product_node_ids]
        part_rows = [dict(value) for value in parts if isinstance(value, dict)]
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for product_node in product_nodes:
                    children = connection.execute(
                        "SELECT node_id FROM nodes WHERE parent_id=?",
                        (product_node,),
                    ).fetchall()
                    child_ids = [row["node_id"] for row in children]
                    if child_ids:
                        self._delete_subtree(connection, child_ids)
                    inserted_count = 0
                    for value in part_rows:
                        part_id = int(
                            value.get("object_id")
                            or value.get("part_id")
                            or 0
                        )
                        if part_id <= 0:
                            continue
                        node_id = part_node_id(product_node, part_id)
                        data = dict(value)
                        data.update(
                            {
                                "kind": "part",
                                "object_id": part_id,
                                "identity": _text(value.get("identity")),
                                "name": _text(value.get("name")),
                            }
                        )
                        connection.execute(
                            "INSERT OR REPLACE INTO nodes("
                            "node_id,parent_id,kind,object_id,identity,name,"
                            "reference,sort_key,data_json,updated_at,"
                            "children_state,children_total,children_updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                node_id,
                                product_node,
                                "part",
                                part_id,
                                _text(value.get("identity")),
                                _text(value.get("name")),
                                0,
                                (
                                    _text(value.get("identity")).casefold()
                                    + "|"
                                    + _text(value.get("name")).casefold()
                                ),
                                json.dumps(data, ensure_ascii=False),
                                now,
                                "unknown",
                                0,
                                0,
                            ),
                        )
                        inserted_count += 1
                    connection.execute(
                        "UPDATE nodes SET children_state='complete', "
                        "children_total=?, children_updated_at=? WHERE node_id=?",
                        (inserted_count, now, product_node),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"product_nodes": len(product_nodes), "parts": len(part_rows)}

    def merge_precheck_machine_nodes(
        self,
        machine_products: Iterable[dict],
    ) -> dict:
        """Merge precheck-confirmed machine folders/products/parts into the cache.

        The merge is additive: existing sibling products and root parts are kept.
        Newly seeded containers are marked ``partial`` so normal lazy loading
        still fetches the complete sibling set from CAXA when expanded.
        """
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
                root = connection.execute(
                    "SELECT 1 FROM nodes WHERE node_id=?",
                    (ROOT_NODE_ID,),
                ).fetchone()
                if root is None:
                    connection.execute(
                        "INSERT INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,reference,"
                        "sort_key,data_json,updated_at,children_state,children_total,"
                        "children_updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            ROOT_NODE_ID,
                            None,
                            "root",
                            0,
                            "",
                            ROOT_NODE_LABEL,
                            0,
                            "",
                            json.dumps({"kind": "root"}, ensure_ascii=False),
                            now,
                            "partial",
                            0,
                            0,
                        ),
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
                        existing = connection.execute(
                            "SELECT 1 FROM nodes WHERE node_id=?",
                            (node_id,),
                        ).fetchone()
                        if existing is None:
                            data = {
                                "kind": "folder",
                                "path": current_path,
                                "name": part,
                            }
                            connection.execute(
                                "INSERT INTO nodes("
                                "node_id,parent_id,kind,object_id,identity,name,"
                                "reference,sort_key,data_json,updated_at,"
                                "children_state,children_total,children_updated_at"
                                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (
                                    node_id,
                                    parent_id,
                                    "folder",
                                    0,
                                    current_path,
                                    part,
                                    0,
                                    current_path.casefold(),
                                    json.dumps(data, ensure_ascii=False),
                                    now,
                                    "partial",
                                    0,
                                    0,
                                ),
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
                    existing_product = connection.execute(
                        "SELECT children_state, children_total, children_updated_at "
                        "FROM nodes WHERE node_id=?",
                        (product_node,),
                    ).fetchone()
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
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,reference,"
                        "sort_key,data_json,updated_at,children_state,children_total,"
                        "children_updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            product_node,
                            folder_node,
                            "product",
                            product_id,
                            product_identity,
                            product_name,
                            0,
                            product_identity.casefold()
                            + "|"
                            + product_name.casefold(),
                            json.dumps(product_data, ensure_ascii=False),
                            now,
                            (
                                str(existing_product["children_state"] or "partial")
                                if existing_product
                                else "partial"
                            ),
                            (
                                int(existing_product["children_total"] or 0)
                                if existing_product
                                else 0
                            ),
                            (
                                int(existing_product["children_updated_at"] or 0)
                                if existing_product
                                else 0
                            ),
                        ),
                    )
                    counts["products"] += 1

                    part_id = int(value.get("part_id") or 0)
                    if part_id <= 0 or not bool(value.get("part_exists")):
                        continue
                    part_node = part_node_id(product_node, part_id)
                    existing_part = connection.execute(
                        "SELECT children_state, children_total, children_updated_at "
                        "FROM nodes WHERE node_id=?",
                        (part_node,),
                    ).fetchone()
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
                        }
                    )
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,reference,"
                        "sort_key,data_json,updated_at,children_state,children_total,"
                        "children_updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            part_node,
                            product_node,
                            "part",
                            part_id,
                            part_identity,
                            part_name,
                            0,
                            part_identity.casefold()
                            + "|"
                            + part_name.casefold(),
                            json.dumps(part_data, ensure_ascii=False),
                            now,
                            (
                                str(existing_part["children_state"] or "unknown")
                                if existing_part
                                else "unknown"
                            ),
                            (
                                int(existing_part["children_total"] or 0)
                                if existing_part
                                else 0
                            ),
                            (
                                int(existing_part["children_updated_at"] or 0)
                                if existing_part
                                else 0
                            ),
                        ),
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
            node_id = part_node_id(parent_node_id, child_id)
            if node_id in used_ids:
                link_id = int(value.get("link_id") or 0)
                if link_id > 0:
                    candidate = "%s:l%d" % (node_id, link_id)
                    if candidate not in used_ids:
                        node_id = candidate
            used_ids.add(node_id)
            reference = bool(value.get("reference"))
            identity = _text(
                value.get("child_identity") or value.get("identity")
            )
            name = _text(value.get("child_name") or value.get("name"))
            has_children_hint = value.get("has_children")
            child_state = "complete" if has_children_hint is False else "unknown"
            child_updated = now if has_children_hint is False else 0
            data = dict(value)
            data.update(
                {
                    "kind": "part",
                    "object_id": child_id,
                    "identity": identity,
                    "name": name,
                    "reference": reference,
                }
            )
            connection.execute(
                "INSERT OR REPLACE INTO nodes("
                "node_id,parent_id,kind,object_id,identity,name,"
                "reference,sort_key,data_json,updated_at,"
                "children_state,children_total,children_updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    node_id,
                    parent_node_id,
                    "part",
                    child_id,
                    identity,
                    name,
                    1 if reference else 0,
                    identity.casefold() + "|" + name.casefold(),
                    json.dumps(data, ensure_ascii=False),
                    now,
                    child_state,
                    0,
                    child_updated,
                ),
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
                    "children_updated_at=? WHERE node_id=?",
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
            path = _normalize_folder_path(data.get("path") or node.get("identity") or node.get("name"))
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
                    data.get("path") or anc.get("identity") or anc.get("name")
                )
                if candidate_path:
                    folder_path = candidate_path
            elif kind == "product":
                product_id = int(data.get("product_id") or anc.get("object_id") or 0)
                product_identity = _text(data.get("product_identity") or anc.get("identity"))
                product_name = _text(data.get("product_name") or anc.get("name"))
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
                "c.reference AS reference "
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
        reference = bool(row["reference"])
        return {
            "parent_node_id": str(row["parent_node_id"] or ""),
            "child_node_id": str(row["child_node_id"] or ""),
            "parent_id": parent_id,
            "child_id": child_id,
            "parent_identity": _text(row["parent_identity"]),
            "child_identity": _text(row["child_identity"]),
            "reference": reference,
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
                            if pid and str(r["kind"] or "") in ("product", "part") and pid not in seen:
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
                            "UPDATE nodes SET children_state='unknown' "
                            "WHERE node_id IN (%s)" % placeholders,
                            chunk,
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return affected

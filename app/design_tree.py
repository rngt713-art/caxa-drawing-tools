"""Persistent read-only cache for the CAXA product design tree."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable


ROOT_NODE_ID = "root"
ROOT_NODE_LABEL = "产品大类"


def _text(value) -> str:
    return str(value or "").strip()


def _path_key(value) -> str:
    return "/".join(
        part.strip()
        for part in _text(value).replace("\\", "/").split("/")
        if part.strip()
    ).casefold()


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
    key = "|".join(
        (
            _text(settings.get("server_ip")),
            str(settings.get("server_port") or ""),
            _text(settings.get("user")).casefold(),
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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            str(self.path),
            timeout=15,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    def _ensure_schema(self) -> None:
        with self._connection() as connection:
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
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_nodes_parent
                    ON nodes(parent_id, kind, sort_key);
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema', '1')"
            )
            if self.account_key:
                connection.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                    ("account_key", self.account_key),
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
            connection.execute("DELETE FROM nodes")
            connection.execute(
                "DELETE FROM meta WHERE key IN ('last_sync', 'last_error')"
            )

    def replace_skeleton(
        self,
        folders: Iterable[dict],
        products: Iterable[dict],
        *,
        error: str = "",
    ) -> dict:
        now = int(time.time())
        folder_rows = [dict(value) for value in folders if isinstance(value, dict)]
        product_rows = [
            dict(value) for value in products if isinstance(value, dict)
        ]
        known_paths = {
            _path_key(value.get("path") or value.get("name"))
            for value in folder_rows
            if _path_key(value.get("path") or value.get("name"))
        }

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT OR REPLACE INTO nodes("
                    "node_id,parent_id,kind,object_id,identity,name,reference,"
                    "sort_key,data_json,updated_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                    ),
                )
                active_folder_ids = set()
                for value in folder_rows:
                    path = _text(value.get("path") or value.get("name")).strip("/")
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
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,reference,"
                        "sort_key,data_json,updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                        ),
                    )

                active_product_ids = set()
                for value in product_rows:
                    product_id = int(value.get("object_id") or 0)
                    if product_id <= 0:
                        continue
                    paths = []
                    for raw_path in list(value.get("folder_paths") or []) + [
                        value.get("folder_path")
                    ]:
                        path = _text(raw_path).strip("/")
                        key = _path_key(path)
                        if key and key in known_paths and key not in paths:
                            paths.append(key)
                    if not paths:
                        paths = [""]
                    for path_key in paths:
                        node_id = product_node_id(product_id, path_key)
                        active_product_ids.add(node_id)
                        data = dict(value)
                        data.update(
                            {
                                "kind": "product",
                                "product_id": product_id,
                                "product_identity": _text(
                                    value.get("identity")
                                ),
                                "product_name": _text(value.get("name")),
                                "folder_paths": [_text(path_key)],
                            }
                        )
                        connection.execute(
                            "INSERT OR REPLACE INTO nodes("
                            "node_id,parent_id,kind,object_id,identity,name,"
                            "reference,sort_key,data_json,updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                product_rows_db = connection.execute(
                    "SELECT node_id FROM nodes WHERE kind='product'"
                ).fetchall()
                stale_products = [
                    row["node_id"]
                    for row in product_rows_db
                    if row["node_id"] not in active_product_ids
                ]
                delete_ids = stale_folders + stale_products
                if delete_ids:
                    placeholders = ",".join("?" for _ in delete_ids)
                    connection.execute(
                        "DELETE FROM nodes WHERE node_id IN (%s)"
                        % placeholders,
                        delete_ids,
                    )
                connection.execute(
                    "DELETE FROM nodes WHERE parent_id IS NOT NULL "
                    "AND parent_id NOT IN (SELECT node_id FROM nodes)"
                )
                connection.execute(
                    "DELETE FROM meta "
                    "WHERE key LIKE 'folder_products_loaded:%'"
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
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM nodes WHERE parent_id=? AND kind='product'",
                    (folder_node_id_value,),
                )
                connection.execute(
                    "DELETE FROM nodes WHERE parent_id IS NOT NULL "
                    "AND parent_id NOT IN (SELECT node_id FROM nodes)"
                )
                for value in product_rows:
                    product_id = int(value.get("object_id") or 0)
                    if product_id <= 0:
                        continue
                    node_id = product_node_id(
                        product_id,
                        folder_node_id_value.removeprefix("folder:"),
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
                        "reference,sort_key,data_json,updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                        ),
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
        return {"products": len(product_rows)}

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
                        placeholders = ",".join("?" for _ in child_ids)
                        connection.execute(
                            "DELETE FROM nodes WHERE parent_id IN (%s)"
                            % placeholders,
                            child_ids,
                        )
                        connection.execute(
                            "DELETE FROM nodes WHERE node_id IN (%s)"
                            % placeholders,
                            child_ids,
                        )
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
                            "reference,sort_key,data_json,updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                            ),
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"product_nodes": len(product_nodes), "parts": len(part_rows)}

    def replace_part_children(
        self,
        parent_node_id: str,
        children: Iterable[dict],
    ) -> dict:
        now = int(time.time())
        child_rows = [
            dict(value) for value in children if isinstance(value, dict)
        ]
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DELETE FROM nodes WHERE parent_id=?", (parent_node_id,)
                )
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
                    data = dict(value)
                    data.update(
                        {
                            "kind": "part",
                            "object_id": child_id,
                            "identity": _text(
                                value.get("child_identity")
                                or value.get("identity")
                            ),
                            "name": _text(
                                value.get("child_name") or value.get("name")
                            ),
                            "reference": bool(value.get("reference")),
                        }
                    )
                    connection.execute(
                        "INSERT OR REPLACE INTO nodes("
                        "node_id,parent_id,kind,object_id,identity,name,"
                        "reference,sort_key,data_json,updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            node_id,
                            parent_node_id,
                            "part",
                            child_id,
                            data["identity"],
                            data["name"],
                            1 if data["reference"] else 0,
                            (
                                data["identity"].casefold()
                                + "|"
                                + data["name"].casefold()
                            ),
                            json.dumps(data, ensure_ascii=False),
                            now,
                        ),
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
    ) -> dict:
        now = int(time.time())
        child_rows = [
            dict(value) for value in children if isinstance(value, dict)
        ]
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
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
                    reference = bool(value.get("reference"))
                    identity = _text(
                        value.get("child_identity")
                        or value.get("identity")
                    )
                    name = _text(
                        value.get("child_name") or value.get("name")
                    )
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
                        "reference,sort_key,data_json,updated_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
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
                        ),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {"children": len(child_rows)}

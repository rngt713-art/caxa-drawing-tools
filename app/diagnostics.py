"""Sanitized diagnostic bundle export for CAXA Drawing Tools."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
from typing import Any
import zipfile

import config
import design_tree
import journal
import query_service
from version import __version__


_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "cookie",
    "auth",
)
_MAX_LOG_BYTES = 5 * 1024 * 1024
_MAX_DESIGN_TREE_DB_BYTES = 50 * 1024 * 1024


def _is_sensitive_key(key: str) -> bool:
    lowered = str(key or "").strip().casefold()
    if not lowered:
        return False
    if lowered.endswith("_enc"):
        return True
    return any(token in lowered for token in _SENSITIVE_KEY_TOKENS)


def sanitize_config_dict(raw: Any) -> Any:
    """Recursively copy raw data while redacting sensitive values."""
    if isinstance(raw, dict):
        cleaned: dict[str, Any] = {}
        for key, val in raw.items():
            key_text = str(key)
            if _is_sensitive_key(key_text):
                if isinstance(val, (dict, list)):
                    cleaned[key_text] = "<REDACTED>" if val else ""
                else:
                    cleaned[key_text] = "<REDACTED>" if str(val or "") else ""
            else:
                cleaned[key_text] = sanitize_config_dict(val)
        return cleaned
    if isinstance(raw, list):
        return [sanitize_config_dict(item) for item in raw]
    if isinstance(raw, tuple):
        return [sanitize_config_dict(item) for item in raw]
    return raw


def _backup_sqlite(src: Path, dst: Path) -> None:
    """Create a standalone SQLite snapshot with WAL merged safely."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_uri = "%s?mode=ro" % src.resolve().as_uri()
    src_conn = None
    dst_conn = None
    try:
        dst_conn = sqlite3.connect(str(dst), timeout=5.0)
        try:
            src_conn = sqlite3.connect(src_uri, uri=True, timeout=5.0)
            src_conn.backup(dst_conn)
        except sqlite3.Error:
            if src_conn is not None:
                try:
                    src_conn.close()
                except Exception:
                    pass
                src_conn = None
            src_conn = sqlite3.connect(str(src), timeout=5.0)
            src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass


def _summarize_journal(journal_db: Path) -> dict[str, Any]:
    """Read a redacted summary of recent tasks and pending/failed operations."""
    summary: dict[str, Any] = {
        "tasks": [],
        "operation_status_counts": {},
        "pending_or_failed_operations": [],
    }
    conn = None
    try:
        try:
            conn = sqlite3.connect(
                "%s?mode=ro" % journal_db.resolve().as_uri(),
                uri=True,
                timeout=5.0,
            )
        except sqlite3.Error:
            conn = sqlite3.connect(str(journal_db), timeout=5.0)
        conn.row_factory = sqlite3.Row
        task_rows = conn.execute(
            "SELECT task_id, digest, server, port, login_user, bundle_path, "
            "status, stage, note, created_at, updated_at "
            "FROM tasks ORDER BY updated_at DESC LIMIT 20"
        ).fetchall()
        task_ids = [str(row["task_id"]) for row in task_rows]
        summary["tasks"] = [
            {
                "task_id": str(row["task_id"]),
                "digest": str(row["digest"] or ""),
                "server": str(row["server"] or ""),
                "port": int(row["port"] or 0),
                "login_user": str(row["login_user"] or ""),
                "bundle_path": str(row["bundle_path"] or ""),
                "status": str(row["status"] or ""),
                "stage": str(row["stage"] or ""),
                "note": str(row["note"] or ""),
                "created_at": str(row["created_at"] or ""),
                "updated_at": str(row["updated_at"] or ""),
            }
            for row in task_rows
        ]
        if task_ids:
            placeholders = ",".join("?" for _ in task_ids)
            op_rows = conn.execute(
                "SELECT task_id, kind, key, phase, status, item_code, "
                "parent_code, child_code, link_type, remote_id, class_id, "
                "iterator_no, class_name, detail, error, updated_at "
                "FROM operations WHERE task_id IN (%s) "
                "ORDER BY updated_at DESC" % placeholders,
                task_ids,
            ).fetchall()
            counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
            problem_ops = []
            for row in op_rows:
                tid = str(row["task_id"])
                status = str(row["status"] or "")
                counts[tid][status] += 1
                if status in (
                    journal.OP_PENDING,
                    journal.OP_RUNNING,
                    journal.OP_FAILED,
                ) and len(problem_ops) < 200:
                    problem_ops.append(
                        {
                            "task_id": tid,
                            "kind": str(row["kind"] or ""),
                            "key": str(row["key"] or ""),
                            "phase": str(row["phase"] or ""),
                            "status": status,
                            "item_code": str(row["item_code"] or ""),
                            "parent_code": str(row["parent_code"] or ""),
                            "child_code": str(row["child_code"] or ""),
                            "link_type": str(row["link_type"] or ""),
                            "remote_id": str(row["remote_id"] or ""),
                            "class_id": str(row["class_id"] or ""),
                            "iterator_no": str(row["iterator_no"] or ""),
                            "class_name": str(row["class_name"] or ""),
                            "detail": str(row["detail"] or ""),
                            "error": str(row["error"] or ""),
                            "updated_at": str(row["updated_at"] or ""),
                        }
                    )
            summary["operation_status_counts"] = {
                tid: dict(val) for tid, val in counts.items()
            }
            summary["pending_or_failed_operations"] = problem_ops
    except Exception as exc:
        summary["summary_error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return summary


def _package_version(dist_name: str) -> str:
    try:
        return importlib.metadata.version(dist_name)
    except Exception:
        return ""


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _read_capped_bytes(path: Path, max_bytes: int = _MAX_LOG_BYTES) -> tuple[bytes, bool]:
    size = path.stat().st_size
    if size <= max_bytes:
        return path.read_bytes(), False
    with path.open("rb") as handle:
        handle.seek(size - max_bytes)
        data = handle.read(max_bytes)
    prefix = (
        "[truncated to last %d bytes of %d bytes]\n" % (max_bytes, size)
    ).encode("utf-8")
    return prefix + data, True


def export_diagnostic_bundle(
    output_zip_path: str | os.PathLike,
    *,
    ui_upload_log: str = "",
    query_status: str = "",
    extra_info: dict[str, Any] | None = None,
    config_path: str | os.PathLike | None = None,
    journal_path: str | os.PathLike | None = None,
    design_tree_dir: str | os.PathLike | None = None,
    update_dir: str | os.PathLike | None = None,
    auto_confirm_log: str | os.PathLike | None = None,
) -> dict[str, Any]:
    """Export a sanitized ZIP bundle containing logs, config, journal, and caches."""
    dest = Path(output_zip_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)

    cfg_file = Path(config_path if config_path is not None else config.CONFIG_PATH)
    journal_file = Path(
        journal_path if journal_path is not None else journal.default_path()
    )
    tree_dir = Path(
        design_tree_dir
        if design_tree_dir is not None
        else design_tree.default_design_tree_root()
    )
    upd_dir = Path(update_dir) if update_dir is not None else journal_file.parent

    helper_path = (
        Path(__file__).resolve().parent / "caxa" / "caxa_helper" / "caxa_helper.exe"
    )
    helper_info: dict[str, Any] = {"exists": helper_path.is_file()}
    if helper_path.is_file():
        try:
            helper_info["size"] = helper_path.stat().st_size
            helper_info["sha256"] = _file_sha256(helper_path)
        except OSError as exc:
            helper_info["error"] = str(exc)

    env_payload: dict[str, Any] = {
        "app_version": __version__,
        "created_at_local": datetime.now().isoformat(timespec="seconds"),
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python_version": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable_dir": str(Path(sys.executable).resolve().parent),
        "packages": {
            "PySide6-Essentials": _package_version("PySide6-Essentials"),
            "PySide6": _package_version("PySide6"),
            "pypdfium2": _package_version("pypdfium2"),
        },
        "helper": helper_info,
        "fixture_mode": query_service.fixture_root() is not None,
        "query_status": str(query_status or ""),
        "extra_info": sanitize_config_dict(extra_info or {}),
    }

    included: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    def add_bytes(archive: zipfile.ZipFile, arcname: str, data: bytes) -> None:
        archive.writestr(arcname, data)
        included.append({"path": arcname, "size": len(data)})

    def add_json(archive: zipfile.ZipFile, arcname: str, obj: Any) -> None:
        payload = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode(
            "utf-8"
        )
        add_bytes(archive, arcname, payload)

    fd, tmp_zip = tempfile.mkstemp(
        prefix=".diag-",
        suffix=".zip",
        dir=str(dest.parent),
    )
    os.close(fd)
    try:
        with tempfile.TemporaryDirectory(prefix="caxa_diag_") as stage_dir_raw:
            stage_dir = Path(stage_dir_raw)
            with zipfile.ZipFile(
                tmp_zip, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                add_json(archive, "environment.json", env_payload)

                if cfg_file.is_file():
                    try:
                        loaded_cfg = json.loads(
                            cfg_file.read_text(encoding="utf-8")
                        )
                        add_json(
                            archive,
                            "config_sanitized.json",
                            sanitize_config_dict(loaded_cfg),
                        )
                    except Exception as exc:
                        skipped.append(
                            {
                                "item": "config_sanitized.json",
                                "reason": "%s: %s" % (type(exc).__name__, exc),
                            }
                        )
                else:
                    skipped.append(
                        {"item": "config_sanitized.json", "reason": "file not found"}
                    )

                if journal_file.is_file():
                    snap_journal = stage_dir / "journal.sqlite3"
                    try:
                        _backup_sqlite(journal_file, snap_journal)
                        archive.write(
                            snap_journal, arcname="journal/journal.sqlite3"
                        )
                        included.append(
                            {
                                "path": "journal/journal.sqlite3",
                                "size": snap_journal.stat().st_size,
                            }
                        )
                        add_json(
                            archive,
                            "journal/recent_tasks_summary.json",
                            _summarize_journal(snap_journal),
                        )
                    except Exception as exc:
                        skipped.append(
                            {
                                "item": "journal/journal.sqlite3",
                                "reason": "%s: %s" % (type(exc).__name__, exc),
                            }
                        )
                else:
                    skipped.append(
                        {"item": "journal/journal.sqlite3", "reason": "file not found"}
                    )

                if upd_dir.is_dir():
                    state_file = upd_dir / "update_state.json"
                    if state_file.is_file():
                        try:
                            state_obj = json.loads(
                                state_file.read_text(encoding="utf-8")
                            )
                            add_json(
                                archive,
                                "logs/update_state.json",
                                sanitize_config_dict(state_obj),
                            )
                        except Exception as exc:
                            skipped.append(
                                {
                                    "item": "logs/update_state.json",
                                    "reason": "%s: %s"
                                    % (type(exc).__name__, exc),
                                }
                            )
                    for log_file in sorted(upd_dir.glob("*.log")):
                        try:
                            data, truncated = _read_capped_bytes(log_file)
                            arcname = "logs/%s" % log_file.name
                            add_bytes(archive, arcname, data)
                            if truncated:
                                skipped.append(
                                    {
                                        "item": arcname,
                                        "reason": "truncated to last %d bytes"
                                        % _MAX_LOG_BYTES,
                                    }
                                )
                        except Exception as exc:
                            skipped.append(
                                {
                                    "item": "logs/%s" % log_file.name,
                                    "reason": "%s: %s"
                                    % (type(exc).__name__, exc),
                                }
                            )

                confirm_log = Path(
                    auto_confirm_log
                    if auto_confirm_log is not None
                    else Path(tempfile.gettempdir()) / "caxa_autoconfirmer.log"
                )
                if confirm_log.is_file():
                    try:
                        data, truncated = _read_capped_bytes(confirm_log)
                        arcname = "logs/caxa_autoconfirmer.log"
                        add_bytes(archive, arcname, data)
                        if truncated:
                            skipped.append(
                                {
                                    "item": arcname,
                                    "reason": "truncated to last %d bytes"
                                    % _MAX_LOG_BYTES,
                                }
                            )
                    except Exception as exc:
                        skipped.append(
                            {
                                "item": "logs/caxa_autoconfirmer.log",
                                "reason": "%s: %s"
                                % (type(exc).__name__, exc),
                            }
                        )
                else:
                    skipped.append(
                        {
                            "item": "logs/caxa_autoconfirmer.log",
                            "reason": "file not found",
                        }
                    )

                ui_log_text = str(ui_upload_log or "").strip()
                if ui_log_text:
                    ui_log_bytes = (ui_log_text + "\n").encode("utf-8")
                    if len(ui_log_bytes) > _MAX_LOG_BYTES:
                        orig_len = len(ui_log_bytes)
                        tail = ui_log_bytes[-_MAX_LOG_BYTES:].decode(
                            "utf-8", errors="ignore"
                        ).encode("utf-8")
                        prefix = (
                            "[truncated to last %d bytes of %d bytes]\n"
                            % (_MAX_LOG_BYTES, orig_len)
                        ).encode("utf-8")
                        ui_log_bytes = prefix + tail
                        skipped.append(
                            {
                                "item": "logs/ui_upload_log.txt",
                                "reason": "truncated to last %d bytes"
                                % _MAX_LOG_BYTES,
                            }
                        )
                    add_bytes(
                        archive,
                        "logs/ui_upload_log.txt",
                        ui_log_bytes,
                    )

                if tree_dir.is_dir():
                    for db_path in sorted(tree_dir.glob("*.sqlite3")):
                        arcname = "design_tree/%s" % db_path.name
                        try:
                            db_size = db_path.stat().st_size
                            wal_path = db_path.with_name(db_path.name + "-wal")
                            if wal_path.is_file():
                                db_size += wal_path.stat().st_size
                            if db_size > _MAX_DESIGN_TREE_DB_BYTES:
                                skipped.append(
                                    {
                                        "item": arcname,
                                        "reason": "size %d exceeds 50 MB limit"
                                        % db_size,
                                    }
                                )
                                continue
                            snap_db = stage_dir / db_path.name
                            _backup_sqlite(db_path, snap_db)
                            archive.write(snap_db, arcname=arcname)
                            included.append(
                                {
                                    "path": arcname,
                                    "size": snap_db.stat().st_size,
                                }
                            )
                        except Exception as exc:
                            skipped.append(
                                {
                                    "item": arcname,
                                    "reason": "%s: %s"
                                    % (type(exc).__name__, exc),
                                }
                            )

                total_bytes = sum(int(entry["size"]) for entry in included)
                add_json(
                    archive,
                    "manifest.json",
                    {
                        "included": included,
                        "skipped": skipped,
                        "total_bytes": total_bytes,
                    },
                )
        os.replace(tmp_zip, dest)
    except Exception:
        try:
            os.remove(tmp_zip)
        except OSError:
            pass
        raise

    return {
        "zip_path": str(dest),
        "included": included,
        "skipped": skipped,
        "total_bytes": sum(int(entry["size"]) for entry in included),
    }

"""Tests for sanitized diagnostic bundle export."""

from __future__ import annotations

import json
import os
import sqlite3
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import _support  # noqa: F401
import design_tree
import diagnostics
import journal as journal_module


class DiagnosticsTests(unittest.TestCase):
    def test_sanitize_config_dict_redacts_all_secrets(self):
        raw = {
            "caxa_server_ip": "192.168.1.10",
            "caxa_server_port": 8900,
            "caxa_user": "engineer",
            "caxa_password_enc": "DPAPI_BLOB_ABC",
            "query_caxa_password_enc": "",
            "nested": {
                "api_token": "secret-token-123",
                "auth_header": "Bearer xyz",
                "normal_flag": True,
            },
        }
        cleaned = diagnostics.sanitize_config_dict(raw)
        self.assertEqual(cleaned["caxa_server_ip"], "192.168.1.10")
        self.assertEqual(cleaned["caxa_user"], "engineer")
        self.assertEqual(cleaned["caxa_password_enc"], "<REDACTED>")
        self.assertEqual(cleaned["query_caxa_password_enc"], "")
        self.assertEqual(cleaned["nested"]["api_token"], "<REDACTED>")
        self.assertEqual(cleaned["nested"]["auth_header"], "<REDACTED>")
        self.assertTrue(cleaned["nested"]["normal_flag"])
        self.assertEqual(raw["caxa_password_enc"], "DPAPI_BLOB_ABC")

    def test_export_diagnostic_bundle_collects_sqlite_logs_and_redacts_config(self):
        with _support.temp_dir("diag_") as root:
            root_path = Path(root)
            cfg_path = root_path / "config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "caxa_server_ip": "10.0.0.5",
                        "caxa_user": "alice",
                        "caxa_password_enc": "TOP_SECRET_ENC_BLOB",
                        "query_caxa_password_enc": "QUERY_SECRET",
                        "design_tree_sort_mode": "ascii_asc",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            upd_dir = root_path / "caxa_upload_journal"
            upd_dir.mkdir(parents=True, exist_ok=True)
            j_path = upd_dir / "journal.sqlite3"
            j = journal_module.TaskJournal(str(j_path))
            try:
                task = j.create_task(
                    digest="abc",
                    server="10.0.0.5",
                    port=8900,
                    user="alice",
                    bundle_path="bundle.pdf",
                )
                task_id = task["task_id"]
                j.record_operation(
                    task_id,
                    "upload",
                    "01.001",
                    status=journal_module.OP_PENDING,
                    item_code="01.001",
                    error="simulated error",
                )
            finally:
                j.close()

            (upd_dir / "update_error.log").write_text(
                "2026-12-01 update ok\n", encoding="utf-8"
            )
            (upd_dir / "update_state.json").write_text(
                json.dumps({"last_check_success": True, "auth_token": "tok"}),
                encoding="utf-8",
            )
            auto_confirm_log = root_path / "caxa_autoconfirmer.log"
            auto_confirm_log.write_text(
                "2026-12-04 16:24:45 duplicate dialog inactive\n",
                encoding="utf-8",
            )

            tree_dir = root_path / "design_tree"
            cache = design_tree.DesignTreeCache(
                tree_dir / "sample.sqlite3",
                account_key="10.0.0.5|8900|alice",
            )
            cache.replace_skeleton(
                [{"object_id": 1, "name": "Cat", "path": "Cat"}],
                [],
            )

            out_zip = root_path / "out" / "diag_bundle.zip"
            res = diagnostics.export_diagnostic_bundle(
                out_zip,
                ui_upload_log="upload line 1\nupload line 2",
                query_status="就绪",
                config_path=cfg_path,
                journal_path=j_path,
                design_tree_dir=tree_dir,
                update_dir=upd_dir,
                auto_confirm_log=auto_confirm_log,
            )
            self.assertTrue(out_zip.is_file())
            self.assertGreater(len(res["included"]), 5)

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("environment.json", names)
                self.assertIn("config_sanitized.json", names)
                self.assertIn("journal/journal.sqlite3", names)
                self.assertIn("journal/recent_tasks_summary.json", names)
                self.assertIn("logs/update_error.log", names)
                self.assertIn("logs/update_state.json", names)
                self.assertIn("logs/ui_upload_log.txt", names)
                self.assertIn("logs/caxa_autoconfirmer.log", names)
                self.assertIn("design_tree/sample.sqlite3", names)
                self.assertIn("manifest.json", names)

                cfg_text = zf.read("config_sanitized.json").decode("utf-8")
                self.assertNotIn("TOP_SECRET_ENC_BLOB", cfg_text)
                self.assertNotIn("QUERY_SECRET", cfg_text)
                cfg_obj = json.loads(cfg_text)
                self.assertEqual(cfg_obj["caxa_password_enc"], "<REDACTED>")
                self.assertEqual(cfg_obj["query_caxa_password_enc"], "<REDACTED>")

                upd_state = json.loads(
                    zf.read("logs/update_state.json").decode("utf-8")
                )
                self.assertEqual(upd_state["auth_token"], "<REDACTED>")

                j_summary = json.loads(
                    zf.read("journal/recent_tasks_summary.json").decode("utf-8")
                )
                self.assertEqual(j_summary["tasks"][0]["task_id"], task_id)
                self.assertEqual(
                    j_summary["pending_or_failed_operations"][0]["status"],
                    journal_module.OP_PENDING,
                )

                # Verify backed-up SQLite files are readable standalone copies
                extracted_tree = root_path / "extracted_tree.sqlite3"
                extracted_tree.write_bytes(zf.read("design_tree/sample.sqlite3"))
                conn = sqlite3.connect(str(extracted_tree))
                try:
                    cnt = conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
                    self.assertGreaterEqual(cnt, 2)
                finally:
                    conn.close()

    def test_backup_sqlite_fallback_and_log_and_wal_size_caps(self):
        with _support.temp_dir("diag_caps_") as root:
            root_path = Path(root)
            cfg_path = root_path / "config.json"
            cfg_path.write_text("{}", encoding="utf-8")
            j_path = root_path / "journal.sqlite3"
            j = journal_module.TaskJournal(str(j_path))
            j.close()

            tree_dir = root_path / "design_tree"
            tree_dir.mkdir(parents=True, exist_ok=True)
            big_db = tree_dir / "big_wal.sqlite3"
            conn = sqlite3.connect(str(big_db))
            conn.execute("CREATE TABLE t(x INT)")
            conn.commit()
            conn.close()
            # Simulate a huge WAL file exceeding the 50 MB threshold
            wal_file = tree_dir / "big_wal.sqlite3-wal"
            with wal_file.open("wb") as fh:
                fh.seek(diagnostics._MAX_DESIGN_TREE_DB_BYTES + 1024)
                fh.write(b"\x00")

            huge_ui_log = "A" * (diagnostics._MAX_LOG_BYTES + 2048)
            out_zip = root_path / "diag_caps.zip"
            res = diagnostics.export_diagnostic_bundle(
                out_zip,
                ui_upload_log=huge_ui_log,
                config_path=cfg_path,
                journal_path=j_path,
                design_tree_dir=tree_dir,
                update_dir=root_path,
            )
            skipped_items = {item["item"] for item in res["skipped"]}
            self.assertIn("design_tree/big_wal.sqlite3", skipped_items)
            self.assertIn("logs/ui_upload_log.txt", skipped_items)
            with zipfile.ZipFile(out_zip, "r") as zf:
                ui_bytes = zf.read("logs/ui_upload_log.txt")
                self.assertIn(b"[truncated to last", ui_bytes)
                self.assertLessEqual(
                    len(ui_bytes), diagnostics._MAX_LOG_BYTES + 128
                )

            # Verify _backup_sqlite falls back when URI backup raises sqlite3.Error
            snap_dst = root_path / "snap.sqlite3"
            real_connect = sqlite3.connect

            def flaky_connect(target, *args, **kwargs):
                if kwargs.get("uri"):
                    class FailingRoConn:
                        def backup(self, _dst):
                            raise sqlite3.OperationalError("attempt to write a readonly database")
                        def close(self):
                            pass
                    return FailingRoConn()
                return real_connect(target, *args, **kwargs)

            with patch.object(sqlite3, "connect", side_effect=flaky_connect):
                diagnostics._backup_sqlite(j_path, snap_dst)
            self.assertTrue(snap_dst.is_file())


if __name__ == "__main__":
    unittest.main()

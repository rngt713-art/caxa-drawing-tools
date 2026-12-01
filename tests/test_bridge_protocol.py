import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

import _support  # noqa: F401
from caxa import bridge as bridge_module
from caxa.bridge import CaxaBridge, CaxaError


class BridgeProtocolTests(unittest.TestCase):
    def bridge_with_replies(self, *replies):
        bridge = CaxaBridge()
        bridge._ensure_ready = Mock()
        bridge._send_raw = Mock()
        bridge._readline = Mock(side_effect=replies)
        bridge._drop_process = Mock()
        return bridge

    def test_stderr_is_drained_and_tail_is_bounded(self):
        bridge = CaxaBridge()
        stream = io.StringIO("first line\nsecond line\nthird line\n")
        bridge._drain_stderr(SimpleNamespace(stderr=stream))
        self.assertEqual(
            bridge.stderr_tail(2),
            "second line\nthird line",
        )

    def test_lost_reply_does_not_replay_writes_or_unknown_commands(self):
        for name in ("unlink_product_part", "unlink_part_relation", "future_command"):
            with self.subTest(name=name):
                bridge = self.bridge_with_replies(None, '{"ok":true}')
                command = {"cmd": name}

                with self.assertRaises(CaxaError) as caught:
                    bridge.call(command)

                self.assertTrue(caught.exception.response_lost)
                bridge._send_raw.assert_called_once_with(command)
                bridge._drop_process.assert_called_once_with()

    def test_lost_reply_replays_known_reads_once(self):
        for name in ("query_parts", "find", "list_products"):
            with self.subTest(name=name):
                bridge = self.bridge_with_replies(None, '{"ok":true,"items":[]}')
                command = {"cmd": name}

                self.assertEqual(bridge.call(command), {"ok": True, "items": []})

                self.assertEqual(bridge._send_raw.call_args_list, [call(command)] * 2)
                self.assertEqual(bridge._ensure_ready.call_count, 2)
                bridge._drop_process.assert_called_once_with()

    def test_lost_reply_replays_auto_confirm_through_wrapper(self):
        bridge = self.bridge_with_replies(None, '{"ok":true,"enabled":true}')

        self.assertTrue(bridge.set_auto_confirm(True, mode="append_iteration")["enabled"])

        command = {
            "cmd": "set_auto_confirm",
            "enabled": True,
            "mode": "append_iteration",
            "request_id": "",
            "target_name": "",
        }
        self.assertEqual(bridge._send_raw.call_args_list, [call(command)] * 2)
        bridge._drop_process.assert_called_once_with()

    def test_product_folder_index_is_idempotent_read_command(self):
        self.assertIn("product_folder_index", bridge_module.READ_COMMANDS)

    def test_drawing_query_download_and_workflow_commands_are_idempotent_reads(self):
        for name in (
            "query_part_navigation",
            "query_part_documents",
            "download_document_version",
            "drawing_workflows",
            "find_products_by_part",
        ):
            with self.subTest(name=name):
                self.assertIn(name, bridge_module.READ_COMMANDS)

    def test_stop_closes_pipes_and_waits_for_logout(self):
        proc = SimpleNamespace(
            stdin=Mock(),
            stdout=Mock(),
            stderr=Mock(),
            poll=Mock(side_effect=[None, 0, 0, 0]),
            wait=Mock(return_value=0),
            terminate=Mock(),
            kill=Mock(),
        )
        bridge = CaxaBridge()
        bridge._proc = proc
        bridge._logged_in = True

        bridge.stop()

        proc.stdin.write.assert_called_once_with('{"cmd":"logout"}\n')
        proc.stdin.flush.assert_called_once_with()
        proc.stdin.close.assert_called_once_with()
        proc.wait.assert_called_once_with(timeout=2.0)
        proc.terminate.assert_not_called()
        proc.stdout.close.assert_called_once_with()
        proc.stderr.close.assert_called_once_with()

    def test_abort_during_read_does_not_retry_or_spawn_orphan(self):
        bridge = CaxaBridge()
        bridge._spawn = Mock()
        bridge._drop_process = Mock()
        bridge._login_params = {"cmd": "login"}
        bridge._logged_in = True
        proc = SimpleNamespace(
            stdin=Mock(),
            stdout=Mock(),
            stderr=Mock(),
            poll=Mock(return_value=None),
            terminate=Mock(),
            kill=Mock(),
            wait=Mock(return_value=0),
        )
        bridge._proc = proc
        bridge._send_raw = Mock()

        def abort_on_read(_timeout):
            bridge.abort()
            return None

        bridge._readline = Mock(side_effect=abort_on_read)

        with self.assertRaises(CaxaError) as caught:
            bridge.call({"cmd": "search_parts_sql", "keyword": "01"})

        self.assertTrue(caught.exception.cancelled)
        bridge._send_raw.assert_called_once()
        bridge._spawn.assert_not_called()

    def test_timed_out_read_does_not_double_retry(self):
        bridge = self.bridge_with_replies(
            CaxaError("timed out", stage="read", timed_out=True),
            '{"ok":true,"items":[]}',
        )

        with self.assertRaises(CaxaError) as caught:
            bridge.call({"cmd": "query_parts", "keyword": "01"})

        self.assertTrue(caught.exception.timed_out)
        bridge._send_raw.assert_called_once()


if __name__ == "__main__":
    unittest.main()

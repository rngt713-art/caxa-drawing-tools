import io
import json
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

    def test_transient_event_propagation_error_retries_known_read_once(self):
        bridge = self.bridge_with_replies(
            '{"ok":false,"error":"行为传播执行被终止"}',
            '{"ok":true,"items":[]}',
        )
        command = {"cmd": "query_part_navigation", "identity": "01"}

        self.assertEqual(bridge.call(command), {"ok": True, "items": []})

        self.assertEqual(
            bridge._send_raw.call_args_list,
            [call(command), call(command)],
        )
        self.assertEqual(bridge._ensure_ready.call_count, 2)
        bridge._drop_process.assert_called_once_with()

    def test_transient_event_propagation_error_does_not_retry_write(self):
        bridge = self.bridge_with_replies(
            '{"ok":false,"error":"行为传播执行被终止"}',
            '{"ok":true}',
        )
        command = {"cmd": "unlink_part_relation"}

        with self.assertRaises(CaxaError) as caught:
            bridge.call(command)

        self.assertEqual(str(caught.exception), "行为传播执行被终止")
        bridge._send_raw.assert_called_once_with(command)
        bridge._drop_process.assert_not_called()

    def test_permanent_read_error_is_not_retried(self):
        bridge = self.bridge_with_replies(
            '{"ok":false,"error":"part not found: 42"}',
            '{"ok":true}',
        )
        command = {"cmd": "query_part_navigation", "identity": "01"}

        with self.assertRaises(CaxaError) as caught:
            bridge.call(command)

        self.assertEqual(str(caught.exception), "part not found: 42")
        bridge._send_raw.assert_called_once_with(command)
        bridge._drop_process.assert_not_called()

    def test_lost_reply_replays_auto_confirm_through_wrapper(self):
        bridge = self.bridge_with_replies(None, '{"ok":true,"enabled":true}')
        bridge._allow_helper_foreground = Mock()

        self.assertTrue(bridge.set_auto_confirm(True, mode="append_iteration")["enabled"])

        command = {
            "cmd": "set_auto_confirm",
            "enabled": True,
            "mode": "append_iteration",
            "request_id": "",
            "target_name": "",
            "allow_duplicate_append": True,
        }
        self.assertEqual(bridge._send_raw.call_args_list, [call(command)] * 2)
        bridge._drop_process.assert_called_once_with()
        bridge._allow_helper_foreground.assert_called_once_with()

    def test_set_auto_confirm_can_disallow_duplicate_append(self):
        bridge = self.bridge_with_replies('{"ok":true,"enabled":true,"allow_duplicate_append":false}')
        bridge._allow_helper_foreground = Mock()

        resp = bridge.set_auto_confirm(
            True,
            mode="append_iteration",
            request_id="req-1",
            target_name="P03.TEST.pdf",
            allow_duplicate_append=False,
        )

        self.assertFalse(resp["allow_duplicate_append"])
        bridge._send_raw.assert_called_once_with(
            {
                "cmd": "set_auto_confirm",
                "enabled": True,
                "mode": "append_iteration",
                "request_id": "req-1",
                "target_name": "P03.TEST.pdf",
                "allow_duplicate_append": False,
            }
        )

    def test_product_folder_index_is_idempotent_read_command(self):
        self.assertIn("product_folder_index", bridge_module.READ_COMMANDS)

    def test_drawing_query_download_and_workflow_commands_are_idempotent_reads(self):
        for name in (
            "part_basic_by_id",
            "query_part_navigation",
            "query_part_documents",
            "download_document_version",
            "drawing_workflows",
            "find_part_relation",
            "find_products_by_part",
            "part_parents_sql",
            "product_root_parts_sql",
        ):
            with self.subTest(name=name):
                self.assertIn(name, bridge_module.READ_COMMANDS)

    def test_session_generation_increments_on_login_and_transient_read_restart(self):
        class SimBridge(CaxaBridge):
            def __init__(self):
                super().__init__()
                self.sent = []
                self.replies = []

            def _spawn(self):
                self._proc = SimpleNamespace(
                    stdin=Mock(),
                    stdout=Mock(),
                    stderr=Mock(),
                    poll=lambda: None,
                    terminate=lambda: None,
                    kill=lambda: None,
                    wait=lambda timeout=0: 0,
                )
                self._logged_in = False

            def _send_raw(self, cmd):
                self.sent.append(cmd["cmd"])

            def _readline(self, timeout):
                return self.replies.pop(0)

        bridge = SimBridge()
        self.assertEqual(bridge.session_generation, 0)
        bridge.replies = ['{"ok":true,"logged_in":true}']
        bridge.login("127.0.0.1", 8900, "tester", "")
        self.assertEqual(bridge.session_generation, 1)

        bridge.replies = [
            '{"ok":false,"error":"行为传播执行被终止"}',
            '{"ok":true,"logged_in":true}',
            '{"ok":true,"part_id":42}',
        ]
        resp = bridge.call({"cmd": "part_basic_by_id", "part_id": 42})
        self.assertEqual(resp["part_id"], 42)
        self.assertEqual(bridge.session_generation, 2)
        self.assertEqual(
            bridge.sent,
            ["login", "part_basic_by_id", "login", "part_basic_by_id"],
        )

        # Write error must not retry or bump session_generation.
        bridge.replies = ['{"ok":false,"error":"行为传播执行被终止"}']
        with self.assertRaises(CaxaError):
            bridge.call({"cmd": "unlink_part_relation"})
        self.assertEqual(bridge.session_generation, 2)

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

    def test_abort_before_login_spawn_does_not_spawn_orphan(self):
        bridge = CaxaBridge()
        bridge._spawn = Mock()
        bridge._drop_process = Mock()
        bridge._login_params = {"cmd": "login"}
        bridge._generation = 1

        def abort_on_alive():
            bridge.abort()
            return False

        bridge._alive = Mock(side_effect=abort_on_alive)

        with self.assertRaises(CaxaError) as caught:
            bridge._login_locked(expected_gen=1)

        self.assertTrue(caught.exception.cancelled)
        bridge._spawn.assert_not_called()

    def test_abort_closing_stdin_wraps_value_error_as_cancelled(self):
        bridge = CaxaBridge()
        bridge._ensure_ready = Mock()
        bridge._drop_process = Mock()

        def closed_pipe(_cmd):
            bridge.abort()
            raise ValueError("I/O operation on closed file")

        bridge._send_raw = Mock(side_effect=closed_pipe)

        with self.assertRaises(CaxaError) as caught:
            bridge.call({"cmd": "query_parts", "keyword": "01"})

        self.assertTrue(caught.exception.cancelled)
        self.assertTrue(caught.exception.as_dict()["cancelled"])

    def test_abort_during_com_registration_marks_cancelled(self):
        bridge = CaxaBridge()
        bridge._alive = Mock(return_value=True)
        bridge._drop_process = Mock()

        def abort_on_send(_cmd):
            bridge.abort()
            raise ValueError("closed")

        bridge._send_raw = Mock(side_effect=abort_on_send)

        with self.assertRaises(CaxaError) as caught:
            bridge.ensure_plm_com_registration()

        self.assertTrue(caught.exception.cancelled)

    def test_force_registration_sends_force_flag_to_helper(self):
        bridge = CaxaBridge()
        bridge._alive = Mock(return_value=True)
        bridge._send_raw = Mock()
        bridge._readline = Mock(
            return_value=json.dumps(
                {
                    "ok": True,
                    "plm_com": {
                        "registered": True,
                        "registration_attempted": True,
                    },
                }
            )
        )

        result = bridge.ensure_plm_com_registration(force=True)

        self.assertTrue(result["plm_com"]["registration_attempted"])
        bridge._send_raw.assert_called_once_with(
            {"cmd": "ensure_plm_com_registered", "force": True}
        )

    def test_empty_password_auth_failure_explains_reentry_requirement(self):
        bridge = CaxaBridge()
        bridge._alive = Mock(return_value=True)
        bridge._send_raw = Mock()
        bridge._readline = Mock(
            return_value=json.dumps(
                {
                    "ok": False,
                    "logged_in": False,
                    "error": "login failed: 登陆失败,用户名或密码不正确",
                    "stage": "login",
                }
            )
        )

        with self.assertRaises(CaxaError) as caught:
            bridge.login("192.168.1.28", 8900, "tester", "")

        self.assertIn("空密码", str(caught.exception))
        self.assertIn("重新输入", str(caught.exception))

    def test_readline_rejects_nonpositive_timeout_and_formats_subsecond(self):
        bridge = CaxaBridge()
        with self.assertRaises(CaxaError):
            bridge._readline(0)
        with self.assertRaises(CaxaError):
            bridge._readline(-1)

        class HangingStdout:
            def readline(self):
                import time
                time.sleep(0.5)
                return ""

        bridge._proc = SimpleNamespace(stdout=HangingStdout(), poll=lambda: 0)
        bridge._drop_process = Mock()
        with self.assertRaises(CaxaError) as caught:
            bridge._readline(0.05)
        self.assertTrue(caught.exception.timed_out)
        self.assertIn("0.05s", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

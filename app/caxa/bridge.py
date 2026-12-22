"""Python side of the CAXA helper process.

Rules encoded here:

* a helper process that was just started has no session - every new process is
  logged in before it receives a business command;
* process handle and login state are managed under one lock;
* helper errors keep their structure (``stage``, ``detail``,
  ``created_process_instance_id``, ``partial``), so a workflow that was created
  and then failed halfway is visible instead of being reduced to a string;
* non-idempotent writes are never retried blindly: a timeout or a lost reply
  raises an error marked ``response_lost`` so the caller can mark the operation
  "待核实" instead of replaying it; unknown commands use the same policy.
"""

from __future__ import annotations

import collections
import ctypes
import json
import os
import queue
import subprocess
import threading

HELPER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "caxa_helper", "caxa_helper.exe")

#: Helper queries that can be safely replayed after a lost response.
READ_COMMANDS = frozenset(
    {
        "class_attributes",
        "class_info",
        "drawing_history",
        "drawing_workflows",
        "download_document_version",
        "dump_product",
        "dump_product_by_id",
        "dump_tree",
        "dump_windows",
        "find",
        "find_part",
        "find_part_in_product",
        "find_part_relation",
        "find_product",
        "find_product_by_part",
        "find_products_by_part",
        "find_product_folder",
        "find_product_in_folder",
        "list_products",
        "part_basic_by_id",
        "part_drawings",
        "part_children",
        "part_children_page",
        "part_children_sql",
        "part_parents_sql",
        "part_info",
        "product_folder_index",
        "product_folder_paths",
        "products_in_folder",
        "product_root_parts",
        "product_root_parts_sql",
        "product_root_part",
        "query_links",
        "query_objects",
        "query_parts",
        "search_parts_sql",
        "query_part_documents",
        "query_part_navigation",
        "query_product",
        "related_objects",
        "wf_dal_probe",
        "workflow_info",
    }
)

# CAXA 2011 EAP occasionally terminates a valid read with this event-propagation
# error. A fresh helper session succeeds on retry; ordinary business errors must
# keep their single-attempt behavior.
TRANSIENT_READ_ERROR_MARKERS = (
    "行为传播执行被终止",
)


class CaxaError(Exception):
    """Structured helper/CAXA failure."""

    def __init__(
        self,
        message: str,
        *,
        stage: str | None = None,
        detail: str | None = None,
        created_process_instance_id: int | None = None,
        response_lost: bool = False,
        timed_out: bool = False,
        partial: bool = False,
        cancelled: bool = False,
        result: dict | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.detail = detail
        self.created_process_instance_id = created_process_instance_id
        self.response_lost = bool(response_lost)
        self.timed_out = bool(timed_out)
        self.partial = bool(partial)
        self.cancelled = bool(cancelled)
        self.result = result or {}

    @property
    def uncertain(self) -> bool:
        """True when the write may have happened but cannot be confirmed."""
        return (
            self.response_lost
            or self.timed_out
            or bool(self.result.get("uncertain"))
        )

    def as_dict(self) -> dict:
        """Structured error for logs/journal; never contains credentials."""
        return {
            "message": self.message,
            "stage": self.stage,
            "detail": self.detail,
            "created_process_instance_id": self.created_process_instance_id,
            "response_lost": self.response_lost,
            "timed_out": self.timed_out,
            "partial": self.partial,
            "cancelled": self.cancelled,
            "uncertain": self.uncertain,
            "result": self.result,
        }


class CaxaBridge:
    def __init__(self, helper_path: str = HELPER_PATH):
        self.helper_path = helper_path
        self._proc = None
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._login_params: dict | None = None
        self._logged_in = False
        self._user = ""
        self._generation = 0
        self._session_generation = 0
        self._aborted = False
        self._stderr_lines = collections.deque(maxlen=300)
        self._stderr_lock = threading.Lock()

    @property
    def session_generation(self) -> int:
        with self._state_lock:
            return int(self._session_generation)

    # ---------- process management (call with the lock held) ----------
    def _is_cancelled(self, expected_gen: int | None = None) -> bool:
        with self._state_lock:
            if self._aborted:
                return True
            if expected_gen is not None and self._generation != expected_gen:
                return True
            return False

    def _raise_if_cancelled(self, stage: str, expected_gen: int | None = None):
        if self._is_cancelled(expected_gen):
            self._drop_process()
            raise CaxaError("CAXA 调用已取消", stage=stage, cancelled=True)

    def _spawn(self):
        with self._stderr_lock:
            self._stderr_lines.clear()
        proc = subprocess.Popen(
            [self.helper_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        with self._state_lock:
            self._proc = proc
            self._logged_in = False
        threading.Thread(
            target=self._drain_stderr,
            args=(proc,),
            name="caxa-helper-stderr",
            daemon=True,
        ).start()

    def _drain_stderr(self, proc):
        stream = getattr(proc, "stderr", None)
        if stream is None:
            return
        try:
            for line in stream:
                text = str(line).rstrip()
                if not text:
                    continue
                with self._stderr_lock:
                    self._stderr_lines.append(text)
        except Exception as exc:
            with self._stderr_lock:
                self._stderr_lines.append(
                    "stderr reader stopped: %s: %s"
                    % (type(exc).__name__, exc)
                )

    def stderr_tail(self, limit: int = 80) -> str:
        with self._stderr_lock:
            lines = list(self._stderr_lines)[-max(1, int(limit)):]
        return "\n".join(lines)

    def start(self):
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._spawn()

    def _alive(self) -> bool:
        with self._state_lock:
            proc = self._proc
        return proc is not None and proc.poll() is None

    def _close_proc(self, proc, *, graceful_wait: float = 0.0):
        if proc is None:
            return
        try:
            stdin = getattr(proc, "stdin", None)
            if stdin is not None:
                stdin.close()
        except Exception:
            pass
        try:
            if graceful_wait > 0 and proc.poll() is None:
                try:
                    proc.wait(timeout=graceful_wait)
                except Exception:
                    pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        finally:
            for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def _drop_process(self):
        with self._state_lock:
            proc = self._proc
            self._proc = None
            self._logged_in = False
        self._close_proc(proc, graceful_wait=0.0)

    def stop(self):
        with self._lock:
            with self._state_lock:
                proc = self._proc
                self._proc = None
                self._logged_in = False
                self._login_params = None
            if proc is not None:
                try:
                    if getattr(proc, "stdin", None) is not None:
                        proc.stdin.write('{"cmd":"logout"}\n')
                        proc.stdin.flush()
                except Exception:
                    pass
                self._close_proc(proc, graceful_wait=2.0)

    def abort(self):
        """Terminate an in-flight helper call without waiting for its lock."""
        with self._state_lock:
            self._generation += 1
            self._aborted = True
            proc = self._proc
            self._proc = None
            self._logged_in = False
            self._login_params = None
            self._user = ""
        if proc is None:
            return
        try:
            stdin = getattr(proc, "stdin", None)
            if stdin is not None:
                stdin.close()
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
        threading.Thread(
            target=self._close_proc,
            args=(proc,),
            kwargs={"graceful_wait": 0.0},
            name="caxa-bridge-abort-close",
            daemon=True,
        ).start()

    # ---------- login ----------
    def login(
        self,
        server_ip: str,
        server_port: int,
        user: str,
        password: str,
        *,
        timeout: float = 120.0,
    ) -> dict:
        with self._lock:
            with self._state_lock:
                self._aborted = False
                self._generation += 1
                gen = self._generation
                self._login_params = {
                    "cmd": "login",
                    "server_ip": server_ip,
                    "server_port": int(server_port),
                    "user": user,
                    "password": password,
                }
                self._user = user
                self._logged_in = False
                self._login_timeout = float(timeout)
            return self._login_locked(expected_gen=gen)

    def _login_locked(self, expected_gen: int | None = None) -> dict:
        with self._state_lock:
            if expected_gen is None:
                expected_gen = self._generation
            params = self._login_params
        self._raise_if_cancelled("login", expected_gen)
        if not params:
            raise CaxaError("尚未提供登录参数", stage="login")
        if not self._alive():
            self._raise_if_cancelled("login", expected_gen)
            self._spawn()
            self._raise_if_cancelled("login", expected_gen)
        try:
            self._send_raw(params)
            line = self._readline(float(getattr(self, "_login_timeout", 120.0)))
        except CaxaError as exc:
            if self._is_cancelled(expected_gen):
                self._drop_process()
                raise CaxaError(
                    "CAXA 调用已取消",
                    stage="login",
                    detail=exc.detail,
                    cancelled=True,
                ) from exc
            with self._state_lock:
                self._logged_in = False
            raise CaxaError(
                "CAXA 助手登录无响应：%s" % exc,
                stage="login",
                detail=exc.detail,
                timed_out=exc.timed_out,
            ) from exc
        except (OSError, ValueError) as exc:
            self._drop_process()
            if self._is_cancelled(expected_gen):
                raise CaxaError(
                    "CAXA 调用已取消", stage="login", cancelled=True
                ) from exc
            raise CaxaError(
                "CAXA 助手登录通信失败：%s" % exc,
                stage="login",
                detail=self.stderr_tail(),
            ) from exc
        self._raise_if_cancelled("login", expected_gen)
        if line is None:
            self._drop_process()
            raise CaxaError("CAXA 助手登录无响应（进程已退出）", stage="login")
        try:
            resp = json.loads(line)
        except ValueError as exc:
            self._drop_process()
            raise CaxaError(
                "CAXA 助手登录返回无法解析", stage="login", detail=str(exc)
            ) from exc
        self._raise_if_cancelled("login", expected_gen)
        if not resp.get("ok") or resp.get("logged_in") is False:
            with self._state_lock:
                self._logged_in = False
            error_text = str(resp.get("error") or "登录失败")
            if (
                not str(params.get("password") or "")
                and (
                    "用户名或密码" in error_text
                    or "用户名或密碼" in error_text
                )
            ):
                error_text += (
                    "（本次发送的是空密码；请在连接配置中重新输入 CAXA "
                    "密码并保存）"
                )
            raise CaxaError(
                error_text,
                stage=resp.get("stage") or "login",
                detail=resp.get("detail"),
            )
        with self._state_lock:
            if self._aborted or self._generation != expected_gen:
                self._drop_process()
                raise CaxaError("CAXA 调用已取消", stage="login", cancelled=True)
            self._logged_in = True
            self._session_generation += 1
        return resp

    def ensure_plm_com_registration(
        self,
        *,
        timeout: float = 120.0,
        force: bool = False,
    ) -> dict:
        """Run local PlmComApi registration before a CAXA login.

        Registration is local and idempotent, so a timeout is safely retryable
        and must not mark a remote CAXA write as uncertain.
        """
        cmd = {
            "cmd": "ensure_plm_com_registered",
        }
        if force:
            cmd["force"] = True
        with self._lock:
            with self._state_lock:
                gen = self._generation
            self._raise_if_cancelled("plm_com_registration", gen)
            if not self._alive():
                self._raise_if_cancelled("plm_com_registration", gen)
                self._spawn()
                self._raise_if_cancelled("plm_com_registration", gen)
            try:
                self._send_raw(cmd)
                line = self._readline(timeout)
            except CaxaError as exc:
                self._drop_process()
                if self._is_cancelled(gen):
                    raise CaxaError(
                        "CAXA 调用已取消",
                        stage="plm_com_registration",
                        detail=exc.detail,
                        cancelled=True,
                    ) from exc
                raise CaxaError(
                    "CAXA 本机 COM 注册未完成：%s" % exc,
                    stage="plm_com_registration",
                    detail=exc.detail,
                ) from exc
            except (OSError, ValueError) as exc:
                self._drop_process()
                if self._is_cancelled(gen):
                    raise CaxaError(
                        "CAXA 调用已取消",
                        stage="plm_com_registration",
                        cancelled=True,
                    ) from exc
                raise CaxaError(
                    "CAXA 本机 COM 注册通信失败：%s" % exc,
                    stage="plm_com_registration",
                    detail=self.stderr_tail(),
                ) from exc
            self._raise_if_cancelled("plm_com_registration", gen)
            if line is None:
                self._drop_process()
                raise CaxaError(
                    "CAXA 本机 COM 注册无响应（助手进程可能已退出）",
                    stage="plm_com_registration",
                )
            try:
                resp = json.loads(line)
            except ValueError as exc:
                self._drop_process()
                raise CaxaError(
                    "CAXA 本机 COM 注册返回无法解析",
                    stage="plm_com_registration",
                    detail=str(exc),
                ) from exc
            self._raise_if_cancelled("plm_com_registration", gen)
            if not resp.get("ok"):
                raise self._helper_error(resp, cmd)
            return resp

    def ensure_logged_in(self):
        with self._lock:
            self._ensure_ready()

    def _ensure_ready(self):
        """Guarantee: alive process + completed login, before any business call."""
        with self._state_lock:
            aborted = self._aborted
            logged_in = self._logged_in
            has_params = bool(self._login_params)
            gen = self._generation
        if aborted:
            raise CaxaError("CAXA 调用已取消", stage="login", cancelled=True)
        if not logged_in and not has_params:
            raise CaxaError("CAXA 助手未登录", stage="login")
        if not self._alive():
            self._raise_if_cancelled("login", gen)
            self._spawn()
            self._raise_if_cancelled("login", gen)
        with self._state_lock:
            logged_in = self._logged_in
        if not logged_in:
            self._login_locked(expected_gen=gen)

    # ---------- command dispatch ----------
    def call(self, cmd: dict, timeout: float = 240.0, idempotent: bool | None = None) -> dict:
        if idempotent is None:
            idempotent = cmd.get("cmd") in READ_COMMANDS
        attempts = 2 if idempotent else 1
        stage = str(cmd.get("cmd") or "")
        with self._lock:
            with self._state_lock:
                gen = self._generation
            last_error = None
            for attempt in range(attempts):
                if self._is_cancelled(gen):
                    raise CaxaError("CAXA 调用已取消", stage=stage, cancelled=True)
                self._ensure_ready()
                self._raise_if_cancelled(stage, gen)
                try:
                    self._send_raw(cmd)
                    line = self._readline(timeout)
                except CaxaError as exc:
                    if self._is_cancelled(gen):
                        self._drop_process()
                        raise CaxaError(
                            "CAXA 调用已取消",
                            stage=stage,
                            detail=exc.detail,
                            cancelled=True,
                        ) from exc
                    last_error = exc
                    if idempotent and not exc.timed_out and attempt + 1 < attempts:
                        continue
                    raise CaxaError(
                        str(exc),
                        stage=stage,
                        detail=exc.detail,
                        timed_out=exc.timed_out,
                        response_lost=not idempotent,
                    ) from exc
                except (OSError, ValueError) as exc:
                    self._drop_process()
                    if self._is_cancelled(gen):
                        raise CaxaError(
                            "CAXA 调用已取消",
                            stage=stage,
                            cancelled=True,
                        ) from exc
                    if idempotent and attempt + 1 < attempts:
                        continue
                    raise CaxaError(
                        "CAXA 助手进程异常退出：%s" % exc,
                        stage=stage,
                        detail=self.stderr_tail(),
                        response_lost=not idempotent,
                    ) from exc
                if line is None:
                    self._drop_process()
                    if self._is_cancelled(gen):
                        raise CaxaError(
                            "CAXA 调用已取消",
                            stage=stage,
                            cancelled=True,
                        )
                    if idempotent and attempt + 1 < attempts:
                        continue
                    raise CaxaError(
                        "CAXA 助手进程无响应（可能已退出）",
                        stage=stage,
                        detail=self.stderr_tail(),
                        response_lost=not idempotent,
                    )
                if self._is_cancelled(gen):
                    self._drop_process()
                    raise CaxaError(
                        "CAXA 调用已取消",
                        stage=stage,
                        cancelled=True,
                    )
                try:
                    resp = json.loads(line)
                except ValueError as exc:
                    self._drop_process()
                    raise CaxaError(
                        "CAXA 助手返回内容无法解析",
                        stage=stage,
                        detail=self.stderr_tail(),
                        response_lost=not idempotent,
                    ) from exc
                if self._is_cancelled(gen):
                    self._drop_process()
                    raise CaxaError(
                        "CAXA 调用已取消",
                        stage=stage,
                        cancelled=True,
                    )
                if not resp.get("ok"):
                    helper_error = self._helper_error(resp, cmd)
                    if (
                        idempotent
                        and attempt + 1 < attempts
                        and self._is_transient_read_error(helper_error)
                    ):
                        self._drop_process()
                        continue
                    raise helper_error
                return resp
            raise last_error or CaxaError("CAXA 调用失败", stage=stage)

    @staticmethod
    def _is_transient_read_error(exc: CaxaError) -> bool:
        text = "\n".join(
            value
            for value in (str(exc), exc.detail or "")
            if value
        )
        return any(
            marker in text for marker in TRANSIENT_READ_ERROR_MARKERS
        )

    @staticmethod
    def _helper_error(resp: dict, cmd: dict) -> CaxaError:
        return CaxaError(
            resp.get("error") or "未知错误",
            stage=resp.get("stage") or str(cmd.get("cmd") or ""),
            detail=resp.get("detail"),
            created_process_instance_id=resp.get("created_process_instance_id"),
            partial=bool(resp.get("partial")),
            result=resp,
        )

    def _send_raw(self, cmd: dict):
        with self._state_lock:
            proc = self._proc
        stdin = getattr(proc, "stdin", None) if proc is not None else None
        if stdin is None:
            raise OSError("助手进程不可写")
        stdin.write(json.dumps(cmd, ensure_ascii=False) + "\n")
        stdin.flush()

    def _readline(self, timeout: float):
        timeout_val = float(timeout)
        if timeout_val <= 0:
            raise CaxaError("CAXA 调用超时时间无效：%s" % timeout)
        with self._state_lock:
            proc = self._proc
        if proc is None or proc.stdout is None:
            return None
        q: queue.Queue = queue.Queue()

        def reader():
            try:
                q.put(proc.stdout.readline())
            except Exception:
                q.put(None)

        threading.Thread(target=reader, daemon=True).start()
        try:
            line = q.get(timeout=timeout_val)
        except queue.Empty:
            self._drop_process()
            timeout_text = (
                ("%g" % timeout_val) if timeout_val < 1.0 else str(int(timeout_val))
            )
            raise CaxaError(
                "CAXA 调用超时（%ss），已终止助手进程" % timeout_text,
                detail=self.stderr_tail(),
                timed_out=True,
            )
        return line if line not in ("", None) else None

    def _allow_helper_foreground(self) -> None:
        """Grant the background helper process permission to raise CAXA dialogs."""
        if os.name != "nt":
            return
        with self._state_lock:
            proc = self._proc
        pid = int(getattr(proc, "pid", 0) or 0) if proc is not None else 0
        if pid <= 0:
            return
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(pid)
        except Exception:
            pass

    # ---------- convenience wrappers ----------
    def set_auto_confirm(
        self,
        enabled: bool,
        mode: str = "",
        request_id: str = "",
        target_name: str = "",
        allow_duplicate_append: bool = True,
    ) -> dict:
        # This setting only affects the helper process that receives it.
        resp = self.call(
            {
                "cmd": "set_auto_confirm",
                "enabled": bool(enabled),
                "mode": mode or "",
                "request_id": request_id or "",
                "target_name": target_name or "",
                "allow_duplicate_append": bool(allow_duplicate_append),
            },
            timeout=30.0,
            idempotent=True,
        )
        if enabled:
            self._allow_helper_foreground()
        return resp

    def dump_tree(self, max_depth: int = 6) -> dict:
        return self.call({"cmd": "dump_tree", "max_depth": max_depth})

    def find(self, identity: str, kind: str = "product") -> dict:
        return self.call({"cmd": "find", "identity": identity, "kind": kind})

    def create_part(self, identity_no: str, name: str = "") -> dict:
        return self.call({"cmd": "create_part", "identity_no": identity_no, "name": name})

    def upload(self, parent_kind: str, parent_id: int, file_path: str,
               draw_no: str = "", name: str = "", drawing_type: int = 3,
               on_duplicate: str = "reuse") -> dict:
        return self.call({
            "cmd": "upload",
            "parent_kind": parent_kind,
            "parent_id": parent_id,
            "file_path": file_path,
            "draw_no": draw_no,
            "name": name,
            "drawing_type": drawing_type,
            "on_duplicate": on_duplicate,
        })

    def reference(self, kind: str, target_id: int, source_id: int) -> dict:
        return self.call({"cmd": "reference", "kind": kind, "target_id": target_id, "source_id": source_id})

    def link_part(self, parent_id: int, child_id: int, reference: bool,
                  product_link: bool = False, quantity: int = 1) -> dict:
        return self.call({
            "cmd": "link_part",
            "parent_id": parent_id,
            "child_id": child_id,
            "reference": reference,
            "product_link": product_link,
            "quantity": quantity,
        })

    def unlink_part_relation(
        self,
        parent_id: int,
        child_id: int,
        link_id: int,
        link_class_id: int = 1037,
        *,
        require_reference: bool = True,
        timeout: float = 120.0,
    ) -> dict:
        return self.call(
            {
                "cmd": "unlink_part_relation",
                "parent_id": int(parent_id),
                "child_id": int(child_id),
                "link_id": int(link_id),
                "link_class_id": int(link_class_id),
                "require_reference": bool(require_reference),
            },
            timeout=timeout,
            idempotent=False,
        )

    def new_release(self, drawing_id: int) -> dict:
        return self.call({"cmd": "new_release", "drawing_id": drawing_id})

    def release_drawing(self, drawing_id: int) -> dict:
        return self.call({"cmd": "release_drawing", "drawing_id": drawing_id})

    def workflow_info(self, process_instance_id: int) -> dict:
        """Read workflow state and linked document IDs without modifying it."""
        return self.call({
            "cmd": "workflow_info",
            "process_instance_id": int(process_instance_id),
        })

    def start_workflow(self, drawing_ids: list[int], server_ip: str, server_port: int,
                       user_id: int, performer_id: int = 66,
                       document_class_ids: list[int] | None = None,
                       template_id: int = 1, template_instance_id: int = 31,
                       process_def_id: str = "2", activity_def_id: str = "4",
                       execute: bool = False) -> dict:
        return self.call({
            "cmd": "start_workflow",
            "drawing_ids": drawing_ids,
            "document_class_ids": list(document_class_ids or []),
            "server_ip": server_ip,
            "server_port": server_port,
            "user_id": user_id,
            "performer_id": performer_id,
            "template_id": template_id,
            "template_instance_id": template_instance_id,
            "process_def_id": process_def_id,
            "activity_def_id": activity_def_id,
            "execute": execute,
        })

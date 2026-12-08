"""Read-only CAXA query service with an independent helper session."""

from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import inspect
import os
import shutil
import threading
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from caxa.bridge import CaxaBridge, CaxaError
import query_logic


class QueryServiceError(Exception):
    pass


class QueryCancelledError(QueryServiceError):
    pass


def fixture_root() -> Path | None:
    value = os.environ.get("CAXA_FIXTURE_ROOT", "").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()


def fixture_settings() -> dict:
    return {
        "server_ip": "offline-fixture",
        "server_port": 1,
        "user": "offline-fixture",
        "password": "",
    }


def _account_key(settings: dict) -> tuple:
    return (
        str(settings.get("server_ip") or "").strip(),
        int(settings.get("server_port") or 0),
        str(settings.get("user") or "").strip(),
        str(settings.get("password") or ""),
    )


def default_cache_root() -> Path:
    base = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("USERPROFILE")
        or str(Path.home())
    )
    return Path(base) / "caxa_query_cache"


def default_bridge_factory():
    root = fixture_root()
    if root is not None:
        from caxa.fixture_bridge import FixtureBridge

        return FixtureBridge(root)
    return CaxaBridge()


def display_filename(document: dict, extension: str) -> str:
    """Return a safe cache filename based on the CAXA-visible document name."""
    display_name = str(document.get("name") or "").strip()
    if display_name:
        name = display_name
    else:
        raw_name = str(
            document.get("file_name")
            or "drawing%s" % extension
        ).strip()
        name = Path(raw_name).name
    if not Path(name).suffix and extension:
        name += extension
    invalid = '<>:"/\\|?*'
    cleaned = "".join(
        "_" if character in invalid or ord(character) < 32 else character
        for character in name
    ).strip(" .")
    if not cleaned:
        cleaned = "drawing%s" % extension
    return cleaned


class CaxaQueryService:
    """Owns a helper process separate from the uploader's bridge."""

    def __init__(
        self,
        *,
        bridge_factory=default_bridge_factory,
        cache_root: str | os.PathLike | None = None,
        log=None,
    ):
        self._bridge_factory = bridge_factory
        self._cache_root = Path(cache_root or default_cache_root())
        self._bridge = None
        self._connecting_bridge = None
        self._account_key = None
        self._cancel_generation = 0
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._cache_lock = threading.Lock()
        self._log = log or (lambda _message: None)

    @property
    def cache_root(self) -> Path:
        return self._cache_root

    def connect(self, settings: dict) -> dict:
        server_ip = str(settings.get("server_ip") or "").strip()
        user = str(settings.get("user") or "").strip()
        try:
            server_port = int(settings.get("server_port") or 0)
        except (TypeError, ValueError) as exc:
            raise QueryServiceError("CAXA 端口必须是数字") from exc
        if not server_ip:
            raise QueryServiceError("请填写 CAXA 服务器地址")
        if server_port <= 0:
            raise QueryServiceError("请填写有效的 CAXA 端口")
        if not user:
            raise QueryServiceError("请填写 CAXA 用户名")

        key = _account_key(
            {
                "server_ip": server_ip,
                "server_port": server_port,
                "user": user,
                "password": settings.get("password") or "",
            }
        )
        with self._lock:
            with self._state_lock:
                if self._bridge is not None and self._account_key == key:
                    return {"reused_session": True}
                gen = self._cancel_generation
            self._close_locked()
            bridge = self._bridge_factory()
            with self._state_lock:
                if self._cancel_generation != gen:
                    raise QueryCancelledError("查询已取消")
                self._connecting_bridge = bridge
            try:
                response = bridge.login(
                    server_ip,
                    server_port,
                    user,
                    str(settings.get("password") or ""),
                )
            except Exception as exc:
                with self._state_lock:
                    if self._connecting_bridge is bridge:
                        self._connecting_bridge = None
                    cancelled_now = self._cancel_generation != gen
                try:
                    bridge.stop()
                except Exception:
                    pass
                if cancelled_now or getattr(exc, "cancelled", False):
                    raise QueryCancelledError("查询已取消") from exc
                raise
            with self._state_lock:
                if self._connecting_bridge is bridge:
                    self._connecting_bridge = None
                if self._cancel_generation != gen:
                    aborted_during_connect = True
                else:
                    aborted_during_connect = False
                    self._bridge = bridge
                    self._account_key = key
            if aborted_during_connect:
                try:
                    bridge.stop()
                except Exception:
                    pass
                raise QueryCancelledError("查询已取消")
            self._log("图纸查询已连接 CAXA：%s:%s / %s" % (
                server_ip,
                server_port,
                user,
            ))
            return response

    def close(self):
        with self._lock:
            self._close_locked()

    def abort(self):
        """Abort an in-flight read when the UI cancels a query."""
        with self._state_lock:
            self._cancel_generation += 1
            bridge = self._bridge
            connecting = self._connecting_bridge
            self._bridge = None
            self._connecting_bridge = None
            self._account_key = None
        for target in (bridge, connecting):
            if target is None:
                continue
            abort_fn = getattr(target, "abort", None)
            if callable(abort_fn):
                abort_fn()
            else:
                try:
                    target.stop()
                except Exception:
                    pass

    def _close_locked(self):
        with self._state_lock:
            bridge = self._bridge
            self._bridge = None
            self._account_key = None
        if bridge is None:
            return
        try:
            bridge.stop()
        except Exception:
            pass

    def _call(
        self,
        command: dict,
        timeout: float = 180.0,
        *,
        idempotent: bool | None = None,
    ) -> dict:
        with self._lock:
            with self._state_lock:
                bridge = self._bridge
            if bridge is None:
                raise QueryServiceError("图纸查询尚未连接 CAXA")
            try:
                if idempotent is not None:
                    try:
                        params = inspect.signature(bridge.call).parameters
                    except (TypeError, ValueError):
                        params = {}
                    if "idempotent" in params:
                        return dict(
                            bridge.call(
                                command,
                                timeout=timeout,
                                idempotent=idempotent,
                            )
                        )
                return dict(bridge.call(command, timeout=timeout))
            except CaxaError as exc:
                if getattr(exc, "cancelled", False):
                    raise QueryCancelledError(str(exc)) from exc
                raise

    def navigate(self, identity: str) -> dict:
        identity = str(identity or "").strip().upper()
        if not identity:
            raise QueryServiceError("请输入完整图号")
        response = self._call(
            {"cmd": "query_part_navigation", "identity": identity},
            timeout=180.0,
        )
        navigation = query_logic.normalize_navigation(response)
        part = navigation["part"]
        if not part["object_id"]:
            raise QueryServiceError("CAXA 未返回查询到的原件")
        if part["identity"].casefold() != identity.casefold():
            raise QueryServiceError(
                "CAXA 返回的原件图号与查询图号不一致：%s" % part["identity"]
            )
        return navigation

    def search_parts(self, query_text: str, *, limit: int = 100) -> dict:
        parsed = query_logic.normalize_query_input(query_text)
        keyword = parsed["code"] or parsed["name_query"]
        if not keyword:
            raise QueryServiceError("请输入图号或图纸文件名")
        search_mode = "code" if parsed["code"] else "all"
        gen = self._cancel_generation
        try:
            response = self._call(
                {
                    "cmd": "search_parts_sql",
                    "keyword": keyword,
                    "limit": max(1, int(limit)),
                    "mode": search_mode,
                },
                timeout=15.0,
                idempotent=False,
            )
            raw_matches = response.get("items") or []
        except Exception as exc:
            if (
                self._cancel_generation != gen
                or isinstance(exc, QueryCancelledError)
                or getattr(exc, "cancelled", False)
            ):
                raise QueryCancelledError("查询已取消") from exc
            if isinstance(exc, QueryServiceError) or getattr(exc, "timed_out", False):
                raise
            self._log("只读 SQL 搜索不可用，回退 EAP 查询：%s" % exc)
            if self._cancel_generation != gen:
                raise QueryCancelledError("查询已取消") from exc
            if parsed["code"]:
                response = self._call(
                    {
                        "cmd": "query_parts",
                        "keyword": parsed["code"],
                        "limit": max(1, int(limit)),
                    },
                    timeout=30.0,
                )
                raw_matches = response.get("items") or []
            else:
                response = self._call(
                    {
                        "cmd": "find_part",
                        "keyword": parsed["name_query"],
                        "limit": max(1, int(limit)),
                    },
                    timeout=20.0,
                )
                raw_matches = response.get("found") or []

        matches = []
        seen = set()
        for raw in raw_matches:
            if not isinstance(raw, dict):
                continue
            try:
                object_id = int(
                    raw.get("object_id") or raw.get("part_id") or 0
                )
            except (TypeError, ValueError):
                object_id = 0
            identity = str(raw.get("identity") or "").strip().upper()
            name = str(raw.get("name") or "").strip()
            if object_id <= 0 or object_id in seen:
                continue
            if parsed["code"]:
                if parsed["code"] not in identity:
                    continue
            elif (
                parsed["name_query"] not in name.casefold()
                and parsed["name_query"] not in identity.casefold()
            ):
                continue
            seen.add(object_id)
            matches.append(
                {
                    "object_id": object_id,
                    "identity": identity,
                    "name": name,
                }
            )
        keyword_cf = keyword.casefold()

        def _sort_key(row: dict) -> tuple:
            id_cf = row["identity"].casefold()
            name_cf = row["name"].casefold()
            if id_cf == keyword_cf:
                rank = 0
            elif id_cf.startswith(keyword_cf):
                rank = 1
            elif keyword_cf in id_cf:
                rank = 2
            elif name_cf == keyword_cf:
                rank = 3
            elif name_cf.startswith(keyword_cf):
                rank = 4
            else:
                rank = 5
            return (
                rank,
                len(row["identity"]),
                row["identity"],
                name_cf,
                int(row["object_id"]),
            )

        matches.sort(key=_sort_key)
        return {
            "query": parsed,
            "matches": matches[: max(1, int(limit))],
        }

    def documents(self, part_id: int) -> list[dict]:
        response = self._call(
            {"cmd": "query_part_documents", "part_id": int(part_id)},
            timeout=180.0,
        )
        return query_logic.normalize_documents(response)

    def borrow_process_document(
        self,
        source_part_id: int,
        document: dict,
        target_part_id: int,
    ) -> dict:
        """Borrow a CappDocument to a 02 half-product or 03 machine via EAP."""
        source_id = int(source_part_id or 0)
        target_id = int(target_part_id or 0)
        document_id = int(document.get("object_id") or 0)
        class_id = int(document.get("class_id") or 0)
        if source_id <= 0:
            raise QueryServiceError("来源零件 ID 无效")
        if target_id <= 0:
            raise QueryServiceError("目标整机 ID 无效")
        if document_id <= 0:
            raise QueryServiceError("工艺文档 ID 无效")
        if class_id != 1003:
            raise QueryServiceError("只有工艺文档（ClassID 1003）允许借用")
        response = self._call(
            {
                "cmd": "borrow_process_document",
                "source_part_id": source_id,
                "target_part_id": target_id,
                "document_id": document_id,
                "class_id": class_id,
            },
            timeout=180.0,
            idempotent=False,
        )
        if response.get("borrowed") is not True:
            raise QueryServiceError("CAXA 未确认工艺文档借用关系")
        return response

    def product_folders(self) -> list[dict]:
        response = self._call(
            {"cmd": "product_folder_index"},
            timeout=300.0,
        )
        if response.get("complete") is not True:
            errors = response.get("errors") or []
            raise QueryServiceError(
                "ProductFolder 树读取不完整：%s"
                % ("；".join(str(value) for value in errors) or "未知错误")
            )
        return [
            dict(value)
            for value in response.get("items") or []
            if isinstance(value, dict)
        ]

    def products(self) -> list[dict]:
        response = self._call(
            {
                "cmd": "list_products",
                "include_root_parts": False,
            },
            timeout=600.0,
        )
        if response.get("complete") is not True:
            errors = response.get("errors") or []
            raise QueryServiceError(
                "产品树读取不完整：%s"
                % ("；".join(str(value) for value in errors) or "未知错误")
            )
        return [
            dict(value)
            for value in response.get("products") or []
            if isinstance(value, dict)
        ]

    def products_in_folder(self, folder_path: str) -> list[dict]:
        response = self._call(
            {
                "cmd": "products_in_folder",
                "folder_path": str(folder_path or ""),
            },
            timeout=180.0,
        )
        if response.get("complete") is not True:
            errors = response.get("errors") or []
            raise QueryServiceError(
                "目录 %s 的产品读取不完整：%s"
                % (
                    folder_path,
                    "；".join(str(value) for value in errors)
                    or "未知错误",
                )
            )
        return [
            dict(value)
            for value in response.get("products") or []
            if isinstance(value, dict)
        ]

    def product_root_parts(self, product_id: int) -> list[dict]:
        response = self._call(
            {
                "cmd": "product_root_parts",
                "product_id": int(product_id),
            },
            timeout=180.0,
        )
        items = [
            dict(value)
            for value in response.get("items") or []
            if isinstance(value, dict)
        ]
        for item in items:
            if int(item.get("product_id") or 0) != int(product_id):
                continue
            error = item.get("root_parts_error")
            if error:
                raise QueryServiceError(
                    "产品 %s 的根零件读取失败：%s"
                    % (product_id, error)
                )
            return [
                dict(value)
                for value in item.get("root_parts") or []
                if isinstance(value, dict)
            ]
        return []

    def product_root_parts_sql(self, product_id: int) -> list[dict]:
        response = self._call(
            {
                "cmd": "product_root_parts_sql",
                "product_id": int(product_id),
            },
            timeout=15.0,
            idempotent=False,
        )
        items = []
        for raw in response.get("items") or []:
            if not isinstance(raw, dict):
                continue
            row = dict(raw)
            row["object_id"] = int(
                row.get("object_id") or row.get("part_id") or 0
            )
            row["identity"] = str(row.get("identity") or "").strip()
            row["name"] = str(row.get("name") or "").strip()
            if row["object_id"] > 0:
                items.append(row)
        return items

    def part_info(self, part_id: int) -> dict:
        response = self._call(
            {
                "cmd": "part_info",
                "part_id": int(part_id),
                "refresh": False,
            },
            timeout=120.0,
        )
        return dict(response)

    def part_children(self, part_id: int) -> list[dict]:
        response = self._call(
            {
                "cmd": "part_children",
                "part_id": int(part_id),
            },
            timeout=180.0,
        )
        return [
            dict(value)
            for value in response.get("children") or []
            if isinstance(value, dict)
        ]

    def part_children_page(
        self,
        part_id: int,
        *,
        start: int = 0,
        limit: int = 100,
    ) -> dict:
        response = self._call(
            {
                "cmd": "part_children_page",
                "part_id": int(part_id),
                "start": max(0, int(start)),
                "limit": max(1, int(limit)),
            },
            timeout=180.0,
        )
        result = dict(response)
        result["children"] = [
            dict(value)
            for value in response.get("children") or []
            if isinstance(value, dict)
        ]
        return result

    def part_children_sql(self, part_id: int) -> list[dict]:
        response = self._call(
            {
                "cmd": "part_children_sql",
                "part_id": int(part_id),
            },
            timeout=15.0,
            idempotent=False,
        )
        return [
            dict(value)
            for value in response.get("children") or []
            if isinstance(value, dict)
        ]

    def part_parents_sql(self, part_id: int) -> list[dict]:
        response = self._call(
            {
                "cmd": "part_parents_sql",
                "part_id": int(part_id),
            },
            timeout=15.0,
            idempotent=False,
        )
        parents = []
        for raw in response.get("parents") or []:
            if not isinstance(raw, dict):
                continue
            row = dict(raw)
            row["parent_id"] = int(row.get("parent_id") or 0)
            row["parent_identity"] = str(row.get("parent_identity") or "").strip()
            row["parent_name"] = str(row.get("parent_name") or "").strip()
            row["reference"] = bool(row.get("reference"))
            parents.append(row)
        return parents

    def part_children_sql_page(
        self,
        part_id: int,
        *,
        limit: int = 200,
        after_serial: int | None = None,
        after_link_id: int | None = None,
    ) -> dict:
        cmd: dict = {
            "cmd": "part_children_sql",
            "part_id": int(part_id),
            "limit": max(1, min(2000, int(limit))),
        }
        if after_link_id is not None:
            cmd["after_link_id"] = int(after_link_id)
            cmd["after_serial"] = -1 if after_serial is None else int(after_serial)
        response = self._call(cmd, timeout=15.0, idempotent=False)
        result = dict(response)
        result["children"] = [
            dict(value)
            for value in response.get("children") or []
            if isinstance(value, dict)
        ]
        return result

    def workflows(self, document: dict) -> list[dict]:
        response = self._call(
            {
                "cmd": "drawing_workflows",
                "class_id": int(document.get("class_id") or 1002),
                "object_id": int(document["object_id"]),
            },
            timeout=120.0,
        )
        return query_logic.normalize_workflows(response)

    def drawing_history_info(
        self,
        part_id: int,
        document: dict,
    ) -> dict[str, Any]:
        """Read current iterator and iteration history without downloading files."""
        drawing_id = int(document.get("object_id") or 0)
        if drawing_id <= 0:
            return {"drawing_id": 0, "iterator_no": "", "history": []}
        response = self._call(
            {
                "cmd": "drawing_history",
                "part_id": int(part_id or 0),
                "drawing_id": drawing_id,
            },
            timeout=120.0,
        )
        history = query_logic.normalize_versions(response, {})
        iterator_no = str(response.get("iterator_no") or "").strip()
        return {
            "drawing_id": drawing_id,
            "iterator_no": iterator_no,
            "history": history,
        }

    def drawing_history(
        self,
        part_id: int,
        document: dict,
    ) -> list[dict]:
        """Read document iteration history without downloading every version file."""
        return list(self.drawing_history_info(part_id, document).get("history") or [])

    def work_versions(
        self,
        part_id: int,
        document: dict,
    ) -> tuple[list[dict], list[str]]:
        response = self._call(
            {
                "cmd": "drawing_history",
                "part_id": int(part_id),
                "drawing_id": int(document["object_id"]),
            },
            timeout=180.0,
        )
        raw_versions = query_logic._dict_rows(response.get("history"))
        sizes = {}
        errors = []
        for row in raw_versions:
            try:
                version_id = int(
                    row.get("ObjectID") or row.get("object_id") or 0
                )
            except (TypeError, ValueError):
                version_id = 0
            if version_id <= 0:
                continue
            try:
                local_path = self.download_version(
                    document,
                    version_object_id=version_id,
                )
                sizes[version_id] = os.path.getsize(local_path)
            except Exception as exc:
                errors.append(
                    "%s：%s" % (
                        row.get("IteratorNo") or version_id,
                        exc,
                    )
                )
        return (
            query_logic.normalize_versions(response, sizes),
            errors,
        )

    def download_version(
        self,
        document: dict,
        *,
        version_object_id: int | None = None,
    ) -> str:
        cache_root = self._cache_root.resolve()
        cache_root.mkdir(parents=True, exist_ok=True)
        drawing_id = int(document.get("object_id") or 0)
        class_id = int(document.get("class_id") or 1002)
        if drawing_id <= 0:
            raise QueryServiceError("文档对象 ID 无效")
        version_key = str(int(version_object_id or 0) or "current")
        temporary = cache_root / (".download-" + uuid.uuid4().hex)
        temporary.mkdir(parents=False, exist_ok=False)
        try:
            command = {
                "cmd": "download_document_version",
                "drawing_id": drawing_id,
                "class_id": class_id,
                "output_dir": str(temporary),
            }
            if version_object_id:
                command["version_object_id"] = int(version_object_id)
            response = self._call(command, timeout=240.0)
            raw_path = Path(str(response.get("file_path") or ""))
            if not raw_path.is_absolute() or not raw_path.is_file():
                raise QueryServiceError("CAXA 未返回下载后的本地文件")
            try:
                raw_path.resolve().relative_to(temporary.resolve())
            except ValueError as exc:
                raise QueryServiceError("CAXA 下载路径超出查询缓存目录") from exc
            extension = raw_path.suffix
            if not extension:
                raise QueryServiceError("下载文件未保留原始扩展名")
            size = raw_path.stat().st_size
            if size <= 0:
                raise QueryServiceError("下载文件为空")
            with raw_path.open("rb") as downloaded:
                content_hash = hashlib.file_digest(downloaded, "sha256").hexdigest()
            final_dir = (
                cache_root
                / "documents"
                / ("%s_%s" % (class_id, drawing_id))
                / ("v%s" % version_key)
                / str(size)
                / content_hash
            )
            final_dir.mkdir(parents=True, exist_ok=True)
            final_path = final_dir / display_filename(document, extension)
            with self._cache_lock:
                if final_path.is_file() and final_path.stat().st_size == size:
                    return str(final_path)
                try:
                    os.replace(raw_path, final_path)
                except PermissionError:
                    if final_path.is_file() and final_path.stat().st_size == size:
                        return str(final_path)
                    raise
            return str(final_path)
        finally:
            try:
                resolved = temporary.resolve()
                resolved.relative_to(cache_root)
            except (OSError, ValueError):
                resolved = None
            if resolved is not None and resolved.name.startswith(".download-"):
                shutil.rmtree(resolved, ignore_errors=True)

    def pdf_page_count(self, pdf_path: str) -> int:
        path = Path(pdf_path)
        if not path.is_file():
            raise QueryServiceError("PDF 缓存文件不存在")
        try:
            import pypdfium2 as pdfium
        except Exception as exc:
            raise QueryServiceError(
                "缺少 PDF 预览依赖 pypdfium2：%s" % exc
            ) from exc

        document = None
        try:
            document = pdfium.PdfDocument(str(path))
            count = int(len(document))
            if count < 1:
                raise QueryServiceError("PDF 没有可预览页面")
            return count
        except QueryServiceError:
            raise
        except Exception as exc:
            raise QueryServiceError("读取 PDF 页数失败：%s" % exc) from exc
        finally:
            if document is not None:
                try:
                    document.close()
                except Exception:
                    pass

    def render_pdf_preview(
        self,
        pdf_path: str,
        *,
        page_index: int = 0,
        max_width: int = 1600,
        max_height: int = 1200,
    ) -> str:
        path = Path(pdf_path)
        if not path.is_file():
            raise QueryServiceError("PDF 缓存文件不存在")
        try:
            import pypdfium2 as pdfium
            from PIL import Image  # noqa: F401
        except Exception as exc:
            raise QueryServiceError(
                "缺少 PDF 预览依赖 pypdfium2/Pillow：%s" % exc
            ) from exc

        target_page = int(page_index)
        if target_page < 0:
            raise QueryServiceError("PDF 页码无效：%d" % (target_page + 1))

        preview_dir = self._cache_root.resolve() / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        key = hashlib.sha256(
            (
                "%s|%s|%s|%s|%s|p%d"
                % (
                    path.resolve(),
                    stat.st_size,
                    stat.st_mtime_ns,
                    max_width,
                    max_height,
                    target_page,
                )
            ).encode("utf-8")
        ).hexdigest()[:24]
        output = preview_dir / ("%s.png" % key)
        if output.is_file() and output.stat().st_size > 0:
            return str(output)

        document = None
        page = None
        try:
            document = pdfium.PdfDocument(str(path))
            total_pages = int(len(document))
            if total_pages < 1:
                raise QueryServiceError("PDF 没有可预览页面")
            if target_page >= total_pages:
                raise QueryServiceError(
                    "PDF 页码超出范围（%d / %d）"
                    % (target_page + 1, total_pages)
                )
            page = document[target_page]
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise QueryServiceError("PDF 第 %d 页尺寸无效" % (target_page + 1))
            scale = min(
                float(max_width) / float(width),
                float(max_height) / float(height),
                2.5,
            )
            scale = max(scale, 0.2)
            bitmap = page.render(scale=scale)
            image = bitmap.to_pil().convert("RGB")
            temporary = output.with_suffix(".tmp.png")
            image.save(temporary, "PNG", optimize=True)
            os.replace(temporary, output)
            return str(output)
        except QueryServiceError:
            raise
        except Exception as exc:
            raise QueryServiceError(
                "PDF 第 %d 页渲染失败：%s" % (target_page + 1, exc)
            ) from exc
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass
            if document is not None:
                try:
                    document.close()
                except Exception:
                    pass

    def render_pdf_page(
        self,
        pdf_path: str,
        *,
        page_index: int = 0,
        max_width: int = 1600,
        max_height: int = 1200,
    ) -> tuple[str, int, int]:
        total = self.pdf_page_count(pdf_path)
        clamped = max(0, min(int(page_index), total - 1))
        preview_path = self.render_pdf_preview(
            pdf_path,
            page_index=clamped,
            max_width=max_width,
            max_height=max_height,
        )
        return preview_path, clamped, total

    def _export_parts_package(
        self,
        *,
        parts_to_scan: list[dict],
        base_dir: Path,
        folder_prefix: str,
        root_identity: str,
        root_name: str,
        categories: tuple[str, ...],
        file_type_mode: str,
        state_filter: str,
        layout: str,
        write_manifest: bool,
        create_zip: bool,
        latest_only: bool,
        cancel_event: threading.Event | None,
        progress_callback,
        extra_records: list[dict] | None = None,
        extra_errors: list[str] | None = None,
        track_no_doc_parts: bool = False,
    ) -> dict:
        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        seen_docs = set()
        matched_items = []
        total_documents = 0
        skipped_count = 0
        cancelled = is_cancelled()
        no_doc_codes: list[str] = []

        total_parts = len(parts_to_scan)
        for idx, part_entry in enumerate(parts_to_scan, 1):
            if is_cancelled():
                cancelled = True
                break
            notify(
                "scan",
                idx,
                total_parts,
                "正在读取零件文档 (%d/%d)：%s"
                % (idx, total_parts, part_entry["identity"]),
            )
            docs = self.documents(part_entry["object_id"])
            matched_for_part = 0
            for doc in docs:
                key = (
                    int(doc.get("class_id") or 0),
                    int(doc.get("object_id") or 0),
                )
                matched_this_doc = query_logic.document_matches_export_filter(
                    doc,
                    categories=categories,
                    file_type_mode=file_type_mode,
                    state_filter=state_filter,
                )
                if key in seen_docs:
                    if matched_this_doc:
                        matched_for_part += 1
                    continue
                seen_docs.add(key)
                total_documents += 1
                if matched_this_doc:
                    matched_items.append((part_entry, doc))
                    matched_for_part += 1
                else:
                    skipped_count += 1
            if track_no_doc_parts and matched_for_part == 0:
                no_doc_codes.append(part_entry["identity"])

        version_duplicates_skipped = 0
        if latest_only:
            matched_items, version_duplicates_skipped = (
                query_logic.select_latest_export_documents(matched_items)
            )
            skipped_count += version_duplicates_skipped

        export_dir = base_dir / folder_prefix
        if export_dir.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            candidate = base_dir / ("%s_%s" % (folder_prefix, stamp))
            seq = 2
            while candidate.exists():
                candidate = base_dir / (
                    "%s_%s_%d" % (folder_prefix, stamp, seq)
                )
                seq += 1
            export_dir = candidate
        export_dir.mkdir(parents=True, exist_ok=True)

        used_names = defaultdict(set)
        records = list(extra_records or [])
        errors = list(extra_errors or [])
        exported_files = []
        category_labels = dict(query_logic.DOCUMENT_TABS)
        total_matched = len(matched_items)

        for idx, (part_entry, doc) in enumerate(matched_items, 1):
            if is_cancelled():
                cancelled = True
                break
            doc_name = str(doc.get("name") or doc.get("file_name") or "").strip()
            notify(
                "download",
                idx,
                total_matched,
                "正在导出 (%d/%d)：%s" % (idx, total_matched, doc_name),
            )
            record = {
                "part_identity": part_entry["identity"],
                "part_name": part_entry["name"],
                "relation": part_entry["relation"],
                "document_name": doc_name,
                "category": category_labels.get(
                    doc.get("category") or "", doc.get("category") or ""
                ),
                "file_state": doc.get("file_state") or "",
                "file_type": doc.get("file_type") or "",
                "file_size": int(doc.get("file_size") or 0),
                "creator": doc.get("creator") or "",
                "creation_date": doc.get("creation_date") or "",
                "relative_path": "",
                "status": "已导出",
                "error": "",
            }
            try:
                cached_path = Path(self.download_version(doc))
                if not record["file_size"]:
                    record["file_size"] = cached_path.stat().st_size
                if layout == "by_part":
                    part_dir_name = query_logic.sanitize_folder_segment(
                        ("%s %s" % (part_entry["identity"], part_entry["name"])).strip(),
                        fallback=part_entry["identity"] or "part",
                    )
                    target_subdir = export_dir / part_dir_name
                    target_subdir.mkdir(parents=True, exist_ok=True)
                    bucket_key = part_dir_name.casefold()
                else:
                    target_subdir = export_dir
                    bucket_key = ""
                desired = cached_path.name
                final_name = query_logic.unique_export_filename(
                    desired, used_names[bucket_key]
                )
                dest_path = target_subdir / final_name
                shutil.copy2(cached_path, dest_path)
                rel = dest_path.relative_to(export_dir).as_posix()
                record["relative_path"] = rel
                exported_files.append((dest_path, rel))
            except Exception as exc:
                record["status"] = "失败"
                record["error"] = str(exc)
                errors.append("%s（%s）：%s" % (doc_name, part_entry["identity"], exc))
            records.append(record)

        if track_no_doc_parts:
            part_map = {p["identity"]: p for p in parts_to_scan}
            for empty_code in no_doc_codes:
                p = part_map.get(empty_code, {})
                records.append(
                    {
                        "part_identity": empty_code,
                        "part_name": p.get("name") or "",
                        "relation": p.get("relation") or "清单",
                        "document_name": "",
                        "category": "",
                        "file_state": "",
                        "file_type": "",
                        "file_size": 0,
                        "creator": "",
                        "creation_date": "",
                        "relative_path": "",
                        "status": "无符合条件文档",
                        "error": "",
                    }
                )

        manifest_path = ""
        if write_manifest:
            manifest_file = export_dir / "export_manifest.csv"
            with manifest_file.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "序号",
                        "零件图号",
                        "零件名称",
                        "关系",
                        "文档名称",
                        "分类",
                        "文件状态",
                        "文件类型",
                        "文件大小(B)",
                        "创建人",
                        "创建时间",
                        "导出相对路径",
                        "状态",
                        "错误信息",
                    ]
                )
                for row_idx, rec in enumerate(records, 1):
                    writer.writerow(
                        [
                            row_idx,
                            rec["part_identity"],
                            rec["part_name"],
                            rec["relation"],
                            rec["document_name"],
                            rec["category"],
                            rec["file_state"],
                            rec["file_type"],
                            rec["file_size"],
                            rec["creator"],
                            rec["creation_date"],
                            rec["relative_path"],
                            rec["status"],
                            rec["error"],
                        ]
                    )
            manifest_path = str(manifest_file)

        exported_count = sum(1 for r in records if r["status"] == "已导出")
        failed_count = sum(1 for r in records if r["status"] == "失败")

        zip_path = ""
        if create_zip and not cancelled and (exported_files or manifest_path):
            notify("zip", total_matched, total_matched, "正在生成 ZIP 压缩包…")
            zip_file = export_dir.with_suffix(".zip")
            with zipfile.ZipFile(
                zip_file, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for file_path, rel in exported_files:
                    archive.write(file_path, arcname=rel)
                if manifest_path:
                    archive.write(manifest_path, arcname="export_manifest.csv")
            zip_path = str(zip_file)

        return {
            "export_dir": str(export_dir),
            "zip_path": zip_path,
            "manifest_path": manifest_path,
            "root_identity": root_identity,
            "root_name": root_name,
            "parts_scanned": total_parts,
            "total_documents": total_documents,
            "matched_documents": total_matched,
            "exported_count": exported_count,
            "skipped_count": skipped_count,
            "version_duplicates_skipped": version_duplicates_skipped,
            "failed_count": failed_count,
            "cancelled": cancelled,
            "errors": errors,
            "records": records,
            "no_doc_codes": no_doc_codes,
        }

    def export_drawings_package(
        self,
        root_identity: str,
        output_dir: str | os.PathLike,
        *,
        scope: str = "direct_children",
        categories: Iterable[str] = ("drawing", "process"),
        file_type_mode: str = "pdf_only",
        state_filter: str = "all",
        layout: str = "flat",
        write_manifest: bool = True,
        create_zip: bool = False,
        latest_only: bool = False,
        max_depth: int = 20,
        cancel_event: threading.Event | None = None,
        progress_callback=None,
    ) -> dict:
        identity = str(root_identity or "").strip().upper()
        if not identity:
            raise QueryServiceError("导出目标零件图号不能为空")
        base_text = str(output_dir or "").strip()
        if not base_text:
            raise QueryServiceError("请选择导出目录")
        base_dir = Path(base_text).expanduser().resolve()
        if scope not in ("part_only", "direct_children", "recursive"):
            raise QueryServiceError("不支持的导出范围：%s" % scope)
        if layout not in ("flat", "by_part"):
            raise QueryServiceError("不支持的目录组织方式：%s" % layout)
        selected_categories = tuple(categories or ())
        if not selected_categories:
            raise QueryServiceError("请至少选择一类导出文档")

        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        notify("scan", 0, 0, "正在读取 %s 装配结构…" % identity)
        root_nav = self.navigate(identity)
        root_part = dict(root_nav.get("part") or {})
        root_id = int(root_part.get("object_id") or 0)
        root_code = str(root_part.get("identity") or identity).strip()
        root_name = str(root_part.get("name") or "").strip()

        parts_to_scan = [
            {
                "object_id": root_id,
                "identity": root_code,
                "name": root_name,
                "relation": "根零件",
            }
        ]
        visited_ids = {root_id} if root_id > 0 else set()
        visited_codes = {root_code.casefold()}

        if scope == "direct_children":
            for child in root_nav.get("children") or []:
                cid = int(child.get("child_id") or 0)
                c_code = str(child.get("child_identity") or "").strip()
                c_name = str(child.get("child_name") or "").strip()
                if cid <= 0 or cid in visited_ids:
                    continue
                visited_ids.add(cid)
                if c_code:
                    visited_codes.add(c_code.casefold())
                parts_to_scan.append(
                    {
                        "object_id": cid,
                        "identity": c_code or str(cid),
                        "name": c_name,
                        "relation": "借用" if child.get("reference") else "归属",
                    }
                )
        elif scope == "recursive":
            queue_items = [(root_nav, 0)]
            while queue_items:
                if is_cancelled():
                    break
                nav_item, depth = queue_items.pop(0)
                if depth >= max(1, int(max_depth)):
                    continue
                for child in nav_item.get("children") or []:
                    if is_cancelled():
                        break
                    cid = int(child.get("child_id") or 0)
                    c_code = str(child.get("child_identity") or "").strip()
                    c_name = str(child.get("child_name") or "").strip()
                    if cid <= 0 or cid in visited_ids:
                        continue
                    visited_ids.add(cid)
                    if c_code:
                        visited_codes.add(c_code.casefold())
                    parts_to_scan.append(
                        {
                            "object_id": cid,
                            "identity": c_code or str(cid),
                            "name": c_name,
                            "relation": (
                                "借用" if child.get("reference") else "归属"
                            ),
                        }
                    )
                    if c_code and depth + 1 < max(1, int(max_depth)):
                        try:
                            notify(
                                "scan",
                                len(parts_to_scan),
                                0,
                                "正在扫描下级结构：%s…" % c_code,
                            )
                            child_nav = self.navigate(c_code)
                            queue_items.append((child_nav, depth + 1))
                        except QueryCancelledError:
                            raise
                        except Exception as exc:
                            if getattr(exc, "cancelled", False):
                                raise QueryCancelledError("查询已取消") from exc
                            if is_cancelled():
                                break
                            if getattr(exc, "timed_out", False) or getattr(
                                exc, "response_lost", False
                            ):
                                raise
                            if self._bridge is None:
                                raise QueryServiceError("图纸查询尚未连接 CAXA") from exc

        root_label = query_logic.sanitize_folder_segment(
            ("%s %s" % (root_code, root_name)).strip(),
            fallback=root_code or "part",
        )
        return self._export_parts_package(
            parts_to_scan=parts_to_scan,
            base_dir=base_dir,
            folder_prefix="%s_图纸导出" % root_label,
            root_identity=root_code,
            root_name=root_name,
            categories=selected_categories,
            file_type_mode=file_type_mode,
            state_filter=state_filter,
            layout=layout,
            write_manifest=write_manifest,
            create_zip=create_zip,
            latest_only=latest_only,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    def export_drawings_by_code_list(
        self,
        codes: Iterable[str],
        output_dir: str | os.PathLike,
        *,
        categories: Iterable[str] = ("drawing", "process"),
        file_type_mode: str = "pdf_only",
        state_filter: str = "all",
        layout: str = "flat",
        write_manifest: bool = True,
        create_zip: bool = False,
        latest_only: bool = False,
        cancel_event: threading.Event | None = None,
        progress_callback=None,
    ) -> dict:
        raw_codes_iter = [codes] if isinstance(codes, str) else (codes or ())
        normalized_codes = query_logic.parse_export_code_list(
            "\n".join(str(c or "") for c in raw_codes_iter)
        )
        if not normalized_codes:
            raise QueryServiceError("请至少输入一个有效图号")
        base_text = str(output_dir or "").strip()
        if not base_text:
            raise QueryServiceError("请选择导出目录")
        base_dir = Path(base_text).expanduser().resolve()
        if layout not in ("flat", "by_part"):
            raise QueryServiceError("不支持的目录组织方式：%s" % layout)
        selected_categories = tuple(categories or ())
        if not selected_categories:
            raise QueryServiceError("请至少选择一类导出文档")

        def notify(phase: str, current: int, total: int, message: str):
            if progress_callback is not None:
                try:
                    progress_callback(phase, current, total, message)
                except Exception:
                    pass

        def is_cancelled() -> bool:
            return bool(cancel_event is not None and cancel_event.is_set())

        parts_to_scan: list[dict] = []
        visited_ids: set[int] = set()
        missing_codes: list[str] = []
        extra_records: list[dict] = []
        extra_errors: list[str] = []

        total_codes = len(normalized_codes)
        for idx, code in enumerate(normalized_codes, 1):
            if is_cancelled():
                break
            notify(
                "scan",
                idx,
                total_codes,
                "正在匹配清单图号 (%d/%d)：%s" % (idx, total_codes, code),
            )
            nav = None
            resolve_err = ""
            transport_error = False
            try:
                nav = self.navigate(code)
            except QueryCancelledError:
                raise
            except Exception as exc:
                if getattr(exc, "cancelled", False):
                    raise QueryCancelledError("查询已取消") from exc
                if is_cancelled():
                    break
                if self._bridge is None:
                    raise QueryServiceError("图纸查询尚未连接 CAXA") from exc
                if getattr(exc, "timed_out", False) or getattr(
                    exc, "response_lost", False
                ):
                    transport_error = True
                    resolve_err = str(exc)
                else:
                    resolve_err = str(exc)
                    try:
                        sr = self.search_parts(code, limit=10)
                        for match in sr.get("matches") or []:
                            ident = str(match.get("identity") or "").strip()
                            if ident.casefold() == code.casefold():
                                nav = self.navigate(ident)
                                resolve_err = ""
                                break
                    except QueryCancelledError:
                        raise
                    except Exception as exc2:
                        if getattr(exc2, "cancelled", False):
                            raise QueryCancelledError("查询已取消") from exc2
                        if is_cancelled():
                            break
                        if self._bridge is None:
                            raise QueryServiceError(
                                "图纸查询尚未连接 CAXA"
                            ) from exc2
                        if getattr(exc2, "timed_out", False) or getattr(
                            exc2, "response_lost", False
                        ):
                            transport_error = True
                        resolve_err = str(exc2)
            if is_cancelled():
                break
            if nav is None:
                if transport_error:
                    extra_errors.append(
                        "查询失败（连接/超时）：%s（%s）"
                        % (code, resolve_err or "通信中断")
                    )
                    extra_records.append(
                        {
                            "part_identity": code,
                            "part_name": "",
                            "relation": "清单",
                            "document_name": "",
                            "category": "",
                            "file_state": "",
                            "file_type": "",
                            "file_size": 0,
                            "creator": "",
                            "creation_date": "",
                            "relative_path": "",
                            "status": "查询失败",
                            "error": resolve_err or "CAXA 连接中断或超时",
                        }
                    )
                    continue
                missing_codes.append(code)
                extra_errors.append("未找到零件：%s（%s）" % (code, resolve_err or "无匹配"))
                extra_records.append(
                    {
                        "part_identity": code,
                        "part_name": "",
                        "relation": "清单",
                        "document_name": "",
                        "category": "",
                        "file_state": "",
                        "file_type": "",
                        "file_size": 0,
                        "creator": "",
                        "creation_date": "",
                        "relative_path": "",
                        "status": "未找到零件",
                        "error": resolve_err or "未在 CAXA 找到匹配原件",
                    }
                )
                continue
            part = dict(nav.get("part") or {})
            pid = int(part.get("object_id") or 0)
            p_code = str(part.get("identity") or code).strip()
            p_name = str(part.get("name") or "").strip()
            if pid <= 0 or pid in visited_ids:
                continue
            visited_ids.add(pid)
            parts_to_scan.append(
                {
                    "object_id": pid,
                    "identity": p_code,
                    "name": p_name,
                    "relation": "清单",
                }
            )

        summary = self._export_parts_package(
            parts_to_scan=parts_to_scan,
            base_dir=base_dir,
            folder_prefix="清单批量导出_%s"
            % datetime.now().strftime("%Y%m%d_%H%M%S"),
            root_identity="清单(%d项)" % total_codes,
            root_name="",
            categories=selected_categories,
            file_type_mode=file_type_mode,
            state_filter=state_filter,
            layout=layout,
            write_manifest=write_manifest,
            create_zip=create_zip,
            latest_only=latest_only,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            extra_records=extra_records,
            extra_errors=extra_errors,
            track_no_doc_parts=True,
        )
        summary["missing_codes"] = missing_codes
        summary["missing_count"] = len(missing_codes)
        return summary

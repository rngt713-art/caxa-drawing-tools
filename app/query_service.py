"""Read-only CAXA query service with an independent helper session."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import uuid
from pathlib import Path

from caxa.bridge import CaxaBridge, CaxaError
import query_logic


class QueryServiceError(Exception):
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
        self._account_key = None
        self._lock = threading.RLock()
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
            if self._bridge is not None and self._account_key == key:
                return {"reused_session": True}
            self._close_locked()
            bridge = self._bridge_factory()
            try:
                response = bridge.login(
                    server_ip,
                    server_port,
                    user,
                    str(settings.get("password") or ""),
                )
            except Exception:
                try:
                    bridge.stop()
                except Exception:
                    pass
                raise
            self._bridge = bridge
            self._account_key = key
            self._log("图纸查询已连接 CAXA：%s:%s / %s" % (
                server_ip,
                server_port,
                user,
            ))
            return response

    def close(self):
        with self._lock:
            self._close_locked()

    def _close_locked(self):
        bridge = self._bridge
        self._bridge = None
        self._account_key = None
        if bridge is None:
            return
        try:
            bridge.stop()
        except Exception:
            pass

    def _call(self, command: dict, timeout: float = 180.0) -> dict:
        with self._lock:
            if self._bridge is None:
                raise QueryServiceError("图纸查询尚未连接 CAXA")
            return dict(self._bridge.call(command, timeout=timeout))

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
        if parsed["code"]:
            response = self._call(
                {
                    "cmd": "query_parts",
                    "keyword": parsed["code"],
                    "limit": max(1, int(limit)),
                },
                timeout=120.0,
            )
            raw_matches = response.get("items") or []
        else:
            response = self._call(
                {
                    "cmd": "find_part",
                    "keyword": parsed["name_query"],
                    "limit": max(1, int(limit)),
                },
                timeout=180.0,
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
        matches.sort(
            key=lambda row: (
                len(row["identity"]),
                row["identity"],
                row["name"].casefold(),
            )
        )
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
            final_dir = (
                cache_root
                / "documents"
                / ("%s_%s" % (class_id, drawing_id))
                / ("v%s" % version_key)
                / str(size)
            )
            final_dir.mkdir(parents=True, exist_ok=True)
            final_path = final_dir / display_filename(document, extension)
            if final_path.is_file() and final_path.stat().st_size == size:
                return str(final_path)
            os.replace(raw_path, final_path)
            return str(final_path)
        finally:
            try:
                resolved = temporary.resolve()
                resolved.relative_to(cache_root)
            except (OSError, ValueError):
                resolved = None
            if resolved is not None and resolved.name.startswith(".download-"):
                shutil.rmtree(resolved, ignore_errors=True)

    def render_pdf_preview(
        self,
        pdf_path: str,
        *,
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

        preview_dir = self._cache_root.resolve() / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        key = hashlib.sha256(
            (
                "%s|%s|%s|%s|%s"
                % (
                    path.resolve(),
                    stat.st_size,
                    stat.st_mtime_ns,
                    max_width,
                    max_height,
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
            if len(document) < 1:
                raise QueryServiceError("PDF 没有可预览页面")
            page = document[0]
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise QueryServiceError("PDF 第一页尺寸无效")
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
            raise QueryServiceError("PDF 第一页渲染失败：%s" % exc) from exc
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

"""PDF page counting and preview rendering for cached CAXA documents."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from query_errors import QueryServiceError


class DocumentPreviewService:
    def __init__(self, cache_root: str | os.PathLike):
        self._cache_root = Path(cache_root)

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

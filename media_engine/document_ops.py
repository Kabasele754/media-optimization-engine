"""PDF documents: probe, render pages, make a lighter copy.

Optional dependencies (``pip install media-optimization-engine[document]``): ``pypdfium2`` draws pages (no system
library needed), ``pypdf`` rewrites a lighter copy. Without them a document is still accepted and served as its
original; only its pictures and lighter copy are skipped.
"""
from __future__ import annotations

import io

DOCUMENT_EXTENSIONS = {'pdf'}
DOCUMENT_MIME_BY_EXTENSION = {'pdf': 'application/pdf'}
PDF_MAGIC = b'%PDF-'


class DocumentUnavailable(RuntimeError):
    """The optional PDF libraries are not installed."""


def _pdfium():
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - depends on the extra
        raise DocumentUnavailable('Install media-optimization-engine[document] to render PDF pages.') from exc
    return pdfium


def looks_like_pdf(raw: bytes) -> bool:
    # The header may follow a few bytes of junk (allowed by the PDF specification within the first 1024 bytes).
    return PDF_MAGIC in raw[:1024]


def probe_pdf(raw: bytes) -> dict:
    """Page count and first page size in points; raises ValueError for a file that cannot be read."""
    pdfium = _pdfium()
    try:
        document = pdfium.PdfDocument(raw)
    except Exception as exc:
        raise ValueError(f'Unreadable PDF: {exc}') from exc
    try:
        count = len(document)
        if count < 1:
            raise ValueError('The PDF has no page.')
        width, height = document[0].get_size()
        return {'page_count': count, 'page_width': round(float(width), 2), 'page_height': round(float(height), 2)}
    finally:
        document.close()


def render_pages(raw: bytes, pages, width: int):
    """Yields (page number, PIL image) for the 1-based ``pages`` at ``width`` px, on white paper."""
    pdfium = _pdfium()
    document = pdfium.PdfDocument(raw)
    try:
        count = len(document)
        for n in pages:
            if n < 1 or n > count:
                continue
            page = document[n - 1]
            page_width, _ = page.get_size()
            scale = max(0.05, float(width) / max(float(page_width), 1.0))
            bitmap = page.render(scale=scale, may_draw_forms=True)
            yield n, bitmap.to_pil().convert('RGB')
    finally:
        document.close()


def lighter_copy(raw: bytes, *, ratio: float = 0.9):
    """A smaller PDF (identical objects merged, page streams compressed) when it is at most ``ratio`` of the
    original, else None. Never raises: the original is always a valid answer."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        return None
    try:
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
        for page in writer.pages:
            try:
                page.compress_content_streams()
            except Exception:
                pass
        writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        out = io.BytesIO()
        writer.write(out)
        smaller = out.getvalue()
    except Exception:
        return None
    return smaller if len(smaller) <= len(raw) * ratio else None

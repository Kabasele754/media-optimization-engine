"""Document (PDF) processor for Media Optimization Engineer."""
from __future__ import annotations

from ..base import ProcessorResult


class StandardDocumentProcessor:
    name = "standard_document"

    def supports(self, asset, profile_name: str) -> bool:
        return getattr(asset, "media_kind", "") == "document" or profile_name.startswith("document.")

    def process(self, asset, profile_name: str, force: bool = False) -> ProcessorResult:
        from ...services import generate_document_variants

        generate_document_variants(asset, profile_name=profile_name if profile_name.startswith("document.") else "document.pdf", force=force)
        return ProcessorResult(str(asset.pk), self.name, asset.status)

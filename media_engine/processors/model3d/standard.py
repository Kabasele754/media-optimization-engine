"""3D model (glTF binary) processor for Media Optimization Engineer."""
from __future__ import annotations

from ..base import ProcessorResult


class StandardModel3DProcessor:
    name = "standard_model3d"

    def supports(self, asset, profile_name: str) -> bool:
        return getattr(asset, "media_kind", "") == "model3d" or profile_name.startswith("model3d.")

    def process(self, asset, profile_name: str, force: bool = False) -> ProcessorResult:
        from ...services import generate_model3d_variants

        generate_model3d_variants(asset, profile_name=profile_name if profile_name.startswith("model3d.") else "model3d.glb", force=force)
        return ProcessorResult(str(asset.pk), self.name, asset.status)

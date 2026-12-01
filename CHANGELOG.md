# Unreleased - 3D models

- **3D models (glTF binary)**: the `model3d` media kind and `model3d.glb` profile. A `.glb` is validated (header, size, triangle limit), probed (meshes, triangles, textures, animations, extensions) and processed into lighter copies, `low` (512 px textures), `mobile` (1024 px) and `full` (2048 px), each kept only when it is lighter than the original. Textures shrink by halves (rules by image name; normal maps at half size, lossless), opaque colour maps become JPEG; geometry is packed (8-bit normals and tangents with `KHR_mesh_quantization`, 16-bit texture coordinates, 8-bit skin weights, 16-bit indices); unused data is dropped. Skins, animations and morph targets are kept.
- `build_manifest(asset, 'model3d.glb')` returns the variants with their sizes, `order` (lightest first), a `fallback`, and the model's triangles, meshes and animations.
- `media_engine.model3d_ops.extract_meshes` makes a file of only some named meshes (one dress or hairstyle out of a wardrobe) on the same skeleton.
- Compressed (Draco, meshopt, Basis) or external-buffer files are accepted and served as their original.
- See `docs/MODEL_3D.md`.

# 1.5.0 - documents, progressive panoramas, invitation audio

Stable release of the 1.5.0 candidates (rc1, rc2, rc3), already running in production hosts:

- **Documents (PDF)**: the `document` media kind and `document.pdf` profile: cover at card widths, WebP pictures of the first pages, a lighter PDF copy when it pays; manifests with page count and ratio; optional extra `[document]`. Without the extra a PDF is accepted and served as its original.
- **Panoramas**: immutable, fenced progressive builds (migration 0005); previews and complete base levels published early; cube levels keep the source detail (width / pi); `panorama.marzipano` and `panorama.cube` profiles declared.
- **Audio**: reusable invitation audio optimization (compact MP3 derivatives, manifests, processor routing).
- **Quality**: the document tests skip without the optional PDF libraries and CI installs them, so the suite runs everywhere.

Upgrading from 1.4.x: run `migrate` (0005); nothing else changes for images.

# 1.5.0rc3 - documents (PDF)

- Add the `document` media kind and the `document.pdf` profile: a PDF is validated (header, size, page limit), probed (page count, first page size) and processed into its cover at card widths (480 / 960 / 1440 WebP), pictures of its first pages (`document.pdf#p1`..`#p6`, 1000 px WebP) and, when it saves at least 10 %, a lighter PDF copy. The original is never replaced.
- `build_manifest(asset, 'document.pdf')` returns the cover (srcset-ready), the page pictures, the lighter copy, the page count and ratio, and the placeholder colours.
- New optional extra `media-optimization-engine[document]` (`pypdfium2`, `pypdf`); without it a PDF is still accepted and served as its original.
- `ingest_model_field(instance, field_name=..., profile='document.pdf')` binds a model's PDF like an image.

# 1.5.0rc2 - panorama detail, panorama profiles, invitation audio

- Cube level sizing keeps the source detail: largest face ≈ width / π (nearest power of two, rounding up from 75 %), so 5.7K–6.7K cameras reach 2048 px faces and 11K reaches 4096. `MEDIA_ENGINE_PANORAMA_CUBE_SIZING = 'quarter'` restores the historical width / 4 estimate. Existing builds are unchanged until they are regenerated (new fingerprint).
- Declare the `panorama.marzipano` and `panorama.cube` profiles: the processor and manifests supported them, but `ingest_uploaded_file(profile='panorama.marzipano')` raised `KeyError: Unknown media profile`, so hosts using that name never ingested a panorama.
- Add reusable invitation audio optimization: bounded audio ingestion, compact MP3 derivatives, manifests and processor routing (ffmpeg in the container).

# 1.5.0rc1 - panorama publication and performance

- Add immutable, fenced panorama build revisions and migration 0005.
- Publish previews and complete base levels early; keep previous complete builds online.
- Cache storage descriptors, not signed URLs; validate legacy version/level completeness.
- Support compact Marzipano descriptors with explicit storage-safe fallback.
- Bilinear banded conversion, resumed face/level skipping and batched tile metadata writes.
- Optional staged Celery preview/tile queues, bounded metrics and read-only diagnostics.
- See docs/PANORAMA_PERFORMANCE.md for rollout and compatibility constraints.

## 1.4.4
- Expanded media FileField path columns to 500 characters so Marzipano cubemap tile paths persist safely on PostgreSQL.
- Added migration 0004_expand_media_file_paths for existing installations.

# Changelog

## 1.4.0rc3 - 2026-09-25
- Broadened runtime compatibility for existing Django 4.2.30 / DRF 3.14 / Pillow 10.3 projects while keeping Django 5.2+ support.
- Added automatic host-field registration through `MEDIA_ENGINE_AUTO_FIELDS`.
- Added optional ImageField discovery for controlled migrations.
- Added `MEDIA_ENGINE_TASK_MODE=auto`: eager in DEBUG, Celery in production.
- Prevented unchanged bindings from triggering unnecessary regeneration.
- Added `media-engine-doctor` console entrypoint.
- Added TestPyPI/PyPI Trusted Publishing workflows and machine-readable integration context YAML.
- Updated package metadata for Achille Kabasele and MIT licensing.

## 1.3.2
- Added Marzipano-compatible multiresolution cubemap panorama pipeline.
- Added `PanoramaTile.face` and migration `0003_panorama_cube_tiles`.
- Added `panorama.marzipano` / `panorama.cube` profiles with progressive CubeGeometry tiles.
- Marzipano adapter exposes explicit tile URLs, preserving compatibility with local storage, S3 and R2.

## 1.3.1
- Added integration doctor management command.
- Added standalone Django consumer smoke project.
- Documented embedded Django installation contract.
- Added author and MIT metadata.

## 1.3.0 - Panorama Multires
- Added processor registry and media-kind dispatch.
- Added equirectangular panorama detection.
- Added multiresolution panorama pyramid and 512x512 AVIF/WebP tiles.
- Added panorama preview and generic manifest.
- Added optional cubemap conversion.
- Added Pannellum, Marzipano, Three.js and Flutter adapters.
- Added `audit_panorama_media` and `backfill_panorama_media`.
- Added `PanoramaTile` persistence and migration.

## 1.1.0 - Distributed Nodes
- Autonomous nodes, last-known-good control-plane configuration, API-key auth, discovery, failover documentation and publishing workflow.

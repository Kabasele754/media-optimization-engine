import hashlib
import io
from pathlib import Path
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction, IntegrityError
from django.utils import timezone
from .image_ops import normalized_image, dominant_color, make_blurhash, placeholder_data_url, resized, encode_with_budget
from .metrics import IMAGES_INGESTED, ORIGINAL_BYTES, VARIANTS_GENERATED, VARIANT_FAILURES, GENERATION_SECONDS, DERIVATIVE_BYTES
from .models import MediaAsset, MediaVariant
from .profiles import get_profile, requested_widths, all_formats
from .storage_paths import safe_extension, original_storage_name, derivative_storage_name
from .validators import inspect_upload, inspect_audio_upload, inspect_document_upload, inspect_model3d_upload
from .locks import cache_lock
from .runtime_config import effective_feature_flags


def ingest_uploaded_file(uploaded_file, *, owner_ref='', focal_x=None, focal_y=None, profile='default', enqueue=True, media_kind='', projection=''):
    requested_audio = media_kind == 'audio' or profile.startswith('audio.')
    requested_document = media_kind == 'document' or profile.startswith('document.')
    requested_model3d = media_kind == 'model3d' or profile.startswith('model3d.')
    profile_config = get_profile(profile)
    document_metadata = {}
    if requested_model3d:
        raw, fmt, mime, document_metadata = inspect_model3d_upload(uploaded_file, profile=profile_config)
        width = height = 0
        media_kind = 'model3d'
        audio_metadata = {}
    elif requested_document:
        raw, fmt, mime, document_metadata = inspect_document_upload(uploaded_file, profile=profile_config)
        # the first page's size at 72 dpi (points): the document's natural width and height
        width = int(round(document_metadata.get('page_width') or 0))
        height = int(round(document_metadata.get('page_height') or 0))
        media_kind = 'document'
        audio_metadata = {}
    elif requested_audio:
        raw, fmt, mime, audio_metadata = inspect_audio_upload(
            uploaded_file,
            profile=profile_config,
        )
        width = height = 0
        media_kind = 'audio'
    else:
        raw, fmt, mime, width, height = inspect_upload(uploaded_file)
        audio_metadata = {}
    sha = hashlib.sha256(raw).hexdigest()
    extension = safe_extension(fmt)
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)

    existing = MediaAsset.objects.filter(original_sha256=sha).first()
    if existing and getattr(settings, 'MEDIA_ENGINE_DEDUPLICATE', True):
        if enqueue:
            from .queueing import enqueue_asset
            transaction.on_commit(lambda: enqueue_asset(existing.id, profile=profile))
        return existing, False

    storage_name = original_storage_name(sha, extension)
    if not default_storage.exists(storage_name):
        default_storage.save(storage_name, ContentFile(raw))

    image = None
    detection = None
    if media_kind == 'document':
        image = _document_thumbnail(raw)
    elif media_kind == 'model3d':
        image = None  # no picture to read: a 3D model's preview is drawn by a viewer
    elif media_kind != 'audio':
        image = normalized_image(io.BytesIO(raw))
        from .processors.panorama.detect import detect_equirectangular
        detection = detect_equirectangular(width, height, getattr(image, 'info', {}) or {})
        if not media_kind:
            media_kind = 'panorama' if (profile.startswith('panorama.') or detection.is_panorama) else 'image'
        if media_kind == 'panorama' and not projection:
            projection = detection.projection or 'equirectangular'
        feature_flags = effective_feature_flags()
        auto_focal = feature_flags.get('auto_focal', getattr(settings, 'MEDIA_ENGINE_AUTO_FOCAL', False))
        if auto_focal and focal_x is None and focal_y is None:
            from .focal_detectors import detect_focal_point
            auto_x, auto_y = detect_focal_point(image)
            focal_x = auto_x
            focal_y = auto_y
    try:
        asset = MediaAsset.objects.create(
            original_sha256=sha,
            original_file=storage_name,
            original_name=Path(getattr(uploaded_file, 'name', '')).name,
            mime_type=mime,
            width=width,
            height=height,
            original_size=len(raw),
            media_kind=media_kind,
            projection=projection,
            processor=(
                'standard_model3d' if media_kind == 'model3d'
                else 'standard_document' if media_kind == 'document'
                else 'standard_audio' if media_kind == 'audio'
                else 'panorama_360' if media_kind == 'panorama'
                else 'standard_image'
            ),
            metadata_json=(
                document_metadata
                if media_kind in ('document', 'model3d')
                else audio_metadata
                if media_kind == 'audio'
                else {
                    'panorama_detection_confidence': detection.confidence,
                    'panorama_detection_reason': detection.reason,
                }
            ),
            dominant_color='' if image is None else dominant_color(image),
            blurhash='' if image is None else make_blurhash(image),
            placeholder_data_url='' if image is None else placeholder_data_url(image),
            focal_x=focal_x,
            focal_y=focal_y,
            processor_version=version,
            owner_ref=owner_ref,
        )
        created = True
        IMAGES_INGESTED.inc()
        ORIGINAL_BYTES.inc(len(raw))
    except IntegrityError:
        asset = MediaAsset.objects.get(original_sha256=sha)
        created = False
    if enqueue:
        from .queueing import enqueue_asset
        transaction.on_commit(lambda: enqueue_asset(asset.id, profile=profile))
    return asset, created


def generate_variant(asset, *, profile_name, width, fmt, force=False):
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    profile = get_profile(profile_name)
    lock_key = f'media-engine:{asset.id}:{version}:{profile_name}:{width}:{fmt}'
    with cache_lock(lock_key) as acquired:
        if not acquired:
            return None
        existing = MediaVariant.objects.filter(
            asset=asset,
            profile=profile_name,
            width=width,
            format=fmt,
            processor_version=version,
            status=MediaVariant.Status.READY,
        ).first()
        if existing and not force:
            return existing

        variant, _ = MediaVariant.objects.get_or_create(
            asset=asset,
            profile=profile_name,
            width=width,
            format=fmt,
            processor_version=version,
            defaults={'height': 0, 'status': MediaVariant.Status.PROCESSING},
        )
        variant.status = MediaVariant.Status.PROCESSING
        variant.last_error = ''
        variant.save(update_fields=['status', 'last_error', 'updated_at'])

        try:
            with default_storage.open(asset.original_file.name, 'rb') as source:
                image = normalized_image(source)
            work = resized(
                image,
                width,
                fit=profile.get('fit', 'contain'),
                aspect_ratio=profile.get('aspect_ratio'),
                focal_x=asset.focal_x,
                focal_y=asset.focal_y,
            )
            quality = profile.get('quality', {}).get(fmt, 75)
            target = profile.get('target_bytes', {}).get(width)
            with GENERATION_SECONDS.labels(format=fmt, profile=profile_name).time():
                encoded = encode_with_budget(work, fmt, quality, target_bytes=target)
            acquired.checkpoint(force=True)
            path = derivative_storage_name(asset.original_sha256, version, profile_name, width, fmt)
            if default_storage.exists(path):
                default_storage.delete(path)
            stored = default_storage.save(path, ContentFile(encoded.content))
            variant.file = stored
            variant.height = encoded.height
            variant.file_size = len(encoded.content)
            variant.quality = encoded.quality
            variant.status = MediaVariant.Status.READY
            variant.last_error = ''
            with acquired.guard():
                variant.save()
            VARIANTS_GENERATED.labels(format=fmt, profile=profile_name).inc()
            DERIVATIVE_BYTES.labels(format=fmt).inc(len(encoded.content))
            return variant
        except Exception as exc:
            variant.status = MediaVariant.Status.FAILED
            variant.last_error = str(exc)
            variant.save(update_fields=['status', 'last_error', 'updated_at'])
            VARIANT_FAILURES.labels(format=fmt, profile=profile_name).inc()
            raise


def _document_thumbnail(raw):
    """The first page small (for the placeholder colours), or None without the PDF libraries."""
    try:
        from .document_ops import render_pages

        for _, image in render_pages(raw, [1], 64):
            return image
    except Exception:
        return None
    return None


def document_page_profile(profile_name, page):
    """The variant profile of a page picture: ``document.pdf#p3``."""
    return f'{profile_name}#p{int(page)}'


def _save_document_variant(asset, *, profile, width, height, fmt, data, quality, version):
    path = derivative_storage_name(asset.original_sha256, version, profile.replace('#', '-'), width, fmt)
    if default_storage.exists(path):
        default_storage.delete(path)
    stored = default_storage.save(path, ContentFile(data))
    variant, _ = MediaVariant.objects.update_or_create(
        asset=asset, profile=profile, width=width, format=fmt, processor_version=version,
        defaults={'height': height, 'file': stored, 'file_size': len(data), 'quality': quality,
                  'status': MediaVariant.Status.READY, 'last_error': ''},
    )
    VARIANTS_GENERATED.labels(format=fmt, profile=profile.split('#', 1)[0]).inc()
    DERIVATIVE_BYTES.labels(format=fmt).inc(len(data))
    return variant


def generate_document_variants(asset, profile_name='document.pdf', force=False):
    """A PDF's cover at the profile's widths, pictures of its first pages, and a lighter copy when it pays."""
    from .document_ops import DocumentUnavailable, lighter_copy, render_pages

    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    profile = get_profile(profile_name)
    lock_key = f'media-engine:{asset.id}:{version}:{profile_name}:document'
    with cache_lock(lock_key) as acquired:
        if not acquired:
            return None
        ready = MediaVariant.objects.filter(asset=asset, profile=profile_name, processor_version=version,
                                            status=MediaVariant.Status.READY).exists()
        if ready and not force:
            return asset
        asset.status = MediaAsset.Status.PROCESSING
        asset.last_error = ''
        asset.save(update_fields=['status', 'last_error', 'updated_at'])
        try:
            with default_storage.open(asset.original_file.name, 'rb') as source:
                raw = source.read()
            quality = int((profile.get('quality') or {}).get('webp', 76))
            count = int((asset.metadata_json or {}).get('page_count') or 0)
            # the cover, at each width
            for width in profile.get('widths') or [960]:
                for _, image in render_pages(raw, [1], int(width)):
                    out = io.BytesIO()
                    image.save(out, 'WEBP', quality=quality, method=4)
                    _save_document_variant(asset, profile=profile_name, width=int(width), height=image.height,
                                           fmt='webp', data=out.getvalue(), quality=quality, version=version)
                acquired.checkpoint()
            # the first pages, as pictures
            pages = list(range(1, min(count or 1, int(profile.get('preview_pages') or 6)) + 1))
            for n, image in render_pages(raw, pages, int(profile.get('preview_width') or 1000)):
                out = io.BytesIO()
                image.save(out, 'WEBP', quality=quality, method=4)
                _save_document_variant(asset, profile=document_page_profile(profile_name, n), width=image.width,
                                       height=image.height, fmt='webp', data=out.getvalue(), quality=quality, version=version)
                acquired.checkpoint()
            # a lighter copy, kept only when it pays
            smaller = lighter_copy(raw, ratio=float(profile.get('lighter_ratio') or 0.9))
            if smaller:
                _save_document_variant(asset, profile=profile_name, width=0, height=0, fmt='pdf',
                                       data=smaller, quality=0, version=version)
            metadata = dict(asset.metadata_json or {})
            metadata.update({'lighter_bytes': len(smaller) if smaller else 0, 'preview_pages': len(pages)})
            asset.metadata_json = metadata
            asset.status = MediaAsset.Status.READY
            asset.last_error = ''
            asset.processed_at = timezone.now()
            asset.processor_version = version
            with acquired.guard():
                asset.save(update_fields=['status', 'last_error', 'processed_at', 'processor_version',
                                          'metadata_json', 'updated_at'])
        except DocumentUnavailable as exc:
            # without the optional libraries the original stays the answer
            asset.status = MediaAsset.Status.READY
            asset.last_error = str(exc)
            asset.save(update_fields=['status', 'last_error', 'updated_at'])
        except Exception as exc:
            asset.status = MediaAsset.Status.FAILED
            asset.last_error = str(exc)
            asset.save(update_fields=['status', 'last_error', 'updated_at'])
            VARIANT_FAILURES.labels(format='webp', profile=profile_name).inc()
            raise
        from .manifest import invalidate_manifest
        invalidate_manifest(asset.id)
        return asset


def model3d_variant_profile(profile_name, variant):
    return f'{profile_name}#{variant}'


def generate_model3d_variants(asset, profile_name='model3d.glb', force=False):
    """The profile's lighter copies of a glTF binary (``low``, ``mobile``...), each kept only when it is
    lighter than the original. A model this engine cannot rewrite (compressed buffers) stays its original."""
    from .model3d_ops import Model3DUnsupported, lighter_glb

    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    profile = get_profile(profile_name)
    lock_key = f'media-engine:{asset.id}:{version}:{profile_name}:model3d'
    with cache_lock(lock_key) as acquired:
        if not acquired:
            return None
        ready = MediaVariant.objects.filter(asset=asset, profile__startswith=profile_name + '#', processor_version=version,
                                            status=MediaVariant.Status.READY).exists()
        if ready and not force:
            return asset
        asset.status = MediaAsset.Status.PROCESSING
        asset.last_error = ''
        asset.save(update_fields=['status', 'last_error', 'updated_at'])
        try:
            with default_storage.open(asset.original_file.name, 'rb') as source:
                raw = source.read()
            reports = {}
            for name, options in (profile.get('variants') or {}).items():
                out, report = lighter_glb(
                    raw,
                    max_texture=int(options.get('max_texture') or 1024),
                    texture_rules=[tuple(rule) for rule in options.get('texture_rules') or []],
                    jpeg_quality=int(options.get('jpeg_quality') or 82),
                    quantize=bool(options.get('quantize', True)),
                    normal_texture=options.get('normal_texture'),
                )
                reports[name] = {'bytes': len(out), 'kept': len(out) < len(raw), 'textures': len(report['textures'])}
                if len(out) < len(raw):
                    _save_document_variant(asset, profile=model3d_variant_profile(profile_name, name),
                                           width=int(options.get('max_texture') or 0), height=0, fmt='glb',
                                           data=out, quality=int(options.get('jpeg_quality') or 0), version=version)
                acquired.checkpoint()
            metadata = dict(asset.metadata_json or {})
            metadata['variants'] = reports
            asset.metadata_json = metadata
            asset.status = MediaAsset.Status.READY
            asset.last_error = ''
            asset.processed_at = timezone.now()
            asset.processor_version = version
            with acquired.guard():
                asset.save(update_fields=['status', 'last_error', 'processed_at', 'processor_version',
                                          'metadata_json', 'updated_at'])
        except Model3DUnsupported as exc:
            asset.status = MediaAsset.Status.READY  # served as its original
            asset.last_error = str(exc)
            asset.save(update_fields=['status', 'last_error', 'updated_at'])
        except Exception as exc:
            asset.status = MediaAsset.Status.FAILED
            asset.last_error = str(exc)
            asset.save(update_fields=['status', 'last_error', 'updated_at'])
            VARIANT_FAILURES.labels(format='glb', profile=profile_name).inc()
            raise
        from .manifest import invalidate_manifest
        invalidate_manifest(asset.id)
        return asset


def generate_audio_variant(asset, profile_name='audio.invitation', force=False):
    from .audio_ops import transcode_audio_bytes

    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    profile = get_profile(profile_name)
    fmt = str(profile.get('fallback_format') or 'mp3').lower()
    bitrate = max(48, min(int(profile.get('bitrate_kbps') or 96), 192))
    lock_key = f'media-engine:{asset.id}:{version}:{profile_name}:audio:{fmt}'

    with cache_lock(lock_key) as acquired:
        if not acquired:
            return None
        existing = MediaVariant.objects.filter(
            asset=asset,
            profile=profile_name,
            width=0,
            format=fmt,
            processor_version=version,
            status=MediaVariant.Status.READY,
        ).first()
        if existing and not force:
            return existing

        variant, _ = MediaVariant.objects.get_or_create(
            asset=asset,
            profile=profile_name,
            width=0,
            format=fmt,
            processor_version=version,
            defaults={'height': 0, 'status': MediaVariant.Status.PROCESSING},
        )
        variant.status = MediaVariant.Status.PROCESSING
        variant.last_error = ''
        variant.save(update_fields=['status', 'last_error', 'updated_at'])

        asset.status = MediaAsset.Status.PROCESSING
        asset.last_error = ''
        asset.save(update_fields=['status', 'last_error', 'updated_at'])

        try:
            with default_storage.open(asset.original_file.name, 'rb') as source:
                raw = source.read()
            suffix = Path(asset.original_file.name).suffix or '.mp3'
            encoded, metadata = transcode_audio_bytes(
                raw,
                source_suffix=suffix,
                profile=profile,
            )
            acquired.checkpoint(force=True)
            path = derivative_storage_name(
                asset.original_sha256,
                version,
                profile_name,
                0,
                fmt,
            )
            if default_storage.exists(path):
                default_storage.delete(path)
            stored = default_storage.save(path, ContentFile(encoded))
            variant.file = stored
            variant.height = 0
            variant.file_size = len(encoded)
            variant.quality = bitrate
            variant.status = MediaVariant.Status.READY
            variant.last_error = ''
            with acquired.guard():
                variant.save()

            asset.status = MediaAsset.Status.READY
            asset.last_error = ''
            asset.processed_at = timezone.now()
            asset.processor_version = version
            metadata_json = dict(asset.metadata_json or {})
            metadata_json.update({
                'optimized_duration_ms': metadata.get('duration_ms', 0),
                'optimized_bitrate_kbps': bitrate,
                'optimized_bytes': len(encoded),
            })
            asset.metadata_json = metadata_json
            asset.save(update_fields=[
                'status', 'last_error', 'processed_at',
                'processor_version', 'metadata_json', 'updated_at',
            ])
            VARIANTS_GENERATED.labels(format=fmt, profile=profile_name).inc()
            DERIVATIVE_BYTES.labels(format=fmt).inc(len(encoded))
            from .manifest import invalidate_manifest
            invalidate_manifest(asset.id)
            return variant
        except Exception as exc:
            variant.status = MediaVariant.Status.FAILED
            variant.last_error = str(exc)
            variant.save(update_fields=['status', 'last_error', 'updated_at'])
            asset.status = MediaAsset.Status.FAILED
            asset.last_error = str(exc)
            asset.save(update_fields=['status', 'last_error', 'updated_at'])
            VARIANT_FAILURES.labels(format=fmt, profile=profile_name).inc()
            raise


def generate_standard_variants(asset, profile_name='default', force=False):
    profile = get_profile(profile_name)
    expected = []
    errors = []
    asset.status = MediaAsset.Status.PROCESSING
    asset.last_error = ''
    asset.save(update_fields=['status', 'last_error', 'updated_at'])
    for width in requested_widths(profile, asset.width):
        for fmt in all_formats(profile):
            expected.append((width, fmt))
            try:
                generate_variant(asset, profile_name=profile_name, width=width, fmt=fmt, force=force)
            except Exception as exc:
                errors.append(f'{width}.{fmt}: {exc}')

    ready_count = MediaVariant.objects.filter(
        asset=asset,
        profile=profile_name,
        processor_version=getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1),
        status=MediaVariant.Status.READY,
    ).count()
    asset.status = MediaAsset.Status.READY if ready_count >= len(expected) and not errors else (MediaAsset.Status.PARTIAL if ready_count else MediaAsset.Status.FAILED)
    asset.last_error = '\n'.join(errors[-20:])
    asset.processed_at = timezone.now()
    asset.processor_version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    asset.save(update_fields=['status', 'last_error', 'processed_at', 'processor_version', 'updated_at'])
    from .manifest import invalidate_manifest
    invalidate_manifest(asset.id)
    return asset


def generate_all_variants(asset, profile_name='default', force=False):
    from .processors.registry import get_processor
    processor = get_processor(asset, profile_name)
    return processor.process(asset, profile_name, force=force)

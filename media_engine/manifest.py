from django.conf import settings
from django.core.cache import cache
from .models import MediaAsset, MediaVariant
from .profiles import get_profile


def manifest_cache_key(asset_id, profile='default'):
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    from .processors.panorama.manifest import cache_namespace
    return f'media-engine:manifest:{cache_namespace()}:v{version}:{asset_id}:{profile}'


def invalidate_manifest(asset_id):
    profiles = set(getattr(settings, 'MEDIA_ENGINE_PROFILES', {}).keys())
    profiles.update({'audio.invitation', 'document.pdf', 'model3d.glb', 'panorama.multires', 'panorama.preview', 'panorama.marzipano', 'panorama.cube'})
    for profile in profiles:
        cache.delete(manifest_cache_key(asset_id, profile))


def public_url(file_field):
    url = file_field.url
    cdn = getattr(settings, 'MEDIA_ENGINE_CDN_BASE_URL', '')
    if cdn and url.startswith('/'):
        return f'{cdn}{url}'
    return url


def _standard_manifest(asset, profile):
    profile_cfg = get_profile(profile)
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    variants = MediaVariant.objects.filter(
        asset=asset,
        profile=profile,
        processor_version=version,
        status=MediaVariant.Status.READY,
    ).order_by('width')
    grouped = {}
    for variant in variants:
        grouped.setdefault(variant.format, []).append({
            'width': variant.width,
            'height': variant.height,
            'url': public_url(variant.file),
            'bytes': variant.file_size,
            'quality': variant.quality,
        })
    fallback_format = profile_cfg.get('fallback_format', 'jpeg')
    fallback = (grouped.get(fallback_format) or grouped.get('webp') or grouped.get('avif') or [])[-1:] or None
    return {
        'id': str(asset.id),
        'status': asset.status,
        'media_kind': asset.media_kind,
        'projection': asset.projection,
        'sha256': asset.original_sha256,
        'width': asset.width,
        'height': asset.height,
        'dominant_color': asset.dominant_color,
        'blurhash': asset.blurhash,
        'placeholder_data_url': asset.placeholder_data_url,
        'profile': profile,
        'processor': asset.processor,
        'processor_version': version,
        'variants': grouped,
        'fallback': fallback[0] if fallback else None,
        'original_url': public_url(asset.original_file) if getattr(settings, 'MEDIA_ENGINE_PUBLIC_ORIGINAL_FALLBACK', False) else None,
    }


def _audio_manifest(asset, profile):
    profile_cfg = get_profile(profile)
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    variant = (
        MediaVariant.objects
        .filter(
            asset=asset,
            profile=profile,
            processor_version=version,
            status=MediaVariant.Status.READY,
        )
        .order_by('-updated_at')
        .first()
    )
    fallback = None
    if variant:
        fallback = {
            'url': public_url(variant.file),
            'bytes': variant.file_size,
            'format': variant.format,
            'bitrate_kbps': variant.quality,
        }
    metadata = dict(asset.metadata_json or {})
    return {
        'id': str(asset.id),
        'status': asset.status,
        'media_kind': 'audio',
        'sha256': asset.original_sha256,
        'profile': profile,
        'processor': asset.processor,
        'processor_version': version,
        'duration_ms': (
            metadata.get('optimized_duration_ms')
            or metadata.get('duration_ms')
            or 0
        ),
        'bitrate_kbps': (
            metadata.get('optimized_bitrate_kbps')
            or int((metadata.get('bit_rate') or 0) / 1000)
        ),
        'fallback': fallback,
        'variants': {
            str(profile_cfg.get('fallback_format') or 'mp3'): [fallback]
            if fallback else []
        },
        'original_url': (
            public_url(asset.original_file)
            if getattr(settings, 'MEDIA_ENGINE_PUBLIC_ORIGINAL_FALLBACK', False)
            else None
        ),
    }


def _document_manifest(asset, profile):
    """A PDF: its cover (srcset-ready widths), pictures of its first pages, a lighter copy, its page count."""
    from .services import document_page_profile

    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    ready = list(MediaVariant.objects.filter(asset=asset, processor_version=version, status=MediaVariant.Status.READY,
                                             profile__startswith=profile).order_by('width'))
    cover = [{'width': v.width, 'height': v.height, 'url': public_url(v.file), 'bytes': v.file_size}
             for v in ready if v.profile == profile and v.format == 'webp']
    lighter = next(({'url': public_url(v.file), 'bytes': v.file_size} for v in ready if v.profile == profile and v.format == 'pdf'), None)
    pages = []
    for v in ready:
        if v.profile.startswith(profile + '#p') and v.format == 'webp':
            try:
                n = int(v.profile.rsplit('#p', 1)[1])
            except ValueError:
                continue
            pages.append({'page': n, 'width': v.width, 'height': v.height, 'url': public_url(v.file), 'bytes': v.file_size})
    pages.sort(key=lambda p: p['page'])
    metadata = dict(asset.metadata_json or {})
    width, height = metadata.get('page_width') or asset.width, metadata.get('page_height') or asset.height
    return {
        'id': str(asset.id),
        'status': asset.status,
        'media_kind': 'document',
        'sha256': asset.original_sha256,
        'profile': profile,
        'processor': asset.processor,
        'processor_version': version,
        'mime_type': asset.mime_type,
        'bytes': asset.original_size,
        'page_count': int(metadata.get('page_count') or 0),
        'page_ratio': round(float(height) / float(width), 4) if width else None,
        'placeholder': asset.placeholder_data_url or None,
        'dominant_color': asset.dominant_color or None,
        'cover': cover,
        'fallback': cover[-1] if cover else None,
        'variants': {'webp': cover},
        'pages': pages,
        'lighter': lighter,
        'original_url': public_url(asset.original_file) if getattr(settings, 'MEDIA_ENGINE_PUBLIC_ORIGINAL_FALLBACK', False) else None,
    }


def _model3d_manifest(asset, profile):
    """A 3D model: its lighter copies by name (``low``, ``mobile``...), each with its size, and what it holds."""
    version = getattr(settings, 'MEDIA_ENGINE_PIPELINE_VERSION', 1)
    ready = MediaVariant.objects.filter(asset=asset, processor_version=version, status=MediaVariant.Status.READY,
                                        profile__startswith=profile + '#', format='glb')
    variants = {}
    for v in ready:
        name = v.profile.split('#', 1)[1]
        variants[name] = {'url': public_url(v.file), 'bytes': v.file_size, 'max_texture': v.width}
    metadata = dict(asset.metadata_json or {})
    original_url = public_url(asset.original_file) if getattr(settings, 'MEDIA_ENGINE_PUBLIC_ORIGINAL_FALLBACK', False) else None
    # the lightest copy first, so a client on a slow network can take the first one
    order = sorted(variants, key=lambda n: variants[n]['bytes'])
    return {
        'id': str(asset.id),
        'status': asset.status,
        'media_kind': 'model3d',
        'sha256': asset.original_sha256,
        'profile': profile,
        'processor': asset.processor,
        'processor_version': version,
        'mime_type': asset.mime_type,
        'bytes': asset.original_size,
        'triangles': int(metadata.get('triangles') or 0),
        'meshes': list(metadata.get('meshes') or []),
        'animations': list(metadata.get('animations') or []),
        'variants': variants,
        'order': order,
        'fallback': variants[order[0]] if order else ({'url': original_url, 'bytes': asset.original_size} if original_url else None),
        'original_url': original_url,
    }


def build_manifest(asset_or_id, profile='default', *, compact=False):
    asset = asset_or_id if isinstance(asset_or_id, MediaAsset) else MediaAsset.objects.get(pk=asset_or_id)
    if asset.media_kind == 'audio' or profile.startswith('audio.'):
        key = manifest_cache_key(asset.id, profile)
        cached = cache.get(key)
        if cached:
            return cached
        result = _audio_manifest(asset, profile)
        cache.set(key, result, 3600)
        return result
    if asset.media_kind == 'model3d' or profile.startswith('model3d.'):
        profile = profile if profile.startswith('model3d.') else 'model3d.glb'
        key = manifest_cache_key(asset.id, profile)
        cached = cache.get(key)
        if cached:
            return cached
        result = _model3d_manifest(asset, profile)
        if asset.status == MediaAsset.Status.READY:
            cache.set(key, result, 3600)
        return result
    if asset.media_kind == 'document' or profile.startswith('document.'):
        profile = profile if profile.startswith('document.') else 'document.pdf'
        key = manifest_cache_key(asset.id, profile)
        cached = cache.get(key)
        if cached:
            return cached
        result = _document_manifest(asset, profile)
        if asset.status == MediaAsset.Status.READY:
            cache.set(key, result, 3600)
        return result
    if asset.media_kind == 'panorama' or profile.startswith('panorama.'):
        from .processors.panorama.manifest import panorama_manifest
        # Cache storage-key snapshots, not incomplete responses or signed URLs.
        return panorama_manifest(asset, profile=profile if profile.startswith('panorama.') else 'panorama.multires', compact=compact)
    key = manifest_cache_key(asset.id, profile)
    cached = cache.get(key)
    if cached:
        return cached
    result = _standard_manifest(asset, profile)
    cache.set(key, result, 3600)
    return result

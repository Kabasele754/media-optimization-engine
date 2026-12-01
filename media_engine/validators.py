import io
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image
from .audio_ops import AUDIO_EXTENSIONS, AUDIO_MIME_BY_EXTENSION, probe_audio_bytes
try:
    import pillow_avif  # noqa: F401
except Exception:
    pillow_avif = None

ALLOWED_FORMATS = {'JPEG', 'PNG', 'WEBP', 'AVIF', 'MPO'}
MIME_BY_FORMAT = {
    'JPEG': 'image/jpeg',
    'MPO': 'image/jpeg',
    'PNG': 'image/png',
    'WEBP': 'image/webp',
    'AVIF': 'image/avif',
}


def inspect_upload(uploaded_file):
    max_bytes = getattr(settings, 'MEDIA_ENGINE_MAX_UPLOAD_BYTES', 25 * 1024 * 1024)
    if uploaded_file.size > max_bytes:
        raise ValidationError(f'Image exceeds maximum upload size of {max_bytes} bytes.')

    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    try:
        image = Image.open(io.BytesIO(raw))
        image.verify()
        image = Image.open(io.BytesIO(raw))
        fmt = (image.format or '').upper()
        if fmt not in ALLOWED_FORMATS:
            raise ValidationError(f'Unsupported image format: {fmt or "unknown"}')
        # Pillow reports some JPEG containers as MPO. For optimization purposes,
        # the primary frame is a normal JPEG-compatible raster and can safely
        # enter the standard image pipeline.
        if fmt == 'MPO':
            fmt = 'JPEG'
        width, height = image.size
        max_pixels = getattr(settings, 'MEDIA_ENGINE_MAX_PIXELS', 50_000_000)
        if width * height > max_pixels:
            raise ValidationError(f'Image exceeds maximum pixel count of {max_pixels}.')
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError('Invalid or corrupted image.') from exc
    return raw, fmt, MIME_BY_FORMAT[fmt], width, height


def inspect_audio_upload(uploaded_file, *, profile=None):
    profile = profile or {}
    max_bytes = getattr(settings, 'MEDIA_ENGINE_MAX_AUDIO_UPLOAD_BYTES', 20 * 1024 * 1024)
    if uploaded_file.size > max_bytes:
        raise ValidationError(f'Audio exceeds maximum upload size of {max_bytes} bytes.')

    extension = Path(getattr(uploaded_file, 'name', '') or '').suffix.lower().lstrip('.')
    if extension not in AUDIO_EXTENSIONS:
        raise ValidationError('Unsupported audio format.')

    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    metadata = probe_audio_bytes(raw, suffix='.' + extension)

    max_duration = int(profile.get('max_duration_seconds') or 600)
    if metadata['duration_ms'] > max_duration * 1000:
        raise ValidationError(f'Audio exceeds maximum duration of {max_duration} seconds.')

    return raw, extension.upper(), AUDIO_MIME_BY_EXTENSION[extension], metadata


def inspect_model3d_upload(uploaded_file, *, profile=None):
    """A glTF binary upload: (raw bytes, 'GLB', mime, metadata from ``probe_glb``)."""
    from .model3d_ops import MODEL3D_EXTENSIONS, MODEL3D_MIME_BY_EXTENSION, looks_like_glb, probe_glb

    profile = profile or {}
    max_bytes = int(profile.get('max_upload_bytes') or getattr(settings, 'MEDIA_ENGINE_MAX_MODEL3D_UPLOAD_BYTES', 100 * 1024 * 1024))
    if uploaded_file.size > max_bytes:
        raise ValidationError(f'3D model exceeds maximum upload size of {max_bytes} bytes.')
    extension = Path(getattr(uploaded_file, 'name', '') or '').suffix.lower().lstrip('.')
    if extension and extension not in MODEL3D_EXTENSIONS:
        raise ValidationError('Unsupported 3D model format (glTF binary .glb expected).')
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    if not looks_like_glb(raw):
        raise ValidationError('Invalid or corrupted 3D model.')
    try:
        metadata = probe_glb(raw)
    except ValueError as exc:
        raise ValidationError('Invalid or corrupted 3D model.') from exc
    max_triangles = int(profile.get('max_triangles') or 2000000)
    if metadata['triangles'] > max_triangles:
        raise ValidationError(f'3D model exceeds maximum of {max_triangles} triangles.')
    return raw, 'GLB', MODEL3D_MIME_BY_EXTENSION['glb'], metadata


def inspect_document_upload(uploaded_file, *, profile=None):
    """A PDF upload: (raw bytes, 'PDF', mime, metadata with page_count and the first page's size in points)."""
    from .document_ops import DOCUMENT_EXTENSIONS, DOCUMENT_MIME_BY_EXTENSION, DocumentUnavailable, looks_like_pdf, probe_pdf

    profile = profile or {}
    max_bytes = int(profile.get('max_upload_bytes') or getattr(settings, 'MEDIA_ENGINE_MAX_DOCUMENT_UPLOAD_BYTES', 50 * 1024 * 1024))
    if uploaded_file.size > max_bytes:
        raise ValidationError(f'Document exceeds maximum upload size of {max_bytes} bytes.')
    extension = Path(getattr(uploaded_file, 'name', '') or '').suffix.lower().lstrip('.')
    if extension and extension not in DOCUMENT_EXTENSIONS:
        raise ValidationError('Unsupported document format.')
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    if not looks_like_pdf(raw):
        raise ValidationError('Invalid or corrupted PDF.')
    try:
        metadata = probe_pdf(raw)
    except DocumentUnavailable:
        metadata = {'page_count': 0, 'page_width': 0, 'page_height': 0}
    except ValueError as exc:
        raise ValidationError('Invalid or corrupted PDF.') from exc
    max_pages = int(profile.get('max_pages') or 2000)
    if metadata['page_count'] > max_pages:
        raise ValidationError(f'Document exceeds maximum of {max_pages} pages.')
    return raw, 'PDF', DOCUMENT_MIME_BY_EXTENSION['pdf'], metadata

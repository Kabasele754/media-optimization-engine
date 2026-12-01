from django.conf import settings

DEFAULT_PROFILES = {
    'default': {
        'widths': [320, 480, 640, 960, 1280, 1600],
        'formats': ['avif', 'webp'],
        'fallback_format': 'jpeg',
        'fit': 'contain',
        'quality': {'avif': 52, 'webp': 72, 'jpeg': 80},
        'target_bytes': {},
    },
    'avatar': {
        'widths': [96, 192, 384],
        'formats': ['avif', 'webp'],
        'fallback_format': 'jpeg',
        'fit': 'cover',
        'aspect_ratio': [1, 1],
        'quality': {'avif': 48, 'webp': 68, 'jpeg': 78},
        'target_bytes': {96: 25000, 192: 40000, 384: 70000},
    },
    'card': {
        'widths': [320, 480, 640, 768],
        'formats': ['avif', 'webp'],
        'fallback_format': 'jpeg',
        'fit': 'cover',
        'aspect_ratio': [4, 3],
        'quality': {'avif': 50, 'webp': 70, 'jpeg': 80},
        'target_bytes': {320: 45000, 480: 70000, 640: 95000, 768: 120000},
    },
    'hero': {
        'widths': [640, 960, 1280, 1600, 1920],
        'formats': ['avif', 'webp'],
        'fallback_format': 'jpeg',
        'fit': 'cover',
        'aspect_ratio': [16, 9],
        'quality': {'avif': 56, 'webp': 76, 'jpeg': 84},
        'target_bytes': {640: 120000, 960: 170000, 1280: 220000, 1600: 300000, 1920: 360000},
    },
    'audio.invitation': {
        'widths': [],
        'formats': ['mp3'],
        'fallback_format': 'mp3',
        'kind': 'audio',
        'bitrate_kbps': 96,
        'sample_rate': 44100,
        'channels': 2,
        'max_duration_seconds': 600,
    },
    'document.pdf': {
        # a PDF: its cover (first page) at card sizes, pictures of its first pages, a lighter copy when it pays
        'widths': [480, 960, 1440],
        'formats': ['webp'],
        'fallback_format': 'webp',
        'kind': 'document',
        'quality': {'webp': 76},
        'preview_pages': 6,
        'preview_width': 1000,
        'lighter_ratio': 0.9,
        'max_pages': 2000,
    },
    'model3d.glb': {
        # a 3D model (glTF binary): lighter copies for phones and slow networks, the original for big screens.
        # Each variant: largest texture side, rules by image name (first match wins), JPEG quality for opaque
        # colour maps; normal maps are capped at half the variant's size. Geometry is packed in every variant.
        'widths': [],
        'formats': ['glb'],
        'fallback_format': 'glb',
        'kind': 'model3d',
        'variants': {
            'low': {'max_texture': 512, 'jpeg_quality': 72, 'texture_rules': [[r'eye|lash|brow', 128]]},
            'mobile': {'max_texture': 1024, 'jpeg_quality': 82,
                       'texture_rules': [[r'eye(?!lash|brow)', 256], [r'lash|brow', 256]]},
            'full': {'max_texture': 2048, 'jpeg_quality': 90, 'texture_rules': []},
        },
        'max_upload_bytes': 100 * 1024 * 1024,
        'max_triangles': 2000000,
    },
    'panorama.preview': {
        'widths': [1024],
        'formats': ['webp'],
        'fallback_format': 'jpeg',
        'fit': 'contain',
        'quality': {'webp': 58, 'jpeg': 72},
        'target_bytes': {1024: 140000},
    },
    'panorama.multires': {
        'widths': [],
        'formats': ['avif', 'webp'],
        'fallback_format': 'webp',
        'fit': 'contain',
        'quality': {'avif': 52, 'webp': 72},
        'target_bytes': {},
        'tile_size': 512,
        'projection': 'equirectangular',
    },
    # Cube pyramids (Marzipano and generic cube viewers). Geometry, format and quality
    # come from the MEDIA_ENGINE_PANORAMA_CUBE_* settings (see publication.build_config);
    # the entries exist so that ingest_uploaded_file(profile=...) accepts these names.
    'panorama.marzipano': {
        'widths': [],
        'formats': ['webp'],
        'fallback_format': 'webp',
        'fit': 'contain',
        'quality': {'webp': 72},
        'target_bytes': {},
        'tile_size': 512,
        'projection': 'equirectangular',
        'layout': 'cube-multires',
    },
    'panorama.cube': {
        'widths': [],
        'formats': ['webp'],
        'fallback_format': 'webp',
        'fit': 'contain',
        'quality': {'webp': 72},
        'target_bytes': {},
        'tile_size': 512,
        'projection': 'equirectangular',
        'layout': 'cube-multires',
    },
}


def get_profile(name):
    profiles = DEFAULT_PROFILES.copy()
    profiles.update(getattr(settings, 'MEDIA_ENGINE_PROFILES', {}) or {})
    if name not in profiles:
        raise KeyError(f'Unknown media profile: {name}')
    return profiles[name]


def requested_widths(profile, original_width):
    return [w for w in profile.get('widths', []) if w <= original_width] or [min(original_width, max(profile.get('widths', [original_width])))]


def all_formats(profile):
    formats = list(profile.get('formats', []))
    fallback = profile.get('fallback_format')
    if fallback and fallback not in formats:
        formats.append(fallback)
    return formats

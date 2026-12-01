# Media Optimization Engineer 1.5

[![PyPI version](https://img.shields.io/pypi/v/media-optimization-engine?label=PyPI)](https://pypi.org/project/media-optimization-engine/)
[![Python versions](https://img.shields.io/pypi/pyversions/media-optimization-engine)](https://pypi.org/project/media-optimization-engine/)
[![Validate](https://github.com/Kabasele754/media-optimization-engine/actions/workflows/validate.yml/badge.svg?branch=master)](https://github.com/Kabasele754/media-optimization-engine/actions/workflows/validate.yml)
[![Django compatibility](https://github.com/Kabasele754/media-optimization-engine/actions/workflows/django-compatibility.yml/badge.svg?branch=master)](https://github.com/Kabasele754/media-optimization-engine/actions/workflows/django-compatibility.yml)
[![License: MIT](https://img.shields.io/github/license/Kabasele754/media-optimization-engine)](LICENSE)
[![PyPI downloads / month](https://api.pepy.tech/badge/media-optimization-engine/month)](https://pepy.tech/projects/media-optimization-engine)
[![GHCR image](https://img.shields.io/badge/GHCR-container%20image-2496ED?logo=docker&logoColor=white)](https://github.com/Kabasele754/media-optimization-engine/pkgs/container/media-optimization-engine)

Media Optimization Engineer (MOE) is a reusable Django/Python package for image optimization, responsive delivery, and 360-degree media processing.

The public package is intentionally application-agnostic. It does not depend on any consuming project's themes, tenants, brands, business models, or private infrastructure.

## Packages and adoption

MOE is distributed through two independent channels:

- **[PyPI](https://pypi.org/project/media-optimization-engine/)**: install the Python/Django package with `pip`. The PyPI version and monthly-download badges above follow this distribution.
- **[GitHub Container Registry (GHCR)](https://github.com/Kabasele754/media-optimization-engine/pkgs/container/media-optimization-engine)**: pull the separately published container image. Check the package page for its displayed download count.

Download counters measure download events, **not unique developers, installations, or active production users**. CI jobs, repeated installs, and server redeployments may contribute. PyPI and GHCR figures must not be added together as a count of users.

For dashboard links, interpretation, and a lightweight monthly tracking template, see **[Adoption and download metrics](docs/ADOPTION_METRICS.md)**.

## Core capabilities

### Standard images

- automatic ImageField / FileField integration;
- immutable originals;
- AVIF, WebP and JPEG derivatives;
- responsive width sets;
- semantic profiles such as avatar, card, hero, and default;
- focal-point aware crops;
- dominant color, BlurHash and lightweight placeholders;
- SHA-256 deduplication;
- local, S3-compatible and Cloudflare R2 storage;
- Redis/Celery processing when enabled;
- CDN-ready derivative URLs;
- Django template tags for responsive rendering.

### Invitation audio

- bounded audio upload validation with ffprobe;
- SHA-256 deduplication and immutable originals;
- a reusable `audio.invitation` profile;
- browser-safe MP3 derivatives at a compact default bitrate;
- Celery/inline processing through the same autonomous pipeline;
- manifest delivery with duration, bitrate and optimized URL;
- ffmpeg/ffprobe are the only system-level runtime requirements for audio processing.

### 360 panoramas

- equirectangular panorama support;
- progressive preview;
- multiresolution pyramids;
- tiled AVIF/WebP delivery;
- generic manifests;
- Pannellum, Marzipano and Three.js adapters;
- optional cubemap generation.

## Install

~~~bash
pip install media-optimization-engine
~~~

Optional extras:

~~~bash
pip install "media-optimization-engine[document]"   # PDF documents: cover, page pictures, lighter copy
pip install "media-optimization-engine[all]"        # every extra (Celery, Postgres, S3/R2, metrics, documents)
~~~

## Django setup

~~~python
# settings.py
INSTALLED_APPS = [
    # ...
    "rest_framework",
    "media_engine",
]

MEDIA_ENGINE_TASK_MODE = "auto"

MEDIA_ENGINE_AUTO_FIELDS = {
    "articles.Article": {
        "cover_image": {
            "profile": "hero",
            "role": "hero",
        },
    },
    "accounts.Profile": {
        "photo": {
            "profile": "avatar",
            "role": "content",
        },
    },
    "organizations.Organization": {
        "logo": {
            "profile": "default",
            "role": "content",
        },
    },
}
~~~

~~~python
# urls.py
from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("media_engine.urls")),
]
~~~

Then:

~~~bash
python manage.py migrate
python manage.py media_engine_doctor
~~~

## Django template rendering

For normal model fields, use the high-level media_image tag:

~~~django
{% load responsive_media %}

{% media_image article "cover_image"
    alt=article.title
    css_class="article-hero"
    sizes="(max-width: 768px) 100vw, 1200px"
%}
~~~

MOE resolves the field's MediaBinding, generates a responsive picture with available AVIF/WebP sources, preserves the image's CSS classes, and falls back to the original field URL only when no processed binding is available.

For invitation soundtracks, ingest the upload with `profile="audio.invitation"` and `media_kind="audio"`. The returned manifest exposes a compact MP3 fallback suitable for an HTML `<audio>` element.

### Logo or footer image

~~~django
{% load responsive_media %}

{% media_image organization "logo"
    alt=organization.name
    css_class="site-logo"
    sizes="240px"
%}
~~~

### Card grid

~~~django
{% load responsive_media %}

{% for article in articles %}
  <article class="article-card">
    {% media_image article "cover_image"
        alt=article.title
        css_class="article-card__image"
        sizes="(max-width: 640px) 92vw, (max-width: 1100px) 45vw, 360px"
    %}
    <h2>{{ article.title }}</h2>
  </article>
{% endfor %}
~~~

### Direct binding rendering

Advanced integrations can render a known asset directly:

~~~django
{% load responsive_media %}

{% responsive_image binding.asset
    profile=binding.profile
    role=binding.role
    alt=object.title
    css_class="media-object"
    picture_class="media-object-picture"
    sizes="100vw"
%}
~~~

### One optimized URL

For Open Graph metadata, CSS backgrounds, emails, or APIs where picture is not possible:

~~~django
{% load responsive_media %}

{% media_url organization "logo" preferred_width=512 preferred_format="webp" as optimized_logo %}

<meta property="og:image" content="{{ optimized_logo }}">
~~~

For normal page images, prefer media_image over media_url; the browser can make a better final choice from srcset and sizes.

## Responsive selection

MOE provides width descriptors and sizes. The browser chooses the final resource using layout width, viewport, DPR, supported formats, and its own network heuristics.

JavaScript is not required for normal responsive images.

Runtime measurement is appropriate only for highly dynamic components whose rendered width cannot be described reliably with sizes, such as resizable editors, canvas-like builders, or asynchronously mounted panels.

## Docker image

The standalone service is also published as a multi-architecture GHCR image:

~~~bash
docker pull ghcr.io/kabasele754/media-optimization-engine:1.4.1
~~~

For Compose deployment, see `docs/DOCKER.md` and `docker-compose.ghcr.yml`.

## Flutter / native clients

MOE also ships reference Dart adapters for native applications.

Standard Flutter clients should fetch the image manifest, measure the rendered widget width, multiply it by device pixel ratio, and select the first derivative at or above that physical width.

~~~dart
final variant = manifest.select(
  logicalWidth: constraints.maxWidth,
  devicePixelRatio: MediaQuery.devicePixelRatioOf(context),
  preferredFormat: 'webp',
);
~~~

Reference adapters are packaged under:

~~~text
media_engine/adapters/flutter/
~~~

This keeps optimization and derivative generation on the Django/Python backend while allowing Flutter to select and cache the most appropriate immutable URL. Panorama manifests use the same principle at tile/level granularity.

## Documents (PDF)

Install the extra, then bind a PDF field like an image field:

```bash
pip install "media-optimization-engine[document]"
```

```python
from media_engine.integration import ingest_model_field
from media_engine.manifest import build_manifest

binding = ingest_model_field(brochure, field_name="file", profile="document.pdf")
manifest = build_manifest(binding.asset, "document.pdf")
manifest["cover"]      # [{"width": 480, "url": ...}, {"width": 960, ...}, {"width": 1440, ...}]
manifest["pages"]      # [{"page": 1, "width": 1000, "height": 1414, "url": ...}, ... up to page 6]
manifest["lighter"]    # {"url": ..., "bytes": ...} when a smaller copy was worth keeping, else None
manifest["page_count"], manifest["page_ratio"]
```

## 3D models (glTF binary)

No extra needed. Lighter copies of a `.glb` for phones and slow networks (smaller textures, packed geometry,
unused data dropped; skins and animations kept), and pieces cut out of a whole wardrobe:

```python
binding = ingest_model_field(character, field_name="model", profile="model3d.glb")
manifest = build_manifest(binding.asset, "model3d.glb")
manifest["variants"]   # {"low": {"url": ..., "bytes": ...}, "mobile": {...}, "full": {...}}
manifest["order"]      # lightest first: take the first on a slow network
```

See [docs/MODEL_3D.md](docs/MODEL_3D.md).

A reader can show the page pictures at once and the PDF itself once it arrives. The original file is kept as it was.

## Backfill

Historical media can be ingested with maintenance commands:

~~~bash
python manage.py backfill_registered_media
python manage.py audit_media_engine --fail-on-incomplete
~~~

New uploads registered in MEDIA_ENGINE_AUTO_FIELDS are handled automatically.

## Runtime independence

Embedded Django mode and standalone-node mode are autonomous. Optional control-plane synchronization must never be required for upload, processing, rendering, or derivative delivery.

## License

MIT License. Copyright (c) 2026 Achille Kabasele.

## Progressive panorama publication

The 1.5 release adds immutable revisions, early preview/base publication,
validated manifests and staged processing. See [the rollout guide](docs/PANORAMA_PERFORMANCE.md).

# 3D models (glTF binary)

MOE optimises 3D models the way it optimises images: the original is kept as the regeneration source, and
lighter copies are made for phones and slow networks. It needs no extra dependency (numpy and Pillow).

## What a lighter copy does

| | |
|---|---|
| Textures | Scaled down by halves to the variant's size. Rules by image name lower some further (eyes, lashes and brows are never shown large on a phone). Normal maps are capped at half the variant's size and stay lossless PNG. Opaque colour maps become JPEG; maps with transparency stay PNG. |
| Geometry | Normals and tangents on 8 bits (`KHR_mesh_quantization`), texture coordinates on 16 bits, skin weights on 8 bits (each vertex summing to exactly 255), indices on 16 bits when they fit. Positions stay 32-bit floats. |
| Unused data | Meshes, materials, textures, images, samplers, accessors and buffer views nothing reaches are dropped. |
| Kept | Every node, skin, animation and morph target. |

Three.js, Filament (Thermion, Android/iOS) and Babylon.js read `KHR_mesh_quantization` natively: no decoder
to ship.

Files compressed by an extension MOE cannot decode (Draco, meshopt, Basis textures) or with external buffers
are not rewritten: their original stays the answer (`asset.last_error` says why).

## Extracting pieces

A character exported as one file with its whole wardrobe (several dresses, hairstyles) makes a phone download
everything to show one outfit. `extract_meshes` makes a file of only some named meshes, keeping every node, skin
and animation, so each piece binds to the same skeleton as the others:

```python
from media_engine.model3d_ops import extract_meshes, lighter_glb, probe_glb

raw = open("groom.glb", "rb").read()
probe_glb(raw)["meshes"]            # ['groom_body', 'groom_hair_short01', ...]
hair = extract_meshes(raw, ["groom_hair_short02"])
mobile, report = lighter_glb(hair, max_texture=1024, texture_rules=[(r"eye", 256)])
```

On the Ziarama pilot couple: the groom's file (16.3 MB, four hairstyles) becomes about 3.8 MB for the pieces
actually worn on a phone and 2.6 MB for a slow network; the bride's (11.3 MB, four dresses) about 3.2 MB and
2.4 MB.

## The pipeline

Profile `model3d.glb` (media kind `model3d`):

```python
from django.core.files.base import ContentFile
from media_engine.services import ingest_uploaded_file, generate_model3d_variants
from media_engine.manifest import build_manifest

asset, _ = ingest_uploaded_file(ContentFile(raw, name="bride.glb"), profile="model3d.glb")
generate_model3d_variants(asset)          # run by the queue in normal use
build_manifest(asset, "model3d.glb")
```

The manifest:

```json
{
  "media_kind": "model3d",
  "triangles": 94618,
  "meshes": ["groom_body", "..."],
  "animations": ["presentation"],
  "variants": {
    "low":    {"url": "...", "bytes": 2600000, "max_texture": 512},
    "mobile": {"url": "...", "bytes": 3800000, "max_texture": 1024},
    "full":   {"url": "...", "bytes": 7000000, "max_texture": 2048}
  },
  "order": ["low", "mobile", "full"],
  "fallback": {"url": "...", "bytes": 2600000, "max_texture": 512}
}
```

`order` lists the variants lightest first. A variant is kept only when it is lighter than the original.

## Choosing a variant on the client

- A phone on a slow network, or with data saving on (`navigator.connection.saveData`, `effectiveType` `2g` /
  `slow-2g`, or the app's own signal): `low`.
- A phone: `mobile`.
- A large screen showing one model close: `full`.
- Many models at once (a room full of guests): `low` for the crowd, `mobile` for the few in front.

Keep downloaded files on the device: the URLs carry the content hash, so a cached copy stays valid until the
model changes.

## Profile options

```python
MEDIA_ENGINE_PROFILES = {
    "model3d.glb": {
        "kind": "model3d",
        "widths": [], "formats": ["glb"], "fallback_format": "glb",
        "variants": {
            "low":    {"max_texture": 512,  "jpeg_quality": 72, "texture_rules": [[r"eye|lash|brow", 128]]},
            "mobile": {"max_texture": 1024, "jpeg_quality": 82, "texture_rules": [[r"eye(?!lash|brow)", 256], [r"lash|brow", 256]]},
            "full":   {"max_texture": 2048, "jpeg_quality": 90, "texture_rules": []},
        },
        "max_upload_bytes": 100 * 1024 * 1024,
        "max_triangles": 2000000,
    },
}
```

Per variant: `normal_texture` (normal maps' largest side; half of `max_texture` by default) and `quantize`
(`False` keeps the geometry as it is).

## Not done yet

- Quantized positions for skinned meshes (the dequantisation must be folded into the inverse bind matrices).
- Mesh simplification for distant views: make it in the authoring tool and register it as its own model.
- KTX2 / WebP textures: they need a transcoder in some players (KTX2) or are not read by Filament (WebP).

"""3D models (glTF binary, ``.glb``): probe, extract pieces, lighter copies for phones and slow networks.

Pure functions on bytes, with no database and no extra dependency (numpy and Pillow, which MOE already needs).
A lighter copy keeps the model's look and every animation, skin and morph target:

* its textures are scaled down by halves to the profile's size (smaller for eyes, lashes and brows, which a
  phone never shows large), opaque colour maps become JPEG, maps with transparency stay PNG;
* its geometry is packed: normals and tangents on 8 bits (``KHR_mesh_quantization``, read natively by three.js,
  Filament and Babylon.js), texture coordinates on 16 bits, skin weights on 8 bits and indices on 16 bits when
  they fit (both allowed by core glTF). Positions stay 32-bit floats: a skinned mesh ignores its node's
  transform, so quantized positions would need the dequantisation folded into the inverse bind matrices;
* nothing unused is kept (meshes, materials, textures, images, accessors and buffer views no node reaches).

``extract_meshes`` makes a file of only some named meshes (one dress, one hairstyle out of a whole wardrobe),
keeping every node, skin and animation so the piece binds to the same skeleton as the others.

Files whose buffers are compressed by an extension this module cannot decode (Draco, meshopt, Basis textures),
or whose buffers are external, are refused with ``Model3DUnsupported``: their original stays the answer.
"""
from __future__ import annotations

import io
import json
import re
import struct

import numpy as np

MODEL3D_EXTENSIONS = {'glb'}
MODEL3D_MIME_BY_EXTENSION = {'glb': 'model/gltf-binary'}
GLB_MAGIC = b'glTF'
_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942

# componentType -> numpy dtype
_DTYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_WIDTH = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT2': 4, 'MAT3': 9, 'MAT4': 16}
# Extensions whose data this module cannot rewrite (compressed or external payloads).
_OPAQUE_EXTENSIONS = {'KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_meshopt_compression',
                      'KHR_texture_basisu'}
QUANTIZATION = 'KHR_mesh_quantization'


class Model3DUnsupported(ValueError):
    """The file is a valid glTF this module cannot rewrite (compressed or external buffers)."""


# --------------------------------------------------------------------------- container


def looks_like_glb(raw: bytes) -> bool:
    return len(raw) >= 20 and raw[:4] == GLB_MAGIC and struct.unpack_from('<I', raw, 4)[0] == 2


def read_glb(raw: bytes):
    """(the glTF JSON as a dict, the BIN chunk's bytes); raises ValueError for anything that is not a GLB 2."""
    if not looks_like_glb(raw):
        raise ValueError('Not a glTF 2 binary (.glb).')
    total = struct.unpack_from('<I', raw, 8)[0]
    if total > len(raw):
        raise ValueError('Truncated GLB.')
    offset, doc, binary = 12, None, b''
    while offset + 8 <= total:
        length, kind = struct.unpack_from('<II', raw, offset)
        start, end = offset + 8, offset + 8 + length
        if end > total:
            raise ValueError('Truncated GLB chunk.')
        if kind == _JSON_CHUNK and doc is None:
            try:
                doc = json.loads(raw[start:end].decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f'Unreadable glTF JSON: {exc}') from exc
        elif kind == _BIN_CHUNK and not binary:
            binary = raw[start:end]
        offset = end
    if not isinstance(doc, dict):
        raise ValueError('GLB without a JSON chunk.')
    return doc, binary


def write_glb(doc: dict, binary: bytes) -> bytes:
    """A GLB of ``doc`` with ``binary`` as its single embedded buffer."""
    doc = dict(doc)
    if binary:
        doc['buffers'] = [{'byteLength': len(binary)}]
    else:
        doc.pop('buffers', None)
    text = json.dumps(doc, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    binary = binary + b'\0' * (-len(binary) % 4)
    total = 12 + 8 + len(text) + (8 + len(binary) if binary else 0)
    out = bytearray(struct.pack('<4sII', GLB_MAGIC, 2, total))
    out += struct.pack('<II', len(text), _JSON_CHUNK) + text
    if binary:
        out += struct.pack('<II', len(binary), _BIN_CHUNK) + binary
    return bytes(out)


def _check_rewritable(doc):
    used = set(doc.get('extensionsUsed') or []) | set(doc.get('extensionsRequired') or [])
    opaque = sorted(used & _OPAQUE_EXTENSIONS)
    if opaque:
        raise Model3DUnsupported(f'Compressed glTF ({", ".join(opaque)}): kept as it is.')
    for buffer in doc.get('buffers') or []:
        if 'uri' in buffer:
            raise Model3DUnsupported('glTF with an external buffer: kept as it is.')
    for image in doc.get('images') or []:
        if 'uri' in image and not str(image['uri']).startswith('data:'):
            raise Model3DUnsupported('glTF with an external image: kept as it is.')


# --------------------------------------------------------------------------- reading data


def _view_bytes(doc, binary, view_index):
    view = doc['bufferViews'][view_index]
    start = int(view.get('byteOffset', 0))
    return binary[start:start + int(view['byteLength'])]


def accessor_array(doc, binary, index):
    """An accessor's elements as a (count, width) numpy array (strided views and sparse values resolved)."""
    accessor = doc['accessors'][index]
    dtype = np.dtype(_DTYPES[accessor['componentType']]).newbyteorder('<')
    width = _WIDTH[accessor['type']]
    count = int(accessor['count'])
    if 'bufferView' in accessor:
        view = doc['bufferViews'][accessor['bufferView']]
        data = _view_bytes(doc, binary, accessor['bufferView'])
        element = dtype.itemsize * width
        stride = int(view.get('byteStride') or element)
        start = int(accessor.get('byteOffset', 0))
        if stride == element:
            out = np.frombuffer(data, dtype=dtype, count=count * width, offset=start).reshape(count, width).copy()
        else:
            rows = np.lib.stride_tricks.as_strided(
                np.frombuffer(data, dtype=np.uint8, offset=start), shape=(count, element), strides=(stride, 1))
            out = np.frombuffer(rows.copy().tobytes(), dtype=dtype).reshape(count, width)
    else:
        out = np.zeros((count, width), dtype=dtype)
    sparse = accessor.get('sparse')
    if sparse:
        n = int(sparse['count'])
        idx_dtype = np.dtype(_DTYPES[sparse['indices']['componentType']]).newbyteorder('<')
        idx = np.frombuffer(_view_bytes(doc, binary, sparse['indices']['bufferView']), dtype=idx_dtype, count=n,
                            offset=int(sparse['indices'].get('byteOffset', 0)))
        values = np.frombuffer(_view_bytes(doc, binary, sparse['values']['bufferView']), dtype=dtype, count=n * width,
                               offset=int(sparse['values'].get('byteOffset', 0))).reshape(n, width)
        out = out.copy()
        out[idx] = values
    return out


# --------------------------------------------------------------------------- probe


def probe_glb(raw: bytes) -> dict:
    """What a model holds: sizes, triangles, meshes by name, textures, animations, extensions."""
    doc, binary = read_glb(raw)
    triangles = vertices = 0
    for mesh in doc.get('meshes') or []:
        for primitive in mesh.get('primitives') or []:
            position = primitive.get('attributes', {}).get('POSITION')
            if position is not None:
                vertices += int(doc['accessors'][position]['count'])
            if primitive.get('mode', 4) == 4:
                if 'indices' in primitive:
                    triangles += int(doc['accessors'][primitive['indices']]['count']) // 3
                elif position is not None:
                    triangles += int(doc['accessors'][position]['count']) // 3
    images = []
    for image in doc.get('images') or []:
        size = None
        nbytes = 0
        if 'bufferView' in image:
            data = _view_bytes(doc, binary, image['bufferView'])
            nbytes = len(data)
            size = _image_size(data)
        images.append({'name': image.get('name', ''), 'mime_type': image.get('mimeType', ''), 'bytes': nbytes,
                       'width': size[0] if size else 0, 'height': size[1] if size else 0})
    mesh_nodes = [node.get('name', '') for node in doc.get('nodes') or [] if 'mesh' in node]
    return {
        'bytes': len(raw),
        'image_bytes': sum(i['bytes'] for i in images),
        'triangles': triangles,
        'vertices': vertices,
        'meshes': mesh_nodes,
        'images': images,
        'max_texture': max((max(i['width'], i['height']) for i in images), default=0),
        'animations': [a.get('name', '') for a in doc.get('animations') or []],
        'skins': len(doc.get('skins') or []),
        'morph_targets': any(p.get('targets') for m in doc.get('meshes') or [] for p in m.get('primitives') or []),
        'extensions_used': sorted(doc.get('extensionsUsed') or []),
        'extensions_required': sorted(doc.get('extensionsRequired') or []),
    }


def _image_size(data):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except Exception:
        return None


# --------------------------------------------------------------------------- pruning


def _texture_refs(value, found):
    """Every ``{"index": n}`` texture reference inside a material (core and extension textures)."""
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, dict) and 'index' in child and key.lower().endswith('texture'):
                found.append(child)
            _texture_refs(child, found)
    elif isinstance(value, list):
        for child in value:
            _texture_refs(child, found)
    return found


def _reindex(items, keep):
    """(kept items, old index -> new index)."""
    mapping, kept = {}, []
    for old, item in enumerate(items):
        if old in keep:
            mapping[old] = len(kept)
            kept.append(item)
    return kept, mapping


def prune(doc: dict) -> dict:
    """``doc`` without meshes, materials, textures, images, samplers and accessors that nothing uses.

    Buffer views are dropped later, when the buffer is rebuilt (``_rebuild``)."""
    doc = json.loads(json.dumps(doc))
    nodes = doc.get('nodes') or []
    meshes = doc.get('meshes') or []
    used_meshes = {n['mesh'] for n in nodes if 'mesh' in n}
    meshes, mesh_map = _reindex(meshes, used_meshes)
    for node in nodes:
        if 'mesh' in node:
            node['mesh'] = mesh_map[node['mesh']]
    doc['meshes'] = meshes

    materials = doc.get('materials') or []
    used_materials = {p['material'] for m in meshes for p in m.get('primitives') or [] if 'material' in p}
    materials, material_map = _reindex(materials, used_materials)
    for mesh in meshes:
        for primitive in mesh.get('primitives') or []:
            if 'material' in primitive:
                primitive['material'] = material_map[primitive['material']]
    doc['materials'] = materials

    textures = doc.get('textures') or []
    refs = _texture_refs(materials, [])
    textures, texture_map = _reindex(textures, {r['index'] for r in refs})
    for ref in refs:
        ref['index'] = texture_map[ref['index']]
    doc['textures'] = textures

    images = doc.get('images') or []
    sources = []
    for texture in textures:
        if 'source' in texture:
            sources.append(texture)
        for ext in (texture.get('extensions') or {}).values():
            if isinstance(ext, dict) and 'source' in ext:
                sources.append(ext)
    images, image_map = _reindex(images, {s['source'] for s in sources})
    for source in sources:
        source['source'] = image_map[source['source']]
    doc['images'] = images

    samplers = doc.get('samplers') or []
    samplers, sampler_map = _reindex(samplers, {t['sampler'] for t in textures if 'sampler' in t})
    for texture in textures:
        if 'sampler' in texture:
            texture['sampler'] = sampler_map[texture['sampler']]
    doc['samplers'] = samplers

    accessors = doc.get('accessors') or []
    holders = []  # (dict, key) pairs that hold an accessor index
    for mesh in meshes:
        for primitive in mesh.get('primitives') or []:
            attributes = primitive.get('attributes') or {}
            holders += [(attributes, k) for k in attributes]
            if 'indices' in primitive:
                holders.append((primitive, 'indices'))
            for target in primitive.get('targets') or []:
                holders += [(target, k) for k in target]
    for skin in doc.get('skins') or []:
        if 'inverseBindMatrices' in skin:
            holders.append((skin, 'inverseBindMatrices'))
    for animation in doc.get('animations') or []:
        for sampler in animation.get('samplers') or []:
            holders += [(sampler, 'input'), (sampler, 'output')]
    accessors, accessor_map = _reindex(accessors, {h[k] for h, k in holders})
    for holder, key in holders:
        holder[key] = accessor_map[holder[key]]
    doc['accessors'] = accessors

    for key in ('meshes', 'materials', 'textures', 'images', 'samplers', 'accessors'):
        if not doc[key]:
            doc.pop(key)
    return doc


def extract_meshes(raw: bytes, keep) -> bytes:
    """A GLB with only the mesh nodes whose name is in ``keep`` (or for which ``keep(name)`` is true).

    Every node, skin and animation stays, so the piece binds to the same skeleton as the others; what only the
    removed meshes used goes."""
    doc, binary = read_glb(raw)
    _check_rewritable(doc)
    wanted = keep if callable(keep) else (lambda name, names=frozenset(keep): name in names)
    doc = json.loads(json.dumps(doc))
    for node in doc.get('nodes') or []:
        if 'mesh' in node and not wanted(node.get('name', '')):
            node.pop('mesh')
            node.pop('skin', None)  # a skin needs a mesh on its node
            node.pop('weights', None)
    doc = prune(doc)
    return write_glb(*_rebuild(doc, binary, {}))


# --------------------------------------------------------------------------- rebuilding the buffer


def _rebuild(doc, binary, replaced):
    """(doc, new BIN) keeping only the buffer views still referenced, plus ``replaced``'s new bytes.

    ``replaced`` maps ("accessor", index) or ("image", index) to (bytes, bufferView fields) for data rewritten
    into a view of its own."""
    doc = json.loads(json.dumps(doc))
    views = doc.get('bufferViews') or []
    used = set()
    for i, accessor in enumerate(doc.get('accessors') or []):
        if ('accessor', i) not in replaced and 'bufferView' in accessor:
            used.add(accessor['bufferView'])
        sparse = accessor.get('sparse')
        if sparse:
            used.add(sparse['indices']['bufferView'])
            used.add(sparse['values']['bufferView'])
    for i, image in enumerate(doc.get('images') or []):
        if ('image', i) not in replaced and 'bufferView' in image:
            used.add(image['bufferView'])
    out = bytearray()
    new_views, view_map = [], {}

    def append(data, fields):
        out.extend(b'\0' * (-len(out) % 4))
        view = {'buffer': 0, 'byteOffset': len(out), 'byteLength': len(data), **fields}
        out.extend(data)
        new_views.append(view)
        return len(new_views) - 1

    for old in sorted(used):
        view = dict(views[old])
        fields = {k: v for k, v in view.items() if k not in ('buffer', 'byteOffset', 'byteLength')}
        view_map[old] = append(_view_bytes(doc, binary, old), fields)
    for i, accessor in enumerate(doc.get('accessors') or []):
        if ('accessor', i) in replaced:
            data, fields = replaced[('accessor', i)]
            accessor['bufferView'] = append(data, fields)
            accessor['byteOffset'] = 0
        elif 'bufferView' in accessor:
            accessor['bufferView'] = view_map[accessor['bufferView']]
        sparse = accessor.get('sparse')
        if sparse:
            sparse['indices']['bufferView'] = view_map[sparse['indices']['bufferView']]
            sparse['values']['bufferView'] = view_map[sparse['values']['bufferView']]
    for i, image in enumerate(doc.get('images') or []):
        if ('image', i) in replaced:
            data, fields = replaced[('image', i)]
            image['bufferView'] = append(data, {})
            image.update(fields)
        elif 'bufferView' in image:
            image['bufferView'] = view_map[image['bufferView']]
    if new_views:
        doc['bufferViews'] = new_views
    else:
        doc.pop('bufferViews', None)
    return doc, bytes(out)


# --------------------------------------------------------------------------- geometry


def _attribute_roles(doc):
    """accessor index -> the set of vertex semantics it serves (morph targets, skins and animations excluded)."""
    roles, excluded = {}, set()
    for mesh in doc.get('meshes') or []:
        for primitive in mesh.get('primitives') or []:
            for semantic, index in (primitive.get('attributes') or {}).items():
                roles.setdefault(index, set()).add(semantic.split('_')[0] if '_' in semantic else semantic)
            if 'indices' in primitive:
                roles.setdefault(primitive['indices'], set()).add('INDICES')
            for target in primitive.get('targets') or []:
                excluded.update(target.values())
    for skin in doc.get('skins') or []:
        if 'inverseBindMatrices' in skin:
            excluded.add(skin['inverseBindMatrices'])
    for animation in doc.get('animations') or []:
        for sampler in animation.get('samplers') or []:
            excluded.update((sampler['input'], sampler['output']))
    return {i: r for i, r in roles.items() if i not in excluded and len(r) == 1}


def _pack(values, dtype, pad_to=4):
    """Rows of ``values`` as ``dtype``, each row padded to a multiple of ``pad_to`` bytes; (bytes, stride)."""
    rows = np.ascontiguousarray(values.astype(dtype))
    width = rows.shape[1] * rows.dtype.itemsize
    stride = width + (-width % pad_to)
    if stride == width:
        return rows.tobytes(), None
    padded = np.zeros((rows.shape[0], stride), dtype=np.uint8)
    padded[:, :width] = rows.view(np.uint8).reshape(rows.shape[0], width)
    return padded.tobytes(), stride


def _quantize(doc, binary):
    """``replaced`` entries for the accessors worth packing, and whether KHR_mesh_quantization is now needed."""
    replaced, needs_extension = {}, False
    accessors = doc.get('accessors') or []
    for index, roles in _attribute_roles(doc).items():
        accessor = accessors[index]
        if accessor.get('sparse') or 'bufferView' not in accessor:
            continue
        role = next(iter(roles))
        kind, ctype = accessor['type'], accessor['componentType']
        values = None
        if role in ('NORMAL', 'TANGENT') and ctype == 5126 and kind in ('VEC3', 'VEC4'):
            data = accessor_array(doc, binary, index).astype(np.float64)
            if role == 'NORMAL':
                lengths = np.linalg.norm(data, axis=1, keepdims=True)
                data = np.divide(data, lengths, out=np.zeros_like(data), where=lengths > 0)
            values, new_ctype = np.clip(np.round(data * 127.0), -127, 127), 5120
            needs_extension = True
        elif role == 'TEXCOORD' and ctype == 5126 and kind == 'VEC2':
            data = accessor_array(doc, binary, index).astype(np.float64)
            if data.size and data.min() >= 0.0 and data.max() <= 1.0:
                values, new_ctype = np.round(data * 65535.0), 5123
        elif role == 'WEIGHTS' and ctype in (5126, 5123) and kind == 'VEC4':
            data = accessor_array(doc, binary, index).astype(np.float64)
            if ctype == 5123:
                data = data / 65535.0
            values, new_ctype = _byte_weights(data), 5121
        elif role == 'INDICES' and ctype == 5125:
            data = accessor_array(doc, binary, index)
            if data.size == 0 or int(data.max()) < 65535:
                values, new_ctype = data, 5123
                packed = np.ascontiguousarray(values.astype(np.uint16)).tobytes()
                replaced[('accessor', index)] = (packed, {'target': 34963})
                accessor['componentType'] = new_ctype
                continue
        if values is None:
            continue
        packed, stride = _pack(values, _DTYPES[new_ctype])
        fields = {'target': 34962}
        if stride:
            fields['byteStride'] = stride
        replaced[('accessor', index)] = (packed, fields)
        accessor['componentType'] = new_ctype
        accessor['normalized'] = True
        accessor.pop('min', None)
        accessor.pop('max', None)
    return replaced, needs_extension


def _byte_weights(weights):
    """Skin weights on 0-255, each vertex's four summing to exactly 255 (the rounding remainder goes to its
    largest weight), as glTF asks of normalized weights."""
    total = weights.sum(axis=1, keepdims=True)
    weights = np.divide(weights, total, out=np.zeros_like(weights), where=total > 0)
    scaled = np.floor(weights * 255.0 + 0.5)
    remainder = 255.0 - scaled.sum(axis=1)
    largest = np.argmax(weights, axis=1)
    rows = np.arange(len(weights))
    scaled[rows, largest] += np.where(total[:, 0] > 0, remainder, 0)
    return np.clip(scaled, 0, 255)


# --------------------------------------------------------------------------- textures


def _texture_roles(doc):
    """image index -> 'color' / 'normal' / 'data' (how its pixels are read)."""
    roles = {}
    textures = doc.get('textures') or []
    for material in doc.get('materials') or []:
        for key, ref in _texture_slots(material):
            texture = textures[ref['index']] if ref['index'] < len(textures) else {}
            source = texture.get('source')
            if source is None:
                continue
            role = 'normal' if 'normal' in key.lower() else ('color' if 'color' in key.lower() or 'diffuse' in key.lower() else 'data')
            roles.setdefault(source, set()).add(role)
    return {i: ('normal' if 'normal' in r else 'color' if r == {'color'} else 'data') for i, r in roles.items()}


def _texture_slots(value, path=''):
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, dict) and 'index' in child and key.lower().endswith('texture'):
                yield key, child
            yield from _texture_slots(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from _texture_slots(child, path)


def _target_size(name, max_texture, texture_rules):
    for pattern, size in texture_rules:
        if re.search(pattern, name or '', flags=re.IGNORECASE):
            return min(int(size), max_texture)
    return max_texture


def _shrink_image(data, *, name, role, max_texture, texture_rules, jpeg_quality, normal_texture=None):
    """(bytes, mime type, width, height) of a lighter image, or None to keep the original."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return None
    original_format = (img.format or '').upper()
    target = _target_size(name, max_texture, texture_rules)
    if role == 'normal' and normal_texture:
        target = min(target, int(normal_texture))
    width, height = img.size
    while max(width, height) > target and min(width, height) > 1:
        width, height = max(1, width // 2), max(1, height // 2)
    resized = (width, height) != img.size
    if resized:
        img = img.resize((width, height), Image.Resampling.LANCZOS)
    has_alpha = img.mode in ('RGBA', 'LA', 'PA') or (img.mode == 'P' and 'transparency' in img.info)
    if has_alpha:
        alpha = img.convert('RGBA').getchannel('A')
        has_alpha = alpha.getextrema()[0] < 255
    out = io.BytesIO()
    if has_alpha or role == 'normal':
        # transparency must stay exact; normal maps are directions, which JPEG blocks would bend
        img.convert('RGBA' if has_alpha else 'RGB').save(out, 'PNG', optimize=True)
        mime = 'image/png'
    else:
        img.convert('RGB').save(out, 'JPEG', quality=int(jpeg_quality), optimize=True, progressive=False)
        mime = 'image/jpeg'
    encoded = out.getvalue()
    if not resized and (len(encoded) >= len(data) or (mime == 'image/jpeg' and original_format == 'JPEG')):
        return None
    return encoded, mime, width, height


# --------------------------------------------------------------------------- lighter copy


def lighter_glb(raw: bytes, *, max_texture=1024, texture_rules=(), jpeg_quality=82, quantize=True, normal_texture=None):
    """(lighter GLB bytes, report). Raises ValueError for a file that is not a GLB, Model3DUnsupported for one
    it cannot rewrite.

    ``texture_rules`` are (regular expression on the image's name, largest side) pairs, the first match wins;
    ``normal_texture`` caps normal maps (relief a phone barely shows), by default half of ``max_texture``."""
    if normal_texture is None:
        normal_texture = max(1, int(max_texture) // 2)
    doc, binary = read_glb(raw)
    _check_rewritable(doc)
    doc = prune(doc)
    replaced, textures = {}, []
    roles = _texture_roles(doc)
    for i, image in enumerate(doc.get('images') or []):
        if 'bufferView' not in image or image.get('mimeType') not in ('image/png', 'image/jpeg'):
            continue
        data = _view_bytes(doc, binary, image['bufferView'])
        shrunk = _shrink_image(data, name=image.get('name', ''), role=roles.get(i, 'color'),
                               max_texture=int(max_texture), texture_rules=texture_rules, jpeg_quality=jpeg_quality,
                               normal_texture=normal_texture)
        if shrunk is None:
            continue
        encoded, mime, width, height = shrunk
        replaced[('image', i)] = (encoded, {'mimeType': mime})
        textures.append({'name': image.get('name', ''), 'before': len(data), 'after': len(encoded),
                         'width': width, 'height': height, 'mime_type': mime})
    needs_extension = False
    if quantize:
        packed, needs_extension = _quantize(doc, binary)
        replaced.update(packed)
    if needs_extension:
        for key in ('extensionsUsed', 'extensionsRequired'):
            doc[key] = sorted(set(doc.get(key) or []) | {QUANTIZATION})
    doc, new_binary = _rebuild(doc, binary, replaced)
    out = write_glb(doc, new_binary)
    report = {
        'before': len(raw),
        'after': len(out),
        'textures': textures,
        'quantized_accessors': sum(1 for key in replaced if key[0] == 'accessor'),
        'quantization_extension': needs_extension,
        'max_texture': int(max_texture),
    }
    return out, report

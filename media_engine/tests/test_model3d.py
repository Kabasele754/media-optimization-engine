import io
import json
import struct
from tempfile import TemporaryDirectory

import numpy as np
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image

from media_engine.manifest import build_manifest
from media_engine.model3d_ops import (
    QUANTIZATION, Model3DUnsupported, accessor_array, extract_meshes, lighter_glb, looks_like_glb, probe_glb,
    read_glb, write_glb,
)
from media_engine.models import MediaAsset, MediaVariant
from media_engine.processors.model3d.standard import StandardModel3DProcessor
from media_engine.profiles import get_profile
from media_engine.services import generate_model3d_variants, ingest_uploaded_file
from media_engine.validators import inspect_model3d_upload


def _png(size, rgba):
    out = io.BytesIO()
    Image.new('RGBA' if len(rgba) == 4 else 'RGB', (size, size), rgba).save(out, 'PNG')
    return out.getvalue()


def _noisy_png(size, alpha=False):
    rng = np.random.default_rng(7)
    pixels = rng.integers(0, 255, (size, size, 4 if alpha else 3), dtype=np.uint8)
    if alpha:
        pixels[..., 3] = np.linspace(0, 255, size, dtype=np.uint8)[None, :]
    out = io.BytesIO()
    Image.fromarray(pixels, 'RGBA' if alpha else 'RGB').save(out, 'PNG')
    return out.getvalue()


class _Glb:
    """A small skinned character written by hand: a 'body' quad and a 'hair' quad on one joint, one animation,
    an opaque colour map, a transparent hair map and a normal map."""

    def __init__(self):
        self.doc = {'asset': {'version': '2.0'}, 'accessors': [], 'bufferViews': [], 'images': []}
        self.bin = bytearray()

    def view(self, data, target=None):
        self.bin.extend(b'\0' * (-len(self.bin) % 4))
        view = {'buffer': 0, 'byteOffset': len(self.bin), 'byteLength': len(data)}
        if target:
            view['target'] = target
        self.bin.extend(data)
        self.doc['bufferViews'].append(view)
        return len(self.doc['bufferViews']) - 1

    def accessor(self, array, ctype, kind, target=None, minmax=False):
        array = np.ascontiguousarray(array)
        acc = {'bufferView': self.view(array.tobytes(), target), 'componentType': ctype, 'count': len(array), 'type': kind}
        if minmax:
            acc['min'] = array.min(axis=0).tolist()
            acc['max'] = array.max(axis=0).tolist()
        self.doc['accessors'].append(acc)
        return len(self.doc['accessors']) - 1

    def image(self, data, name):
        self.doc['images'].append({'bufferView': self.view(data), 'mimeType': 'image/png', 'name': name})
        return len(self.doc['images']) - 1

    def quad(self, z):
        pos = np.array([[0, 0, z], [1, 0, z], [1, 1, z], [0, 1, z]], dtype=np.float32)
        nrm = np.array([[0, 0, 2], [0, 0, 1], [0, .6, .8], [.6, 0, .8]], dtype=np.float32)  # one not unit length
        uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
        joints = np.zeros((4, 4), dtype=np.uint8)
        weights = np.array([[1, 0, 0, 0], [.5, .3, .2, 0], [.334, .333, .333, 0], [.7, .3, 0, 0]], dtype=np.float32)
        idx = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)
        return {
            'attributes': {
                'POSITION': self.accessor(pos, 5126, 'VEC3', 34962, minmax=True),
                'NORMAL': self.accessor(nrm, 5126, 'VEC3', 34962),
                'TEXCOORD_0': self.accessor(uv, 5126, 'VEC2', 34962),
                'JOINTS_0': self.accessor(joints, 5121, 'VEC4', 34962),
                'WEIGHTS_0': self.accessor(weights, 5126, 'VEC4', 34962),
            },
            'indices': self.accessor(idx, 5125, 'SCALAR', 34963),
        }

    def build(self, *, color_size=64, extra=None):
        colour = self.image(_noisy_png(color_size), 'skin_diffuse')
        hair = self.image(_noisy_png(color_size, alpha=True), 'hair_diffuse')
        normal = self.image(_noisy_png(color_size), 'skin_normal')
        eye = self.image(_noisy_png(color_size), 'dark_brown_eye')
        self.doc['samplers'] = [{}]
        self.doc['textures'] = [{'source': i, 'sampler': 0} for i in (colour, hair, normal, eye)]
        self.doc['materials'] = [
            {'name': 'skin', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}, 'normalTexture': {'index': 2}},
            {'name': 'hair', 'alphaMode': 'BLEND', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 1}}},
            {'name': 'eyes', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 3}}},
        ]
        body, hair_prim, eyes = self.quad(0.0), self.quad(0.1), self.quad(0.2)
        body['material'], hair_prim['material'], eyes['material'] = 0, 1, 2
        self.doc['meshes'] = [{'primitives': [body]}, {'primitives': [hair_prim]}, {'primitives': [eyes]}]
        ibm = self.accessor(np.eye(4, dtype=np.float32).reshape(1, 16), 5126, 'MAT4')
        times = self.accessor(np.array([[0.0], [1.0]], dtype=np.float32), 5126, 'SCALAR', minmax=True)
        turns = self.accessor(np.array([[0, 0, 0, 1], [0, .7071, 0, .7071]], dtype=np.float32), 5126, 'VEC4')
        self.doc['nodes'] = [
            {'name': 'root', 'children': [1, 2, 3, 4]},
            {'name': 'joint'},
            {'name': 'body', 'mesh': 0, 'skin': 0},
            {'name': 'hair_braid', 'mesh': 1, 'skin': 0},
            {'name': 'eyes', 'mesh': 2, 'skin': 0},
        ]
        self.doc['skins'] = [{'joints': [1], 'inverseBindMatrices': ibm}]
        self.doc['animations'] = [{'name': 'presentation',
                                   'samplers': [{'input': times, 'output': turns}],
                                   'channels': [{'sampler': 0, 'target': {'node': 1, 'path': 'rotation'}}]}]
        self.doc['scenes'] = [{'nodes': [0]}]
        self.doc['scene'] = 0
        if extra:
            self.doc.update(extra)
        return write_glb(self.doc, bytes(self.bin))


def character(**kw):
    return _Glb().build(**kw)


def floats(doc, binary, index):
    acc = doc['accessors'][index]
    values = accessor_array(doc, binary, index).astype(np.float64)
    if acc.get('normalized'):
        values /= {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}[acc['componentType']]
    return values


class ContainerTests(SimpleTestCase):
    def test_roundtrip_and_magic(self):
        raw = character()
        self.assertTrue(looks_like_glb(raw))
        self.assertFalse(looks_like_glb(b'%PDF-1.4'))
        doc, binary = read_glb(raw)
        again = write_glb(doc, binary)
        self.assertEqual(read_glb(again)[0]['nodes'], doc['nodes'])
        self.assertEqual(len(again) % 4, 0)
        with self.assertRaises(ValueError):
            read_glb(b'glTF' + struct.pack('<II', 2, 999))

    def test_probe_tells_what_the_model_holds(self):
        info = probe_glb(character())
        self.assertEqual(info['triangles'], 6)
        self.assertEqual(info['vertices'], 12)
        self.assertEqual(info['meshes'], ['body', 'hair_braid', 'eyes'])
        self.assertEqual(info['animations'], ['presentation'])
        self.assertEqual(info['skins'], 1)
        self.assertEqual(info['max_texture'], 64)
        self.assertEqual(len(info['images']), 4)


class ExtractTests(SimpleTestCase):
    def test_a_piece_keeps_its_skeleton_and_drops_what_others_used(self):
        raw = character()
        piece = extract_meshes(raw, ['hair_braid'])
        doc, binary = read_glb(piece)
        self.assertEqual(probe_glb(piece)['meshes'], ['hair_braid'])
        self.assertEqual(len(doc['nodes']), 5)                       # every node stays: same skeleton
        self.assertEqual(doc['skins'][0]['joints'], [1])
        self.assertEqual(doc['animations'][0]['name'], 'presentation')
        self.assertEqual([m['name'] for m in doc['materials']], ['hair'])
        self.assertEqual([i['name'] for i in doc['images']], ['hair_diffuse'])
        self.assertNotIn('mesh', doc['nodes'][2])
        self.assertNotIn('skin', doc['nodes'][2])                      # no skin left on a node without mesh
        self.assertLess(len(piece), len(raw))
        source, src_bin = read_glb(raw)
        kept = doc['meshes'][0]['primitives'][0]['attributes']['POSITION']
        np.testing.assert_array_equal(accessor_array(doc, binary, kept),
                                      accessor_array(source, src_bin, source['meshes'][1]['primitives'][0]['attributes']['POSITION']))

    def test_a_predicate_selects_pieces(self):
        piece = extract_meshes(character(), lambda name: name != 'hair_braid')
        self.assertEqual(probe_glb(piece)['meshes'], ['body', 'eyes'])


class LighterTests(SimpleTestCase):
    def setUp(self):
        self.raw = character(color_size=128)
        self.out, self.report = lighter_glb(self.raw, max_texture=32, texture_rules=[(r'eye', 8)], jpeg_quality=80)
        self.doc, self.bin = read_glb(self.out)
        self.src, self.src_bin = read_glb(self.raw)

    def images(self):
        found = {}
        for image in self.doc['images']:
            view = self.doc['bufferViews'][image['bufferView']]
            data = self.bin[view['byteOffset']:view['byteOffset'] + view['byteLength']]
            with Image.open(io.BytesIO(data)) as img:
                found[image['name']] = (img.format, img.size, image['mimeType'])
        return found

    def test_textures_shrink_by_role_and_name(self):
        images = self.images()
        self.assertEqual(images['skin_diffuse'], ('JPEG', (32, 32), 'image/jpeg'))   # opaque colour: JPEG
        self.assertEqual(images['hair_diffuse'], ('PNG', (32, 32), 'image/png'))     # transparency kept
        self.assertEqual(images['skin_normal'], ('PNG', (16, 16), 'image/png'))      # normal map: half, lossless
        self.assertEqual(images['dark_brown_eye'][1], (8, 8))                       # the rule by name
        self.assertLess(len(self.out), len(self.raw))

    def test_geometry_is_packed_and_stays_faithful(self):
        prim, src = self.doc['meshes'][0]['primitives'][0], self.src['meshes'][0]['primitives'][0]
        acc = lambda d, p, k: d['accessors'][p['attributes'][k]]  # noqa: E731
        self.assertEqual((acc(self.doc, prim, 'NORMAL')['componentType'], acc(self.doc, prim, 'NORMAL')['normalized']), (5120, True))
        self.assertEqual(acc(self.doc, prim, 'TEXCOORD_0')['componentType'], 5123)
        self.assertEqual(acc(self.doc, prim, 'WEIGHTS_0')['componentType'], 5121)
        self.assertEqual(acc(self.doc, prim, 'POSITION')['componentType'], 5126)    # positions stay floats
        self.assertIn('min', acc(self.doc, prim, 'POSITION'))
        self.assertEqual(self.doc['accessors'][prim['indices']]['componentType'], 5123)
        normals = floats(self.doc, self.bin, prim['attributes']['NORMAL'])
        expected = floats(self.src, self.src_bin, src['attributes']['NORMAL'])
        expected /= np.linalg.norm(expected, axis=1, keepdims=True)
        self.assertLess(np.abs(normals - expected).max(), 1 / 127)
        weights = accessor_array(self.doc, self.bin, prim['attributes']['WEIGHTS_0']).astype(int)
        self.assertTrue((weights.sum(axis=1) == 255).all())                       # exactly 255 each
        np.testing.assert_allclose(floats(self.doc, self.bin, prim['attributes']['TEXCOORD_0']),
                                   floats(self.src, self.src_bin, src['attributes']['TEXCOORD_0']), atol=1e-4)
        np.testing.assert_array_equal(accessor_array(self.doc, self.bin, prim['indices']),
                                      accessor_array(self.src, self.src_bin, src['indices']))
        self.assertIn(QUANTIZATION, self.doc['extensionsUsed'])
        self.assertIn(QUANTIZATION, self.doc['extensionsRequired'])
        # 8-bit normals are padded so each vertex starts on 4 bytes, as glTF requires
        view = self.doc['bufferViews'][acc(self.doc, prim, 'NORMAL')['bufferView']]
        self.assertEqual(view['byteStride'], 4)
        self.assertTrue(all(v['byteOffset'] % 4 == 0 for v in self.doc['bufferViews']))

    def test_skins_and_animations_are_untouched(self):
        for key in (lambda d: d['skins'][0]['inverseBindMatrices'],
                    lambda d: d['animations'][0]['samplers'][0]['output']):
            np.testing.assert_array_equal(accessor_array(self.doc, self.bin, key(self.doc)),
                                          accessor_array(self.src, self.src_bin, key(self.src)))
        self.assertEqual(self.report['quantized_accessors'], 12)

    def test_without_quantization_only_textures_change(self):
        out, report = lighter_glb(self.raw, max_texture=32, quantize=False)
        doc, _ = read_glb(out)
        self.assertNotIn(QUANTIZATION, doc.get('extensionsUsed', []))
        self.assertEqual(report['quantized_accessors'], 0)

    def test_compressed_or_external_files_are_left_alone(self):
        with self.assertRaises(Model3DUnsupported):
            lighter_glb(character(extra={'extensionsUsed': ['KHR_draco_mesh_compression'],
                                         'extensionsRequired': ['KHR_draco_mesh_compression']}))
        # an external buffer: the JSON chunk written by hand, as write_glb always embeds its buffer
        doc, _ = read_glb(character())
        doc['buffers'] = [{'uri': 'outside.bin', 'byteLength': 1}]
        text = json.dumps(doc).encode()
        text += b' ' * (-len(text) % 4)
        raw = struct.pack('<4sII', b'glTF', 2, 20 + len(text)) + struct.pack('<II', len(text), 0x4E4F534A) + text
        with self.assertRaises(Model3DUnsupported):
            lighter_glb(raw)


class ValidatorTests(SimpleTestCase):
    def test_accepts_a_glb_and_refuses_others(self):
        raw, fmt, mime, metadata = inspect_model3d_upload(ContentFile(character(), name='bride.glb'))
        self.assertEqual((fmt, mime, metadata['triangles']), ('GLB', 'model/gltf-binary', 6))
        with self.assertRaises(ValidationError):
            inspect_model3d_upload(ContentFile(character(), name='bride.obj'))
        with self.assertRaises(ValidationError):
            inspect_model3d_upload(ContentFile(b'not a model at all', name='bride.glb'))
        with self.assertRaises(ValidationError):
            inspect_model3d_upload(ContentFile(character(), name='bride.glb'), profile={'max_triangles': 2})


class ProfileTests(SimpleTestCase):
    def test_profile_lists_the_variants_lightest_first_in_size(self):
        profile = get_profile('model3d.glb')
        self.assertEqual(profile['kind'], 'model3d')
        self.assertEqual(list(profile['variants']), ['low', 'mobile', 'full'])
        self.assertLess(profile['variants']['low']['max_texture'], profile['variants']['mobile']['max_texture'])

    def test_processor_takes_3d_models(self):
        processor = StandardModel3DProcessor()
        self.assertTrue(processor.supports(type('A', (), {'media_kind': 'model3d'})(), 'default'))
        self.assertTrue(processor.supports(type('A', (), {'media_kind': ''})(), 'model3d.glb'))
        self.assertFalse(processor.supports(type('A', (), {'media_kind': 'image'})(), 'default'))


class Model3DPipelineTests(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.override = override_settings(MEDIA_ROOT=self.root.name, MEDIA_ENGINE_TASK_MODE='eager')
        self.override.enable()
        cache.clear()

    def tearDown(self):
        self.override.disable()
        self.root.cleanup()

    def test_ingestion_variants_and_manifest(self):
        raw = character(color_size=2048)
        asset, created = ingest_uploaded_file(ContentFile(raw, name='bride.glb'), profile='model3d.glb', enqueue=False)
        self.assertTrue(created)
        self.assertEqual((asset.media_kind, asset.processor, asset.mime_type), ('model3d', 'standard_model3d', 'model/gltf-binary'))
        self.assertTrue(asset.original_file.name.endswith('.glb'))
        self.assertEqual(asset.metadata_json['meshes'], ['body', 'hair_braid', 'eyes'])
        generate_model3d_variants(asset)
        asset.refresh_from_db()
        self.assertEqual(asset.status, MediaAsset.Status.READY)
        variants = MediaVariant.objects.filter(asset=asset, format='glb')
        self.assertEqual(sorted(v.profile for v in variants), ['model3d.glb#full', 'model3d.glb#low', 'model3d.glb#mobile'])
        manifest = build_manifest(asset, 'model3d.glb')
        self.assertEqual(manifest['media_kind'], 'model3d')
        self.assertEqual(set(manifest['variants']), {'low', 'mobile', 'full'})
        sizes = [manifest['variants'][n]['bytes'] for n in manifest['order']]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(manifest['order'][0], 'low')
        self.assertEqual(manifest['fallback'], manifest['variants']['low'])
        self.assertEqual(manifest['triangles'], 6)
        for variant in manifest['variants'].values():
            self.assertLess(variant['bytes'], len(raw))
        # a second run keeps what is there
        self.assertEqual(generate_model3d_variants(asset), asset)
        self.assertEqual(MediaVariant.objects.filter(asset=asset, format='glb').count(), 3)

    def test_a_model_it_cannot_rewrite_stays_its_original(self):
        raw = character(extra={'extensionsUsed': ['EXT_meshopt_compression'], 'extensionsRequired': ['EXT_meshopt_compression']})
        asset, _ = ingest_uploaded_file(ContentFile(raw, name='packed.glb'), media_kind='model3d', enqueue=False)
        generate_model3d_variants(asset)
        asset.refresh_from_db()
        self.assertEqual(asset.status, MediaAsset.Status.READY)
        self.assertIn('Compressed glTF', asset.last_error)
        self.assertFalse(MediaVariant.objects.filter(asset=asset).exists())

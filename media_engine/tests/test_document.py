import importlib.util
import io
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings

from media_engine.document_ops import lighter_copy, looks_like_pdf, probe_pdf
from media_engine.manifest import build_manifest
from media_engine.models import MediaVariant
from media_engine.processors.document.standard import StandardDocumentProcessor
from media_engine.profiles import get_profile
from media_engine.services import generate_document_variants, ingest_uploaded_file

# The PDF libraries are the optional extra [document]: what needs them is skipped without them.
HAS_PDF_LIBS = importlib.util.find_spec('pypdfium2') is not None and importlib.util.find_spec('pypdf') is not None
needs_pdf_libs = skipUnless(HAS_PDF_LIBS, 'install media-optimization-engine[document]')

# A one-page PDF written by hand (no library): enough for the paths that do not draw pages.
MINIMAL_PDF = (b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n'
               b'3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n')


def pdf_bytes(pages=3, width=595, height=842):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(width, height)
    out = io.BytesIO()
    pdf.save(out)
    pdf.close()
    return out.getvalue()


class DocumentProfileTests(SimpleTestCase):
    def test_a_pdf_header_is_recognised_without_any_library(self):
        self.assertTrue(looks_like_pdf(MINIMAL_PDF))
        self.assertFalse(looks_like_pdf(b'\x89PNG\r\n'))

    def test_the_document_profile_and_processor(self):
        profile = get_profile('document.pdf')
        self.assertEqual(profile['kind'], 'document')
        self.assertEqual(profile['preview_pages'], 6)
        processor = StandardDocumentProcessor()
        self.assertTrue(processor.supports(SimpleNamespace(media_kind='document', pk='d'), 'document.pdf'))
        self.assertFalse(processor.supports(SimpleNamespace(media_kind='image', pk='i'), 'card'))


@needs_pdf_libs
class DocumentOpsTests(SimpleTestCase):
    def test_a_pdf_is_recognised_and_probed(self):
        raw = pdf_bytes(4)
        self.assertTrue(looks_like_pdf(raw))
        self.assertFalse(looks_like_pdf(b'\x89PNG\r\n'))
        self.assertEqual(probe_pdf(raw), {'page_count': 4, 'page_width': 595.0, 'page_height': 842.0})

    def test_an_unreadable_pdf_raises_value_error(self):
        with self.assertRaises(ValueError):
            probe_pdf(b'%PDF-1.7 broken')

    def test_a_lighter_copy_is_kept_only_when_it_pays(self):
        self.assertIsNone(lighter_copy(pdf_bytes(1), ratio=0.01))


class DocumentWithoutLibrariesTests(TestCase):
    """Without the extra, a PDF is still accepted and served as its original."""

    def setUp(self):
        self.root = TemporaryDirectory()
        self.override = override_settings(MEDIA_ROOT=self.root.name, MEDIA_ENGINE_TASK_MODE='eager')
        self.override.enable()
        cache.clear()

    def tearDown(self):
        self.override.disable()
        self.root.cleanup()

    def test_a_pdf_is_accepted_and_ready_as_its_original(self):
        from media_engine.document_ops import DocumentUnavailable

        def unavailable(*args, **kwargs):
            raise DocumentUnavailable('no PDF libraries')

        with mock.patch('media_engine.document_ops._pdfium', unavailable):
            asset, _ = ingest_uploaded_file(ContentFile(MINIMAL_PDF, name='menu.pdf'), profile='document.pdf', enqueue=False)
            self.assertEqual(asset.media_kind, 'document')
            self.assertEqual(asset.metadata_json['page_count'], 0)
            generate_document_variants(asset, 'document.pdf')
        asset.refresh_from_db()
        self.assertEqual(asset.status, 'READY')
        self.assertIn('no PDF libraries', asset.last_error)
        manifest = build_manifest(asset, 'document.pdf')
        self.assertEqual((manifest['cover'], manifest['pages'], manifest['lighter']), ([], [], None))


@needs_pdf_libs
class DocumentPipelineTests(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.override = override_settings(MEDIA_ROOT=self.root.name, MEDIA_ENGINE_TASK_MODE='eager')
        self.override.enable()
        cache.clear()

    def tearDown(self):
        self.override.disable()
        self.root.cleanup()

    def ingest(self, raw, name='menu.pdf'):
        upload = ContentFile(raw, name=name)
        asset, _ = ingest_uploaded_file(upload, profile='document.pdf', enqueue=False)
        return asset

    def test_ingestion_records_a_document_with_its_pages(self):
        asset = self.ingest(pdf_bytes(9))
        self.assertEqual(asset.media_kind, 'document')
        self.assertEqual(asset.processor, 'standard_document')
        self.assertEqual(asset.mime_type, 'application/pdf')
        self.assertEqual(asset.metadata_json['page_count'], 9)
        self.assertEqual((asset.width, asset.height), (595, 842))
        self.assertTrue(asset.original_file.name.endswith('.pdf'))

    def test_variants_cover_first_pages_and_manifest(self):
        asset = self.ingest(pdf_bytes(9))
        generate_document_variants(asset, 'document.pdf')
        asset.refresh_from_db()
        self.assertEqual(asset.status, 'READY')
        manifest = build_manifest(asset, 'document.pdf')
        self.assertEqual(manifest['media_kind'], 'document')
        self.assertEqual(manifest['page_count'], 9)
        self.assertEqual([c['width'] for c in manifest['cover']], [480, 960, 1440])
        self.assertEqual([p['page'] for p in manifest['pages']], [1, 2, 3, 4, 5, 6])
        self.assertAlmostEqual(manifest['page_ratio'], 842 / 595, places=3)
        self.assertTrue(manifest['cover'][0]['url'])
        # nothing is made twice
        count = MediaVariant.objects.filter(asset=asset).count()
        generate_document_variants(asset, 'document.pdf')
        self.assertEqual(MediaVariant.objects.filter(asset=asset).count(), count)

    def test_a_short_document_has_as_many_page_pictures_as_pages(self):
        asset = self.ingest(pdf_bytes(2))
        generate_document_variants(asset, 'document.pdf')
        self.assertEqual(len(build_manifest(asset, 'document.pdf')['pages']), 2)

    def test_a_file_that_is_not_a_pdf_is_refused(self):
        with self.assertRaises(ValidationError):
            self.ingest(b'not a pdf at all', name='menu.pdf')
        with self.assertRaises(ValidationError):
            self.ingest(pdf_bytes(1), name='menu.docx')

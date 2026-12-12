"""A binding keeps the name of the file it was made from: one asset serves every upload of the same content
and keeps the first upload's name, so a host can tell the same picture sent again from a new file."""
import io
import tempfile

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings
from PIL import Image

from media_engine.integration import ingest_model_field
from media_engine.models import MediaAsset, MediaBinding


def _png(colour):
    out = io.BytesIO()
    Image.new('RGB', (64, 48), colour).save(out, 'PNG')
    return out.getvalue()


class BindingSourceNameTests(TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.settings = override_settings(MEDIA_ROOT=self.root.name, MEDIA_ENGINE_TASK_MODE='sync')
        self.settings.enable()
        self.addCleanup(self.settings.disable)

    def host(self, name, content):
        """A host object with an image field: an asset row stands in for any model."""
        path = default_storage.save(f'hosts/{name}', ContentFile(content))
        return MediaAsset.objects.create(original_sha256=f'host-{name}', original_file=path, original_name=name, width=64, height=48)

    def test_the_same_picture_sent_again_is_bound_with_its_own_name(self):
        picture = _png('#a0603a')
        first = self.host('poster-1111.png', picture)
        again = self.host('poster-2222.png', picture)
        with self.captureOnCommitCallbacks(execute=False):
            one = ingest_model_field(first, field_name='original_file', profile='default')
            two = ingest_model_field(again, field_name='original_file', profile='default')
        self.assertEqual(one.asset_id, two.asset_id)                 # one asset for one content
        self.assertEqual(one.asset.original_name, 'poster-1111.png')  # named as its first upload
        self.assertEqual(one.source_name, 'poster-1111.png')
        self.assertEqual(two.source_name, 'poster-2222.png')        # each binding knows its own file

    def test_a_new_file_updates_the_name(self):
        host = self.host('logo-1.png', _png('#123456'))
        with self.captureOnCommitCallbacks(execute=False):
            ingest_model_field(host, field_name='original_file', profile='default')
            path = default_storage.save('hosts/logo-2.png', ContentFile(_png('#654321')))
            MediaAsset.objects.filter(pk=host.pk).update(original_file=path)
            host.refresh_from_db()
            binding = ingest_model_field(host, field_name='original_file', profile='default')
        self.assertEqual(binding.source_name, 'logo-2.png')
        self.assertEqual(MediaBinding.objects.filter(object_id=str(host.pk)).count(), 1)

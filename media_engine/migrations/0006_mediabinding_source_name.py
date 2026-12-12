from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('media_engine', '0005_panorama_build_publication'),
    ]

    operations = [
        migrations.AddField(
            model_name='mediabinding',
            name='source_name',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
    ]

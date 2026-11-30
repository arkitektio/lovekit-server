from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('bridge', '0004_stream_video_format'),
    ]

    operations = [
        migrations.AddField(
            model_name='stream',
            name='settings',
            field=models.JSONField(blank=True, help_text='How the publisher sends it: max_framerate and max_bitrate, sample_rate and channels, or max_rate', null=True),
        ),
    ]

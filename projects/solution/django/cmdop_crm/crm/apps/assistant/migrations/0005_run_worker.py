from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_assistant', '0004_run_read'),
    ]

    operations = [
        migrations.AddField(model_name='run', name='claimed_at', field=models.DateTimeField(null=True)),
        migrations.AddField(model_name='run', name='beat_at', field=models.DateTimeField(null=True)),
        migrations.AddField(model_name='run', name='tool_calls', field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='run', name='reports', field=models.PositiveIntegerField(default=0)),
    ]

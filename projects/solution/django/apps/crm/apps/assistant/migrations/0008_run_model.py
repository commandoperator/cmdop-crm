from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_assistant', '0007_lead_and_thread'),
    ]

    operations = [
        migrations.AddField(model_name='run', name='model', field=models.CharField(blank=True, default='', max_length=64)),
    ]

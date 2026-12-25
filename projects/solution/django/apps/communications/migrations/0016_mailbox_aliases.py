from django.db import migrations, models
from django.db.models import JSONField, Value


class Migration(migrations.Migration):

    dependencies = [
        ('crm_communications', '0015_summary_party'),
    ]

    operations = [
        migrations.AddField(
            model_name='mailroute',
            name='aliases',
            field=models.JSONField(blank=True, db_default=Value({}, output_field=JSONField()), default=dict),
        ),
        migrations.AddField(
            model_name='threadsummary',
            name='alias',
            field=models.EmailField(blank=True, db_default='', default='', max_length=254),
        ),
    ]

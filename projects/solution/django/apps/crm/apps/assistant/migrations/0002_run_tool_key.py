from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0010_projectaccess_assistant_use_and_more'),
        ('crm_assistant', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='run',
            name='tool_key_digest',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.UniqueConstraint(condition=models.Q(('tool_key_digest', ''), _negated=True), fields=('tool_key_digest',), name='assistant_run_tool_key'),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0008_projectaccess_restriction_release'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='channel_change',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('channel_change', False), ('directory_read', True), _connector='OR'), name='crm_channel_change_requires_read'),
        ),
    ]

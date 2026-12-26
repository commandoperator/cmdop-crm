from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0009_projectaccess_channel_change'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='assistant_use',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('assistant_use', False), ('directory_read', True), _connector='OR'), name='crm_assistant_use_requires_read'),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0011_tenant_display_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='calls_use',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('calls_use', False), ('directory_read', True), _connector='OR'), name='crm_calls_use_requires_read'),
        ),
    ]

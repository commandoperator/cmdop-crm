from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0004_project_display_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='directory_identity_change',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('directory_identity_change', False), ('directory_read', True), _connector='OR'), name='crm_directory_identity_change_requires_read'),
        ),
    ]

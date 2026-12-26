from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0005_projectaccess_directory_identity_change'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='directory_relation_change',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('directory_relation_change', False), ('directory_read', True), _connector='OR'), name='crm_directory_relation_change_requires_read'),
        ),
    ]

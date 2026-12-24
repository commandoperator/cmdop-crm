from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0002_knowledge_operator_grant'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='directory_create',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='projectaccess',
            name='directory_read',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='project',
            constraint=models.UniqueConstraint(fields=('id', 'tenant'), name='crm_project_id_tenant'),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('directory_create', False), ('directory_read', True), _connector='OR'), name='crm_directory_create_requires_read'),
        ),
    ]

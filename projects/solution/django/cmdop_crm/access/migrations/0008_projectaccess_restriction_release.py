from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0007_projectaccess_sales'),
    ]

    operations = [
        migrations.AddField(
            model_name='projectaccess',
            name='restriction_release',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='projectaccess',
            constraint=models.CheckConstraint(condition=models.Q(('restriction_release', False), ('directory_read', True), _connector='OR'), name='crm_restriction_release_requires_read'),
        ),
    ]

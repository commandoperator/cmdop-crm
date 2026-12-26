from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0010_projectaccess_assistant_use_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='tenant',
            name='display_name',
            field=models.CharField(blank=True, max_length=120, null=True, unique=True),
        ),
    ]

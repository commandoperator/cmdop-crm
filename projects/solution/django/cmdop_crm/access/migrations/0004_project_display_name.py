from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("crm_access", "0003_projectaccess_directory_create_and_more")]
    operations = [
        migrations.AddField(
            model_name="project",
            name="display_name",
            field=models.CharField(blank=True, max_length=160, null=True),
        ),
    ]

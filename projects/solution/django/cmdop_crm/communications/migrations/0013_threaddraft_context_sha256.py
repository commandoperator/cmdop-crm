from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("crm_communications", "0012_threaddraft")]

    operations = [
        migrations.AddField(
            model_name="threaddraft",
            name="context_sha256",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]

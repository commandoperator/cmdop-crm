from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_sales", "0013_release_held_lead"),
    ]

    operations = [
        migrations.AddField(
            model_name="stage",
            name="after_sent",
            field=models.SlugField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="stage",
            name="after_reply",
            field=models.SlugField(blank=True, default="", max_length=64),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_sales", "0015_leaddraft"),
    ]

    operations = [
        migrations.AddField(
            model_name="stage",
            name="follow_up_dates",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="deal",
            name="next_follow_up_reason",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
    ]

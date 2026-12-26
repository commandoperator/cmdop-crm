import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_communications", "0011_mailbox_one_organization"),
    ]

    operations = [
        migrations.CreateModel(
            name="ThreadDraft",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("source_revision", models.CharField(max_length=200)),
                ("reply_to", models.CharField(max_length=200)),
                ("tones", models.JSONField()),
                ("withheld", models.JSONField(blank=True, default=list)),
                ("missing", models.JSONField(blank=True, default=dict)),
                ("model", models.CharField(max_length=120)),
                ("created_at", models.DateTimeField(auto_now=True)),
                ("provider_draft_id", models.CharField(blank=True, default="", max_length=200)),
                ("copied_at", models.DateTimeField(blank=True, null=True)),
                ("source", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="drafts",
                                                to="crm_communications.replysource")),
            ],
        ),
    ]

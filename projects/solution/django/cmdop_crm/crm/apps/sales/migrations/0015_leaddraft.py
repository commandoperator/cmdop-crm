import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_access", "0013_projectaccess_sales_private"),
        ("crm_sales", "0014_stage_mail_moves"),
    ]

    operations = [
        migrations.CreateModel(
            name="LeadDraft",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("digest", models.CharField(max_length=64)),
                ("basis", models.CharField(max_length=8)),
                ("sender", models.EmailField(blank=True, default="", max_length=254)),
                ("tones", models.JSONField()),
                ("withheld", models.JSONField(blank=True, default=list)),
                ("missing", models.JSONField(blank=True, default=dict)),
                ("model", models.CharField(max_length=120)),
                ("created_at", models.DateTimeField(auto_now=True)),
                ("provider_draft_id", models.CharField(blank=True, default="", max_length=200)),
                ("copied_at", models.DateTimeField(blank=True, null=True)),
                ("lead", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="drafts",
                                              to="crm_sales.lead")),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                              to="crm_access.project")),
            ],
            options={
                "constraints": [models.CheckConstraint(condition=models.Q(("basis__in", ("standard", "example", "material"))),
                                                       name="sales_lead_draft_basis")],
            },
        ),
    ]

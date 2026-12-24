import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_access", "0013_projectaccess_sales_private"),
    ]

    operations = [
        migrations.CreateModel(
            name="ApiKey",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("kind", models.CharField(choices=[("read", "Read only"), ("write", "Read and write"),
                                                   ("admin", "Owner admin")], max_length=8)),
                ("label", models.CharField(max_length=80)),
                ("prefix", models.CharField(max_length=12, unique=True)),
                ("digest", models.CharField(max_length=64)),
                ("enabled", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("membership", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="api_keys",
                                                 to="crm_access.membership")),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="api_keys",
                                              to="crm_access.project")),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("kind__in", ("read", "write", "admin"))),
                                           name="crm_api_key_kind"),
                    models.CheckConstraint(condition=models.Q(("label", ""), _negated=True), name="crm_api_key_label"),
                    models.CheckConstraint(condition=models.Q(models.Q(("enabled", True), ("revoked_at__isnull", True)),
                                                              ("enabled", False), _connector="OR"),
                                           name="crm_api_key_revoked_off"),
                ],
            },
        ),
        migrations.CreateModel(
            name="ApiCall",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("action", models.CharField(max_length=80)),
                ("outcome", models.CharField(choices=[("ok", "Done"), ("refused", "Refused"), ("failed", "Failed")],
                                             max_length=8)),
                ("at", models.DateTimeField(auto_now_add=True)),
                ("key", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="calls",
                                          to="crm_access.apikey")),
            ],
            options={
                "indexes": [models.Index(fields=["key", "at"], name="crm_api_call_key_at")],
                "constraints": [models.CheckConstraint(condition=models.Q(("outcome__in", ("ok", "refused", "failed"))),
                                                       name="crm_api_call_outcome")],
            },
        ),
    ]

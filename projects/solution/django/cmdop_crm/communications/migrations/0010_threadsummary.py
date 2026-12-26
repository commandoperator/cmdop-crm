import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("crm_communications", "0009_sendintent_selected_assignment")]

    operations = [
        migrations.CreateModel(
            name="ThreadSummary",
            fields=[
                ("source", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                                                serialize=False, to="crm_communications.replysource")),
                ("sender_name", models.CharField(blank=True, default="", max_length=200)),
                ("sender_email", models.EmailField(blank=True, default="", max_length=254)),
                ("subject", models.CharField(blank=True, default="", max_length=240)),
                ("snippet", models.CharField(blank=True, default="", max_length=200)),
                ("latest_message_at", models.DateTimeField()),
                ("message_count", models.PositiveIntegerField()),
                ("unread", models.BooleanField(default=False)),
                ("mailbox", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                              to="crm_communications.mailbox")),
            ],
            options={
                "indexes": [models.Index(fields=["mailbox", "-latest_message_at"], name="crm_mail_summary_latest")],
                "constraints": [models.CheckConstraint(
                    condition=models.Q(("message_count__gte", 1), ("message_count__lte", 1000)),
                    name="crm_mail_summary_count_bounded")],
            },
        ),
    ]

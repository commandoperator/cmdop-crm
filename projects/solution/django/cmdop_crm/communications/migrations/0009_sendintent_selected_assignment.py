from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("crm_communications", "0008_sender_settings")]

    operations = [
        migrations.AddField(
            model_name="sendintent",
            name="selected_assignment_id",
            field=models.UUIDField(editable=False, null=True),
        ),
    ]

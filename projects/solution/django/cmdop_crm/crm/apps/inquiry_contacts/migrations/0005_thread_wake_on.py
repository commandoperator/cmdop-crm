from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("crm_inquiry_contacts", "0004_reply_consent"),
    ]

    operations = [
        migrations.AddField(model_name="threaddone", name="wake_on", field=models.DateField(null=True)),
    ]

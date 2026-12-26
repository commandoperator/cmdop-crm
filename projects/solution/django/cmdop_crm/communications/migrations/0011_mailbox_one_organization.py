from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_communications', '0010_threadsummary'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='mailbox',
            constraint=models.UniqueConstraint(fields=('provider', 'physical_ref'), name='crm_mail_one_organization'),
        ),
    ]

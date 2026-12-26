"""The sales type a stage earns a person."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_sales', '0003_owner_only_and_on_hold'),
    ]

    operations = [
        migrations.AddField(
            model_name='stage',
            name='contact_type',
            field=models.CharField(blank=True, choices=[('lead', 'Lead'), ('prospect', 'Prospect'), ('client', 'Client')],
                                   default='', max_length=8),
        ),
    ]

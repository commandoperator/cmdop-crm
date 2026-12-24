"""Owner-only stages and the on-hold pause."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_sales', '0002_salescommand'),
    ]

    operations = [
        migrations.AddField(
            model_name='stage',
            name='owner_only',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='deal',
            name='on_hold_reason',
            field=models.CharField(blank=True, default='', max_length=160),
        ),
        migrations.AlterField(
            model_name='salescommand',
            name='kind',
            field=models.CharField(choices=[('lead_status', 'Lead status'), ('convert', 'Convert lead'),
                                            ('follow_up', 'Next follow-up'), ('on_hold', 'On hold')], max_length=16),
        ),
        migrations.RemoveConstraint(model_name='salescommand', name='sales_command_kind'),
        migrations.AddConstraint(
            model_name='salescommand',
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=('lead_status', 'convert', 'follow_up', 'on_hold')),
                name='sales_command_kind'),
        ),
        migrations.RemoveConstraint(model_name='salescommand', name='sales_command_target'),
        migrations.AddConstraint(
            model_name='salescommand',
            constraint=models.CheckConstraint(
                condition=(models.Q(kind='lead_status', lead__isnull=False, deal__isnull=True)
                           | models.Q(kind='convert', lead__isnull=False, deal__isnull=False)
                           | models.Q(kind__in=('follow_up', 'on_hold'), lead__isnull=True, deal__isnull=False)),
                name='sales_command_target'),
        ),
    ]

"""The release command for held leads (its kind, and a lead as its target)."""
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0013_projectaccess_sales_private'),
        ('crm_sales', '0012_events_and_snoozes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='salescommand',
            name='sales_command_kind',
        ),
        migrations.RemoveConstraint(
            model_name='salescommand',
            name='sales_command_target',
        ),
        migrations.AlterField(
            model_name='salescommand',
            name='kind',
            field=models.CharField(choices=[('lead_status', 'Lead status'), ('convert', 'Convert lead'), ('follow_up', 'Next follow-up'), ('on_hold', 'On hold'), ('contact', 'One-to-one contact'), ('edit', 'Edit deal fields'), ('undo', 'Undo a field change'), ('release', 'Release a held lead')], max_length=16),
        ),
        migrations.AddConstraint(
            model_name='salescommand',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ('lead_status', 'convert', 'follow_up', 'on_hold', 'contact', 'edit', 'undo', 'release'))), name='sales_command_kind'),
        ),
        migrations.AddConstraint(
            model_name='salescommand',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('deal__isnull', True), ('kind__in', ('lead_status', 'release')), ('lead__isnull', False)), models.Q(('deal__isnull', False), ('kind', 'convert'), ('lead__isnull', False)), models.Q(('deal__isnull', False), ('kind__in', ('follow_up', 'on_hold', 'contact', 'edit')), ('lead__isnull', True)), models.Q(('deal__isnull', False), ('kind', 'undo'), ('lead__isnull', True)), models.Q(('deal__isnull', True), ('kind', 'undo'), ('lead__isnull', False)), _connector='OR'), name='sales_command_target'),
        ),
    ]

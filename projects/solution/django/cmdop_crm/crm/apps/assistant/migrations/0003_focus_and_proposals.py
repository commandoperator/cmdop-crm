import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0010_projectaccess_assistant_use_and_more'),
        ('crm_assistant', '0002_run_tool_key'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Proposal',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(choices=[('reply_draft', 'Reply draft'), ('follow_up_date', 'Follow-up date'), ('stage_move', 'Stage move'), ('note', 'Note')], max_length=16)),
                ('target_kind', models.CharField(max_length=8)),
                ('target_id', models.UUIDField()),
                ('title', models.CharField(max_length=200)),
                ('payload', models.JSONField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.AddField(
            model_name='run',
            name='focus_id',
            field=models.UUIDField(null=True),
        ),
        migrations.AddField(
            model_name='run',
            name='focus_kind',
            field=models.CharField(blank=True, default='', max_length=8),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('focus_id__isnull', True), ('focus_kind', '')), models.Q(('focus_id__isnull', False), ('focus_kind__in', ('contact', 'deal'))), _connector='OR'), name='assistant_run_focus'),
        ),
        migrations.AddField(
            model_name='proposal',
            name='run',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='proposals', to='crm_assistant.run'),
        ),
        migrations.AddConstraint(
            model_name='proposal',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('kind__in', ('reply_draft', 'follow_up_date', 'stage_move', 'note'))), models.Q(('target_kind__in', ('contact', 'deal'))), models.Q(('title', ''), _negated=True)), name='assistant_proposal_valid'),
        ),
    ]

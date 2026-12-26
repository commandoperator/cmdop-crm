import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('crm_access', '0010_projectaccess_assistant_use_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Thread',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('engine', models.CharField(choices=[('claude', 'Claude Code'), ('codex', 'Codex')], max_length=8)),
                ('engine_session', models.CharField(blank=True, default='', max_length=64)),
                ('title', models.CharField(max_length=160)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
        ),
        migrations.CreateModel(
            name='Run',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('question', models.TextField(blank=True)),
                ('state', models.CharField(choices=[('running', 'Running'), ('answered', 'Answered'), ('stopped', 'Stopped'), ('failed', 'Failed')], default='running', max_length=8)),
                ('stop_requested', models.BooleanField(default=False)),
                ('last_seq', models.PositiveIntegerField(default=0)),
                ('deadline', models.DateTimeField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('finished_at', models.DateTimeField(null=True)),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
                ('thread', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='runs', to='crm_assistant.thread')),
            ],
        ),
        migrations.CreateModel(
            name='Event',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('seq', models.PositiveIntegerField()),
                ('kind', models.CharField(max_length=24)),
                ('data', models.JSONField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='crm_assistant.run')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('run', 'seq'), name='assistant_event_seq'), models.CheckConstraint(condition=models.Q(models.Q(('seq__gte', 1)), models.Q(('kind__in', ('status', 'text.delta', 'text', 'step.started', 'step.finished', 'approval.requested', 'proposal', 'usage', 'error', 'done')))), name='assistant_event_valid')],
            },
        ),
        migrations.CreateModel(
            name='Command',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('command_id', models.UUIDField()),
                ('action', models.CharField(choices=[('ask', 'Ask'), ('stop', 'Stop'), ('decide', 'Decide')], max_length=8)),
                ('payload_digest', models.CharField(max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='commands', to='crm_assistant.run')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('project', 'actor', 'command_id'), name='assistant_command'), models.CheckConstraint(condition=models.Q(('action__in', ('ask', 'stop', 'decide'))), name='assistant_command_valid')],
            },
        ),
        migrations.CreateModel(
            name='Approval',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.CharField(max_length=64)),
                ('title', models.CharField(max_length=200)),
                ('decision', models.CharField(choices=[('allow', 'Allow once'), ('deny', 'Deny')], max_length=5, null=True)),
                ('decided_at', models.DateTimeField(null=True)),
                ('used', models.BooleanField(default=False)),
                ('next_run', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='continues', to='crm_assistant.run')),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='approvals', to='crm_assistant.run')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('run', 'key'), name='assistant_approval_key'), models.CheckConstraint(condition=models.Q(models.Q(('decided_at__isnull', True), ('decision__isnull', True), ('next_run__isnull', True), ('used', False)), models.Q(('decided_at__isnull', False), ('decision', 'deny'), ('next_run__isnull', True), ('used', False)), models.Q(('decided_at__isnull', False), ('decision', 'allow'), ('next_run__isnull', False)), _connector='OR'), name='assistant_approval_decided')],
            },
        ),
        migrations.AddConstraint(
            model_name='thread',
            constraint=models.UniqueConstraint(fields=('id', 'tenant', 'project', 'owner'), name='assistant_thread_scope'),
        ),
        migrations.AddConstraint(
            model_name='thread',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('engine__in', ('claude', 'codex'))), models.Q(('title', ''), _negated=True)), name='assistant_thread_valid'),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.UniqueConstraint(condition=models.Q(('state', 'running')), fields=('thread',), name='assistant_one_active_run'),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.CheckConstraint(condition=models.Q(('state__in', ('running', 'answered', 'stopped', 'failed'))), name='assistant_run_state'),
        ),
        migrations.AddConstraint(
            model_name='run',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('finished_at__isnull', True), ('state', 'running')), models.Q(models.Q(('state', 'running'), _negated=True), ('finished_at__isnull', False)), _connector='OR'), name='assistant_run_finished'),
        ),
        # A thread lives in its project's tenant; a run lives in its thread's tenant, project and owner.
        migrations.RunSQL(
            sql=[
                ("ALTER TABLE crm_assistant_thread ADD CONSTRAINT assistant_thread_project_tenant "
                 "FOREIGN KEY (project_id, tenant_id) REFERENCES crm_access_project (id, tenant_id)"),
                ("ALTER TABLE crm_assistant_run ADD CONSTRAINT assistant_run_thread_scope "
                 "FOREIGN KEY (thread_id, tenant_id, project_id, owner_id) "
                 "REFERENCES crm_assistant_thread (id, tenant_id, project_id, owner_id)"),
            ],
            reverse_sql=[
                "ALTER TABLE crm_assistant_run DROP CONSTRAINT assistant_run_thread_scope",
                "ALTER TABLE crm_assistant_thread DROP CONSTRAINT assistant_thread_project_tenant",
            ],
        ),
    ]

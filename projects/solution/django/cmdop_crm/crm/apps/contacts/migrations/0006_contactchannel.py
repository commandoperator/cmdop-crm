import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0009_projectaccess_channel_change'),
        ('crm_contacts', '0005_restrictionrelease'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ContactChannel',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(choices=[('email', 'Email'), ('phone', 'Phone')], max_length=8)),
                ('value', models.CharField(max_length=320)),
                ('lookup', models.CharField(max_length=320, null=True)),
                ('source', models.CharField(choices=[('operator', 'Operator'), ('import', 'Import')], max_length=10)),
                ('enabled', models.BooleanField(default=True)),
                ('revision', models.PositiveBigIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('contact', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='channels', to='crm_contacts.contact')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'constraints': [
                    models.CheckConstraint(condition=models.Q(models.Q(kind__in=('email', 'phone')), models.Q(source__in=('operator', 'import')), ~models.Q(value=''), ~models.Q(lookup=''), models.Q(revision__gte=1)), name='directory_channel_valid'),
                    models.UniqueConstraint(condition=models.Q(('enabled', True), ('lookup__isnull', False)), fields=('project', 'contact', 'kind', 'lookup'), name='directory_channel_lookup'),
                    models.UniqueConstraint(condition=models.Q(('enabled', True), ('lookup__isnull', True)), fields=('project', 'contact', 'kind', 'value'), name='directory_channel_unresolved'),
                ],
            },
        ),
        migrations.CreateModel(
            name='ChannelCommand',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('add', 'Add'), ('retire', 'Retire')], max_length=8)),
                ('command_id', models.UUIDField()),
                ('payload_digest', models.CharField(max_length=64)),
                ('to_revision', models.PositiveBigIntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('channel', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='commands', to='crm_contacts.contactchannel')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'actor', 'command_id'), name='directory_channel_command'),
                    models.UniqueConstraint(fields=('channel', 'to_revision'), name='directory_channel_revision'),
                    models.CheckConstraint(condition=models.Q(('action__in', ('add', 'retire')), ('to_revision__gte', 1)), name='directory_channel_command_valid'),
                ],
            },
        ),
        # A channel lives with its contact's tenant and only in a project that holds the contact.
        migrations.RunSQL(
            sql=[
                ("ALTER TABLE crm_contacts_contactchannel ADD CONSTRAINT dir_channel_contact_tenant "
                 "FOREIGN KEY (contact_id, tenant_id) REFERENCES crm_contacts_contact (id, tenant_id)"),
                ("ALTER TABLE crm_contacts_contactchannel ADD CONSTRAINT dir_channel_project_binding "
                 "FOREIGN KEY (project_id, contact_id) REFERENCES crm_contacts_contactproject (project_id, contact_id)"),
            ],
            reverse_sql=[
                "ALTER TABLE crm_contacts_contactchannel DROP CONSTRAINT dir_channel_project_binding",
                "ALTER TABLE crm_contacts_contactchannel DROP CONSTRAINT dir_channel_contact_tenant",
            ],
        ),
    ]

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import cmdop_crm.calls.models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('crm_access', '0012_projectaccess_calls_use'),
        ('crm_contacts', '0006_contactchannel'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Room',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('slug', models.CharField(default=cmdop_crm.calls.models.new_slug, editable=False, max_length=32, unique=True)),
                ('title', models.CharField(blank=True, max_length=200)),
                ('state', models.CharField(choices=[('open', 'Open'), ('closed', 'Closed')], default='open', max_length=8)),
                ('recorded', models.BooleanField(default=True)),
                ('link_enabled', models.BooleanField(default=True)),
                ('personal_expires_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm_contacts.contact')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['tenant', 'project', '-created_at'], name='crm_calls_room_project')],
                'constraints': [
                    models.CheckConstraint(condition=models.Q(models.Q(('contact__isnull', True), ('personal_expires_at__isnull', True)), models.Q(('contact__isnull', False), ('personal_expires_at__isnull', False)), _connector='OR'), name='crm_calls_room_personal_pair'),
                    models.CheckConstraint(condition=models.Q(models.Q(('closed_at__isnull', True), ('state', 'open')), models.Q(('closed_at__isnull', False), ('state', 'closed')), _connector='OR'), name='crm_calls_room_closed_at'),
                ],
            },
        ),
        migrations.CreateModel(
            name='Seat',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('identity', models.CharField(default='', editable=False, max_length=40)),
                ('role', models.CharField(choices=[('host', 'Host'), ('guest', 'Guest')], max_length=8)),
                ('guest_name', models.CharField(blank=True, max_length=80)),
                ('guest_email', models.CharField(blank=True, max_length=254)),
                ('guest_phone', models.CharField(blank=True, max_length=32)),
                ('claim_sha256', models.CharField(blank=True, max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('joined_at', models.DateTimeField(blank=True, null=True)),
                ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm_contacts.contact')),
                ('room', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='seats', to='crm_calls.room')),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['created_at'],
                'constraints': [
                    models.UniqueConstraint(fields=('room', 'identity'), name='crm_calls_seat_identity'),
                    models.UniqueConstraint(condition=models.Q(('user__isnull', False)), fields=('room', 'user'), name='crm_calls_seat_user'),
                    models.UniqueConstraint(condition=models.Q(('contact__isnull', False)), fields=('room',), name='crm_calls_seat_one_contact'),
                    models.CheckConstraint(condition=models.Q(models.Q(('contact__isnull', True), ('role', 'host'), ('user__isnull', False)), models.Q(('role', 'guest'), ('user__isnull', True)), _connector='OR'), name='crm_calls_seat_role'),
                    models.CheckConstraint(condition=models.Q(('user__isnull', False), ('contact__isnull', False), models.Q(('guest_name', ''), _negated=True), _connector='OR'), name='crm_calls_seat_who'),
                ],
            },
        ),
    ]

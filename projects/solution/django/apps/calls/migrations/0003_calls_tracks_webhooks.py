import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_calls', '0002_seat_linked'),
    ]

    operations = [
        migrations.CreateModel(
            name='Call',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('state', models.CharField(choices=[('live', 'Live'), ('ended', 'Ended')], default='live', max_length=8)),
                ('livekit_room_sid', models.CharField(blank=True, max_length=64)),
                ('started_at', models.DateTimeField(auto_now_add=True)),
                ('ended_at', models.DateTimeField(blank=True, null=True)),
                ('error', models.CharField(blank=True, max_length=64)),
                ('room', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='calls', to='crm_calls.room')),
            ],
            options={
                'ordering': ['-started_at'],
                'constraints': [models.UniqueConstraint(condition=models.Q(('state', 'live')), fields=('room',), name='crm_calls_call_one_live'), models.CheckConstraint(condition=models.Q(models.Q(('ended_at__isnull', True), ('state', 'live')), models.Q(('ended_at__isnull', False), ('state', 'ended')), _connector='OR'), name='crm_calls_call_ended_at')],
            },
        ),
        migrations.CreateModel(
            name='WebhookEvent',
            fields=[
                ('event_id', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=32)),
                ('outcome', models.CharField(max_length=8)),
                ('received_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name='CallTrack',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('identity', models.CharField(blank=True, max_length=40)),
                ('livekit_track_id', models.CharField(max_length=64)),
                ('kind', models.CharField(blank=True, max_length=8)),
                ('source', models.CharField(blank=True, max_length=24)),
                ('published_at', models.DateTimeField(auto_now_add=True)),
                ('egress_id', models.CharField(blank=True, max_length=64)),
                ('file_state', models.CharField(choices=[('pending', 'Pending'), ('stored', 'Stored'), ('failed', 'Failed'), ('none', 'None')], default='pending', max_length=8)),
                ('file_path', models.CharField(blank=True, max_length=300)),
                ('file_size', models.BigIntegerField(blank=True, null=True)),
                ('error', models.CharField(blank=True, max_length=64)),
                ('call', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='tracks', to='crm_calls.call')),
                ('seat', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tracks', to='crm_calls.seat')),
            ],
            options={
                'ordering': ['published_at'],
                'indexes': [models.Index(fields=['egress_id'], name='crm_calls_track_egress')],
                'constraints': [models.UniqueConstraint(fields=('call', 'livekit_track_id'), name='crm_calls_track_unique')],
            },
        ),
    ]

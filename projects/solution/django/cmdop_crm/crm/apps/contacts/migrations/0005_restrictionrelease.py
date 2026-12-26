import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0008_projectaccess_restriction_release'),
        ('crm_contacts', '0004_contactrestriction'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='RestrictionRelease',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('command_id', models.UUIDField()),
                ('payload_digest', models.CharField(max_length=64)),
                ('evidence', models.TextField()),
                ('from_revision', models.PositiveBigIntegerField()),
                ('to_revision', models.PositiveBigIntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('restriction', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='releases', to='crm_contacts.contactrestriction')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'actor', 'command_id'), name='directory_release_command'),
                    models.UniqueConstraint(fields=('restriction', 'to_revision'), name='directory_release_revision'),
                    models.CheckConstraint(condition=models.Q(('to_revision', models.F('from_revision') + 1), models.Q(('evidence', ''), _negated=True)), name='directory_release_step'),
                ],
            },
        ),
    ]

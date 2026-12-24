import django.db.models.deletion
import django.db.models.expressions
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0006_projectaccess_directory_relation_change'),
        ('crm_contacts', '0002_directoryidentityrevision'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='affiliation',
            name='active',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='affiliation',
            name='version',
            field=models.PositiveBigIntegerField(default=1),
        ),
        migrations.AddConstraint(
            model_name='affiliation',
            constraint=models.CheckConstraint(condition=models.Q(('version__gte', 1)), name='directory_affiliation_version_positive'),
        ),
        migrations.CreateModel(
            name='DirectoryRelationChange',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('command_id', models.UUIDField()),
                ('payload_digest', models.CharField(max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('action', models.CharField(choices=[('add', 'Add'), ('remove', 'Remove')], max_length=8)),
                ('from_version', models.PositiveBigIntegerField()),
                ('to_version', models.PositiveBigIntegerField()),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('affiliation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.affiliation')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'actor', 'command_id'), name='directory_relation_command'),
                    models.CheckConstraint(condition=models.Q(('action__in', ('add', 'remove')), ('to_version__gte', 1), ('to_version', django.db.models.expressions.CombinedExpression(models.F('from_version'), '+', models.Value(1)))), name='directory_relation_change_step'),
                ],
            },
        ),
        # The audit row must name an edge of the same project (database-only key).
        migrations.RunSQL(
            sql=[
                ("ALTER TABLE crm_contacts_affiliation ADD CONSTRAINT dir_affiliation_id_project "
                 "UNIQUE (id, project_id)"),
                ("ALTER TABLE crm_contacts_directoryrelationchange ADD CONSTRAINT dir_relation_change_project "
                 "FOREIGN KEY (affiliation_id, project_id) REFERENCES crm_contacts_affiliation (id, project_id)"),
            ],
            reverse_sql=[
                "ALTER TABLE crm_contacts_directoryrelationchange DROP CONSTRAINT dir_relation_change_project",
                "ALTER TABLE crm_contacts_affiliation DROP CONSTRAINT dir_affiliation_id_project",
            ],
        ),
    ]

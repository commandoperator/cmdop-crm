import django.db.models.deletion
import django.db.models.expressions
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0005_projectaccess_directory_identity_change'),
        ('crm_contacts', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DirectoryIdentityRevision',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('contact', 'Contact'), ('company', 'Company')], max_length=12)),
                ('command_id', models.UUIDField()),
                ('payload_digest', models.CharField(max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('from_version', models.PositiveBigIntegerField()),
                ('to_version', models.PositiveBigIntegerField()),
                ('previous_name', models.CharField(max_length=255)),
                ('name', models.CharField(max_length=255)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('company', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.company')),
                ('contact', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.contact')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'actor', 'kind', 'command_id'), name='directory_identity_command'),
                    models.CheckConstraint(condition=models.Q(models.Q(('company__isnull', True), ('contact__isnull', False), ('kind', 'contact')), models.Q(('company__isnull', False), ('contact__isnull', True), ('kind', 'company')), _connector='OR'), name='directory_identity_revision_kind'),
                    models.CheckConstraint(condition=models.Q(('from_version__gte', 1), ('to_version', django.db.models.expressions.CombinedExpression(models.F('from_version'), '+', models.Value(1))), models.Q(('name', ''), _negated=True), models.Q(('name', models.F('previous_name')), _negated=True)), name='directory_identity_revision_step'),
                ],
            },
        ),
        # The revision must name an identity bound to the same project (database-only key).
        migrations.RunSQL(
            sql=[
                ("ALTER TABLE crm_contacts_directoryidentityrevision ADD CONSTRAINT dir_revision_contact_project "
                 "FOREIGN KEY (project_id, contact_id) REFERENCES crm_contacts_contactproject (project_id, contact_id)"),
                ("ALTER TABLE crm_contacts_directoryidentityrevision ADD CONSTRAINT dir_revision_company_project "
                 "FOREIGN KEY (project_id, company_id) REFERENCES crm_contacts_companyproject (project_id, company_id)"),
            ],
            reverse_sql=[
                "ALTER TABLE crm_contacts_directoryidentityrevision DROP CONSTRAINT dir_revision_company_project",
                "ALTER TABLE crm_contacts_directoryidentityrevision DROP CONSTRAINT dir_revision_contact_project",
            ],
        ),
    ]

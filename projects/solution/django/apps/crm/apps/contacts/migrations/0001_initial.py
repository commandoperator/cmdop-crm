import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('crm_access', '0003_projectaccess_directory_create_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Company',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=255)),
                ('version', models.PositiveBigIntegerField(default=1)),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='CompanyProject',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('enabled', models.BooleanField(default=True)),
                ('version', models.PositiveBigIntegerField(default=1)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.company')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='Contact',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=255)),
                ('version', models.PositiveBigIntegerField(default=1)),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='ContactProject',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('enabled', models.BooleanField(default=True)),
                ('version', models.PositiveBigIntegerField(default=1)),
                ('contact', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.contact')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='Affiliation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
                ('company_binding', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.companyproject')),
                ('contact_binding', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.contactproject')),
            ],
        ),
        migrations.CreateModel(
            name='DirectoryCreation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('contact', 'Contact'), ('company', 'Company')], max_length=12)),
                ('command_id', models.UUIDField()),
                ('payload_digest', models.CharField(max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('company', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.company')),
                ('contact', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.contact')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
        ),
        migrations.AddConstraint(
            model_name='company',
            constraint=models.UniqueConstraint(fields=('id', 'tenant'), name='dir_company_id_tenant'),
        ),
        migrations.AddConstraint(
            model_name='company',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('name', ''), _negated=True), ('version__gte', 1)), name='dir_company_name_version'),
        ),
        migrations.AddConstraint(
            model_name='companyproject',
            constraint=models.UniqueConstraint(fields=('id', 'project'), name='dir_companyproject_id_project'),
        ),
        migrations.AddConstraint(
            model_name='companyproject',
            constraint=models.CheckConstraint(condition=models.Q(('version__gte', 1)), name='dir_companyproject_version_positive'),
        ),
        migrations.AddConstraint(
            model_name='companyproject',
            constraint=models.UniqueConstraint(fields=('project', 'company'), name='directory_project_company'),
        ),
        migrations.AddConstraint(
            model_name='contact',
            constraint=models.UniqueConstraint(fields=('id', 'tenant'), name='dir_contact_id_tenant'),
        ),
        migrations.AddConstraint(
            model_name='contact',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('name', ''), _negated=True), ('version__gte', 1)), name='dir_contact_name_version'),
        ),
        migrations.AddConstraint(
            model_name='contactproject',
            constraint=models.UniqueConstraint(fields=('id', 'project'), name='dir_contactproject_id_project'),
        ),
        migrations.AddConstraint(
            model_name='contactproject',
            constraint=models.CheckConstraint(condition=models.Q(('version__gte', 1)), name='dir_contactproject_version_positive'),
        ),
        migrations.AddConstraint(
            model_name='contactproject',
            constraint=models.UniqueConstraint(fields=('project', 'contact'), name='directory_project_contact'),
        ),
        migrations.AddConstraint(
            model_name='affiliation',
            constraint=models.UniqueConstraint(fields=('contact_binding', 'company_binding'), name='directory_affiliation_unique'),
        ),
        migrations.AddConstraint(
            model_name='directorycreation',
            constraint=models.UniqueConstraint(fields=('project', 'actor', 'kind', 'command_id'), name='directory_create_command'),
        ),
        migrations.AddConstraint(
            model_name='directorycreation',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('company__isnull', True), ('contact__isnull', False), ('kind', 'contact')), models.Q(('company__isnull', False), ('contact__isnull', True), ('kind', 'company')), _connector='OR'), name='directory_create_binding_kind'),
        ),
        # Composite keys are database-only. Django models expose their ordinary FKs.
        migrations.RunSQL(
            sql=[
                "ALTER TABLE crm_contacts_contactproject ADD CONSTRAINT dir_contact_project_tenant "
                "FOREIGN KEY (project_id, tenant_id) REFERENCES crm_access_project (id, tenant_id)",
                "ALTER TABLE crm_contacts_contactproject ADD CONSTRAINT dir_contact_identity_tenant "
                "FOREIGN KEY (contact_id, tenant_id) REFERENCES crm_contacts_contact (id, tenant_id)",
                "ALTER TABLE crm_contacts_affiliation ADD CONSTRAINT dir_affiliation_contact_project "
                "FOREIGN KEY (contact_binding_id, project_id) REFERENCES crm_contacts_contactproject (id, project_id)",
                "ALTER TABLE crm_contacts_directorycreation ADD CONSTRAINT dir_creation_contact_project "
                "FOREIGN KEY (project_id, contact_id) REFERENCES crm_contacts_contactproject (project_id, contact_id)",
                "ALTER TABLE crm_contacts_companyproject ADD CONSTRAINT dir_company_project_tenant "
                "FOREIGN KEY (project_id, tenant_id) REFERENCES crm_access_project (id, tenant_id)",
                "ALTER TABLE crm_contacts_companyproject ADD CONSTRAINT dir_company_identity_tenant "
                "FOREIGN KEY (company_id, tenant_id) REFERENCES crm_contacts_company (id, tenant_id)",
                "ALTER TABLE crm_contacts_affiliation ADD CONSTRAINT dir_affiliation_company_project "
                "FOREIGN KEY (company_binding_id, project_id) REFERENCES crm_contacts_companyproject (id, project_id)",
                "ALTER TABLE crm_contacts_directorycreation ADD CONSTRAINT dir_creation_company_project "
                "FOREIGN KEY (project_id, company_id) REFERENCES crm_contacts_companyproject (project_id, company_id)",
            ],
            reverse_sql=[
                "ALTER TABLE crm_contacts_directorycreation DROP CONSTRAINT dir_creation_company_project",
                "ALTER TABLE crm_contacts_affiliation DROP CONSTRAINT dir_affiliation_company_project",
                "ALTER TABLE crm_contacts_companyproject DROP CONSTRAINT dir_company_identity_tenant",
                "ALTER TABLE crm_contacts_companyproject DROP CONSTRAINT dir_company_project_tenant",
                "ALTER TABLE crm_contacts_directorycreation DROP CONSTRAINT dir_creation_contact_project",
                "ALTER TABLE crm_contacts_affiliation DROP CONSTRAINT dir_affiliation_contact_project",
                "ALTER TABLE crm_contacts_contactproject DROP CONSTRAINT dir_contact_identity_tenant",
                "ALTER TABLE crm_contacts_contactproject DROP CONSTRAINT dir_contact_project_tenant",
            ],
        ),
    ]

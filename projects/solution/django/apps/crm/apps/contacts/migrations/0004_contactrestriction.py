import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0006_projectaccess_directory_relation_change'),
        ('crm_contacts', '0003_affiliation_state_directoryrelationchange'),
    ]

    operations = [
        migrations.CreateModel(
            name='ContactRestriction',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('flag', models.CharField(choices=[('contact', 'Do not contact'), ('followup', 'Do not follow up')], max_length=12)),
                ('source_position', models.PositiveBigIntegerField(default=0)),
                ('source_blocked', models.BooleanField(null=True)),
                ('blocked', models.BooleanField(null=True)),
                ('needs_review', models.BooleanField(default=False)),
                ('revision', models.PositiveBigIntegerField(default=0)),
                ('contact', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_contacts.contact')),
                ('tenant', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.tenant')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('tenant', 'contact', 'flag'), name='directory_restriction_flag'),
                    models.CheckConstraint(condition=models.Q(('flag__in', ('contact', 'followup'))), name='directory_restriction_kind'),
                ],
            },
        ),
        migrations.CreateModel(
            name='RestrictionObservation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('position', models.PositiveBigIntegerField()),
                ('value', models.BooleanField(null=True)),
                ('reason', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('restriction', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='observations', to='crm_contacts.contactrestriction')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('restriction', 'position'), name='directory_restriction_position'),
                    models.CheckConstraint(condition=models.Q(('position__gte', 1)), name='directory_restriction_position_positive'),
                ],
            },
        ),
        # A restriction belongs to a contact of the same tenant (database-only composite key).
        migrations.RunSQL(
            sql=[
                ("ALTER TABLE crm_contacts_contactrestriction ADD CONSTRAINT dir_restriction_contact_tenant "
                 "FOREIGN KEY (contact_id, tenant_id) REFERENCES crm_contacts_contact (id, tenant_id)"),
            ],
            reverse_sql=[
                "ALTER TABLE crm_contacts_contactrestriction DROP CONSTRAINT dir_restriction_contact_tenant",
            ],
        ),
    ]

import django.db.models.deletion
from django.db import migrations, models


# The bridge owns these supporting keys only when installed. Its parent apps
# remain independently migratable and their own tables can contain unlinked rows.
PARENT_KEYS = [
    ("crm_contacts_contactproject", "inquiry_directory_identity", "id, project_id, contact_id"),
    ("crm_communications_replysource", "inquiry_source_route_mailbox", "id, route_id, mailbox_id"),
    ("crm_communications_mailroute", "inquiry_route_project_mailbox", "id, project_id, mailbox_id"),
    ("crm_communications_mailbox", "inquiry_mailbox_tenant", "id, tenant_id"),
]
SCOPED_FKS = [
    ("inquiry_contact_source", "source_id, route_id, mailbox_id",
     "crm_communications_replysource", "id, route_id, mailbox_id"),
    ("inquiry_contact_route", "route_id, project_id, mailbox_id",
     "crm_communications_mailroute", "id, project_id, mailbox_id"),
    ("inquiry_contact_mailbox", "mailbox_id, tenant_id", "crm_communications_mailbox", "id, tenant_id"),
    ("inquiry_contact_project", "project_id, tenant_id", "crm_access_project", "id, tenant_id"),
    ("inquiry_contact_directory", "contact_binding_id, project_id, contact_id",
     "crm_contacts_contactproject", "id, project_id, contact_id"),
]
LINK_TABLE = "crm_inquiry_contacts_inquirycontact"


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("crm_communications", "0009_sendintent_selected_assignment"),
        ("crm_contacts", "0001_initial"),
    ]
    operations = [
        migrations.CreateModel(
            name="InquiryContact",
            fields=[
                ("source", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                    primary_key=True, serialize=False, to="crm_communications.replysource")),
                ("contact_id", models.UUIDField(editable=False)),
                ("mailbox_incarnation", models.UUIDField(editable=False)),
                ("binding_generation", models.PositiveBigIntegerField(editable=False)),
                ("route_generation", models.PositiveBigIntegerField(editable=False)),
                ("enabled", models.BooleanField(default=True)),
                ("contact_binding", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                      to="crm_contacts.contactproject")),
                ("mailbox", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                              to="crm_communications.mailbox")),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm_access.project")),
                ("route", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                            to="crm_communications.mailroute")),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm_access.tenant")),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(binding_generation__gte=1, route_generation__gte=1),
                                           name="inquiry_contact_positive_epochs"),
                ],
            },
        ),
        migrations.RunSQL(
            sql=[
                f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE ({columns})"
                for table, name, columns in PARENT_KEYS
            ] + [
                f"ALTER TABLE {LINK_TABLE} ADD CONSTRAINT {name} FOREIGN KEY ({columns}) "
                f"REFERENCES {parent} ({keys})"
                for name, columns, parent, keys in SCOPED_FKS
            ],
            reverse_sql=[
                f"ALTER TABLE {LINK_TABLE} DROP CONSTRAINT {name}" for name, *_ in reversed(SCOPED_FKS)
            ] + [
                f"ALTER TABLE {table} DROP CONSTRAINT {name}" for table, name, _ in reversed(PARENT_KEYS)
            ],
        ),
    ]

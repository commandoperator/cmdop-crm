"""Brands and the lead-source registry."""
import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_access', '0007_projectaccess_sales'),
        ('crm_sales', '0004_stage_contact_type'),
    ]

    operations = [
        migrations.CreateModel(
            name='Brand',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('key', models.SlugField(max_length=64)),
                ('name', models.CharField(max_length=120)),
                ('sending_address', models.EmailField(blank=True, default='', max_length=254)),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'key'), name='sales_brand_key'),
                    models.CheckConstraint(condition=models.Q(models.Q(('key', ''), _negated=True),
                                                              models.Q(('name', ''), _negated=True)),
                                           name='sales_brand_named'),
                ],
            },
        ),
        migrations.CreateModel(
            name='LeadSource',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('key', models.SlugField(max_length=64)),
                ('name', models.CharField(max_length=160)),
                ('position', models.PositiveSmallIntegerField(default=0)),
                ('sender', models.CharField(choices=[('brand', "The brand's mailbox"), ('arrived', 'The mailbox it arrived in'),
                                                     ('per_lead', 'Decided per lead')], default='brand', max_length=8)),
                ('bcc', models.EmailField(blank=True, default='', max_length=254)),
                ('replies', models.CharField(choices=[('draft', 'A draft reply'), ('none', 'No reply, intake only'),
                                                      ('timeline', 'On the timeline only')], default='draft', max_length=8)),
                ('reply_standard', models.TextField(blank=True, default='')),
                ('autopilot', models.BooleanField(default=False)),
                ('enabled', models.BooleanField(default=True)),
                ('brand', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                            to='crm_sales.brand')),
                ('project', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='crm_access.project')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('project', 'key'), name='sales_lead_source_key'),
                    models.CheckConstraint(condition=models.Q(models.Q(('key', ''), _negated=True),
                                                              models.Q(('name', ''), _negated=True)),
                                           name='sales_lead_source_named'),
                    models.CheckConstraint(condition=models.Q(('sender__in', ('brand', 'arrived', 'per_lead'))),
                                           name='sales_lead_source_sender'),
                    models.CheckConstraint(condition=models.Q(('replies__in', ('draft', 'none', 'timeline'))),
                                           name='sales_lead_source_replies'),
                    models.CheckConstraint(condition=models.Q(models.Q(('sender', 'brand'), _negated=True),
                                                              ('brand__isnull', False),
                                                              models.Q(('replies', 'draft'), _negated=True),
                                                              _connector='OR'),
                                           name='sales_lead_source_brand_sender'),
                    models.CheckConstraint(condition=models.Q(('autopilot', False),
                                                              models.Q(('enabled', True), ('replies', 'draft')),
                                                              _connector='OR'),
                                           name='sales_lead_source_autopilot'),
                ],
            },
        ),
    ]

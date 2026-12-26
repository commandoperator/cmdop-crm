import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('crm_assistant', '0003_focus_and_proposals'),
    ]

    operations = [
        migrations.CreateModel(
            name='RunRead',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(max_length=11)),
                ('record_id', models.UUIDField(null=True)),
                ('contacts', models.JSONField(default=list)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('run', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reads', to='crm_assistant.run')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('run', 'kind', 'record_id'), name='assistant_run_read', nulls_distinct=False),
                    models.CheckConstraint(condition=models.Q(models.Q(('kind', 'obligations'), ('record_id__isnull', True)), models.Q(('kind__in', ('contact', 'deal')), ('record_id__isnull', False)), _connector='OR'), name='assistant_run_read_valid'),
                ],
            },
        ),
    ]

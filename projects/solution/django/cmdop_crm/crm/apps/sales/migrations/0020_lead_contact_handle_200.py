from django.db import migrations, models


class Migration(migrations.Migration):
    """The site's own form accepts a handle of 200 characters; a longer column rewrites no row in PostgreSQL."""

    dependencies = [
        ('crm_sales', '0019_erased_at'),
    ]

    operations = [
        migrations.AlterField(
            model_name='lead',
            name='contact_handle',
            field=models.CharField(blank=True, db_default='', default='', max_length=200),
        ),
    ]

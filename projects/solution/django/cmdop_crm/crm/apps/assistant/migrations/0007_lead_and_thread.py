from django.db import migrations, models
from django.db.models import Q

KINDS = ("contact", "deal", "lead", "thread")
VALID = Q(Q(kind__in=("reply_draft", "follow_up_date", "stage_move", "note")), Q(target_kind__in=KINDS), ~Q(title=""))


class Migration(migrations.Migration):

    dependencies = [
        ('crm_assistant', '0006_forget_old_threads'),
    ]

    operations = [
        migrations.RemoveConstraint(model_name='run', name='assistant_run_focus'),
        migrations.AddConstraint(model_name='run', constraint=models.CheckConstraint(
            condition=Q(Q(focus_kind="", focus_id__isnull=True), Q(focus_kind__in=KINDS, focus_id__isnull=False), _connector="OR"),
            name='assistant_run_focus')),
        migrations.RemoveConstraint(model_name='runread', name='assistant_run_read_valid'),
        migrations.AddConstraint(model_name='runread', constraint=models.CheckConstraint(
            condition=Q(Q(kind="obligations", record_id__isnull=True), Q(kind__in=KINDS, record_id__isnull=False), _connector="OR"),
            name='assistant_run_read_valid')),
        migrations.RemoveConstraint(model_name='proposal', name='assistant_proposal_valid'),
        migrations.AddConstraint(model_name='proposal', constraint=models.CheckConstraint(condition=VALID, name='assistant_proposal_valid')),
    ]

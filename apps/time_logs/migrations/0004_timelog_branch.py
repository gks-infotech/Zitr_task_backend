# Generated manually for nullable timelog.branch

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('time_logs', '0003_timelog_completion_percentage_at_log_timelog_stage'),
    ]

    operations = [
        migrations.AddField(
            model_name='timelog',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='time_logs',
                to='tenancy.branch',
            ),
        ),
    ]

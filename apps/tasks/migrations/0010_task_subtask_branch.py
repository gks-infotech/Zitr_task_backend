# Generated manually for nullable task/subtask.branch

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('tasks', '0009_remove_recurrencerule_day_of_month_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='tasks',
                to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='subtask',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='subtasks',
                to='tenancy.branch',
            ),
        ),
    ]

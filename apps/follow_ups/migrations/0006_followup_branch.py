# Generated manually for nullable followup.branch

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('follow_ups', '0005_followup_completion_percentage_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='followup',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='follow_ups',
                to='tenancy.branch',
            ),
        ),
    ]

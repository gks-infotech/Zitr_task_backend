# Generated manually for nullable comment.branch

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('comments', '0003_threaded_comments'),
    ]

    operations = [
        migrations.AddField(
            model_name='comment',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='comments',
                to='tenancy.branch',
            ),
        ),
    ]

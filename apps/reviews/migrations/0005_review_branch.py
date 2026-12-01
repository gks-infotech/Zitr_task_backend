# Generated manually for nullable review.branch

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('reviews', '0004_review_full_brd_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='review',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='reviews',
                to='tenancy.branch',
            ),
        ),
    ]

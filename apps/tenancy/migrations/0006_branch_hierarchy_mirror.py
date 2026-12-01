# Generated manually for multi-branch hierarchy mirror fields

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0005_company_enabled_modules'),
    ]

    operations = [
        migrations.AddField(
            model_name='branch',
            name='code',
            field=models.CharField(blank=True, default='', max_length=50),
        ),
        migrations.AddField(
            model_name='branch',
            name='external_id',
            field=models.UUIDField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name='branch',
            name='parent',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='children',
                to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='branch',
            name='unit_type',
            field=models.CharField(
                choices=[
                    ('head_office', 'Head Office'),
                    ('zonal_office', 'Zonal Office'),
                    ('branch', 'Branch'),
                    ('other', 'Other'),
                ],
                default='branch',
                max_length=20,
            ),
        ),
        migrations.AddConstraint(
            model_name='branch',
            constraint=models.UniqueConstraint(
                condition=models.Q(('external_id__isnull', False)),
                fields=('company', 'external_id'),
                name='uniq_branch_company_external_id',
            ),
        ),
    ]

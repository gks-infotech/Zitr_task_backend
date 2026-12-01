# Generated manually for hierarchy-scoped configuration models

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('product_types', '0017_checklistrepository_bulk_input_method_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='producttype',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='product_types', to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='workflowtemplate',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='workflows', to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='stagedefinition',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='stage_definitions', to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='statusreason',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='status_reasons', to='tenancy.branch',
            ),
        ),
        migrations.AddField(
            model_name='checklistrepository',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='checklists', to='tenancy.branch',
            ),
        ),
        migrations.AlterUniqueTogether(
            name='producttype',
            unique_together=set(),
        ),
        migrations.AddConstraint(
            model_name='producttype',
            constraint=models.UniqueConstraint(
                condition=models.Q(('branch__isnull', True)),
                fields=('company', 'name'),
                name='uniq_producttype_company_name_legacy',
            ),
        ),
        migrations.AddConstraint(
            model_name='producttype',
            constraint=models.UniqueConstraint(
                condition=models.Q(('branch__isnull', False)),
                fields=('company', 'branch', 'name'),
                name='uniq_producttype_company_branch_name',
            ),
        ),
    ]

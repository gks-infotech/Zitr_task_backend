# Branch lookup indexes for hierarchy-scoped queries

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('product_types', '0018_config_branch_scope'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='producttype',
            index=models.Index(fields=['company', 'branch'], name='pt_company_branch_idx'),
        ),
        migrations.AddIndex(
            model_name='workflowtemplate',
            index=models.Index(fields=['company', 'branch'], name='wf_company_branch_idx'),
        ),
        migrations.AddIndex(
            model_name='stagedefinition',
            index=models.Index(fields=['company', 'branch'], name='stage_company_branch_idx'),
        ),
        migrations.AddIndex(
            model_name='statusreason',
            index=models.Index(fields=['company', 'branch'], name='sr_company_branch_idx'),
        ),
        migrations.AddIndex(
            model_name='checklistrepository',
            index=models.Index(fields=['company', 'branch'], name='cl_company_branch_idx'),
        ),
    ]

from django.db import migrations, models


def enable_all_modules_for_existing(apps, schema_editor):
    Company = apps.get_model('tenancy', 'Company')
    all_modules = [
        'zitrflow.core.dashboard',
        'zitrflow.core.projects',
        'zitrflow.core.tasks',
        'zitrflow.core.time_logs',
        'zitrflow.core.product_types',
        'zitrflow.core.comments',
        'zitrflow.core.settings',
        'zitrflow.core.reports',
        'zitrflow.core.activity_log',
        'zitrflow.opt.workflows',
        'zitrflow.opt.stages',
        'zitrflow.opt.followups',
        'zitrflow.opt.reviews',
        'zitrflow.opt.checklists',
        'zitrflow.opt.documents',
    ]
    Company.objects.filter(enabled_modules=[]).update(enabled_modules=all_modules)
    Company.objects.filter(enabled_modules__isnull=True).update(enabled_modules=all_modules)


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0004_company_external_tenant_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='company',
            name='enabled_modules',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(enable_all_modules_for_existing, migrations.RunPython.noop),
    ]

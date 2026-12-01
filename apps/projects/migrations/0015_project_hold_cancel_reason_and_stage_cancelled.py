from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('product_types', '0022_product_follow_up_type_icon'),
        ('projects', '0014_project_crm_lead_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='cancellation_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='project',
            name='on_hold_reason',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='held_projects',
                to='product_types.statusreason',
            ),
        ),
        migrations.AddField(
            model_name='project',
            name='on_hold_reason_text',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='stageinstance',
            name='cancellation_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name='stageinstance',
            name='status',
            field=models.CharField(
                choices=[
                    ('not_started', 'Not Started'),
                    ('in_progress', 'In Progress'),
                    ('on_hold', 'On Hold'),
                    ('completed', 'Completed'),
                    ('skipped', 'Skipped'),
                    ('cancelled', 'Cancelled'),
                ],
                default='not_started',
                max_length=20,
            ),
        ),
    ]

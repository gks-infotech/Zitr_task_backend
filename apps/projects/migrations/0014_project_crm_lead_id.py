from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0013_backfill_planned_dates'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='crm_lead_id',
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True),
        ),
    ]

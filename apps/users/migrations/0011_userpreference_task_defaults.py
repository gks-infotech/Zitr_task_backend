from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0010_userpreference_project_defaults'),
    ]

    operations = [
        migrations.AddField(
            model_name='userpreference',
            name='task_defaults',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='userpreference',
            name='default_task_priority',
            field=models.CharField(blank=True, default=None, max_length=20, null=True),
        ),
    ]

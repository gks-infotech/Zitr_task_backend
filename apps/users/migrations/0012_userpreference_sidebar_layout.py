from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0011_userpreference_task_defaults'),
    ]

    operations = [
        migrations.AddField(
            model_name='userpreference',
            name='sidebar_layout',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]

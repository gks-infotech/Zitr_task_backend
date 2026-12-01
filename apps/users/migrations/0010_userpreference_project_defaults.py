from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0009_userpreference_locale_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='userpreference',
            name='project_defaults',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='userpreference',
            name='default_project_priority',
            field=models.CharField(blank=True, default=None, max_length=20, null=True),
        ),
    ]

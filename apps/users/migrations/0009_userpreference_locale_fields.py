# Generated manually for per-user locale preferences

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0008_userpreference_terminology'),
    ]

    operations = [
        migrations.AddField(
            model_name='userpreference',
            name='timezone',
            field=models.CharField(blank=True, default=None, max_length=50, null=True),
        ),
        migrations.AddField(
            model_name='userpreference',
            name='currency',
            field=models.CharField(blank=True, default=None, max_length=10, null=True),
        ),
        migrations.AddField(
            model_name='userpreference',
            name='date_format',
            field=models.CharField(blank=True, default=None, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name='userpreference',
            name='language',
            field=models.CharField(blank=True, default=None, max_length=10, null=True),
        ),
    ]

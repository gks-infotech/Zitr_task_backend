from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0003_client_company_profile_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='client',
            name='max_branches',
            field=models.PositiveIntegerField(default=5),
        ),
        migrations.AddField(
            model_name='client',
            name='max_clients',
            field=models.PositiveIntegerField(default=500),
        ),
        migrations.AddField(
            model_name='client',
            name='max_products',
            field=models.PositiveIntegerField(default=1000),
        ),
        migrations.AddField(
            model_name='client',
            name='max_storage_mb',
            field=models.PositiveIntegerField(default=1024),
        ),
    ]

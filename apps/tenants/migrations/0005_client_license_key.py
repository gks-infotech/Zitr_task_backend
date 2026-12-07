from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0004_client_resource_limits'),
    ]

    operations = [
        migrations.AddField(
            model_name='client',
            name='license_key',
            field=models.CharField(blank=True, default='', max_length=128),
        ),
        migrations.AlterField(
            model_name='client',
            name='license_plan',
            field=models.CharField(blank=True, default='Standard', max_length=64),
        ),
    ]

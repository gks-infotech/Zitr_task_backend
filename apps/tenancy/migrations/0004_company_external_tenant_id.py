# Generated manually for ERP integration
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0003_company_currency_company_date_format_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='company',
            name='external_tenant_id',
            field=models.CharField(blank=True, db_index=True, max_length=64, null=True, unique=True),
        ),
    ]

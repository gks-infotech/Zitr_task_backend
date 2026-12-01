from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0006_branch_hierarchy_mirror'),
        ('users', '0006_usertablepreference'),
    ]

    operations = [
        migrations.CreateModel(
            name='CompanyTableModule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('table_key', models.CharField(db_index=True, max_length=64)),
                ('label', models.CharField(max_length=120)),
                ('description', models.CharField(blank=True, default='', max_length=255)),
                ('columns', models.JSONField(blank=True, default=list)),
                ('is_system_override', models.BooleanField(default=False)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='table_modules', to='tenancy.company')),
            ],
            options={
                'ordering': ['label', 'table_key'],
                'unique_together': {('company', 'table_key')},
            },
        ),
    ]

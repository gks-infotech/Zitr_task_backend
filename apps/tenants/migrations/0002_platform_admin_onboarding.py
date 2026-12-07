import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenants', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='client',
            name='onboarding_completed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='client',
            name='subdomain',
            field=models.SlugField(blank=True, db_index=True, max_length=63, null=True, unique=True),
        ),
        migrations.CreateModel(
            name='PlatformAdmin',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('email', models.EmailField(db_index=True, max_length=254, unique=True)),
                ('name', models.CharField(blank=True, default='', max_length=255)),
                ('password', models.CharField(max_length=128)),
                ('is_active', models.BooleanField(default=True)),
                ('is_superadmin', models.BooleanField(default=True)),
                ('last_login', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'platform admin',
                'verbose_name_plural': 'platform admins',
                'ordering': ['email'],
            },
        ),
        migrations.CreateModel(
            name='OnboardingToken',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('token', models.CharField(db_index=True, editable=False, max_length=64, unique=True)),
                ('email', models.EmailField(db_index=True, max_length=254)),
                ('customer_name', models.CharField(blank=True, default='', max_length=255)),
                ('payment_reference', models.CharField(blank=True, db_index=True, default='', max_length=128)),
                ('plan_code', models.CharField(blank=True, default='', max_length=64)),
                ('enabled_modules', models.JSONField(blank=True, default=list)),
                ('status', models.CharField(
                    choices=[
                        ('pending', 'Pending'),
                        ('consumed', 'Consumed'),
                        ('expired', 'Expired'),
                        ('revoked', 'Revoked'),
                    ],
                    db_index=True,
                    default='pending',
                    max_length=16,
                )),
                ('expires_at', models.DateTimeField()),
                ('consumed_at', models.DateTimeField(blank=True, null=True)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('client', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='onboarding_tokens',
                    to='tenants.client',
                )),
                ('created_by', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='onboarding_tokens_created',
                    to='tenants.platformadmin',
                )),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
    ]

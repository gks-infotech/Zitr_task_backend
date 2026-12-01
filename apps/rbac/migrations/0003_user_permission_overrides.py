# Generated manually for individual user permission overrides

import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def _seed_user_permissions(apps, schema_editor):
    Permission = apps.get_model('rbac', 'Permission')
    RolePermissionDefault = apps.get_model('rbac', 'RolePermissionDefault')

    entries = [
        ('zitrflow.user_permissions.view', 'user_permissions', 'view',
         'User Permissions — View', 'View individual user permission configuration.'),
        ('zitrflow.user_permissions.update', 'user_permissions', 'update',
         'User Permissions — Update', 'Manage individual user permission overrides.'),
    ]
    for code, resource, action, label, description in entries:
        Permission.objects.update_or_create(
            code=code,
            defaults={
                'resource': resource,
                'action': action,
                'label': label,
                'description': description,
                'is_active': True,
            },
        )

    admin_codes = ['zitrflow.user_permissions.view', 'zitrflow.user_permissions.update']
    for code in admin_codes:
        perm = Permission.objects.filter(code=code).first()
        if perm:
            RolePermissionDefault.objects.get_or_create(role_slug='admin', permission=perm)


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0005_company_enabled_modules'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('rbac', '0002_central_role_mapping'),
    ]

    operations = [
        migrations.CreateModel(
            name='UserPermissionOverride',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('override_type', models.CharField(
                    choices=[('grant', 'Grant'), ('deny', 'Deny')],
                    db_index=True,
                    max_length=10,
                )),
                ('company', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='user_permission_overrides',
                    to='tenancy.company',
                )),
                ('permission', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='user_overrides',
                    to='rbac.permission',
                )),
                ('user', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='permission_overrides',
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'unique_together': {('company', 'user', 'permission')},
            },
        ),
        migrations.CreateModel(
            name='UserPermissionAudit',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('granted_added', models.JSONField(blank=True, default=list)),
                ('granted_removed', models.JSONField(blank=True, default=list)),
                ('denied_added', models.JSONField(blank=True, default=list)),
                ('denied_removed', models.JSONField(blank=True, default=list)),
                ('actor', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name='user_permission_audits_acted',
                    to=settings.AUTH_USER_MODEL,
                )),
                ('company', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='user_permission_audits',
                    to='tenancy.company',
                )),
                ('user', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='permission_override_audits',
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='userpermissionoverride',
            index=models.Index(fields=['company', 'user'], name='rbac_userpe_company_8f3a21_idx'),
        ),
        migrations.RunPython(
            code=_seed_user_permissions,
            reverse_code=migrations.RunPython.noop,
        ),
    ]

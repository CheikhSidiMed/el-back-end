"""Permission for «لوحة المتابعة التعليمية» (/education-dashboard).

    fEducationDashboard → visible by default to admin_g and admin.
    Other roles can be granted it from the roles screen.
"""
from django.db import migrations

CODE = 'fEducationDashboard'
LABEL = 'لوحة المتابعة التعليمية'
DEFAULT_ROLES = ['admin_g', 'admin']


def add_permission(apps, schema_editor):
    Permission = apps.get_model('school_app', 'Permission')
    Job = apps.get_model('school_app', 'Job')

    perm, _ = Permission.objects.get_or_create(code=CODE, defaults={'label': LABEL, 'parent': None})
    for job in Job.objects.filter(title__in=DEFAULT_ROLES):
        job.permissions.add(perm)


def remove_permission(apps, schema_editor):
    Permission = apps.get_model('school_app', 'Permission')
    Permission.objects.filter(code=CODE).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('school_app', '0115_dashboard_settings'),
    ]

    operations = [
        migrations.RunPython(add_permission, remove_permission),
    ]

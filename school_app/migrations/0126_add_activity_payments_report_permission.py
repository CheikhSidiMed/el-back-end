"""Permission for «تقرير الدورات والأنشطة» (/activity-payments-report), under «التقارير المالية».

    fActivityPaymentsReport -> granted by default to every role that already has
    «التقرير المالي الشهري» (fMonthlyFinancialReport). Other roles can be granted
    it from the roles screen.
"""
from django.db import migrations

CODE = 'fActivityPaymentsReport'
LABEL = 'تقرير الدورات والأنشطة'
PARENT = 'fFinance'
LIKE = 'fMonthlyFinancialReport'


def add_permission(apps, schema_editor):
    Permission = apps.get_model('school_app', 'Permission')
    Job = apps.get_model('school_app', 'Job')

    parent = Permission.objects.filter(code=PARENT).first()
    perm, _ = Permission.objects.get_or_create(code=CODE, defaults={'label': LABEL, 'parent': parent})
    roles = Job.objects.filter(permissions__code=LIKE).distinct()
    if not roles.exists():
        roles = Job.objects.filter(title='admin_g')
    for job in roles:
        job.permissions.add(perm)


def remove_permission(apps, schema_editor):
    Permission = apps.get_model('school_app', 'Permission')
    Permission.objects.filter(code=CODE).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('school_app', '0125_etudiant_phone_2'),
    ]

    operations = [
        migrations.RunPython(add_permission, remove_permission),
    ]

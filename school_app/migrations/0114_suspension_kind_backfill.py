# فترات الانقطاع: add the interruption type, and rebuild the missing periods of students that
# are «suspendu» without any open Suspension record (old / imported data).
from decimal import Decimal

from django.db import migrations, models

BACKFILL_NOTE = 'فترة انقطاع مستعادة من البيانات السابقة'


def backfill(apps, schema_editor):
    Etudiant = apps.get_model('school_app', 'Etudiant')
    Suspension = apps.get_model('school_app', 'Suspension')

    with_open_period = set(
        Suspension.objects.filter(status='active').values_list('student_id', flat=True)
    )
    students = (Etudiant.objects
                .filter(etat='suspendu', date_desectivation__isnull=False)
                .exclude(id__in=with_open_period))

    Suspension.objects.bulk_create([
        Suspension(
            student_id=s.id,
            kind='temporary',
            is_backfilled=True,
            reason=(s.suspension_reason or '').strip() or 'غير محدد',
            suspend_date=s.date_desectivation,
            monthly_fee=s.remaining or Decimal('0'),
            total_unpaid=Decimal('0'),
            unpaid_months_data=[],
            status='active',
            notes=BACKFILL_NOTE,
        )
        for s in students
    ], batch_size=500)


def undo_backfill(apps, schema_editor):
    Suspension = apps.get_model('school_app', 'Suspension')
    Suspension.objects.filter(is_backfilled=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('school_app', '0113_etudiantcertified_teacher_ijaza_import'),
    ]

    operations = [
        migrations.AddField(
            model_name='suspension',
            name='kind',
            field=models.CharField(
                choices=[('temporary', 'انقطاع مؤقت'), ('justified', 'توقف مبرر'),
                         ('withdrawal', 'انسحاب نهائي')],
                default='temporary', max_length=20, verbose_name='نوع الانقطاع'),
        ),
        migrations.AddField(
            model_name='suspension',
            name='is_backfilled',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(backfill, undo_backfill),
    ]

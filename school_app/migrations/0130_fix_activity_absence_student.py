from django.db import migrations


def forwards(apps, schema_editor):
    """The activity-absence page used to save the registration (Inscription) id in the
    `student` field. Point each such record to the registration's real student."""
    AbsenceActivity = apps.get_model('school_app', 'AbsenceActivity')
    Inscription = apps.get_model('school_app', 'Inscription')
    for ab in AbsenceActivity.objects.all().order_by('id'):
        if Inscription.objects.filter(activity_id=ab.activity_id, student_id=ab.student_id).exists() \
                and not Inscription.objects.filter(activity_id=ab.activity_id, pk=ab.student_id).exists():
            continue  # already a correct student
        insc = Inscription.objects.filter(activity_id=ab.activity_id, pk=ab.student_id).first()
        if not insc or insc.student_id == ab.student_id:
            continue
        dup = AbsenceActivity.objects.filter(activity_id=ab.activity_id, student_id=insc.student_id,
                                             seance_number=ab.seance_number).exclude(pk=ab.pk)
        if dup.exists():
            ab.delete()
        else:
            ab.student_id = insc.student_id
            ab.save(update_fields=['student'])


class Migration(migrations.Migration):
    dependencies = [('school_app', '0129_inscription_dismissed_at')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]

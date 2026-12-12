"""Pre-fill ReportParseCache / LevelDistanceCache so the first education-dashboard request after
the deploy is already fast. Derived data only: if anything fails here the migration still
succeeds — the dashboard then fills the caches itself on first use."""
from datetime import date

from django.db import migrations


def fill(apps, schema_editor):
    try:
        from school_app.models import Etudiant
        from school_app.pedagogy import Context
        today = date.today()
        Context(Etudiant.objects.all(), today, today)     # parses every report + resolves the levels
    except Exception as e:  # noqa: BLE001 — never block a deploy for a cache
        print(f'\n  (dashboard caches not pre-filled: {e})')


def empty(apps, schema_editor):
    apps.get_model('school_app', 'ReportParseCache').objects.all().delete()
    apps.get_model('school_app', 'LevelDistanceCache').objects.all().delete()


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('school_app', '0117_dashboard_parse_caches'),
    ]

    operations = [
        migrations.RunPython(fill, empty),
    ]

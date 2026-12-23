"""
Education dashboard API (لوحة المتابعة التعليمية). Calculations live in pedagogy.py.

All endpoints take the same filters:
  start, end            YYYY-MM-DD (default: current month → today)
  branche, classe       ids
  teacher               Employee id (students of the teacher's class)

  GET  /api/dashboard/overview/        KPIs, status distribution, monthly series, comparison by
                                       branch / class / teacher, data-quality counters
  GET  /api/dashboard/students/        paginated student list with metrics (&status= &q= &alert=
                                       &ordering= &page= &page_size=)
  GET  /api/dashboard/student/<id>/    individual education record (timeline, attendance,
                                       interruptions, evaluations, finish estimate)
  GET  /api/dashboard/alerts/          students needing an intervention (one row per student,
                                       all alert types listed → no duplicates)
  GET/PUT /api/dashboard/settings/     thresholds (PUT: admin_g only)
  GET  /api/dashboard/export/          XLSX report of the current filters

Visibility (checked here, not only in the UI) — same branches as GET /api/branches/ (#/m_week):
  admin_g → everything · teacher → their class · other roles → their assigned branches,
  else their class, else nothing.
"""
import re
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, datetime
from io import BytesIO

from django.http import HttpResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import (AcademicYear, Branche, Classe, DashboardSettings, Employee, Etudiant, EvaluationMonthResult,
                     EvaluationResult)
from .pedagogy import (LEVEL_SLACK, MONTHS_AR, QURAN_THMN, STATUS_LABELS, Context, _norm, finish_estimate,
                       month_iter, parse_daily_amount, student_month, student_summary)

FULL_ACCESS = {'admin_g'}  # like BrancheViewSet: only admin_g sees every branch
MONTH_NAMES = ['يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر',
               'أكتوبر', 'نوفمبر', 'ديسمبر']
ALERT_LABELS = {
    'repeated_absence': 'غياب متكرر', 'long_absence': 'غياب مطوّل',
    'open_interruption': 'انقطاع غير مسوّى', 'no_recent_report': 'لا حصيلة حديثة',
    'low_progress': 'تقدم غير كافٍ', 'far_behind': 'تأخر كبير عن البرنامج',
}


# ── scope & filters ──────────────────────────────────────────────────────────

def scoped_students(user):
    qs = Etudiant.objects.all()
    role = getattr(getattr(user, 'role', None), 'title', None)
    if role in FULL_ACCESS or user.is_superuser:
        return qs
    if role == 'teacher':
        return qs.filter(classe_id=user.classe_id) if user.classe_id else qs.none()
    if user.branches.exists():
        return qs.filter(branche__in=user.branches.all())
    return qs.filter(classe_id=user.classe_id) if user.classe_id else qs.none()


def active_students(user):
    """Dashboard population: active students only (inscrit + is_inscrire); suspended,
    waiting or unregistered students are not shown."""
    return scoped_students(user).filter(etat='inscrit', is_inscrire=1)


class FilterError(Exception):
    pass


def parse_filters(request):
    g = request.GET
    today = date.today()
    try:
        start = date.fromisoformat(g.get('start') or today.replace(day=1).isoformat())
        end = date.fromisoformat(g.get('end') or today.isoformat())
    except ValueError:
        raise FilterError('تاريخ غير صالح (YYYY-MM-DD)')
    if start > end:
        start, end = end, start
    if (end - start).days > 366 * 5:
        raise FilterError('الفترة طويلة جداً (5 سنوات كحد أقصى)')

    qs = active_students(request.user).select_related('branche', 'classe')
    applied = {}
    for key, field in (('branche', 'branche_id'), ('classe', 'classe_id')):
        if g.get(key):
            if not str(g[key]).isdigit():
                raise FilterError(f'{key} غير صالح')
            qs = qs.filter(**{field: int(g[key])})
            applied[key] = int(g[key])
    if g.get('teacher'):
        if not str(g['teacher']).isdigit():
            raise FilterError('teacher غير صالح')
        emp = Employee.objects.filter(id=int(g['teacher'])).first()
        qs = qs.filter(classe_id=emp.classe_id) if emp and emp.classe_id else qs.none()
        applied['teacher'] = int(g['teacher'])
    qs = qs.only('id', 'student_name', 'date_count', 'date_inscription', 'etat', 'branche_id',
                 'classe_id', 'branche__nom', 'classe__nom')
    return start, end, qs, applied


def _error(e):
    return Response({'error': str(e)}, status=400)


def _summaries(ctx):
    months = month_iter(ctx.start, ctx.end)
    out = []
    for s in ctx.students:
        sm = student_summary(ctx, s, months)
        if sm['registered_by_end']:
            out.append((s, sm))
    return out, months


def _student_row(ctx, s, sm):
    teachers = ctx.teachers_of(s)
    return {
        'id': s.id, 'name': (s.student_name or '').strip(),
        'branche': s.branche.nom if s.branche else None, 'classe': s.classe.nom if s.classe else None,
        'teacher': '، '.join(t['name'] for t in teachers) or None,
        'registration_date': ctx.registered(s),
        'status': sm['status'], 'status_label': STATUS_LABELS[sm['status']],
        'progress': sm['progress'], 'best_total': sm['best_total'],
        'memorised': sm['memorised'], 'expected': sm['expected'], 'adherence': sm['adherence'],
        'attendance_rate': sm['attendance_rate'], 'absences': sm['absences'],
        'justified': sm['justified'], 'sessions': sm['sessions'],
        'last_report': '%d-%02d' % sm['last_report'] if sm['last_report'] else None,
    }


# ── aggregation ──────────────────────────────────────────────────────────────

def _blank():
    return {'students': 0, 'active': 0, 'interrupted': 0, 'withdrawn': 0, 'new_students': 0,
            'completed': 0, 'late': 0, 'sessions': 0, 'absences': 0, 'justified': 0,
            'memorised': 0.0, 'real': 0.0, 'expected': 0.0, '_progress_sum': 0.0, '_progress_n': 0}


def _add(bucket, sm):
    bucket['students'] += 1
    bucket['interrupted'] += sm['interrupted']
    bucket['withdrawn'] += sm['withdrawn']
    bucket['active'] += not (sm['interrupted'] or sm['withdrawn'])
    bucket['new_students'] += sm['is_new']
    bucket['completed'] += sm['completed']
    bucket['late'] += sm['status'] in ('late', 'difficulty')
    for k in ('sessions', 'absences', 'justified', 'memorised', 'real', 'expected'):
        bucket[k] += sm[k]
    if sm['progress'] is not None and not (sm['interrupted'] or sm['withdrawn']):
        bucket['_progress_sum'] += sm['progress']
        bucket['_progress_n'] += 1


def _finish(bucket):
    b = dict(bucket)
    n = b.pop('_progress_n')
    ps = b.pop('_progress_sum')
    b['avg_progress'] = round(ps / n, 1) if n else None
    b['attendance_rate'] = round(100 * (b['sessions'] - b['absences']) / b['sessions'], 1) if b['sessions'] else None
    b['absence_rate'] = round(100 - b['attendance_rate'], 1) if b['attendance_rate'] is not None else None
    b['adherence'] = round(100 * b['real'] / b['expected'], 1) if b['expected'] else None
    b['interruption_rate'] = round(100 * b['interrupted'] / b['students'], 1) if b['students'] else 0
    for k in ('memorised', 'real', 'expected'):
        b[k] = round(b[k], 1)
    b['memorised_ahzab'] = round(b['memorised'] / 8, 1)
    return b


# ── endpoints ────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_overview(request):
    try:
        start, end, qs, applied = parse_filters(request)
    except FilterError as e:
        return _error(e)
    ctx = Context(qs, start, end)
    rows, months = _summaries(ctx)

    totals = _blank()
    statuses = Counter()
    groups = {'branch': defaultdict(_blank), 'class': defaultdict(_blank), 'teacher': defaultdict(_blank)}
    names = {'branch': {}, 'class': {}, 'teacher': {}}
    series = {(y, m): {'year': y, 'month': m, 'label': MONTH_NAMES[m - 1], 'new_students': 0,
                       'active': 0, 'interrupted': 0, 'sessions': 0, 'absences': 0, 'memorised': 0.0,
                       'reports': 0, 'new_interruptions': 0, 'returns': 0}
              for (y, m, _, _) in months}

    for s, sm in rows:
        _add(totals, sm)
        statuses[sm['status']] += 1
        bk = s.branche_id or 0
        names['branch'][bk] = s.branche.nom if s.branche else 'بدون فرع'
        _add(groups['branch'][bk], sm)
        ck = s.classe_id or 0
        names['class'][ck] = s.classe.nom if s.classe else 'بدون قسم'
        _add(groups['class'][ck], sm)
        for t in ctx.teachers_of(s):
            names['teacher'][t['id']] = t['name']
            _add(groups['teacher'][t['id']], sm)

        reg = ctx.registered(s)
        for r, (y, m, first, last) in zip(sm['rows'], months):
            row = series[(y, m)]
            if not r['registered']:
                continue
            row['new_students'] += bool(reg and first <= reg <= last)
            row['interrupted'] += r['interrupted_at_end']
            row['active'] += not (r['interrupted_at_end'] or r['withdrawn_at_end'])
            row['sessions'] += r['sessions']
            row['absences'] += r['absences']
            if r['gain'] is not None:
                row['memorised'] += r['gain']
                row['reports'] += 1
        for p in ctx.periods.get(s.id, []):
            k = (p['start'].year, p['start'].month)
            if k in series and start <= p['start'] <= end:
                series[k]['new_interruptions'] += 1
            if p['end']:
                k = (p['end'].year, p['end'].month)
                if k in series and start <= p['end'] <= end:
                    series[k]['returns'] += 1

    for row in series.values():
        row['attendance_rate'] = round(100 * (row['sessions'] - row['absences']) / row['sessions'], 1) \
            if row['sessions'] else None
        row['memorised'] = round(row['memorised'], 1)
        row['future'] = date(row['year'], row['month'], 1) > date.today()

    def group_rows(kind):
        out = [dict(_finish(v), id=k or None, name=names[kind].get(k, '')) for k, v in groups[kind].items()]
        return sorted(out, key=lambda r: -r['students'])

    # counts follow the applied filters (same students as the comparison tables)
    return Response({
        'filters': {'start': start, 'end': end, **applied},
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'totals': {**_finish(totals),
                   'branches': len(set(names['branch']) - {0}), 'classes': len(set(names['class']) - {0}),
                   'teachers': len(names['teacher'])},
        'statuses': [{'status': k, 'label': STATUS_LABELS[k], 'count': statuses.get(k, 0)}
                     for k in STATUS_LABELS],
        'monthly': list(series.values()),
        'by_branch': group_rows('branch'), 'by_class': group_rows('class'),
        'by_teacher': group_rows('teacher'),
        'data_quality': dict(ctx.quality),
        'rules': {
            'programme': f'القرآن كاملاً = {QURAN_THMN} ثمناً (60 حزباً)',
            'progress': 'أفضل مجموع تراكمي (الأحزاب×8 + الأثمان) ÷ 480',
            'memorised': 'المسافة في المصحف من «المستوى السابق» إلى «المستوى الحالي» (كما في الحصيلة الشهرية)؛ '
                         'وإن تعذر تحديد المستويين: الزيادة على أفضل مجموع سابق (الأحزاب×8 + الأثمان)',
            'tehji': 'طلاب برنامج التهجي («تهجي: …») لهم حالة مستقلة ولا يدخلون في الالتزام بخطة الحفظ',
            'expected': 'مقدار الحفظ اليومي × أيام الدراسة (دون أيام الانقطاع)',
            'attendance': '(الحصص المقررة − الغياب) ÷ الحصص المقررة، دون أيام الانقطاع والغياب الثابت',
        },
    })


def _alerts_for(ctx, s, sm):
    """Alert types of one student (computed, never stored → never duplicated)."""
    st, today, out = ctx.settings, ctx.today, []
    if sm['interrupted'] or sm['withdrawn']:
        p = ctx.interrupted_on(s.id, today)
        if p and p['kind'] == 'temporary' and (today - p['start']).days >= st.alert_open_interruption_days:
            out.append('open_interruption')
        return out
    recent = [a for a in ctx.absences.get(s.id, []) if (today - a[0]).days <= 30]
    if len(recent) >= st.alert_absences_30d:
        out.append('repeated_absence')
    # consecutive study days absent from every session, counted back from the last study day
    per_day = Counter(a[0] for a in ctx.absences.get(s.id, []))
    streak = 0
    for d in [d for d in ctx.cal.days if d <= today][-60:][::-1]:
        if per_day.get(d, 0) >= st.sessions_per_day:
            streak += 1
        else:
            break
    if streak >= st.alert_long_absence_days:
        out.append('long_absence')
    last = sm['last_report']
    if last:
        months_since = (today.year - last[0]) * 12 + today.month - last[1]
        if months_since > st.alert_no_report_months:   # last month's report may not be entered yet
            out.append('no_recent_report')
    elif ctx.registered(s) and (today - ctx.registered(s)).days > 31 * (st.alert_no_report_months + 1):
        out.append('no_recent_report')
    if sm['status'] == 'difficulty':
        out.append('far_behind')
    elif sm['status'] == 'late':
        out.append('low_progress')
    return out


def _filtered_rows(request, ctx, rows):
    g = request.GET
    want_status = g.get('status')
    q = (g.get('q') or '').strip()
    want_alert = g.get('alert')
    out = []
    for s, sm in rows:
        if want_status == 'behind':                       # «متأخرون ومتعثرون» tile
            if sm['status'] not in ('late', 'difficulty'):
                continue
        elif want_status and sm['status'] != want_status:
            continue
        if q and q not in (s.student_name or ''):
            continue
        alerts = _alerts_for(ctx, s, sm) if want_alert or g.get('with_alerts') else None
        if want_alert and (want_alert not in alerts if want_alert != 'any' else not alerts):
            continue
        row = _student_row(ctx, s, sm)
        if alerts is not None:
            row['alerts'] = [{'type': a, 'label': ALERT_LABELS[a]} for a in alerts]
        out.append(row)
    order = g.get('ordering') or 'name'
    reverse = order.startswith('-')
    key = order.lstrip('-')
    if key not in ('name', 'progress', 'adherence', 'attendance_rate', 'absences', 'memorised'):
        key = 'name'
    out.sort(key=lambda r: (r[key] is None, r[key] if r[key] is not None else 0), reverse=reverse)
    if reverse:   # keep empty values last when sorting descending
        out.sort(key=lambda r: r[key] is None)
    return out


def _paginate(request, items):
    try:
        page = max(1, int(request.GET.get('page', 1)))
        size = min(200, max(1, int(request.GET.get('page_size', 25))))
    except ValueError:
        page, size = 1, 25
    return {'count': len(items), 'page': page, 'page_size': size,
            'results': items[(page - 1) * size: page * size]}


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_students(request):
    try:
        start, end, qs, _ = parse_filters(request)
    except FilterError as e:
        return _error(e)
    ctx = Context(qs, start, end)
    rows, _ = _summaries(ctx)
    return Response(_paginate(request, _filtered_rows(request, ctx, rows)))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_alerts(request):
    try:
        start, end, qs, _ = parse_filters(request)
    except FilterError as e:
        return _error(e)
    ctx = Context(qs, start, end)
    rows, _ = _summaries(ctx)
    counts = Counter()
    items = []
    for s, sm in rows:
        alerts = _alerts_for(ctx, s, sm)
        if not alerts:
            continue
        counts.update(alerts)
        if request.GET.get('alert') and request.GET['alert'] not in alerts:
            continue
        row = _student_row(ctx, s, sm)
        row['alerts'] = [{'type': a, 'label': ALERT_LABELS[a]} for a in alerts]
        items.append(row)
    items.sort(key=lambda r: (-len(r['alerts']), r['name']))
    return Response({'counts': [{'type': k, 'label': v, 'count': counts.get(k, 0)}
                                for k, v in ALERT_LABELS.items()],
                     **_paginate(request, items)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_student(request, student_id):
    s = active_students(request.user).select_related('branche', 'classe').filter(id=student_id).first()
    if not s:
        return Response({'error': 'الطالب غير موجود أو خارج صلاحياتك'}, status=404)
    try:
        start = date.fromisoformat(request.GET['start']) if request.GET.get('start') else None
        end = date.fromisoformat(request.GET['end']) if request.GET.get('end') else date.today()
    except ValueError:
        return _error('تاريخ غير صالح')
    ctx = Context([s], start or end, end)
    reg = ctx.registered(s) or date.today()
    default_start = start is None
    if default_start:
        # default: the whole journey, from أكتوبر (first month of the academic year) of the
        # registration year — months before the registration date are shown empty
        ctx.start = start = date(reg.year if reg.month >= 10 else reg.year - 1, 10, 1)
    sm = student_summary(ctx, s)
    today = date.today()
    periods = ctx.periods.get(s.id, [])
    reports = ctx.reports.get(s.id, {})
    first_total = next((reports[k]['total'] for k in sorted(reports) if reports[k]['total'] is not None), None)
    last_key = max(reports) if reports else None

    evals = [{'period': r.period.name if r.period else f'{r.month or ""} {r.year or ""}'.strip(),
              'evaluation': r.evaluation, 'result': r.result, 'final': r.evaluation_final,
              'progress': r.progress, 'date': r.created_at.date()}
             for r in EvaluationResult.objects.filter(student=s).select_related('period').order_by('-created_at')[:24]]
    month_evals = [{'period': r.period.name, 'ahzab': r.ahzab, 'performance': r.adaa,
                    'grade': r.taqdir, 'notes': r.notes, 'date': r.created_at.date()}
                   for r in EvaluationMonthResult.objects.filter(student=s).select_related('period').order_by('-created_at')[:24]]

    timeline = [{
        'month': '%d-%02d' % (r['year'], r['month']), 'label': f"{MONTH_NAMES[r['month'] - 1]} {r['year']}",
        'total': r['total'], 'gain': r['gain'], 'expected': None if r['expected'] is None else round(r['expected'], 2),
        'adherence': round(100 * r['gain'] / r['expected'], 1) if r['expected'] else None,
        'daily_text': r['daily_text'], 'level': r['level'], 'remarks': r['remarks'],
        'gain_source': r['gain_source'], 'tehji': r['tehji'],
        'sessions': r['sessions'], 'absences': r['absences'], 'justified': r['justified'],
        'interrupted_days': r['interrupted_days'], 'has_report': r['has_report'],
    } for r in sm['rows'] if r['registered'] or default_start]

    est = finish_estimate(ctx, s)
    return Response({
        'student': {
            'id': s.id, 'name': (s.student_name or '').strip(), 'nni': s.nni,
            'branche': s.branche.nom if s.branche else None, 'classe': s.classe.nom if s.classe else None,
            'teacher': '، '.join(t['name'] for t in ctx.teachers_of(s)) or None,
            'registration_date': reg, 'date_count': s.date_count,
            'seniority_days': (today - reg).days, 'etat': s.etat,
            'status': sm['status'], 'status_label': STATUS_LABELS[sm['status']],
        },
        'programme': {
            'name': 'القرآن الكريم كاملاً', 'total_thmn': QURAN_THMN,
            'start_total': first_total, 'current_total': sm['best_total'],
            'current_position': reports[last_key]['level'] if last_key else None,
            'progress': sm['progress'],
            'remaining_thmn': None if sm['best_total'] is None else max(0, QURAN_THMN - sm['best_total']),
        },
        'period': {'start': start, 'end': end, 'memorised': sm['memorised'], 'expected': sm['expected'],
                   'adherence': sm['adherence'], 'sessions': sm['sessions'], 'absences': sm['absences'],
                   'justified': sm['justified'], 'attendance_rate': sm['attendance_rate']},
        'finish_estimate': est,
        'alerts': [{'type': a, 'label': ALERT_LABELS[a]} for a in _alerts_for(ctx, s, sm)],
        'timeline': timeline,
        'interruptions': [{'start': p['start'], 'end': p['end'], 'kind': p['kind'], 'reason': p['reason'],
                           'duration_days': ((p['end'] or today) - p['start']).days,
                           'is_backfilled': p['is_backfilled']} for p in periods],
        'evaluations': evals, 'month_evaluations': month_evals,
    })


SETTING_FIELDS = ['ahead_ratio', 'on_plan_ratio', 'late_ratio', 'study_weekdays', 'sessions_per_day',
                  'alert_absences_30d', 'alert_long_absence_days', 'alert_open_interruption_days',
                  'alert_no_report_months']


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def dashboard_settings(request):
    obj = DashboardSettings.get()
    if request.method == 'PUT':
        role = getattr(getattr(request.user, 'role', None), 'title', None)
        if role != 'admin_g' and not request.user.is_superuser:
            return Response({'error': 'تعديل الإعدادات للمدير العام فقط'}, status=403)
        for f in SETTING_FIELDS:
            if f in request.data:
                setattr(obj, f, request.data[f])
        if not (obj.ahead_ratio > obj.on_plan_ratio > obj.late_ratio > 0):
            return _error('يجب أن تكون العتبات: متقدم > ملتزم > متأخر > 0')
        obj.save()
    return Response({f: getattr(obj, f) for f in SETTING_FIELDS})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_export(request):
    """XLSX: sheet 1 summary + applied filters, sheet 2 comparison, sheet 3 students."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    try:
        start, end, qs, applied = parse_filters(request)
    except FilterError as e:
        return _error(e)
    ctx = Context(qs, start, end)
    rows, _ = _summaries(ctx)
    totals = _blank()
    by_branch = defaultdict(_blank)
    bnames = {}
    for s, sm in rows:
        _add(totals, sm)
        bnames[s.branche_id or 0] = s.branche.nom if s.branche else 'بدون فرع'
        _add(by_branch[s.branche_id or 0], sm)
    t = _finish(totals)

    wb = Workbook()
    head = Font(bold=True, color='FFFFFF')
    fill = PatternFill('solid', fgColor='017B6A')

    def sheet(ws, title, header, data):
        ws.title = title
        ws.sheet_view.rightToLeft = True
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill, c.alignment = head, fill, Alignment(horizontal='center')
        for r in data:
            ws.append(r)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = max(12, min(40, max(len(str(c.value or '')) for c in col) + 2))

    ws = wb.active
    filt = [('من', str(start)), ('إلى', str(end))]
    if applied.get('branche'):
        filt.append(('الفرع', Branche.objects.filter(id=applied['branche']).values_list('nom', flat=True).first()))
    if applied.get('classe'):
        filt.append(('القسم', Classe.objects.filter(id=applied['classe']).values_list('nom', flat=True).first()))
    if applied.get('teacher'):
        filt.append(('الأستاذ', Employee.objects.filter(id=applied['teacher']).values_list('full_name', flat=True).first()))
    sheet(ws, 'الملخص', ['المؤشر', 'القيمة'], [
        ('تاريخ الإنشاء', datetime.now().strftime('%Y-%m-%d %H:%M')), *filt,
        ('إجمالي الطلاب', t['students']), ('النشطون', t['active']), ('المنقطعون', t['interrupted']),
        ('المنسحبون', t['withdrawn']), ('الطلاب الجدد', t['new_students']), ('أتموا الحفظ', t['completed']),
        ('المتأخرون والمتعثرون', t['late']), ('نسبة الحضور %', t['attendance_rate']),
        ('نسبة الغياب %', t['absence_rate']), ('الحفظ المنجز (ثمن)', t['memorised']),
        ('الحفظ المنجز (حزب)', t['memorised_ahzab']), ('متوسط التقدم في البرنامج %', t['avg_progress']),
        ('الالتزام بالبرنامج %', t['adherence']),
    ])
    sheet(wb.create_sheet(), 'حسب الفرع',
          ['الفرع', 'الطلاب', 'النشطون', 'المنقطعون', 'الجدد', 'الحضور %', 'الحفظ (ثمن)', 'متوسط التقدم %', 'الالتزام %', 'المتأخرون'],
          [(bnames[k], v['students'], v['active'], v['interrupted'], v['new_students'], v['attendance_rate'],
            v['memorised'], v['avg_progress'], v['adherence'], v['late'])
           for k, v in ((k, _finish(b)) for k, b in by_branch.items())])
    sheet(wb.create_sheet(), 'الطلاب',
          ['الطالب', 'الفرع', 'القسم', 'الأستاذ', 'تاريخ التسجيل', 'الحالة', 'التقدم %', 'الحفظ في الفترة (ثمن)',
           'المتوقع (ثمن)', 'الالتزام %', 'الحضور %', 'الغياب', 'منه مبرر', 'آخر حصيلة'],
          [(r['name'], r['branche'], r['classe'], r['teacher'], str(r['registration_date'] or ''), r['status_label'],
            r['progress'], r['memorised'], r['expected'], r['adherence'], r['attendance_rate'], r['absences'],
            r['justified'], r['last_report'])
           for r in sorted((_student_row(ctx, s, sm) for s, sm in rows), key=lambda r: r['name'])])

    buf = BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="dashboard_{start}_{end}.xlsx"'
    return resp


# ── «التقدم %» in الحصيلة الشهرية (h_month) ─────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def month_progress(request):
    """Per student of a class, for one monthly report (month = Arabic name, year = «2025-2026»):

        prev_best   best cumulative total (أثمان) of the earlier reports → baseline
        open_days   study days of the month (until today) minus interruption days
        daily       «مقدار الحفظ» of the saved report in أثمان/day (backend parser), daily_text

    The page computes live: gain = total typed − prev_best;  expected = daily × open_days;
    التقدم % = gain ÷ expected — the same rule as the education dashboard (student_month).
    """

    g = request.GET
    m = MONTHS_AR.get(_norm(g.get('month') or ''))
    label = (g.get('year') or '').strip()
    if not m or not g.get('classe'):
        return Response({'error': 'classe, month, year مطلوبة'}, status=400)
    ay = AcademicYear.objects.filter(year=label).first()
    if ay:
        start_year = ay.start_date.year if m >= ay.start_date.month else ay.start_date.year + 1
    else:
        ys = sorted(int(x) for x in re.findall(r'\d{4}', label))
        if not ys:
            return Response({'error': 'سنة غير صالحة'}, status=400)
        start_year = ys[0] if m >= 10 else ys[0] + 1
    first = date(start_year, m, 1)
    last = date(start_year, m, monthrange(start_year, m)[1])

    qs = scoped_students(request.user).filter(classe_id=g['classe'])
    if g.get('student'):
        qs = qs.filter(id=g['student'])
    ctx = Context(qs, first, last)
    out = []
    for s in ctx.students:
        sm = student_month(ctx, s, first, last)
        prev = None
        for key, it in ctx.reports.get(s.id, {}).items():
            if key < (first.year, first.month) and it['total'] is not None:
                prev = it['total'] if prev is None else max(prev, it['total'])
        out.append({
            'student': s.id, 'prev_best': prev,
            'open_days': sm['open_days'], 'study_days': sm['study_days'],
            'month_days': ctx._month_days((first.year, first.month)),
            'interrupted_days': sm['interrupted_days'],
            # sm['daily'] falls back to the previous month's amount when this one is empty
            'daily': sm['daily'], 'daily_approx': sm['daily_approx'],
            'daily_text': sm['daily_text'],
        })
    st = ctx.settings
    return Response({'month': f'{first:%Y-%m}', 'until': min(last, date.today()).isoformat(),
                     'thresholds': {'ahead': st.ahead_ratio, 'on_plan': st.on_plan_ratio, 'late': st.late_ratio},
                     'level_slack': LEVEL_SLACK,
                     'students': out})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def quran_locate_levels(request):
    """Locate «المستوى السابق» / «المستوى الحالي» pairs in the Mushaf (quran_index.locate_level).

    body: {"items": [{"key": 12, "prev": "إذا زلزلت", "cur": "عم يتساءلون", "hint": 470}, …]}
          hint = expected position of `prev` in أثمان (e.g. 480 − memorised total); `cur` is
          searched near `prev`.
    → {"items": {"12": {"prev": {...}|null, "cur": {...}|null, "distance": 13.6|null}}}
       distance (أثمان) only when both levels are in the same space.
    """
    from .pedagogy import level_distance
    from .quran_index import locate_level
    items = (request.data or {}).get('items') or []
    if not isinstance(items, list) or len(items) > 500:
        return Response({'error': 'items: قائمة (500 كحد أقصى)'}, status=400)
    out = {}
    for it in items:
        try:
            hint = float(it.get('hint')) if it.get('hint') is not None else None
        except (TypeError, ValueError):
            hint = None
        # same hizb-rounded hint and function as the dashboard engine (pedagogy.level_distance)
        hint = None if hint is None else int(round(hint / 8)) * 8
        p_text, c_text = str(it.get('prev') or ''), str(it.get('cur') or '')
        prev = locate_level(p_text, hint)
        cur_hint = prev['pos'] if prev and prev['space'] == 'mushaf' else hint
        cur = locate_level(c_text, cur_hint)
        dist = level_distance(p_text.strip(), c_text.strip(), hint)
        out[str(it.get('key'))] = {'prev': prev, 'cur': cur, 'distance': dist}
    return Response({'items': out})

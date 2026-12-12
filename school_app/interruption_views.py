"""
فترات الانقطاع — interruption periods for the education dashboard.

A period is one Suspension record: suspend_date → reactivation_date (None while the student has not
come back yet; its duration then runs until today). Overlapping records of the same student are
merged so nothing is counted twice.

Endpoints
  GET /api/interruptions/stats/?start=YYYY-MM-DD&end=YYYY-MM-DD[&branche=id][&classe=id]
  GET /api/interruptions/student/<id>/

`interrupted_days(student_id, start, end)` is the helper other statistics (e.g. attendance rate)
use to exclude the interrupted days from the expected sessions.
"""
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import Etudiant, Suspension

KIND_LABELS = dict(Suspension.KIND_CHOICES)


# ── core helpers ──────────────────────────────────────────────────────────────

def _load_periods(student_ids=None):
    """{student_id: [period dict, …]} with overlapping periods merged, sorted by start."""
    qs = Suspension.objects.exclude(status='cancelled')
    if student_ids is not None:
        qs = qs.filter(student_id__in=student_ids)
    rows = qs.order_by('student_id', 'suspend_date', 'id').values(
        'id', 'student_id', 'suspend_date', 'reactivation_date', 'kind', 'reason', 'status',
        'is_backfilled')

    by_student = defaultdict(list)
    for r in rows:
        start = r['suspend_date']
        # an "active" record is still open even if a date was stored by mistake
        end = None if r['status'] == 'active' else r['reactivation_date']
        if end is not None and end < start:
            end = start
        periods = by_student[r['student_id']]
        last = periods[-1] if periods else None
        if last and (last['end'] is None or start <= last['end']):
            # overlaps the previous one → extend it (None = still open wins)
            if last['end'] is not None and (end is None or end > last['end']):
                last['end'] = end
            last['kind'] = r['kind']          # most recent decision wins
            last['ids'].append(r['id'])
            continue
        periods.append({
            'ids': [r['id']], 'start': start, 'end': end, 'kind': r['kind'],
            'reason': (r['reason'] or '').strip(), 'is_backfilled': r['is_backfilled'],
        })
    return by_student


def _overlap_days(p_start, p_end, start, end, today):
    """Days of period [p_start, p_end) inside [start, end] (inclusive); open periods run to today."""
    stop = p_end - timedelta(days=1) if p_end else today   # back on p_end → not interrupted that day
    a, b = max(p_start, start), min(stop, end)
    return (b - a).days + 1 if b >= a else 0


def _reason_key(reason):
    """«البادية» / «الباديه» / «البادية » → same key."""
    r = re.sub(r'[أإآ]', 'ا', reason).replace('ة', 'ه').replace('ى', 'ي')
    return re.sub(r'\s+', ' ', r).strip()


def _is_interrupted_on(periods, day):
    return any(p['start'] <= day and (p['end'] is None or p['end'] > day) for p in periods)


def _duration(p, today):
    return ((p['end'] or today) - p['start']).days


def interrupted_days(student_id, start, end, periods=None):
    """Number of interrupted days of one student between start and end (inclusive)."""
    today = date.today()
    if periods is None:
        periods = _load_periods([student_id]).get(student_id, [])
    return sum(_overlap_days(p['start'], p['end'], start, end, today) for p in periods)


def _parse_range(request):
    today = date.today()
    try:
        start = date.fromisoformat(request.GET.get('start') or today.replace(day=1).isoformat())
        end = date.fromisoformat(request.GET.get('end') or today.isoformat())
    except ValueError:
        return None, None
    return (start, end) if start <= end else (end, start)


def _month_ends(start, end):
    """[(year, month, first_day, last_day)] covering start..end."""
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        first = date(y, m, 1)
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        out.append((y, m, max(first, start), min(nxt - timedelta(days=1), end)))
        y, m = nxt.year, nxt.month
    return out


def _scoped_students(request):
    """Same visibility rule as the students list: admin_m only sees their branches."""
    qs = Etudiant.objects.all()
    user = request.user
    if getattr(user, 'role', None) and user.role.title == 'admin_m':
        qs = qs.filter(branche__in=user.branches.all())
    return qs


# ── endpoints ─────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def interruption_student_search(request):
    q = (request.GET.get('q') or '').strip()
    if len(q) < 2:
        return Response([])
    rows = (_scoped_students(request).filter(student_name__icontains=q)
            .select_related('branche', 'classe').order_by('student_name')[:15])
    return Response([{'id': s.id, 'name': s.student_name, 'etat': s.etat,
                      'branche': s.branche.nom if s.branche else None,
                      'classe': s.classe.nom if s.classe else None} for s in rows])

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def interruption_stats(request):
    start, end = _parse_range(request)
    if not start:
        return Response({'error': 'تاريخ غير صالح'}, status=400)
    today = date.today()
    ref_day = min(end, today)          # "interrupted now" = at the end of the period (or today)

    students = _scoped_students(request).select_related('branche', 'classe')
    if request.GET.get('branche'):
        students = students.filter(branche_id=request.GET['branche'])
    if request.GET.get('classe'):
        students = students.filter(classe_id=request.GET['classe'])
    students = list(students.only('id', 'date_count', 'branche__nom', 'classe__nom', 'etat'))
    ids = [s.id for s in students]
    periods_by = _load_periods(ids)

    def blank():
        return {'students': 0, 'new_students': 0, 'interrupted': 0, 'withdrawn': 0,
                'new_interruptions': 0, 'returns': 0, 'interrupted_days': 0}

    totals = blank()
    by_branch, by_class = defaultdict(blank), defaultdict(blank)
    names_branch, names_class = {}, {}
    new_by_kind, reasons = Counter(), Counter()
    reason_spellings = defaultdict(Counter)   # normalized reason → its spellings
    durations = []
    monthly = {(y, m): {'year': y, 'month': m, 'new_interruptions': 0, 'returns': 0,
                        'interrupted': 0, 'new_students': 0}
               for (y, m, _, _) in _month_ends(start, end)} if (end - start).days <= 750 else {}

    for s in students:
        if s.date_count and s.date_count > end:
            continue                        # not registered yet at the end of the period
        periods = periods_by.get(s.id, [])
        b_key = s.branche_id or 0
        c_key = s.classe_id or 0
        names_branch[b_key] = s.branche.nom if s.branche else 'بدون فرع'
        names_class[c_key] = s.classe.nom if s.classe else 'بدون قسم'
        buckets = (totals, by_branch[b_key], by_class[c_key])

        is_new = bool(s.date_count and start <= s.date_count <= end)
        current = next((p for p in periods if p['start'] <= ref_day
                        and (p['end'] is None or p['end'] > ref_day)), None)
        withdrawn = current is not None and current['kind'] == 'withdrawal'
        days = sum(_overlap_days(p['start'], p['end'], start, end, today) for p in periods)

        new_here = [p for p in periods if start <= p['start'] <= end]
        returns_here = [p for p in periods if p['end'] and start <= p['end'] <= end]

        for bk in buckets:
            bk['students'] += 1
            bk['new_students'] += is_new
            bk['interrupted'] += current is not None and not withdrawn
            bk['withdrawn'] += withdrawn
            bk['new_interruptions'] += len(new_here)
            bk['returns'] += len(returns_here)
            bk['interrupted_days'] += days

        for p in new_here:
            new_by_kind[p['kind']] += 1
            if p['reason'] and not p['is_backfilled']:
                key = _reason_key(p['reason'])
                reasons[key] += 1
                reason_spellings[key][p['reason']] += 1
        for p in periods:
            if _overlap_days(p['start'], p['end'], start, end, today):
                durations.append(_duration(p, today))

        for (y, m, first, last) in (_month_ends(start, end) if monthly else []):
            row = monthly[(y, m)]
            row['new_students'] += bool(s.date_count and first <= s.date_count <= last)
            row['new_interruptions'] += sum(first <= p['start'] <= last for p in periods)
            row['returns'] += sum(bool(p['end']) and first <= p['end'] <= last for p in periods)
            row['interrupted'] += _is_interrupted_on(periods, min(last, today))

    totals['active'] = totals['students'] - totals['interrupted'] - totals['withdrawn']
    days_in_range = (min(end, today) - start).days + 1 if start <= today else 0
    possible_days = totals['students'] * max(days_in_range, 0)

    def rows(groups, names):
        out = []
        for key, v in groups.items():
            v = dict(v, id=key or None, name=names.get(key, ''))
            v['active'] = v['students'] - v['interrupted'] - v['withdrawn']
            v['interruption_rate'] = round(100 * v['interrupted'] / v['students'], 1) if v['students'] else 0
            out.append(v)
        return sorted(out, key=lambda r: -r['students'])

    return Response({
        'start': start, 'end': end,
        'totals': {
            **totals,
            'interruption_rate': round(100 * totals['interrupted'] / totals['students'], 1)
            if totals['students'] else 0,
            # share of student-days lost to interruptions in the period (for attendance fairness)
            'interrupted_days_rate': round(100 * totals['interrupted_days'] / possible_days, 1)
            if possible_days else 0,
            'avg_duration_days': round(sum(durations) / len(durations), 1) if durations else 0,
            'max_duration_days': max(durations) if durations else 0,
        },
        'new_by_kind': [{'kind': k, 'label': KIND_LABELS.get(k, k), 'count': c}
                        for k, c in new_by_kind.most_common()],
        'top_reasons': [{'reason': reason_spellings[k].most_common(1)[0][0], 'count': c}
                        for k, c in reasons.most_common(8)],
        'by_branch': rows(by_branch, names_branch),
        'by_class': rows(by_class, names_class),
        'monthly': list(monthly.values()),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def student_interruptions(request, student_id):
    try:
        s = _scoped_students(request).select_related('branche', 'classe').get(id=student_id)
    except Etudiant.DoesNotExist:
        return Response({'error': 'الطالب غير موجود'}, status=404)

    today = date.today()
    periods = _load_periods([s.id]).get(s.id, [])
    registered = s.date_count or s.date_inscription
    study_days = (today - registered).days + 1 if registered and registered <= today else 0
    lost = interrupted_days(s.id, registered, today, periods) if registered else 0

    return Response({
        'student': {'id': s.id, 'name': s.student_name,
                    'branche': s.branche.nom if s.branche else None,
                    'classe': s.classe.nom if s.classe else None,
                    'etat': s.etat, 'registration_date': registered},
        'study_days': study_days,                       # since registration
        'interrupted_days': lost,
        'effective_study_days': max(study_days - lost, 0),
        'is_interrupted': _is_interrupted_on(periods, today),
        'periods': [{
            'start': p['start'], 'end': p['end'], 'is_open': p['end'] is None,
            'duration_days': _duration(p, today),
            'kind': p['kind'], 'kind_label': KIND_LABELS.get(p['kind'], p['kind']),
            'reason': p['reason'], 'is_backfilled': p['is_backfilled'],
        } for p in periods],
    })

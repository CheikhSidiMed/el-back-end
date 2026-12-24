"""Financial report of activities / training courses (إدارة الدورات والأنشطة).

GET /api/reports/activity-payments/
    without ?activity  -> one summary row per activity (optional ?year=<academic year id>,
                          matched on the activity's start date)
    with ?activity=<id> -> the activity's registrations with what each student paid
    optional: status=paid|partial|unpaid, branch=<id>, classe=<id>, q=<name>
"""
from decimal import Decimal

from django.db.models import Count, F, Max, Q, Sum
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .task_views import user_has_permission
from .models import AcademicYear, Activity, Inscription, Transaction

ZERO = Decimal('0')
PERMISSION = 'fActivityPaymentsReport'


def _status(due, paid):
    if due and paid >= due:
        return 'paid'
    return 'partial' if paid > 0 else 'unpaid'


def _summary(rows):
    due = sum((r['due'] for r in rows), ZERO)
    paid = sum((r['paid'] for r in rows), ZERO)
    return {
        'count': len(rows),
        'due': due, 'paid': paid, 'remaining': due - paid,
        'paid_count': sum(1 for r in rows if r['status'] == 'paid'),
        'partial_count': sum(1 for r in rows if r['status'] == 'partial'),
        'unpaid_count': sum(1 for r in rows if r['status'] == 'unpaid'),
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def activity_payments_report(request):
    if not user_has_permission(request.user, PERMISSION):
        return Response({'detail': 'ليست لديك صلاحية لعرض هذا التقرير'}, status=403)
    activity_id = request.GET.get('activity')

    if not activity_id:
        acts = (Activity.objects
                .annotate(n=Count('inscription'),
                          due=Sum('inscription__montant'),
                          paid=Sum('inscription__montant_pay'),
                          full=Count('inscription', filter=Q(inscription__montant_pay__gte=F('inscription__montant'))))
                .order_by('-start_date', '-id'))
        years = list(AcademicYear.objects.order_by('start_date'))
        year_id = request.GET.get('year')
        if year_id:
            y = next((y for y in years if str(y.id) == str(year_id)), None)
            if not y:
                return Response({'detail': 'السنة الدراسية غير موجودة'}, status=404)
            acts = acts.filter(start_date__gte=y.start_date, start_date__lte=y.end_date)

        def year_of(d):
            return next((y.id for y in years if y.start_date <= d <= y.end_date), None)

        out = []
        for a in acts:
            due, paid = a.due or ZERO, a.paid or ZERO
            out.append({
                'id': a.id, 'name': a.name, 'session': a.session, 'status': a.status,
                'start_date': a.start_date, 'end_date': a.end_date, 'price': a.price,
                'count': a.n, 'paid_count': a.full, 'due': due, 'paid': paid,
                'remaining': due - paid,
                'academic_year': year_of(a.start_date),
            })
        return Response({'activities': out})

    try:
        activity = Activity.objects.get(pk=int(activity_id))
    except (ValueError, Activity.DoesNotExist):
        return Response({'detail': 'النشاط غير موجود'}, status=404)

    qs = (Inscription.objects.filter(activity=activity)
          .select_related('student', 'student__classe', 'student__branche'))
    if request.GET.get('branch'):
        qs = qs.filter(student__branche_id=request.GET['branch'])
    if request.GET.get('classe'):
        qs = qs.filter(student__classe_id=request.GET['classe'])
    if request.GET.get('q'):
        qs = qs.filter(student__student_name__icontains=request.GET['q'].strip())

    # Payments made against each registration (excluding reversed adjustments)
    pays = {}
    tx = (Transaction.objects.filter(inscription__in=qs, is_adjustment=False, type='plus')
          .values('inscription_id')
          .annotate(n=Count('id'), last=Max('date')))
    for t in tx:
        pays[t['inscription_id']] = t
    banks = {}
    for t in (Transaction.objects.filter(inscription__in=qs, is_adjustment=False, type='plus')
              .select_related('bank').order_by('inscription_id', '-date')):
        banks.setdefault(t.inscription_id, t.bank.bank_name if t.bank else None)

    rows = []
    for i in qs:
        s = i.student
        due, paid = i.montant or ZERO, i.montant_pay or ZERO
        p = pays.get(i.id, {})
        rows.append({
            'id': i.id,
            'student_id': s.id,
            'student_name': s.student_name,
            'gender': s.gender,
            'phone': s.phone,
            'classe': s.classe.nom if s.classe else None,
            'branche': s.branche.nom if s.branche else None,
            'date_inscription': i.date_inscription,
            'due': due, 'paid': paid, 'remaining': max(due - paid, ZERO),
            'status': _status(due, paid),
            'payments_count': p.get('n', 0),
            'last_payment': p['last'].date() if p.get('last') else None,
            'bank': banks.get(i.id),
            'dismissed': bool(i.dismissed_at),
        })

    status = request.GET.get('status')
    summary = _summary(rows)  # before the status filter, so the cards stay complete
    if status in ('paid', 'partial', 'unpaid'):
        rows = [r for r in rows if r['status'] == status]
    rows.sort(key=lambda r: (r['classe'] or '', r['student_name'] or ''))

    return Response({
        'activity': {
            'id': activity.id, 'name': activity.name, 'session': activity.session,
            'status': activity.status, 'price': activity.price,
            'start_date': activity.start_date, 'end_date': activity.end_date,
        },
        'summary': summary,
        'rows': rows,
    })


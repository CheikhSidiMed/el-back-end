"""Fix month payments split with the full monthly fee on every month (fees-payment page bug).

The page gave each selected month the full fee as its due, ignoring the month's real balance
(prorated registration month, earlier partial payment). So e.g. 1800 paid for
«ديسمبر (prorata 532.26) + يناير» was saved as 1500 + 300 instead of 532.26 + 1267.74, and
a prorated month paid alone was left «partial» with a false remaining amount.

For every non-agent receipt with months, the money of the receipt is split again, month by
month in academic order, each month taking at most its real balance before that receipt.
Only certain cases are changed; a receipt is left untouched when:
  - a later receipt also paid one of its months (its amounts depended on the wrong balance),
  - the money does not fit the balances (it would have to be moved outside the receipt),
  - the registration day is outside 6–24 (the proration rule for those days changed over time),
  - the stored amounts don't match the expected ones,
  - it was paid before the student's current registration date (date reset on reactivation).
Re-running it changes nothing.
"""
from calendar import monthrange
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db import migrations

CENT = Decimal('0.01')


def q(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def fix(apps, schema_editor, dry_run=False, log=None):
    PT = apps.get_model('school_app', 'PaiementTransations')
    Paiement = apps.get_model('school_app', 'Paiement')
    ReceiptPayment = apps.get_model('school_app', 'ReceiptPayment')

    rows = list(PT.objects.filter(month__isnull=False, etudiant__isnull=False, academic_year__isnull=False)
                .select_related('etudiant', 'academic_year').order_by('created_at', 'id'))
    by_month = defaultdict(list)          # (student, year, month) -> rows in time order
    by_receipt = defaultdict(list)        # (receipt, student) -> rows
    for r in rows:
        by_month[(r.etudiant_id, r.academic_year_id, r.month)].append(r)
        by_receipt[(r.receipt_id, r.etudiant_id)].append(r)
    paiements = {(p.etudiant_id, p.academic_year_id, p.month): p for p in Paiement.objects.all()}

    stats = defaultdict(int)
    fixed = []
    for (receipt_id, sid), R in by_receipt.items():
        if any(r.agent_id for r in R):
            continue                      # agent page always used the real balances
        s, ay = R[0].etudiant, R[0].academic_year
        R.sort(key=lambda r: (r.month - ay.start_date.month) % 12)
        reg, fee = s.date_inscription, s.remaining or Decimal('0')

        plan, ok = [], True
        for r in R:
            hist = by_month[(sid, ay.id, r.month)]
            pos = hist.index(r)
            if pos != len(hist) - 1:
                ok = False; stats['skip_later_receipt'] += 1; break
            pay = paiements.get((sid, ay.id, r.month))
            if not pay:
                ok = False; stats['skip_no_paiement'] += 1; break
            cy = ay.start_date.year if r.month >= ay.start_date.month else ay.start_date.year + 1
            due = pay.due_amount
            if reg and cy == reg.year and r.month == reg.month and reg.day > 5:
                if r.created_at and r.created_at.date() < reg:
                    ok = False; stats['skip_paid_before_registration'] += 1; break
                if not (6 <= reg.day <= 24) or fee <= 0:
                    ok = False; stats['skip_reg_day_rule'] += 1; break
                dim = monthrange(cy, r.month)[1]
                prorata = q(fee * Decimal(dim - reg.day + 1) / Decimal(dim))
                if due not in (fee, prorata):
                    ok = False; stats['skip_unexpected_due'] += 1; break
                due = prorata
            # paid on this month before this receipt = month total minus this receipt's share
            before = pay.paid_amount - r.paid_amount
            if abs(before - sum((h.paid_amount for h in hist[:pos]), Decimal('0'))) >= CENT:
                stats['info_month_has_other_payments'] += 1
            balance = due - before
            if balance < 0:
                ok = False; stats['skip_negative_balance'] += 1; break
            plan.append((r, pay, due, balance))
        if not ok:
            continue

        total = sum((r.paid_amount for r in R), Decimal('0'))
        left, new = total, []
        for r, pay, due, balance in plan:
            paid = min(balance, left)
            left -= paid
            new.append(paid)
        if left > CENT:
            stats['skip_overflow'] += 1
            continue
        if left > 0:                      # rounding cent stays on the last month
            new[-1] += left

        changed = any(abs(n - r.paid_amount) >= CENT or abs(b - r.due_amount) >= CENT
                      for n, (r, _, _, b) in zip(new, plan))
        if not changed:
            continue

        txns = [rp.transaction for rp in ReceiptPayment.objects.filter(receipt_id=receipt_id)
                .select_related('transaction')
                if rp.transaction.student_id == sid and rp.transaction.month]
        if len(txns) != 1 or abs(txns[0].paid_amount - total) >= CENT:
            stats['skip_transaction_mismatch'] += 1
            continue

        stats['fixed_receipts'] += 1
        fixed.append((sid, s.student_name, receipt_id,
                      [(r.month, str(r.paid_amount), str(n)) for n, (r, *_rest) in zip(new, plan)]))
        if dry_run:
            continue
        for n, (r, pay, due, balance) in zip(new, plan):
            delta = n - r.paid_amount     # only this receipt's share moves; other payments stay
            r.due_amount, r.paid_amount, r.remaining_amount = balance, n, max(Decimal('0'), balance - n)
            r.save(update_fields=['due_amount', 'paid_amount', 'remaining_amount'])
            pay.due_amount = due
            pay.paid_amount = pay.paid_amount + delta
            pay.remaining_amount = max(Decimal('0'), pay.due_amount - pay.paid_amount)
            pay.save(update_fields=['due_amount', 'paid_amount', 'remaining_amount'])
        t = txns[0]
        t.due_amount = sum((b for *_x, b in plan), Decimal('0'))
        t.remaining_amount = max(Decimal('0'), t.due_amount - t.paid_amount)
        t.save(update_fields=['due_amount', 'remaining_amount'])

    if log is not None:
        log['stats'], log['fixed'] = dict(stats), fixed
    else:
        print(f"\n  month payment split fix: {dict(stats)}")
    return stats


class Migration(migrations.Migration):

    dependencies = [
        ('school_app', '0126_add_activity_payments_report_permission'),
    ]

    operations = [
        migrations.RunPython(fix, migrations.RunPython.noop),
    ]

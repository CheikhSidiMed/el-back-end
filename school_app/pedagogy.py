"""
Education dashboard — calculation engine (no HTTP here; see dashboard_views.py).

Single source of truth: every number is computed per student and per month by `student_month()`;
the institution / branch / class / teacher statistics are sums of those, so an individual profile
and the aggregated statistics always agree.

Data used (nothing is written):
  MonthlyReport («الحصيلة الشهرية»)  ahzab + thmn = cumulative memorisation (≤ 60 أحزاب = 480 أثمان),
                                      memorization_amount = planned daily amount («مقدار الحفظ»),
                                      current_level = last position, remarks
  DailyAbsence                        one row per missed session (صباحًا / مساءً), justified flag
  StudentFixedAbsence                 sessions a student never attends (excluded from expected)
  Suspension                          interruption periods (interruption_views._load_periods)
  Employee(job=teacher).classe        teacher of a class
  DashboardSettings                   thresholds, study days, sessions per day

Rules (documented in the API answers as well):
  * programme = the whole Quran: 480 أثمان. progress % = best cumulative total ÷ 480.
  * monthly gain (same rule as «التقدم %» in h_month):
      1) distance in the Mushaf between «المستوى السابق» and «المستوى الحالي» (quran_index);
      2) when a level cannot be located: cumulative total − best total of all earlier reports
         (never negative; the first report of a student is then its baseline → no gain).
  * برنامج التهجي: a month whose «مقدار الحفظ» or level is «تهجي: …» is a reading-programme
    month → no Quran gain / expected; the student's status is «برنامج التهجي».
  * expected = مقدار الحفظ (أثمان/day) × study days of the month, without interruption days and
    before registration. adherence = Σ gain ÷ Σ expected over months that have both.
  * expected sessions = study days × sessions/day − fixed absences − interruption days.
    attendance % = (expected − absences) ÷ expected.
  * academic year runs October → September; a report dated in the future (wrong year chosen)
    is moved one year back when that month is free for the student, otherwise ignored.
"""
import hashlib
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, timedelta

from .interruption_views import _load_periods
from django.db import DatabaseError

from .models import (AcademicYear, DailyAbsence, DashboardSettings, Employee, LevelDistanceCache,
                     MonthlyReport, ReportParseCache, StudentFixedAbsence)

QURAN_THMN = 480
MONTHS_AR = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5, "يونيو": 6,
             "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10,
             "نوفمبر": 11, "ديسمبر": 12}
FIXED_DAY = {'الاثنين': 0, 'الثلاثاء': 1, 'الأربعاء': 2, 'الخميس': 3, 'الجمعة': 4, 'السبت': 5, 'الأحد': 6}

STATUS_LABELS = {
    'ahead': 'متقدم على البرنامج', 'on_plan': 'ملتزم بالبرنامج', 'late': 'متأخر',
    'difficulty': 'متعثر', 'interrupted': 'منقطع', 'withdrawn': 'منسحب', 'completed': 'أتم الحفظ',
    'tehji': 'برنامج التهجي', 'no_data': 'بدون بيانات كافية',
}

_LEVEL_CACHE = {}


LEVEL_SLACK = 24     # 3 أحزاب


def level_gain_plausible(dist, daily, study_days, by_totals):
    """A level distance is used only when it is plausible — otherwise it is a mismatch (repeated
    words found elsewhere, «المستوى السابق» not last month's place, الفاتحة ↔ الإخلاص for beginners):
    ≤ max(3 أحزاب, 3 × expected of the month) and ≤ الأحزاب/الأثمان increase + 3 أحزاب.
    Same rule in h_month («التقدم %»)."""
    expected = (daily or 0) * (study_days or 0)
    if dist > max(LEVEL_SLACK, 3 * expected):
        return False
    if by_totals is not None and dist > by_totals + LEVEL_SLACK:
        return False
    return True


# bump when the parsers / the Quran matcher change → cached rows are recomputed
PARSE_VERSION = '1'
LEVEL_VERSION = '1'


def _bucket(hint):
    return None if hint is None else int(round(hint / 8))


def _level_key(prev, cur, bucket):
    return hashlib.md5(f'{LEVEL_VERSION}\x1f{prev}\x1f{cur}\x1f{bucket}'.encode('utf-8')).hexdigest()


def _compute_distance(prev, cur, bucket):
    from .quran_index import locate_level
    h = None if bucket is None else bucket * 8
    a = locate_level(prev, h)
    b = locate_level(cur, a['pos'] if a and a['space'] == 'mushaf' else h)
    return round(abs(b['pos'] - a['pos']), 2) if a and b and a['space'] == b['space'] else None


def resolve_level_distances(pairs):
    """{(prev, cur, bucket): distance} for many pairs at once: process memory → LevelDistanceCache
    table → computed (and stored) only when new. Levels repeat a lot, so this is mostly lookups."""
    out, todo = {}, []
    for k in pairs:
        if k in _LEVEL_CACHE:
            out[k] = _LEVEL_CACHE[k]
        else:
            todo.append(k)
    if not todo:
        return out
    keys = {_level_key(*k): k for k in todo}
    found = {}
    try:
        hashes = list(keys)
        for i in range(0, len(hashes), 5000):
            found.update(LevelDistanceCache.objects.filter(key__in=hashes[i:i + 5000]).values_list('key', 'distance'))
    except DatabaseError:
        pass
    new = []
    for h, k in keys.items():
        if h in found:
            d = found[h]
        else:
            d = _compute_distance(*k)
            new.append(LevelDistanceCache(key=h, distance=d))
        out[k] = _LEVEL_CACHE[k] = d
    if new:
        try:
            LevelDistanceCache.objects.bulk_create(new, ignore_conflicts=True, batch_size=2000)
        except DatabaseError:
            pass
    if len(_LEVEL_CACHE) > 300000:
        _LEVEL_CACHE.clear()
    return out


def level_distance(prev, cur, hint):
    """أثمان between two «المستوى» texts (quran_index.locate_level), or None — per hizb of the hint."""
    if not prev or not cur:
        return None
    k = (prev, cur, _bucket(hint))
    return resolve_level_distances([k])[k]


# ── text parsing ─────────────────────────────────────────────────────────────

_AR_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
_DIACRITICS = re.compile(r'[ً-ْـ‏‎]')
_WORD_NUMBERS = [  # longest first
    ('عشرة', 10), ('عشر', 10), ('تسعة', 9), ('تسع', 9), ('ثمانية', 8), ('سبعة', 7), ('سبع', 7),
    ('ستة', 6), ('ست', 6), ('خمسة', 5), ('خمس', 5), ('اربعة', 4), ('اربع', 4), ('ثلاثة', 3),
    ('ثلاث', 3), ('اثنين', 2), ('اثنان', 2), ('واحد', 1),
]


def _norm(text):
    t = _DIACRITICS.sub('', str(text or '')).translate(_AR_DIGITS)
    t = re.sub(r'[أإآ]', 'ا', t).replace('ى', 'ي').replace('،', ',')
    return re.sub(r'\s+', ' ', t).strip()


def _number(t):
    m = re.search(r'\d+(?:[.,]\d+)?|[.,]\d+', t)
    return float(m.group(0).replace(',', '.')) if m else None


def parse_count(text):
    """Cumulative أحزاب / أثمان cell → float, or None when unreadable («غ», «/», empty …)."""
    t = _norm(text)
    if not t:
        return None
    if t in ('O', 'o'):
        return 0.0                                     # the letter O typed for zero
    n = _number(t)
    if n is None:
        if t.startswith('نصف'):
            return 0.5
        if re.search(r'(ثمن|حزب)(ين|ان)\b|ثمنين|ثمنان|حزبين|حزبان', t):
            n = 2
        else:
            for w, v in _WORD_NUMBERS:
                if w in t:
                    n = v
                    break
        if n is None and re.search(r'^(حزب|ثمن)', t):
            n = 1
    if n is None:
        return None
    if re.search(r'و\s*نصف', t):
        n += 0.5
    return abs(n)          # «4+», «1-», «_2»: annotation marks, not signs


# unit → (أثمان per unit, approximate?)   Mushaf averages: 480 أثمان ≈ 604 pages ≈ 9060 lines
# ≈ 6236 ayahs ≈ 77 400 words ≈ 330 000 letters
_UNITS = [
    # «(?<!ا)ربع»: «اربعة» (four) is a number, not the unit ربع
    (r'حزب|احزاب', 8, False), (r'ثمن|اثمان|ثمان(?!ي)', 1, False), (r'(?<!ا)ربع|ارباع', 2, False),
    (r'صفح', 1 / 1.26, True), (r'سطر|اسطر', 1 / 19, True), (r'ايه|اية|ايات|اي\b', 1 / 13, True),
    (r'كلم', 1 / 161, True), (r'حرف|حروف', 1 / 690, True),
]
_PLURALS = re.compile(r'^(اسطر|اثمان|احزاب|ارباع|صفحات|ايات|كلمات|حروف)$')
_DUAL = re.compile(r'(سطرت|سطر|ثمن|حزب|ربع|صفحت|ايت|كلمت|حرف)(ين|ان)\b')


def _simple_amount(p):
    """One «N unit» chunk → (أثمان, approx) or None."""
    p = p.strip()
    if not p:
        return None
    frac = re.match(r'^(نصف|ربع|ثلث)\s+(\S+)', p)
    if frac:  # «نصف ثمن», «ربع ثمن», «ثلث ثمن»
        part = {'نصف': 0.5, 'ربع': 0.25, 'ثلث': 1 / 3}[frac.group(1)]
        unit = next(((v, a) for rx, v, a in _UNITS if re.search(rx, frac.group(2))), None)
        if unit:
            return part * unit[0], unit[1]
    if p in ('نصف', 'نصف حزب'):
        return 4.0, False
    if p == 'ثلث':
        return 8 / 3, False
    if _PLURALS.match(p):
        return None                                   # «أسطر» without a number → unknown
    unit = next(((v, a) for rx, v, a in _UNITS if re.search(rx, p)), None)
    if not unit:
        return None
    n = _number(p)
    if n is None:
        if _DUAL.search(p):
            n = 2
        else:
            n = next((v for w, v in _WORD_NUMBERS if re.search(r'(^|\s)' + w + r'(\s|$)', p)), 1)
    if re.search(r'و\s*نصف', p):
        n += 0.5
    return (n * unit[0], unit[1]) if n > 0 else None


def is_tehji(text):
    """«مقدار الحفظ» of a student in برنامج التهجي (written by h_month as «تهجي: …»)."""
    return bool(re.match(r'\s*تهجي', text or ''))


def parse_daily_amount(text):
    """«مقدار الحفظ» → (أثمان per study day, approximate?) or None.
    «نصف ثمن»=0.5, «ربع ثمن»=0.25, «ثمنان»=2, «خمسة أسطر»=5/19, «ثمن وخمسة اسطر»=1+5/19 …"""
    if is_tehji(text):                      # «تهجي: 3 أحرف — …»: reading programme, not memorisation
        return None
    t = _norm(text)
    if not t:
        return None
    t = re.sub(r"\brab'?a\b", 'ربع', t, flags=re.I)                 # «Rab'a»
    t = re.sub(r'(^|\s)نص(?=\s|$)', r'\1نصف', t)                     # «نص ثمن» → «نصف ثمن»
    t = re.sub(r'(^|\s|\d)ث(?=\s|\d|$)', r'\1ثمن', t)                # «نصف ث», «ث 2»
    parts = re.split(r'\s+و(?!\s*نصف)\s*', t)          # «ثمن وخمسة اسطر» → two chunks
    total, approx = 0.0, False
    for p in parts:
        r = _simple_amount(p)
        if r is None:
            continue                                     # an unreadable extra chunk is skipped
        total += r[0]
        approx = approx or r[1]
    return (total, approx) if total > 0 else None


# ── calendar ─────────────────────────────────────────────────────────────────

def month_iter(start, end):
    """[(year, month, first_day, last_day)] for every month touching start..end (clipped)."""
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        first = date(y, m, 1)
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        out.append((y, m, max(first, start), min(nxt - timedelta(days=1), end)))
        y, m = nxt.year, nxt.month
    return out


class Calendar:
    """Study days (e.g. Saturday→Wednesday) between two dates, counted with bisect (O(log n))."""

    def __init__(self, start, end, weekdays):
        self.weekdays = weekdays
        d, days = start, []
        while d <= end:
            if d.weekday() in weekdays:
                days.append(d)
            d += timedelta(days=1)
        self.days = days

    def count(self, a, b):
        if not a or not b or b < a:
            return 0
        return bisect_right(self.days, b) - bisect_left(self.days, a)

    def between(self, a, b):
        if not a or not b or b < a:
            return []
        return self.days[bisect_left(self.days, a):bisect_right(self.days, b)]


# ── parsed report fields (stored in ReportParseCache) ───────────────────────

PARSED_FIELDS = ['ahzab', 'thmn', 'daily', 'daily_approx', 'tehji',
                 'unreadable_ahzab', 'unreadable_thmn', 'unreadable_daily']
_CACHED = ['parsed__sig'] + ['parsed__' + k for k in PARSED_FIELDS]


def report_sig(r):
    """hash of the texts a MonthlyReport row is parsed from (+ parser version)"""
    src = '\x1f'.join((r.get(k) or '') for k in ('ahzab', 'thmn', 'memorization_amount', 'current_level'))
    return hashlib.md5(f'{PARSE_VERSION}\x1f{src}'.encode('utf-8')).hexdigest()


def parse_fields(r):
    """MonthlyReport texts → numbers (pure; the result is what ReportParseCache stores)."""
    ahzab, thmn = parse_count(r['ahzab']), parse_count(r['thmn'])
    daily = parse_daily_amount(r['memorization_amount'])
    amount = (r['memorization_amount'] or '').strip()
    return {
        'ahzab': ahzab, 'thmn': thmn,
        'daily': daily[0] if daily else None, 'daily_approx': bool(daily and daily[1]),
        'tehji': is_tehji(r['memorization_amount']) or is_tehji(r['current_level']),
        'unreadable_ahzab': bool((r['ahzab'] or '').strip() and ahzab is None),
        'unreadable_thmn': bool((r['thmn'] or '').strip() and thmn is None),
        'unreadable_daily': bool(amount and daily is None and not is_tehji(amount)),
    }


# ── context: everything loaded once (no N+1) ────────────────────────────────

class Context:
    def __init__(self, students, start, end, settings=None):
        self.today = date.today()
        self.start, self.end = start, end
        self.settings = settings or DashboardSettings.get()
        self.students = list(students)
        ids = [s.id for s in self.students]
        self.ids = set(ids)
        self.quality = defaultdict(int)
        self._reg = {}

        self.periods = _load_periods(ids)
        self._load_reports(ids)
        self._load_absences(ids)
        first_needed = min([start] + [self.registered(s) or start for s in self.students])
        self.cal = Calendar(min(first_needed, start), max(end, self.today), self.settings.weekdays())
        self.fixed = defaultdict(list)       # sid → [(weekday, session or '')]
        for sid, day, session in StudentFixedAbsence.objects.filter(student_id__in=ids) \
                .values_list('student_id', 'day', 'session'):
            if day in FIXED_DAY:
                self.fixed[sid].append((FIXED_DAY[day], session or ''))
        self.teachers = defaultdict(list)    # classe_id → [{id, name}]
        for e in Employee.objects.filter(is_actif=True, job__title='teacher', classe__isnull=False) \
                .values('id', 'full_name', 'classe_id'):
            self.teachers[e['classe_id']].append({'id': e['id'], 'name': e['full_name'].strip()})

    # MonthlyReport → per student, by (year, month): total, daily, level, remarks, gain
    def _load_reports(self, ids):
        ay_start = {a.year: a.start_date for a in AcademicYear.objects.all()}
        by_student = defaultdict(dict)
        raw = MonthlyReport.objects.filter(student_id__in=ids).values(
            'id', 'student_id', 'year', 'month', 'ahzab', 'thmn', 'memorization_amount',
            'previous_level', 'current_level', 'remarks', 'created_at', *_CACHED)
        pending_future, to_save = [], []
        for r in raw:
            m = MONTHS_AR.get(_norm(r['month']))      # _norm: «أبريل» → «ابريل»
            y = self._report_year(r['year'], m, ay_start)
            if not m or not y:
                self.quality['reports_bad_date'] += 1
                continue
            # parsed values: ReportParseCache when the texts did not change, else parse + store
            sig = report_sig(r)
            if r['parsed__sig'] == sig:
                f = {k: r['parsed__' + k] for k in PARSED_FIELDS}
            else:
                f = parse_fields(r)
                to_save.append(ReportParseCache(report_id=r['id'], sig=sig, **f))
            item = self._parse_report(r, f)
            if (y, m) > (self.today.year, self.today.month):
                pending_future.append((r['student_id'], y, m, item))
                continue
            by_student[r['student_id']][(y, m)] = item
        if to_save:
            try:
                ReportParseCache.objects.bulk_create(
                    to_save, batch_size=1000, update_conflicts=True, unique_fields=['report'],
                    update_fields=['sig', *PARSED_FIELDS])
            except DatabaseError:
                pass
        for sid, y, m, item in pending_future:            # wrong year chosen at entry
            key = (y - 1, m)
            if key not in by_student[sid] and key <= (self.today.year, self.today.month):
                by_student[sid][key] = item
                self.quality['reports_moved_back_one_year'] += 1
            else:
                self.quality['reports_future_ignored'] += 1

        # same cells as #/h_month (views.MonthlyReportViewSet.bulk_get): «المستوى السابق» is the
        # previous month's «المستوى الحالي», and an empty «الأحزاب» / «الأثمان» takes the previous
        # month's value — so a report saved without new totals counts as 0 progress, as on h_month
        for months in by_student.values():
            for (y, m) in sorted(months):
                it = months[(y, m)]
                prev = months.get((y, m - 1) if m > 1 else (y - 1, 12))
                it['prev_level'] = prev['level'] if prev else ''
                if prev and (it['ahzab_empty'] or it['thmn_empty']):
                    a = prev['ahzab_raw'] if it['ahzab_empty'] else it['ahzab_raw']
                    t = prev['thmn_raw'] if it['thmn_empty'] else it['thmn_raw']
                    if a is not None or t is not None:
                        it['total'] = min(QURAN_THMN, (a or 0) * 8 + (t or 0))
                        self.quality['totals_from_previous_month'] += 1

        # level distances needed (hint = 480 − best total before the month), resolved in one go
        pairs = set()
        for months in by_student.values():
            best = None
            for key in sorted(months):
                it = months[key]
                if not it['tehji'] and it['prev_level'] and it['level']:
                    pairs.add((it['prev_level'], it['level'],
                               _bucket(QURAN_THMN - best if best is not None else None)))
                if it['total'] is not None:
                    best = it['total'] if best is None else max(best, it['total'])
        distances = resolve_level_distances(pairs)

        self.reports = {}
        for sid, months in by_student.items():
            best, last_daily, rows = None, None, {}
            for key in sorted(months):
                it = months[key]
                prev = months.get((key[0], key[1] - 1) if key[1] > 1 else (key[0] - 1, 12))
                if it['tehji']:
                    it['daily'] = None                     # reading programme: no Quran plan
                elif it['daily'] is None and not it['daily_text'] and prev and prev['daily_text']:
                    # h_month copies the previous month's «مقدار الحفظ» text into an empty cell
                    # and reads that text — even when it is unreadable (→ no expectation)
                    it['daily'] = prev['daily_raw']
                    it['daily_inherited'] = it['daily'] is not None
                elif it['daily'] is None and last_daily is not None:
                    it['daily'] = last_daily               # same fallback as h_month (bulk_get)
                    it['daily_inherited'] = True
                if it['daily'] is not None:
                    last_daily = it['daily']
                total = it['total']
                it['gain'], it['gain_source'] = None, None
                if not it['tehji']:
                    # 1) المستوى السابق → المستوى الحالي (same as h_month); 2) cumulative totals
                    dist = distances.get((it['prev_level'], it['level'],
                                          _bucket(QURAN_THMN - best if best is not None else None)))
                    by_totals = max(0.0, total - best) if (total is not None and best is not None) else None
                    if dist is not None and not level_gain_plausible(dist, it['daily'], self._month_days(key), by_totals):
                        self.quality['level_distance_implausible'] += 1
                        dist = None
                    if dist is not None:
                        it['gain'], it['gain_source'] = dist, 'levels'
                    elif total is not None and best is not None:
                        it['gain'], it['gain_source'] = max(0.0, total - best), 'totals'
                    if it['gain_source']:
                        self.quality[f'gain_from_{it["gain_source"]}'] += 1
                if total is not None:
                    best = total if best is None else max(best, total)
                it['best'] = best
                rows[key] = it
            self.reports[sid] = rows

    def _month_days(self, key):
        """study days of a whole month (settings weekdays), memoised per month"""
        memo = self.__dict__.setdefault('_month_days_memo', {})
        if key not in memo:
            memo[key] = self._count_month_days(key)
        return memo[key]

    def _count_month_days(self, key):
        y, m = key
        wd = set(self.settings.weekdays())
        d, n = date(y, m, 1), 0
        while d.month == m:
            n += d.weekday() in wd
            d += timedelta(days=1)
        return n

    def _report_year(self, label, month, ay_start):
        if not month:
            return None
        start = ay_start.get(label)
        if start is None:
            ys = [int(x) for x in re.findall(r'\d{4}', label or '')]
            if not ys:
                return None
            start = date(min(ys), 10, 1)
        elif label and re.match(r'^\s*(\d{4})\s*-\s*(\d{4})\s*$', label):
            a, b = map(int, re.findall(r'\d{4}', label))
            if a > b:
                self.quality['reports_year_label_reversed'] += 1
        return start.year if month >= start.month else start.year + 1

    def _parse_report(self, r, f):
        if f['unreadable_ahzab']:
            self.quality['unreadable_ahzab'] += 1
        if f['unreadable_thmn']:
            self.quality['unreadable_thmn'] += 1
        if f['unreadable_daily']:
            self.quality['unreadable_daily_amount'] += 1
        total = None
        # an unreadable «الأحزاب» / «الأثمان» → no total (as h_month: no «التقدم %» from the totals)
        if (f['ahzab'] is not None or f['thmn'] is not None) \
                and not f['unreadable_ahzab'] and not f['unreadable_thmn']:
            total = min(QURAN_THMN, (f['ahzab'] or 0) * 8 + (f['thmn'] or 0))
        return {
            'total': total, 'daily': f['daily'],
            'daily_approx': f['daily_approx'], 'daily_text': (r['memorization_amount'] or '').strip(),
            'daily_inherited': False,
            'level': (r['current_level'] or '').strip(), 'remarks': (r['remarks'] or '').strip(),
            'prev_level': (r['previous_level'] or '').strip(),
            'tehji': f['tehji'],
            # raw cells, for the h_month inheritance in _load_reports
            'ahzab_raw': f['ahzab'], 'thmn_raw': f['thmn'], 'daily_raw': f['daily'],
            'ahzab_empty': not (r['ahzab'] or '').strip(), 'thmn_empty': not (r['thmn'] or '').strip(),
        }

    def _load_absences(self, ids):
        self.absences = defaultdict(list)            # sid → sorted [(date, session, justified)]
        for sid, d, session, just in DailyAbsence.objects.filter(student_id__in=ids) \
                .values_list('student_id', 'date', 'session', 'justified_absence'):
            if d > self.today:
                self.quality['absences_future_ignored'] += 1
                continue
            self.absences[sid].append((d, session, just))
        for v in self.absences.values():
            v.sort()

    # ── per student helpers ──────────────────────────────────────────────────
    def registered(self, s):
        """Real start date = earliest evidence. Old students carry the import day as «تاريخ التسجيل»
        (and reactivation overwrites date_inscription), so their first monthly report, absence or
        interruption is used when it is earlier."""
        cached = self._reg.get(s.id)
        if cached is not None:
            return cached
        cands = [d for d in (s.date_count, s.date_inscription) if d]
        reps = self.reports.get(s.id)
        if reps:
            y, m = min(reps)
            cands.append(date(y, m, 1))
        if self.absences.get(s.id):
            cands.append(self.absences[s.id][0][0])
        if self.periods.get(s.id):
            cands.append(self.periods[s.id][0]['start'])
        reg = min(cands) if cands else None
        if reg and s.date_count and reg < s.date_count:
            self.quality['registration_date_from_history'] += 1
        self._reg[s.id] = reg
        return reg

    def interrupted_on(self, sid, day):
        return next((p for p in self.periods.get(sid, [])
                     if p['start'] <= day and (p['end'] is None or p['end'] > day)), None)

    def teachers_of(self, s):
        return self.teachers.get(s.classe_id, [])


# ── the single per-student, per-month computation ───────────────────────────

def student_month(ctx, s, first, last):
    """Metrics of student `s` for the days first..last of one month (clipped to the range)."""
    sid = s.id
    reg = ctx.registered(s)
    a = max(first, reg) if reg else first
    b = min(last, ctx.today)
    periods = ctx.periods.get(sid, [])

    # study days in [a, b] minus interruption days
    days = ctx.cal.count(a, b)
    interrupted = 0
    for p in periods:
        pa = max(a, p['start'])
        pb = min(b, (p['end'] - timedelta(days=1)) if p['end'] else b)
        interrupted += ctx.cal.count(pa, pb)
    open_days = max(days - interrupted, 0)

    # expected sessions (minus fixed absences on open days)
    spd = ctx.settings.sessions_per_day
    sessions = open_days * spd
    fixed = ctx.fixed.get(sid)
    if fixed and open_days:
        for d in ctx.cal.between(a, b):
            if ctx.interrupted_on(sid, d):
                continue
            for wd, ses in fixed:
                if wd == d.weekday():
                    sessions -= spd if ses == '' else 1
        sessions = max(sessions, 0)

    absences = justified = 0
    if b >= a:
        rows = ctx.absences.get(sid, [])
        lo = bisect_left(rows, (a,))
        for d, ses, just in rows[lo:]:
            if d > b:
                break
            if d.weekday() not in ctx.cal.weekdays or ctx.interrupted_on(sid, d):
                continue
            if fixed and any(wd == d.weekday() and (fs == '' or fs == ses) for wd, fs in fixed):
                continue
            absences += 1
            justified += just
        absences = min(absences, sessions)
        justified = min(justified, absences)

    rep = ctx.reports.get(sid, {}).get((first.year, first.month))
    gain = rep['gain'] if rep else None
    expected = None
    # no study day left (whole month interrupted): no expectation, as h_month shows «منقطع»
    if rep and rep.get('daily') is not None and gain is not None and open_days:
        expected = rep['daily'] * open_days

    current = ctx.interrupted_on(sid, b) if b >= a else None
    return {
        'year': first.year, 'month': first.month,
        'study_days': days, 'interrupted_days': interrupted, 'open_days': open_days,
        'sessions': sessions, 'absences': absences, 'justified': justified,
        'has_report': rep is not None,
        'total': rep['total'] if rep else None, 'best': rep['best'] if rep else None,
        'gain': gain, 'expected': expected,
        'gain_source': rep['gain_source'] if rep else None, 'tehji': bool(rep and rep['tehji']),
        'daily': rep['daily'] if rep else None, 'daily_text': rep['daily_text'] if rep else '',
        'daily_approx': rep['daily_approx'] if rep else False,
        'level': rep['level'] if rep else '', 'remarks': rep['remarks'] if rep else '',
        'interrupted_at_end': current is not None and current['kind'] != 'withdrawal',
        'withdrawn_at_end': current is not None and current['kind'] == 'withdrawal',
        'registered': bool(reg and reg <= last),
    }


def best_total_until(ctx, sid, day):
    best = None
    for (y, m), it in ctx.reports.get(sid, {}).items():
        if (y, m) <= (day.year, day.month) and it['best'] is not None:
            best = it['best'] if best is None else max(best, it['best'])
    return best


def classify(ctx, ratio, interrupted, withdrawn, completed, has_data, tehji=False):
    st = ctx.settings
    if withdrawn:
        return 'withdrawn'
    if interrupted:
        return 'interrupted'
    if completed:
        return 'completed'
    if tehji:
        return 'tehji'
    if ratio is None or not has_data:
        return 'no_data'
    if ratio >= st.ahead_ratio:
        return 'ahead'
    if ratio >= st.on_plan_ratio:
        return 'on_plan'
    if ratio >= st.late_ratio:
        return 'late'
    return 'difficulty'


def student_summary(ctx, s, months=None):
    """Period metrics of one student = sums of its months (same function for profile & stats)."""
    months = months if months is not None else month_iter(ctx.start, ctx.end)
    rows = [student_month(ctx, s, first, last) for (_, _, first, last) in months]
    ref = min(ctx.end, ctx.today)
    real = sum(r['gain'] for r in rows if r['gain'] is not None and r['expected'] is not None)
    expected = sum(r['expected'] for r in rows if r['expected'] is not None)
    memorised = sum(r['gain'] for r in rows if r['gain'] is not None)
    sessions = sum(r['sessions'] for r in rows)
    absences = sum(r['absences'] for r in rows)
    best = best_total_until(ctx, s.id, ref)
    current = ctx.interrupted_on(s.id, ref)
    interrupted = current is not None and current['kind'] != 'withdrawal'
    withdrawn = current is not None and current['kind'] == 'withdrawal'
    completed = best is not None and best >= QURAN_THMN
    ratio = (real / expected) if expected > 0 else None
    reg = ctx.registered(s)
    # in برنامج التهجي when the latest report of the period is a تهجي month
    last_rep = next((r for r in reversed(rows) if r['has_report']), None)
    tehji = bool(last_rep and last_rep['tehji'])
    status = classify(ctx, ratio, interrupted, withdrawn, completed, expected > 0, tehji)
    return {
        'rows': rows,
        'registered_by_end': bool(reg is None or reg <= ctx.end),
        'is_new': bool(reg and ctx.start <= reg <= ctx.end),
        'status': status, 'tehji': tehji,
        'interrupted': interrupted, 'withdrawn': withdrawn, 'completed': completed,
        'sessions': sessions, 'absences': absences,
        'justified': sum(r['justified'] for r in rows),
        'attendance_rate': round(100 * (sessions - absences) / sessions, 1) if sessions else None,
        'memorised': round(memorised, 2),
        'real': round(real, 2), 'expected': round(expected, 2),
        'adherence': round(100 * ratio, 1) if ratio is not None else None,
        'best_total': best,
        'progress': round(100 * best / QURAN_THMN, 1) if best is not None else None,
        'last_report': max((k for k in ctx.reports.get(s.id, {})), default=None),
    }


def finish_estimate(ctx, s):
    """Indicative finish date from the recent pace (last 3 reports with a gain)."""
    reps = ctx.reports.get(s.id, {})
    keys = [k for k in sorted(reps) if reps[k]['gain'] is not None][-3:]
    best = best_total_until(ctx, s.id, ctx.today)
    if best is None:
        return None
    if best >= QURAN_THMN:
        return {'done': True}
    if not keys:
        return None
    gain = sum(reps[k]['gain'] for k in keys)
    days = 0
    for (y, m) in keys:
        first = date(y, m, 1)
        last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        days += student_month(ctx, s, first, last)['open_days']
    if gain <= 0 or days <= 0:
        return {'done': False, 'date': None, 'pace_per_day': 0}
    pace = gain / days
    needed = int(-(-(QURAN_THMN - best) // pace))   # ceil
    d, counted = ctx.today, 0
    while counted < needed and d.year < ctx.today.year + 40:
        d += timedelta(days=1)
        if d.weekday() in ctx.cal.weekdays:
            counted += 1
    return {'done': False, 'date': d if counted >= needed else None,
            'pace_per_day': round(pace, 3), 'study_days_needed': needed,
            'based_on_months': [f'{y}-{m:02d}' for (y, m) in keys]}

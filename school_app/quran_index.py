"""
Locate a free-text «المستوى» (a surah name or the words of an ayah, as teachers type them)
in the Mushaf and return its position in أثمان (0 = start of البقرة side, 480 = end).

Teachers write in Warsh spelling, with typos and missing spaces («ءامنوا», «سبحن»,
«إذاقمتم»), so text is compared on a consonant skeleton: no diacritics, hamza, alif,
spaces or punctuation; ى→ي, ة→ه, ھ→ه. The skeleton of the whole Mushaf is one string,
so a level that spans two ayahs still matches.

When the words occur several times («قد أفلح»), the occurrence nearest to `hint`
(an expected position) wins. Too short or unknown text (beginners' letters such as
«ظظ», «بداية الحروف») → None.

Data: data/quran_index.json.gz (see the build note inside: hizb quarters from
alquran.cloud, eighths placed proportionally to text length inside each quarter).
"""
import gzip
import json
import re
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data' / 'quran_index.json.gz'
MIN_SKELETON = 4          # shorter text is not reliable enough to locate
_DIAC = re.compile(r'[ؐ-ًؚ-ٰٟۖ-ۭـ﻿‏‎]')
_DROP = re.compile(r'[^ء-ي]')          # keep Arabic letters only
_SKEL_DROP = str.maketrans('', '', 'اأإآٱء')   # alif/hamza: spelled differently in Warsh / by teachers
_SKEL_MAP = str.maketrans({'ؤ': 'و', 'ئ': 'ي'})
_SURAH_WORD = re.compile(r'^\s*(سورة|سوره)\s*')


# surahs usually named by their first words / opening letters (key = _name_key)
ALIASES = {k: v for k, v in {
    'عم': [78], 'تبرك': [67], 'تبارك': [67], 'قدسمع': [58], 'حم': [40, 41, 42, 43, 44, 45, 46],
    'لم': [2, 3, 29, 30, 31, 32], 'المص': [7], 'لر': [10, 11, 12, 14, 15], 'لمر': [13],
    'طسم': [26, 28], 'يس': [36], 'كهيعص': [19], 'طه': [20], 'ق': [50], 'ن': [68],
    'حمد': [1], 'فاتحه': [1], 'سبح': [87], 'سبحسملربك': [87], 'نبا': [78],
}.items()}


_LOOSE_DROP = str.maketrans('', '', 'وي')


def skeleton(text, loose=False):
    """Consonant skeleton. strict: no alif/hamza/diacritics/spaces. loose: also no و/ي
    (long vowels spelled differently: «أشقيها» / «أشقاها», «يسئلك» / «يسألك»)."""
    t = _DIAC.sub('', text or '')
    t = t.replace('ٱ', 'ا').replace('ى', 'ي').replace('ة', 'ه').replace('ھ', 'ه').replace('ک', 'ك')
    words = [_DROP.sub('', w).translate(_SKEL_MAP) for w in t.split()]
    # Warsh writes a waw for some alifs (الصلوة، الزكوة، الربوا)
    words = [re.sub(r'و(ه|ا)$', r'\1', w) for w in words]
    out = ''.join(words).translate(_SKEL_DROP)
    return out.translate(_LOOSE_DROP) if loose else out

def _name_key(text):
    t = _DIAC.sub('', text or '').replace('ٱ', 'ا').replace('ى', 'ي').replace('ة', 'ه')
    t = _SURAH_WORD.sub('', t)
    t = re.sub(r'^ال', '', re.sub(r'\s+', '', t))
    return t.translate(_SKEL_MAP).translate(_SKEL_DROP)


@lru_cache(maxsize=1)
def _index():
    with gzip.open(DATA, 'rt', encoding='utf-8') as f:
        data = json.load(f)
    ayahs = data['ayahs']                       # [surah, ayah, text, pos]
    texts = {}
    for loose in (False, True):
        parts, starts, offset = [], [], 0
        for s, a, text, pos in ayahs:
            sk = skeleton(text, loose)
            starts.append(offset)
            parts.append(sk)
            offset += len(sk)
        texts[loose] = (''.join(parts), starts)
    names = {}
    for number, name, first in data['surahs']:
        names.setdefault(_name_key(name), (number, first))
    return {'ayahs': ayahs, 'texts': texts, 'names': names,
            'surah_names': {n: name for n, name, _ in data['surahs']},
            'first': {n: first for n, _, first in data['surahs']}}


def _result(idx, i, how):
    s, a, _, pos = idx['ayahs'][i]
    return {'pos': pos, 'surah': s, 'ayah': a, 'surah_name': idx['surah_names'][s],
            'label': f"{idx['surah_names'][s]} {a}", 'match': how}


def locate(text, hint=None):
    """Position of a level text, or None. `hint` = expected position (أثمان) to pick
    between repeated passages."""
    if not text or not text.strip():
        return None
    idx = _index()

    # 0. common names of a surah by its first words, and the opening letters (several surahs)
    key0 = _name_key(text)
    if key0 in ALIASES:
        firsts = [idx['first'][n] for n in ALIASES[key0]]
        best = min(firsts, key=lambda i: abs(idx['ayahs'][i][3] - hint)) if hint is not None else firsts[0]
        return _result(idx, best, 'surah')

    # 1. a surah name («سورة الملك», «الرحمن», «المرسلات»)
    key = _name_key(text)
    if key and key in idx['names'] and len(text.split()) <= 3:
        _, first = idx['names'][key]
        return _result(idx, first, 'surah')

    # 2. words of an ayah: strict, then loose skeleton; whole text, then shorter prefixes
    words = [w for w in re.split(r'\s+', _DIAC.sub('', text).strip()) if w]
    for loose in (False, True):
        big, starts = idx['texts'][loose]
        min_len = MIN_SKELETON if not loose else MIN_SKELETON + 2
        tries = []
        for n in range(len(words), 0, -1):              # drop words from the end (typos)
            p = skeleton(' '.join(words[:n]), loose)
            if p not in tries and len(p) >= (min_len if n == len(words) else max(min_len, 6)):
                tries.append(p)
        for k, probe in enumerate(tries):
            hits, at = [], big.find(probe)
            while at != -1 and len(hits) < 400:
                hits.append(bisect_right(starts, at) - 1)
                at = big.find(probe, at + 1)
            if not hits:
                continue
            hits = sorted(set(hits))
            if len(hits) > 1 and hint is None and (k > 0 or len(probe) < 8):
                continue                              # short, repeated, no hint: unsafe
            best = min(hits, key=lambda i: abs(idx['ayahs'][i][3] - hint)) if hint is not None else hits[0]
            how = 'exact' if k == 0 and not loose else 'partial'
            return _result(idx, best, how)
    return None

_COUNT_ONLY = re.compile(r'^\s*(\d+(?:[.,]\d+)?)\s*$')
_REF = re.compile(r'^\s*(.+?)\s+(\d{1,3})\s*[:：]')
_AR_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')


def locate_level(text, hint=None):
    """A «المستوى» value → {'space': 'mushaf', 'pos', 'label', …} for Quran words / surah names,
    or {'space': 'count', 'pos'} when the teacher wrote an amount («10 أحزاب», «2 حزب و 3 أثمان»,
    «60» = number of ahzab). Positions of different spaces are not comparable."""
    from .pedagogy import _norm, is_tehji, parse_daily_amount
    if not text or not text.strip() or is_tehji(text):     # «تهجي: …» is not a place in the Mushaf
        return None
    t = _norm(text)
    m = _COUNT_ONLY.match(t)
    if m:
        n = float(m.group(1).replace(',', '.'))
        if 0 <= n <= 60:
            return {'space': 'count', 'pos': n * 8, 'label': f'{n:g} حزب', 'match': 'count'}
        return None
    if re.search(r'\d', t) and re.search(r'حزب|احزاب|ثمن|اثمان', t):
        amount = parse_daily_amount(text)
        if amount and not amount[1]:
            return {'space': 'count', 'pos': amount[0], 'label': text.strip(), 'match': 'count'}
    # «الملك ١: تبارك الذي …» — written by the Quran picker of h_month
    m = _REF.match(text.translate(_AR_DIGITS))
    if m:
        idx = _index()
        hit = idx['names'].get(_name_key(m.group(1)))
        if hit:
            number, first = hit
            i = first + int(m.group(2)) - 1
            if i < len(idx['ayahs']) and idx['ayahs'][i][0] == number:
                return dict(_result(idx, i, 'reference'), space='mushaf')
    r = locate(text, hint)
    if r:
        r['space'] = 'mushaf'
    return r

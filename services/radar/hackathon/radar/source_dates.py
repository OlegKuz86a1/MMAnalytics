"""Dates with evidence. File names, URL years and PDF creation times are not publication dates."""
import re
from datetime import date, timedelta

from .maturity import date_bounds

VERSION = 'source-dates/1'
MONTHS = {name: i for i, name in enumerate(
    'january february march april may june july august september october november december'.split(), 1)}


def valid(raw):
    value = str(raw or '').strip().replace('/', '-')
    match = re.match(r'^(\d{4}(?:-\d{2}(?:-\d{2})?)?)(?:T|\s|$)', value)
    if not match:
        return None
    value = match.group(1)
    bounds = date_bounds(value)
    return value if bounds and 1800 <= bounds[0].year <= 2100 else None


def from_text(text):
    # References are not dates of the current work. Restrict inference to the header.
    head = re.split(r'(?im)^\s*(?:references|bibliography|список литературы)\b', text or '')[0][:2500]
    found = []
    marker = r'(?:published(?:\s+online)?|publication\s+date|date\s+of\s+publication|опубликован[оа]?|дата\s+публикации)'
    for match in re.finditer(marker + r'\s*[:—-]?\s*(\d{4}[/-]\d{2}[/-]\d{2})', head, re.I):
        value = valid(match.group(1))
        if value:
            found.append({'date': value, 'role': 'publication', 'source': 'body_publication_header',
                          'evidence': match.group(0), 'precision': 'day'})
    for line in head.splitlines():
        if re.match(r'^\s*\[\d+\]', line) or len(line) > 180:
            continue
        if not re.search(r'\b(?:workshop|conference|symposium|proceedings)\b', line, re.I):
            continue
        years = re.findall(r'\b(?:19|20)\d{2}\b', line)
        if len(set(years)) == 1:
            found.append({'date': years[0], 'role': 'event', 'source': 'body_event_header',
                          'evidence': line.strip(), 'precision': 'year'})
    return found


def resolve(doc, cutoff=None, header_text=None):
    candidates = []
    published = valid(doc.get('published_at'))
    if published:
        candidates.append({'date': published, 'role': 'publication',
                           'source': doc.get('publication_date_source') or 'snapshot_publication_metadata',
                           'precision': {4: 'year', 7: 'month', 10: 'day'}[len(published)],
                           'evidence': str(doc.get('published_at'))})
    saved = doc.get('source_date_info') or {}
    if valid(saved.get('date')) and saved.get('source') in ('body_event_header', 'body_publication_header',
            'html_publication_metadata', 'crossref_publication_metadata', 'openalex_publication_metadata'):
        candidates.append(saved)
    candidates.extend(from_text(header_text if header_text is not None else doc.get('text', '')))
    if not candidates:
        return {'date': None, 'status': 'unknown', 'version': VERSION,
                'reason': 'Датированное подтверждение не найдено. Год в адресе и дата создания PDF не используются.'}
    # The oldest explicit header prevents a newly republished old result from looking new.
    chosen = min(candidates, key=lambda item: date_bounds(item['date'])[0])
    result = {**chosen, 'version': VERSION, 'status': 'known'}
    if cutoff:
        lo, hi = date_bounds(chosen['date'])
        as_of = date.fromisoformat(cutoff[:10])
        if lo > as_of:
            result['status'] = 'future'
        elif hi > as_of:
            result['status'] = 'uncertain'
        elif hi < as_of - timedelta(days=730):
            result['status'] = 'old'
        elif lo >= as_of - timedelta(days=730):
            result['status'] = 'recent'
        else:
            result['status'] = 'uncertain'
    return result


def enrich(snapshot, header_text=None):
    data = snapshot.model_dump()
    info = resolve(data, header_text=header_text)
    update = {'source_date_info': info}
    if not data.get('published_at') and info.get('role') == 'publication':
        update['published_at'] = info['date']
    return snapshot.model_copy(update=update)

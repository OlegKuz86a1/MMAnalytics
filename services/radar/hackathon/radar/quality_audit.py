"""Free, deterministic evidence checks. Flags are review tasks, not training labels."""
from .source_dates import resolve

UNSAFE_EVIDENCE = {'missing_document', 'quote_not_found', 'source_url_mismatch'}


def audit_candidates(pool, documents, cutoff):
    docs = {d['text_sha256']: d for d in documents if d.get('text_sha256')}
    result = []
    for candidate in pool:
        flags, sources = set(), []
        evidence = candidate.get('evidence') or []
        if not evidence:
            flags.add('missing_document')
        for item in evidence:
            key = item.get('document_sha256') or candidate.get('document_sha256')
            doc = docs.get(key)
            url = item.get('source_url') or candidate.get('source_url')
            if not doc:
                flags.add('missing_document')
                continue
            if url not in (doc.get('url'), doc.get('final_url')):
                flags.add('source_url_mismatch')
            if not item.get('quote') or item['quote'] not in doc.get('text', ''):
                flags.add('quote_not_found')
            info = resolve(doc, cutoff)
            if info['status'] in ('old', 'unknown', 'future', 'uncertain'):
                flags.add('source_date_' + info['status'])
            sources.append({'url': url, 'document_sha256': key, 'date_info': info})
        measurement = candidate.get('publication_measurement') or {}
        if measurement.get('previous') == 0 and measurement.get('recent') == 0:
            flags.add('no_publication_matches')
        assessment = candidate.get('_assessment') or {}
        panel = candidate.get('_agent_review') or {}
        if panel.get('label') == 2 and (assessment.get('domain') != 'yes' or assessment.get('stage') != 'early'):
            flags.add('review_scope_stage_conflict')
        result.append({'name': candidate.get('name_ru'), 'flags': sorted(flags), 'sources': sources,
                       'human_validated': False, 'automatic_label': None})
    return result

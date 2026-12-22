from radar.quality_audit import audit_candidates, UNSAFE_EVIDENCE


def test_old_source_is_review_task_not_an_automatic_negative():
    quote = 'This is an experimentally demonstrated prototype mechanism.'
    doc = {'text_sha256': 'a', 'text': quote, 'url': 'https://example.org/a', 'published_at': '2015-01-01'}
    candidate = {'name_ru': 'Метод', 'source_url': doc['url'], 'document_sha256': 'a',
                 'evidence': [{'quote': quote}]}
    result = audit_candidates([candidate], [doc], '2026-10-16')[0]
    assert result['flags'] == ['source_date_old'] and result['automatic_label'] is None
    assert not UNSAFE_EVIDENCE.intersection(result['flags'])


def test_invalid_link_and_quote_cannot_be_trusted():
    doc = {'text_sha256': 'a', 'text': 'Original source text', 'url': 'https://example.org/a'}
    candidate = {'source_url': 'https://other.org/b', 'document_sha256': 'a',
                 'evidence': [{'quote': 'Invented source quotation'}]}
    result = audit_candidates([candidate], [doc], '2026-10-16')[0]
    assert {'source_url_mismatch', 'quote_not_found'}.issubset(result['flags'])
    assert result['automatic_label'] is None

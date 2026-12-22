import numpy as np

from radar.research_features import ResearchMetadata, affiliations, historical_novelty, enrich_from_store
from radar.rank_features import calculate


def test_counts_use_equal_nonoverlapping_windows_and_reuse_raw_cache(tmp_path, monkeypatch):
    client = ResearchMetadata(tmp_path)
    seen = []
    def get(url, params):
        seen.append(params['filter'])
        return {'meta': {'count': 2 if len(seen) == 1 else 5}}, '2026-10-16T08:00:00Z'
    monkeypatch.setattr(client, 'get', get)
    measurement = client.publication_counts('microfluidic cooling', '2026-10-16')
    assert measurement['previous'] == 2 and measurement['recent'] == 5
    assert 'from_publication_date:2024-10-17,to_publication_date:2025-10-16' in seen[0]
    assert 'from_publication_date:2025-10-17,to_publication_date:2026-10-16' in seen[1]
    assert not measurement['retrospective']
    client.close()


def test_verified_affiliations_are_features_not_hallucinated_company_names():
    quote = 'A new cooling prototype removes heat from the device.'
    work = {'authorships': [{'institutions': [{'display_name': 'University A'}, {'display_name': 'University A'}]}]}
    assert affiliations(work) == ['University A']
    doc = {'text_sha256': 'doc', 'text': quote, 'url': 'https://doi.org/a', 'published_at': '2025-01-01',
           'organizations': ['University A', 'University B'], 'organization_source': 'openalex_authorships'}
    candidate = {'name_ru': 'Метод', 'document_sha256': 'doc', 'source_url': doc['url'], 'organizations': ['Invented Inc.'],
                 'evidence': [{'quote': quote}]}
    embed = lambda texts, kind='passage': np.array([[1., 0.] for t in texts])
    value = calculate([candidate], 'Cooling', [doc], '2026-10-16', embed)[0]
    assert value['organization_count'] == 2 and value['organization_concentration'] == .5


def test_zero_matches_do_not_become_measured_stability():
    from radar.rank_features import publication_growth
    common = {'complete': True, 'cutoff': '2026-10-16', 'window_days': 365}
    assert publication_growth({**common, 'previous': 0, 'recent': 0}, '2026-10-16') is None
    assert publication_growth({**common, 'previous': 5, 'recent': 5}, '2026-10-16') == 0
    assert publication_growth({**common, 'previous': 0, 'recent': 3}, '2026-10-16') > 0


def test_quote_cannot_borrow_another_documents_url():
    quote = 'A real quotation from a particular experimental paper.'
    doc = {'text_sha256': 'doc', 'text': quote, 'url': 'https://example.org/real'}
    candidate = {'name_ru': 'Метод', 'source_url': 'https://other.org/fake',
                 'document_sha256': 'doc', 'evidence': [{'quote': quote}]}
    embed = lambda texts, kind='passage': np.array([[1., 0.] for _ in texts])
    value = calculate([candidate], 'Test', [doc], '2026-10-16', embed)[0]
    assert value['verified_quote_share'] == 0 and value['document_count'] == 0
    assert value['organization_count'] is None


def test_novelty_uses_fixed_past_corpus_and_excludes_own_document():
    docs = [{'text_sha256': str(i), 'title': 'Old method', 'text': 'Old science',
             'topic_key': 'test', 'published_at': '2020-01-01', 'retrieved_at': '2026-09-26'} for i in range(22)]
    corpus = {'documents': docs, 'published_before': '2024-01-01', 'topics': {'test': 'test'}}
    pool = [{'name_ru': 'Метод', 'document_sha256': '0', 'evidence': [{'quote': 'x'}]}]
    embed = lambda texts, kind='passage': np.array([[1., 0.] for t in texts])
    result = historical_novelty(pool, corpus, '2026-10-16', embed, topic='Test')[0]
    assert result['corpus_size'] == 21 and result['nearest_document_sha256'] != '0'
    assert result['distance'] == 0
    assert historical_novelty(pool, corpus, '2026-10-16', embed, topic='Unrelated') == [None]
    docs[1]['retrieved_at'] = '2026-10-18'
    docs[2]['retrieved_at'] = None
    assert historical_novelty(pool, corpus, '2026-10-16', embed, topic='Test') == [None]


def test_cached_counts_never_cross_the_prediction_date(tmp_path):
    import json
    (tmp_path / 'catalog.json').write_text(json.dumps({'publication_measurements': [
        {'query': 'microfluidic cooling', 'cutoff': '2026-09-26', 'recent': 5, 'previous': 2}]}))
    candidate = {'name_orig': 'microfluidic cooling'}
    enrich_from_store([candidate], [], '2026-10-16', tmp_path)
    assert 'publication_measurement' not in candidate
    enrich_from_store([candidate], [], '2026-09-26', tmp_path)
    assert candidate['publication_measurement']['recent'] == 5


def test_topic_novelty_uses_three_neighbors_and_rejects_off_topic_candidate():
    docs = [{'text_sha256': str(i), 'title': str(i), 'text': 'history', 'topic_key': 'test',
             'published_at': '2020-01-01', 'retrieved_at': '2026-10-16'} for i in range(23)]
    corpus = {'documents': docs, 'published_before': '2023-01-01', 'topics': {'test': 'science'}}
    def embed(texts, kind='passage'):
        if kind == 'query':
            return np.array([[1., 0.]])
        if len(texts) == 23:
            return np.array([[1., 0.], [.9, .1], [.8, .2]] + [[.7, .3]]*20)
        return np.array([[1., 0.], [0., 1.]])
    good, unrelated = historical_novelty([{'name_ru': 'good'}, {'name_ru': 'bad'}], corpus,
                                        '2026-10-17', embed, topic='Test')
    assert abs(good['distance'] - .1) < 1e-6
    assert good['nearest_documents'] == ['0', '1', '2']
    assert unrelated is None


def test_novelty_excludes_arxiv_aliases_and_does_not_count_copies():
    docs = [{'text_sha256': str(i), 'title': str(i), 'text': 'history', 'topic_key': 'test',
             'url': f'https://arxiv.org/abs/1234.{i:05d}v1',
             'published_at': '2020-01-01', 'retrieved_at': '2026-10-16'} for i in range(20)]
    corpus = {'documents': docs+docs, 'published_before': '2023-01-01', 'topics': {'test': 'science'}}
    embed = lambda texts, kind='passage': np.array([[1., 0.] for _ in texts])
    c = {'name_ru': 'x', 'source_url': 'http://arxiv.org/pdf/1234.00000v9'}
    assert historical_novelty([c], corpus, '2026-10-17', embed, topic='Test') == [None]

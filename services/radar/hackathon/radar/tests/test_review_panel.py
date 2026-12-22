import json
from types import SimpleNamespace
import numpy as np

from radar.review_panel import review, consensus, parse_rows
from radar.rank_features import calculate

QUOTE = 'We introduce a new compression method for resource constrained devices.'


def test_object_and_alice_array_formats():
    rows = [{'id': 0, 'grade': 2}, {'id': 1, 'grade': 0}]
    assert parse_rows(json.dumps({'rows': rows})) == rows
    assert parse_rows('```\n' + json.dumps(rows) + '\n```') == rows
    assert parse_rows('```json\n' + json.dumps({'rows': rows}) + '\n```') == rows
    assert parse_rows('null') == []


class Client:
    def __init__(self, name, grade):
        self.s = SimpleNamespace(model_uri=name)
        self.grade = grade
        self.calls = 0
    def complete(self, system, payload):
        self.calls += 1
        assert 'grade' not in json.dumps(payload)
        return json.dumps({'rows': [{'id': c['id'], 'grade': self.grade, 'reason': 'Источник',
                                    'quote': QUOTE, 'evidence_index': 0}
                                   for c in payload['candidates']]}), 0, 0


def test_three_models_blind_cache_and_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.review_panel.RUNS_DIR', tmp_path)
    c = {'name_ru': 'Сжатие', 'mechanism': 'Новый метод', 'document_sha256': 'doc',
         'source_url': 'https://example.org/a', 'evidence': [{'quote': QUOTE}]}
    clients = {name: Client(name, grade) for name, grade in [('a', 2), ('b', 2), ('c', 0)]}
    result = review([c], 'Edge', None, tmp_path, {'doc': QUOTE}, clients)[0]
    assert result['label'] is None
    assert len(result['checks']) == 3
    assert consensus({'a': {'grade': 1}, 'b': {'grade': 1}, 'c': {'grade': None}}) == 1
    again = review([c], 'Edge', None, tmp_path, {}, clients)[0]
    assert again['label'] is None
    assert all(v.calls == 1 for v in clients.values())


def test_old_evidence_cannot_receive_early_grade_and_shared_cache_reuses_result(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.review_panel.RUNS_DIR', tmp_path)
    doc = {'text_sha256': 'doc', 'url': 'https://example.org/a', 'text': QUOTE, 'published_at': '2015-01-01'}
    c = {'name_ru': 'Сжатие', 'mechanism': 'Метод', 'document_sha256': 'doc',
         'source_url': doc['url'], 'evidence': [{'quote': QUOTE}]}
    clients = {name: Client(name, 2) for name in ('a', 'b', 'c')}
    first = review([c], 'Edge', None, tmp_path / 'first', {'doc': QUOTE}, clients,
                   documents=[doc], cutoff='2026-10-16')[0]
    assert first['label'] == 1
    assert all(x['raw_grade'] == 2 and x['grade'] == 1 for x in first['checks'].values())
    second = review([c], 'Edge', None, tmp_path / 'second', {'doc': QUOTE}, clients,
                    documents=[doc], cutoff='2026-10-16')[0]
    assert second['label'] == 1
    assert all(client.calls == 1 for client in clients.values())


def test_measured_growth_missing_orgs_and_future_document():
    c = {'name_ru': 'Сжатие', 'mechanism': 'Метод', 'document_sha256': 'doc',
         'evidence': [{'quote': QUOTE}], 'publication_measurement':
         {'complete': True, 'cutoff': '2026-09-26', 'window_days': 365, 'previous': 2, 'recent': 5}}
    docs = [{'text_sha256': 'doc', 'text': QUOTE, 'url': 'https://example.org/a',
             'published_at': '2026-10-01'}]
    def embed(texts, kind='passage'):
        return np.array([[1., 0.] for _ in texts])
    f = calculate([c], 'Edge', docs, '2026-09-26', embed)[0]
    assert f['semantic_relevance'] == 1
    assert f['publication_growth'] == np.log(2)
    assert f['document_count'] == 0 and f['verified_quote_share'] == 0
    assert f['semantic_novelty'] is None and f['organization_count'] is None
    assert f['newest_source_age_months'] is None


def test_batch_local_ids_survive_partial_cache_and_more_than_four_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.review_panel.RUNS_DIR', tmp_path)
    pool = [{'name_ru': f'Сжатие {i}', 'mechanism': 'Метод', 'document_sha256': 'doc',
             'source_url': 'https://example.org/a', 'evidence': [{'quote': QUOTE}]} for i in range(11)]
    class LocalIds(Client):
        def complete(self, system, payload):
            assert [c['id'] for c in payload['candidates']] == list(range(len(payload['candidates'])))
            return super().complete(system, payload)
    clients = {name: LocalIds(name, 1) for name in ('a', 'b', 'c')}
    result = review(pool[:3], 'Edge', None, tmp_path/'partial', {'doc': QUOTE}, clients)
    result = review(pool, 'Edge', None, tmp_path/'whole', {'doc': QUOTE}, clients)
    assert all(r['label'] == 1 for r in result)
    assert all(client.calls == 3 for client in clients.values())  # 3 cached + 4 + 4

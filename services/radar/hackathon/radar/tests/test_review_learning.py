import json
from types import SimpleNamespace

import pytest

from radar.review_agents import review
from radar.learning_rank import features, train, apply, FEATURES, VERSION
from radar.rank import Signal


QUOTE = 'The prototype evaluates a new hardware isolation mechanism.'


class FakeLLM:
    s = SimpleNamespace(model_uri='test-model')
    def __init__(self, quote=QUOTE):
        self.quote = quote
        self.calls = 0
    def complete(self, system, payload):
        self.calls += 1
        return json.dumps({'rows': [{'id': c['id'], 'verdict': 'pass', 'reason': 'Есть цитата',
                                    'quote': self.quote, 'evidence_index': 0}
                                   for c in payload['candidates']]}), 0, 0


def candidate():
    return {'name_ru': 'Изоляция', 'mechanism': 'Новая изоляция', 'document_sha256': 'doc',
            'source_url': 'https://example.org/a', 'evidence': [{'quote': QUOTE}],
            'organizations': ['Example', 'Example Inc.']}


def test_reviews_require_original_document_and_quote(tmp_path):
    llm = FakeLLM()
    row = review([candidate()], 'Аппаратура', llm, tmp_path, {'doc': QUOTE})[0]
    assert row['status'] == 'passed' and row['label'] == 2
    assert llm.calls == 3
    assert review([candidate()], 'Аппаратура', llm, tmp_path, {})[0]['label'] is None
    assert llm.calls == 3  # cache does not bypass original-source verification
    row = review([candidate()], 'Другая тема', FakeLLM('Invented quotation absent from source.'), tmp_path, {'doc': QUOTE})[0]
    assert row['status'] == 'needs_review' and row['label'] is None


def test_unknown_measurements_and_no_label_leakage(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.learning_rank.calculate', lambda pool, *args: [dict.fromkeys(FEATURES, None) for c in pool])
    c = candidate()
    f = features(c, Signal('', status='error'))
    assert f['publication_count'] is None and f['recent_share'] is None
    assert f['organization_count'] == 1
    assert f['source_concentration'] == 1
    c['_agent_review'] = {'label': 2}
    assert features(c, Signal('', status='error')) == f
    pairs = [(Signal('', status='error'), c)]
    apply(pairs, tmp_path, 'test')
    assert c['_ranking']['method'] == 'rules'


def test_training_rejects_insufficient_real_labels(tmp_path):
    path = tmp_path / 'empty.json'
    path.write_text(json.dumps({'rows': []}))
    with pytest.raises(ValueError, match='минимум 6'):
        train([path], tmp_path / 'model')


def test_training_and_prediction_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.learning_rank.calculate', lambda pool, *args: [dict.fromkeys(FEATURES, 1) for c in pool])
    # Искусственные данные проверяют программный путь, не качество продукта.
    rows = []
    for group in range(6):
        for i in range(15):
            rows.append({'id': f'{group}-{i}', 'run': f'2026100{group+1}',
                         'topic': f'topic{group}', 'feature_version': VERSION,
                         'features': dict.fromkeys(FEATURES, i), 'label': 2 if i > 7 else 0,
                         'label_source': 'ai', 'baseline_score': 15-i})
    path = tmp_path / 'data.json'
    path.write_text(json.dumps({'rows': rows}))
    dest = tmp_path / 'model'
    metadata = train([path], dest)
    assert metadata['evaluation_passed'] and not metadata['approved'] and metadata['train_rows'] == 60
    assert metadata['label_source'] == 'ai'
    assert len(metadata['split']['test_members']) == 30
    # Simulate a separate explicit release decision, not automatic training approval.
    metadata['approved'] = True
    (dest / 'metadata.json').write_text(json.dumps(metadata))
    monkeypatch.setenv('RADAR_RANK_MODEL_DIR', str(dest))
    c = candidate()
    apply([(Signal('term', total=20, recent=5, age_months=6), c)], tmp_path, 'test')
    assert c['_ranking']['method'] == 'LightGBM'


def test_training_rejects_conflicting_duplicate_rows(tmp_path):
    base = {'id': 'a', 'run': 'r', 'topic': 't', 'feature_version': VERSION,
            'features': dict.fromkeys(FEATURES, 1), 'label': 1, 'label_source': 'ai'}
    path = tmp_path / 'data.json'
    path.write_text(json.dumps({'rows': [base, {**base, 'label': 0}]}))
    with pytest.raises(ValueError, match='Противоречивые'):
        train([path], tmp_path / 'model')


def test_apply_protects_rules_and_logs_the_protected_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr('radar.learning_rank.calculate', lambda pool, *args:
                        [dict.fromkeys(FEATURES, None) for _ in pool])
    a, b = candidate(), candidate()
    a['_assessment'] = {'domain': 'yes', 'stage': 'early', 'quote': QUOTE}
    b['_assessment'] = {'domain': 'yes', 'stage': 'unknown', 'quote': QUOTE}
    pairs = [(Signal('b', score=10000), b), (Signal('a', score=-10000), a)]
    rows = apply(pairs, tmp_path, 'test')
    assert pairs[0][1] is a
    assert [r['baseline_score'] for r in rows] == [1, 2]
    assert rows[0]['ranking_policy_version'] == 'protected-ranking/1'

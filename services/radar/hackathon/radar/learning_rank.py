"""Девять наблюдаемых признаков и обучение LightGBM по группам запросов."""
import argparse
import hashlib
import json
import math
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from .config import RUNS_DIR
from .ledger import _atomic_write

from .rank_features import VERSION, FEATURES, calculate
from .ranking_policy import VERSION as POLICY_VERSION, bucket, sort_pairs


def model_version():
    path = Path(os.environ.get('RADAR_RANK_MODEL_DIR', str(RUNS_DIR / 'rank-model')))
    try:
        return hashlib.sha256((path / 'metadata.json').read_bytes()).hexdigest()[:12]
    except OSError:
        return 'rules'


def features(c, sig):
    urls = set([c.get('source_url', '')] + list(c.get('merged_sources') or []) +
               [e.get('source_url') or c.get('source_url', '') for e in c.get('evidence') or []])
    urls.discard('')
    domains = Counter(urlparse(u).hostname for u in urls if urlparse(u).hostname)
    n = sum(domains.values())
    measured = sig.status == 'ok'
    age = sig.age_months if measured else None
    from .corroborate import normalize_org
    orgs = {normalize_org(str(o)) for o in c.get('organizations') or []} - {''}
    return dict(zip(['publication_count', 'recent_share', 'age_months', 'novelty',
                    'organization_count', 'source_concentration', 'source_count',
                    'quote_count', 'domain_count'], [
        sig.total if measured else None,
        sig.recent / sig.total if measured and sig.total > 0 else None,
        age, max(0, 1 - age / 48) if age is not None else None,
        len(orgs), sum((v/n)**2 for v in domains.values()) if n else None,
        len(urls), len({e.get('quote') for e in c.get('evidence') or [] if e.get('quote')}),
        len(domains)]))


def matrix(rows):
    import numpy as np
    return np.array([[r['features'].get(k) if r['features'].get(k) is not None else math.nan
                      for k in FEATURES] for r in rows], dtype=float)


def apply(pairs, run, topic):
    """Сохраняем признаки до проверок. Не включаем ответы агентов в признаки."""
    rows = []
    documents = [json.loads(line) for line in (run / 'documents.jsonl').read_text().splitlines()
                 if line.strip()] if (run / 'documents.jsonl').exists() else []
    cutoff = datetime.now(timezone.utc).date().isoformat()
    from .research_features import enrich_from_store
    enrich_from_store([c for _, c in pairs], documents, cutoff,
                      Path(os.environ.get('RADAR_RESEARCH_STORE', str(RUNS_DIR / 'research-features'))), topic=topic)
    calculated = calculate([c for _, c in pairs], topic, documents, cutoff)
    from .quality_audit import audit_candidates
    audit = audit_candidates([c for _, c in pairs], documents, cutoff)
    _atomic_write(run / 'quality-audit.json', {'cutoff': cutoff, 'candidates': audit,
                                             'note': 'Флаги требуют разбора, но не являются отрицательными метками.'})
    observed_at = datetime.now(timezone.utc).isoformat()
    for position, (sig, c) in enumerate(pairs):
        identity = ' '.join((c.get('name_orig') or c.get('name_ru') or '').lower().split())
        row = {'id': hashlib.sha256(identity.encode()).hexdigest(), 'topic': topic,
               'run': run.name, 'feature_version': VERSION, 'features': calculated[position],
               'baseline_score': len(pairs) - position, 'rule_score': sig.score,
               'baseline_kind': 'production',
               'mechanism_text': (c.get('name_ru') or '') + ' ' + (c.get('mechanism') or ''),
               'source_urls': sorted({e.get('source_url') or c.get('source_url', '')
                                      for e in c.get('evidence') or []} - {''}),
               'observed_at': observed_at, 'label': None, 'label_source': None}
        row['quality_flags'] = audit[position]['flags']
        rows.append(row)
        c['_ranking'] = {'method': 'rules', 'features': row['features'], 'version': VERSION}
        c['_quality_flags'] = row['quality_flags']
        c['_ranking'].update(policy_version=POLICY_VERSION, protected_bucket=bucket(c))
        row['ranking_policy_version'] = POLICY_VERSION
    rule_order = sort_pairs(list(pairs))
    baseline = {id(c): len(rule_order)-i for i, (_, c) in enumerate(rule_order)}
    for row, (_, c) in zip(rows, pairs):
        row['baseline_score'] = baseline[id(c)]
    model_dir = Path(os.environ.get('RADAR_RANK_MODEL_DIR', str(RUNS_DIR / 'rank-model')))
    try:
        metadata = json.loads((model_dir / 'metadata.json').read_text())
        if metadata.get('feature_version') != VERSION or metadata.get('features') != FEATURES:
            raise ValueError('Несовместимые признаки')
        if not metadata.get('approved'):
            raise ValueError('Модель ещё не прошла проверку')
        if metadata.get('ranking_policy_version') != POLICY_VERSION:
            raise ValueError('Модель не проверена с защищённым порядком')
        import lightgbm as lgb
        try:
            model = lgb.Booster(model_file=str(model_dir / 'model.txt'))
            predictions = model.predict(matrix(rows)) if rows else []
        except lgb.basic.LightGBMError:
            predictions = None
        if predictions is None or not all(math.isfinite(float(s)) for s in predictions):
            raise ValueError('Повреждённая модель')
        for (_, c), score in zip(pairs, predictions):
            c['_ranking'].update(method='LightGBM', score=float(score),
                                 label_source=metadata['label_source'])
        sort_pairs(pairs)
    except (OSError, ValueError, ImportError, KeyError):
        pass
    sort_pairs(pairs)
    _atomic_write(run / 'ranking-dataset.json', {'version': VERSION, 'rows': rows})
    return rows


def train(paths, destination):
    import lightgbm as lgb
    import numpy as np
    from sklearn.metrics import ndcg_score
    rows = []
    all_rows = []
    seen_rows = {}
    for path in paths:
        data = json.loads(Path(path).read_text())
        for r in data['rows']:
            if r.get('feature_version') != VERSION:
                continue
            identity = (r['run'], r['topic'], r['id'])
            if identity in seen_rows:
                if seen_rows[identity] != r:
                    raise ValueError('Противоречивые копии обучающей строки: '+str(identity))
                continue
            seen_rows[identity] = r
            all_rows.append(r)
            if (r.get('feature_version') == VERSION and type(r.get('label')) is int
                    and 0 <= r['label'] <= 2 and r.get('label_source') in ('ai', 'ai_panel', 'human')):
                rows.append(r)
    groups = sorted({r['run'] for r in rows})
    if len(groups) < 6:
        raise ValueError('Нужно минимум 6 размеченных прогонов: 4 для обучения и 2 для проверки.')
    test_groups = set(groups[-max(2, len(groups)//3):])
    test = [r for r in rows if r['run'] in test_groups]
    test_ids = {r['id'] for r in test}
    test_topics = {r['topic'].strip().casefold() for r in test}
    import re
    def canonical_url(url):
        return re.sub(r'v\d+$', '', str(url).lower().rstrip('/')).replace('http://', 'https://')
    test_urls = {canonical_url(u) for r in test for u in r.get('source_urls', [])}
    train_rows = [r for r in rows if r['run'] not in test_groups and r['id'] not in test_ids
                  and r['topic'].strip().casefold() not in test_topics
                  and not test_urls.intersection(canonical_url(u) for u in r.get('source_urls', []))]
    if train_rows and test and all(r.get('mechanism_text') for r in train_rows + test):
        from .vectors import embed
        similarities = embed([r['mechanism_text'] for r in train_rows]) @ embed([r['mechanism_text'] for r in test]).T
        train_rows = [r for r, similarity in zip(train_rows, similarities) if float(similarity.max()) < 0.93]
    # Повторные прогоны одной темы не дают ей дополнительного веса.
    seen = set()
    train_rows = [r for r in train_rows if not ((r['topic'], r['id']) in seen or seen.add((r['topic'], r['id'])))]
    train_rows.sort(key=lambda r: (r['run'], r['topic'], r['id']))
    sizes = Counter((r['run'], r['topic']) for r in train_rows)
    if len(train_rows) < 40 or len(sizes) < 4 or len({r['label'] for r in train_rows}) < 2:
        raise ValueError('Недостаточно разнообразных данных: нужны 40 примеров и 4 группы после удаления повторов.')
    model = lgb.LGBMRanker(objective='lambdarank', n_estimators=60, num_leaves=7,
                          min_child_samples=5, learning_rate=0.05, random_state=42,
                          n_jobs=2, verbosity=-1)
    model.fit(matrix(train_rows), [r['label'] for r in train_rows], group=list(sizes.values()),
              feature_name=FEATURES)
    scores = model.predict(matrix(test))
    metrics = []
    for group in sorted({(r['run'], r['topic']) for r in test}):
        ids = [i for i, r in enumerate(test) if (r['run'], r['topic']) == group]
        if len(ids) < 2 or len({test[i]['label'] for i in ids}) < 2:
            continue
        y = [[test[i]['label'] for i in ids]]
        k = min(15, len(ids))
        ranked_model = sorted(ids, key=lambda i: (-scores[i], test[i]['id']))[:k]
        ranked_base = sorted(ids, key=lambda i: (-test[i]['baseline_score'], test[i]['id']))[:k]
        small_k = min(3, len(ids))
        metrics.append({'group': group, 'candidates': len(ids),
                        'model': ndcg_score(y, [[scores[i] for i in ids]], k=15),
                        'baseline': ndcg_score(y, [[test[i]['baseline_score'] for i in ids]], k=15),
                        'precision_model': sum(test[i]['label'] >= 1 for i in ranked_model) / k,
                        'precision_baseline': sum(test[i]['label'] >= 1 for i in ranked_base) / k,
                        'precision_at3_model': sum(test[i]['label'] >= 1 for i in ranked_model[:small_k]) / small_k,
                        'precision_at3_baseline': sum(test[i]['label'] >= 1 for i in ranked_base[:small_k]) / small_k,
                        'ndcg_at3_model': ndcg_score(y, [[scores[i] for i in ids]], k=3),
                        'ndcg_at3_baseline': ndcg_score(y, [[test[i]['baseline_score'] for i in ids]], k=3)})
    if len(metrics) < 2:
        raise ValueError('Для проверки нужны две группы с различающимися оценками.')
    improvement = float(np.mean([m['model'] - m['baseline'] for m in metrics]))
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    model.booster_.save_model(str(destination / 'model.txt'))
    representative = all(r.get('baseline_kind', 'production') == 'production' for r in rows)
    passed = improvement > 0 and np.mean([m['precision_model']-m['precision_baseline'] for m in metrics]) >= 0
    blockers = ['Нужно отдельное решение о включении модели; обучение само по себе не даёт разрешения.']
    if not representative:
        blockers.append('Историческая база не воспроизводит полную рабочую выдачу.')
    if any(m['candidates'] <= 15 for m in metrics):
        blockers.append('В проверочных группах не более 15 примеров: отбор TOP-15 не проверен.')
    if sum(r['run'] in test_groups for r in all_rows) != len(test):
        blockers.append('Часть проверочного пула не размечена: метрика считает только оценённое подмножество.')
    if not passed:
        blockers.append('Модель не прошла предварительное сравнение с правилами.')
    metadata = {'feature_version': VERSION, 'features': FEATURES, 'ranking_policy_version': POLICY_VERSION, 'label_source':
                'ai' if any(r['label_source'] != 'human' for r in rows) else 'human',
                'train_rows': len(train_rows), 'test_rows': len(test), 'metrics': metrics,
                'ndcg_improvement': improvement, 'evaluation_passed': bool(passed),
                'approved': False, 'release_blockers': blockers,
                'split': {'method': 'sorted_run_ids_not_chronological', 'test_groups': sorted(test_groups),
                          'train_members': [{'run': r['run'], 'id': r['id']} for r in train_rows],
                          'test_members': [{'run': r['run'], 'id': r['id']} for r in test]},
                'dataset_rows': len(all_rows), 'labeled_rows': len(rows),
                'feature_observations': {k: sum(r['features'].get(k) is not None for r in train_rows) for k in FEATURES},
                'feature_importance': dict(zip(FEATURES, [int(v) for v in model.feature_importances_])),
                'note': 'Предварительная проверка порядка выдачи. Не подтверждает продуктовую метрику.'}
    _atomic_write(destination / 'metadata.json', metadata)
    return metadata


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--dataset', action='append', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    print(json.dumps(train(args.dataset, args.output), ensure_ascii=False, indent=2))

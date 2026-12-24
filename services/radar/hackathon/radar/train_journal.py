"""Воспроизводимый опыт по сохранённому поисковому журналу, без новых поисковых вызовов."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .config import DocumentSnapshot, Settings
from .extract import YandexLLM, extract
from .ledger import _atomic_write, LimitReached
from .rank import Signal, evidence_score
from .rank_features import calculate, VERSION
from .review_panel import review
from .learning_rank import train


def prepare(journal, output):
    """Названия эталона служат запросами; его оценки не передаются моделям."""
    root = Path(journal)
    live = json.loads((root / 'live_run.json').read_text())
    arxiv = json.loads((root / 'source-comparison/runs/arxiv.json').read_text())
    queries = {r['signal_id']: r for r in arxiv['records']}
    live_by_id = {s['id']: s for s in live['signals']}
    groups = []
    cutoff = live['run_at_utc'][:10]
    for number, record in queries.items():
        hits = list(record.get('hits') or [])
        hits += live_by_id.get(number, {}).get('sources', {}).get('openalex', {}).get('hits', [])
        docs, urls = [], set()
        for h in hits:
            url = h.get('url') or h.get('doi') or ''
            abstract = h.get('description') or h.get('abstract') or ''
            published = (h.get('published') or h.get('date') or '')[:10]
            if not url or url in urls or len(abstract) < 120 or (published and published > cutoff):
                continue
            urls.add(url)
            text = str(h.get('title', '')) + '\n' + abstract
            digest = hashlib.sha256(text.encode()).hexdigest()
            docs.append(DocumentSnapshot(url=url, final_url=url, title=h.get('title', ''),
                        text=text, text_sha256=digest, published_at=published or None,
                        retrieved_at=live['run_at_utc']).model_dump())
        if docs:
            groups.append({'number': number, 'topic': record['technology'], 'area': record['area'],
                           'cutoff': cutoff, 'documents': docs[:10]})
    _atomic_write(output / 'journal-import.json', {'groups': groups, 'source': str(root),
                  'note': 'Сохранённые аннотации. Не полные статьи. Метки эталона не импортированы.'})
    return groups


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--journal', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--train-local', action='store_true', help='Explicit legacy option; default exports data for server 2')
    args = ap.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    groups = prepare(args.journal, out)
    llm = YandexLLM(Settings(), max_tokens=2200)
    datasets = []
    print(json.dumps({'groups': len(groups), 'documents': sum(len(g['documents']) for g in groups)}), flush=True)
    for group in groups:
        run = out / f"journal-{group['number']:03d}"
        run.mkdir(exist_ok=True)
        pool = []
        for doc_data in group['documents']:
            doc = DocumentSnapshot(**doc_data)
            saved = run / (doc.text_sha256 + '.extraction.json')
            if saved.exists():
                candidates = json.loads(saved.read_text())['candidates']
            else:
                try:
                    extraction = extract(doc, llm, group['cutoff'], 'paper', queries=[group['topic']])
                except LimitReached:
                    print('budget_exhausted', flush=True)
                    return
                except Exception as exc:
                    print(json.dumps({'document': doc.text_sha256, 'error_type': type(exc).__name__}), flush=True)
                    continue
                candidates = [c.model_dump() for c in extraction.candidates]
                _atomic_write(saved, {'candidates': candidates})
            pool.extend(candidates[:2])
        # Тот же механизм не должен встречаться дважды внутри одной группы.
        from .extract import merge_candidates
        from .config import Candidate
        pool = [c.model_dump() for c in merge_candidates([Candidate(**c) for c in pool])]
        _atomic_write(run / 'pool.json', {'candidates': pool, 'documents': group['documents']})
        if not pool:
            continue
        values = calculate(pool, group['topic'], group['documents'], group['cutoff'])
        texts = {d['text_sha256']: d['text'] for d in group['documents']}
        reviews = review(pool, group['topic'], llm, run, texts,
                         documents=group['documents'], cutoff=group['cutoff'])
        rows = []
        for c, f, judgement in zip(pool, values, reviews):
            identity = ' '.join((c.get('name_orig') or c['name_ru']).lower().split())
            rows.append({'id': hashlib.sha256(identity.encode()).hexdigest(),
                         'source_urls': sorted({e.get('source_url') or c['source_url'] for e in c['evidence']}),
                         'mechanism_text': c['name_ru'] + ' ' + c['mechanism'],
                         'topic': group['topic'], 'run': run.name, 'area': group['area'],
                         'feature_version': VERSION, 'features': f, 'label': judgement['label'],
                         'label_source': 'ai_panel', 'baseline_score': evidence_score(c, 0, Signal('')),
                         'baseline_kind': 'evidence_rules_without_enrichment',
                         'review': judgement, 'observed_at': group['cutoff']})
        path = run / 'ranking-dataset.json'
        _atomic_write(path, {'version': VERSION, 'rows': rows})
        datasets.append(str(path))
        print(json.dumps({'group': group['number'], 'candidates': len(rows),
                          'labels': dict(Counter(str(r['label']) for r in rows)),
                          'spent_rub': round(llm.spent_rub, 3)}, ensure_ascii=False), flush=True)
    if not args.train_local:
        report = {'status': 'ready_for_training_server', 'datasets': datasets,
                  'spent_this_run_rub': round(llm.spent_rub, 4),
                  'note': 'Обучение выполнять отдельным сценарием на выделенном сервере. Модель на веб-сервере не обучалась.'}
        _atomic_write(out / 'experiment-report.json', report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
        return
    try:
        report = train(datasets, out / 'model')
    except ValueError as exc:
        report = {'approved': False, 'reason': str(exc)}
    # Журнал не воспроизводит полную текущую выдачу: автоматическая активация запрещена.
    report['production_approved'] = False
    report['baseline_scope'] = 'правила оценки доказательств без поискового обогащения'
    report['spent_this_run_rub'] = round(llm.spent_rub, 4)
    report['cost_note'] = 'Стоимость только этого запуска. Общие расходы сохраняет ledger.json; повтор из кеша бесплатен.'
    _atomic_write(out / 'experiment-report.json', report)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()

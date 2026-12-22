"""Один расчёт признаков для обучения и выдачи. Только наблюдаемые данные."""
import math
from collections import Counter
from datetime import date
from urllib.parse import urlparse

FEATURES = ['semantic_relevance', 'publication_growth', 'semantic_novelty',
            'organization_count', 'organization_concentration', 'source_domains',
            'verified_quote_share', 'newest_source_age_months', 'document_count']
VERSION = 'ranking-features/5-topic-novelty'


def publication_growth(measurement, cutoff):
    if (measurement.get('complete') is not True or measurement.get('cutoff') != cutoff[:10]
            or measurement.get('window_days') != 365):
        return None
    previous, recent = measurement.get('previous'), measurement.get('recent')
    if (type(previous) is not int or type(recent) is not int or min(previous, recent) < 0
            or previous + recent == 0):
        # No matches may mean a poor query, not a measured stable technology.
        return None
    return math.log((recent + 1) / (previous + 1))


def calculate(pool, topic, documents, cutoff, embedder=None):
    from .vectors import embed, candidate_text
    from .corroborate import normalize_org
    embedder = embedder or embed
    if not pool:
        return []
    texts = [candidate_text(c) for c in pool]
    vectors = embedder(texts)
    query = embedder([topic], 'query')[0]
    as_of = date.fromisoformat(cutoff[:10])
    docs = {d['text_sha256']: d for d in documents if d.get('text_sha256')}
    result = []
    for i, c in enumerate(pool):
        evs = c.get('evidence') or []
        linked = [e for e in evs if (e.get('document_sha256') or c.get('document_sha256')) in docs
                  and (e.get('source_url') or c.get('source_url')) in
                  (docs[e.get('document_sha256') or c.get('document_sha256')].get('url'),
                   docs[e.get('document_sha256') or c.get('document_sha256')].get('final_url'))]
        keys = {e.get('document_sha256') or c.get('document_sha256') for e in linked}
        own = [docs[k] for k in keys if k in docs]
        # Не используем документы, опубликованные после среза.
        own = [d for d in own if not d.get('published_at') or d['published_at'][:10] <= cutoff[:10]]
        valid_keys = {d['text_sha256'] for d in own}
        verified = sum(bool(e.get('quote')) and
                       (e.get('document_sha256') or c.get('document_sha256')) in valid_keys and
                       e['quote'] in docs[e.get('document_sha256') or c.get('document_sha256')].get('text', '')
                       for e in linked)
        ages = []
        for d in own:
            try:
                ages.append((as_of - date.fromisoformat(d['published_at'][:10])).days / 30.4375)
            except (KeyError, TypeError, ValueError):
                pass
        original_text = '\n'.join(d.get('text', '') for d in own).casefold()
        orgs = {normalize_org(str(o)) for o in c.get('organizations') or []
                if str(o).casefold() in original_text} - {''}
        trusted_org_sources = ('openalex_authorships', 'crossref_author_affiliation')
        orgs.update(normalize_org(str(o)) for d in own if d.get('organization_source') in trusted_org_sources
                    for o in d.get('organizations') or [])
        orgs.discard('')
        # Доли организаций считаем только при наличии привязки к документам.
        org_counts = Counter()
        for d in own:
            if d.get('organization_source') not in trusted_org_sources:
                continue
            for org in {normalize_org(str(o)) for o in d.get('organizations') or []} - {''}:
                org_counts[org] += 1
        n = sum(org_counts.values())
        measurement = c.get('publication_measurement') or {}
        growth = publication_growth(measurement, cutoff)
        domains = {urlparse(d.get('final_url') or d.get('url') or '').hostname for d in own} - {None}
        # Новизна требует отдельного исторического корпуса: соседей текущего пула не подставляем.
        novelty = c.get('historical_novelty')
        if (not isinstance(novelty, dict) or novelty.get('cutoff') != cutoff[:10]
                or not novelty.get('corpus_sha256') or novelty.get('corpus_size', 0) < 20
                or novelty.get('model') != 'intfloat/multilingual-e5-small'
                or novelty.get('scope') != 'topic_matched_historical_corpus'
                or novelty.get('method') != 'topic-top3/1'
                or novelty.get('topic_key') != ' '.join(topic.casefold().split())
                or len(novelty.get('nearest_documents') or []) != 3
                or keys.intersection(novelty.get('nearest_documents') or [])
                or novelty.get('nearest_document_sha256') in keys):
            novelty = None
        else:
            novelty = novelty.get('distance')
            if type(novelty) not in (int, float) or not math.isfinite(novelty) or not 0 <= novelty <= 2:
                novelty = None
        result.append(dict(zip(FEATURES, [float(vectors[i] @ query), growth, novelty,
                      len(orgs) if orgs else None,
                      sum((v/n)**2 for v in org_counts.values()) if n else None,
                      len(domains), verified / len(evs) if evs else 0.0,
                      min(ages) if ages else None, len(own)])))
    return result

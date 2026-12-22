"""Observed scientific metadata and a fixed historical corpus; no Yandex/LLM calls."""
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

from .ledger import _atomic_write
from .source_dates import valid

VERSION = 'research-features/1'


def affiliations(work):
    return sorted({i['display_name'].strip() for a in work.get('authorships') or []
                   for i in a.get('institutions') or [] if i.get('display_name')})


def doi_of(url):
    parsed = urlparse(url or '')
    value = unquote(parsed.path.lstrip('/'))
    return value if parsed.hostname in ('doi.org', 'dx.doi.org') and re.match(r'^10\.\d{4,9}/\S+$', value) else None


class ResearchMetadata:
    """Unauthenticated public endpoints, bounded requests and reusable raw responses."""
    def __init__(self, cache: Path, max_calls=350, offline=False):
        self.cache = Path(cache)
        self.max_calls = max_calls
        self.offline = offline
        self.calls = 0
        self.cache_hits = 0
        self.errors = []
        self.blocked = False
        self.last_call = 0.0
        self.client = httpx.Client(timeout=25, headers={'User-Agent': 'TechTrendSearcher-research/1'})

    def close(self):
        self.client.close()

    def get(self, url, params=None):
        params = params or {}
        digest = hashlib.sha256(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
        path = self.cache / (digest + '.json')
        if path.exists():
            saved = json.loads(path.read_text())
            self.cache_hits += 1
            return saved['data'], saved['retrieved_at']
        if self.offline or self.blocked or self.calls >= self.max_calls:
            return None, None
        wait = .25 - (time.monotonic()-self.last_call)
        if wait > 0:
            time.sleep(wait)
        self.calls += 1
        try:
            response = self.client.get(url, params=params)
            self.last_call = time.monotonic()
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            self.errors.append({'provider': urlparse(url).hostname, 'status': status,
                                'type': type(exc).__name__,
                                'retry_after': getattr(getattr(exc, 'response', None), 'headers', {}).get('Retry-After')})
            if status in (401, 403, 429):
                self.blocked = True
            return None, None
        when = datetime.now(timezone.utc).isoformat()
        _atomic_write(path, {'url': url, 'params': params, 'data': data, 'retrieved_at': when})
        return data, when

    def document(self, doc):
        result = dict(doc)
        doi = doi_of(doc.get('url')) or doi_of(doc.get('final_url'))
        params = {'per-page': 3, 'select': 'id,doi,title,publication_date,authorships'}
        if doi:
            params['filter'] = 'doi:https://doi.org/' + doi
        elif doc.get('title'):
            params['filter'] = 'title.search:' + re.sub(r'[,:"]', ' ', doc['title'])[:180]
        else:
            return result
        payload, when = self.get('https://api.openalex.org/works', params)
        matches = []
        for work in (payload or {}).get('results') or []:
            match = doi and str(work.get('doi') or '').casefold().rstrip('/') == ('https://doi.org/'+doi).casefold()
            if not doi:
                normalize = lambda s: ' '.join(re.findall(r'\w+', str(s or '').casefold()))
                match = SequenceMatcher(None, normalize(work.get('title')), normalize(doc.get('title'))).ratio() >= .96
            if match:
                matches.append(work)
        if len(matches) == 1:
            work = matches[0]
            result.update(organizations=affiliations(work), organization_source='openalex_authorships',
                          research_metadata={'provider': 'openalex', 'work_id': work.get('id'),
                                             'retrieved_at': when, 'match': 'doi' if doi else 'strict_title'})
            if not valid(result.get('published_at')) and valid(work.get('publication_date')):
                result.update(published_at=work['publication_date'], publication_date_source='openalex_publication_metadata')
        if doi and (not result.get('organizations') or not valid(result.get('published_at'))):
            payload, when = self.get('https://api.crossref.org/works/' + doi)
            work = (payload or {}).get('message') or {}
            orgs = sorted({a['name'].strip() for author in work.get('author') or []
                           for a in author.get('affiliation') or [] if a.get('name')})
            if orgs and not result.get('organizations'):
                result.update(organizations=orgs, organization_source='crossref_author_affiliation',
                              research_metadata={'provider': 'crossref', 'doi': doi, 'retrieved_at': when, 'match': 'doi'})
            if not valid(result.get('published_at')):
                dates = []
                for key in ('published-online', 'published-print', 'published'):
                    parts = (work.get(key) or {}).get('date-parts') or []
                    if parts and parts[0]:
                        value = '-'.join([str(parts[0][0])] + [f'{p:02d}' for p in parts[0][1:3]])
                        if valid(value):
                            dates.append(value)
                if dates:
                    result.update(published_at=min(dates), publication_date_source='crossref_publication_metadata')
        return result

    def publication_counts(self, term, cutoff):
        query = ' '.join(re.findall(r'[A-Za-z0-9-]+', term or ''))[:120]
        if len(query.split()) < 2:
            return None
        end = date.fromisoformat(cutoff[:10])
        windows = {'previous': (end-timedelta(days=729), end-timedelta(days=365)),
                   'recent': (end-timedelta(days=364), end)}
        measured = {}
        snapshots = []
        for name, (lo, hi) in windows.items():
            params = {'filter': f'title_and_abstract.search:"{query}",from_publication_date:{lo},to_publication_date:{hi}',
                      'per-page': 1, 'select': 'id'}
            payload, when = self.get('https://api.openalex.org/works', params)
            count = ((payload or {}).get('meta') or {}).get('count')
            if type(count) is not int or count < 0:
                return None
            measured[name] = count
            snapshots.append(when)
        return {'complete': True, 'window_days': 365, 'cutoff': cutoff[:10], **measured,
                'query': query, 'provider': 'openalex', 'scope': 'literal_phrase_title_and_abstract',
                'observed_at': max(snapshots),
                'retrospective': max(snapshots)[:10] > cutoff[:10],
                'note': 'Полные счётчики для данного запроса в базе, не перепись всех релевантных публикаций.'}


def historical_novelty(pool, corpus, cutoff, embedder=None, topic=''):
    """Distance to three closest works in a frozen, topic-specific historical pool.

    Missing coverage means unknown, not high novelty. No grades or model answers
    enter this calculation. The coverage floor is fixed from corpus/query scores.
    """
    import numpy as np
    from .vectors import embed, candidate_text
    embedder = embedder or embed
    topic_key = ' '.join(topic.casefold().split())
    if not topic_key or topic_key not in corpus.get('topics', {}):
        return [None] * len(pool)
    eligible = [d for d in corpus['documents'] if d.get('topic_key') == topic_key
                and valid(d.get('published_at'))
                and d['published_at'][:10] < corpus['published_before']
                and d['published_at'][:10] < cutoff[:10]
                and valid(str(d.get('retrieved_at') or '')[:10])
                and d['retrieved_at'][:10] <= cutoff[:10]]
    # Duplicated copies must not create artificial corpus coverage.
    unique = {}
    for d in eligible:
        unique.setdefault(canonical_source(d.get('doi') or d.get('url') or d['text_sha256']), d)
    eligible = list(unique.values())
    digest = hashlib.sha256(json.dumps(corpus, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if len(eligible) < 20:
        return [None] * len(pool)
    vectors = embedder([d.get('title', '') + ' ' + d['text'] for d in eligible])
    candidates = embedder([candidate_text(c) for c in pool])
    query = embedder([topic], 'query')[0]
    floor = float(np.quantile(vectors @ query, .1))
    results = []
    for c, vector in zip(pool, candidates):
        own = {e.get('document_sha256') or c.get('document_sha256') for e in c.get('evidence') or []}
        own.add(c.get('document_sha256'))
        urls = {canonical_source(u) for u in [c.get('source_url'), *c.get('merged_sources', []),
                *(e.get('source_url') for e in c.get('evidence') or [])] if u}
        ids = [i for i, d in enumerate(eligible) if d['text_sha256'] not in own
               and not urls.intersection(canonical_source(d.get(k)) for k in ('url', 'final_url', 'doi') if d.get(k))]
        query_similarity = float(vector @ query)
        if len(ids) < 20 or query_similarity < floor:
            results.append(None)
            continue
        similarities = vectors[ids] @ vector
        neighbors = np.argsort(-similarities, kind='stable')[:3]
        best = ids[int(neighbors[0])]
        results.append({'distance': max(0., min(2., 1.-float(similarities[neighbors].mean()))),
                        'cutoff': cutoff[:10], 'corpus_sha256': digest, 'corpus_size': len(ids),
                        'nearest_document_sha256': eligible[best]['text_sha256'],
                        'nearest_documents': [eligible[ids[int(j)]]['text_sha256'] for j in neighbors],
                        'scope': 'topic_matched_historical_corpus', 'method': 'topic-top3/1',
                        'topic_key': topic_key, 'query_similarity': query_similarity,
                        'coverage_floor': floor, 'model': 'intfloat/multilingual-e5-small'})
    return results


def canonical_source(url):
    value = re.sub(r'v\d+$', '', str(url or '').casefold().rstrip('/'))
    return value.replace('http://', 'https://').replace('arxiv.org/pdf/', 'arxiv.org/abs/')


def enrich_from_store(pool, documents, cutoff, store, topic=''):
    """Read measurements prepared by server 2. Never trigger external API calls."""
    store = Path(store)
    catalog = store / 'catalog.json'
    if catalog.exists():
        saved = json.loads(catalog.read_text())
        by_sha = {d['text_sha256']: d for d in saved.get('documents', [])}
        for doc in documents:
            extra = by_sha.get(doc.get('text_sha256'), {})
            if extra.get('text') != doc.get('text'):
                continue
            for key in ('organizations', 'organization_source', 'research_metadata'):
                if key in extra:
                    doc[key] = extra[key]
        measurements = {(m['query'].casefold(), m['cutoff']): m for m in saved.get('publication_measurements', [])}
        for candidate in pool:
            query = ' '.join(re.findall(r'[A-Za-z0-9-]+', candidate.get('name_orig') or ''))[:120]
            found = measurements.get((query.casefold(), cutoff[:10]))
            if found:
                candidate['publication_measurement'] = found
    corpus_path = store / 'historical-corpus.json'
    if corpus_path.exists() and pool:
        corpus = json.loads(corpus_path.read_text())
        for candidate, novelty in zip(pool, historical_novelty(pool, corpus, cutoff, topic=topic)):
            candidate['historical_novelty'] = novelty

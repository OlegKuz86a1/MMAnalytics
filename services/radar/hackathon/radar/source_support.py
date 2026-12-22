"""Repeated texts are not independent confirmations; no claim of owner independence."""
import re
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode

VERSION='source-support/1'


def canonical(url):
    p=urlsplit(str(url or ''))
    host=(p.hostname or '').casefold().removeprefix('www.')
    path=p.path.rstrip('/')
    if host=='arxiv.org':
        path=re.sub(r'v\d+$','',path.replace('/pdf/','/abs/').removesuffix('.pdf'))
    query=urlencode(sorted((k,v) for k,v in parse_qsl(p.query)
                           if not k.casefold().startswith('utm_') and k.casefold() not in ('fbclid','gclid')))
    return urlunsplit(('https',host,path,query,''))


def words(text):
    text=str(text or '').split('Научная работа, дата публикации')[0]
    return re.findall(r'\w+',text.casefold())


def same_content(a,b):
    if a['sha']==b['sha'] or a['url']==b['url']: return True
    if any(len(q.split())>=20 and q in b['quotes'] for q in a['quotes']): return True
    if min(len(a['tokens']),len(b['tokens']))<40: return False
    shingles=lambda ts:{tuple(ts[i:i+5]) for i in range(len(ts)-4)}
    aa,bb=shingles(a['tokens']),shingles(b['tokens'])
    return bool(aa and bb) and len(aa&bb)/len(aa|bb)>=.85


def summarize(candidates,documents):
    docs={d['text_sha256']:d for d in documents if d.get('text_sha256')}
    linked={}
    unverified=0
    for c in candidates:
        for e in c.get('evidence') or []:
            key=e.get('document_sha256') or c.get('document_sha256')
            d=docs.get(key,{})
            url=e.get('source_url') or c.get('source_url')
            quote=e.get('quote') or ''
            if not d or url not in (d.get('url'),d.get('final_url')) or not quote or quote not in d.get('text',''):
                unverified+=1
                continue
            entry=linked.setdefault((key,canonical(url)),{'sha':key,'url':canonical(url),
                    'tokens':words(d.get('text')),'quotes':set()})
            entry['quotes'].add(' '.join(words(quote)))
    groups=[]
    for d in sorted(linked.values(),key=lambda x:(x['url'],x['sha'])):
        found=next((g for g in groups if all(same_content(d,other) for other in g)),None)
        if found is None: groups.append([d])
        else: found.append(d)
    domains={urlsplit(d['url']).hostname for d in linked.values()}
    return {'version':VERSION,'verified_documents':len(linked),'distinct_domains':len(domains),
            'content_groups':len(groups),'cross_domain_support_upper_bound':min(len(groups),len(domains)),
            'unverified_evidence':unverified,'independence_verified':False,
            'groups':[[{'url':d['url'],'document_sha256':d['sha']} for d in g] for g in groups],
            'note':'Разные тексты и домены не доказывают независимость владельцев и первичных исследований.'}

from radar.source_support import summarize,canonical

TEXT=' '.join('word'+str(i) for i in range(80))


def candidate(sha,url,quote=TEXT):
    return {'document_sha256':sha,'source_url':url,'evidence':[{'quote':quote}]}


def test_reprints_on_different_domains_do_not_create_extra_confirmation():
    docs=[{'text_sha256':str(i),'url':url,'text':TEXT} for i,url in enumerate(['https://one.org/a','https://two.org/b'])]
    r=summarize([candidate(d['text_sha256'],d['url']) for d in docs],docs)
    assert r['verified_documents']==2 and r['content_groups']==1
    assert r['cross_domain_support_upper_bound']==1 and not r['independence_verified']


def test_different_documents_on_same_domain_are_not_independent_publishers():
    docs=[{'text_sha256':'a','url':'https://one.org/a','text':TEXT},
          {'text_sha256':'b','url':'https://one.org/b','text':TEXT.replace('word','different')}]
    r=summarize([candidate(d['text_sha256'],d['url'],d['text']) for d in docs],docs)
    assert r['content_groups']==2 and r['cross_domain_support_upper_bound']==1


def test_unbound_or_invented_quotes_do_not_count():
    d={'text_sha256':'a','url':'https://one.org/a','text':TEXT}
    r=summarize([candidate('a','https://wrong.org',TEXT),candidate('a',d['url'],'made up text')],[d])
    assert r['content_groups']==0 and r['unverified_evidence']==2


def test_tracking_urls_and_arxiv_versions_are_not_new_sources():
    assert canonical('http://arxiv.org/pdf/2401.12345v2.pdf')==canonical('https://arxiv.org/abs/2401.12345v9')
    assert canonical('https://example.org/a?utm_source=x#top')==canonical('http://www.example.org/a')


def test_near_copies_with_edited_footer_stay_one_group():
    a={'text_sha256':'a','url':'https://a.org','text':TEXT+' extra final words'}
    b={'text_sha256':'b','url':'https://b.org','text':TEXT+' edited final words'}
    r=summarize([candidate('a',a['url'],a['text']),candidate('b',b['url'],b['text'])],[a,b])
    assert r['content_groups']==1


def test_cluster_bonus_counts_verified_distinct_materials_not_domain_names():
    from radar.corroborate import cluster_by_term
    docs=[{'text_sha256':str(i),'url':url,'text':TEXT} for i,url in enumerate(['https://a.org','https://b.org'])]
    pool=[candidate(d['text_sha256'],d['url']) for d in docs]
    clusters=cluster_by_term(pool,{0:'sensor',1:'sensor'},documents=docs)
    assert clusters[0].independent_sources==1
    assert cluster_by_term(pool,{0:'sensor',1:'sensor'},documents=[])[0].independent_sources==0

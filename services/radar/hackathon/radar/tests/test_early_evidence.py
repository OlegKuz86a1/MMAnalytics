import json
from types import SimpleNamespace
from radar.early_evidence import validate,verify

OLD='Conventional sensors require a wired power connection to the external battery.'
NEW='Our prototype harvests radio frequency energy instead of using a wired battery.'
RESULT='The measured prototype powers the temperature sensor over a distance of three meters.'
C={'name_ru':'Sensor','mechanism':'Harvested energy','evidence':[{'quote':OLD+' '+NEW+' '+RESULT}]}


def answer():
    return {'verdict':'supported','kind':'measured_change',**{
        k:{'quote':q,'evidence_index':0} for k,q in [('baseline',OLD),('change',NEW),('result',RESULT)]}}


def test_three_exact_distinct_facts_are_required():
    assert validate(answer(),C)['status']=='supported'
    for field in ('baseline','change','result'):
        row=answer();row[field]['quote']='Invented evidence not in the original document.'
        assert validate(row,C)['status']=='insufficient'
    row=answer();row['change']=dict(row['baseline'])
    assert validate(row,C)['status']=='insufficient'


def test_prototype_word_or_new_date_is_not_enough():
    assert validate({'verdict':'supported','kind':'new_application','reason':'A new prototype in 2026'},C)['status']=='insufficient'


def test_context_is_taken_only_from_the_correct_verified_document():
    from radar.early_evidence import packet_evidence
    c={**C,'document_sha256':'a','source_url':'https://example.org/a'}
    doc={'text_sha256':'a','url':c['source_url'],'text':C['evidence'][0]['quote']+' Additional context.'}
    assert len(packet_evidence(c,[doc]))==2
    assert packet_evidence(c,[{**doc,'url':'https://wrong.org'}])==packet_evidence(c,[])
    row=answer()
    for part in ('baseline','change','result'): row[part]['evidence_index']=1
    assert validate(row,c,[doc])['status']=='supported'
    assert validate(row,c,[])['status']=='insufficient'


def test_limit_and_cache_preserve_relevance_not_unproven_early_priority(tmp_path,monkeypatch):
    monkeypatch.setattr('radar.early_evidence.RUNS_DIR',tmp_path)
    class Client:
        s=SimpleNamespace(model_uri='fake')
        calls=0
        def complete(self,system,payload):
            self.calls+=1
            return json.dumps({'rows':[dict(id=c['id'],**answer()) for c in payload['candidates']]}),0,0
    llm=Client()
    other={**C,'mechanism':'Another mechanism'}
    pool=[C,other]
    initial=lambda:{id(c):{'domain':'yes','stage':'early'} for c in pool}
    result=verify(pool,'Sensors',initial(),llm,tmp_path,'2026-10-18',limit=1,enforce=True)
    assert result[id(C)]['stage']=='early'
    assert result[id(other)]['stage']=='unknown' and result[id(other)]['domain']=='yes'
    result=verify(pool,'Sensors',initial(),llm,tmp_path,'2026-10-18',limit=0,enforce=True)
    assert result[id(C)]['stage']=='early' and llm.calls==1


def test_result_cannot_pose_as_the_previous_approach():
    row=answer()
    row['baseline']={'quote':RESULT,'evidence_index':0}
    assert validate(row,C)['status']=='insufficient'


def test_shadow_check_does_not_silently_change_live_priority(tmp_path,monkeypatch):
    monkeypatch.setattr('radar.early_evidence.RUNS_DIR',tmp_path)
    result=verify([C],'Sensors',{id(C):{'domain':'yes','stage':'early'}},
                  SimpleNamespace(s=SimpleNamespace(model_uri='fake')),tmp_path,'2026-10-18',limit=0)
    assert result[id(C)]['stage']=='early' and not result[id(C)]['early_proof_enforced']
    assert result[id(C)]['early_evidence']['status']=='unchecked'

from radar.assessment import validate

QUOTE = 'The robot measures contact force to control stable grasping of fragile objects.'


def row(**values):
    return dict(domain='yes', object_match='yes', stage='early', delta='Measured new sensor prototype',
                quote=QUOTE, evidence_index=0, function_match=values.get('match', 'yes'),
                function_quote=values.get('quote', QUOTE), function_evidence_index=values.get('index', 0))


def test_positive_requires_separate_function_proof():
    candidate = {'evidence': [{'quote': QUOTE}]}
    assert validate(row(), candidate)['domain'] == 'yes'
    for broken in (row(quote='Invented application of this new sensor.'), row(index=-1)):
        result = validate(broken, candidate)
        assert result['domain'] == 'uncertain' and result['stage'] == 'unknown'


def test_explicit_other_function_is_not_a_positive_match():
    quote = 'The tactile robot provides sensory therapy for children with developmental disorders.'
    candidate = {'evidence': [{'quote': quote}]}
    result = validate({**row(match='no', quote=quote), 'quote': quote}, candidate)
    assert result['domain'] == 'no' and result['stage'] == 'unknown'
    assert result['function_quote'] == quote


def test_unknown_function_is_not_an_exclusion():
    candidate = {'evidence': [{'quote': QUOTE}]}
    assert validate(row(match='no', quote='Unverified negative assessment'), candidate)['domain'] == 'uncertain'


def test_old_positive_without_function_proof_does_not_pass():
    value = row()
    del value['function_quote']
    result = validate(value, {'evidence': [{'quote': QUOTE}]})
    assert result['function_match'] == 'uncertain' and result['domain'] == 'uncertain'


def test_negative_without_second_reviewer_remains_uncertain(tmp_path):
    from types import SimpleNamespace
    from radar.assessment import confirm_negatives
    c={'evidence':[{'quote':QUOTE}]}
    out=confirm_negatives([c],'Grasping',{id(c):{'domain':'no','stage':'unknown'}},
                         SimpleNamespace(s=SimpleNamespace(is_yandex_llm=False)),tmp_path)
    assert out[id(c)]['domain']=='uncertain'


def test_second_model_can_confirm_or_veto_negative_and_reuse_cache(tmp_path,monkeypatch):
    from types import SimpleNamespace
    import json
    from radar.assessment import confirm_negatives
    from radar.config import Settings
    monkeypatch.setattr('radar.assessment.RUNS_DIR',tmp_path)
    calls=[]
    class Secondary:
        def __init__(self,settings,**kw):
            self.s=settings
            self._client=SimpleNamespace(close=lambda:None)
        def complete(self,system,payload):
            calls.append(payload)
            return json.dumps({'rows':[{'id':i,'relation':'other' if i==0 else 'enabling',
                'quote':QUOTE,'evidence_index':0} for i,_ in enumerate(payload['candidates'])]}),0,0
    monkeypatch.setattr('radar.extract.YandexLLM',Secondary)
    pool=[{'name_ru':str(i),'evidence':[{'quote':QUOTE}]} for i in range(2)]
    llm=SimpleNamespace(s=Settings(yandex_folder_id='test'))
    for _ in range(2):
        values={id(c):{'domain':'no','stage':'unknown'} for c in pool}
        out=confirm_negatives(pool,'query',values,llm,tmp_path)
        assert out[id(pool[0])]['domain']=='no'
        assert out[id(pool[1])]['domain']=='uncertain'
    assert len(calls)==1

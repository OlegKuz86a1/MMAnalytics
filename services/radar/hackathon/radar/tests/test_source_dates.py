from radar.source_dates import resolve, valid


def test_old_workshop_header_is_not_a_fresh_signal():
    info = resolve({'text': 'ModSim Challenges\nModSim 2015 Workshop\nSeattle, Wa 8/12/15 – 8/14/15\nA prototype'}, '2026-10-16')
    assert info['date'] == '2015' and info['status'] == 'old' and info['role'] == 'event'


def test_url_creation_date_and_references_cannot_supply_publication_date():
    doc = {'url': 'https://example.org/2026/paper-2015.pdf', 'pdf_creation_date': '2026-10-01',
           'text': 'A cooling experiment.\nReferences\nModSim 2015 Workshop'}
    assert resolve(doc, '2026-10-16')['status'] == 'unknown'
    assert resolve({'title': 'Palko_Itherm_2015-01-07-4', 'text': 'A cooling experiment.'})['date'] is None


def test_future_invalid_and_partial_dates_stay_explicit():
    assert valid('2025-02-30') is None
    assert valid('2025/06/21') == '2025-06-21'
    assert resolve({'published_at': '2027-01-01'}, '2026-10-16')['status'] == 'future'
    assert resolve({'published_at': '2026'}, '2026-10-16')['status'] == 'uncertain'
    assert resolve({'published_at': '2025-06-21T10:00:00Z'}, '2026-10-16')['status'] == 'recent'


def test_other_object_cannot_be_promoted_by_generic_method_similarity():
    from radar.assessment import validate
    quote = 'A prototype improves the thermal management of a traction drive inverter.'
    result = validate({'domain': 'yes', 'object_match': 'no', 'stage': 'early',
                       'delta': 'A new and useful cooling mechanism', 'quote': quote, 'evidence_index': 0},
                      {'evidence': [{'quote': quote}]})
    assert result['domain'] == 'no' and result['stage'] == 'unknown'


def test_missing_object_proof_is_uncertainty_not_exclusion():
    from radar.assessment import validate
    result = validate({'domain': 'no', 'object_match': 'no', 'stage': 'unknown',
                       'delta': 'Not enough context', 'quote': '', 'evidence_index': 0},
                      {'evidence': [{'quote': 'A generic heat sink prototype removes heat from electronics.'}]})
    assert result['domain'] == 'uncertain' and result['object_match'] == 'uncertain'


def test_unverified_candidate_event_cannot_refresh_old_source():
    from radar.assessment import dated_assessment
    value = dated_assessment({'stage': 'early', 'quote': 'A prototype cooling experiment.'},
                             '2015', '2026-01-01', '2026-10-16')
    assert value['stage'] == 'unknown'


def test_training_does_not_learn_conflicting_scope_or_unproven_early_stage():
    from radar.assessment import training_label
    assert training_label(2, {'domain': 'uncertain', 'stage': 'unknown'}) is None
    assert training_label(2, {'domain': 'yes', 'stage': 'unknown'}) == 1
    assert training_label(2, {'domain': 'yes', 'stage': 'early'}) == 2
    assert training_label(0, {'domain': 'yes', 'stage': 'mature_hint'}) == 0

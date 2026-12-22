from radar.ranking_policy import sort_pairs, bucket, VERSION
from radar.rank import Signal


def cand(domain='yes', stage='early', score=0., flags=()):
    return {'_assessment': {'domain': domain, 'stage': stage, 'quote': 'proof'},
            '_quality_flags': list(flags), '_ranking': {'method': 'LightGBM',
            'policy_version': VERSION, 'score': score}}


def test_large_score_cannot_cross_proof_boundaries():
    good = cand(score=-1000)
    unknown = cand(stage='unknown', score=1000)
    outside = cand(domain='no', score=10000)
    broken = cand(score=100000, flags=['quote_not_found'])
    pairs = [(Signal('x'), c) for c in [broken, outside, unknown, good]]
    sort_pairs(pairs)
    assert [c for _, c in pairs] == [good, unknown, outside, broken]


def test_within_bucket_scores_and_stable_ties():
    a, b, c = cand(score=2), cand(score=3), cand(score=3)
    pairs = [(Signal('x'), x) for x in [a, b, c]]
    sort_pairs(pairs)
    assert [x for _, x in pairs] == [b, c, a]
    b['_assessment']['stage'] = 'unknown'
    sort_pairs(pairs)
    assert [x for _, x in pairs] == [c, a, b]


def test_unknown_policy_and_nonfinite_score_use_rules():
    a, b = cand(score=10000), cand(score=float('nan'))
    a['_ranking']['policy_version'] = 'unverified'
    pairs = [(Signal('a', score=1), a), (Signal('b', score=2), b)]
    sort_pairs(pairs)
    assert pairs[0][1] is b

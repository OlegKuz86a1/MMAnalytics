"""Model scores cannot cross evidence, scope and maturity boundaries."""
import math

from .assessment import priority
from .quality_audit import UNSAFE_EVIDENCE

VERSION = 'protected-ranking/1'


def bucket(candidate):
    safe = not (UNSAFE_EVIDENCE | {'source_date_future'}).intersection(candidate.get('_quality_flags') or [])
    return (int(safe), *priority(candidate.get('_assessment') or {}, 0)[:-1])


def sort_pairs(pairs):
    """Stable tie breaking; absent/untrusted scores retain the ordinary rules."""
    def key(pair):
        signal, candidate = pair
        ranking = candidate.get('_ranking') or {}
        score = ranking.get('score')
        enabled = (ranking.get('method') == 'LightGBM'
                   and ranking.get('policy_version') == VERSION
                   and type(score) in (float, int) and math.isfinite(score))
        return (*bucket(candidate), float(score) if enabled else signal.score)
    pairs.sort(key=key, reverse=True)
    return pairs

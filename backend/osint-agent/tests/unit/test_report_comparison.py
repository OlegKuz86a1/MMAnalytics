import pytest

from scripts.report_comparison import compare, stages


def snapshot(*phases):
    def memo(answered):
        return dict(
            chapters=[
                dict(
                    id="market",
                    checks=[dict(label=str(i), missing=i not in answered) for i in range(5)],
                )
            ]
        )

    return dict(input="same", summary={}, **stages(*(memo(phase) for phase in phases)))


def test_lost_criteria_are_attributed_to_exactly_one_stage():
    old = snapshot(range(4), range(4), range(4))
    new = snapshot([1, 2], [2, 3], [4])
    delta = compare(old, new)
    assert delta["absent_from_draft"] == ["market.checks.0"]
    assert delta["removed_by_review"] == ["market.checks.1"]
    assert delta["removed_at_publication"] == ["market.checks.2", "market.checks.3"]
    assert delta["added"] == ["market.checks.4"]


@pytest.mark.parametrize("key", ["input", "rubric"])
def test_mismatched_decks_and_rubrics_are_not_comparable(key):
    current = snapshot([], [], [])
    with pytest.raises(ValueError):
        compare(current, dict(current, **{key: "different"}))

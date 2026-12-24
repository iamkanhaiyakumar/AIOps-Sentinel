import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
pytest.importorskip("torch")
pytest.importorskip("xgboost")

from ai.compare import Contest, Method, difference, hold, verdict  # noqa: E402

ANSWER = np.tile([True, False, False, False], 100)
GROUP = np.arange(400) // 8
SPLIT = np.arange(400) < 200


def flipped(every: int):
    score = ANSWER.astype(float)
    score[::every] = 1 - score[::every]
    return score


def contest(metric="f1", **methods):
    kinds = {"rule": "Rule: x", "model": "Model"}
    items = [
        Method(kinds[name], lambda rows, score=score: score[rows], 0.5)
        for name, score in methods.items()
    ]
    return Contest(metric, ANSWER, SPLIT, ~SPLIT, GROUP, items)


@pytest.mark.parametrize("metric", ["f1", "pr_auc"])
def test_a_clear_winner_and_a_clear_loser(metric):
    good, bad = flipped(1000), flipped(3)
    won = hold(contest(metric, rule=bad, model=good))["methods"]["Model"]
    lost = hold(contest(metric, rule=good, model=bad))["methods"]["Model"]
    assert (won["against_best_simple"], lost["against_best_simple"]) == ("better", "worse")
    assert won["test"] == 1 > lost["test"]


def test_equal_methods_have_no_difference():
    score = flipped(7)
    assert difference("f1", ANSWER, GROUP, (score, 0.5), (score, 0.5)) == [0, 0]
    assert verdict([0, 0]) == verdict([-0.1, 0.2]) == "no clear difference"


def test_a_file_that_does_not_match_its_report_is_refused():
    match = contest(rule=flipped(5), model=flipped(9))
    match.expected = {"Model": 0.123}
    with pytest.raises(ValueError, match="report says 0.123"):
        hold(match)


def test_rows_with_the_same_key_are_judged_once():
    match = contest(rule=flipped(5), model=flipped(9))
    match.key = np.arange(400) % 4
    asked = []

    def judge(rows):
        asked.append(len(rows))
        return (rows % 4 == 0).astype(float)

    score = match.score(Method("Model", judge), np.arange(100, 140))
    assert asked == [4]
    assert (score == ANSWER[100:140]).all()


def test_the_strongest_rule_on_validation_is_the_rival():
    early = flipped(1000)
    early[200:] = 0
    late = flipped(3)
    late[200:] = ANSWER[200:]
    items = [Method(f"Rule: {n}", lambda r, s=s: s[r], 0.5) for n, s in (("a", early), ("b", late))]
    result = hold(Contest("f1", ANSWER, SPLIT, ~SPLIT, GROUP, items))
    assert result["best_simple_method"] == "Rule: a"
    assert result["methods"]["Rule: b"]["against_best_simple"] == "better"

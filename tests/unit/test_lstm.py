import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
pytest.importorskip("torch")
pytest.importorskip("xgboost")

from ai import lstm  # noqa: E402
from ai.lstm import (  # noqa: E402
    END,
    START,
    as_rows,
    chance,
    distinct_blocks,
    find_anomalies,
    learn_order,
    predict_alerts,
    restore,
    surprise,
)
from ai.sequences import windows  # noqa: E402


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(lstm, "SEEDS", range(2))
    monkeypatch.setattr(lstm, "SIZES", (8,))
    monkeypatch.setattr(lstm, "STEPS", 150)
    monkeypatch.setattr(lstm, "BATCH", 32)
    monkeypatch.setattr(lstm, "EPOCHS", 12)


GOOD, SWAPPED = [5, 22, 11, 9], [5, 11, 22, 9]


def blocks(count=500):
    """Anomalies have the same events as normal blocks, only in another order."""
    anomaly = np.arange(count) % 25 == 0
    parts = [SWAPPED if bad else GOOD for bad in anomaly]
    return {
        "events": np.concatenate(parts).astype(np.int8),
        "offsets": np.arange(count + 1) * 4,
        "anomaly": anomaly,
        "split": np.repeat(["train", "validation", "test"], [300, 100, 100]),
    }


def test_rows_mark_start_and_end():
    parts = [np.array([3, 4, 5]), np.array([6])]
    assert as_rows(parts).tolist() == [[START, 3, 4, 5, END], [START, 6, END, 0, 0]]
    # A cut block must not teach that it ends there.
    assert as_rows(parts, 2).tolist() == [[START, 3, 4], [START, 6, END]]


def test_each_sequence_is_kept_once():
    data = blocks()
    kept, back = distinct_blocks(data["events"], data["offsets"])
    assert [part.tolist() for part in kept] == [SWAPPED, GOOD]
    assert back[:3].tolist() == [0, 1, 1]


def test_a_changed_order_or_a_missing_end_is_surprising():
    model = learn_order([np.array(GOOD)], np.array([1]), 8)
    tests = [np.array(part) for part in (GOOD, SWAPPED, GOOD[:2])]
    for score in surprise(model, tests).values():
        assert score[0] < 0.5 < score[1] and score[2] > 0.5


def test_padding_does_not_change_a_score():
    model = learn_order([np.array(GOOD)], np.array([1]), 8)
    alone = surprise(model, [np.array(GOOD)])
    together = surprise(model, [np.array(GOOD), np.array(GOOD * 5)])
    for kind in alone:
        assert np.isclose(alone[kind][0], together[kind][0], atol=1e-5)


def test_order_reveals_anomalies_and_the_model_can_be_restored():
    data = blocks()
    report, saved = find_anomalies(data)
    name = "LSTM next event, normal rows only"
    assert report["methods"][name]["test"]["f1"] == 1
    assert len(report["methods"][name]["test_f1_by_seed"]) == 2
    kept = saved[name]
    score = surprise(restore(kept), [np.array(GOOD), np.array(SWAPPED)])[kept["options"]["score"]]
    assert (score >= kept["threshold"]).tolist() == [False, True]


def hours(count=900):
    """An alert follows two hours after a rise, which the current hour does not show."""
    random = np.random.default_rng(0)
    rise = random.random(count) < 0.2
    following = np.roll(rise, 2).astype(np.int8)
    following[:2] = 0
    split = np.repeat(["train", "validation", "test"], [600, 150, 150])
    following[[599, 749, 899]] = -1
    return {
        "values": np.column_stack([rise * 3.0, random.normal(size=count)]).astype(np.float32),
        "features": np.array(["rise", "noise"]),
        "mean": np.zeros(2),
        "spread": np.ones(2),
        "split": split,
        "alert_next": following,
        "ends": np.arange(23, count),
    }


def test_alerts_are_predicted_from_earlier_hours(monkeypatch):
    monkeypatch.setattr(lstm, "EPOCHS", 40)
    monkeypatch.setattr(lstm, "SIZES", (16,))
    data = hours()
    day = (np.arange(900) // 24).astype(str)
    report, saved = predict_alerts(data, np.zeros(900, bool), day)
    result = report["methods"]["LSTM"]
    assert result["test"]["pr_auc"] > 0.6
    assert len(result["test_pr_auc_by_seed"]) == 2
    kept = saved["LSTM"]
    ends = np.arange(750, 899)
    score = chance(restore(kept), windows(data["values"], ends, kept["options"]["hours"]))
    assert int((score >= kept["threshold"]).sum()) == result["test"]["reported"]


def test_the_test_period_never_influences_a_choice():
    first, second = hours(), hours()
    second["values"][750:] = 7
    day, now = (np.arange(900) // 24).astype(str), np.zeros(900, bool)
    a, b = (predict_alerts(data, now, day)[0]["methods"]["LSTM"] for data in (first, second))
    assert a["validation"] == b["validation"] and a["options"] == b["options"]
    assert a["test"] != b["test"]

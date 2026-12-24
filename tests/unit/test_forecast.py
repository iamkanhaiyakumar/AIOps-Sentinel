import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")
pytest.importorskip("xgboost")

from ai import forecast  # noqa: E402
from ai.forecast import add_history, choose, compare  # noqa: E402


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(forecast, "SEEDS", range(2))
    monkeypatch.setattr(forecast, "GRID", [{"max_depth": 2}, {"max_depth": 3}])


def hours(count=1000):
    """An alert follows two hours after the lines rise, so it can be predicted one hour ahead."""
    random = np.random.default_rng(3)
    lines = np.where(random.random(count) < 0.15, 500, 10) + random.integers(0, 5, count)
    alert = np.roll(lines > 400, 2).astype(int)
    alert[:2] = 0
    frame = pd.DataFrame(
        {
            "start": pd.date_range("2005-06-03", periods=count, freq="h", tz="UTC"),
            "split": np.repeat(["train", "validation", "test"], [600, 200, count - 800]),
            "lines": lines,
            "fatal": 0,
            "errors": 0,
            "new_patterns": 0,
            "alert_now": alert,
        }
    )
    following = frame["alert_now"].shift(-1).astype("Float32")
    last = frame["split"] != frame["split"].shift(-1)
    frame["alert_next"] = following.mask(last)
    return frame


FEATURES = ["lines", "alert_now", "lines_3h", "alert_now_24h"]


def test_history_looks_back_only():
    frame = hours()
    before = add_history(frame)
    changed = frame.copy()
    changed.loc[500:, ["lines", "alert_now"]] = 9999
    after = add_history(changed)
    pd.testing.assert_frame_equal(before.loc[:499], after.loc[:499])
    assert before.loc[2, "lines_3h"] == frame.loc[:2, "lines"].sum()
    assert before.loc[0, "lines_24h"] == frame.loc[0, "lines"]


def test_finds_a_warning_that_the_rules_miss():
    report, saved = compare(add_history(hours()), FEATURES)
    methods = report["methods"]
    # lines_3h minus the current lines reveals the rise one hour ago.
    assert methods["XGBoost"]["test"]["pr_auc"] > methods["Rule: alert now"]["test"]["pr_auc"]
    assert methods["XGBoost"]["test_after_a_quiet_hour"]["pr_auc"] > 0.7
    assert methods["XGBoost"]["brier"] < report["brier_of_always_the_training_rate"]
    assert len(methods["XGBoost"]["test_pr_auc_by_seed"]) == 2
    assert saved["features"] == FEATURES


def test_hours_without_an_answer_are_left_out():
    report, _ = compare(add_history(hours()), FEATURES)
    assert report["test_hours"] == 199


def test_the_test_period_never_influences_a_choice():
    frame = hours()
    changed = frame.copy()
    test = changed["split"] == "test"
    changed.loc[test, "alert_next"] = 1 - changed.loc[test, "alert_next"]
    first, second = (compare(add_history(f), FEATURES)[0]["methods"] for f in (frame, changed))
    for name in first:
        assert first[name]["validation"] == second[name]["validation"]
        assert first[name].get("options") == second[name].get("options")
    assert first["XGBoost"]["test"] != second["XGBoost"]["test"]


def test_choice_reports_the_best_option():
    frame = add_history(hours()).dropna(subset="alert_next")
    parts = [frame[frame["split"] == name] for name in ("train", "validation")]
    options, tried = choose(
        *((p[FEATURES].to_numpy(float), p["alert_next"].to_numpy(float)) for p in parts)
    )
    best = max(tried, key=lambda row: row["validation_pr_auc"])
    assert options == {"max_depth": best["max_depth"], "trees": best["trees"]}

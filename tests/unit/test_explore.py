import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")

from ai.explore import explore_bgl, explore_hdfs, read_bgl, scores  # noqa: E402


def test_read_bgl_flags():
    lines = [
        b"- 100 2005.06.03 R02 t R02 RAS KERNEL FATAL message\n",
        b"KERNDTLB 101 2005.06.03 R02 t R02 RAS KERNEL INFO\n",
    ]
    times, alerts, fatal = read_bgl(lines)
    assert times.tolist() == [100, 101]
    assert alerts.tolist() == [False, True]
    assert fatal.tolist() == [True, False]


def test_scores():
    report = scores(np.array([1, 1, 0, 0], bool), np.array([1, 0, 1, 0], bool))
    assert report == {"precision": 0.5, "recall": 0.5, "f1": 0.5}
    nothing = np.zeros(3, bool)
    assert scores(nothing, nothing)["f1"] == 0


def test_bgl_episodes_and_windows_ignore_the_test_period():
    # Two alerts close together, one much later, then an alert in the last 20% of the time.
    times = np.array([0, 10, 60, 4000, 7900, 9500, 10_000])
    alerts = np.array([0, 1, 1, 1, 0, 1, 0], bool)
    report = explore_bgl(times, alerts, alerts)
    assert (report["train_lines"], report["train_alert_lines"]) == (5, 3)
    assert report["alert_episodes"] == 2
    assert report["fatal_as_alert"]["f1"] == 1
    hour = report["windows"]["1 hour"]
    assert (hour["windows"], hour["with_alert"]) == (3, 0.6667)
    assert hour["alert_next_if_alert_now"] == 0.5
    assert hour["alert_next_if_quiet_now"] is None


def test_hdfs_ceiling_and_overlap():
    rows = [("Success", 1, 0)] * 5 + [("Fail", 1, 0), ("Fail", 0, 2), ("Fail", 0, 2)]
    rows += [("Success", 1, 0), ("Fail", 9, 9)]
    report = explore_hdfs(pd.DataFrame(rows, columns=["Label", "E1", "E2"]))
    assert (report["train_blocks"], report["train_anomalous"]) == (8, 3)
    # One anomaly has exactly the counts of normal blocks, so counts alone cannot find it.
    assert report["vectors_with_both_labels"] == 1
    assert report["anomalies_that_look_normal"] == 1
    assert report["best_f1_from_counts"] == 0.8
    assert report["events"]["E2"]["precision"] == 1
    # Of the two later blocks, one repeats a known combination.
    assert report["later_blocks_already_seen"] == 0.5

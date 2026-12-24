import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")

from ai.features import (  # noqa: E402
    BGL_LABELS,
    BGL_PREDICTION_ONLY,
    bgl_features,
    hdfs_features,
    hours_since,
    read_bgl,
    silence_before,
    split_names,
)


def line(hour, message, label="-", node="R01", component="KERNEL", level="INFO"):
    at = 1_000_000 + hour * 3600
    return f"{label} {at} 2005.06.03 {node} t {node} RAS {component} {level} {message}\n".encode()


def table(lines):
    return bgl_features(read_bgl(lines))


def test_splits_keep_the_order():
    assert split_names(10).tolist() == ["train"] * 6 + ["validation"] * 2 + ["test"] * 2


def test_hourly_counts_include_silent_hours():
    lines = [
        line(0, "cache error 5 corrected"),
        line(0, "cache error 6 corrected", node="R02", level="FATAL"),
        line(3, "link down", "KERNDTLB", component="MONITOR", level="SEVERE"),
        line(9, "cache error 7 corrected"),
    ]
    frame, templates = table(lines)
    assert len(frame) == 10
    first, quiet, third = frame.iloc[0], frame.iloc[1], frame.iloc[3]
    assert (first["lines"], first["nodes"], first["fatal"], first["patterns"]) == (2, 2, 1, 1)
    assert first["pattern_00"] == 2 and templates[0] == "cache error <num> corrected"
    assert quiet["lines"] == quiet["alert"] == 0
    assert (third["errors"], third["component_other"], third["silent_hours"]) == (1, 1, 2)
    assert (third["alert"], third["new_patterns"]) == (1, 1)
    # A kind of message seen before is not new again.
    assert frame.iloc[9]["new_patterns"] == 0
    assert frame["hours_since_alert"].tolist() == [1, 2, 3, 0, 1, 2, 3, 4, 5, 6]


def test_the_answer_for_the_next_hour_stays_inside_its_split():
    lines = [line(hour, "ok", "ALERT" if hour in (1, 6) else "-") for hour in range(10)]
    frame, _ = table(lines)
    assert frame["alert_next"].isna().tolist() == [False] * 5 + [True, False, True, False, True]
    assert frame["alert_next"].iloc[0] == 1 and frame["alert_next"].iloc[1] == 0


def test_later_lines_do_not_change_earlier_features():
    start = [line(hour, f"step {hour} done") for hour in range(8)]
    calm, calm_names = table([*start, line(8, "step 8 done"), line(9, "step 9 done")])
    odd = [line(8, "step 8 broken", "ALERT"), line(9, "disk on fire", "ALERT", level="FATAL")]
    wild, wild_names = table([*start, *odd])
    assert calm_names == wild_names
    before = calm.columns.drop("alert_next")
    pd.testing.assert_frame_equal(calm.loc[:7, before], wild.loc[:7, before])
    assert wild.iloc[9]["new_patterns"] == 1
    assert wild.iloc[9]["pattern_other"] == 1


def test_labels_are_not_part_of_the_message():
    normal, names = table([line(0, "core 1"), line(1, "core 2")])
    alert, alert_names = table([line(0, "core 1", "APPSEV"), line(1, "core 2", "APPSEV")])
    assert names == alert_names
    inputs = normal.columns.drop([*BGL_LABELS, *BGL_PREDICTION_ONLY])
    pd.testing.assert_frame_equal(normal[inputs], alert[inputs])


def test_history_helpers():
    assert silence_before(np.array([0, 0, 3, 1, 0, 2])).tolist() == [0, 1, 2, 0, 0, 1]
    assert hours_since(np.array([False, True, False, False])).tolist() == [1, 0, 1, 2]


def test_hdfs_rows_keep_zero_counts_and_hide_the_label():
    blocks = pd.DataFrame(
        {"BlockId": list("abcde"), "Label": ["Success"] * 4 + ["Fail"], "E1": 1, "E2": 0}
    )
    blocks.loc[4, ["E1", "E2"]] = [0, 3]
    frame = hdfs_features(blocks)
    assert frame["split"].tolist() == ["train"] * 3 + ["validation", "test"]
    assert frame["anomaly"].tolist() == [0, 0, 0, 0, 1]
    assert frame.iloc[4][["E1", "E2", "lines", "event_kinds"]].tolist() == [0, 3, 3, 1]
    assert "Label" not in frame

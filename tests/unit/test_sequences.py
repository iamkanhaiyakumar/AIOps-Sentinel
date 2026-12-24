import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("pyarrow")

from ai.sequences import (  # noqa: E402
    bgl_sequences,
    count_events,
    pack,
    padded,
    scale,
    unpack,
    windows,
)


def test_packed_events_keep_their_order_and_block():
    events, offsets = pack(pd.Series(["[E5,E22,E5]", "[]", "[E29]", "[E5,E22,E5]"]))
    assert [unpack(events, offsets, n).tolist() for n in range(4)] == [
        [5, 22, 5],
        [],
        [29],
        [5, 22, 5],
    ]
    counts = count_events(events, offsets)
    assert counts.shape == (4, 29)
    assert (counts[0, 4], counts[0, 21], counts[1].sum(), counts[2, 28]) == (2, 1, 0, 1)


def test_padding_cuts_long_blocks_and_fills_short_ones():
    events, offsets = pack(pd.Series(["[E1,E2,E3]", "[E4]"]))
    assert padded(events, offsets, np.array([1, 0]), 2).tolist() == [[4, 0], [1, 2]]


def test_windows_end_with_the_judged_hour():
    values = np.arange(10.0)[:, None]
    result = windows(values, np.array([2, 9]), 3)
    assert result[..., 0].tolist() == [[0, 1, 2], [7, 8, 9]]
    with pytest.raises(ValueError):
        windows(values, np.array([1]), 3)


def test_scaling_uses_training_only_and_limits_extremes():
    train = np.array([True] * 4 + [False] * 2)
    first = scale(np.array([[1.0], [2], [3], [4], [5], [6]]), train)
    second = scale(np.array([[1.0], [2], [3], [4], [1e9], [-1e9]]), train)
    assert (first[:4] == second[:4]).all()
    assert second[4:, 0].tolist() == [10, -10]


def test_bgl_marks_hours_without_an_answer():
    frame = pd.DataFrame(
        {
            "start": pd.date_range("2005-06-03", periods=30, freq="h", tz="UTC"),
            "lines": range(30),
            "lines_change": 0.5,
            "split": ["train"] * 28 + ["test"] * 2,
            "alert": 0,
            "alert_next": pd.array([0.0] * 27 + [None, 1, None], dtype="Float32"),
        }
    )
    result = bgl_sequences(frame, ["lines", "lines_change"])
    assert result["alert_next"][-3:].tolist() == [-1, 1, -1]
    assert result["ends"][0] == 23 and len(result["ends"]) == 7
    assert np.isfinite(result["values"]).all()

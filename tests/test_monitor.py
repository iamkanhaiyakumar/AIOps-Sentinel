from services.monitor import Monitor


def test_threshold_and_restart(tmp_path):
    path = tmp_path / "events.db"
    monitor = Monitor(path, 500)
    monitor.sample("Users", 499, "test")
    assert not monitor.snapshot("test")["incidents"]
    monitor.sample("Users", 500, "test")
    monitor.sample("Payments", 900, "test")
    restarted = Monitor(path, 500)
    restarted.sample("Users", 100, "test")
    rows = restarted.snapshot("test")["incidents"]
    assert len(rows) == 2
    assert rows[0]["service"] == "Payments"
    assert rows[0]["resolved"] is None
    assert rows[1]["resolved"] is not None

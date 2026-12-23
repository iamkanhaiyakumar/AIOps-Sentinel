def test_health(client):
    for path in ("live", "ready"):
        assert client.get("/health/" + path).status_code == 200


def test_incident(client):
    url = "/api/simulation/Payments"
    assert not client.get("/api/overview").json()["incidents"]
    for fault in [True, True, False]:
        rows = client.put(url, json={"fault": fault}).json()["incidents"]
        assert len(rows) == 1
        assert (rows[0]["resolved"] is None) == fault
    assert len(client.put(url, json={"fault": True}).json()["incidents"]) == 2


def test_validation(client):
    assert client.put("/api/simulation/Users", json={"fault": "yes"}).status_code == 422
    assert client.put("/api/simulation/Other", json={"fault": True}).status_code == 404

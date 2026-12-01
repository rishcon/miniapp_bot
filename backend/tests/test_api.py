from datetime import timedelta

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from tests.conftest import TODAY, make_init_data


def test_health_is_public(client: TestClient) -> None:
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert "X-Request-ID" in res.headers


def test_protected_routes_require_session(client: TestClient) -> None:
    for path in ("/api/v1/expresses?date=2026-01-01", "/api/v1/matches", "/api/v1/settings", "/api/v1/catalog"):
        res = client.get(path)
        assert res.status_code == 401, path
        assert res.json()["code"] == "unauthorized"
    res = client.get("/api/v1/matches", headers={"Authorization": "Bearer garbage"})
    assert res.status_code == 401


def test_auth_rejects_unknown_user_and_bad_signature(client: TestClient) -> None:
    res = client.post("/api/v1/auth/telegram", json={"initData": make_init_data(999)})
    assert res.status_code == 403
    assert res.json()["code"] == "forbidden"

    res = client.post("/api/v1/auth/telegram", json={"initData": make_init_data(111, token="1:WRONG")})
    assert res.status_code == 401


def test_dev_auth_disabled_by_default(client: TestClient) -> None:
    assert client.post("/api/v1/auth/dev").status_code == 404


def test_access_revoked_on_every_request(client: TestClient, auth_headers: dict[str, str]) -> None:
    base = get_settings()
    app.dependency_overrides[get_settings] = lambda: Settings(**{**base.model_dump(), "allowed_telegram_ids": [222]})
    try:
        res = client.get("/api/v1/catalog", headers=auth_headers)
        assert res.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_auth_rate_limit(client: TestClient) -> None:
    codes = [client.post("/api/v1/auth/telegram", json={"initData": "x"}).status_code for _ in range(25)]
    assert 429 in codes
    res = client.post("/api/v1/auth/telegram", json={"initData": "x"})
    assert res.status_code == 429
    assert "Retry-After" in res.headers


def test_expresses_by_selected_date(client: TestClient, auth_headers: dict[str, str]) -> None:
    res = client.get(f"/api/v1/expresses?date={TODAY.isoformat()}", headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert [e["title"] for e in body] == ["Экспресс №1", "Экспресс №2"]
    first = body[0]
    assert first["status"] == "awaiting_recheck"
    assert first["isChanged"] is True
    assert first["date"] == TODAY.isoformat()

    yesterday = (TODAY - timedelta(days=1)).isoformat()
    assert client.get(f"/api/v1/expresses?date={yesterday}", headers=auth_headers).json() == []

    bad = client.get("/api/v1/expresses?date=29.11.2026", headers=auth_headers)
    assert bad.status_code == 422
    assert bad.json()["code"] == "validation"


def test_express_detail_has_versions(client: TestClient, auth_headers: dict[str, str]) -> None:
    res = client.get("/api/v1/expresses/exp-1", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["versions"][0]["version"] == 1
    assert client.get("/api/v1/expresses/nope", headers=auth_headers).status_code == 404


def test_matches_pagination_and_filters(client: TestClient, auth_headers: dict[str, str]) -> None:
    page1 = client.get("/api/v1/matches?limit=4", headers=auth_headers).json()
    assert len(page1["items"]) == 4
    assert page1["nextCursor"] == "4"
    page2 = client.get(f"/api/v1/matches?limit=4&cursor={page1['nextCursor']}", headers=auth_headers).json()
    ids1 = {m["id"] for m in page1["items"]}
    assert ids1.isdisjoint({m["id"] for m in page2["items"]})

    khl = client.get("/api/v1/matches?competition_id=hk-khl", headers=auth_headers).json()
    assert khl["items"] and all(m["competitionId"] == "hk-khl" for m in khl["items"])

    today_only = client.get(
        f"/api/v1/matches?date_from={TODAY}&date_to={TODAY}", headers=auth_headers
    ).json()["items"]
    assert today_only and all(m["date"] == TODAY.isoformat() for m in today_only)


def test_match_detail_reports_and_odds(client: TestClient, auth_headers: dict[str, str]) -> None:
    assert client.get("/api/v1/matches/m-hk-ska-cska", headers=auth_headers).json()["id"] == "m-hk-ska-cska"
    reports = client.get("/api/v1/matches/m-hk-ska-cska/reports", headers=auth_headers).json()
    assert "preliminary" in reports["reports"]
    odds = client.get("/api/v1/matches/m-hk-ska-cska/odds", headers=auth_headers).json()
    assert set(odds) == {"matchId", "oddsHistory", "bettingVolume", "table"}
    assert client.get("/api/v1/matches/none", headers=auth_headers).status_code == 404


def test_history_pages_and_summary(client: TestClient, auth_headers: dict[str, str]) -> None:
    page = client.get("/api/v1/history/events?limit=3", headers=auth_headers).json()
    assert len(page["items"]) == 3 and page["nextCursor"] == "3"
    dates = [i["date"] for i in page["items"]]
    assert dates == sorted(dates, reverse=True)

    summary = client.get("/api/v1/history/summary", headers=auth_headers).json()
    for key in ("expresses", "events"):
        s = summary[key]
        assert s["sampleSize"] == s["won"] + s["lost"]
        if s["sampleSize"]:
            assert s["successPct"] == round(s["won"] / s["sampleSize"] * 100, 1)

    empty = client.get("/api/v1/history/summary?date_from=2000-01-01&date_to=2000-01-02", headers=auth_headers).json()
    assert empty["events"]["successPct"] is None  # пустая выборка — без фиктивного процента


def test_settings_roundtrip_and_validation(client: TestClient, auth_headers: dict[str, str]) -> None:
    default = client.get("/api/v1/settings", headers=auth_headers).json()
    assert default["timezone"] == "Asia/Almaty"
    assert "hk-khl" in default["selectedCompetitionIds"]

    new = {**default, "selectedSports": ["hockey"], "selectedCompetitionIds": ["hk-khl"], "theme": "dark", "dataMode": "fastapi"}
    saved = client.put("/api/v1/settings", json=new, headers=auth_headers)
    assert saved.status_code == 200
    assert saved.json()["selectedSports"] == ["hockey"]
    assert "dataMode" not in saved.json()  # клиентские поля сервер не хранит
    assert client.get("/api/v1/settings", headers=auth_headers).json()["theme"] == "dark"

    bad_comp = client.put("/api/v1/settings", json={**new, "selectedCompetitionIds": ["fake-league"]}, headers=auth_headers)
    assert bad_comp.status_code == 422
    bad_tz = client.put("/api/v1/settings", json={**new, "timezone": "Mars/Base"}, headers=auth_headers)
    assert bad_tz.status_code == 422
    no_sports = client.put("/api/v1/settings", json={**new, "selectedSports": []}, headers=auth_headers)
    assert no_sports.status_code == 422


def test_catalog_and_sources(client: TestClient, auth_headers: dict[str, str]) -> None:
    catalog = client.get("/api/v1/catalog", headers=auth_headers).json()
    assert len(catalog) > 100
    assert {c["sport"] for c in catalog} == {"football", "hockey", "volleyball", "basketball", "tennis"}
    sources = client.get("/api/v1/sources", headers=auth_headers).json()
    assert sources and sources[0]["lastSync"].endswith(("Z", "+00:00"))


def test_demo_data_hidden_in_prod(client: TestClient, auth_headers: dict[str, str]) -> None:
    base = get_settings()
    app.dependency_overrides[get_settings] = lambda: Settings(**{**base.model_dump(), "env": "prod"})
    try:
        assert client.get(f"/api/v1/expresses?date={TODAY}", headers=auth_headers).json() == []
        assert client.get("/api/v1/matches", headers=auth_headers).json()["items"] == []
        assert client.get("/api/v1/history/events", headers=auth_headers).json()["items"] == []
    finally:
        app.dependency_overrides.clear()


def test_public_access_is_off_by_default_and_opt_in(client: TestClient) -> None:
    base = get_settings()
    assert Settings.model_fields["public_access"].default is False
    app.dependency_overrides[get_settings] = lambda: Settings(**{**base.model_dump(), "public_access": False})
    try:
        assert client.post("/api/v1/auth/public").status_code == 404
    finally:
        app.dependency_overrides.clear()
    app.dependency_overrides[get_settings] = lambda: Settings(**{**base.model_dump(), "public_access": True})
    try:
        res = client.post("/api/v1/auth/public")
        assert res.status_code == 200
        token = res.json()["token"]
        assert client.get("/api/v1/catalog", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    finally:
        app.dependency_overrides.clear()

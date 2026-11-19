import pytest
from pymongo.errors import AutoReconnect, OperationFailure, ServerSelectionTimeoutError
from .conftest import PASSWORD


def test_database_down_returns_503_json(signup, D, monkeypatch):
    c = signup("farmer")
    def down(*a, **k): raise ServerSelectionTimeoutError("no servers available")
    monkeypatch.setattr(D, "district_summary", down)
    r = c.get("/api/overview")
    assert r.status_code == 503 and "temporarily unavailable" in r.json["error"] and "no servers" not in r.get_data(as_text=True)


def test_connection_drop_mid_request_returns_503(signup, D, monkeypatch):
    c = signup("farmer")
    monkeypatch.setattr(D, "crop_summary", lambda: (_ for _ in ()).throw(AutoReconnect("reset by peer")))
    assert c.get("/api/crops").status_code == 503


def test_unexpected_database_error_is_generic_500(signup, D, monkeypatch):
    c = signup("farmer")
    monkeypatch.setattr(D, "impact_summary", lambda: (_ for _ in ()).throw(OperationFailure("secret internal detail: /var/db/x")))
    r = c.get("/api/impact")
    assert r.status_code == 500 and "secret internal detail" not in r.get_data(as_text=True)


def test_unexpected_exception_is_generic_500_without_traceback(signup, D, A, monkeypatch):
    if A.app.debug:
        pytest.skip("generic 500 handler is disabled in debug mode")
    c = signup("farmer")
    monkeypatch.setattr(D, "crop_summary", lambda: 1 / 0)
    A.app.testing = False
    A.app.config["PROPAGATE_EXCEPTIONS"] = False
    r = c.get("/api/crops")
    assert r.status_code == 500 and "ZeroDivision" not in r.get_data(as_text=True) and r.json == {"error": "Something went wrong on our side."}


def test_unknown_api_route_method_and_big_body(signup, A):
    c = signup("farmer")
    assert c.get("/api/nope").status_code == 404 and c.get("/api/nope").json == {"error": "Not found."}
    assert c.send("put", "/api/listings", {}).status_code == 405
    big = c.c.post("/api/listings", data="x" * (A.app.config["MAX_CONTENT_LENGTH"] + 10), headers={**c._headers(), "Content-Type": "application/json"})
    assert big.status_code == 413 and big.json["error"]


def test_malformed_json_is_400_not_500(signup):
    c = signup("farmer")
    r = c.c.post("/api/listings", data="{not json", headers={**c._headers(), "Content-Type": "application/json"})
    assert r.status_code == 400


def test_health_ok_and_degraded(client, D, monkeypatch):
    assert client.get("/api/health").json == {"status": "ok"}
    class Down:
        def command(self, *a, **k): raise AutoReconnect("down")
    class Fake:
        admin = Down()
    monkeypatch.setattr(D, "client", Fake())
    r = client.get("/api/health")
    assert r.status_code == 503 and r.json == {"status": "degraded"}


def test_registration_survives_duplicate_race_with_409(client, D):
    body = {"name": "Dup User", "email": "dup@example.com", "role": "farmer", "password": PASSWORD}
    assert client.post("/api/register", body).status_code == 200
    c2 = type(client)(client.c.application)
    assert c2.post("/api/register", body).status_code == 409


def test_startup_reports_unreachable_mongodb_clearly():
    import subprocess, sys, os
    env = {**os.environ, "MONGODB_URI": "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=500", "DB_NAME": "x"}
    p = subprocess.run([sys.executable, "-c", "import db"], env=env, capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert p.returncode != 0 and "Cannot reach MongoDB" in p.stderr and "127.0.0.1:1" not in p.stderr.split("Cannot reach MongoDB")[1][:200]

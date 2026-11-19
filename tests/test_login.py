from werkzeug.security import generate_password_hash
from .conftest import PASSWORD


def make_user(D, email="user@example.com", **kw):
    d = {"name": "User One", "email": email, "role": "farmer", "password_hash": generate_password_hash(PASSWORD)}
    d.update(kw)
    D.db.users.insert_one(d)


def login(c, email="user@example.com", password=PASSWORD):
    return c.post("/api/login", {"email": email, "password": password})


def test_login_success_and_session(client, D):
    make_user(D)
    r = login(client, "  USER@example.com ")
    assert r.status_code == 200 and r.json["name"] == "User One"
    assert client.get("/api/me").json["role"] == "farmer"


def test_wrong_password_and_unknown_user_give_identical_errors(client, D):
    make_user(D)
    a, b = login(client, password="wrong-Password-1!"), login(client, "nobody@example.com")
    assert a.status_code == b.status_code == 401 and a.json == b.json


def test_injection_and_garbage_payloads_are_rejected_not_500(client, D):
    make_user(D)
    for body in ({"email": {"$ne": ""}, "password": {"$ne": ""}}, {"email": ["a"], "password": 5}, {"email": "x" * 300, "password": "y"},
                 {"email": "user@example.com", "password": "x" * 500}, {}, []):
        assert client.post("/api/login", body).status_code in (400, 401), body


def test_protected_routes_need_login(client):
    for url in ("/api/listings", "/api/pickups", "/api/overview", "/api/crops", "/api/impact", "/api/buyers"):
        assert client.get(url).status_code == 401, url


def test_logout_ends_session(client, D):
    make_user(D)
    login(client)
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me").json == {"name": None}
    assert client.get("/api/listings").status_code == 401


def test_login_requires_csrf(client, D):
    make_user(D)
    assert client.post("/api/login", {"email": "user@example.com", "password": PASSWORD}, csrf=False).status_code == 403


def test_session_is_renewed_on_login(client, D):
    make_user(D)
    old = client.get("/api/csrf").json["token"]
    login(client)
    assert client.csrf != old   # fresh CSRF token => fresh session (no session fixation)


def test_brute_force_lockout_per_account_even_from_other_clients(A, new_client, D):
    make_user(D)
    A.limiter.enabled = True
    codes = [login(new_client(), password=f"bad-guess-{i}").status_code for i in range(7)]
    assert codes[:5] == [401] * 5 and 429 in codes[5:]
    assert login(new_client()).status_code == 429          # correct password is blocked too while locked


def test_successful_logins_do_not_trigger_lockout(A, new_client, D):
    make_user(D)
    A.limiter.enabled = True
    assert [login(new_client()).status_code for _ in range(8)] == [200] * 8


def test_demo_accounts_only_log_in_when_enabled_and_never_in_production(client, D, A, monkeypatch):
    make_user(D, "demo@paralilink.in", demo=True)
    assert login(client, "demo@paralilink.in").status_code == 401            # DEMO_ACCOUNTS_ENABLED=false: blocked
    monkeypatch.setattr(A.Config, "DEMO_ACCOUNTS_ENABLED", True)
    assert login(client, "demo@paralilink.in").status_code == 200            # development + enabled: allowed
    client.post("/api/logout")
    monkeypatch.setattr(A.Config, "IS_PRODUCTION", True)
    assert login(client, "demo@paralilink.in").status_code == 401            # production: blocked even if enabled


def test_demo_hint_never_shown_in_production(client, A, monkeypatch):
    monkeypatch.setattr(A.Config, "DEMO_ACCOUNTS_ENABLED", True)
    assert client.get("/api/config").json["demo_emails"]
    monkeypatch.setattr(A.Config, "IS_PRODUCTION", True)
    assert client.get("/api/config").json == {"demo_emails": []}


def test_session_cookie_flags(client, D):
    make_user(D)
    sc = [v for k, v in login(client).headers if k == "Set-Cookie"][0]
    assert "HttpOnly" in sc and "SameSite=Lax" in sc

import pytest
from .conftest import PASSWORD


def reg(client, **over):
    body = {"name": "Gurpreet Singh", "email": "gurpreet@example.com", "role": "farmer", "password": PASSWORD}
    body.update(over)
    return client.post("/api/register", body)


def test_register_success_logs_user_in_and_hashes_password(client, D):
    r = reg(client)
    assert r.status_code == 200 and r.json["role"] == "farmer" and r.json["csrf"]
    u = D.db.users.find_one({"email": "gurpreet@example.com"})
    assert u["password_hash"] != PASSWORD and PASSWORD not in u["password_hash"]
    assert client.get("/api/me").json["name"] == "Gurpreet Singh"


def test_email_is_normalised_and_unique(client, new_client):
    assert reg(client, email="  Mixed@Example.COM ").status_code == 200
    assert reg(new_client(), email="mixed@example.com").status_code == 409


@pytest.mark.parametrize("field,value", [
    ("email", "not-an-email"), ("email", "a@b"), ("email", "x" * 260 + "@example.com"),
    ("role", "admin"), ("role", None), ("name", "A"), ("name", "<script>alert(1)</script>"),
    ("name", {"$ne": ""}), ("name", "Bad\x00Name"),
])
def test_invalid_fields_rejected(client, field, value):
    assert reg(client, **{field: value}).status_code == 400


@pytest.mark.parametrize("password", [
    "Short1!a", "alllowercase123!x", "ALLUPPERCASE123!X", "NoNumbersHere!!xx", "NoSpecials1234Abcd",
    "Password123!!xyz", "Abcd1234!Wxyzq", "Haaaa1!Bbbb-Cccc-Dd", " Tr#ain-Wolf-84-Quartz",
    "Gurpreet#Quartz-77", "gurpreet-Quartz#77!", "x" * 129 + "A1!",
])
def test_weak_passwords_rejected(client, password):
    assert reg(client, password=password).status_code == 400


def test_missing_or_non_json_body(client):
    assert client.post("/api/register", None).status_code == 400
    assert client.c.post("/api/register", data="nope", headers={"X-CSRF-Token": client._headers()["X-CSRF-Token"],
                                                                 "Content-Type": "text/plain"}).status_code == 415


def test_register_requires_csrf_token(client):
    assert client.post("/api/register", {"name": "Ab", "email": "a@b.co", "role": "farmer", "password": PASSWORD}, csrf=False).status_code == 403


def test_register_rate_limit(A, client, new_client):
    A.limiter.enabled = True
    codes = [reg(new_client(), email=f"u{i}@example.com").status_code for i in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes[10:]


def test_profile_created_once_and_validated(signup, client):
    c = signup("farmer", profile=False)
    from .conftest import farmer_profile
    for bad in ({"phone": "123"}, {"village": "<b>x</b>"}, {"district": "Mars"}, {"district": {"$ne": 1}},
                {"lat": "99", "lng": "75"}, {"machinery": "x" * 40}):
        assert c.post("/api/profile", farmer_profile(**bad)).status_code == 400, bad
    assert c.post("/api/profile", farmer_profile()).status_code == 201
    assert c.post("/api/profile", farmer_profile(phone="9876500000")).status_code == 409


def test_buyer_profile_validation(signup):
    from .conftest import buyer_profile
    c = signup("buyer", profile=False)
    for bad in ({"accepted_crops": []}, {"accepted_crops": ["gold"]}, {"required_tonnes": -5}, {"max_radius_km": 9999},
                {"available_from": "2030-01-02", "available_to": "2030-01-01"}, {"available_from": "2020-01-01", "available_to": "2020-02-01"},
                {"type": "nuclear"}, {"price_per_tonne": "free"}):
        assert c.post("/api/profile", buyer_profile(**bad)).status_code == 400, bad
    assert c.post("/api/profile", buyer_profile()).status_code == 201

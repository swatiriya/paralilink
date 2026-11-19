from datetime import timedelta
import pytest
from bson import ObjectId
from .conftest import now

ANY = ObjectId()
LISTING = {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4, "pickup_date": (now + timedelta(days=10)).date().isoformat()}

# (method, url, body)  ->  which roles may call it
FARMER_ONLY = [("post", "/api/listings", LISTING), ("patch", f"/api/listings/{ANY}", {"quantity_tonnes": 5}),
               ("delete", f"/api/listings/{ANY}", None), ("get", f"/api/listings/{ANY}/buyers", None),
               ("post", f"/api/listings/{ANY}/book", {"buyer_id": str(ANY)}), ("get", "/api/buyers", None)]
BUYER_ONLY = [("post", f"/api/pickups/{ANY}/collect", None)]
BOTH = [("get", "/api/listings", None), ("get", "/api/pickups", None), ("get", "/api/overview", None),
        ("get", "/api/crops", None), ("get", "/api/impact", None)]


def call(c, m, url, body):
    return getattr(c, m)(url) if m == "get" else getattr(c, m)(url, body) if m != "delete" else c.delete(url)


@pytest.mark.parametrize("m,url,body", BUYER_ONLY + FARMER_ONLY)
def test_unauthenticated_users_get_401(client, m, url, body):
    assert call(client, m, url, body).status_code == 401


@pytest.mark.parametrize("m,url,body", FARMER_ONLY)
def test_buyers_are_forbidden_from_farmer_routes(signup, m, url, body):
    assert call(signup("buyer"), m, url, body).status_code == 403


@pytest.mark.parametrize("m,url,body", BUYER_ONLY)
def test_farmers_are_forbidden_from_buyer_routes(signup, m, url, body):
    assert call(signup("farmer"), m, url, body).status_code == 403


@pytest.mark.parametrize("role", ["farmer", "buyer"])
@pytest.mark.parametrize("m,url,body", BOTH)
def test_shared_routes_open_to_both_roles(signup, role, m, url, body):
    assert call(signup(role), m, url, body).status_code == 200


@pytest.mark.parametrize("m,url,body", FARMER_ONLY[:3] + FARMER_ONLY[4:5])
def test_profile_required_before_acting(signup, m, url, body):
    assert call(signup("farmer", profile=False), m, url, body).status_code == 403


def test_role_cannot_be_chosen_via_profile_or_escalated(signup, client):
    c = signup("buyer")
    assert c.post("/api/profile", {"role": "farmer"}).status_code in (400, 409)
    assert c.get("/api/me").json["role"] == "buyer"


def test_farmer_cannot_touch_another_farmers_listing(signup, D, mk_buyer):
    a, b = signup("farmer"), signup("farmer")
    a.post("/api/listings", LISTING)
    lid = a.get("/api/listings").json[0]["_id"]
    buyer = str(mk_buyer(0.1))
    assert b.get("/api/listings").json == []
    assert b.patch(f"/api/listings/{lid}", {"quantity_tonnes": 1}).status_code == 404
    assert b.get(f"/api/listings/{lid}/buyers").status_code == 404
    assert b.post(f"/api/listings/{lid}/book", {"buyer_id": buyer}).status_code == 404
    b.delete(f"/api/listings/{lid}")
    doc = D.db.listings.find_one({"_id": ObjectId(lid)})
    assert doc and doc["quantity_tonnes"] == 10 and doc["status"] == "open"


def test_buyer_cannot_collect_or_see_another_buyers_pickup(signup, D, mk_listing):
    f, b1, b2 = signup("farmer"), signup("buyer"), signup("buyer")
    f.post("/api/listings", LISTING)
    lid = f.get("/api/listings").json[0]["_id"]
    f.post(f"/api/listings/{lid}/book", {"buyer_id": str(D.db.buyers.find_one({"company": {"$exists": True}}, sort=[("_id", 1)])["_id"])})
    owner = b1 if b1.get("/api/pickups").json else b2
    other = b2 if owner is b1 else b1
    pid = owner.get("/api/pickups").json[0]["_id"]
    assert other.get("/api/pickups").json == []
    assert other.post(f"/api/pickups/{pid}/collect").json == {"ok": False}
    assert D.db.pickups.find_one({"_id": ObjectId(pid)})["status"] == "scheduled"
    assert owner.post(f"/api/pickups/{pid}/collect").json == {"ok": True}


@pytest.mark.parametrize("m,url,body", [("post", "/api/logout", None), ("post", "/api/listings", LISTING), ("patch", f"/api/listings/{ANY}", {"quantity_tonnes": 5}),
                                         ("delete", f"/api/listings/{ANY}", None), ("post", f"/api/pickups/{ANY}/collect", None)])
def test_state_changing_requests_need_csrf_token(signup, m, url, body):
    c = signup("farmer")
    assert c.send(m, url, body, csrf=False).status_code == 403
    c.csrf = "forged"
    assert c.send(m, url, body).status_code == 403


def test_security_headers_present(client):
    h = client.get("/api/districts").headers
    csp = h["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff" and h["Cache-Control"] == "no-store"
    assert "Content-Security-Policy" in client.get("/").headers


def test_mongo_operator_injection_in_ids_and_bodies(signup):
    c = signup("farmer")
    assert c.patch("/api/listings/%7B%22%24ne%22%3A1%7D", {"quantity_tonnes": 5}).status_code == 400
    assert c.post(f"/api/listings/{ANY}/book", {"buyer_id": {"$ne": None}}).status_code in (400, 404)

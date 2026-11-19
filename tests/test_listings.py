from datetime import date, timedelta
import pytest
from bson import ObjectId

D10 = (date.today() + timedelta(days=10)).isoformat()
D20 = (date.today() + timedelta(days=20)).isoformat()
GOOD = {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4, "pickup_date": D10}


def own_listing_id(c):
    return c.get("/api/listings").json[0]["_id"]


def test_create_and_list_own_listings(signup):
    c = signup("farmer")
    assert c.post("/api/listings", GOOD).status_code == 201
    rows = c.get("/api/listings").json
    assert len(rows) == 1 and rows[0]["status"] == "open" and rows[0]["quantity_tonnes"] == 10 and "location" not in rows[0]


@pytest.mark.parametrize("bad", [
    {"quantity_tonnes": -3}, {"quantity_tonnes": 0}, {"quantity_tonnes": "nan"}, {"quantity_tonnes": "abc"}, {"quantity_tonnes": 99999},
    {"quantity_tonnes": True}, {"crop_type": "gold"}, {"crop_type": {"$ne": 1}}, {"acreage": 0}, {"pickup_date": "2020-01-01"},
    {"pickup_date": "tomorrow"}, {"pickup_date": (date.today() + timedelta(days=400)).isoformat()}, {"pickup_date": None},
])
def test_listing_validation(signup, bad):
    assert signup("farmer").post("/api/listings", {**GOOD, **bad}).status_code == 400


def test_quantity_is_rounded_to_two_decimals(signup):
    c = signup("farmer")
    c.post("/api/listings", {**GOOD, "quantity_tonnes": "12.3456"})
    assert c.get("/api/listings").json[0]["quantity_tonnes"] == 12.35


def test_listing_inherits_location_source_from_farmer(signup, D):
    c = signup("farmer")
    c.post("/api/listings", GOOD)
    assert D.db.listings.find_one()["location_source"] == D.db.farmers.find_one()["location_source"]


def test_edit_own_open_listing(signup, D):
    c = signup("farmer")
    c.post("/api/listings", GOOD)
    lid = own_listing_id(c)
    r = c.patch(f"/api/listings/{lid}", {"quantity_tonnes": "12.345", "pickup_date": D20, "crop_type": "wheat", "status": "collected"})
    assert r.status_code == 200 and "location" not in r.json
    doc = D.db.listings.find_one({"_id": ObjectId(lid)})
    assert doc["quantity_tonnes"] == 12.35 and doc["pickup_date"].date().isoformat() == D20
    assert doc["crop_type"] == "paddy" and doc["status"] == "open"        # mass-assignment ignored


@pytest.mark.parametrize("body", [{}, {"quantity_tonnes": 0}, {"quantity_tonnes": "x"}, {"pickup_date": "2020-01-01"}, {"pickup_date": "nope"}])
def test_edit_validation(signup, body):
    c = signup("farmer")
    c.post("/api/listings", GOOD)
    assert c.patch(f"/api/listings/{own_listing_id(c)}", body).status_code == 400


def test_edit_bad_id_and_unknown_listing(signup):
    c = signup("farmer")
    assert c.patch("/api/listings/not-an-id", {"quantity_tonnes": 5}).status_code == 400
    assert c.patch(f"/api/listings/{ObjectId()}", {"quantity_tonnes": 5}).status_code == 404


def test_delete_own_open_listing(signup, D):
    c = signup("farmer")
    c.post("/api/listings", GOOD)
    c.delete(f"/api/listings/{own_listing_id(c)}")
    assert D.db.listings.count_documents({}) == 0


def test_farmer_without_profile_cannot_post(signup):
    assert signup("farmer", profile=False).post("/api/listings", GOOD).status_code == 403


def test_buyer_sees_nearby_open_listings_with_eligibility(signup, mk_farmer, mk_listing):
    f = mk_farmer()
    mk_listing(f, 10.0, "paddy"); mk_listing(f, 10.0, "wheat")
    b = signup("buyer")                      # accepts paddy only
    rows = {r["crop_type"]: r for r in b.get("/api/listings").json}
    assert rows["paddy"]["eligible"] is True and rows["wheat"]["eligible"] is False
    assert "phone" in rows["paddy"] and rows["paddy"]["distance_km"] >= 0


def test_buyer_does_not_see_non_open_listings(signup, mk_farmer, mk_listing):
    f = mk_farmer()
    mk_listing(f, 5.0, status="matched"); mk_listing(f, 5.0, status="collected")
    assert signup("buyer").get("/api/listings").json == []

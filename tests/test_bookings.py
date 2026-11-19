from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import mock

import pytest
from bson import ObjectId
from pymongo.collection import Collection
from pymongo.errors import AutoReconnect

from .conftest import now


def demand(D, b): return D.db.buyers.find_one({"_id": b})["required_tonnes"]
def status(D, l): return D.db.listings.find_one({"_id": l})["status"]


def test_booking_updates_listing_demand_and_creates_pickup(D, mk_farmer, mk_buyer, mk_listing):
    f, b = mk_farmer(), mk_buyer(0.1, required_tonnes=100.0)
    lid = mk_listing(f, 12.5)
    r = D.book(lid, b, farmer_id=f)
    assert r["buyer"] == "Buyer Co" and demand(D, b) == 87.5 and status(D, lid) == "matched"
    p = D.db.pickups.find_one({"listing_id": lid})
    assert p["status"] == "scheduled" and p["quantity_tonnes"] == 12.5 and p["final_price"] == 12.5 * 2000


def test_cannot_book_twice(D, mk_farmer, mk_buyer, mk_listing):
    f, b1, b2 = mk_farmer(), mk_buyer(0.1, required_tonnes=100.0), mk_buyer(0.1, required_tonnes=100.0)
    lid = mk_listing(f, 12.5)
    assert D.book(lid, b1) and D.book(lid, b1) is None and D.book(lid, b2) is None
    assert demand(D, b1) == 87.5 and demand(D, b2) == 100.0 and D.db.pickups.count_documents({}) == 1


@pytest.mark.parametrize("why", ["wrong_crop", "wrong_farmer", "too_little_demand", "out_of_radius"])
def test_ineligible_bookings_change_nothing(D, mk_farmer, mk_buyer, mk_listing, why):
    f = mk_farmer()
    lid = mk_listing(f, 10.0)
    kw = {"wrong_crop": dict(accepted_crops=["wheat"]), "too_little_demand": dict(required_tonnes=5.0),
          "out_of_radius": dict(max_radius_km=1.0), "wrong_farmer": {}}[why]
    b = mk_buyer(0.3 if why == "out_of_radius" else 0.1, **kw)
    before = demand(D, b)
    assert D.book(lid, b, farmer_id=ObjectId() if why == "wrong_farmer" else f) is None
    assert demand(D, b) == before and status(D, lid) == "open" and D.db.pickups.count_documents({}) == 0


def test_race_many_buyers_one_listing(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer(), 8.0)
    bs = [mk_buyer(0.05 + i * 0.001, required_tonnes=500.0) for i in range(20)]
    with ThreadPoolExecutor(20) as ex:
        res = list(ex.map(lambda b: D.book(lid, b), bs))
    assert sum(1 for x in res if x) == 1
    assert abs(sum(500.0 - demand(D, b) for b in bs) - 8.0) < 1e-9          # exactly 8 t consumed in total
    assert D.db.pickups.count_documents({"listing_id": lid}) == 1


def test_race_one_buyer_limited_demand(D, mk_farmer, mk_buyer, mk_listing):
    f, b = mk_farmer(), mk_buyer(0.1, required_tonnes=10.0)
    ls = [mk_listing(f, 4.0) for _ in range(8)]
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda l: D.book(l, b), ls))
    n = sum(1 for x in res if x)
    assert n == 2 and demand(D, b) == 10.0 - 4.0 * n and sum(status(D, l) == "matched" for l in ls) == n


def test_stray_pickup_row_rolls_back(D, mk_farmer, mk_buyer, mk_listing):
    f, b = mk_farmer(), mk_buyer(0.1, required_tonnes=50.0)
    lid = mk_listing(f, 6.0)
    D.db.pickups.insert_one({"listing_id": lid, "buyer_id": ObjectId(), "quantity_tonnes": 6.0, "distance_km": 1.0,
                             "final_price": 1.0, "status": "scheduled", "scheduled_date": now})
    assert D.book(lid, b) is None and demand(D, b) == 50.0 and status(D, lid) == "open"


@pytest.mark.parametrize("exc", [RuntimeError("boom"), AutoReconnect("connection lost")])
def test_crash_while_creating_pickup_rolls_back(D, mk_farmer, mk_buyer, mk_listing, exc):
    f, b = mk_farmer(), mk_buyer(0.1, required_tonnes=50.0)
    lid = mk_listing(f, 7.0)
    real = Collection.insert_one
    def flaky(self, *a, **k):
        if self.name == "pickups": raise exc
        return real(self, *a, **k)
    with mock.patch.object(Collection, "insert_one", flaky), pytest.raises(type(exc)):
        D.book(lid, b)
    assert demand(D, b) == 50.0 and status(D, lid) == "open"


def test_crash_while_reserving_demand_reopens_listing(D, mk_farmer, mk_buyer, mk_listing):
    f, b = mk_farmer(), mk_buyer(0.1, required_tonnes=50.0)
    lid = mk_listing(f, 7.0)
    real = Collection.update_one
    def flaky(self, flt, upd, *a, **k):
        if self.name == "buyers": raise AutoReconnect("lost")
        return real(self, flt, upd, *a, **k)
    with mock.patch.object(Collection, "update_one", flaky), pytest.raises(AutoReconnect):
        D.book(lid, b)
    assert demand(D, b) == 50.0 and status(D, lid) == "open"


def test_buyer_beyond_top_n_nearest_is_still_bookable(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer(), 5.0)
    for i in range(60):
        mk_buyer(0.001 * (i + 1), company=f"Near{i:02d}")
    far = mk_buyer(0.8, company="FarButEligible", max_radius_km=200.0)
    assert D.book(lid, far) is not None


def test_edit_between_check_and_claim_aborts_booking(D, mk_farmer, mk_buyer, mk_listing, monkeypatch):
    lid, b = mk_listing(mk_farmer(), 10.0), mk_buyer(0.1, required_tonnes=100.0)
    real = D.candidates
    def sneaky(l, *a, **k):
        out = real(l, *a, **k)
        D.db.listings.update_one({"_id": l["_id"]}, {"$set": {"quantity_tonnes": 99.0}})
        return out
    monkeypatch.setattr(D, "candidates", sneaky)
    assert D.book(lid, b) is None and demand(D, b) == 100.0 and status(D, lid) == "open"


def test_booking_uses_edited_quantity_and_locks_listing(signup, mk_buyer, D):
    f = signup("farmer")
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4,
                              "pickup_date": (now + timedelta(days=10)).date().isoformat()})
    lid = f.get("/api/listings").json[0]["_id"]
    b = mk_buyer(0.1, required_tonnes=100.0)
    f.patch(f"/api/listings/{lid}", {"quantity_tonnes": 15})
    assert f.post(f"/api/listings/{lid}/book", {"buyer_id": str(b)}).status_code == 200
    assert demand(D, b) == 85.0
    assert f.patch(f"/api/listings/{lid}", {"quantity_tonnes": 1}).status_code == 404     # booked: no edits
    f.delete(f"/api/listings/{lid}")
    assert D.db.listings.count_documents({"_id": ObjectId(lid)}) == 1                       # booked: no delete


def test_api_double_booking_is_409(signup, mk_buyer):
    f = signup("farmer")
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4,
                              "pickup_date": (now + timedelta(days=10)).date().isoformat()})
    lid = f.get("/api/listings").json[0]["_id"]
    a, b = mk_buyer(0.1), mk_buyer(0.1)
    assert f.post(f"/api/listings/{lid}/book", {"buyer_id": str(a)}).status_code == 200
    assert f.post(f"/api/listings/{lid}/book", {"buyer_id": str(b)}).status_code == 409
    assert f.post(f"/api/listings/{lid}/book", {"buyer_id": "garbage"}).status_code == 400


def test_pickup_lifecycle_collect(signup, mk_farmer, mk_listing, D):
    f = signup("farmer")
    b = signup("buyer")
    bid = D.db.buyers.find_one()["_id"]
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4,
                              "pickup_date": (now + timedelta(days=10)).date().isoformat()})
    lid = f.get("/api/listings").json[0]["_id"]
    assert f.post(f"/api/listings/{lid}/book", {"buyer_id": str(bid)}).status_code == 200
    pick = b.get("/api/pickups").json
    assert len(pick) == 1 and pick[0]["status"] == "scheduled" and pick[0]["farmer"]
    pid = pick[0]["_id"]
    assert b.post(f"/api/pickups/{pid}/collect").json == {"ok": True}
    assert D.db.listings.find_one({"_id": ObjectId(lid)})["status"] == "collected"
    assert b.post(f"/api/pickups/{pid}/collect").json == {"ok": False}                      # idempotent

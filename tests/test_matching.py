import math
from datetime import timedelta
import pytest
from bson import ObjectId
from .conftest import LUDHIANA, now


def haversine(a, b, R=6378.1):
    la1, lo1, la2, lo2 = map(math.radians, (a[1], a[0], b[1], b[0]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def names(D, listing_id, **kw):
    return [c["company"] for c in D.candidates(D.db.listings.find_one({"_id": listing_id}), 50, **kw)]


def test_2dsphere_indexes_exist(D):
    assert D.verify_geo_indexes() == {"buyers": True, "listings": True}


def test_geonear_distance_matches_haversine(D, mk_buyer):
    for i, (dlat, dlng) in enumerate([(0.05, 0), (0.3, 0.1), (-0.7, 0.4), (1.4, -0.9)]):
        mk_buyer(company=f"G{i}", location={"type": "Point", "coordinates": [LUDHIANA[0] + dlng, LUDHIANA[1] + dlat]})
    rows = list(D.db.buyers.aggregate([{"$geoNear": {"near": D.point(*LUDHIANA), "distanceField": "d", "spherical": True}}]))
    assert len(rows) == 4 and [r["d"] for r in rows] == sorted(r["d"] for r in rows)
    for r in rows:
        assert abs(r["d"] / 1000 - haversine(LUDHIANA, r["location"]["coordinates"])) < 0.3


def test_matching_rules(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer(), q=10.0, crop="paddy", days=10)
    mk_buyer(0.10, company="OK-near")
    mk_buyer(0.50, company="OK-far", max_radius_km=80.0)                                   # ~55 km, reach 80
    mk_buyer(0.20, company="OK-demand-equals-qty", required_tonnes=10.0)
    mk_buyer(0.10, company="BAD-crop", accepted_crops=["wheat", "cotton"])
    mk_buyer(0.10, company="BAD-demand", required_tonnes=9.9)
    mk_buyer(0.10, company="BAD-depleted", required_tonnes=0.0)
    mk_buyer(0.10, company="BAD-not-yet", available_from=now + timedelta(days=11), available_to=now + timedelta(days=60))
    mk_buyer(0.10, company="BAD-closed", available_from=now - timedelta(days=30), available_to=now + timedelta(days=9))
    mk_buyer(0.50, company="BAD-radius", max_radius_km=40.0)                               # ~55 km away, reach 40
    assert names(D, lid) == ["OK-near", "OK-demand-equals-qty", "OK-far"]                  # eligible only, nearest first


def test_window_edges_are_inclusive(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer(), days=10)
    mk_buyer(0.1, company="starts-on-pickup", available_from=now + timedelta(days=10), available_to=now + timedelta(days=30))
    mk_buyer(0.1, company="ends-on-pickup", available_from=now - timedelta(days=30), available_to=now + timedelta(days=10))
    assert sorted(names(D, lid)) == ["ends-on-pickup", "starts-on-pickup"]


def test_candidates_can_be_limited_to_one_buyer(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer())
    a, b = mk_buyer(0.1, company="Buyer-A"), mk_buyer(0.2, company="Buyer-B", accepted_crops=["wheat"])
    assert names(D, lid, buyer_id=a) == ["Buyer-A"] and names(D, lid, buyer_id=b) == []


def test_returned_distance_never_exceeds_radius(D, mk_farmer, mk_buyer, mk_listing):
    lid = mk_listing(mk_farmer())
    for i in range(10):
        mk_buyer(0.05 * i, max_radius_km=15.0 + 5 * i)
    for c in D.candidates(D.db.listings.find_one({"_id": lid}), 50):
        assert c["distance_km"] <= c["max_radius_km"]


def test_buyer_ranking_endpoint(signup, mk_buyer):
    from .conftest import farmer_profile
    f = signup("farmer", profile=farmer_profile(lat=str(LUDHIANA[1]), lng=str(LUDHIANA[0])))   # exact GPS => deterministic distances
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4,
                              "pickup_date": (now + timedelta(days=10)).date().isoformat()})
    mk_buyer(0.05, company="Near", price_per_tonne=2400.0)
    mk_buyer(0.40, company="Far", price_per_tonne=1500.0, max_radius_km=60.0)
    lid = f.get("/api/listings").json[0]["_id"]
    r = f.get(f"/api/listings/{lid}/buyers").json
    assert {x["company"] for x in r} == {"Near", "Far"}
    assert all(0 <= x["match_score"] <= 100 and x["ml_ranked"] for x in r)
    assert [x["match_score"] for x in r] == sorted((x["match_score"] for x in r), reverse=True)
    assert r[0]["company"] == "Near"                                    # closer + better price ranks first


def test_ranking_falls_back_to_distance_if_model_fails(signup, mk_buyer, A, monkeypatch):
    def boom(*a, **k): raise RuntimeError("model file corrupt")
    monkeypatch.setattr(A, "rank_buyers", boom)
    f = signup("farmer")
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4,
                              "pickup_date": (now + timedelta(days=10)).date().isoformat()})
    mk_buyer(0.30, company="Far"); mk_buyer(0.05, company="Near")
    r = f.get(f"/api/listings/{f.get('/api/listings').json[0]['_id']}/buyers")
    assert r.status_code == 200 and [x["company"] for x in r.json] == ["Near", "Far"] and not r.json[0]["ml_ranked"]


def test_ml_model_ranks_better_offer_higher():
    from datetime import datetime, timezone
    from ml.predict import rank_buyers
    listing = {"crop_type": "paddy", "quantity_tonnes": 20, "pickup_date": datetime.now(timezone.utc) + timedelta(days=10)}
    good = {"company": "good", "type": "biogas", "price_per_tonne": 2400, "required_tonnes": 2500, "max_radius_km": 120, "distance_km": 10}
    bad = {"company": "bad", "type": "cardboard", "price_per_tonne": 1400, "required_tonnes": 300, "max_radius_km": 80, "distance_km": 75}
    r = rank_buyers(listing, [bad, good])
    assert [x["company"] for x in r] == ["good", "bad"] and r[0]["acceptance_probability"] > r[1]["acceptance_probability"]
    assert rank_buyers(listing, []) == []

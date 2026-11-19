import pytest
from .conftest import LUDHIANA, farmer_profile, buyer_profile


def test_profile_without_gps_is_labelled_simulated_and_near_district(signup, D):
    signup("farmer", profile=farmer_profile(district="Ludhiana"))
    f = D.db.farmers.find_one()
    lng, lat = f["location"]["coordinates"]
    assert f["location_source"] == D.LOC_SIM and abs(lng - D.DISTRICTS["Ludhiana"][0]) <= 0.15 and abs(lat - D.DISTRICTS["Ludhiana"][1]) <= 0.15


def test_profile_with_gps_is_labelled_gps_and_exact(signup, D):
    signup("buyer", profile=buyer_profile(lat="30.5", lng="75.5"))
    b = D.db.buyers.find_one()
    assert b["location_source"] == D.LOC_GPS and b["location"]["coordinates"] == [75.5, 30.5]


def test_listing_and_pickup_carry_the_label(signup, D, mk_buyer):
    f = signup("farmer")
    from datetime import date, timedelta
    f.post("/api/listings", {"crop_type": "paddy", "quantity_tonnes": 10, "acreage": 4, "pickup_date": (date.today() + timedelta(days=9)).isoformat()})
    lid = f.get("/api/listings").json[0]["_id"]
    assert D.db.listings.find_one()["location_source"] == D.LOC_SIM
    b = mk_buyer(0.1)                                                     # exact (gps) buyer, simulated farmer
    assert f.get(f"/api/listings/{lid}/buyers").json[0]["distance_approx"] is True
    f.post(f"/api/listings/{lid}/book", {"buyer_id": str(b)})
    assert D.db.pickups.find_one()["distance_simulated"] is True
    assert f.get("/api/pickups").json[0]["distance_simulated"] is True
    assert f.get("/api/impact").json["distances_approximate"] is False   # nothing collected yet
    D.db.pickups.update_one({}, {"$set": {"status": "collected"}})
    assert f.get("/api/impact").json["distances_approximate"] is True    # collected, but distance was simulated


def test_distance_is_exact_only_when_both_sides_share_gps(signup, D, mk_buyer, mk_farmer, mk_listing):
    from datetime import date, timedelta
    fid = mk_farmer(location_source="gps")
    lid = mk_listing(fid, 10.0, location_source="gps")
    b = mk_buyer(0.1, location_source="gps")
    assert D.candidates(D.db.listings.find_one({"_id": lid}), 5)[0]["location_source"] == "gps"
    D.book(lid, b)
    assert D.db.pickups.find_one()["distance_simulated"] is False
    lid2 = mk_listing(fid, 10.0, location_source="district_simulated")
    D.book(lid2, b)
    assert D.db.pickups.find_one({"listing_id": lid2})["distance_simulated"] is True


def test_schema_rejects_unknown_location_source(mk_farmer):
    from pymongo.errors import WriteError
    with pytest.raises(WriteError):
        mk_farmer(location_source="made_up")


def test_near_is_documented_as_simulated():
    import db
    assert "SIMULATED" in db.near.__doc__ and set(db.LOC_SOURCES) == {"gps", "district_simulated", "seed_demo"}

import collections
import random

import emissions
from .conftest import now


def seed_known(mk_farmer, mk_listing):
    fl, fs = mk_farmer("9300000001", district="Ludhiana"), mk_farmer("9300000002", district="Sangrur")
    mk_farmer("9300000003", district="Patiala")                                   # farmer with no listings
    for q, c, st in [(10.1, "paddy", "open"), (5.2, "paddy", "matched"), (3.3, "wheat", "collected")]:
        mk_listing(fl, q, c, status=st)
    for q, c, st in [(7.7, "wheat", "open"), (2.2, "cotton", "matched")]:
        mk_listing(fs, q, c, status=st)


def test_district_wise_aggregation(signup, mk_farmer, mk_listing):
    seed_known(mk_farmer, mk_listing)
    r = signup("farmer").get("/api/overview").json
    assert r == [{"_id": "Ludhiana", "listed": 18.6, "placed": 8.5}, {"_id": "Sangrur", "listed": 9.9, "placed": 2.2}]


def test_crop_wise_aggregation(signup, mk_farmer, mk_listing):
    seed_known(mk_farmer, mk_listing)
    r = signup("farmer").get("/api/crops").json
    assert r == [{"_id": "paddy", "tonnes": 15.3, "count": 2}, {"_id": "wheat", "tonnes": 11.0, "count": 2}, {"_id": "cotton", "tonnes": 2.2, "count": 1}]


def test_district_and_crop_totals_agree(D, mk_farmer, mk_listing):
    seed_known(mk_farmer, mk_listing)
    assert round(sum(x["listed"] for x in D.district_summary()), 2) == round(sum(x["tonnes"] for x in D.crop_summary()), 2) == 28.5


def test_aggregations_match_independent_recompute_on_random_data(D, mk_farmer, mk_listing):
    rnd = random.Random(1)
    districts = ["Ludhiana", "Sangrur", "Patiala", "Moga"]
    farmers = [(mk_farmer(f"91000000{i:02d}", district=districts[i % 4]), districts[i % 4]) for i in range(8)]
    dl, dp, cr, cc = collections.defaultdict(float), collections.defaultdict(float), collections.defaultdict(float), collections.Counter()
    for _ in range(80):
        fid, dist = rnd.choice(farmers)
        q, crop, st = round(rnd.uniform(0.5, 60), 1), rnd.choice(["paddy", "wheat", "cotton", "sugarcane"]), rnd.choice(["open", "matched", "collected"])
        mk_listing(fid, q, crop, status=st)
        dl[dist] += q; cr[crop] += q; cc[crop] += 1
        if st != "open": dp[dist] += q
    assert {r["_id"]: (r["listed"], r["placed"]) for r in D.district_summary()} == {d: (round(dl[d], 2), round(dp[d], 2)) for d in dl}
    assert {r["_id"]: (r["tonnes"], r["count"]) for r in D.crop_summary()} == {c: (round(cr[c], 2), cc[c]) for c in cr}


def test_empty_database_gives_empty_analytics(signup):
    c = signup("farmer")
    assert c.get("/api/overview").json == [] and c.get("/api/crops").json == []
    r = c.get("/api/impact").json
    assert r["collected_tonnes"] == 0 and r["co2e_avoided_t"] == 0


def test_impact_counts_only_collected_stubble(signup, D, mk_farmer, mk_buyer, mk_listing):
    f, b = mk_farmer(), mk_buyer()
    for q, st, km in [(100.0, "collected", 40.0), (50.0, "scheduled", 10.0), (30.0, "cancelled", 5.0)]:
        l = mk_listing(f, q, status="matched")
        D.db.pickups.insert_one({"listing_id": l, "buyer_id": b, "quantity_tonnes": q, "distance_km": km, "final_price": 1.0,
                                 "status": st, "scheduled_date": now, "distance_simulated": False})
    r = signup("farmer").get("/api/impact").json
    assert r["collected_tonnes"] == 100 and r["committed_tonnes"] == 150
    assert r["co2e_avoided_t"] == round(emissions.avoided_co2e_t(100) - emissions.transport_co2e_t(100 * 40), 2)
    assert r["co2e_avoided_gross_t"] == 13.01 and r["transport_co2e_t"] == 0.57 and r["co2e_avoided_t"] == 12.44
    assert r["distances_approximate"] is False and r["assumptions"]["biogenic_co2_counted"] is False

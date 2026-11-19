
import logging
import random
from datetime import datetime, timezone

from pymongo import MongoClient, GEOSPHERE, ReturnDocument
from pymongo.errors import (CollectionInvalid, DuplicateKeyError, OperationFailure, PyMongoError,
                            ServerSelectionTimeoutError)

from config import Config
import emissions

log = logging.getLogger(__name__)

Config.validate()

client = MongoClient(
    Config.MONGODB_URI,
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=5000
)

try:
    client.admin.command("ping")
except ServerSelectionTimeoutError:
    raise RuntimeError("Cannot reach MongoDB. Is it running, and is MONGODB_URI in .env correct? "
                       "(Atlas: check the IP access list and credentials.)") from None
db = client[Config.DB_NAME]


# Approximate district CENTRES (not exact). Used for demo data and as a fallback location - see near().
DISTRICTS = {  # name: (longitude, latitude)
    "Ludhiana": (75.857, 30.901), "Sangrur": (75.842, 30.246), "Patiala": (76.387, 30.340),
    "Bathinda": (74.946, 30.211), "Amritsar": (74.872, 31.634), "Jalandhar": (75.576, 31.326),
    "Moga": (75.167, 30.817), "Ferozepur": (74.622, 30.933)}
CROPS = ["paddy", "wheat", "cotton", "sugarcane"]
TYPES = ["biogas", "biomass", "brick_kiln", "cardboard"]

def point(lng, lat):
    return {"type": "Point", "coordinates": [float(lng), float(lat)]}

# Where a stored location came from. Anything other than "gps" is APPROXIMATE, so every distance
# derived from it is approximate too and the UI labels it as such.
LOC_GPS = "gps"                      # coordinates shared by the user's device
LOC_SIM = "district_simulated"       # user skipped GPS: random point within ~15 km of the district centre
LOC_SEED = "seed_demo"               # created by seed.py
LOC_SOURCES = [LOC_GPS, LOC_SIM, LOC_SEED]


def near(district):
    """SIMULATED location: a random point within ~0.15 degrees (~15 km) of the district centre.
    It is NOT the user's real position. Callers must store location_source = LOC_SIM (or LOC_SEED)."""
    lng, lat = DISTRICTS[district]
    return point(lng + random.uniform(-.15, .15), lat + random.uniform(-.15, .15))

def day(s):
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)

# GeoJSON Point: [longitude, latitude] with valid world bounds
_pt = {"bsonType": "object", "required": ["type", "coordinates"], "properties": {
    "type": {"enum": ["Point"]},
    "coordinates": {"bsonType": "array", "minItems": 2, "maxItems": 2, "items": [
        {"bsonType": "number", "minimum": -180, "maximum": 180},
        {"bsonType": "number", "minimum": -90, "maximum": 90}]}}}
_oid = {"bsonType": "objectId"}
def _n(lo, hi=None):
    d = {"bsonType": "number", "minimum": lo}
    if hi is not None: d["maximum"] = hi
    return d

SCHEMAS = {
    "users": {"required": ["name", "email", "role", "password_hash"], "properties": {
        "name": {"bsonType": "string", "minLength": 2, "maxLength": 80},
        "email": {"bsonType": "string", "maxLength": 254, "pattern": "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"},
        "role": {"enum": ["farmer", "buyer"]}, "password_hash": {"bsonType": "string"},
        "demo": {"bsonType": "bool"}}},
    "farmers": {"required": ["name", "phone", "village", "district", "location"], "properties": {
        "user_id": _oid, "name": {"bsonType": "string", "minLength": 2, "maxLength": 80},
        "phone": {"bsonType": "string", "pattern": "^[6-9][0-9]{9}$"},
        "village": {"bsonType": "string", "minLength": 2, "maxLength": 60}, "district": {"enum": list(DISTRICTS)},
        "machinery": {"bsonType": "array", "maxItems": 10, "items": {"bsonType": "string", "maxLength": 30}},
        "location": _pt, "location_source": {"enum": LOC_SOURCES}}},
    "buyers": {"required": ["company", "type", "required_tonnes", "price_per_tonne", "accepted_crops",
                            "max_radius_km", "available_from", "available_to", "district", "location"], "properties": {
        "user_id": _oid, "company": {"bsonType": "string", "minLength": 2, "maxLength": 80}, "type": {"enum": TYPES},
        "required_tonnes": _n(0, 1_000_000), "price_per_tonne": _n(0, 100_000),
        "max_radius_km": _n(1, 500),
        "accepted_crops": {"bsonType": "array", "minItems": 1, "maxItems": len(CROPS), "uniqueItems": True,
                           "items": {"enum": CROPS}},
        "available_from": {"bsonType": "date"}, "available_to": {"bsonType": "date"},
        "district": {"enum": list(DISTRICTS)}, "location": _pt, "location_source": {"enum": LOC_SOURCES}}},
    "listings": {"required": ["farmer_id", "crop_type", "quantity_tonnes", "acreage", "pickup_date", "status", "location", "created_at"], "properties": {
        "farmer_id": _oid, "crop_type": {"enum": CROPS}, "quantity_tonnes": _n(0.5, 10_000), "acreage": _n(0.1, 10_000),
        "pickup_date": {"bsonType": "date"}, "status": {"enum": ["open", "matched", "collected"]},
        "location": _pt, "location_source": {"enum": LOC_SOURCES}, "created_at": {"bsonType": "date"}}},
    "pickups": {"required": ["listing_id", "buyer_id", "quantity_tonnes", "distance_km", "final_price", "status", "scheduled_date"], "properties": {
        "listing_id": _oid, "buyer_id": _oid, "quantity_tonnes": _n(0.5, 10_000), "distance_km": _n(0), "final_price": _n(0),
        "status": {"enum": ["scheduled", "collected", "cancelled"]}, "scheduled_date": {"bsonType": "date"},
        "distance_simulated": {"bsonType": "bool"}}}}

# Rules JSON Schema cannot express (comparisons between two fields)
EXTRA_RULES = {"buyers": {"$expr": {"$lte": ["$available_from", "$available_to"]}}}


def _ensure_index(coll, keys, **opts):
    """create_index that rebuilds an existing index whose options changed
    (e.g. a plain index upgraded to unique) instead of crashing."""
    try:
        coll.create_index(keys, **opts)
    except OperationFailure as e:
        if e.code in (85, 86):  # same keys, different options
            for name, info in coll.index_information().items():
                if info["key"] == list(keys) and name != "_id_":
                    coll.drop_index(name)
            coll.create_index(keys, **opts)
        elif e.code == 11000:
            print(f"WARNING: could not make {coll.name}{list(keys)} unique - duplicates already exist.")
        else:
            raise
    except DuplicateKeyError:
        print(f"WARNING: could not make {coll.name}{list(keys)} unique - duplicates already exist.")


def init():
    for name, s in SCHEMAS.items():
        v = {"$jsonSchema": {"bsonType": "object", **s}, **EXTRA_RULES.get(name, {})}
        try:
            db.create_collection(name, validator=v, validationLevel="strict", validationAction="error")
        except CollectionInvalid:
            db.command("collMod", name, validator=v, validationLevel="strict", validationAction="error")

    has_user = {"user_id": {"$exists": True}}
    _ensure_index(db.users, [("email", 1)], unique=True)
    _ensure_index(db.farmers, [("phone", 1)], unique=True)
    # one profile per account (seeded farmers have no user_id, so partial)
    _ensure_index(db.farmers, [("user_id", 1)], unique=True, partialFilterExpression=has_user)
    _ensure_index(db.buyers, [("user_id", 1)], unique=True, partialFilterExpression=has_user)
    # geospatial matching ($geoNear needs a 2dsphere index)
    _ensure_index(db.buyers, [("location", GEOSPHERE)])
    _ensure_index(db.listings, [("location", GEOSPHERE)])
    _ensure_index(db.buyers, [("accepted_crops", 1), ("available_to", 1)])
    _ensure_index(db.listings, [("status", 1), ("created_at", -1)])
    _ensure_index(db.listings, [("farmer_id", 1), ("created_at", -1)])
    # a listing can only ever be booked once
    _ensure_index(db.pickups, [("listing_id", 1)], unique=True)
    _ensure_index(db.pickups, [("buyer_id", 1), ("scheduled_date", -1)])
    bad = [c for c, ok in verify_geo_indexes().items() if not ok]
    if bad:
        raise RuntimeError(f"Missing 2dsphere index on: {', '.join(bad)}")


def verify_geo_indexes():
    """{collection: True/False} - is there a 2dsphere index on `location`?"""
    res = {}
    for c in ("buyers", "listings"):
        res[c] = any(("location", "2dsphere") in info["key"] for info in db[c].index_information().values())
    return res


def candidates(l, limit=5, buyer_id=None):
    """Eligible buyers for listing `l`, nearest first. A buyer must
      1. accept the crop,
      2. have enough REMAINING demand (required_tonnes is decremented on booking),
      3. be collecting on the pickup date (availability window),
      4. have a pickup radius that reaches the farm (distance <= max_radius_km).
    `buyer_id` restricts the check to one buyer (used by book())."""
    q = {"accepted_crops": l["crop_type"],
         "required_tonnes": {"$gte": l["quantity_tonnes"]},
         "available_from": {"$lte": l["pickup_date"]},
         "available_to": {"$gte": l["pickup_date"]}}
    if buyer_id is not None:
        q["_id"] = buyer_id
    return list(db.buyers.aggregate([
        {"$geoNear": {"near": l["location"], "distanceField": "dist_m", "spherical": True, "query": q}},
        {"$match": {"$expr": {"$lte": ["$dist_m", {"$multiply": ["$max_radius_km", 1000]}]}}},
        {"$sort": {"dist_m": 1}}, {"$limit": limit},
        {"$addFields": {"distance_km": {"$round": [{"$divide": ["$dist_m", 1000]}, 1]}}},
        {"$project": {"company": 1, "type": 1, "price_per_tonne": 1, "required_tonnes": 1,
                      "max_radius_km": 1, "district": 1, "distance_km": 1, "location_source": 1}}]))


def book(lid, bid, farmer_id=None):
    """Book listing `lid` to buyer `bid`. Safe against double-booking and races:

      1. verify eligibility for THIS buyer (no top-N cut-off),
      2. atomically claim the listing (open -> matched) only if its quantity and
         date are unchanged since step 1  -> exactly one caller can win,
      3. atomically reserve the buyer's demand only if enough remains,
      4. create the pickup (unique per listing).
    If a later step fails, earlier steps are undone, so buyer demand and listing
    status never end up inconsistent. Returns a summary dict or None."""
    flt = {"_id": lid, "status": "open"}
    if farmer_id is not None:
        flt["farmer_id"] = farmer_id
    l = db.listings.find_one(flt)
    if not l:
        return None
    found = candidates(l, 1, buyer_id=bid)
    if not found:
        return None
    c, q = found[0], l["quantity_tonnes"]

    if not db.listings.find_one_and_update(
            {**flt, "quantity_tonnes": q, "pickup_date": l["pickup_date"]}, {"$set": {"status": "matched"}}):
        return None  # someone else booked/edited it meanwhile

    def safely(fn):
        try:
            fn()
        except PyMongoError:
            log.exception("Rollback step failed while booking listing %s - needs manual reconciliation", lid)

    reserved = False
    try:
        if not db.buyers.update_one({"_id": bid, "required_tonnes": {"$gte": q}},
                                    {"$inc": {"required_tonnes": -q}}).modified_count:
            safely(lambda: db.listings.update_one({"_id": lid, "status": "matched"}, {"$set": {"status": "open"}}))
            return None
        reserved = True
        pid = db.pickups.insert_one({"listing_id": lid, "buyer_id": bid, "quantity_tonnes": q,
                                     "distance_km": c["distance_km"], "final_price": round(q * c["price_per_tonne"], 2),
                                     "distance_simulated": l.get("location_source") != LOC_GPS or c.get("location_source") != LOC_GPS,
                                     "status": "scheduled", "scheduled_date": l["pickup_date"]}).inserted_id
    except Exception as e:  # ANY failure (duplicate, network, crash): undo whatever was done
        if reserved:
            safely(lambda: db.buyers.update_one({"_id": bid}, {"$inc": {"required_tonnes": q}}))
        safely(lambda: db.listings.update_one({"_id": lid, "status": "matched"}, {"$set": {"status": "open"}}))
        if isinstance(e, DuplicateKeyError):
            return None
        raise
    return {"pickup_id": pid, "buyer": c["company"], "distance_km": c["distance_km"],
            "date": l["pickup_date"].strftime("%d %b")}


def update_listing(lid, farmer_id, changes):
    """Edit quantity / pickup date of the farmer's OWN, still-open listing.
    Returns the updated listing or None (not found, not yours, or already booked)."""
    return db.listings.find_one_and_update(
        {"_id": lid, "farmer_id": farmer_id, "status": "open"}, {"$set": changes},
        projection={"location": 0}, return_document=ReturnDocument.AFTER)


def district_summary():
    """Tonnes listed and tonnes placed (matched or collected) per farmer district."""
    return list(db.listings.aggregate([
        {"$lookup": {"from": "farmers", "localField": "farmer_id", "foreignField": "_id", "as": "f"}}, {"$unwind": "$f"},
        {"$group": {"_id": "$f.district", "listed": {"$sum": "$quantity_tonnes"},
                    "placed": {"$sum": {"$cond": [{"$in": ["$status", ["matched", "collected"]]}, "$quantity_tonnes", 0]}}}},
        {"$project": {"listed": {"$round": ["$listed", 2]}, "placed": {"$round": ["$placed", 2]}}},
        {"$sort": {"listed": -1, "_id": 1}}]))


def crop_summary():
    """Total tonnes and number of listings per crop."""
    return list(db.listings.aggregate([
        {"$group": {"_id": "$crop_type", "tonnes": {"$sum": "$quantity_tonnes"}, "count": {"$sum": 1}}},
        {"$project": {"tonnes": {"$round": ["$tonnes", 2]}, "count": 1}},
        {"$sort": {"tonnes": -1, "_id": 1}}]))


def impact_summary():
    """CO2e estimate from pickups (see emissions.py / docs/CO2_METHODOLOGY.md)."""
    rows = {r["_id"]: r for r in db.pickups.aggregate([
        {"$match": {"status": {"$in": ["scheduled", "collected"]}}},
        {"$group": {"_id": "$status", "t": {"$sum": "$quantity_tonnes"},
                    "tkm": {"$sum": {"$multiply": ["$quantity_tonnes", "$distance_km"]}}}}])}
    done, sched = rows.get("collected", {}), rows.get("scheduled", {})
    res = emissions.estimate(done.get("t", 0), done.get("t", 0) + sched.get("t", 0), done.get("tkm", 0))
    # True if any COLLECTED pickup's distance came from a simulated/approximate location
    res["distances_approximate"] = bool(db.pickups.count_documents({"status": "collected", "distance_simulated": {"$ne": False}}))
    return res

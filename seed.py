"""Add demo data to the database.

SAFE BY DEFAULT: this script never deletes or overwrites anything.
  python seed.py          seeds only if the database has no farmers/buyers/listings yet
  python seed.py --add    appends demo data to a database that already has records
Demo login accounts are created only when DEMO_ACCOUNTS_ENABLED=true and DEMO_PASSWORD is set
in .env, and never in production.
"""
import argparse
import random
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError
from werkzeug.security import generate_password_hash

import db as D
from config import Config

ap = argparse.ArgumentParser(description="Add demo data (never deletes anything).")
ap.add_argument("--add", action="store_true", help="append even if the database already contains records")
args = ap.parse_args()

if Config.IS_PRODUCTION:
    raise SystemExit("Refusing to seed demo data when APP_ENV=production.")

D.init()
existing = {c: D.db[c].count_documents({}) for c in ("farmers", "buyers", "listings")}
if any(existing.values()) and not args.add:
    raise SystemExit(f"Database already has data {existing}. Nothing was changed.\n"
                     "Seeding never deletes records. Re-run with --add to append demo data.")

DEMO = Config.DEMO_ACCOUNTS_ENABLED and bool(Config.DEMO_PASSWORD)
random.seed(7)
now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def demo_user(name, email, role):
    """Create the demo login if absent. Never touches a real account that happens to share the email."""
    u = D.db.users.find_one({"email": email})
    if u is None:
        h = generate_password_hash(Config.DEMO_PASSWORD)
        return D.db.users.insert_one({"name": name, "email": email, "role": role, "password_hash": h, "demo": True}).inserted_id
    if not u.get("demo"):
        print(f"Skipped {email}: a non-demo account already uses it.")
        return None
    return u["_id"]


def free_user(uid, coll):
    return uid if uid and not coll.find_one({"user_id": uid}) else None


fu = demo_user("Gurpreet Dhillon", "farmer@paralilink.in", "farmer") if DEMO else None
bu = demo_user("Sangrur Biogas Manager", "buyer@paralilink.in", "buyer") if DEMO else None
fu, bu = free_user(fu, D.db.farmers), free_user(bu, D.db.buyers)

first = ["Gurpreet", "Harjinder", "Balwinder", "Jaswant", "Manjit", "Sukhdev", "Amarjit", "Kuldeep", "Raghbir", "Tarsem"]
last = ["Singh", "Dhillon", "Sidhu", "Gill", "Brar", "Grewal", "Sandhu", "Randhawa"]
villages = ["Raikot", "Dakha", "Doraha", "Samrala", "Payal", "Dhuri", "Sunam", "Rampura", "Talwandi", "Nabha", "Sohian", "Kot Kalan"]
used = {f["phone"] for f in D.db.farmers.find({}, {"phone": 1})}


def phone():
    while True:
        p = random.choice("6789") + "".join(random.choices("0123456789", k=9))
        if p not in used:
            used.add(p)
            return p


farmers = []
for i in range(40):
    d = "Ludhiana" if i == 0 else random.choice(list(D.DISTRICTS))
    farmers.append({"name": f"{random.choice(first)} {random.choice(last)}", "district": d, "village": random.choice(villages),
        "phone": phone(), "machinery": random.sample(["Baler", "Tractor", "Happy Seeder", "Super SMS", "Rake"], random.randint(1, 3)),
        "location": D.near(d), "location_source": D.LOC_SEED})
farmers[0].update({"name": "Gurpreet Dhillon", "machinery": ["Baler", "Tractor"]})
if fu:
    farmers[0]["user_id"] = fu
D.db.farmers.insert_many(farmers)

names = {"biogas": "Biogas Plant", "biomass": "Biomass Power", "brick_kiln": "Brick Kiln", "cardboard": "Cardboard Mill"}
buyers = []
for i in range(14):
    d = "Sangrur" if i == 0 else random.choice(list(D.DISTRICTS)); t = random.choice(D.TYPES)
    buyers.append({"company": f"{d} {names[t]}", "type": t, "district": d, "location": D.near(d), "location_source": D.LOC_SEED,
        "required_tonnes": float(random.choice([300, 600, 1200, 2500])), "max_radius_km": float(random.choice([40, 80, 120, 200])),
        "price_per_tonne": float(random.randint(1400, 2600)), "accepted_crops": random.sample(D.CROPS, random.randint(2, 4)),
        "available_from": now - timedelta(days=10), "available_to": now + timedelta(days=random.randint(60, 150))})
buyers[0].update({"company": "Sangrur Biogas Plant", "type": "biogas", "required_tonnes": 5000.0,
                  "max_radius_km": 150.0, "accepted_crops": list(D.CROPS)})
if bu:
    buyers[0]["user_id"] = bu
D.db.buyers.insert_many(buyers)


def listing(f, q, days_ago, ahead):
    return {"farmer_id": f["_id"], "crop_type": random.choice(D.CROPS), "quantity_tonnes": float(q), "acreage": round(q / 2.5, 1),
            "pickup_date": now + timedelta(days=ahead), "status": "open", "location": f["location"],
            "location_source": D.LOC_SEED, "created_at": now - timedelta(days=days_ago)}


ls = [listing(f, random.randint(2, 45), random.randint(0, 90), random.randint(0, 45)) for f in random.choices(farmers[1:], k=120)]
ids = D.db.listings.insert_many(ls).inserted_ids
D.db.listings.insert_many([listing(farmers[0], q, 1, 5 + q % 9) for q in (8, 14, 22)])
for lid in ids:
    if random.random() < .65:
        c = D.candidates(D.db.listings.find_one({"_id": lid}), 1)
        if c and D.book(lid, c[0]["_id"]) and random.random() < .5:
            D.db.pickups.update_one({"listing_id": lid}, {"$set": {"status": "collected"}})
            D.db.listings.update_one({"_id": lid}, {"$set": {"status": "collected"}})
print("Added:", {"farmers": 40, "buyers": 14, "listings": 123},
      "| database now:", {c: D.db[c].count_documents({}) for c in ("users", "farmers", "buyers", "listings", "pickups")})
if DEMO:
    print("Demo logins: farmer@paralilink.in / buyer@paralilink.in  (password = DEMO_PASSWORD in .env)")
else:
    print("Demo accounts not created (set DEMO_ACCOUNTS_ENABLED=true and DEMO_PASSWORD in .env).")

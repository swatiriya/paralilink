"""Test fixtures. Tests run against a REAL MongoDB (geo queries, validators and unique indexes
cannot be faked reliably). Point TEST_MONGODB_URI at a throw-away server; each run uses its own
randomly named database and drops it afterwards. If MongoDB is unreachable every test is skipped.

    TEST_MONGODB_URI=mongodb://localhost:27017 pytest
"""
import os
import secrets
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pymongo
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

URI = os.environ.get("TEST_MONGODB_URI", "mongodb://localhost:27017")
DBNAME = "paralilink_test_" + uuid.uuid4().hex[:8]
os.environ.update(SECRET_KEY=secrets.token_hex(32), MONGODB_URI=URI, DB_NAME=DBNAME, APP_ENV="development",
                  FLASK_DEBUG="false", DEMO_ACCOUNTS_ENABLED="false", DEMO_PASSWORD="", COOKIE_SECURE="false")

try:
    pymongo.MongoClient(URI, serverSelectionTimeoutMS=2000).admin.command("ping")
    MONGO_OK = True
except Exception:
    MONGO_OK = False

PASSWORD = "Tr#ain-Wolf-84-Quartz"
LUDHIANA = (75.857, 30.901)  # lng, lat
now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def pytest_collection_modifyitems(config, items):
    if not MONGO_OK:
        skip = pytest.mark.skip(reason=f"MongoDB not reachable at {URI} (set TEST_MONGODB_URI)")
        for it in items:
            it.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def ml_model():
    """buyer_model.pkl is git-ignored; train it (takes a few seconds) when a fresh clone doesn't have it."""
    from ml import predict, train_model
    if not predict.MODEL_PATH.exists():
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            train_model.main()
    predict._bundle.cache_clear()


@pytest.fixture(scope="session")
def A():
    import app as app_module
    yield app_module
    pymongo.MongoClient(URI).drop_database(DBNAME)


@pytest.fixture(scope="session")
def D(A):
    import db
    return db


@pytest.fixture(autouse=True)
def clean(A, D):
    for c in ("pickups", "listings", "buyers", "farmers", "users"):
        D.db[c].delete_many({})
    A.limiter.reset()
    A.limiter.enabled = False  # tests that exercise rate limiting switch it on themselves
    yield
    A.limiter.enabled = False


class Client:
    """Flask test client that handles the CSRF token like the real frontend does."""
    def __init__(self, app):
        self.c = app.test_client()
        self.csrf = None

    def _headers(self):
        if self.csrf is None:
            self.csrf = self.c.get("/api/csrf").json["token"]
        return {"X-CSRF-Token": self.csrf}

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def send(self, method, url, json=None, csrf=True, **kw):
        h = self._headers() if csrf else {}
        r = getattr(self.c, method)(url, json=json, headers=h, **kw)
        if isinstance(r.json, dict) and r.json.get("csrf"):
            self.csrf = r.json["csrf"]
        return r

    def post(self, url, json=None, **kw): return self.send("post", url, json, **kw)
    def patch(self, url, json=None, **kw): return self.send("patch", url, json, **kw)
    def delete(self, url, **kw): return self.send("delete", url, None, **kw)


@pytest.fixture
def client(A):
    return Client(A.app)


@pytest.fixture
def new_client(A):
    return lambda: Client(A.app)


def farmer_profile(**kw):
    p = {"phone": "9876543210", "village": "Raikot", "district": "Ludhiana", "machinery": "Baler, Tractor"}
    p.update(kw)
    return p


def buyer_profile(**kw):
    p = {"company": "Sangrur Biogas", "type": "biogas", "district": "Ludhiana", "required_tonnes": 500,
         "max_radius_km": 150, "price_per_tonne": 2000, "accepted_crops": ["paddy"],
         "available_from": date.today().isoformat(), "available_to": (date.today() + timedelta(days=90)).isoformat()}
    p.update(kw)
    return p


@pytest.fixture
def signup(new_client):
    """signup('farmer'|'buyer', email, profile=None) -> logged-in Client (profile created unless profile=False)."""
    counter = iter(range(10_000))

    def make(role, email=None, name=None, profile=None):
        c = new_client()
        n = next(counter)
        email = email or f"{role}{n}@example.com"
        r = c.post("/api/register", {"name": name or f"Test {role.title()} {n}", "email": email, "role": role, "password": PASSWORD})
        assert r.status_code == 200, r.json
        if profile is not False:
            if profile is None:
                profile = farmer_profile(phone=f"98765{n:05d}") if role == "farmer" else buyer_profile(company=f"Buyer Co {n}")
            r = c.post("/api/profile", profile)
            assert r.status_code == 201, r.json
        return c
    return make


# ---- direct DB factories (full control over locations / quantities) ----
def point(lng, lat):
    return {"type": "Point", "coordinates": [lng, lat]}


@pytest.fixture
def mk_farmer(D):
    def make(phone="9000000001", **kw):
        d = {"name": "Test Farmer", "phone": phone, "village": "Raikot", "district": "Ludhiana",
             "location": point(*LUDHIANA), "location_source": "gps", "machinery": ["Baler"]}
        d.update(kw)
        return D.db.farmers.insert_one(d).inserted_id
    return make


@pytest.fixture
def mk_buyer(D):
    def make(dlat=0.0, **kw):
        d = {"company": "Buyer Co", "type": "biogas", "district": "Sangrur", "location": point(LUDHIANA[0], LUDHIANA[1] + dlat),
             "location_source": "gps", "required_tonnes": 1000.0, "max_radius_km": 100.0, "price_per_tonne": 2000.0,
             "accepted_crops": ["paddy"], "available_from": now - timedelta(days=5), "available_to": now + timedelta(days=60)}
        d.update(kw)
        return D.db.buyers.insert_one(d).inserted_id
    return make


@pytest.fixture
def mk_listing(D):
    def make(farmer_id, q=10.0, crop="paddy", days=10, **kw):
        d = {"farmer_id": farmer_id, "crop_type": crop, "quantity_tonnes": q, "acreage": 4.0, "pickup_date": now + timedelta(days=days),
             "status": "open", "location": point(*LUDHIANA), "location_source": "gps", "created_at": now}
        d.update(kw)
        return D.db.listings.insert_one(d).inserted_id
    return make

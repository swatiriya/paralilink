import hmac
import math
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

from bson import ObjectId
from flask import Flask, g, jsonify, request, send_from_directory, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from pymongo.errors import AutoReconnect, DuplicateKeyError, PyMongoError, WriteError
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash

from config import Config
import db as D

try:
    from ml.predict import rank_buyers
except Exception:  # scikit-learn missing: fall back to distance ranking
    rank_buyers = None


# Validate configuration before starting the application
Config.validate()

app = Flask(__name__, static_folder="static", static_url_path="")
app.config.from_object(Config)

# Initialize database collections and indexes
D.init()

if Config.IS_PRODUCTION and D.db.users.count_documents({"demo": True}):
    app.logger.warning("Demo accounts exist in the production database. Their logins are blocked; "
                       "delete them: db.users.deleteMany({demo: true})")

OPEN = ("/api/login", "/api/register", "/api/me", "/api/districts", "/api/csrf", "/api/config", "/api/health")


# =====================================================================
# Rate limiting
# =====================================================================
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[Config.DEFAULT_RATE_LIMIT],
    default_limits_exempt_when=lambda: not request.path.startswith("/api/"),
    storage_uri=Config.RATELIMIT_STORAGE_URI,
)


def account_key():
    """Rate-limit key per targeted account, so one account can't be brute-forced
    even from many IP addresses."""
    b = request.get_json(silent=True)
    e = b.get("email") if isinstance(b, dict) else None
    if isinstance(e, str):
        return "acct:" + e.strip().lower()[:254]
    return "ip:" + get_remote_address()


def failed(resp):
    return resp.status_code >= 400  # only failed attempts count


# =====================================================================
# Validation & sanitization
# =====================================================================
class ValidationError(ValueError):
    """A problem with user input whose message is safe to show the user."""


BAD_CHARS = re.compile(r"[<>{}\\$]")  # markup / Mongo-operator characters


def get_json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("A valid JSON object is required.")
    return data


def valid_text(value, field, min_length=1, max_length=100):
    """Trim, collapse whitespace, reject control and markup characters."""
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be text.")
    if any(ord(c) < 32 or ord(c) == 127 for c in value.replace("\t", " ").replace("\n", " ")):
        raise ValidationError(f"{field} contains invalid characters.")
    value = " ".join(value.split())
    if BAD_CHARS.search(value):
        raise ValidationError(f"{field} contains characters that are not allowed.")
    if not min_length <= len(value) <= max_length:
        raise ValidationError(f"{field} must contain {min_length} to {max_length} characters.")
    return value


def valid_number(value, field, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValidationError(f"{field} must be a number.")
    try:
        n = float(value)
    except ValueError:
        raise ValidationError(f"{field} must be a number.")
    if not math.isfinite(n) or not lo <= n <= hi:
        raise ValidationError(f"{field} must be between {lo:g} and {hi:g}.")
    return n


def valid_choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ValidationError(f"Choose a valid {field}.")
    return value


def valid_date(value, field):
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a date.")
    try:
        return D.day(value.strip())
    except ValueError:
        raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD).")


def valid_phone(value):
    if not isinstance(value, str) or not re.fullmatch(r"[6-9][0-9]{9}", value.strip()):
        raise ValidationError("Enter a valid 10-digit Indian mobile number.")
    return value.strip()


def valid_oid(value, field="id"):
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise ValidationError(f"Invalid {field}.")
    return ObjectId(value)


def valid_email(value):
    if not isinstance(value, str):
        return False
    value = value.strip().lower()
    if len(value) > 254:
        return False
    return bool(re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value))


COMMON_WORDS = (
    "password", "passw0rd", "pssword", "qwerty", "asdfgh", "zxcvbn", "letmein", "welcome",
    "admin", "iloveyou", "monkey", "dragon", "football", "abc123", "123456", "111111",
    "paralilink", "stubble", "punjab", "changeme", "secret", "login", "master",
)


def has_sequence(s, n=4):
    """True if s contains n consecutive ascending/descending chars (abcd, 4321)."""
    for i in range(len(s) - n + 1):
        w = s[i:i + n]
        d = [ord(w[j + 1]) - ord(w[j]) for j in range(n - 1)]
        if d == [1] * (n - 1) or d == [-1] * (n - 1):
            return True
    return False


def password_problem(password, email="", name=""):
    """Return a user-facing reason the password is unacceptable, or None."""
    if not isinstance(password, str):
        return "Password is required."
    if not 12 <= len(password) <= 128:
        return "Password must be 12 to 128 characters long."
    if password != password.strip():
        return "Password must not start or end with a space."
    if not (re.search(r"[A-Z]", password) and re.search(r"[a-z]", password)
            and re.search(r"[0-9]", password) and re.search(r"[^A-Za-z0-9]", password)):
        return "Password needs an uppercase letter, a lowercase letter, a number and a special character."
    if re.search(r"(.)\1{3,}", password):
        return "Password must not repeat the same character 4 or more times in a row."
    flat = re.sub(r"[^a-z0-9]", "", password.lower())
    if any(w in flat for w in COMMON_WORDS) or has_sequence(flat):
        return "Password is too common or predictable. Avoid dictionary words and sequences like 1234 or abcd."
    local = re.sub(r"[^a-z0-9]", "", (email or "").split("@")[0].lower())
    if len(local) >= 4 and local in flat:
        return "Password must not contain your email name."
    for part in (name or "").lower().split():
        part = re.sub(r"[^a-z0-9]", "", part)
        if len(part) >= 4 and part in flat:
            return "Password must not contain your name."
    return None


# =====================================================================
# Helpers
# =====================================================================
def clean(x):
    if isinstance(x, list): return [clean(i) for i in x]
    if isinstance(x, dict): return {k: clean(v) for k, v in x.items()}
    if isinstance(x, ObjectId): return str(x)
    if isinstance(x, datetime): return x.isoformat()
    return x
def out(x, code=200): return jsonify(clean(x)), code
def err(msg, code=400): return out({"error": msg}, code)

def lookup(src, local, alias):
    return [{"$lookup": {"from": src, "localField": local, "foreignField": "_id", "as": alias}},
            {"$unwind": "$" + alias}]
def me_profile():
    c = D.db.farmers if session.get("role") == "farmer" else D.db.buyers
    return c.find_one({"user_id": ObjectId(session["uid"])})
def today(): return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def role_required(*roles, profile=True):
    """Role-based access control. Only sessions whose role is in `roles` may call
    the route; by default the caller's profile is loaded into g.me (403 if missing)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **k):
            if session.get("role") not in roles:
                return err("Your account type is not allowed to do this.", 403)
            if profile:
                g.me = me_profile()
                if not g.me:
                    return err("Set up your profile first.", 403)
            return fn(*a, **k)
        return wrapper
    return deco


# =====================================================================
# Error handlers
# =====================================================================
@app.errorhandler(WriteError)
def _w(e): return err("Rejected by schema validation. Check the phone number, dates, crop and quantity.")
@app.errorhandler(DuplicateKeyError)
def _d(e): return err("That entry already exists (same phone number or listing).", 409)
@app.errorhandler(AutoReconnect)   # also covers ServerSelectionTimeout / NetworkTimeout
def _db_down(e):
    app.logger.error("MongoDB unavailable: %s", e)
    return err("The database is temporarily unavailable. Please try again in a moment.", 503)
@app.errorhandler(PyMongoError)
def _db_error(e):
    app.logger.exception("Database error")
    return err("A database error occurred. Please try again.", 500)
@app.errorhandler(ValidationError)
def _ve(e): return err(str(e))
@app.errorhandler(ValueError)
def _v(e): return err("Fill in every field with valid values.")
@app.errorhandler(KeyError)
def _k(e): return err("Fill in every field with valid values.")

HTTP_MESSAGES = {404: "Not found.", 405: "That method is not allowed here.", 413: "The request is too large.",
                 415: "Content-Type must be application/json.", 429: "Too many attempts. Please wait a few minutes and try again."}

@app.errorhandler(HTTPException)
def _http(e):
    if not request.path.startswith("/api/"):
        return e
    return err(HTTP_MESSAGES.get(e.code, e.name), e.code)

if not app.config["DEBUG"]:
    @app.errorhandler(Exception)
    def _unexpected(e):
        app.logger.exception("Unhandled error")
        return err("Something went wrong on our side.", 500)


# =====================================================================
# Request guards: CSRF, authentication, security headers
# =====================================================================
def csrf_token():
    if not session.get("csrf"):
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        expected = session.get("csrf", "")
        sent = request.headers.get("X-CSRF-Token", "")
        if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
            return out({"error": "Security check failed. Please try again.", "code": "csrf"}, 403)
        if request.content_length and not request.is_json:
            return err("Content-Type must be application/json.", 415)


@app.before_request
def gate():
    if request.path.startswith("/api/") and request.path not in OPEN and "uid" not in session:
        return err("Please log in first.", 401)


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")

@app.after_request
def security_headers(resp):
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "same-origin")
    h.setdefault("Content-Security-Policy", CSP)
    h.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=(), payment=(), usb=()")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    if request.path.startswith("/api/"):
        h["Cache-Control"] = "no-store"
    if Config.IS_PRODUCTION:
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


@app.get("/api/csrf")
def get_csrf():
    return out({"token": csrf_token()})


@app.get("/")
def home(): return send_from_directory("static", "index.html")
@app.get("/api/districts")
def districts(): return out(list(D.DISTRICTS))

@app.get("/api/health")
@limiter.exempt
def health():
    """Liveness/readiness probe: 200 when MongoDB answers, 503 otherwise. Reveals no details."""
    try:
        D.client.admin.command("ping")
        return out({"status": "ok"})
    except PyMongoError:
        return out({"status": "degraded"}, 503)

@app.get("/api/config")
def public_config():
    """Only tells the login page whether to show the demo-account hint.
    Never exposes passwords, and is always empty in production."""
    show = Config.DEMO_ACCOUNTS_ENABLED and not Config.IS_PRODUCTION
    return out({"demo_emails": ["farmer@paralilink.in", "buyer@paralilink.in"] if show else []})

# ---------- accounts ----------
DUMMY_HASH = generate_password_hash("not-a-real-password")  # equalises login timing

def start(u):
    # Prevent session fixation; issue a fresh CSRF token for the new session
    session.clear()

    session["uid"] = str(u["_id"])
    session["name"] = u["name"]
    session["role"] = u["role"]
    session.permanent = True

    return out({"name": u["name"], "role": u["role"], "csrf": csrf_token()})

@app.post("/api/register")
@limiter.limit(Config.REGISTER_RATE_LIMIT)
def register():
    try:
        b = get_json_body()

        name = valid_text(b.get("name"), "Name", 2, 80)
        email = valid_text(b.get("email"), "Email", 5, 254).lower()
        role = b.get("role")
        password = b.get("password")

        if not valid_email(email):
            return err("Enter a valid email address.")

        if role not in ("farmer", "buyer"):
            return err("Choose farmer or buyer.")

        problem = password_problem(password, email, name)
        if problem:
            return err(problem)

        u = {
            "name": name,
            "email": email,
            "role": role,
            "password_hash": generate_password_hash(password)
        }
        u["_id"] = D.db.users.insert_one(u).inserted_id

        return start(u)

    except DuplicateKeyError:
        return err("That email is already registered. Log in instead.", 409)
    except ValidationError as e:
        return err(str(e), 400)

@app.post("/api/login")
@limiter.limit(Config.LOGIN_RATE_LIMIT_IP, deduct_when=failed)
@limiter.limit(Config.LOGIN_RATE_LIMIT_ACCOUNT, key_func=account_key, deduct_when=failed)
def login():
    b = request.get_json(silent=True)

    if not isinstance(b, dict):
        return err("Invalid login request.")

    email = b.get("email")
    password = b.get("password")

    if not isinstance(email, str) or not isinstance(password, str):
        return err("Wrong email or password.", 401)

    if len(email) > 254 or len(password) > 128:
        return err("Wrong email or password.", 401)

    u = D.db.users.find_one({"email": email.strip().lower()})

    ok = check_password_hash(u.get("password_hash", "") if u else DUMMY_HASH, password)
    if not u or not ok:
        return err("Wrong email or password.", 401)
    if u.get("demo") and (Config.IS_PRODUCTION or not Config.DEMO_ACCOUNTS_ENABLED):
        return err("Wrong email or password.", 401)  # demo accounts are dev-only

    return start(u)

@app.post("/api/logout")
def logout():
    session.clear()
    return out({"ok": True, "csrf": csrf_token()})

@app.get("/api/me")
def me():
    if "uid" not in session: return out({"name": None})
    return out({"name": session["name"], "role": session["role"], "has_profile": bool(me_profile())})

@app.post("/api/profile")
@role_required("farmer", "buyer", profile=False)
def make_profile():
    if me_profile(): return err("Profile already exists.", 409)
    b, uid = get_json_body(), ObjectId(session["uid"])

    district = valid_choice(b.get("district"), "district", D.DISTRICTS)
    lat, lng = b.get("lat"), b.get("lng")
    if lat not in (None, "") and lng not in (None, ""):
        loc, src = D.point(valid_number(lng, "Longitude", 68, 98), valid_number(lat, "Latitude", 6, 38)), D.LOC_GPS
    else:  # no GPS shared: SIMULATED point near the district centre, stored and labelled as such
        loc, src = D.near(district), D.LOC_SIM

    if session["role"] == "farmer":
        machinery = b.get("machinery", "")
        if not isinstance(machinery, str):
            raise ValidationError("Machinery must be text.")
        items = []
        for m in machinery.split(","):
            if m.strip():
                m = valid_text(m, "Machinery", 1, 30)
                if m not in items: items.append(m)
        if len(items) > 10:
            raise ValidationError("List at most 10 machines.")
        D.db.farmers.insert_one({"user_id": uid, "name": session["name"], "phone": valid_phone(b.get("phone")),
            "village": valid_text(b.get("village"), "Village", 2, 60), "district": district, "location": loc,
            "machinery": items, "location_source": src})
    else:
        crops = b.get("accepted_crops")
        if not isinstance(crops, list) or not 1 <= len(crops) <= len(D.CROPS):
            raise ValidationError("Choose at least one crop.")
        crops = list(dict.fromkeys(valid_choice(c, "crop", D.CROPS) for c in crops))
        start_d, end_d = valid_date(b.get("available_from"), "Collecting from"), valid_date(b.get("available_to"), "Collecting until")
        if end_d < start_d: raise ValidationError("Collecting until must be on or after collecting from.")
        if end_d < today(): raise ValidationError("Collecting until can't be in the past.")
        D.db.buyers.insert_one({"user_id": uid, "company": valid_text(b.get("company"), "Company", 2, 80),
            "type": valid_choice(b.get("type"), "type", D.TYPES), "district": district,
            "required_tonnes": valid_number(b.get("required_tonnes"), "Stubble needed", 1, 1_000_000),
            "max_radius_km": valid_number(b.get("max_radius_km"), "Pickup radius", 1, 500),
            "price_per_tonne": valid_number(b.get("price_per_tonne"), "Rate per tonne", 1, 100_000),
            "accepted_crops": crops, "available_from": start_d, "available_to": end_d, "location": loc,
            "location_source": src})
    return out({"ok": True}, 201)

# ---------- shared dashboard ----------
@app.get("/api/overview")
def overview(): return out(D.district_summary())

@app.get("/api/crops")
def crops(): return out(D.crop_summary())

@app.get("/api/impact")
def impact(): return out(D.impact_summary())

# ---------- listings ----------
@app.get("/api/listings")
@role_required("farmer", "buyer")
def listings():
    me_ = g.me
    if session["role"] == "farmer":
        return out(list(D.db.listings.find({"farmer_id": me_["_id"]}, {"location": 0}).sort("created_at", -1)))
    b = me_
    rows = list(D.db.listings.aggregate([
        {"$geoNear": {"near": b["location"], "distanceField": "dist_m", "spherical": True, "query": {"status": "open"}}},
        {"$limit": 100}] + lookup("farmers", "farmer_id", "f") + [
        {"$project": {"crop_type": 1, "quantity_tonnes": 1, "acreage": 1, "pickup_date": 1, "dist_m": 1,
                      "location_source": 1, "farmer": "$f.name", "village": "$f.village", "district": "$f.district",
                      "machinery": "$f.machinery", "phone": "$f.phone"}}]))
    for r in rows:
        r["distance_km"] = round(r.pop("dist_m") / 1000, 1)
        r["distance_approx"] = r.pop("location_source", None) != D.LOC_GPS or b.get("location_source") != D.LOC_GPS
        r["eligible"] = (r["crop_type"] in b["accepted_crops"] and r["quantity_tonnes"] <= b["required_tonnes"]
                         and b["available_from"] <= r["pickup_date"] <= b["available_to"] and r["distance_km"] <= b["max_radius_km"])
    return out(rows)

@app.post("/api/listings")
@role_required("farmer")
def add_listing():
    f, b = g.me, get_json_body()
    d = valid_date(b.get("pickup_date"), "Pickup date")
    if d < today(): return err("Pickup date can't be in the past.")
    if d > today() + timedelta(days=365): return err("Pickup date must be within the next year.")
    D.db.listings.insert_one({"farmer_id": f["_id"], "crop_type": valid_choice(b.get("crop_type"), "crop", D.CROPS),
        "quantity_tonnes": round(valid_number(b.get("quantity_tonnes"), "Quantity", 0.5, 10_000), 2),
        "acreage": valid_number(b.get("acreage"), "Acreage", 0.1, 10_000),
        "pickup_date": d, "status": "open", "location": f["location"],
        "location_source": f.get("location_source", D.LOC_SIM), "created_at": datetime.now(timezone.utc)})
    return out({"ok": True}, 201)

@app.patch("/api/listings/<lid>")
@role_required("farmer")
def edit_listing(lid):
    """Farmers can change the quantity and/or pickup date of their OWN open listings."""
    lid, b, changes = valid_oid(lid, "listing"), get_json_body(), {}
    if b.get("quantity_tonnes") not in (None, ""):
        changes["quantity_tonnes"] = round(valid_number(b["quantity_tonnes"], "Quantity", 0.5, 10_000), 2)
    if b.get("pickup_date") not in (None, ""):
        d = valid_date(b["pickup_date"], "Pickup date")
        if d < today(): return err("Pickup date can't be in the past.")
        if d > today() + timedelta(days=365): return err("Pickup date must be within the next year.")
        changes["pickup_date"] = d
    if not changes: return err("Nothing to update. Send quantity_tonnes and/or pickup_date.")
    updated = D.update_listing(lid, g.me["_id"], changes)
    if not updated: return err("Listing not found, or it is already booked and can't be changed.", 404)
    return out(updated)

@app.get("/api/listings/<lid>/buyers")
@role_required("farmer")
def listing_buyers(lid):
    l = D.db.listings.find_one({"_id": valid_oid(lid, "listing"), "farmer_id": g.me["_id"], "status": "open"})
    if not l: return err("Listing not found.", 404)
    cands = D.candidates(l, 50)  # rule-based eligibility (crop, demand, dates, radius)
    ml = False
    if rank_buyers and cands:
        try:
            cands, ml = rank_buyers(l, cands), True  # ML re-ranks by acceptance probability
        except Exception as e:  # missing/corrupt buyer_model.pkl: keep distance order
            app.logger.warning("ML ranking unavailable, using distance order: %s", e)
    for c in cands:
        c["ml_ranked"] = ml
        c["distance_approx"] = l.get("location_source") != D.LOC_GPS or c.pop("location_source", None) != D.LOC_GPS
    return out(cands[:5])

@app.post("/api/listings/<lid>/book")
@role_required("farmer")
def book(lid):
    lid = valid_oid(lid, "listing")
    if not D.db.listings.find_one({"_id": lid, "farmer_id": g.me["_id"]}): return err("Listing not found.", 404)
    r = D.book(lid, valid_oid(get_json_body().get("buyer_id"), "buyer"), farmer_id=g.me["_id"])
    if r: r.pop("pickup_id")
    return out(r) if r else err("That buyer can no longer take this stubble. Pick another.", 409)

@app.delete("/api/listings/<lid>")
@role_required("farmer")
def remove(lid):
    D.db.listings.delete_one({"_id": valid_oid(lid, "listing"), "farmer_id": g.me["_id"], "status": "open"})
    return out({"ok": True})

@app.get("/api/buyers")
@role_required("farmer")
def buyers():
    f = g.me
    rows = list(D.db.buyers.aggregate([
        {"$geoNear": {"near": f["location"], "distanceField": "dist_m", "spherical": True}}, {"$limit": 50},
        {"$project": {"company": 1, "type": 1, "accepted_crops": 1, "price_per_tonne": 1, "required_tonnes": 1,
                      "max_radius_km": 1, "district": 1, "dist_m": 1, "location_source": 1}}]))
    for r in rows:
        r["distance_approx"] = r.pop("location_source", None) != D.LOC_GPS or f.get("location_source") != D.LOC_GPS
        r["distance_km"] = round(r.pop("dist_m") / 1000, 1); r["reaches"] = r["distance_km"] <= r["max_radius_km"]
    return out(rows)

# ---------- pickups ----------
@app.get("/api/pickups")
@role_required("farmer", "buyer")
def pickups():
    if session["role"] == "farmer":
        match = {"listing_id": {"$in": [x["_id"] for x in D.db.listings.find({"farmer_id": g.me["_id"]}, {"_id": 1})]}}
    else:
        match = {"buyer_id": g.me["_id"]}
    return out(list(D.db.pickups.aggregate([{"$match": match}, {"$sort": {"scheduled_date": -1}}, {"$limit": 100}]
        + lookup("buyers", "buyer_id", "b") + lookup("listings", "listing_id", "l") + lookup("farmers", "l.farmer_id", "f") + [
        {"$project": {"quantity_tonnes": 1, "distance_km": 1, "final_price": 1, "status": 1, "scheduled_date": 1,
                      "distance_simulated": 1, "buyer": "$b.company", "farmer": "$f.name", "village": "$f.village"}}])))

@app.post("/api/pickups/<pid>/collect")
@role_required("buyer")
def collect(pid):
    p = D.db.pickups.find_one_and_update(
        {"_id": valid_oid(pid, "pickup"), "buyer_id": g.me["_id"], "status": "scheduled"},
        {"$set": {"status": "collected"}})
    if p: D.db.listings.update_one({"_id": p["listing_id"]}, {"$set": {"status": "collected"}})
    return out({"ok": bool(p)})

if __name__ == "__main__":
    app.run(
        host=Config.HOST,
        port=Config.PORT,
        debug=app.config["DEBUG"]
    )

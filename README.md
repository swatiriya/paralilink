# ParaliLink

ParaliLink connects Punjab farmers who have crop stubble (*parali*) with nearby buyers (biogas plants,
biomass power stations, brick kilns, cardboard mills) so the stubble is sold instead of burned. It started
as a rule-based matching system and now ranks eligible buyers with a machine-learning model.

* **Farmers** post stubble (crop, tonnes, acreage, pickup date), see ranked buyers, book one, and track pickups.
* **Buyers** register what they need (crops, tonnes, rate, radius, collection window), browse nearby open
  stubble and mark pickups collected.
* **Everyone** sees district-wise and crop-wise dashboards and an estimated greenhouse-gas impact.
* UI languages: English, हिन्दी, ਪੰਜਾਬੀ.

> **Simulated data notice.** This is a demonstration project. Seed data is fake, and when a user does not
> share GPS the app stores a **simulated** location (a random point within about 15 km of their district
> centre). Distances derived from such locations are approximate and are shown with a "≈" in the UI.
> The ML model is trained on a **synthetic** dataset. See [Simulated data](#simulated-data-and-estimates).

## Contents
1. [Tech stack](#tech-stack) · 2. [Architecture](#architecture) · 3. [Setup](#setup) · 4. [Configuration](#configuration)
5. [Database collections](#database-collections) · 6. [Matching and booking](#matching-and-booking)
7. [ML module](#ml-module) · 8. [CO₂e estimate](#co₂e-estimate) · 9. [Simulated data and estimates](#simulated-data-and-estimates)
10. [API documentation](#api-documentation) · 11. [Security](#security) · 12. [Testing](#testing)
13. [Deployment](#deployment) · 14. [Limitations](#known-limitations)

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, Flask, Flask-Limiter, python-dotenv |
| Database | MongoDB (PyMongo): `2dsphere` geospatial indexes, JSON-Schema validators |
| ML | scikit-learn (Random Forest), pandas, NumPy, Joblib |
| Frontend | Vanilla JavaScript, HTML, CSS (no build step), served by Flask |
| Tests | pytest against a real MongoDB |

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>static/ HTML + JS] -- "JSON over HTTPS<br/>session cookie + X-CSRF-Token" --> F[Flask app.py]
    F --> V[Validation, RBAC,<br/>CSRF, rate limits]
    V --> DB[(MongoDB<br/>db.py)]
    F --> ML[ml/predict.py<br/>Random Forest]
    F --> E[emissions.py<br/>CO2e estimate]
    DB --- G[["$geoNear (2dsphere)"]]
```

**Request flow for "find buyers"**: browser → `GET /api/listings/<id>/buyers` → the listing is loaded for the
signed-in farmer only → `db.candidates()` applies the hard rules (crop, remaining demand, availability
window, radius) with `$geoNear` → `ml.predict.rank_buyers()` sorts the eligible buyers by predicted
acceptance probability → top 5 returned. If the model file is missing or fails, the app silently falls back
to nearest-first.

### Project structure

```
app.py               Flask app: routes, validation, CSRF, rate limiting, RBAC, error handlers
config.py            Settings from environment / .env, with production safety checks
db.py                MongoDB connection, schemas, indexes, matching ($geoNear), booking, aggregations
emissions.py         CO2e impact formula and its documented assumptions
seed.py              Adds demo data (never deletes anything)
ml/                  Machine-learning module
  generate_dataset.py  synthetic farmer-buyer offers
  preprocess.py        cleaning + feature engineering (shared by training and prediction)
  train_model.py       trains, evaluates, saves buyer_model.pkl
  predict.py           acceptance probability and buyer ranking
static/              Frontend: index.html, app.js, i18n.js, style.css
docs/CO2_METHODOLOGY.md   Review and assumptions of the CO2e estimate
tests/               pytest suite
.env.example         Template for your .env (never commit .env)
requirements.txt     Runtime dependencies          requirements-dev.txt  + pytest
```

## Setup

**Prerequisites:** Python 3.11+, a MongoDB server (local install, Docker, or a free Atlas cluster), git.

```bash
git clone <your-repo-url> paralilink && cd paralilink

python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env                # Windows: copy .env.example .env
```

Edit `.env`: at minimum set `SECRET_KEY`, `MONGODB_URI` and `DB_NAME`. Generate a key with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Optional: start MongoDB in Docker: `docker run -d -p 27017:27017 --name mongo mongo:7`

```bash
python -m ml.train_model            # creates ml/buyer_model.pkl (skip it and the app uses nearest-first ranking)
python seed.py                      # optional demo data (see "Demo accounts" below)
python app.py                       # http://127.0.0.1:5000
```

**Demo accounts** exist only if you set `DEMO_ACCOUNTS_ENABLED=true` and a `DEMO_PASSWORD` in `.env`.
They are `farmer@paralilink.in` and `buyer@paralilink.in`, are flagged `demo: true` in the database, and
**cannot log in when `APP_ENV=production`**. Otherwise register normally (passwords need 12+ characters).

`seed.py` never deletes anything. It refuses a non-empty database unless you pass `--add`.

## Configuration

All settings come from environment variables (`.env` in development). See `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | (required, 32+ chars) | Signs session cookies |
| `MONGODB_URI` / `DB_NAME` | (required) | Database connection (put credentials in the URI) |
| `APP_ENV` | `development` | `production` enables strict checks (see [Deployment](#deployment)) |
| `FLASK_DEBUG` | `false` | Ignored (forced off) when `APP_ENV=production` |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | Dev server bind address |
| `COOKIE_SECURE` | `true` in production | Send the session cookie over HTTPS only |
| `SESSION_LIFETIME_SECONDS` | `3600` | Session length |
| `MAX_REQUEST_BYTES` | `1048576` | Request body limit (larger → 413) |
| `RATELIMIT_STORAGE_URI` | `memory://` | Use `redis://…` with several workers |
| `DEFAULT_RATE_LIMIT` | `1000 per hour` | Per-IP limit on API calls |
| `LOGIN_RATE_LIMIT_IP` / `LOGIN_RATE_LIMIT_ACCOUNT` | `10` / `5 per 15 minutes` | Failed-login limits per IP / per email |
| `REGISTER_RATE_LIMIT` | `10 per hour` | Registrations per IP |
| `DEMO_ACCOUNTS_ENABLED` / `DEMO_PASSWORD` | `false` / empty | Dev-only demo logins |

## Database collections

Database `DB_NAME`. Validators (types, ranges, enums, GeoJSON bounds) are applied by `db.init()` on every
start and older databases are upgraded in place. `location` is a GeoJSON point `[longitude, latitude]`.

**`users`**: accounts

| Field | Type | Notes |
|---|---|---|
| `name`, `email` | string | email stored lower-case, **unique** |
| `role` | `"farmer"` \| `"buyer"` | |
| `password_hash` | string | Werkzeug hash; the password is never stored |
| `demo` | bool | present on demo accounts only |

**`farmers`**: farmer profile (one per user)

| Field | Type | Notes |
|---|---|---|
| `user_id` | ObjectId | → `users`; **unique** (partial: seeded farmers have none) |
| `name`, `village` | string | |
| `phone` | string | 10-digit Indian mobile, **unique** |
| `district` | enum | one of the 8 supported districts |
| `machinery` | string[] | ≤ 10 items |
| `location`, `location_source` | GeoJSON, enum | `gps` \| `district_simulated` \| `seed_demo` |

**`buyers`**: buyer profile (one per user)

| Field | Type | Notes |
|---|---|---|
| `user_id` | ObjectId | → `users`; **unique** (partial) |
| `company`, `type` | string, enum | `biogas` \| `biomass` \| `brick_kiln` \| `cardboard` |
| `district`, `location`, `location_source` | | as for farmers |
| `required_tonnes` | number | **remaining** demand; decreased on every booking |
| `max_radius_km`, `price_per_tonne` | number | pickup radius, offered rate (₹/t) |
| `accepted_crops` | enum[] | subset of `paddy`, `wheat`, `cotton`, `sugarcane`; unique items |
| `available_from`, `available_to` | date | collection window (`from ≤ to` enforced by the validator) |

**`listings`**: stubble posted by farmers

| Field | Type | Notes |
|---|---|---|
| `farmer_id` | ObjectId | → `farmers` |
| `crop_type`, `quantity_tonnes`, `acreage` | enum, number, number | tonnes 0.5–10 000 |
| `pickup_date` | date | |
| `status` | enum | `open` → `matched` → `collected` |
| `location`, `location_source` | | copied from the farmer |
| `created_at` | date | |

**`pickups`**: bookings (one per listing)

| Field | Type | Notes |
|---|---|---|
| `listing_id` | ObjectId | → `listings`; **unique** (a listing can be booked once) |
| `buyer_id` | ObjectId | → `buyers` |
| `quantity_tonnes`, `distance_km`, `final_price` | number | price = tonnes × buyer rate |
| `distance_simulated` | bool | `true` if either side's location was not GPS |
| `status` | enum | `scheduled` → `collected` (`cancelled` reserved) |
| `scheduled_date` | date | = listing pickup date |

**Indexes:** `users.email` (unique) · `farmers.phone` (unique), `farmers.user_id` (unique, partial) ·
`buyers.location` (**2dsphere**), `buyers.user_id` (unique, partial), `buyers.{accepted_crops, available_to}` ·
`listings.location` (**2dsphere**), `listings.{status, created_at}`, `listings.{farmer_id, created_at}` ·
`pickups.listing_id` (unique), `pickups.{buyer_id, scheduled_date}`.

## Matching and booking

A buyer is **eligible** for a listing only if all of these hold (`db.candidates`):

1. the buyer accepts the **crop**;
2. the buyer's **remaining demand** is at least the listing's quantity;
3. the pickup date is inside the buyer's **availability window** (inclusive);
4. the farm is within the buyer's **pickup radius** (`$geoNear` distance ≤ `max_radius_km`).

Eligible buyers are ranked by the ML model (nearest-first if the model is unavailable).

**Booking** (`db.book`) is safe against double-booking and concurrent requests:
(1) re-check eligibility for that one buyer → (2) atomically claim the listing (`open → matched`) only if
quantity and date are unchanged → (3) atomically reserve the buyer's demand only if enough remains →
(4) insert the pickup. If any step fails, earlier steps are undone. Tests run 20 simultaneous bookings and
check that exactly one wins and no demand is lost. (Without a replica-set transaction, a server crash in
the middle of a booking could still leave a record to reconcile; use a replica set for absolute guarantees.)

## ML module

`ml/` upgrades matching from rules to prediction of **whether a buyer will accept an offer**.

| Step | File | What it does |
|---|---|---|
| Synthetic data | `generate_dataset.py` | ~6 000 simulated offers (price, distance, demand cover, urgency, buyer type…) with injected dirt |
| Preprocessing | `preprocess.py` | de-duplicate, validate, impute, one-hot encode; derives `distance_ratio` and `demand_cover` |
| Training | `train_model.py` | Random Forest (300 trees), stratified 80/20 split |
| Evaluation | `train_model.py` | accuracy, precision, recall, F1, ROC-AUC, confusion matrix (last run: ≈ 0.71 / 0.73 / 0.71 / 0.72 / 0.79) |
| Storage | `buyer_model.pkl` | one Joblib file containing preprocessing + model |
| Prediction | `predict.py` | `predict_acceptance(listing, buyer)` and `rank_buyers(listing, buyers)` |

Run `python -m ml.train_model`. The generated dataset, metrics and `buyer_model.pkl` are git-ignored.
The labels come from assumed buyer behaviour, so the scores demonstrate the pipeline; **retrain on real
accept/reject history before relying on the ranking.** Never load a `.pkl` from an untrusted source.

## CO₂e estimate

The dashboard tile is `GET /api/impact`: methane and nitrous-oxide emissions that open burning of the
**collected** stubble would have produced, minus transport. For example, 100 t collected over a 40 km
average haul ≈ **12.4 t CO₂e** (lower estimate ≈ 3.0 t). Biogenic CO₂ is deliberately not counted.
The previous formula (`tonnes × 1.5`) overstated the benefit roughly tenfold; the review, formula, every
assumption and its source, and what is excluded are in **[docs/CO2_METHODOLOGY.md](docs/CO2_METHODOLOGY.md)**.

## Simulated data and estimates

| Item | What is simulated or estimated | How it is labelled |
|---|---|---|
| Locations without GPS | Random point within ~0.15° (~15 km) of the district centre (`db.near`) | `location_source = "district_simulated"`; distances shown as "≈ N km" with a tooltip; note on the profile form; `distance_approx` in API responses |
| Seed data | Fake farmers, buyers, listings, pickups | `location_source = "seed_demo"`, demo accounts flagged `demo: true` |
| ML training data | Synthetic offers with assumed behaviour | `ml/generate_dataset.py` docstring; this README |
| District centres | Approximate coordinates in `db.DISTRICTS` | comment in `db.py` |
| CO₂e | Order-of-magnitude estimate | tile label "estimate", tooltip, `docs/CO2_METHODOLOGY.md` |

## API documentation

All endpoints are under `/api`, send and receive JSON, and use the session cookie set by login/registration.

**Conventions**

* **CSRF:** every `POST`, `PATCH`, `DELETE` must send header `X-CSRF-Token`. Get a token from `GET /api/csrf`;
  login, registration and logout responses also return a fresh `csrf`. Missing/wrong token → `403` with `"code": "csrf"`.
* **Content-Type:** `application/json` on requests with a body (otherwise `415`).
* **Errors:** `{"error": "human readable message"}` with the status codes below.
* **Roles:** `F` = farmer, `B` = buyer, `any` = any signed-in user, `public` = no login.
  A farmer or buyer must create a profile (`POST /api/profile`) before using profile-dependent endpoints (`403` otherwise).
* **Ownership:** farmers can only read/modify their own listings; buyers can only see/collect their own pickups. Other people's IDs return `404`.

| Status | Meaning |
|---|---|
| 400 | Invalid input (message says which field) |
| 401 | Not logged in / wrong credentials |
| 403 | Wrong role, missing profile, or CSRF failure |
| 404 | Not found (or not yours) |
| 409 | Conflict (duplicate email/phone/profile, listing already booked) |
| 413 / 415 | Body too large / wrong Content-Type |
| 429 | Rate limit exceeded |
| 500 / 503 | Server error / database unavailable (details are logged, never returned) |

### Endpoints

| Method & path | Role | Purpose |
|---|---|---|
| `GET /api/health` | public | `{"status":"ok"}` (200) or `{"status":"degraded"}` (503) |
| `GET /api/csrf` | public | `{"token": "..."}` |
| `GET /api/config` | public | `{"demo_emails": [...]}` (always empty in production) |
| `GET /api/districts` | public | List of supported district names |
| `GET /api/me` | public | `{"name": null}` or `{"name","role","has_profile"}` |
| `POST /api/register` | public | Create account and log in |
| `POST /api/login` | public | Log in |
| `POST /api/logout` | any | End session |
| `POST /api/profile` | any | Create your farmer/buyer profile (once) |
| `GET /api/listings` | F, B | Farmer: own listings. Buyer: nearby open listings with `eligible` flag |
| `POST /api/listings` | F | Post stubble |
| `PATCH /api/listings/<lid>` | F | Edit quantity and/or pickup date of your open listing |
| `DELETE /api/listings/<lid>` | F | Remove your open listing |
| `GET /api/listings/<lid>/buyers` | F | Top 5 eligible buyers, ML-ranked |
| `POST /api/listings/<lid>/book` | F | Book a listing to a buyer |
| `GET /api/buyers` | F | Buyers near you (nearest 50) and whether each reaches you |
| `GET /api/pickups` | F, B | Your bookings (farmer: for your listings; buyer: assigned to you) |
| `POST /api/pickups/<pid>/collect` | B | Mark your scheduled pickup collected |
| `GET /api/overview` | any | District-wise tonnes listed / placed |
| `GET /api/crops` | any | Crop-wise tonnes and listing counts |
| `GET /api/impact` | any | CO₂e estimate and its assumptions |

### Examples

**Register / log in**: `POST /api/register` (login takes only `email` and `password`)
```json
{"name": "Gurpreet Singh", "email": "gurpreet@example.com", "role": "farmer", "password": "a-long-Strong#Pass-84"}
```
→ `200 {"name": "Gurpreet Singh", "role": "farmer", "csrf": "..."}`.
Passwords need 12–128 characters with upper- and lower-case letters, a digit and a symbol, no common words
or sequences, no 4 repeated characters in a row, and must not contain your name or email name.
Failed logins are limited per IP and per account (`429`).

**Create profile**: `POST /api/profile`
```json
// farmer
{"phone": "9876543210", "village": "Raikot", "district": "Ludhiana", "machinery": "Baler, Tractor", "lat": 30.9, "lng": 75.85}
// buyer
{"company": "Sangrur Biogas", "type": "biogas", "district": "Sangrur", "required_tonnes": 500, "max_radius_km": 150,
 "price_per_tonne": 2000, "accepted_crops": ["paddy", "wheat"], "available_from": "2026-11-01", "available_to": "2027-02-28"}
```
`lat`/`lng` are optional; without them a **simulated** location near the district centre is stored. → `201 {"ok": true}`

**Post stubble**: `POST /api/listings`
```json
{"crop_type": "paddy", "quantity_tonnes": 12.5, "acreage": 5, "pickup_date": "2026-11-30"}
```
→ `201 {"ok": true}`. Quantity 0.5–10 000 (rounded to 2 decimals); date today to +1 year.

**Edit stubble**: `PATCH /api/listings/<lid>` with `{"quantity_tonnes": 15, "pickup_date": "2026-12-05"}`
(either or both; other fields are ignored) → `200` the updated listing, or `404` if it isn't yours or is already booked.

**Ranked buyers**: `GET /api/listings/<lid>/buyers`
```json
[{"_id": "…", "company": "Sangrur Biogas Plant", "type": "biogas", "district": "Sangrur", "price_per_tonne": 2300,
  "required_tonnes": 2500, "max_radius_km": 150, "distance_km": 18.4, "distance_approx": true,
  "ml_ranked": true, "acceptance_probability": 0.84, "match_score": 84}]
```
`ml_ranked: false` means the model was unavailable and results are nearest-first.

**Book**: `POST /api/listings/<lid>/book` with `{"buyer_id": "<id>"}` → `200 {"buyer": "…", "distance_km": 18.4, "date": "30 Nov"}`;
`409` if the buyer can no longer take it or the listing is already booked.

**Impact**: `GET /api/impact`
```json
{"collected_tonnes": 100, "committed_tonnes": 150, "co2e_avoided_t": 12.44, "co2e_avoided_low_t": 2.96,
 "co2e_avoided_gross_t": 13.01, "transport_co2e_t": 0.57, "committed_co2e_avoided_t": 19.52,
 "distances_approximate": true, "assumptions": {"moisture_fraction": 0.1, "gwp100_ch4": 28, "…": "…"}}
```

## Security

CSRF tokens on all state-changing requests · per-IP and per-account login throttling (failed attempts only) ·
12+ character password policy · server-side validation and sanitisation of every field (types, ranges,
enums, ObjectIds; control characters and `<>{}$\` rejected; operator-injection payloads fail) · role-based
access control and ownership checks · session cookies `HttpOnly`, `SameSite=Lax`, `Secure` and `__Host-`
prefixed in production · Content-Security-Policy, `X-Frame-Options`, `nosniff`, `Referrer-Policy`,
`Permissions-Policy`, HSTS (production) · generic error messages (no stack traces) · secrets only in `.env`
(git-ignored) · demo accounts disabled in production.

## Testing

```bash
pip install -r requirements-dev.txt
TEST_MONGODB_URI=mongodb://localhost:27017 pytest        # Windows (PowerShell): $env:TEST_MONGODB_URI="mongodb://localhost:27017"; pytest
```

Tests use a **real MongoDB** (geospatial queries, validators and unique indexes can't be faked reliably), in
a randomly named throw-away database that is dropped afterwards. If no server is reachable, tests are
skipped with a message. Never point `TEST_MONGODB_URI` at a database you care about.

| File | Covers |
|---|---|
| `test_registration.py` | sign-up, password policy, input validation, profiles, CSRF, rate limit |
| `test_login.py` | login/logout, injection payloads, brute-force lockout, demo-account rules, cookie flags |
| `test_listings.py` | create / edit / delete, validation, buyer view |
| `test_matching.py` | crop, demand, window, radius rules; 2dsphere vs haversine; ML ranking and fallback |
| `test_bookings.py` | booking, double-booking, concurrent races, failure rollback, collection |
| `test_analytics.py` | district-wise and crop-wise aggregation (hand-checked and randomised), impact numbers |
| `test_emissions.py` | CO₂e formula against hand calculations |
| `test_authorization.py` | role matrix, ownership, CSRF, security headers |
| `test_errors.py` | database outage (503), generic 500s, 404/405/413, health check, clear startup error |
| `test_locations.py` | simulated-location labelling |
| `test_docs.py` | every API route is documented in this README |

## Deployment

1. Set `APP_ENV=production`, a random `SECRET_KEY`, `COOKIE_SECURE=true`, `DEMO_ACCOUNTS_ENABLED=false`.
   The app **refuses to start** in production with a hand-written key, insecure cookies or demo accounts enabled.
2. Serve over HTTPS behind a reverse proxy; run with a production WSGI server (`gunicorn app:app` on Linux,
   `waitress-serve app:app` on Windows), not `python app.py`.
3. With more than one worker set `RATELIMIT_STORAGE_URI=redis://…`.
4. Use an authenticated MongoDB (Atlas or a user/password in `MONGODB_URI`) and, ideally, a replica set.
5. Run `python -m ml.train_model` on the server (the model file is not in git).
6. Monitor `GET /api/health`. Remove any leftover demo users: `db.users.deleteMany({demo: true})`.

## Known limitations

* Locations are simulated unless users share GPS; district centres are approximate.
* The ML model is trained on synthetic data; accuracy on real behaviour is unknown.
* The CO₂e figure is an estimate with wide uncertainty (documented).
* No password reset, e-mail verification, or admin role yet; `cancelled` pickups are reserved but there is no cancel endpoint.
* Booking uses compensating steps rather than a database transaction.
* The UI has not been tested with automated browser tests; the Hindi and Punjabi strings should be reviewed by native speakers.

## License

No license has been chosen yet. Add a `LICENSE` file before making the repository public.

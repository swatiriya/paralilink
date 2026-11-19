"""Steps 6-7 - Acceptance probability and buyer ranking.

Works directly on the output of db.candidates(), which already carries
company, type, price_per_tonne, required_tonnes, max_radius_km, distance_km.
"""
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import joblib
import pandas as pd

from .preprocess import add_features

MODEL_PATH = Path(__file__).parent / "buyer_model.pkl"


@lru_cache(maxsize=1)
def _bundle():
    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            "buyer_model.pkl not found. Run: python -m ml.train_model")
    return joblib.load(MODEL_PATH)


def _lead_days(pickup_date, now=None):
    now = now or datetime.now(timezone.utc)
    if pickup_date.tzinfo is None:
        pickup_date = pickup_date.replace(tzinfo=timezone.utc)
    return max((pickup_date - now).days, 0)


def _frame(listing, buyers):
    lead = _lead_days(listing["pickup_date"])
    rows = [{
        "crop_type": listing["crop_type"],
        "quantity_tonnes": listing["quantity_tonnes"],
        "days_to_pickup": lead,
        "buyer_type": b.get("type"),
        "price_per_tonne": b.get("price_per_tonne"),
        "required_tonnes": b.get("required_tonnes"),
        "max_radius_km": b.get("max_radius_km"),
        "distance_km": b.get("distance_km"),
    } for b in buyers]
    return add_features(pd.DataFrame(rows))


def predict_acceptance(listing, buyer):
    """Probability (0-1) that `buyer` accepts `listing`."""
    return rank_buyers(listing, [buyer])[0]["acceptance_probability"]


def rank_buyers(listing, buyers):
    """Return the buyers (copies) sorted by acceptance probability, high->low.
    Each gets `acceptance_probability` (0-1) and `match_score` (0-100 int)."""
    if not buyers:
        return []
    b = _bundle()
    probs = b["model"].predict_proba(_frame(listing, buyers)[b["features"]])[:, 1]
    ranked = [{**x, "acceptance_probability": round(float(p), 4),
               "match_score": int(round(p * 100))}
              for x, p in zip(buyers, probs)]
    return sorted(ranked, key=lambda r: -r["acceptance_probability"])


if __name__ == "__main__":  # demo with fake candidates
    listing = {"crop_type": "paddy", "quantity_tonnes": 20,
               "pickup_date": datetime.now(timezone.utc)}
    demo = [
        {"company": "Near Biogas", "type": "biogas", "price_per_tonne": 2300,
         "required_tonnes": 2500, "max_radius_km": 120, "distance_km": 15},
        {"company": "Far Cardboard", "type": "cardboard", "price_per_tonne": 1500,
         "required_tonnes": 300, "max_radius_km": 80, "distance_km": 75},
        {"company": "Mid Biomass", "type": "biomass", "price_per_tonne": 2000,
         "required_tonnes": 1200, "max_radius_km": 120, "distance_km": 60},
    ]
    for r in rank_buyers(listing, demo):
        print(f"{r['company']:<15}{r['match_score']:>4}%")

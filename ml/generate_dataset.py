"""Step 1 - Synthetic dataset of farmer-listing / buyer-offer records.

Each row is ONE offer: a listing shown to ONE eligible buyer, and whether that
buyer accepted. Only hard-rule-eligible pairs are generated (crop accepted,
enough demand, inside pickup radius) because in production the model only
re-ranks the buyers returned by db.candidates().

The acceptance probability follows business-plausible assumptions (below) plus
noise, so the model has real signal to learn but is not trivially perfect.
These assumptions are SYNTHETIC: retrain on real pickups once enough exist.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

CROPS = ["paddy", "wheat", "cotton", "sugarcane"]
TYPES = ["biogas", "biomass", "brick_kiln", "cardboard"]

# Assumed buyer-type preference per crop (logit bonus)
AFFINITY = {
    "biogas":     {"paddy": 0.6, "wheat": 0.0, "cotton": -0.4, "sugarcane": 0.8},
    "biomass":    {"paddy": 0.5, "wheat": 0.4, "cotton": 0.3, "sugarcane": 0.2},
    "brick_kiln": {"paddy": 0.4, "wheat": 0.6, "cotton": -0.2, "sugarcane": -0.3},
    "cardboard":  {"paddy": 0.2, "wheat": 0.8, "cotton": -0.6, "sugarcane": 0.3},
}
CROP_PRICE_BASE = {"paddy": 1900, "wheat": 2100, "cotton": 1700, "sugarcane": 1800}


def generate(n=6000, seed=42):
    rng = np.random.default_rng(seed)
    crop = rng.choice(CROPS, n, p=[0.4, 0.3, 0.15, 0.15])
    btype = rng.choice(TYPES, n)
    qty = np.round(rng.gamma(2.5, 8, n).clip(0.5, 80), 1)
    required = rng.choice([300, 600, 1200, 2500, 5000], n).astype(float)
    max_radius = rng.choice([40, 80, 120, 200], n).astype(float)
    # distance is within the buyer's radius (eligibility rule)
    distance = np.round(max_radius * rng.beta(2, 2.2, n), 1).clip(0.1)
    price = np.round(rng.normal(2000, 350, n).clip(1200, 3000))
    lead = rng.integers(0, 46, n)  # days until pickup

    base = np.array([CROP_PRICE_BASE[c] for c in crop])
    aff = np.array([AFFINITY[t][c] for t, c in zip(btype, crop)])
    logit = (
        0.3
        + 1.6 * (price - base) / 500            # better price -> accept
        - 2.4 * (distance / max_radius)         # far (relative to reach) -> reject
        - 0.012 * distance                      # absolute haul cost
        + 0.9 * np.minimum(required / (qty * 40), 1.5)  # plenty of spare demand
        - 0.9 * (qty > 40)                      # very large lots are hard
        - 0.8 * (lead < 3)                      # too little notice
        + 0.3 * ((lead >= 7) & (lead <= 21))    # comfortable planning window
        + aff
        + rng.normal(0, 0.6, n)                 # unexplained human behaviour
    )
    accepted = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)

    df = pd.DataFrame({
        "crop_type": crop, "quantity_tonnes": qty, "days_to_pickup": lead,
        "buyer_type": btype, "price_per_tonne": price,
        "required_tonnes": required, "max_radius_km": max_radius,
        "distance_km": distance, "accepted": accepted,
    })
    # Inject realistic dirt so the preprocessing step has real work to do
    df = pd.concat([df, df.sample(40, random_state=seed)])  # duplicates
    for col, k in (("price_per_tonne", 60), ("distance_km", 40), ("buyer_type", 30)):
        df.loc[df.sample(k, random_state=hash(col) % 999).index, col] = np.nan
    df.loc[df.sample(15, random_state=3).index, "quantity_tonnes"] = -5  # invalid
    df["crop_type"] = df["crop_type"].where(~df.index.isin(df.sample(25, random_state=5).index),
                                            df["crop_type"].str.upper())
    return df.sample(frac=1, random_state=seed).reset_index(drop=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=6000)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    out = Path(__file__).parent / "synthetic_matches.csv"
    df = generate(a.rows, a.seed)
    df.to_csv(out, index=False)
    print(f"Wrote {len(df)} rows to {out}  (acceptance rate {df['accepted'].mean():.1%})")

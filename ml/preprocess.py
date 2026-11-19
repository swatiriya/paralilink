"""Step 2 - Cleaning + feature preparation, shared by training AND prediction."""
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from .generate_dataset import CROPS, TYPES

NUMERIC = ["quantity_tonnes", "days_to_pickup", "price_per_tonne",
           "required_tonnes", "max_radius_km", "distance_km", "distance_ratio",
           "demand_cover"]
CATEGORICAL = ["crop_type", "buyer_type"]
FEATURES = NUMERIC + CATEGORICAL
TARGET = "accepted"


def clean(df):
    """Row-level cleaning. Safe to apply to training data only (drops rows)."""
    df = df.drop_duplicates().copy()
    for c in CATEGORICAL:
        df[c] = df[c].astype(object).where(df[c].notna(), np.nan)
        df[c] = df[c].map(lambda v: v.strip().lower() if isinstance(v, str) else np.nan)
    df.loc[~df["crop_type"].isin(CROPS), "crop_type"] = np.nan
    df.loc[~df["buyer_type"].isin(TYPES), "buyer_type"] = np.nan
    for c in ["quantity_tonnes", "days_to_pickup", "price_per_tonne",
              "required_tonnes", "max_radius_km", "distance_km"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # Invalid values -> missing (imputed later) or dropped when unusable
    df.loc[df["quantity_tonnes"] <= 0, "quantity_tonnes"] = np.nan
    df.loc[df["price_per_tonne"] <= 0, "price_per_tonne"] = np.nan
    df.loc[df["distance_km"] < 0, "distance_km"] = np.nan
    df = df.dropna(subset=["quantity_tonnes", "crop_type", TARGET])  # essentials
    df[TARGET] = df[TARGET].astype(int)
    return df.reset_index(drop=True)


def add_features(df):
    """Derived features. Used identically at training and prediction time."""
    df = df.copy()
    df["distance_ratio"] = df["distance_km"] / df["max_radius_km"]
    df["demand_cover"] = df["required_tonnes"] / df["quantity_tonnes"]
    return df


def build_preprocessor():
    """Imputation + one-hot encoding, stored INSIDE the saved model so that
    prediction applies exactly the same transformations."""
    num = SimpleImputer(strategy="median")
    cat = Pipeline([("imp", SimpleImputer(strategy="most_frequent")),
                    ("oh", OneHotEncoder(handle_unknown="ignore"))])
    return ColumnTransformer([("num", num, NUMERIC), ("cat", cat, CATEGORICAL)])

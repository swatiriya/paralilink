"""Steps 3-5 - Train Random Forest, evaluate, save buyer_model.pkl."""
import json
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

from . import generate_dataset
from .preprocess import (CATEGORICAL, FEATURES, NUMERIC, TARGET, add_features,
                         build_preprocessor, clean)

HERE = Path(__file__).parent
MODEL_PATH = HERE / "buyer_model.pkl"
CSV_PATH = HERE / "synthetic_matches.csv"


def main():
    if not CSV_PATH.exists():
        generate_dataset.generate().to_csv(CSV_PATH, index=False)
    raw = pd.read_csv(CSV_PATH)
    df = add_features(clean(raw))
    print(f"Rows: raw={len(raw)}  after cleaning={len(df)}")

    X, y = df[FEATURES], df[TARGET]
    X_tr, X_te, y_tr, y_te = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=42)

    model = Pipeline([
        ("prep", build_preprocessor()),
        ("rf", RandomForestClassifier(
            n_estimators=300, max_depth=12, min_samples_leaf=5,
            class_weight="balanced", n_jobs=-1, random_state=42)),
    ])
    model.fit(X_tr, y_tr)

    pred = model.predict(X_te)
    proba = model.predict_proba(X_te)[:, 1]
    metrics = {
        "accuracy": accuracy_score(y_te, pred),
        "precision": precision_score(y_te, pred),
        "recall": recall_score(y_te, pred),
        "f1": f1_score(y_te, pred),
        "roc_auc": roc_auc_score(y_te, proba),
        "test_rows": int(len(y_te)),
    }
    print("\nTest-set evaluation")
    for k, v in metrics.items():
        print(f"  {k:<10}{v:.4f}" if isinstance(v, float) else f"  {k:<10}{v}")
    print("  confusion matrix [[TN FP] [FN TP]]:\n",
          confusion_matrix(y_te, pred))

    names = model.named_steps["prep"].get_feature_names_out()
    imp = sorted(zip(names, model.named_steps["rf"].feature_importances_),
                 key=lambda t: -t[1])[:8]
    print("\nTop features:")
    for n, v in imp:
        print(f"  {n:<32}{v:.3f}")

    joblib.dump({"model": model, "features": FEATURES, "metrics": metrics}, MODEL_PATH)
    (HERE / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print(f"\nSaved {MODEL_PATH}")


if __name__ == "__main__":
    main()

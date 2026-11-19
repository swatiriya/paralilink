# ParaliLink ML module
python -m ml.generate_dataset   # synthetic_matches.csv
python -m ml.train_model        # trains, prints metrics, writes buyer_model.pkl
python -m ml.predict            # demo ranking
Flask (`GET /api/listings/<id>/buyers`) loads buyer_model.pkl automatically and
falls back to distance ordering if the model or scikit-learn is unavailable.

# AEGIS ML package

Install and train from repository root:

```bash
python -m venv .venv
python -m pip install -r ml/requirements-ml.txt
python -m ml.train
```

The trainer scans `data/incidents/` for `.log` and `.txt` files, saves the four requested joblib artifacts and config under `models/ml/`, and writes evaluation outputs under `evaluation/ml/`.

Inference:

```bash
python -m ml.inference data/incidents/Apache/app.log --output /tmp/analysis.json
```

Root-cause labels are regex-generated weak labels. Holdout metrics measure agreement with those rules, not independent human ground truth. Isolation Forest is unsupervised; anomaly precision/recall/F1 require ground-truth anomaly labels. The scripts do not fabricate those metrics.

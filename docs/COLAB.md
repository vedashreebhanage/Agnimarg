# Training on Google Colab (T4 GPU)

1. Copy the feature tables (the per-season parquet files, about 1 GB, not in git) to Google Drive: `MyDrive/agnimarg/tables`.
2. Open `notebooks/colab_train.ipynb` in Colab, choose Runtime > T4 GPU, run top to bottom.
3. The notebook trains a small neural network and prints PR-AUC on the 2024-2026 test seasons next to LightGBM's 0.028.
4. Only a clear improvement justifies adding it to `ml/train.py`. Anything added must pass `ml/calibration.compare` and `ml/ablation.py` first.

LightGBM itself trains in minutes on a laptop CPU; the GPU is for the neural experiments and for Sentinel-2 imagery work (burn-scar maps) in Phase 3b.

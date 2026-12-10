# Training on Google Colab (T4 GPU)

Use `notebooks/colab_full_pipeline.ipynb` (rebuilds everything from public data, then trains). The older `colab_train.ipynb` only experiments on tables you already have.
2. Open `notebooks/colab_train.ipynb` in Colab, choose Runtime > T4 GPU, run top to bottom.
3. The notebook trains a small neural network and prints PR-AUC on the 2024-2026 test seasons next to LightGBM's 0.028.
4. Only a clear improvement justifies adding it to `ml/train.py`. Anything added must pass `ml/calibration.compare` and `ml/ablation.py` first.

LightGBM itself trains in minutes on a laptop CPU; the GPU is for the neural experiments and for Sentinel-2 imagery work (burn-scar maps) in Phase 3b.

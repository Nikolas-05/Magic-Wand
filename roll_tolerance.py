"""
test_model.py - evaluate the saved OnHW CNN on held-out data.

1. Baseline accuracy and the most common mistakes
2. Roll sweep: rotate every sample about the pen axis by an offset and measure accuracy
     - "raw":     rotation applied to the data as-is   (is the model roll-tolerant?)
     - "aligned": each sample first roll-aligned to TRAIN_ROLL_DEG, like live_predict does,
                  then rotated by the offset           (how sensitive is it to alignment error?)
3. Gain sweep: scale accel / gyro (is it sensitive to ACC_SCALE / GYRO_SCALE errors?)

The checkpoint holds the model from the LAST fold only, so test on that fold's test set.
Other folds' test writers appear in this model's training data, which would inflate accuracy.
"""
import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
from collections import Counter

import numpy as np
import torch

from landon_model import CNN, load, device

CKPT = "onhw_upper_acc2_gyro.pt"
FOLD = 4                          # must be the fold the checkpoint was trained on (last in FOLDS)
TRAIN_ROLL_DEG = 108.0            # same constant as live_predict.py
OFFSETS = range(-90, 91, 15)      # roll offsets in degrees
GAINS = (0.5, 0.7, 1.0, 1.4, 2.0)

# ---- load checkpoint ----
ck = torch.load(CKPT, map_location=device, weights_only=False)
CLASSES, MEAN, STD, COLS = ck["classes"], np.asarray(ck["mean"]), np.asarray(ck["std"]), ck["cols"]
model = CNN(len(COLS), len(CLASSES), width=ck["width"]).to(device)
model.load_state_dict(ck["model"])
model.eval()

# ---- load held-out data (raw dataset units, resampled to STEPS, (N, STEPS, 6)) ----
X, y = load(FOLD, "test", COLS)
cid = {c: i for i, c in enumerate(CLASSES)}
y = np.array([cid[c] for c in y])
print(f"Fold {FOLD} test set: {len(X)} samples, {len(CLASSES)} classes\n")


# ---------------------------------------------------------------- helpers
def predict(Xraw):
    """Raw dataset-unit samples -> predicted class indices (normalizes with the checkpoint stats)."""
    z = ((Xraw - MEAN) / STD).astype(np.float32)
    preds = []
    with torch.no_grad():
        for i in range(0, len(z), 512):
            preds.append(model(torch.from_numpy(z[i:i + 512]).to(device)).argmax(1).cpu())
    return torch.cat(preds).numpy()


def accuracy(Xraw):
    return float((predict(Xraw) == y).mean())


def rot_y(X, phi):
    """Rotate accel and gyro about the pen axis (dataset Y). phi: radians, scalar or (N, 1)."""
    c, s = np.cos(phi), np.sin(phi)
    out = X.copy()
    for i in (0, 3):                                  # (accX, accZ) and (gyrX, gyrZ)
        out[:, :, i] = c * X[:, :, i] - s * X[:, :, i + 2]
        out[:, :, i + 2] = s * X[:, :, i] + c * X[:, :, i + 2]
    return out


def roll_align(X):
    """Per-sample version of live_predict's roll_align."""
    th = np.arctan2(X[:, :, 2].mean(1), X[:, :, 0].mean(1))[:, None]    # (N, 1)
    return rot_y(X, np.radians(TRAIN_ROLL_DEG) - th), np.degrees(th[:, 0])


# ---------------------------------------------------------------- 1. baseline
pred = predict(X)
print(f"Baseline accuracy: {100 * (pred == y).mean():.2f}%")
errs = Counter((CLASSES[t], CLASSES[p]) for t, p in zip(y, pred) if t != p)
totals = Counter(CLASSES[t] for t in y)
print("Most common mistakes (true -> predicted):")
for (t, p), n in errs.most_common(8):
    print(f"  {t} -> {p}: {n:3d}  ({100 * n / totals[t]:.1f}% of '{t}')")

# ---------------------------------------------------------------- 2. roll sweep
Xal, angles = roll_align(X)
p5, p50, p95 = np.percentile(angles, [5, 50, 95])
print(f"\nGravity roll angle in test data: median {p50:.0f}, 5-95% {p5:.0f}..{p95:.0f} deg")
print(f"\nRoll offset sweep ({len(X)} samples):")
print("  offset    raw    aligned")
for deg in OFFSETS:
    phi = np.radians(deg)
    print(f"  {deg:+4d}    {100 * accuracy(rot_y(X, phi)):5.1f}   {100 * accuracy(rot_y(Xal, phi)):5.1f}")

# ---------------------------------------------------------------- 3. gain sweep
print("\nGain sweep (1.0 = unchanged):")
print("  gain    accel   gyro")
for g in GAINS:
    Xa, Xg = X.copy(), X.copy()
    Xa[:, :, :3] *= g
    Xg[:, :, 3:] *= g
    print(f"  x{g:<4}   {100 * accuracy(Xa):5.1f}   {100 * accuracy(Xg):5.1f}")

print("\nA setting is only meaningful if it clearly beats its neighbours.")
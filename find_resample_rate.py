"""
Find the best resampling length (STEPS) for the OnHW CNN, and check whether
resampling is needed at all.

What it does
  1. Prints the distribution of raw recording lengths.
  2. For each candidate STEPS, trains the same CNN on a train/validation split
     of the TRAIN data (the test set is never used for choosing).
  3. Also tries "pad": no resampling, just zero-pad / truncate to a fixed length.
  4. Picks the smallest setting within one std of the best validation score,
     then reports test accuracy for that one setting only.

Run:  python find_resample_rate.py
"""
import os
from collections import Counter

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import TensorDataset, DataLoader

# ------------------------------------------------------------------ config
ROOT = os.path.join(os.getcwd(), "onhw-chars_2021-06-30", "onhw-chars_2021-06-30")
MODE = "upper"
FOLD = 0                              # one fold keeps the sweep fast
COLS = list(range(3, 9))              # Acc2 + Gyro
CANDIDATES = [16, 32, 48, 64, 96, 128, 192]
INCLUDE_PAD = True                    # also test "no resampling" (pad/truncate)
PAD_PERCENTILE = 95                   # pad length = this percentile of raw lengths
EPOCHS = 30                           # fewer than the real run, enough to compare
SEEDS = [0, 1, 2]                     # repeat each setting; seed noise is real
BATCH, LR, WIDTH = 64, 1e-3, 128
VAL_FRAC = 0.15

DEFAULT_MERGE = {c.upper(): c for c in "ckopsuvwxyz"}
DEFAULT_MERGE["I"] = "l"

device = "cuda" if torch.cuda.is_available() else "cpu"


# ------------------------------------------------------------------ data
def load_raw(fold, part):
    """Return a list of (T, 6) float32 arrays and a list of (merged) labels."""
    folder = os.path.join(ROOT, f"onhw2_{MODE}_indep_{fold}")
    X = np.load(os.path.join(folder, f"X_{part}.npy"), allow_pickle=True)
    y = np.load(os.path.join(folder, f"y_{part}.npy"), allow_pickle=True)
    xs, ys = [], []
    for x, label in zip(X, y):
        x = np.asarray(x, dtype=np.float32)
        if x.ndim != 2 or len(x) < 2:
            continue
        xs.append(x[:, COLS])
        label = str(label)
        ys.append(DEFAULT_MERGE.get(label, label))
    return xs, ys


def fit_length(x, n, how):
    """Make one recording exactly n steps long."""
    if how == "resample":
        t_old = np.linspace(0, 1, len(x))
        t_new = np.linspace(0, 1, n)
        out = np.stack([np.interp(t_new, t_old, x[:, c]) for c in range(x.shape[1])], axis=1)
        return out.astype(np.float32)
    # "pad": keep original time scale, cut or zero-pad at the end
    out = np.zeros((n, x.shape[1]), dtype=np.float32)
    k = min(n, len(x))
    out[:k] = x[:k]
    return out


def to_tensor(raw, n, how, mean, std):
    # normalize first (with train stats), so padded zeros mean "average value"
    return np.stack([fit_length((x - mean) / std, n, how) for x in raw])


# ------------------------------------------------------------------ model
class CNN(nn.Module):
    """Same model as before, but the flatten size is measured, not hardcoded."""

    def __init__(self, n_in, n_cls, steps, width=WIDTH):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(n_in, width, 4), nn.ReLU(), nn.BatchNorm1d(width), nn.MaxPool1d(2), nn.Dropout(0.4),
            nn.Conv1d(width, width, 4), nn.ReLU(), nn.BatchNorm1d(width), nn.MaxPool1d(2), nn.Dropout(0.4),
            nn.Flatten(),
        )
        self.conv.eval()
        with torch.no_grad():                                   # dummy pass to get the size
            flat = self.conv(torch.zeros(1, n_in, steps)).shape[1]
        self.conv.train()
        self.head = nn.Sequential(
            nn.Linear(flat, 100), nn.ReLU(), nn.Dropout(0.4), nn.Linear(100, n_cls)
        )

    def forward(self, x):                                       # x: (B, steps, C)
        return self.head(self.conv(x.transpose(1, 2)))


def acc_of(model, X, y):
    model.eval()
    dl = DataLoader(TensorDataset(torch.from_numpy(X), torch.from_numpy(y)), 512)
    correct = 0
    with torch.no_grad():
        for xb, yb in dl:
            correct += (model(xb.to(device)).argmax(1).cpu() == yb).sum().item()
    return correct / len(y)


def train_once(Xtr, ytr, n_cls, steps, seed):
    torch.manual_seed(seed)
    model = CNN(Xtr.shape[-1], n_cls, steps).to(device)
    opt = torch.optim.Adam(model.parameters(), LR)
    loss_fn = nn.CrossEntropyLoss()
    dl = DataLoader(TensorDataset(torch.from_numpy(Xtr), torch.from_numpy(ytr)), BATCH, shuffle=True)
    for _ in range(EPOCHS):
        model.train()
        for xb, yb in dl:
            opt.zero_grad()
            loss_fn(model(xb.to(device)), yb.to(device)).backward()
            opt.step()
    return model


# ------------------------------------------------------------------ main
if __name__ == "__main__":
    print("device:", device)
    raw_tr, y_tr = load_raw(FOLD, "train")
    raw_te, y_te = load_raw(FOLD, "test")

    # ---- 1. length statistics
    lens = np.array([len(x) for x in raw_tr])
    print(f"\nRaw recording lengths (train, n={len(lens)}):")
    print(f"  min {lens.min()} | 5% {np.percentile(lens,5):.0f} | median {np.median(lens):.0f} "
          f"| 95% {np.percentile(lens,95):.0f} | max {lens.max()}")
    print("  Candidates far below the median throw detail away; far above it just interpolate.")

    classes = sorted(set(y_tr))
    cid = {c: i for i, c in enumerate(classes)}
    assert set(y_te) <= set(classes), "test has letters missing from train"
    y_all = np.array([cid[c] for c in y_tr])
    y_test = np.array([cid[c] for c in y_te])

    # fixed train/validation split, identical for every setting
    rng = np.random.default_rng(123)
    perm = rng.permutation(len(raw_tr))
    n_val = int(VAL_FRAC * len(perm))
    val_idx, fit_idx = perm[:n_val], perm[n_val:]
    raw_fit = [raw_tr[i] for i in fit_idx]
    raw_val = [raw_tr[i] for i in val_idx]
    y_fit, y_val = y_all[fit_idx], y_all[val_idx]

    # normalization stats from the fitting part only, over raw (unresampled) rows
    cat = np.concatenate(raw_fit)
    mean, std = cat.mean(0), cat.std(0) + 1e-8

    # ---- 2. sweep
    settings = [("resample", n) for n in CANDIDATES]
    if INCLUDE_PAD:
        settings.append(("pad", int(np.percentile(lens, PAD_PERCENTILE))))

    results = {}
    print(f"\nSweeping {len(settings)} settings x {len(SEEDS)} seeds, {EPOCHS} epochs each...")
    for how, n in settings:
        Xf = to_tensor(raw_fit, n, how, mean, std)
        Xv = to_tensor(raw_val, n, how, mean, std)
        accs = []
        for s in SEEDS:
            model = train_once(Xf, y_fit, len(classes), n, s)
            accs.append(acc_of(model, Xv, y_val))
        results[(how, n)] = (np.mean(accs), np.std(accs))
        print(f"  {how:8s} {n:4d}   val acc {100*np.mean(accs):5.2f}% +/- {100*np.std(accs):4.2f}")

    # ---- 3. choose: smallest setting within 1 std of the best
    best_key = max(results, key=lambda k: results[k][0])
    best_mean, best_std = results[best_key]
    threshold = best_mean - best_std
    ok = [k for k in results if results[k][0] >= threshold]
    choice = min(ok, key=lambda k: k[1])                 # cheapest length that is still tied
    print(f"\nBest raw score : {best_key}  ({100*best_mean:.2f}%)")
    print(f"Within noise   : {ok}")
    print(f"Chosen         : {choice}  (smallest length not clearly worse than the best)")

    resample_scores = {k: v for k, v in results.items() if k[0] == "resample"}
    if INCLUDE_PAD and ("pad", settings[-1][1]) in results:
        pad_mean = results[("pad", settings[-1][1])][0]
        best_rs = max(v[0] for v in resample_scores.values())
        if pad_mean >= best_rs - best_std:
            print("Padding is within noise of resampling: resampling is not clearly needed.")
        else:
            print("Resampling beats padding by more than the noise: keep resampling.")

    # ---- 4. one honest test evaluation, chosen setting only, trained on the full train set
    how, n = choice
    cat_full = np.concatenate(raw_tr)
    mean_f, std_f = cat_full.mean(0), cat_full.std(0) + 1e-8
    Xtr_full = to_tensor(raw_tr, n, how, mean_f, std_f)
    Xte = to_tensor(raw_te, n, how, mean_f, std_f)
    test_accs = []
    for s in SEEDS:
        model = train_once(Xtr_full, y_all, len(classes), n, s)
        test_accs.append(acc_of(model, Xte, y_test))
    print(f"\nTest accuracy for {choice}: {100*np.mean(test_accs):.2f}% +/- {100*np.std(test_accs):.2f} "
          f"(fold {FOLD}, {len(SEEDS)} seeds)")
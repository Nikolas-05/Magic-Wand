import os
from collections import Counter

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import TensorDataset, DataLoader

ROOT = os.path.join(os.getcwd(), "onhw-chars_2021-06-30", "onhw-chars_2021-06-30")
FOLDS = [0, 1, 2, 3, 4]
EPOCHS = 40
BATCH = 64
LR= 1e-3
WIDTH = 128                        # conv filters per layer (paper used 64)
STEPS = 48                       # every sample is resampled to this length
ROLL_DEG = 30     # random roll range (+/-)
GAIN = 0.15       # +/-15% accel gain error (gyro matters little)


# Assumed column order: Acc1(0-2) Acc2(3-5) Gyro(6-8) Mag(9-11) Force(12)
COLS = list(range(3, 9))           # Acc2 + Gyro only

device = "cuda" if torch.cuda.is_available() else "cpu"

# resampling so all are size STEPS (based on the mean of 49), matrix need to be the same size to stack and mult, removes writing speed differences

def resample(x, n=STEPS):
    x = np.asarray(x, dtype=np.float32)
    t_old = np.linspace(0, 1, len(x))
    t_new = np.linspace(0, 1, n)
    out = np.stack([np.interp(t_new, t_old, x[:, c]) for c in range(x.shape[1])], axis=1) #linear interpolation for each of the 6 measurements
    return out.astype(np.float32)          # np.interp returns float64; the model needs float32

# create tensor data from values in files

def load(fold, part, cols):
    folder = rf"{ROOT}\onhw2_upper_indep_{fold}"
    X = np.load(rf"{folder}\X_{part}.npy", allow_pickle=True)
    y = np.load(rf"{folder}\y_{part}.npy", allow_pickle=True)
    Xs= []
    ys=[] 
    skipped = 0
    for x, label in zip(X, y):
        x = np.asarray(x, dtype=np.float32)
        if x.ndim != 2 or len(x) < 2:      # empty or malformed recording
            skipped += 1
            continue
        Xs.append(resample(x[:, cols])) #Xs[0][52, 1]     # list index, then array index, can't be used for training need to stack
        ys.append(str(label))
    if skipped:
        print(f"    [{part} fold {fold}] skipped {skipped} empty/malformed samples")
    return np.stack(Xs), ys                # X: (N, 48, Cols), y: list of letters

# model inherited from nn
class CNN(nn.Module):
    def __init__(self, n_in, n_class, width=WIDTH):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(n_in, width, 4), nn.ReLU(), nn.BatchNorm1d(width), nn.MaxPool1d(2), nn.Dropout(0.4),
            nn.Conv1d(width, width, 4), nn.ReLU(), nn.BatchNorm1d(width), nn.MaxPool1d(2), nn.Dropout(0.4),
            nn.Flatten(),                                  # width ch * 9 for steps = 48 see output size section of https://youtu.be/pDdP0TFzsoQ?si=u6I_s6UohLWCShey
            nn.Linear(width * 9, 100), nn.ReLU(), nn.Dropout(0.4),
            nn.Linear(100, n_class),
        )
# n_in is 6 (acc xyz +gyr pitch,yaw,roll), n_class is 26 (letters of alphabet)
# sequenctila is the order performed
#Conv1d is calling the 1d CNN model and converting 6 to width for the first one
# ReLU introduces changes between linear weighted sums (see 43:15 of https://youtu.be/r1bquDz5GGA?si=2guKgsgl2J4DsUuv)
# batchnorm1d normalizes output so they stay in range (x-mean)/std
# dropout removes that percent of the data and scales them up so that magnitude stays saem, more robust and less reliant on single data, adds noise
# pool splits data into n (2) section and takes max, see 3:00 (https://youtu.be/pDdP0TFzsoQ?si=IWQrE1uDnung80fl)
    def forward(self, x):                                  # x: (B, 64, C)
        return self.net(x.transpose(1, 2))
    
def predict(model, dl):
    model.eval()
    # don't need the dropout
    preds = []
    with torch.no_grad():
        # this is a prediction so don't need backwards gradiants
        for xb, _ in dl:
            preds.append(model(xb.to(device)).argmax(1).cpu())
            # argmax picks the best match letter, cpu cause can't pull from gpu
    return torch.cat(preds).numpy()
# cat is like concatenate


def accuracy(model, dl, y_true):
    return float((predict(model, dl) == y_true).mean())
# element by elment comparison like a map 

def augment(X, rng):
    """X: (N, STEPS, 6) raw dataset units, before normalisation."""
    n = len(X)
    phi = np.radians(rng.uniform(-ROLL_DEG, ROLL_DEG, size=(n, 1)))
    c, s = np.cos(phi), np.sin(phi)
    out = X.copy()
    for i in (0, 3):
        out[:, :, i] = c * X[:, :, i] - s * X[:, :, i + 2]
        out[:, :, i + 2] = s * X[:, :, i] + c * X[:, :, i + 2]
    out[:, :, :3] *= rng.uniform(1 - GAIN, 1 + GAIN, size=(n, 1, 1)).astype(np.float32)
    out[:, :, 3:] *= rng.uniform(0.7, 1.4, size=(n, 1, 1)).astype(np.float32)
    return out


#maybe add to increase accuracy we will see

# ------------------------------------------------------------------ run fold
def run_fold(fold, cols):
    Xtr, ytr = load(fold, "train", cols)
    Xte, yte = load(fold, "test", cols)

    # normalize with TRAIN statistics only
    rng = np.random.default_rng(fold)
    Xtr_raw = Xtr                                   # before normalising
    mean = Xtr.reshape(-1, Xtr.shape[-1]).mean(0)
    std = Xtr.reshape(-1, Xtr.shape[-1]).std(0) + 1e-8
    Xtr, Xte = (Xtr - mean) / std, (Xte - mean) / std

    classes = sorted(set(ytr))
    cid = {c: i for i, c in enumerate(classes)}
    assert set(yte) <= set(classes), "test set has letters missing from train"
    ytr_i = np.array([cid[c] for c in ytr])
    yte_i = np.array([cid[c] for c in yte])

    train_eval_dl = DataLoader(TensorDataset(torch.from_numpy(Xtr), torch.from_numpy(ytr_i)), 512)
    test_dl = DataLoader(TensorDataset(torch.from_numpy(Xte), torch.from_numpy(yte_i)), 512)

    torch.manual_seed(fold)
    model = CNN(Xtr.shape[-1], len(classes)).to(device)
    opt = torch.optim.Adam(model.parameters(), LR)
    loss_fn = nn.CrossEntropyLoss()
    
    for epoch in range(EPOCHS):
        model.train()
        Xaug = ((augment(Xtr_raw, rng) - mean) / std).astype(np.float32)
        train_dl = DataLoader(TensorDataset(torch.from_numpy(Xaug), torch.from_numpy(ytr_i)), BATCH, shuffle=True)
        for xb, yb in train_dl:
            opt.zero_grad()
            loss_fn(model(xb.to(device)), yb.to(device)).backward()
            opt.step()
        if (epoch + 1) % 10 == 0:
            print(f"    fold {fold} epoch {epoch+1:03d}  "
                  f"train {accuracy(model, train_eval_dl, ytr_i):.3f}  "
                  f"test {accuracy(model, test_dl, yte_i):.3f}")

    # Report the FINAL epoch (don't pick the best epoch on the test set).
    pred_i = predict(model, test_dl)
    true_letters = [classes[i] for i in yte_i]
    pred_letters = [classes[i] for i in pred_i]
    acc = float((pred_i == yte_i).mean())
    return acc, true_letters, pred_letters, model, classes, mean, std

# ------------------------------------------------------------------ main loop
if __name__ == "__main__":
    print("device:", device, "| channels:", COLS, "| epochs:", EPOCHS, "| width:", WIDTH)
    
    accs = []
    all_true, all_pred = [], []
    
    for fold in FOLDS:
        acc, t, p, model, classes, mean, std = run_fold(fold, COLS)
        accs.append(acc)
        all_true += t
        all_pred += p
        print(f"  fold {fold}: test acc {acc:.4f}")
    
    print(f"\n=== 5-fold writer-independent summary (acc2+gyro, {len(classes)} classes) ===")
    print(f"class accuracy : {100*np.mean(accs):5.2f}% +/- {100*np.std(accs):4.2f}")
    
    # ---- mistakes
    class_totals = Counter(all_true)
    errors = Counter((t, p) for t, p in zip(all_true, all_pred) if t != p)
    print("\nMost common mistakes (true -> predicted):")
    for (t, p), n in errors.most_common(15):
        print(f"  {t} -> {p}: {n:4d}  ({100*n/class_totals[t]:4.1f}% of all '{t}')")
    
    # ---- save the last fold's model + preprocessing + merge map
    torch.save({"model": model.state_dict(), "classes": classes, "mean": mean, "std": std,
                "cols": COLS, "steps": STEPS, "width": WIDTH},
               "onhw_upper_acc2_gyro.pt")
    print("Saved model to onhw_upper_acc2_gyro.pt")
    

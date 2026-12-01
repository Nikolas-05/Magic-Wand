
import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"      # must come before numpy / torch
import numpy as np
import torch
import torch.nn as nn

import landon_model as M              # your training script
import landon_prediction as LP      # loads the checkpoint; provides to_model_space, rot_y, SAVE_PATH

for name in ("load", "COLS"):
    if not hasattr(M, name):
        raise SystemExit(f"model.py has no '{name}': it must be the full training script "
                         "(the one with load() and COLS), not just the CNN class.")

OUT = "onhw_upper_acc2_gyro_ft.pt"
DATA = LP.SAVE_PATH
FOLD = 4                       # the fold the saved model was trained on
N_ONHW = 4000                  # OnHW samples mixed in so the other letters aren't forgotten
EPOCHS = 20
LR = 1e-4
BATCH = 64
REPEAT = 10                    # each of your recordings is used this many times per epoch (augmented)
HOLDOUT = 0.2                  # last 20% of each letter's recordings are kept for testing

rng = np.random.default_rng(0)
torch.manual_seed(0)
ck = LP.ck
classes = ck["classes"]
cid = {c: i for i, c in enumerate(classes)}
mean, std = np.asarray(ck["mean"], np.float32), np.asarray(ck["std"], np.float32)
net = LP.model

# ---- your recordings -> model space (dataset axis order, roll-aligned)
if not os.path.exists(DATA):
    raise SystemExit(f"{DATA} not found. Record letters in live_predict.py and press K to save.")
d = np.load(DATA, allow_pickle=True)
Xm = np.stack([LP.to_model_space(x) for x in d["X"]]).astype(np.float32)
ym = np.array([cid[c] for c in d["y"]])
tr, va = [], []
for c in np.unique(ym):
    idx = np.where(ym == c)[0]
    k = max(1, int(round(len(idx) * HOLDOUT)))
    va += list(idx[-k:])
    tr += list(idx[:-k])
    if len(idx) < 8:
        print(f"warning: only {len(idx)} recordings of '{classes[c]}'")
Xtr, ytr, Xva, yva = Xm[tr], ym[tr], Xm[va], ym[va]
print(f"your data: {len(tr)} train, {len(va)} held out, letters {sorted(set(d['y']))}")

# ---- OnHW samples (already in dataset units/axes)
Xo, yo = M.load(FOLD, "train", M.COLS)
keep = [i for i, c in enumerate(yo) if c in cid]
pick = rng.choice(keep, min(N_ONHW, len(keep)), replace=False)
Xo, yo = Xo[pick].astype(np.float32), np.array([cid[yo[i]] for i in pick])
Xot, yot = M.load(FOLD, "test", M.COLS)
keep = [i for i, c in enumerate(yot) if c in cid]
pick = rng.choice(keep, min(1000, len(keep)), replace=False)
Xot, yot = Xot[pick].astype(np.float32), np.array([cid[yot[i]] for i in pick])


def norm(X):
    return torch.from_numpy(((X - mean) / std).astype(np.float32))


def predict(X):
    net.eval()
    with torch.no_grad():
        return net(norm(X)).argmax(1).numpy()


def acc(X, y):
    return float((predict(X) == y).mean())


print(f"before: your held-out {acc(Xva, yva):.2f} | OnHW test {acc(Xot, yot):.2f}")

opt = torch.optim.Adam(net.parameters(), LR)
loss_fn = nn.CrossEntropyLoss()
for ep in range(EPOCHS):
    Xa = np.concatenate([M.augment(np.repeat(Xtr, REPEAT, 0), rng), Xo])    
    ya = np.concatenate([np.repeat(ytr, REPEAT), yo])
    Z = norm(Xa)
    Z = Z + 0.05 * torch.randn_like(Z)                                  # light noise
    Y = torch.from_numpy(ya)
    net.train()
    for idx in torch.randperm(len(Y)).split(BATCH):
        opt.zero_grad()
        loss_fn(net(Z[idx]), Y[idx]).backward()
        opt.step()
    if (ep + 1) % 5 == 0:
        print(f"epoch {ep + 1:02d}: your held-out {acc(Xva, yva):.2f} | OnHW test {acc(Xot, yot):.2f}")

# ---- per-letter result on your held-out recordings
pred = predict(Xva)
print("\nPer-letter, your held-out recordings:")
for c in np.unique(yva):
    m = yva == c
    wrong = [classes[p] for p in pred[m] if p != c]
    print(f"  {classes[c]}: {int((pred[m] == c).sum())}/{int(m.sum())} correct"
          + (f"   mistakes -> {wrong}" if wrong else ""))

out = dict(ck)
out["model"] = net.state_dict()
torch.save(out, OUT)
print("\nsaved", OUT, "- set CKPT to this file in live_predict.py")
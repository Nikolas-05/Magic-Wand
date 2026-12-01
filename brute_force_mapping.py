import itertools
import numpy as np
import torch
from landon_model import CNN

ck = torch.load("onhw_upper_acc2_gyro.pt", map_location="cpu", weights_only=False)
classes = list(ck["classes"]); cid = {c: i for i, c in enumerate(classes)}
mean, std = np.asarray(ck["mean"]), np.asarray(ck["std"])
model = CNN(6, len(classes), width=ck["width"])
model.load_state_dict(ck["model"]); model.eval()

d = np.load("mypen_data.npz", allow_pickle=True)
keep = np.array([str(l) in cid for l in d["y"]])
X = d["X"][keep]                                    # live axis order, dataset units
y = np.array([cid[str(l)] for l in d["y"][keep]])

options = [(p, np.array(s, np.float32))
           for p in itertools.permutations(range(3))
           for s in itertools.product([1, -1], repeat=3)]

def score(x):
    z = torch.from_numpy(((x - mean) / std).astype(np.float32))
    with torch.no_grad():
        return float((model(z).argmax(1).numpy() == y).mean())

acc_l, gyr_l = X[:, :, :3], X[:, :, 3:]
rows = []
for pa, sa in options:
    a = acc_l[:, :, list(pa)] * sa
    for pg, sg in options:
        g = gyr_l[:, :, list(pg)] * sg
        rows.append((score(np.concatenate([a, g], 2)), pa, sa.astype(int).tolist(), pg, sg.astype(int).tolist()))
rows.sort(key=lambda r: -r[0])

cur = [r for r in rows if r[1] == (2, 0, 1) and r[2] == [-1, 1, -1] and r[3] == (2, 0, 1) and r[4] == [-1, 1, -1]][0]
print(f"current mapping: {100 * cur[0]:.1f}%   (rank {rows.index(cur) + 1} of {len(rows)})\n")
print("top 10 (acc score | acc perm, signs | gyro perm, signs):")
for r in rows[:10]:
    print(f"  {100 * r[0]:5.1f}%   acc {r[1]} {r[2]}   gyro {r[3]} {r[4]}")
    


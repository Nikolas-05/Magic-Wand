"""
  SPACE         start / stop recording (prediction prints on stop)
  Shift+A-Z     set the TRUE label for next recordings
  BACKSPACE     delete last recording
  k             save recordings made since the last save to mypen_data.npz
  b             recalibrate gyro bias (hold the pen still)
  q             quit
"""
import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
import builtins
import time
import tkinter as tk

import numpy as np
import serial
import torch
from serial.tools import list_ports

from landon_model import CNN, resample

CKPT = "onhw_upper_acc2_gyro_ft.pt" #what model to pull from
SAVE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mypen_data.npz") #adds to existing data

# ---- serial / recording ----
ARDUINO_VID = 0x2341
BAUD = 115200
CALIB_SECONDS = 0.5              # still time to measure gyro bias
STILL_LIMIT = 3.0                # deg/s: max gyro std in the calibration window
MIN_RECORD_S = 0.2               # shorter recordings are discarded

# ---- live-sensor -> dataset-sensor mapping ----
ACC_SCALE = 4096.0               # live accel (g)    -> dataset counts
GYRO_SCALE = 20.0                # live gyro (deg/s) -> dataset counts
PERM = [2, 0, 1, 3, 5, 4]
SIGN = np.array([1, -1, -1, 1, 1, 1], dtype=np.float32)
# TRAIN_ROLL_DEG = 108.0           # median angle of mean gravity in the X-Z plane in the training data

# ---- idle trimming (no force sensor, so cut by motion) ----
TRIM_THRESH = 10.0               # deg/s, smoothed gyro magnitude that counts as "writing"
TRIM_PAD = 5                     # samples kept on each side

# ---- model ----
ck = torch.load(CKPT, map_location="cpu", weights_only=False)
CLASSES = ck["classes"]
MEAN = np.asarray(ck["mean"])
STD = np.asarray(ck["std"])
STEPS = ck["steps"]
model = CNN(len(ck["cols"]), len(CLASSES), width=ck["width"])
model.load_state_dict(ck["model"])
model.eval()
print(f"Loaded {CKPT}: {len(CLASSES)} classes")


# ------------------------------------------------------------------ preprocessing
def trim_window(gyr):
    """(start, stop) of the active part of the recording."""
    mag = np.convolve(np.linalg.norm(gyr, axis=1), np.ones(5) / 5, mode="same")
    idx = np.where(mag > TRIM_THRESH)[0]
    if len(idx) < 10:
        return 0, len(gyr)
    return max(idx[0] - TRIM_PAD, 0), min(idx[-1] + TRIM_PAD + 1, len(gyr))


def prep(acc, gyr):
    """Trim, scale to dataset units, resample -> (STEPS, 6) in LIVE axis order."""
    a, b = trim_window(gyr)
    x = np.concatenate([acc[a:b] * ACC_SCALE, gyr[a:b] * GYRO_SCALE], axis=1)
    return resample(x, STEPS)

def to_model_space(x_live):
    x = x_live[:, PERM] * SIGN
    return x

def classify(acc, gyr):
    """acc (N,3) g, gyr (N,3) deg/s (bias removed) -> top-3 [(class, prob)]."""
    x = to_model_space(prep(acc, gyr))
    z = ((x - MEAN) / STD).astype(np.float32)
    with torch.no_grad():
        p = torch.softmax(model(torch.from_numpy(z)[None]), 1)[0].numpy()
    order = np.argsort(p)[::-1][:3]
    return [(CLASSES[i], float(p[i])) for i in order]


# ------------------------------------------------------------------ serial
PORT = None        # set to e.g. "COM5" to skip auto-detection

def find_usb_port():
    if PORT:
        return PORT
    ports = list(list_ports.comports())
    for p in ports:
        desc = p.description or ""
        if p.vid == ARDUINO_VID or any(k in desc for k in ("Arduino", "Nano 33", "NANO 33")):
            return p.device
    print("No Arduino found. Ports seen:")
    for p in ports:
        print(f"  {p.device}: {p.description} (vid={p.vid}, pid={p.pid})")
    return None


def open_port(port, tries=5):
    """Close a port left open by a previous run (Spyder), then open with retries."""
    old = getattr(builtins, "_magic_wand_serial", None)
    if old is not None:
        try:
            old.close()
        except Exception:
            pass
    for i in range(tries):
        try:
            ser = serial.Serial(port, BAUD, timeout=0)
            builtins._magic_wand_serial = ser
            return ser
        except serial.SerialException:
            if i == tries - 1:
                raise
            time.sleep(1)


def parse_line(line):
    """'ms,ax,ay,az,gx,gy,gz' -> (ms, acc[3], gyr[3]) or None."""
    if not line or line.startswith("#"):
        return None
    try:
        v = [float(x) for x in line.split(",")[:7]]
    except ValueError:
        return None
    return (v[0], v[1:4], v[4:7]) if len(v) == 7 else None


# ------------------------------------------------------------------ recorder
class Recorder:
    def __init__(self):
        self.label = "L"
        self.recordings = []             # dicts: label, t, acc, gyr (gyro already bias-removed)
        self.rec = None                  # recording in progress
        self.hits = self.total = self.saved = 0
        self.n_samples = 0
        self.calibrate()

    def calibrate(self):
        self.calibrated = False
        self.bias = np.zeros(3)
        self._buf, self._t = [], 0.0
        print("Calibrating: keep the pen still...")

    def add_sample(self, dt, acc, gyr):
        self.n_samples += 1
        if not self.calibrated:
            self._buf.append(gyr)
            self._t += dt
            if self._t >= CALIB_SECONDS:
                g = np.array(self._buf)
                if g.std(0).max() <= STILL_LIMIT:
                    self.bias, self.calibrated = g.mean(0), True
                    print(f"Ready. Gyro bias {np.round(self.bias, 2)} deg/s. Space = start recording.")
                else:
                    self._buf, self._t = [], 0.0       # moving: restart the window
            return
        if self.rec is not None:
            r = self.rec
            r["t"].append(r["t"][-1] + dt if r["t"] else 0.0)
            r["acc"].append(list(acc))
            r["gyr"].append(list(np.asarray(gyr) - self.bias))

    def toggle(self):
        if self.rec is None:
            if not self.calibrated:
                print("Wait for calibration first.")
                return
            self.rec = {"label": self.label, "t": [], "acc": [], "gyr": []}
            print(f"RECORDING '{self.label}'... Space to stop.")
            return
        rec, self.rec = self.rec, None
        dur = rec["t"][-1] if rec["t"] else 0.0
        if dur < MIN_RECORD_S:
            print(f"Too short ({dur:.2f} s), not kept.")
            return
        self.recordings.append(rec)
        top = classify(np.array(rec["acc"]), np.array(rec["gyr"]))
        truth = rec["label"]         
        self.total += 1
        self.hits += top[0][0] == truth
        guess = ", ".join(f"{c} {100 * p:.0f}%" for c, p in top)
        print(f"true '{rec['label']}' -> {guess}   [{self.hits}/{self.total} correct]   "
              f"({len(rec['t'])} samples, {dur:.2f} s)")
        self.msg = f"true '{rec['label']}' -> {guess}"
        
    def delete_last(self):
        if self.recordings:
            gone = self.recordings.pop()
            print(f"Deleted '{gone['label']}' ({len(self.recordings)} left).")

    def save(self):
        """Append recordings since the last save to mypen_data.npz (live axis order)."""
        self.saved = min(self.saved, len(self.recordings))   # delete may have removed some
        X, y = [], []
        for r in self.recordings[self.saved:]:
            lab = r["label"]
            if lab not in CLASSES:
                continue
            X.append(prep(np.array(r["acc"]), np.array(r["gyr"])))
            y.append(lab)
        self.saved = len(self.recordings)
        if not X:
            print("Nothing new to save.")
            return
        X, y = np.stack(X), np.array(y)
        if os.path.exists(SAVE_PATH):
            old = np.load(SAVE_PATH, allow_pickle=True)
            X, y = np.concatenate([old["X"], X]), np.concatenate([old["y"], y])
        np.savez(SAVE_PATH, X=X, y=y)
        print(f"Saved. File now has {len(y)} recordings.", dict(zip(*np.unique(y, return_counts=True))))

# ------------------------------------------------------------------ window + main loop
class App:
    def __init__(self, ser, port):
        ser.reset_input_buffer()
        self.ser, self.rec = ser, Recorder()
        self.last_ms, self.buf, self.t0 = None, b"", time.time()
        self.root = tk.Tk()
        self.root.title("live_predict")
        self.root.geometry("560x170")
        self.status = tk.Label(self.root, font=("Consolas", 12), justify="left", anchor="w")
        self.status.pack(fill="both", expand=True, padx=10, pady=10)
        self.root.bind("<Key>", self.on_key)            # all keys, incl. space/backspace
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.focus_force()
        ser.reset_input_buffer()
        print(f"Connected on {port}.")
        self.poll()

    def on_key(self, e):
        r, c = self.rec, e.char
        if e.keysym == "space":
            r.toggle()
        elif e.keysym == "BackSpace":
            r.delete_last()
        elif len(c) == 1 and "A" <= c <= "Z":
            r.label = c
            print(f"Label set to '{c}'.")
        elif c == "k":
            r.save()
        elif c == "b":
            r.rec = None
            r.calibrate()
        elif c == "q":
            self.close()

    def poll(self):
        """Called every few ms by tkinter: read whatever the Nano sent, feed the recorder."""
        data = self.ser.read(self.ser.in_waiting or 0)
        if data:
            self.buf += data
            *lines, self.buf = self.buf.split(b"\n")
            for raw in lines:
                s = parse_line(raw.decode(errors="ignore").strip())
                if s is None:
                    continue
                ms, acc, gyr = s
                dt = 0.01 if self.last_ms is None else (ms - self.last_ms) / 1000.0
                self.last_ms = ms
                if 0 < dt < 0.2:                        # skip gaps / board reset
                    self.rec.add_sample(dt, acc, gyr)
        r = self.rec
        if r.n_samples == 0 and time.time() - self.t0 > 3:
            state = "No data from the Nano. Is another program using the port?"
        elif not r.calibrated:
            state = "Calibrating: keep the pen still..."
        elif r.rec is not None:
            state = f"RECORDING '{r.label}'... SPACE to stop"
        else:
            state = "SPACE = start recording"
        self.status.config(text=f"{state}\nLabel '{r.label}'   {len(r.recordings)} recorded   "
                                f"[{r.hits}/{r.total} correct]\n{getattr(r, 'msg', '')}")
        self.root.after(5, self.poll)

    def close(self):
        self.root.destroy()


def main():
    port = find_usb_port()
    if port is None:
        return
    ser = open_port(port)
    try:
        App(ser, port).root.mainloop()
    finally:
        ser.close()
        builtins._magic_wand_serial = None
        print("Stopped. COM port released.")


if __name__ == "__main__":
    main()

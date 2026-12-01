"""
text_writer.py - write words with the pen. Each letter you write is predicted by the CNN and the
highest-probability letter is added to a running string.

Click the window first so it gets your key presses.
  SPACE      start / stop writing a letter (the top prediction is added to the string)
  *          add a space to the string
  BACKSPACE  delete the last character
  b          recalibrate the gyro (hold the pen still)
  q          quit and save the string to written_text.txt (also saved if you close the window)

Uses landon_prediction.py (checkpoint, PERM / SIGN, preprocessing, serial helpers).
"""
import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"      # must come before numpy / torch
import builtins
import tkinter as tk

import numpy as np
import serial

import landon_prediction as LP

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "written_text.txt")


class App:
    def __init__(self, ser):
        ser.reset_input_buffer()
        self.ser, self.rec = ser, LP.Recorder()
        self.buf, self.last_ms = b"", None
        self.text, self.note = "", ""
        self.root = tk.Tk()
        self.root.title("text_writer")
        self.root.geometry("760x240")
        self.shown = tk.Label(self.root, font=("Consolas", 28), anchor="nw", justify="left", wraplength=720)
        self.shown.pack(fill="both", expand=True, padx=10, pady=10)
        self.status = tk.Label(self.root, font=("Consolas", 11), anchor="w")
        self.status.pack(fill="x", padx=10, pady=(0, 10))
        self.root.bind("<Key>", self.on_key)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.focus_force()
        self.poll()

    def on_key(self, e):
        if e.keysym == "space":
            self.toggle()
        elif e.char == "*":
            self.text += " "
        elif e.keysym == "BackSpace":
            self.text = self.text[:-1]
        elif e.char == "b":
            self.rec.rec = None
            self.rec.calibrate()
        elif e.char == "q":
            self.quit()

    def toggle(self):
        r = self.rec
        if r.rec is None:                            # start writing
            self.note = ""
            r.toggle()
            return
        rec, r.rec = r.rec, None                     # stop: predict and add the top letter
        if not rec["t"] or rec["t"][-1] < LP.MIN_RECORD_S:
            self.note = "Too short, try again"
            return
        top = LP.classify(np.array(rec["acc"]), np.array(rec["gyr"]))
        self.text += top[0][0]
        self.note = f"added '{top[0][0]}' ({100 * top[0][1]:.0f}%)"

    def poll(self):
        try:
            data = self.ser.read(self.ser.in_waiting or 0)
        except serial.SerialException as e:
            self.status.config(text=f"Serial error: {e}   (q to save and quit)")
            return
        if data:
            self.buf += data
            *lines, self.buf = self.buf.split(b"\n")
            for raw in lines:
                s = LP.parse_line(raw.decode(errors="ignore").strip())
                if s is None:
                    continue
                ms, acc, gyr = s
                dt = 0.01 if self.last_ms is None else (ms - self.last_ms) / 1000.0
                self.last_ms = ms
                if 0 < dt < 0.2:                     # skip gaps / board reset
                    self.rec.add_sample(dt, acc, gyr)
        r = self.rec
        if not r.calibrated:
            state = "Calibrating: hold the pen still..."
        elif r.rec is not None:
            state = "WRITING... SPACE when done"
        else:
            state = self.note or "SPACE, write a letter, SPACE"
        self.shown.config(text=self.text + "|")
        self.status.config(text=f"{state}     (* = space, BACKSPACE = delete, q = save and quit)")
        self.root.after(5, self.poll)

    def quit(self):
        if self.text:
            with open(OUT, "a") as f:
                f.write(self.text + "\n")
            print(f"Saved '{self.text}' to {OUT}")
        self.root.quit()
        self.root.destroy()


def main():
    port = LP.find_usb_port()
    if port is None:
        return
    ser = LP.open_port(port)
    try:
        App(ser).root.mainloop()
    finally:
        ser.close()
        builtins._magic_wand_serial = None
        print("Stopped. COM port released.")


if __name__ == "__main__":
    main()
"""
Ghostbusters.py - a writing game: write the letter on each ghost with the pen to bust it.

Flow:  intro (Easy / Hard)  ->  how to play  ->  game  ->  game over

Input: SPACE, write the letter with the pen, SPACE.
  Easy: a ghost is busted if its letter is among the CNN's top 3 guesses.
  Hard: the CNN's top letter must match a ghost, otherwise it's a miss.

Keys: SPACE start/stop writing   B or F5 recalibrate (hold the pen still)
      F11 fullscreen on/off      ESC leave fullscreen / back to the menu

Needs prediction.py (+ model.py and its checkpoint) in this folder or one up,
and Enemy_ghost.PNG next to this file (a plain white ghost is drawn if it's missing).
"""
import os
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"      # must come before numpy / torch
import sys
import math
import time
import random

import numpy as np
import torch
import pygame as pg

HERE = os.path.dirname(os.path.abspath(__file__))
PRED_DIR = next((d for d in (HERE, os.path.dirname(HERE))
                 if os.path.exists(os.path.join(d, "prediction.py"))), None)
if PRED_DIR is None:
    raise SystemExit("prediction.py not found in this folder or the one above.")
sys.path.insert(0, PRED_DIR)
os.chdir(PRED_DIR)                               # landon_prediction loads its checkpoint by relative path
import prediction as LP

CLASSES = list(LP.CLASSES)
IDX = {c: i for i, c in enumerate(CLASSES)}
LETTERS = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c in IDX]

# ---------------------------------------------------------------- settings
W, H = 1600, 800            # largest size; shrunk in fit_window() to fit your screen
S = 1.0                     # pixel scale (window width / 1600), set in fit_window()
GHOST_H = 170               # px at full size (scaled with S)
BEAM_TIME = 0.35            # seconds the proton beam stays on screen
GHOST_IMG = os.path.join(HERE, "Enemy_ghost.PNG")
CAT_FRAMES = [                       # first = sitting (while you write), the rest = walk cycle
    os.path.join(HERE, "cat", "cat_sit.png"),
    os.path.join(HERE, "cat", "cat_walk1.png"),
    os.path.join(HERE, "cat", "cat_walk2.png"),
    os.path.join(HERE, "cat", "cat_walk3.png"),
    os.path.join(HERE, "cat", "cat_walk4.png"),
]
WALK_FPS = 8                # walk-cycle frames per second
PLAYER_H = 130              # px at full size for the tallest frame (scaled with S)
DIFFICULTY = {
    #        seconds to cross   first spawn gap   fastest gap   lives   ghosts at once
    "Easy": dict(cross_time=28.0, spawn_gap=7.0, min_gap=4.0, lives=5, max_ghosts=4),
    "Hard": dict(cross_time=16.0, spawn_gap=4.5, min_gap=2.2, lives=3, max_ghosts=7),
}
RECAL_KEYS = (pg.K_b, pg.K_F5)
BG_IMG = os.path.join(HERE, "background.jpeg")
BG_SURF = None          # filled in by load_background()
STREET_Y = 0.53         # where the cat's feet go, as a fraction of background.jpeg's height
                        # (0 = top of the picture, 1 = bottom). 0.53 is the middle of the sidewalk.
                        # Raise it to move the cat down, lower it to move the cat up.
FEET_Y = None           # STREET_Y converted to window pixels, set in load_background()


# ================================================================= pen
def probabilities(acc, gyr):
    """acc (N,3) g, gyr (N,3) deg/s (bias removed) -> softmax over all classes."""
    x = LP.to_model_space(LP.prep(acc, gyr))
    z = ((x - LP.MEAN) / LP.STD).astype(np.float32)
    with torch.no_grad():
        return torch.softmax(LP.model(torch.from_numpy(z)[None]), 1)[0].numpy()


class Pen:
    """Reads the Nano and records letters. Call poll() every frame (no threads needed)."""

    def __init__(self):
        port = LP.find_usb_port()
        if port is None:
            raise SystemExit("No Arduino found (ports listed above).")
        self.ser = LP.open_port(port)
        self.ser.reset_input_buffer()
        self.rec = LP.Recorder()                 # calibration + sample recording from landon_prediction
        self.buf, self.last_ms, self.note = b"", None, ""

    def poll(self):
        data = self.ser.read(self.ser.in_waiting or 0)
        if not data:
            return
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

    @property
    def writing(self):
        return self.rec.rec is not None

    @property
    def status(self):
        if not self.rec.calibrated:
            return "Calibrating: hold the pen still..."
        if self.writing:
            return "WRITING... SPACE when done"
        return self.note or "SPACE, write a letter, SPACE"

    def recalibrate(self):
        self.rec.rec = None
        self.rec.calibrate()

    def toggle(self):
        """SPACE. Starts a recording, or stops it and returns the class probabilities
        (None when starting, or if the recording was too short)."""
        r = self.rec
        if r.rec is None:
            self.note = ""
            r.toggle()                           # starts (or says wait for calibration)
            return None
        rec, r.rec = r.rec, None
        if not rec["t"] or rec["t"][-1] < LP.MIN_RECORD_S:
            self.note = "Too short, try again"
            return None
        self.note = ""
        return probabilities(np.array(rec["acc"]), np.array(rec["gyr"]))

    def close(self):
        self.ser.close()


def resolve(probs, ghosts, hard):
    """-> (letter the CNN settled on, ghost it busts or None)."""
    if not hard and not ghosts:
        return None, None
    top = [CLASSES[i] for i in probs.argsort()[::-1][:1 if hard else 3]]   # Hard: top 1, Easy: top 3
    for letter in top:                           # best-ranked guess that matches a ghost on screen
        ghost = next((g for g in ghosts if g.letter == letter), None)
        if ghost:
            return letter, ghost
    return top[0], None


# ================================================================= drawing helpers
def font(size):
    return pg.font.Font(None, int(size * W / 800))


def draw_center(screen, surf, x, y):
    screen.blit(surf, surf.get_rect(center=(int(x), int(y))))


def load_ghost_image():
    if os.path.exists(GHOST_IMG):
        img = pg.image.load(GHOST_IMG).convert_alpha()
        k = GHOST_H / img.get_height()
        return pg.transform.smoothscale(img, (int(img.get_width() * k), GHOST_H))
    surf = pg.Surface((GHOST_H, GHOST_H), pg.SRCALPHA)       # fallback ghost
    pg.draw.ellipse(surf, (235, 235, 255, 220), (10, 0, GHOST_H - 20, GHOST_H - 10))
    return surf

def load_background():

    global BG_SURF, FEET_Y
    img = pg.image.load(BG_IMG).convert()
    k = max(W / img.get_width(), H / img.get_height())
    img = pg.transform.smoothscale(img, (round(img.get_width() * k), round(img.get_height() * k)))
    x, y = (img.get_width() - W) // 2, (img.get_height() - H) // 2
    BG_SURF = img.subsurface((x, y, W, H)).copy()
    FEET_Y = int(STREET_Y * img.get_height() - y)   # street row in the scaled picture, minus the crop


def clear_white_background(img):
    """Make the near-white area connected to the image border transparent
    (white inside the sprite, like the eyes, is kept)."""
    w, h = img.get_size()
    seen = set()
    stack = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    while stack:
        x, y = stack.pop()
        if (x, y) in seen or not (0 <= x < w and 0 <= y < h):
            continue
        seen.add((x, y))
        r, g, b, a = img.get_at((x, y))
        if a > 0 and min(r, g, b) < 225:
            continue
        img.set_at((x, y), (0, 0, 0, 0))
        stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    return img


def load_cat_frames():
    """-> {"sit": surface, "walk": [surfaces]}, or None if a frame is missing (a circle is drawn instead).
    All frames get the same scale so the cat doesn't change size between frames."""
    paths = CAT_FRAMES
    if not all(os.path.exists(p) for p in paths):
        return None
    frames = []
    for p in paths:
        img = clear_white_background(pg.image.load(p).convert_alpha())
        frames.append(img.subsurface(img.get_bounding_rect()).copy())    # trim the empty margin
    k = PLAYER_H * S / max(f.get_height() for f in frames)
    frames = [pg.transform.scale(f, (round(f.get_width() * k), round(f.get_height() * k)))  # crisp pixel art
              for f in frames]
    return {"sit": frames[0], "walk": frames[1:]}


def cat_frame(cat, t, writing):
    """Sits still while the pen is recording, otherwise walks in place."""
    return cat["sit"] if writing else cat["walk"][int(t * WALK_FPS) % len(cat["walk"])]


def handle_window_keys(event):
    """Quit and fullscreen. Returns True if the event was used up."""
    if event.type == pg.QUIT:
        raise SystemExit
    if event.type == pg.KEYDOWN:
        full = pg.display.is_fullscreen()
        if event.key == pg.K_F11 or (event.key == pg.K_ESCAPE and full):
            pg.display.toggle_fullscreen()
            return True
    return False


class Ghost:
    def __init__(self, letter, x, y, speed, img):
        self.letter, self.x, self.y0, self.speed, self.img = letter, x, y, speed, img
        self.y, self.phase = y, random.uniform(0, math.tau)

    def update(self, dt, t):
        self.x -= self.speed * dt
        self.y = self.y0 + math.sin(t * 2 + self.phase) * 18

    def draw(self, screen, letter_font):
        screen.blit(self.img, self.img.get_rect(center=(int(self.x), int(self.y))))
        r = int(30 * S)
        disk = pg.Surface((2 * r, 2 * r), pg.SRCALPHA)       # letter badge in the centre of the ghost
        pg.draw.circle(disk, (255, 255, 255, 200), (r, r), r - 2)
        pg.draw.circle(disk, (40, 40, 40, 255), (r, r), r - 2, 3)
        screen.blit(disk, disk.get_rect(center=(int(self.x), int(self.y))))
        draw_center(screen, letter_font.render(self.letter, True, (20, 20, 20)), self.x, self.y)


# ================================================================= screens
def start_screen(screen, clock, pen, ghost_img):
    title = font(72).render("GHOSTBUSTERS", True, (120, 255, 140))
    sub = font(26).render("Write the letters with your pen to bust the ghosts", True, "white")
    prompt = font(64).render("Select Difficulty", True, "white")
    big = font(64)
    easy = big.render("Easy", True, "white").get_rect(center=(W // 3, int(H * 0.75)))
    hard = big.render("Hard", True, "white").get_rect(center=(W * 2 // 3, int(H * 0.75)))
    t0 = time.time()
    while True:
        pen.poll()                               # keeps calibrating while you pick
        mouse = pg.mouse.get_pos()
        for event in pg.event.get():
            if handle_window_keys(event):
                continue
            if event.type == pg.MOUSEBUTTONDOWN:
                if easy.collidepoint(mouse):
                    return "Easy"
                if hard.collidepoint(mouse):
                    return "Hard"
            if event.type == pg.KEYDOWN:
                if event.key in (pg.K_1, pg.K_e):
                    return "Easy"
                if event.key in (pg.K_2, pg.K_h):
                    return "Hard"
                if event.key in RECAL_KEYS:
                    pen.recalibrate()
        screen.fill((0, 0, 0))
        bob = math.sin((time.time() - t0) * 2) * 12
        screen.blit(ghost_img, ghost_img.get_rect(center=(int(W * 0.15), int(H * 0.35 + bob))))
        screen.blit(pg.transform.flip(ghost_img, True, False),
                    ghost_img.get_rect(center=(int(W * 0.85), int(H * 0.35 - bob))))
        draw_center(screen, title, W / 2, H * 0.25)
        draw_center(screen, sub, W / 2, H * 0.37)
        draw_center(screen, prompt, W / 2, H * 0.55)
        for text, rect in (("Easy", easy), ("Hard", hard)):
            draw_center(screen, big.render(text, True, "red" if rect.collidepoint(mouse) else "white"), *rect.center)
        draw_center(screen, font(16).render(f"Pen: {pen.status}", True, (180, 180, 220)), W / 2, H * 0.93)
        pg.display.update()
        clock.tick(60)


def tutorial_screen(screen, clock, pen, difficulty, ghost_img):
    f_title, f_text, f_small, f_letter = font(48), font(22), font(16), font(26)
    cfg = DIFFICULTY[difficulty]
    if difficulty == "Easy":
        rule = "Easy: a ghost is busted if its letter is in the pen's top 3 guesses."
    else:
        rule = "Hard: the letter you write must be read correctly. Wrong letter = a miss."
    lines = [
        "Ghosts float in from the right carrying a letter.",
        "Hold the pen still for a moment so it can calibrate.",
        "Press SPACE, write the ghost's letter with the pen, press SPACE again.",
        rule,
        "Bust ghosts in a row for a streak bonus.",
        "If a ghost reaches the left side you lose a life.",
        f"{difficulty}: {cfg['lives']} lives.   B or F5 = recalibrate the pen.",
    ]
    example = Ghost("A", W * 0.12, H * 0.8, 0, ghost_img)
    t0 = time.time()
    while True:
        pen.poll()
        for event in pg.event.get():
            if handle_window_keys(event):
                continue
            if event.type == pg.KEYDOWN:
                if event.key == pg.K_SPACE:
                    return True
                if event.key == pg.K_ESCAPE:
                    return False
                if event.key in RECAL_KEYS:
                    pen.recalibrate()
        screen.fill((10, 8, 25))
        draw_center(screen, f_title.render("How to play", True, (120, 255, 140)), W / 2, H * 0.1)
        for i, line in enumerate(lines):
            draw_center(screen, f_text.render(line, True, "white"), W / 2, H * (0.22 + 0.075 * i))
        example.y = H * 0.8 + math.sin((time.time() - t0) * 2) * 10
        example.draw(screen, f_letter)
        draw_center(screen, f_small.render(f"Pen: {pen.status}", True, (180, 180, 220)), W / 2, H * 0.75)
        if int((time.time() - t0) * 2) % 2 == 0:
            draw_center(screen, f_text.render("Press SPACE to start", True, (255, 220, 90)), W / 2, H * 0.94)
        pg.display.update()
        clock.tick(60)


def play(screen, clock, pen, difficulty, ghost_img, cat):
    cfg, hard = DIFFICULTY[difficulty], difficulty == "Hard"
    f_hud, f_letter, f_msg = font(24), font(26), font(18)
    speed = (W + GHOST_H) / cfg["cross_time"]
    player = (90 * S, FEET_Y)                    # x = the cat's spot, y = its feet on the street
    gun = (player[0] + 25 * S, FEET_Y - PLAYER_H * S * 0.55)   # beams start from the cat, not its feet
    ghosts, beams, pops = [], [], []
    score, lives, streak = 0, cfg["lives"], 0
    spawn_gap, next_spawn, t, msg = cfg["spawn_gap"], 1.0, 0.0, ""
    pen.rec.rec = None                           # drop any half-finished recording

    while True:
        dt = clock.tick(60) / 1000
        t += dt
        pen.poll()
        for event in pg.event.get():
            if handle_window_keys(event):
                continue
            if event.type != pg.KEYDOWN:
                continue
            if event.key == pg.K_ESCAPE:
                return score
            if event.key in RECAL_KEYS:
                pen.recalibrate()
            if event.key == pg.K_SPACE:
                probs = pen.toggle()
                if probs is None:
                    continue
                letter, target = resolve(probs, ghosts, hard)
                if letter is None:
                    msg = "No ghosts on screen"
                    continue
                if target:
                    ghosts.remove(target)
                    beams.append([target.x, target.y, BEAM_TIME])
                    pops.append([target.x, target.y, 0.0])
                    streak += 1
                    score += 100 * (1 + min(streak, 5) // 2)
                else:
                    streak = 0
                order = probs.argsort()[::-1][:1 if hard else 3]
                guess = ", ".join(f"{CLASSES[i]} {100 * probs[i]:.0f}%" for i in order)
                msg = f"{guess}  ->  " + (f"busted {letter}!" if target else "miss, no ghost with that letter")

        # spawning: never two ghosts with the same letter on screen, gets faster with score
        next_spawn -= dt
        if next_spawn <= 0 and len(ghosts) < cfg["max_ghosts"]:
            free = [c for c in LETTERS if c not in {g.letter for g in ghosts}]
            y = random.uniform(GHOST_H, H - GHOST_H)
            boost = 1 + min(score / 3000, 0.6)
            ghosts.append(Ghost(random.choice(free), W + GHOST_H, y, speed * boost, ghost_img))
            spawn_gap = max(cfg["min_gap"], spawn_gap * 0.95)
            next_spawn = spawn_gap

        for g in ghosts[:]:
            g.update(dt, t)
            if g.x < player[0]:
                ghosts.remove(g)
                lives -= 1
                streak = 0
                pops.append([g.x, g.y, 0.0])
                if lives <= 0:
                    return score

        # ---- draw
        screen.blit(BG_SURF, (0, 0))
        pg.draw.line(screen, (120, 40, 40), (player[0], 0), (player[0], H), 3)
        if cat:                                                    # the buster, feet on a fixed line
            frame = cat_frame(cat, t, pen.writing)
            screen.blit(frame, frame.get_rect(midbottom=(int(player[0]), int(player[1]))))
        else:
            pg.draw.circle(screen, (90, 200, 255), gun, 30 * S)
            pg.draw.circle(screen, (255, 255, 255), gun, 30 * S, 3)
        for g in ghosts:
            g.draw(screen, f_letter)
        for b in beams[:]:
            b[2] -= dt
            if b[2] <= 0:
                beams.remove(b)
                continue
            for w, col in ((14, (255, 120, 40)), (6, (255, 240, 120))):
                pts = [gun]
                for k in range(1, 9):                              # wiggly proton stream
                    f = k / 8
                    pts.append((gun[0] + (b[0] - gun[0]) * f,
                                gun[1] + (b[1] - gun[1]) * f + random.uniform(-14, 14) * (k < 8)))
                pg.draw.lines(screen, col, False, pts, w)
        for p in pops[:]:
            p[2] += dt
            if p[2] > 0.4:
                pops.remove(p)
                continue
            pg.draw.circle(screen, (255, 230, 150), (int(p[0]), int(p[1])), int((20 + 140 * p[2]) * S), 4)

        screen.blit(f_hud.render(f"Score {score}     Lives {lives}     Streak {streak}     {difficulty}",
                                 True, "white"), (150 * S, 15 * S))
        status = f_msg.render(f"Pen: {pen.status}", True, (255, 110, 110) if pen.writing else (190, 190, 230))
        screen.blit(status, status.get_rect(topright=(W - 20 * S, 20 * S)))
        if msg:
            screen.blit(f_msg.render(msg, True, (255, 220, 90)), (150 * S, H - 40 * S))
        pg.display.update()


def end_screen(screen, clock, pen, score):
    big, small = font(64), font(26)
    while True:
        pen.poll()
        for event in pg.event.get():
            if handle_window_keys(event):
                continue
            if event.type in (pg.KEYDOWN, pg.MOUSEBUTTONDOWN):
                return
        screen.fill((10, 8, 25))
        draw_center(screen, big.render("GAME OVER", True, (255, 90, 90)), W / 2, H * 0.4)
        draw_center(screen, small.render(f"Score: {score}", True, "white"), W / 2, H * 0.55)
        draw_center(screen, small.render("Press any key for the menu", True, (180, 180, 220)), W / 2, H * 0.7)
        pg.display.update()
        clock.tick(30)


# ================================================================= main
def fit_window():
    """Shrink the window (keeping 2:1) so it and its title bar fit on this screen with room
    for the taskbar. Drag the window edge or maximise it to make it bigger; F11 = fullscreen."""
    global W, H, S, GHOST_H
    try:
        desk_w, desk_h = pg.display.get_desktop_sizes()[0]
    except Exception:
        desk_w, desk_h = 1280, 720
    w = int(min(1600, desk_w * 0.85, desk_h * 0.75 * 2)) // 2 * 2
    S = w / 1600
    W, H = w, w // 2
    GHOST_H = int(170 * S)


def main():
    pen = Pen()
    pg.init()
    pg.display.set_caption("Ghostbusters - Magic Wand")
    fit_window()
    os.environ["SDL_VIDEO_CENTERED"] = "1"       # open in the middle so the title bar is on screen
    screen = pg.display.set_mode((W, H), pg.SCALED | pg.RESIZABLE)
    clock = pg.time.Clock()
    load_background()
    ghost_img = load_ghost_image()
    cat = load_cat_frames()
    try:
        while True:
            difficulty = start_screen(screen, clock, pen, ghost_img)
            if not tutorial_screen(screen, clock, pen, difficulty, ghost_img):
                continue
            score = play(screen, clock, pen, difficulty, ghost_img, cat)
            end_screen(screen, clock, pen, score)
    finally:
        pen.close()
        pg.quit()


if __name__ == "__main__":
    main()

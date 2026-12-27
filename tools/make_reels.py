#!/usr/bin/env python3
"""Generate two 30-second vertical Instagram Reels (1080x1920, 30fps) for
Solo Levelling Dungeon, built entirely from the game's own sprites, splash
art, music and sound effects.

  reel-1-hype.mp4    "ONE LIFE. ONE DUNGEON." combat / loot / bosses / heroes
  reel-2-heroes.mp4  "WHICH HERO ARE YOU?" class showcase + comment CTA

Both open with a hook in the first ~2 seconds (flashes, shake, big stamped
text, sound on frame 0). On-screen text stays inside Instagram's safe area
(clear of the top bar and the caption/buttons at the bottom).

Usage:  python3 tools/make_reels.py [1|2]      (default: both)
Needs:  Pillow, numpy, ffmpeg on PATH.
"""

import math
import os
import random
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A = os.path.join(ROOT, "core", "src", "main", "assets")
OUT = os.path.join(ROOT, "marketing", "reels")

W, H, FPS, DUR = 1080, 1920, 30, 30.0
NFRAMES = int(FPS * DUR)

# Call-to-action text on the end cards: change here if needed.
CTA_MAIN = "GET IT ON GOOGLE PLAY"
CTA_SUB = "Download now  -  link in bio"

GOLD = (240, 200, 90)
RED = (235, 60, 60)
WHITE = (255, 255, 255)
PURPLE = (140, 95, 255)
GREEN = (90, 220, 140)

IMPACT = "/System/Library/Fonts/Supplemental/Impact.ttf"
PIXEL = os.path.join(A, "fonts", "pixel_font.ttf")
if not os.path.exists(IMPACT):
    IMPACT = PIXEL


# ------------------------------------------------------------------ utils
def clamp(v, a=0.0, b=1.0):
    return max(a, min(b, v))


def ease_out(t):
    t = clamp(t)
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    t = clamp(t)
    return 3 * t * t - 2 * t * t * t


def ease_back(t, s=1.9):
    t = clamp(t) - 1
    return t * t * ((s + 1) * t + s) + 1


def lerp(a, b, t):
    return a + (b - a) * t


def load(path):
    return Image.open(os.path.join(A, path)).convert("RGBA")


_font_cache = {}


def font(path, size):
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


_text_cache = {}


def text_img(text, size, fill=WHITE, stroke=0, stroke_fill=(0, 0, 0), face=IMPACT,
             shadow=True, glow=None):
    """Render a text label to a tight RGBA image (cached)."""
    key = (text, size, fill, stroke, stroke_fill, face, shadow, glow)
    if key in _text_cache:
        return _text_cache[key]
    f = font(face, size)
    l, t, r, b = f.getbbox(text, stroke_width=stroke)
    pad = 40
    w, h = r - l + pad * 2, b - t + pad * 2
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    org = (pad - l, pad - t)
    if glow:
        g = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(g).text(org, text, font=f, fill=glow + (255,),
                               stroke_width=stroke + 6, stroke_fill=glow + (255,))
        img.alpha_composite(g.filter(ImageFilter.GaussianBlur(16)))
    if shadow:
        s = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(s).text((org[0] + 6, org[1] + 9), text, font=f, fill=(0, 0, 0, 170),
                               stroke_width=stroke, stroke_fill=(0, 0, 0, 170))
        img.alpha_composite(s.filter(ImageFilter.GaussianBlur(5)))
    ImageDraw.Draw(img).text(org, text, font=f, fill=fill, stroke_width=stroke,
                             stroke_fill=stroke_fill)
    img = img.crop(img.getbbox())
    _text_cache[key] = img
    return img


def fit_text(text, max_w, size, **kw):
    img = text_img(text, size, **kw)
    while img.width > max_w and size > 20:
        size -= 4
        img = text_img(text, size, **kw)
    return img


def paste(frame, img, cx, cy, scale=1.0, alpha=1.0, pixel=False, anchor="c"):
    """Composite an RGBA image onto the RGB frame, centred on (cx, cy)
    (anchor 'b' = bottom-centre)."""
    if alpha <= 0.01 or scale <= 0.01:
        return
    if abs(scale - 1.0) > 1e-3:
        nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
        img = img.resize((nw, nh), Image.NEAREST if pixel else Image.BICUBIC)
    if alpha < 0.999:
        a = img.getchannel("A").point(lambda v: int(v * alpha))
        img = img.copy()
        img.putalpha(a)
    x = int(cx - img.width / 2)
    y = int(cy - img.height / 2) if anchor == "c" else int(cy - img.height)
    frame.paste(img, (x, y), img)


def stamp(frame, img, t, cx, cy, hold_from=0.0, big=2.2):
    """Text that punches in from large to normal over ~0.14s."""
    if t < 0:
        return
    k = clamp(t / 0.14)
    scale = lerp(big, 1.0, ease_out(k))
    paste(frame, img, cx, cy, scale=scale, alpha=clamp(t / 0.07))


def pop(frame, img, t, cx, cy, dur=0.35, alpha=1.0, pixel=False):
    """Scale-up with overshoot."""
    if t < 0:
        return
    paste(frame, img, cx, cy, scale=max(0.02, ease_back(t / dur)), alpha=alpha * clamp(t / 0.1),
          pixel=pixel)


def flash(frame, amount, color=WHITE):
    if amount <= 0.01:
        return frame
    return Image.blend(frame, Image.new("RGB", frame.size, color), clamp(amount))


def shake_offset(t, start, dur=0.35, mag=28, seed=0):
    dt = t - start
    if dt < 0 or dt > dur:
        return 0, 0
    m = mag * (1 - dt / dur)
    r = random.Random(int(t * FPS) * 7919 + seed)
    return int(r.uniform(-m, m)), int(r.uniform(-m, m))


def apply_shake(frame, dx, dy):
    if dx == 0 and dy == 0:
        return frame
    out = Image.new("RGB", frame.size, (0, 0, 0))
    out.paste(frame, (dx, dy))
    return out


def make_vignette(strength=230):
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([-W * 0.25, -H * 0.12, W * 1.25, H * 1.12], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(160))
    return mask.point(lambda v: int((255 - v) * strength / 255))


VIGNETTE = None
BLACK = Image.new("RGB", (W, H), (0, 0, 0))


def vignette(frame, color=None):
    src = BLACK if color is None else Image.new("RGB", (W, H), color)
    frame.paste(src, (0, 0), VIGNETTE)
    return frame


def gradient_band(frame, y0, y1, max_alpha=220, up=False):
    """Darken towards top (up=True) or bottom between y0..y1 for legibility."""
    h = y1 - y0
    g = Image.linear_gradient("L").resize((1, h))
    if up:
        g = ImageOps.flip(g)
    g = g.point(lambda v: int(v * max_alpha / 255)).resize((W, h))
    frame.paste(Image.new("RGB", (W, h), (0, 0, 0)), (0, y0), g)


class Sheet:
    """A sprite sheet sliced like the game's TextureFilm."""

    def __init__(self, path, fw, fh, row=0):
        self.img = load(path)
        self.fw, self.fh, self.row = fw, fh, row
        self.cols = self.img.width // fw
        self._c = {}

    def get(self, i, scale=1, white=False):
        key = (i, scale, white)
        if key not in self._c:
            x = (i % self.cols) * self.fw
            y = (i // self.cols + self.row) * self.fh
            fr = self.img.crop((x, y, x + self.fw, y + self.fh))
            if white:
                a = fr.getchannel("A")
                fr = Image.new("RGBA", fr.size, (255, 255, 255, 255))
                fr.putalpha(a)
            if scale != 1:
                fr = fr.resize((self.fw * scale, self.fh * scale), Image.NEAREST)
            self._c[key] = fr
        return self._c[key]

    def anim(self, frames, t, fps, scale=1, loop=True, white=False):
        n = int(t * fps)
        n = n % len(frames) if loop else min(n, len(frames) - 1)
        return self.get(frames[n], scale, white)


def hero_sheet(cls, tier=6):
    return Sheet(f"sprites/{cls}.png", 12, 15, row=tier)


HERO_IDLE = [0, 0, 0, 1, 0, 0, 1, 1]
HERO_RUN = [2, 3, 4, 5, 6, 7]
HERO_ATK = [13, 14, 15, 0]
HERO_DIE = [8, 9, 10, 11, 12, 11]


class Splash:
    """Region / class splash art scaled to cover the vertical frame, with
    Ken-Burns zoom and pan done by cropping a pre-scaled image."""

    def __init__(self, name, focus_x=0.5, dark=1.0, tint=None):
        src = Image.open(os.path.join(A, "splashes", name)).convert("RGB")
        s = H * 1.22 / src.height
        big = src.resize((int(src.width * s), int(src.height * s)), Image.BICUBIC)
        if dark < 1.0:
            big = Image.blend(Image.new("RGB", big.size, (0, 0, 0)), big, dark)
        if tint:
            big = Image.blend(big, Image.new("RGB", big.size, tint), 0.22)
        self.big = big
        self.fx = focus_x

    def frame(self, zoom=1.0, pan=0.0):
        """zoom 1.0 = fills the frame with 22% spare; pan in [-1, 1] slides horizontally."""
        bw, bh = self.big.size
        cw, ch = W * 1.22 / zoom / 1.0, H * 1.22 / zoom
        cw, ch = min(cw / 1.22, bw), min(ch / 1.22, bh)
        cx = self.fx * bw + pan * (bw - cw) * 0.15
        cx = clamp(cx, cw / 2, bw - cw / 2)
        cy = bh / 2
        box = (int(cx - cw / 2), int(cy - ch / 2), int(cx + cw / 2), int(cy + ch / 2))
        return self.big.crop(box).resize((W, H), Image.BILINEAR)


def load_logo():
    src = load("interfaces/banners.png")
    crop = src.crop((0, 15, 133, 88))
    return crop.crop(crop.getchannel("A").getbbox())


def load_avatars():
    sheet = load("sprites/avatars.png")
    alpha = sheet.getchannel("A")
    cols = [sum(1 for y in range(sheet.height) if alpha.getpixel((x, y)) > 20)
            for x in range(sheet.width)]
    runs, start = [], None
    for x, c in enumerate(cols + [0]):
        if c > 0 and start is None:
            start = x
        elif c == 0 and start is not None:
            runs.append((start, x - 1))
            start = None
    out = []
    for x0, x1 in runs[:6]:
        fr = sheet.crop((x0, 0, x1 + 1, sheet.height))
        out.append(fr.crop(fr.getchannel("A").getbbox()))
    return out


def item(col, row, scale):
    sheet = load("sprites/items.png")
    return sheet.crop((col * 16, row * 16, col * 16 + 16, row * 16 + 16)).resize(
        (16 * scale, 16 * scale), Image.NEAREST)


class Particles:
    """Pixel sparks: square specks that drift and fade."""

    def __init__(self, seed, n, colors, area=(0, 0, W, H), vy=(-220, -60), vx=(-40, 40),
                 size=(6, 16), life=(0.8, 2.0), loop=True):
        r = random.Random(seed)
        self.p = []
        for _ in range(n):
            self.p.append(dict(x=r.uniform(area[0], area[2]), y=r.uniform(area[1], area[3]),
                               vx=r.uniform(*vx), vy=r.uniform(*vy), s=r.randint(*size),
                               c=r.choice(colors), life=r.uniform(*life),
                               off=r.uniform(0, 3)))
        self.loop = loop

    def draw(self, frame, t):
        d = ImageDraw.Draw(frame)
        for p in self.p:
            tt = t + p["off"] if self.loop else t
            k = (tt % p["life"]) / p["life"] if self.loop else tt / p["life"]
            if k > 1 or k < 0:
                continue
            x = p["x"] + p["vx"] * k * p["life"]
            y = p["y"] + p["vy"] * k * p["life"]
            s = max(2, int(p["s"] * (1 - k * 0.7)))
            fade = 1 - k
            c = tuple(int(v * fade) for v in p["c"])
            d.rectangle([x, y, x + s, y + s], fill=c)


def burst(frame, t, cx, cy, seed, colors, n=40, speed=900, size=14, dur=0.6, gravity=900):
    """One-shot pixel explosion, t = seconds since it started."""
    if t < 0 or t > dur:
        return
    r = random.Random(seed)
    d = ImageDraw.Draw(frame)
    for _ in range(n):
        a = r.uniform(0, math.tau)
        v = r.uniform(0.3, 1.0) * speed
        x = cx + math.cos(a) * v * t
        y = cy + math.sin(a) * v * t + 0.5 * gravity * t * t
        s = max(2, int(size * (1 - t / dur)))
        c = r.choice(colors)
        d.rectangle([x, y, x + s, y + s], fill=c)


# ---------------------------------------------------------------- tilemap
def build_corridor(tiles="tiles_halls.png", length=48, seed=3):
    """A horizontal dungeon corridor from real tiles: wall face on top,
    4 floor rows, dark below. Returns an RGB strip at 16px/tile."""
    sheet = load(f"environment/{tiles}")

    def tile(i):
        x, y = (i % 16) * 16, (i // 16) * 16
        return sheet.crop((x, y, x + 16, y + 16))

    r = random.Random(seed)
    rows = 7
    img = Image.new("RGBA", (length * 16, rows * 16), (12, 9, 14, 255))
    floor = [0, 0, 0, 0, 1, 7]
    for x in range(length):
        img.alpha_composite(tile(80), (x * 16, 16))  # raised wall face
        for y in range(2, 6):
            img.alpha_composite(tile(r.choice(floor)), (x * 16, y * 16))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, length * 16, 15], fill=(18, 13, 20, 255))
    d.rectangle([0, 6 * 16, length * 16, 7 * 16], fill=(10, 8, 12, 255))
    return img.convert("RGB")


def build_map(tiles="tiles_sewers.png", cols=22, rows=34, seed=5):
    """A small random room-and-corridor map; returns (tile grid image, order
    of reveal as list of rects in tile coords)."""
    sheet = load(f"environment/{tiles}")

    def tile(i):
        x, y = (i % 16) * 16, (i // 16) * 16
        return sheet.crop((x, y, x + 16, y + 16))

    r = random.Random(seed)
    rooms = []
    tries = 0
    while len(rooms) < 9 and tries < 400:
        tries += 1
        w, h = r.randint(4, 7), r.randint(4, 7)
        x, y = r.randint(1, cols - w - 1), r.randint(1, rows - h - 1)
        ok = all(x + w + 1 < rx or rx + rw + 1 < x or y + h + 1 < ry or ry + rh + 1 < y
                 for rx, ry, rw, rh in rooms)
        if ok:
            rooms.append((x, y, w, h))
    rooms.sort(key=lambda q: (q[1], q[0]))
    cells = []
    for i, (x, y, w, h) in enumerate(rooms):
        cells.append(("room", x, y, w, h))
        if i + 1 < len(rooms):
            ax, ay = x + w // 2, y + h // 2
            nx, ny, nw, nh = rooms[i + 1]
            bx, by = nx + nw // 2, ny + nh // 2
            cells.append(("hall", min(ax, bx), ay, abs(bx - ax) + 1, 1))
            cells.append(("hall", bx, min(ay, by), 1, abs(by - ay) + 1))
    floor = [0, 0, 0, 1, 7, 2]
    tiles_img = {}
    for kind, x, y, w, h in cells:
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                tiles_img[(xx, yy)] = tile(r.choice(floor) if kind == "room" else 0)
    return cells, tiles_img, rooms


# ----------------------------------------------------------------- render
def render(name, draw_frame, music, music_offset, sfx, gain_db=0.0):
    """draw_frame(t) -> RGB Image. sfx: list of (time, file, volume)."""
    os.makedirs(OUT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="reel_")
    silent = os.path.join(tmp, "video.mp4")
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "slow",
         "-crf", "17", "-pix_fmt", "yuv420p", "-profile:v", "high", silent],
        stdin=subprocess.PIPE)
    for n in range(NFRAMES):
        fr = draw_frame(n / FPS)
        enc.stdin.write(fr.convert("RGB").tobytes())
        if n % 90 == 0:
            print(f"  {name}: frame {n}/{NFRAMES}", flush=True)
    enc.stdin.close()
    if enc.wait() != 0:
        raise SystemExit("video encode failed")

    # audio: music bed + timed sound effects
    args = ["ffmpeg", "-y", "-loglevel", "error", "-i", silent,
            "-ss", str(music_offset), "-t", str(DUR), "-i", os.path.join(A, "music", music)]
    fc = [f"[1:a]aresample=48000,volume={10 ** (gain_db / 20):.3f},"
          f"afade=t=in:st=0:d=0.05,afade=t=out:st={DUR - 1.8}:d=1.8[m]"]
    labels = ["[m]"]
    for i, (t, f, vol) in enumerate(sfx):
        args += ["-i", os.path.join(A, "sounds", f)]
        ms = int(t * 1000)
        fc.append(f"[{i + 2}:a]aresample=48000,volume={vol},adelay={ms}|{ms}[s{i}]")
        labels.append(f"[s{i}]")
    fc.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=first,"
              "alimiter=limit=0.95,loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    out = os.path.join(OUT, f"{name}.mp4")
    args += ["-filter_complex", ";".join(fc), "-map", "0:v", "-map", "[a]",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-t", str(DUR), "-movflags", "+faststart", out]
    subprocess.run(args, check=True)
    print("wrote", os.path.relpath(out, ROOT))
    return out


# ======================================================= REEL 1  (hype)
def reel1():
    rnd = random.Random(1)
    sfx = []

    def S(t, f, v=1.0):
        sfx.append((t, f, v))

    logo = load_logo()
    avatars = load_avatars()
    halls = Splash("halls.jpg", dark=0.55, tint=(120, 0, 0))
    yog = Sheet("sprites/yog.png", 20, 19)
    YOG_IDLE = [0, 1, 2, 2, 1, 0, 3, 4, 4, 3, 0, 5, 6, 6, 5]
    embers = Particles(11, 70, [(255, 90, 40), (255, 160, 60), (200, 40, 40)],
                       area=(0, 300, W, H + 100), vy=(-420, -160), vx=(-60, 60), size=(6, 14))

    # -- scene 1: HOOK 0.0 - 2.6
    hook_words = [(0.05, "ONE LIFE.", WHITE), (0.75, "ONE DUNGEON.", GOLD),
                  (1.45, "NO SECOND", RED), (1.45, "CHANCES.", RED)]
    S(0.0, "boss.mp3", 1.0)
    S(0.0, "blast.mp3", 0.9)
    S(0.75, "hit_strong.mp3", 1.0)
    S(1.45, "hit_crush.mp3", 1.0)
    S(1.45, "death.mp3", 0.6)
    S(2.35, "descend.mp3", 0.9)

    def scene_hook(t):
        fr = halls.frame(zoom=1.0 + t * 0.06)
        embers.draw(fr, t)
        # giant Yog slams in at t=0
        k = ease_out(t / 0.18)
        sc = int(lerp(70, 30, k))
        img = yog.anim(YOG_IDLE, t, 10, scale=1)
        img = img.resize((img.width * sc, img.height * sc), Image.NEAREST)
        paste(fr, img, W / 2, 1060 + (1 - k) * -200, alpha=1.0)
        gradient_band(fr, 300, 900, 200, up=True)
        vignette(fr, (40, 0, 0))
        y = {0: 430, 1: 600, 2: 1420, 3: 1560}
        for i, (st, txt, col) in enumerate(hook_words):
            size = 190 if i < 2 else 170
            stamp(fr, text_img(txt, size, col, stroke=10), t - st, W / 2, y[i])
        fr = flash(fr, 1 - t / 0.25)
        for st in (0.75, 1.45):
            fr = flash(fr, 0.55 * (1 - (t - st) / 0.12) if t >= st else 0, (255, 230, 200))
        # fall-to-black transition
        if t > 2.3:
            fr = Image.blend(fr, BLACK, clamp((t - 2.3) / 0.3))
        dx, dy = 0, 0
        for st, mag in ((0.0, 50), (0.75, 30), (1.45, 40)):
            ox, oy = shake_offset(t, st, 0.4, mag)
            dx, dy = dx + ox, dy + oy
        return apply_shake(fr, dx, dy)

    # -- scene 2: COMBAT 2.6 - 8.0
    corridor = build_corridor()
    TS = 9  # pixel scale
    corr_big = corridor.resize((corridor.width * TS, corridor.height * TS), Image.NEAREST)
    CORR_Y = 520
    FLOOR_Y = CORR_Y + 5 * 16 * TS - 50  # feet line (row 4 of floor)
    knight = hero_sheet("warrior")
    rat = Sheet("sprites/rat.png", 16, 15)
    skel = Sheet("sprites/skeleton.png", 12, 15)
    golem = Sheet("sprites/golem.png", 17, 19)
    T0 = 2.6
    # hero world-x (pixels) keyframes: (time, x, state)
    tile = 16 * TS
    plan = [  # (t_start, t_end, x_start, x_end, state)
        (0.0, 0.7, 2 * tile, 5 * tile, "run"),
        (0.7, 1.5, 5 * tile, 5 * tile, "atk"),
        (1.5, 2.1, 5 * tile, 8 * tile, "run"),
        (2.1, 3.0, 8 * tile, 8 * tile, "atk"),
        (3.0, 3.7, 8 * tile, 11 * tile, "run"),
        (3.7, 5.4, 11 * tile, 11 * tile, "atk"),
    ]
    enemies = [  # sheet, world x, idle, atk, die, hits(t rel), die_t, dmg numbers, scale
        dict(s=rat, x=6.25 * tile, idle=[0, 0, 0, 1], atk=[2, 3, 4, 5, 0], die=[11, 12, 13, 14],
             hits=[0.85, 1.15], die_t=1.25, dmg=["-9", "-12"]),
        dict(s=skel, x=9.25 * tile, idle=[0, 0, 0, 1, 2, 3], atk=[14, 15, 16], die=[10, 11, 12, 13],
             hits=[2.25, 2.55, 2.85], die_t=2.9, dmg=["-11", "-8", "-15"]),
        dict(s=golem, x=12.35 * tile, idle=[0, 1], atk=[6, 7, 8], die=[9, 10, 11, 12, 13],
             hits=[4.2, 4.55, 4.95], die_t=5.05, dmg=["-14", "-17", "-42"],
             enemy_atk=[3.85]),
    ]
    for e in enemies:
        for i, h in enumerate(e["hits"]):
            S(T0 + h, "hit_strong.mp3" if i == len(e["hits"]) - 1 else "hit_slash.mp3", 0.9)
        S(T0 + e["die_t"], "bones.mp3" if e["s"] is skel else "death.mp3", 0.5)
        for a in e.get("enemy_atk", []):
            S(T0 + a, "hit_crush.mp3", 0.9)
    for st in (0.0, 1.5, 3.0):
        for k in range(4):
            S(T0 + st + k * 0.17, "step.mp3", 0.35)
    S(T0 + 4.95, "blast.mp3", 0.6)
    S(T0 + 5.4, "levelup.mp3", 1.0)

    def hero_state(tr):
        for a, b, x0, x1, st in plan:
            if a <= tr < b:
                return lerp(x0, x1, (tr - a) / (b - a)), st, tr - a
        return plan[-1][3], "idle", tr - plan[-1][1]

    lvl_sparks = Particles(21, 50, [GOLD, (255, 255, 180), (255, 220, 120)],
                           area=(300, 900, 560, 1220), vy=(-700, -300), vx=(-90, 90), size=(8, 18),
                           life=(0.5, 1.0))

    def scene_combat(t):
        tr = t - T0
        hx, st, ts = hero_state(tr)
        cam = hx - 380
        fr = Image.new("RGB", (W, H), (10, 8, 12))
        fr.paste(corr_big.crop((int(cam), 0, int(cam) + W, corr_big.height)), (0, CORR_Y))
        # enemies
        dx = dy = 0
        crit = False
        for e in enemies:
            ex = e["x"] - cam
            sc = 13
            dt_die = tr - e["die_t"]
            if dt_die > 0.6:
                continue
            if dt_die >= 0:
                img = e["s"].anim(e["die"], dt_die, 10, scale=sc, loop=False)
                alpha = 1 - clamp((dt_die - 0.35) / 0.25)
            else:
                ea = [a for a in e.get("enemy_atk", []) if 0 <= tr - a < 0.3]
                if ea:
                    img = e["s"].anim(e["atk"], tr - ea[0], 12, scale=sc, loop=False)
                else:
                    img = e["s"].anim(e["idle"], tr, 5, scale=sc)
                alpha = 1
                if any(0 <= tr - h < 0.08 for h in e["hits"]):
                    img = e["s"].anim(e["idle"], tr, 5, scale=sc, white=True)
            img = ImageOps.mirror(img)  # face the hero
            paste(fr, img, ex, FLOOR_Y, alpha=alpha, anchor="b")
            for i, h in enumerate(e["hits"]):
                dtt = tr - h
                if 0 <= dtt < 0.7:
                    big = i == len(e["hits"]) - 1 and e is enemies[-1]
                    lab = text_img(e["dmg"][i], 120 if big else 84, (255, 120, 40) if not big else RED,
                                   stroke=7, face=PIXEL)
                    paste(fr, lab, ex + (i - 1) * 30, FLOOR_Y - 270 - dtt * 220,
                          scale=1 + 0.5 * (1 - ease_out(dtt / 0.15)), alpha=1 - clamp((dtt - 0.45) / 0.25))
                    burst(fr, dtt, ex - 30, FLOOR_Y - 70, seed=int(h * 100),
                          colors=[(255, 255, 255), (255, 200, 80), (230, 60, 50)], n=26, speed=700,
                          dur=0.35)
                    if big:
                        crit = dtt < 0.9
                    ox, oy = shake_offset(tr, h, 0.22, 34 if big else 14)
                    dx, dy = dx + ox, dy + oy
            burst(fr, dt_die, ex, FLOOR_Y - 80, seed=int(e["x"]),
                  colors=[(200, 200, 200), (120, 120, 120), (230, 60, 50)], n=34, speed=600, dur=0.5)
        # hero
        hurt = any(0.15 <= tr - a < 0.3 for a in enemies[-1].get("enemy_atk", []))
        if st == "run":
            img = knight.anim(HERO_RUN, ts, 18, scale=13)
        elif st == "atk":
            img = knight.anim(HERO_ATK, ts, 10, scale=13)
        else:
            img = knight.anim(HERO_IDLE, ts, 4, scale=13)
        paste(fr, img, 380, FLOOR_Y, anchor="b")
        if hurt:
            lab = text_img("-8", 84, RED, stroke=7, face=PIXEL)
            paste(fr, lab, 380, FLOOR_Y - 280)
            fr = flash(fr, 0.25, (255, 0, 0))
        # level up
        lt = tr - 5.4
        if lt >= 0:
            lvl_sparks.draw(fr, lt)
            pop(fr, text_img("LEVEL UP!", 170, GOLD, stroke=10, glow=(255, 170, 0)), lt, W / 2, 560)
        # captions
        cap = text_img("EVERY MOVE MATTERS", 120, WHITE, stroke=9)
        paste(fr, cap, W / 2, 440 + 30 * (1 - ease_out((tr) / 0.25)), alpha=clamp(tr / 0.15) * (lt < 0))
        sub = text_img("Turn-based tactical combat", 62, (220, 220, 230), stroke=5, face=IMPACT)
        paste(fr, sub, W / 2, 1600, alpha=clamp((tr - 0.3) / 0.2))
        if crit:
            h = enemies[-1]["hits"][-1]
            stamp(fr, text_img("CRITICAL!", 150, RED, stroke=10, glow=(255, 60, 0)), tr - h, W / 2, 1720)
        vignette(fr)
        fr = flash(fr, 0.5 * (1 - (lt / 0.2)) if lt >= 0 else 0, (255, 230, 150))
        fr = flash(fr, 1 - tr / 0.15)  # entrance from black-flash
        return apply_shake(fr, dx, dy)

    # -- scene 3: LOOT 8.0 - 12.5
    T1 = 8.0
    chest_closed = item(5, 2, 20)
    loot = [(11, 7), (12, 7), (3, 7), (6, 11), (9, 11), (11, 11), (2, 13), (4, 13), (1, 14), (12, 3),
            (13, 3), (0, 9)]
    loot_imgs = [item(c, r, 11) for c, r in loot]
    gold_img = item(2, 1, 11)
    grid = []
    for i in range(12):
        gx, gy = i % 3, i // 3
        grid.append((W / 2 + (gx - 1) * 250, 720 + gy * 230))
    lr = random.Random(5)
    burst_pos = [(W / 2 + lr.uniform(-480, 480), lr.uniform(500, 1300)) for _ in loot]
    sparkle = Particles(31, 80, [GOLD, (255, 250, 200), PURPLE, (120, 200, 255)],
                        area=(0, 350, W, 1700), vy=(-140, -30), vx=(-20, 20), size=(5, 12))
    S(T1 + 0.0, "unlock.mp3", 1.0)
    S(T1 + 0.45, "gold.mp3", 1.0)
    S(T1 + 0.45, "blast.mp3", 0.4)
    for i in range(12):
        S(T1 + 1.3 + i * 0.12, "item.mp3", 0.45)
    S(T1 + 3.0, "badge.mp3", 0.7)

    def scene_loot(t):
        tr = t - T1
        fr = Image.new("RGB", (W, H), (14, 10, 26))
        glow = Image.new("L", (W, H), 0)
        ImageDraw.Draw(glow).ellipse([W / 2 - 520, 450, W / 2 + 520, 1500], fill=150)
        glow = glow.filter(ImageFilter.GaussianBlur(120))
        fr.paste(Image.new("RGB", (W, H), (70, 40, 130)), (0, 0), glow)
        sparkle.draw(fr, tr)
        # rotating light rays behind loot
        if tr > 0.45:
            rays = Image.new("L", (W, H), 0)
            d = ImageDraw.Draw(rays)
            for k in range(12):
                a = k * math.tau / 12 + tr * 0.6
                d.polygon([(W / 2, 1000), (W / 2 + math.cos(a) * 1600, 1000 + math.sin(a) * 1600),
                           (W / 2 + math.cos(a + 0.13) * 1600, 1000 + math.sin(a + 0.13) * 1600)],
                          fill=int(55 * clamp((tr - 0.45) / 0.3)))
            fr.paste(Image.new("RGB", (W, H), (255, 210, 120)), (0, 0), rays)
        if tr < 0.45:
            wob = math.sin(tr * 60) * 14 * clamp(tr / 0.3)
            pop(fr, chest_closed, tr, W / 2 + wob, 1000, pixel=True)
        else:
            at = tr - 0.45
            burst(fr, at, W / 2, 1000, 77, [GOLD, (255, 255, 255), (255, 170, 60)], n=70, speed=1300,
                  size=18, dur=0.8, gravity=1400)
            for i, img in enumerate(loot_imgs):
                bt = at - i * 0.03
                if bt < 0:
                    continue
                k1 = ease_out(bt / 0.35)
                bx, by = burst_pos[i]
                x, y = lerp(W / 2, bx, k1), lerp(1000, by, k1)
                k2 = ease_in_out((bt - 0.55) / 0.45)
                gx, gy = grid[i]
                x, y = lerp(x, gx, k2), lerp(y, gy, k2)
                hl = tr - (1.3 + i * 0.12)
                if k2 >= 1:
                    d = ImageDraw.Draw(fr)
                    c = (255, 220, 120) if 0 <= hl < 0.25 else (90, 70, 140)
                    d.rounded_rectangle([gx - 105, gy - 105, gx + 105, gy + 105], radius=18,
                                        outline=c, width=6, fill=(30, 22, 50))
                sc = 1 + 0.25 * (1 - clamp(hl / 0.25)) if 0 <= hl else 1
                paste(fr, img, x, y, scale=sc, pixel=True)
            for k in range(7):
                gt = at - 0.1 - k * 0.04
                if gt > 0:
                    ang = -math.pi / 2 + (k - 3) * 0.35
                    x = W / 2 + math.cos(ang) * 1400 * gt
                    y = 1000 + math.sin(ang) * 1400 * gt + 1700 * gt * gt
                    paste(fr, gold_img, x, y, pixel=True)
        gradient_band(fr, 260, 560, 160, up=True)
        stamp(fr, text_img("LOOT EVERYTHING", 140, GOLD, stroke=10, glow=(255, 150, 0)), tr - 0.45,
              W / 2, 420)
        paste(fr, text_img("Hundreds of weapons, armor, wands & rings", 52, WHITE, stroke=5),
              W / 2, 1640, alpha=clamp((tr - 1.2) / 0.3))
        vignette(fr)
        fr = flash(fr, 0.8 * (1 - (tr - 0.45) / 0.18) if tr >= 0.45 else 0, (255, 240, 200))
        dx, dy = shake_offset(tr, 0.45, 0.35, 30)
        return apply_shake(fr, dx, dy)

    # -- scene 4: BOSSES 12.5 - 20.0
    T2 = 12.5
    bosses = [
        ("GOO", "sewers.jpg", Sheet("sprites/goo.png", 20, 14), [2, 1, 0, 0, 1], 8, (40, 140, 60)),
        ("TENGU", "prison.jpg", Sheet("sprites/tengu.png", 14, 16), [0, 0, 0, 1, 6, 7, 7, 0], 8,
         (150, 40, 40)),
        ("DM-300", "caves.jpg", Sheet("sprites/dm300.png", 25, 22), [0, 1], 6, (200, 140, 40)),
        ("KING OF DWARVES", "city.jpg", Sheet("sprites/king.png", 16, 16), [0, 0, 1, 2, 9, 10, 11], 9,
         (160, 120, 255)),
        ("YOG-DZEWA", "halls.jpg", yog, YOG_IDLE, 10, (220, 30, 30)),
    ]
    BD = 1.5
    boss_splash = [Splash(b[1], dark=0.5, tint=b[5]) for b in bosses]
    for i in range(len(bosses)):
        S(T2 + i * BD, "boss.mp3" if i in (0, 4) else "hit_crush.mp3", 0.9)
        S(T2 + i * BD, "rocks.mp3", 0.6)
    S(T2 + 4 * BD + 0.05, "blast.mp3", 0.8)

    def scene_boss(t):
        tr = t - T2
        i = min(int(tr // BD), len(bosses) - 1)
        bt = tr - i * BD
        name, _, sheet, idle, fps, col = bosses[i]
        fr = boss_splash[i].frame(zoom=1.05 + bt * 0.06, pan=-1 + bt)
        # boss slams down from above
        k = ease_out(bt / 0.16)
        target_h = 640
        sc = target_h / sheet.fh
        img = sheet.anim(idle, bt, fps, scale=1)
        img = img.resize((int(img.width * sc), int(img.height * sc)), Image.NEAREST)
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse([W / 2 - 420, 720, W / 2 + 420, 1500], fill=col + (150,))
        fr.paste(halo.filter(ImageFilter.GaussianBlur(90)), (0, 0), halo.filter(ImageFilter.GaussianBlur(90)))
        paste(fr, img, W / 2, lerp(400, 1400, k), anchor="b", scale=lerp(1.3, 1.0, k), pixel=True)
        burst(fr, bt - 0.16, W / 2, 1380, seed=i * 13, colors=[(120, 110, 100), (80, 70, 60), col],
              n=40, speed=900, size=16, dur=0.6, gravity=1800)
        gradient_band(fr, 260, 620, 200, up=True)
        gradient_band(fr, 1350, 1750, 220)
        paste(fr, text_img("5 BRUTAL BOSSES", 130, WHITE, stroke=9), W / 2, 420,
              alpha=1.0 if tr > 0.1 else tr / 0.1,
              scale=1 + 0.35 * (1 - ease_out(tr / 0.2)))
        tag = text_img(f"BOSS {i + 1}/5", 56, col, stroke=5, face=IMPACT)
        nm = fit_text(name, W - 120, 120, fill=GOLD, stroke=8)
        slide = (1 - ease_out((bt - 0.12) / 0.25)) * W
        if bt > 0.12:
            paste(fr, tag, W / 2 + slide, 1460)
            paste(fr, nm, W / 2 - slide, 1560)
        vignette(fr)
        fr = flash(fr, 0.7 * (1 - (bt - 0.14) / 0.15) if bt >= 0.14 else 0)
        if bt > BD - 0.08 and i < len(bosses) - 1:
            fr = flash(fr, 0.6, (0, 0, 0))
        dx, dy = shake_offset(bt, 0.14, 0.4, 45, seed=i)
        return apply_shake(fr, dx, dy)

    # -- scene 5: HEROES 20.0 - 25.0
    T3 = 20.0
    heroes = [("KNIGHT", "warrior"), ("MAGE", "mage"), ("ROGUE", "rogue"), ("HUNTRESS", "huntress"),
              ("DUELIST", "duelist"), ("CLERIC", "cleric")]
    hero_splash = [Splash(f"{h[1]}.jpg", dark=0.85) for h in heroes]
    hero_sheets = [hero_sheet(h[1]) for h in heroes]
    HD = 0.8
    for i in range(6):
        S(T3 + i * HD, "miss.mp3", 0.9)
    S(T3 + 6 * HD - 0.2, "mastery.mp3", 0.7)

    def scene_heroes(t):
        tr = t - T3
        i = min(int(tr // HD), 5)
        ht = tr - i * HD
        fr = hero_splash[i].frame(zoom=1.12 - ht * 0.08, pan=0)
        if ht < 0.12 and i > 0:  # whip-pan blur from previous
            fr = fr.filter(ImageFilter.BoxBlur(int(30 * (1 - ht / 0.12))))
        gradient_band(fr, 260, 620, 200, up=True)
        gradient_band(fr, 1150, H, 235)
        paste(fr, text_img("6 HEROES TO MASTER", 120, WHITE, stroke=9), W / 2, 420)
        img = hero_sheets[i].anim(HERO_ATK + HERO_IDLE, ht, 9, scale=12)
        paste(fr, img, W / 2, 1450, anchor="b", pixel=True)
        stamp(fr, text_img(heroes[i][0], 150, GOLD, stroke=10), ht - 0.04, W / 2, 1560)
        # progress pips
        d = ImageDraw.Draw(fr)
        for k in range(6):
            x = W / 2 + (k - 2.5) * 46
            d.rectangle([x - 14, 1660, x + 14, 1672], fill=GOLD if k <= i else (90, 90, 100))
        vignette(fr)
        fr = flash(fr, 0.4 * (1 - ht / 0.1))
        return fr

    # -- scene 6: END CARD 25.0 - 30.0
    T4 = 25.0
    end_bg = Splash("halls.jpg", dark=0.25, tint=(40, 20, 80))
    end_sparks = Particles(41, 90, [GOLD, PURPLE, GREEN, (255, 255, 255)], area=(0, 300, W, H),
                           vy=(-160, -40), vx=(-30, 30), size=(5, 12))
    lg = logo.resize((logo.width * 6, logo.height * 6), Image.NEAREST)
    S(T4, "badge.mp3", 1.0)
    S(T4 + 0.6, "levelup.mp3", 0.5)

    def scene_end(t):
        tr = t - T4
        fr = end_bg.frame(zoom=1.0 + tr * 0.03)
        end_sparks.draw(fr, tr)
        pop(fr, lg, tr, W / 2, 680, dur=0.45, pixel=True)
        paste(fr, text_img("TURN-BASED DUNGEON ROGUELIKE", 54, (220, 220, 235), stroke=4),
              W / 2, 1010, alpha=clamp((tr - 0.4) / 0.3))
        # avatars march in
        sc = 5
        aw = sum(a.width * sc for a in avatars) + 26 * 5
        x = W / 2 - aw / 2
        for k, av in enumerate(avatars):
            at = tr - 0.6 - k * 0.08
            img = av.resize((av.width * sc, av.height * sc), Image.NEAREST)
            if at > 0:
                bounce = abs(math.sin(tr * 5 + k)) * 10
                paste(fr, img, x + img.width / 2, 1250 - bounce + (1 - ease_out(at / 0.3)) * 300,
                      alpha=clamp(at / 0.2))
            x += img.width + 26
        # CTA button
        bt = tr - 1.2
        if bt > 0:
            pulse = 1 + 0.04 * math.sin(tr * 7)
            btn = Image.new("RGBA", (860, 150), (0, 0, 0, 0))
            bd = ImageDraw.Draw(btn)
            bd.rounded_rectangle([0, 0, 859, 149], radius=30, fill=GOLD + (255,))
            bd.rounded_rectangle([6, 6, 853, 143], radius=26, outline=(120, 80, 20, 255), width=4)
            lab = fit_text(CTA_MAIN, 760, 82, fill=(30, 18, 8), shadow=False)
            btn.alpha_composite(lab, ((860 - lab.width) // 2, (150 - lab.height) // 2))
            pop(fr, btn, bt, W / 2, 1450, alpha=1.0)
            if bt > 0.35:
                paste(fr, btn, W / 2, 1450, scale=pulse)
            paste(fr, text_img(CTA_SUB, 52, WHITE, stroke=4), W / 2, 1600, alpha=clamp((bt - 0.3) / 0.3))
        vignette(fr)
        fr = flash(fr, 0.9 * (1 - tr / 0.2))
        return fr

    def draw(t):
        if t < 2.6:
            return scene_hook(t)
        if t < 8.0:
            return scene_combat(t)
        if t < 12.5:
            return scene_loot(t)
        if t < 20.0:
            return scene_boss(t)
        if t < 25.0:
            return scene_heroes(t)
        return scene_end(t)

    return draw, "city_boss.ogg", 12.0, sfx


# ===================================================== REEL 2  (heroes)
def reel2():
    sfx = []

    def S(t, f, v=1.0):
        sfx.append((t, f, v))

    logo = load_logo()
    avatars = load_avatars()
    heroes = [
        # name, sheet/splash, tagline 1, tagline 2, colour, tags, sfx
        ("KNIGHT", "warrior", "Takes every hit.", "Hits back harder.", (235, 120, 60),
         "MELEE  /  TANK", "hit_strong.mp3"),
        ("MAGE", "mage", "Wands, fire", "and pure chaos.", (120, 170, 255),
         "MAGIC  /  RANGED", "zap.mp3"),
        ("ROGUE", "rogue", "They never", "see you coming.", (200, 80, 160),
         "STEALTH  /  CRITS", "hit_stab.mp3"),
        ("HUNTRESS", "huntress", "Never misses", "a single shot.", (90, 220, 140),
         "BOW  /  NATURE", "atk_spiritbow.mp3"),
        ("DUELIST", "duelist", "Master of", "every weapon.", (180, 120, 255),
         "WEAPONS  /  SKILL", "hit_slash.mp3"),
        ("CLERIC", "cleric", "Smite evil.", "Heal everything.", (255, 215, 110),
         "HOLY  /  SUPPORT", "ray.mp3"),
    ]
    sheets = [hero_sheet(h[1]) for h in heroes]
    splashes = [Splash(f"{h[1]}.jpg", dark=0.9) for h in heroes]
    tops = Particles(51, 60, [GOLD, PURPLE, (255, 255, 255)], area=(0, 300, W, H), vy=(-150, -40),
                     vx=(-25, 25), size=(5, 12))

    # -- HOOK 0 - 2.2 : hero roulette + "WHICH HERO ARE YOU?"
    HOOK = 2.2
    spins = []  # (time, avatar index)
    t, k, gap = 0.0, 0, 0.06
    while t < 1.55:
        spins.append((t, k % 6))
        S(t, "click.mp3", 0.8)
        t += gap
        gap *= 1.09
        k += 1
    S(0.0, "challenge.mp3", 0.9)
    S(0.0, "blast.mp3", 0.6)
    S(1.6, "hit_strong.mp3", 1.0)
    S(1.6, "secret.mp3", 0.8)
    hook_bg = Splash("city.jpg", dark=0.35, tint=(60, 20, 120))

    def scene_hook(t):
        fr = hook_bg.frame(zoom=1.0 + t * 0.05)
        tops.draw(fr, t)
        # rays
        rays = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(rays)
        for j in range(14):
            a = j * math.tau / 14 + t * 1.4
            d.polygon([(W / 2, 1050), (W / 2 + math.cos(a) * 1700, 1050 + math.sin(a) * 1700),
                       (W / 2 + math.cos(a + 0.12) * 1700, 1050 + math.sin(a + 0.12) * 1700)], fill=60)
        fr.paste(Image.new("RGB", (W, H), (190, 150, 255)), (0, 0), rays)
        cur = [s for s in spins if s[0] <= t][-1][1]
        av = avatars[cur]
        sc = 640 / av.height
        stopped = t >= 1.6
        if stopped:
            # mystery silhouette: "which one is you?"
            img = av.resize((int(av.width * sc), int(av.height * sc)), Image.NEAREST)
            sil = Image.new("RGBA", img.size, (20, 10, 40, 255))
            sil.putalpha(img.getchannel("A"))
            paste(fr, sil, W / 2, 1050, scale=1 + 0.15 * (1 - ease_out((t - 1.6) / 0.15)))
            q = text_img("?", 360, GOLD, stroke=12, glow=(255, 160, 0))
            pop(fr, q, t - 1.6, W / 2, 1020, dur=0.25)
        else:
            img = av.resize((int(av.width * sc), int(av.height * sc)), Image.NEAREST)
            paste(fr, img, W / 2, 1050)
        gradient_band(fr, 260, 700, 210, up=True)
        stamp(fr, text_img("WHICH HERO", 200, WHITE, stroke=11), t - 0.0, W / 2, 440)
        stamp(fr, text_img("ARE YOU?", 220, GOLD, stroke=11, glow=(255, 140, 0)), t - 0.45, W / 2, 640)
        paste(fr, text_img("Watch till the end", 58, WHITE, stroke=5), W / 2, 1560,
              alpha=clamp((t - 0.9) / 0.2))
        vignette(fr)
        fr = flash(fr, 1 - t / 0.2)
        fr = flash(fr, 0.8 * (1 - (t - 1.6) / 0.15) if t >= 1.6 else 0)
        if t > HOOK - 0.1:
            fr = flash(fr, (t - (HOOK - 0.1)) / 0.1)
        dx, dy = shake_offset(t, 0.0, 0.3, 40)
        ox, oy = shake_offset(t, 1.6, 0.35, 40, seed=3)
        return apply_shake(fr, dx + ox, dy + oy)

    # -- HERO CARDS 2.2 - 23.2 (6 x 3.5s)
    HC = 3.5
    T1 = HOOK
    for i, h in enumerate(heroes):
        st = T1 + i * HC
        S(st, "miss.mp3", 0.8)
        S(st + 0.15, "hit_strong.mp3", 0.6)
        for k in range(3):
            S(st + 1.0 + k * 0.75, h[6], 0.8)
        S(st + 0.9, "chargeup.mp3", 0.25)

    def scene_hero(t):
        tr = t - T1
        i = min(int(tr // HC), 5)
        ht = tr - i * HC
        name, key, l1, l2, col, tags, _ = heroes[i]
        fr = splashes[i].frame(zoom=1.04 + ht * 0.035, pan=-0.5 + ht * 0.3)
        if ht < 0.15:
            fr = fr.filter(ImageFilter.BoxBlur(int(40 * (1 - ht / 0.15))))
        gradient_band(fr, 250, 640, 210, up=True)
        gradient_band(fr, 1020, H, 245)
        # counter + class name
        paste(fr, text_img(f"{i + 1} / 6", 64, col, stroke=5), W / 2, 360,
              alpha=clamp(ht / 0.15))
        stamp(fr, fit_text(name, W - 100, 210, fill=WHITE, stroke=12, glow=col), ht - 0.12, W / 2, 520)
        # pixel sprite: idle, then attacks on beat
        atk_times = [1.0, 1.75, 2.5]
        cur_atk = [a for a in atk_times if 0 <= ht - a < 0.4]
        if cur_atk:
            img = sheets[i].anim(HERO_ATK, ht - cur_atk[0], 10, scale=17, loop=False)
        else:
            img = sheets[i].anim(HERO_IDLE, ht, 5, scale=17)
        enter = 1 - ease_out((ht - 0.1) / 0.3)
        hx = W / 2 - enter * 700
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse([hx - 260, 1080, hx + 260, 1360], fill=col + (130,))
        hb = halo.filter(ImageFilter.GaussianBlur(70))
        fr.paste(hb, (0, 0), hb)
        paste(fr, img, hx, 1350, anchor="b", pixel=True)
        for a in atk_times:
            burst(fr, ht - a - 0.1, hx + 150, 1200, seed=int(a * 10) + i * 3,
                  colors=[col, (255, 255, 255)], n=22, speed=650, size=14, dur=0.35, gravity=300)
        # taglines
        for j, line in enumerate((l1, l2)):
            lt = ht - 0.35 - j * 0.25
            if lt > 0:
                img_l = fit_text(line, W - 120, 100, fill=WHITE if j == 0 else col, stroke=7)
                paste(fr, img_l, W / 2 + (1 - ease_out(lt / 0.25)) * 80 * (1 if j else -1),
                      1450 + j * 120, alpha=clamp(lt / 0.15))
        paste(fr, text_img(tags, 54, (200, 200, 215), stroke=4), W / 2, 1690,
              alpha=clamp((ht - 0.8) / 0.2))
        vignette(fr)
        fr = flash(fr, 0.6 * (1 - ht / 0.12))
        for a in atk_times:
            fr = flash(fr, 0.18 * (1 - (ht - a - 0.1) / 0.1) if ht >= a + 0.1 else 0, col)
        dx, dy = 0, 0
        for a in atk_times:
            ox, oy = shake_offset(ht, a + 0.1, 0.18, 14, seed=i)
            dx, dy = dx + ox, dy + oy
        return apply_shake(fr, dx, dy)

    # -- EVERY RUN IS DIFFERENT 23.2 - 26.2 : map generates
    T2 = T1 + 6 * HC
    MD = 3.0
    cells, tiles_img, rooms = build_map()
    MS = 3  # 48px tiles
    total_tiles = len(tiles_img)
    order = []
    for kind, x, y, w, h in cells:
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if (xx, yy) not in order:
                    order.append((xx, yy))
    MAPX = (W - 22 * 16 * MS) // 2
    MAPY = 260
    big_tiles = {k: v.resize((16 * MS, 16 * MS), Image.NEAREST) for k, v in tiles_img.items()}
    knight = hero_sheet("warrior")
    for k in range(10):
        S(T2 + 0.1 + k * 0.18, "step.mp3", 0.5)
    S(T2, "descend.mp3", 0.8)
    S(T2 + 2.0, "secret.mp3", 0.7)

    def scene_map(t):
        tr = t - T2
        fr = Image.new("RGB", (W, H), (8, 7, 12))
        n = int(len(order) * ease_in_out(tr / 2.0))
        for xx, yy in order[:n]:
            img = big_tiles[(xx, yy)]
            fr.paste(img, (MAPX + xx * 16 * MS, MAPY + yy * 16 * MS))
        if n:  # glowing reveal head
            xx, yy = order[n - 1]
            d = ImageDraw.Draw(fr)
            d.rectangle([MAPX + xx * 48 - 4, MAPY + yy * 48 - 4, MAPX + xx * 48 + 52, MAPY + yy * 48 + 52],
                        outline=GOLD, width=5)
        # hero in first room
        rx, ry, rw, rh = rooms[0]
        paste(fr, knight.anim(HERO_IDLE, tr, 4, scale=4), MAPX + (rx + rw / 2) * 48,
              MAPY + (ry + rh / 2 + 1) * 48, anchor="b")
        gradient_band(fr, 260, 760, 230, up=True)
        gradient_band(fr, 1150, H, 240)
        stamp(fr, text_img("EVERY RUN", 190, WHITE, stroke=11), tr - 0.05, W / 2, 440)
        stamp(fr, text_img("IS DIFFERENT", 170, GOLD, stroke=11, glow=(255, 140, 0)), tr - 0.35, W / 2, 620)
        paste(fr, text_img("New dungeon. New loot. Every time.", 60, WHITE, stroke=5), W / 2, 1500,
              alpha=clamp((tr - 0.8) / 0.3))
        vignette(fr)
        fr = flash(fr, 0.8 * (1 - tr / 0.15))
        return fr

    # -- END: COMMENT YOUR HERO 26.2 - 30.0
    T3 = T2 + MD
    end_bg = Splash("sewers.jpg", dark=0.25, tint=(40, 20, 80))
    end_sparks = Particles(61, 90, [GOLD, PURPLE, GREEN, (255, 255, 255)], area=(0, 300, W, H),
                           vy=(-160, -40), vx=(-30, 30), size=(5, 12))
    lg = logo.resize((logo.width * 4, logo.height * 4), Image.NEAREST)
    S(T3, "badge.mp3", 1.0)
    for k in range(6):
        S(T3 + 0.5 + k * 0.1, "item.mp3", 0.35)

    def scene_end(t):
        tr = t - T3
        fr = end_bg.frame(zoom=1.0 + tr * 0.03)
        end_sparks.draw(fr, tr)
        stamp(fr, text_img("COMMENT", 170, WHITE, stroke=11), tr, W / 2, 400)
        stamp(fr, text_img("YOUR HERO", 170, GOLD, stroke=11, glow=(255, 140, 0)), tr - 0.2, W / 2, 570)
        # avatars + names in a 3x2 grid
        for k, av in enumerate(avatars):
            at = tr - 0.5 - k * 0.1
            if at < 0:
                continue
            cx = W / 2 + (k % 3 - 1) * 320
            cy = 800 + (k // 3) * 280
            img = av.resize((av.width * 6, av.height * 6), Image.NEAREST)
            bounce = abs(math.sin(tr * 4 + k)) * 10
            pop(fr, img, at, cx, cy - bounce, dur=0.3, pixel=True)
            paste(fr, text_img(heroes[k][0], 52, heroes[k][4], stroke=5), cx, cy + 125,
                  alpha=clamp(at / 0.2))
        # down arrow (pointing at the comment button area)
        at = tr - 1.0
        if at > 0:
            y = 1640 + math.sin(tr * 8) * 18
            arrow = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
            ImageDraw.Draw(arrow).polygon([(10, 30), (110, 30), (60, 110)], fill=GOLD + (255,),
                                          outline=(0, 0, 0, 255), width=6)
            paste(fr, arrow, W - 150, y, alpha=clamp(at / 0.2))
        pop(fr, lg, tr - 1.2, W / 2, 1475, dur=0.4, pixel=True)
        paste(fr, text_img(CTA_MAIN, 58, GOLD, stroke=5), W / 2, 1695, alpha=clamp((tr - 1.6) / 0.3))
        vignette(fr)
        fr = flash(fr, 0.9 * (1 - tr / 0.2))
        dx, dy = shake_offset(tr, 0.0, 0.25, 24)
        return apply_shake(fr, dx, dy)

    def draw(t):
        if t < HOOK:
            return scene_hook(t)
        if t < T2:
            return scene_hero(t)
        if t < T3:
            return scene_map(t)
        return scene_end(t)

    return draw, "theme_1.ogg", 6.0, sfx


# ------------------------------------------------------------------- main
def main():
    global VIGNETTE
    VIGNETTE = make_vignette()
    which = sys.argv[1:] or ["1", "2"]
    if "1" in which:
        draw, music, off, sfx = reel1()
        render("reel-1-hype", draw, music, off, sfx)
    if "2" in which:
        draw, music, off, sfx = reel2()
        render("reel-2-heroes", draw, music, off, sfx)


if __name__ == "__main__":
    main()

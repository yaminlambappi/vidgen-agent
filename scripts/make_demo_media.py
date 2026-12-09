"""Regenerate the original fictional portfolio artwork and CC0 music.

The authoring script uses NumPy and Pillow. The promo renderer only reads its outputs.
"""
from pathlib import Path
import json
import math
import subprocess
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "examples/media"
MUSIC = ROOT / "assets/music"
FONT = ROOT / "assets/fonts/Inter-Bold.otf"
SIZE = 1200
Y, X = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)


def font(points):
    return ImageFont.truetype(str(FONT), points)


def texture(color, seed, weave=False):
    rng = np.random.default_rng(seed)
    radial = np.hypot((X - 440) / 920, (Y - 340) / 940)
    relief = 1.05 - .33 * radial + rng.normal(0, .018, X.shape)
    if weave:
        relief += .035 * np.cos(X * 1.05) + .025 * np.sin(Y * 1.6)
    else:
        relief += .02 * np.sin((Y + .18 * X) * .09)
    pixels = np.clip(relief[:, :, None] * np.array(color), 0, 255).astype("uint8")
    return Image.fromarray(pixels).convert("RGBA")


def shadow(image, box, blur=30, opacity=165):
    layer = Image.new("RGBA", image.size)
    ImageDraw.Draw(layer).ellipse(box, fill=(24, 12, 9, opacity))
    image.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))


def disk(image, cx, cy, radius, inner, outside, ring=None):
    dx, dy = (X - cx) / radius, (Y - cy) / radius
    r = np.hypot(dx, dy)
    light = np.clip(1 - .22 * r - .11 * (dx + dy), .58, 1.19)
    amount = np.clip(r**2, 0, 1)
    pixels = np.asarray(inner)[None, None, :] * (1 - amount[..., None]) + np.asarray(outside)[None, None, :] * amount[..., None]
    if ring is not None:
        shine = np.exp(-((r - .91) / .037)**2) * (.33 - .20*dx)
        pixels += shine[..., None] * np.asarray(ring)[None, None, :]
    a = np.clip((1-r)*radius, 0, 1) * 255
    arr = np.dstack((np.clip(pixels*light[..., None], 0, 255), a)).astype("uint8")
    image.alpha_composite(Image.fromarray(arr))


def pastry(image, cx, cy, scale, seed):
    shadow(image, (cx-110*scale, cy-34*scale, cx+115*scale, cy+60*scale), 18, 155)
    for j in range(9):
        angle = (-1.12 + j * .28)
        x = cx + math.sin(angle) * scale * 117
        y = cy - math.cos(angle) * scale * 51
        radius = scale * (28 + 11 * math.cos(angle))
        disk(image, x, y, radius, (255, 198, 110), (135, 62, 22), (48, 23, 12))
    rng = np.random.default_rng(seed)
    draw = ImageDraw.Draw(image)
    for _ in range(80):
        x = cx + rng.uniform(-145, 145)*scale
        y = cy + rng.uniform(-94, 28)*scale
        if rng.random() < .65 and abs(y-cy) > 37*scale:
            rad = rng.uniform(.5, 2.2)*scale
            draw.ellipse((x-rad, y-rad, x+rad, y+rad), fill="#e4ae67")


def morning_clock():
    image = texture((84, 72, 57), 105, weave=True)
    cx, cy, r = 614, 594, 273
    shadow(image, (300, 315, 957, 947), blur=47)
    disk(image, cx, cy, r, (228, 207, 166), (87, 56, 39), (130, 95, 57))
    disk(image, cx, cy, r*.87, (247, 223, 181), (173, 130, 82))
    draw = ImageDraw.Draw(image)
    for i in range(60):
        angle = i * math.tau / 60
        x, y = math.sin(angle), -math.cos(angle)
        small = i % 5 != 0
        inner = .69 if not small else .732
        draw.line((cx+r*x*inner, cy+r*y*inner, cx+r*x*.772, cy+r*y*.772),
                  width=3 if small else 8, fill="#65422d")
    draw.line((cx, cy, cx-96, cy+24), width=19, fill="#503226")
    draw.line((cx, cy, cx+82, cy-126), width=13, fill="#503226")
    draw.line((cx-16, cy+18, cx+108, cy-119), width=3, fill="#a03f23")
    draw.ellipse((cx-16, cy-16, cx+16, cy+16), fill="#664735", outline="#ead2a2", width=3)
    return image


def coffee(n):
    if n == 1:
        return morning_clock()
    centers = ((660, 570, 262), (540, 630, 245), (624, 594, 350), (688, 578, 210))
    cx, cy, r = centers[n]
    image = texture(((132, 77, 48), (76, 64, 45), (102, 66, 53), (109, 82, 48))[n], n+10, weave=n%2==0)
    napkin = Image.new("RGBA", image.size)
    ImageDraw.Draw(napkin).polygon([(155, 347), (760, 90), (1050, 805), (450, 1100)], fill=(199, 164, 126, 170))
    image.alpha_composite(napkin.filter(ImageFilter.GaussianBlur(3)))
    shadow(image, (cx-r-64, cy-r-15, cx+r+115, cy+r+95), 38)
    disk(image, cx, cy, r+53, (225, 193, 150), (110, 65, 51), (87, 85, 72))
    disk(image, cx+r*.91, cy+r*.12, r*.34, (224, 146, 87), (119, 66, 47), (70, 55, 39))
    disk(image, cx+r*.98, cy+r*.12, r*.18, (91, 57, 32), (64, 33, 18))
    disk(image, cx, cy, r, (255, 227, 177), (161, 96, 56), (90, 80, 60))
    disk(image, cx, cy, r*.88, (223, 130, 62), (88, 40, 22), (60, 28, 10))
    foam = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(foam)
    for i in range(7):
        y = cy + (i-3)*r*.125
        breadth = r*(.58 - .047*i)
        for direction in (-1, 1):
            draw.polygon([(cx, y+r*.21), (cx+direction*breadth*.76, y+r*.035),
                          (cx+direction*breadth*.87, y-r*.09), (cx+direction*breadth*.59, y-r*.17),
                          (cx+direction*breadth*.23, y-r*.025)], fill=(247, 211, 163, 225))
    draw.line((cx, cy+r*.53, cx, cy-r*.30), fill=(251, 228, 188, 255), width=max(3, r//31))
    image.alpha_composite(foam.filter(ImageFilter.GaussianBlur(2.5)))
    if n != 2:
        pastry(image, 311 if n != 1 else 847, 820 if n != 1 else 443, 1.32, n+74)
    rng = np.random.default_rng(n+21)
    for i in range(35):
        x, y = rng.uniform(150, 425), rng.uniform(250, 474)
        if (x-cx)**2 + (y-cy)**2 > (r+62)**2:
            draw = ImageDraw.Draw(image)
            draw.ellipse((x, y, x+12, y+7), fill="#593016", outline="#935e38")
    return image


def fitness(n):
    image = texture((43, 52, 60) if n % 2 == 0 else (89, 101, 96), 130+n, weave=True)
    draw = ImageDraw.Draw(image)
    draw.polygon([(1070, 0), (1200, 0), (1200, 700), (697, 0)], fill="#313d43")
    draw.polygon([(0, 830), (1200, 585), (1200, 760), (0, 1095)], fill="#52695e")
    for idx, (cx, cy) in enumerate(((480+n*42, 510), (729-n*30, 698))):
        shadow(image, (cx-210, cy-80, cx+218, cy+135), 24)
        draw = ImageDraw.Draw(image)
        draw.line((cx-178, cy+65, cx+173, cy-54), width=53, fill="#767d80")
        draw.line((cx-178, cy+58, cx+173, cy-61), width=18, fill="#acb1b0")
        for x, y in ((cx-178, cy+65), (cx+173, cy-54)):
            disk(image, x+14, y+10, 112, (88, 97, 103), (27, 29, 34))
            disk(image, x, y, 113, (98, 121, 119), (30, 41, 44), (75, 74, 72))
            disk(image, x, y, 60, (54, 60, 64), (21, 29, 31))
            disk(image, x, y, 30, (168, 174, 166), (70, 82, 83), (45, 50, 52))
        draw = ImageDraw.Draw(image)
        draw.line((cx-80, cy+36, cx+76, cy-17), width=12, fill="#9aa29e")
    return image


def saas(n):
    image = texture((24+n*4, 33+n*6, 66+n*6), 300+n)
    shadow(image, (102, 250, 1110, 992), 60, 156)
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((95, 235, 1102, 932), radius=46, fill="#b6c5f3")
    d.rounded_rectangle((102, 241, 1095, 918), radius=43, fill="#101b37", outline="#6979b7", width=3)
    d.rounded_rectangle((112, 262, 1085, 905), radius=30, fill="#e7edfc")
    d.rounded_rectangle((140, 291, 1060, 360), radius=22, fill="#c5d0ef")
    for i in range(3):
        d.ellipse((166+30*i, 314, 182+30*i, 330), fill=("#ffe8a9", "#9faef8", "#8ae9e5")[i])
    for col in range(3):
        x = 164+col*302
        d.rounded_rectangle((x, 389, x+270, 861), radius=24, fill="#d7def4")
        d.rounded_rectangle((x+15, 411, x+140, 430), radius=8, fill=("#6782bb", "#7b75cb", "#448d9a")[col])
        for row in range(2+(n+col)%3):
            y = 459+row*92
            d.rounded_rectangle((x+14, y, x+255, y+74), radius=17, fill="#fafbff")
            d.rounded_rectangle((x+31, y+20, x+191-row*8, y+28), radius=4, fill="#939fca")
            d.rounded_rectangle((x+31, y+36, x+124, y+45), radius=4, fill="#c5cee6")
            d.ellipse((x+215, y+46, x+237, y+68), fill=("#95b4ef", "#bab0f9", "#85d4cf")[col])
    return image


def logo(stem, name, foreground, accent):
    image = Image.new("RGBA", (960, 210))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((18, 22, 184, 188), 39, fill=foreground)
    d.arc((53, 54, 148, 149), 36, 325, fill=accent, width=19)
    d.ellipse((95, 91, 124, 120), fill=accent)
    d.text((215, 107), name, fill=foreground, font=font(79), anchor="lm")
    bbox = image.getbbox()
    image.crop(bbox).save(MEDIA / f"{stem}-logo.png")


def track(filename, bpm, chord_roots, timbre):
    rate = 32000
    beat = 60 / bpm
    length = round(32 * beat * rate)
    audio = np.zeros((length, 2), dtype=np.float64)
    rng = np.random.default_rng(77 + bpm)
    for step in range(64):
        k = step // 16
        root = chord_roots[k]
        index = (0, 7, 12, 4, 14, 7, 16, 11)[step % 8]
        if step % 16 >= 8:
            index = (0, 12, 7, 4, 9, 7, 14, 11)[step % 8]
        hz = 440 * 2**((root + index - 69) / 12)
        t = np.arange(round(2.0 * beat * rate)) / rate
        env = np.minimum(t / .016, 1) * np.exp(-t / (beat*.47))
        partial = np.sin(2*np.pi*hz*t) + (.3 if timbre == "warm" else .16)*np.sin(4*np.pi*hz*t)
        signal = partial * env * (.12 if step % 2 else .19)
        if step % 2 == 0:
            signal += .24*np.sin(2*np.pi*hz/4*t) * np.minimum(t/.025, 1)*np.exp(-t/(beat*.54))
        if step % 8 in (0, 4):
            signal += .30*np.sin(2*np.pi*(49*t+4*(1-np.exp(-31*t)))) * np.exp(-22*t)
        if step % 8 in (2, 6):
            signal += .075*rng.normal(size=len(t))*np.exp(-36*t)
        dest = (round(step*beat*rate/2) + np.arange(len(t))) % length
        audio[dest, 0] += signal * (.82 if step%2 else 1)
        audio[dest, 1] += signal * (1 if step%2 else .82)
    target = MUSIC / filename
    with wave.open(str(target.with_suffix(".wav")), "wb") as w:
        w.setparams((2, 2, rate, length, "NONE", "not compressed"))
        w.writeframes((audio / np.max(abs(audio)) * 27000).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(target.with_suffix(".wav")),
                    "-c:a", "flac", str(target)], check=True)
    target.with_suffix(".wav").unlink()


def main():
    MEDIA.mkdir(parents=True, exist_ok=True)
    MUSIC.mkdir(parents=True, exist_ok=True)
    for key, name, fn, fg, ac in (
        ("coffee", "Morrow Finch", coffee, "#2d1b16", "#ffc789"),
        ("fitness", "Cadence Vale", fitness, "#172424", "#d6ed91"),
        ("saas", "Tandem Glint", saas, "#1a214f", "#8fe9da"),
    ):
        logo(key, name, fg, ac)
        for i in range(4):
            fn(i).convert("RGB").save(MEDIA / f"{key}-{i+1}.jpg", quality=92, subsampling=0)
    items = [
        ("Warm Window", "warm-window.flac", 92, ("warm", "premium", "calm", "coffee"), (52, 49, 54, 47), "warm"),
        ("Forward Motion", "forward-motion.flac", 124, ("urgent", "energetic", "fitness", "bold"), (53, 50, 57, 55), "bright"),
        ("Open Tabs", "open-tabs.flac", 112, ("playful", "modern", "clean", "tech"), (56, 52, 59, 54), "bright"),
    ]
    library = []
    for title, filename, bpm, mood, notes, timbre in items:
        track(filename, bpm, notes, timbre)
        library.append(dict(title=title, file=filename, bpm=bpm, mood=mood,
                            source="Original procedural composition, scripts/make_demo_media.py",
                            license="CC0-1.0"))
    (MUSIC / "library.json").write_text(json.dumps(library, indent=2) + "\n")


if __name__ == "__main__":
    main()

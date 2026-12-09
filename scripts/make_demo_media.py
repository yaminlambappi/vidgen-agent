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
SFX = ROOT / "assets/sfx"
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
    rate = 48000
    beat = 60 / bpm
    total_beats = 64  # ~30-42s with real build + drop dynamics
    length = round(total_beats * beat * rate)
    audio = np.zeros((length, 2), dtype=np.float64)
    rng = np.random.default_rng(77 + bpm)
    # Four dynamic sections across 128 eighth-note steps:
    # 0..23   quiet sparse intro (~0.18x)
    # 24..55  rising build (~0.25x -> 0.72x with snare roll)
    # 56..111 full-energy drop (~1.0x with kick, sub-bass, bright chords)
    # 112..127 soft resolve (~0.24x)
    for step in range(total_beats * 2):
        k = (step // 16) % len(chord_roots)
        root = chord_roots[k]
        index = (0, 7, 12, 4, 14, 7, 16, 11)[step % 8]
        if step % 16 >= 8:
            index = (0, 12, 7, 4, 9, 7, 14, 11)[step % 8]
        hz = 440 * 2**((root + index - 69) / 12)
        t = np.arange(round(2.0 * beat * rate)) / rate
        env = np.minimum(t / .016, 1) * np.exp(-t / (beat * .47))
        partial = np.sin(2 * np.pi * hz * t) + (.32 if timbre == "warm" else .20) * np.sin(4 * np.pi * hz * t)

        if step < 24:
            section_gain = 0.16
            in_drop = False
            in_build = False
        elif step < 56:
            progress = (step - 24) / 32.0
            section_gain = 0.22 + 0.55 * (progress ** 1.4)
            in_drop = False
            in_build = True
        elif step < 112:
            section_gain = 1.0
            in_drop = True
            in_build = False
        else:
            section_gain = 0.22
            in_drop = False
            in_build = False

        signal = partial * env * (.14 if step % 2 else .22) * section_gain
        if (in_drop or in_build) and step % 2 == 0:
            bass_gain = 0.34 if in_drop else 0.14 * section_gain
            signal += bass_gain * np.sin(2 * np.pi * hz / 4 * t) * np.minimum(t / .02, 1) * np.exp(-t / (beat * .6))
        if in_drop and step % 8 in (0, 4):
            signal += 0.42 * np.sin(2 * np.pi * (52 * t + 5 * (1 - np.exp(-32 * t)))) * np.exp(-18 * t)
        if in_drop and step % 8 in (2, 6):
            signal += 0.12 * rng.normal(size=len(t)) * np.exp(-30 * t)
        if in_build and step >= 40:
            # Rising snare/noise pulse into the drop
            roll = (step - 40) / 16.0
            signal += (0.04 + 0.14 * roll) * rng.normal(size=len(t)) * np.exp(-26 * t)

        dest = (round(step * beat * rate / 2) + np.arange(len(t))) % length
        audio[dest, 0] += signal * (.84 if step % 2 else 1.0)
        audio[dest, 1] += signal * (1.0 if step % 2 else .84)

    target = MUSIC / filename
    with wave.open(str(target.with_suffix(".wav")), "wb") as w:
        w.setparams((2, 2, rate, length, "NONE", "not compressed"))
        w.writeframes((audio / max(1e-9, np.max(np.abs(audio))) * 29000).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(target.with_suffix(".wav")),
                    "-c:a", "flac", str(target)], check=True)
    target.with_suffix(".wav").unlink()


def generate_sfx():
    SFX.mkdir(parents=True, exist_ok=True)
    rate = 48000
    rng = np.random.default_rng(2026)

    def write_wav(name, stereo):
        peak = max(1e-9, float(np.max(np.abs(stereo))))
        pcm = (stereo / peak * 29000).astype("<i2")
        with wave.open(str(SFX / name), "wb") as w:
            w.setparams((2, 2, rate, len(pcm), "NONE", "not compressed"))
            w.writeframes(pcm.tobytes())

    # 1. Whoosh (0.45s swept filtered noise with stereo pan)
    t = np.arange(int(0.45 * rate)) / rate
    env = np.sin(np.pi * t / 0.45) ** 1.6
    noise = rng.normal(size=len(t))
    # Simple resonant sweep via AM + smoothed noise
    sweep = np.sin(2 * np.pi * (180 * t + 900 * t * t)) * 0.35 + np.convolve(noise, np.ones(14) / 14, mode="same") * 0.85
    pan = np.linspace(0.25, 1.0, len(t))
    write_wav("whoosh.wav", np.column_stack([sweep * env * (1.25 - pan), sweep * env * pan]))

    # 2. Hit (0.55s sub-bass impact + crisp transient)
    t = np.arange(int(0.55 * rate)) / rate
    sub = np.sin(2 * np.pi * (42 * t + 75 * (1 - np.exp(-24 * t)) / 24)) * np.exp(-5.5 * t)
    click = rng.normal(size=len(t)) * np.exp(-65 * t) * 0.45
    body = sub * 0.95 + click
    write_wav("hit.wav", np.column_stack([body, body * 0.97]))

    # 3. Riser (1.2s ascending harmonic shimmer + filtered noise swell)
    t = np.arange(int(1.2 * rate)) / rate
    progress = t / 1.2
    env = (progress ** 2.2) * np.minimum(1.0, (1.2 - t) / 0.04)
    freq = 160 + 820 * (progress ** 2)
    phase = 2 * np.pi * np.cumsum(freq) / rate
    tone = 0.55 * np.sin(phase) + 0.25 * np.sin(2 * phase)
    airy = np.convolve(rng.normal(size=len(t)), np.ones(8) / 8, mode="same") * 0.45
    riser = (tone + airy) * env
    write_wav("riser.wav", np.column_stack([riser, riser * (0.9 + 0.1 * np.sin(2 * np.pi * 4 * t))]))

    library = [
        {"name": "whoosh", "file": "whoosh.wav", "duration": 0.45, "role": "cut_transition",
         "source": "Original procedural SFX, scripts/make_demo_media.py", "license": "CC0-1.0"},
        {"name": "hit", "file": "hit.wav", "duration": 0.55, "role": "impact_drop",
         "source": "Original procedural SFX, scripts/make_demo_media.py", "license": "CC0-1.0"},
        {"name": "riser", "file": "riser.wav", "duration": 1.20, "role": "pre_drop_build",
         "source": "Original procedural SFX, scripts/make_demo_media.py", "license": "CC0-1.0"},
    ]
    (SFX / "library.json").write_text(json.dumps(library, indent=2) + "\n", encoding="utf-8")
    (SFX / "LICENSE.md").write_text(
        "# Bundled SFX\n\n"
        "whoosh.wav, hit.wav, and riser.wav are original procedural sound effects dedicated to the "
        "public domain under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/).\n"
        "Generated locally by `scripts/make_demo_media.py`.\n",
        encoding="utf-8",
    )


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
        beat = 60.0 / bpm
        library.append(dict(
            title=title, file=filename, bpm=bpm, mood=mood,
            build_at_sec=round(12 * beat, 2), drop_at_sec=round(28 * beat, 2),
            source="Original procedural composition, scripts/make_demo_media.py",
            license="CC0-1.0",
        ))
    (MUSIC / "library.json").write_text(json.dumps(library, indent=2) + "\n", encoding="utf-8")
    generate_sfx()


if __name__ == "__main__":
    main()

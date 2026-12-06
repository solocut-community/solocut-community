# -*- coding: utf-8 -*-
"""Erzeugt das SoloCut-Programmsymbol (dashboard/solocut.ico)."""
import pathlib
from PIL import Image, ImageDraw

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# Verlauf Violett -> Blau -> Türkis als abgerundetes Quadrat
grad = Image.new("RGBA", (S, S))
px = grad.load()
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * S)
        if t < 0.55:
            k = t / 0.55; a, b = (122, 92, 255), (91, 130, 255)
        else:
            k = (t - 0.55) / 0.45; a, b = (91, 130, 255), (46, 194, 200)
        px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3)) + (255,)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((16, 16, S - 16, S - 16), radius=118, fill=255)
img.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(img)
w = 34
# Schere-Symbol: zwei Klingen + Griffe
d.line((150, 150, 362, 362), fill="white", width=w)
d.line((150, 362, 362, 150), fill="white", width=w)
for cx, cy in ((150, 150), (150, 362)):
    d.ellipse((cx - 62, cy - 62, cx + 62, cy + 62), outline="white", width=w)
d.ellipse((354, 236, 394, 276), fill="white")  # Punkt = "Solo"
out = pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "solocut.ico"
img.save(out, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print(out)

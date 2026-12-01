#!/usr/bin/env python3
"""Draw the app icon (rising blaze-orange sun over a dark horizon) as PNGs in src/icons/,
plus icons/og.png (1200x630 share image: the same sun, wider horizon line) for Open Graph / Twitter cards.
app/ios_patch.py also draws the iOS 18+/26 appearance variants with png(1024, variant=...): "dark" (sun and
horizon line on a transparent background; iOS supplies the dark backdrop and glass) and "tinted" (grayscale,
iOS recolors it by brightness: white sun, light line, dark ground on black).
Pure standard library, no Pillow. Run once; the PNGs are committed."""
import struct, zlib
from pathlib import Path

BG, GROUND, SUN, LINE = (0x13, 0x20, 0x1B), (0x22, 0x34, 0x2D), (0xFF, 0x5F, 0x00), (0xFF, 0x8A, 0x3D)
HZ, R = 0.62, 0.25  # horizon height and sun radius, as fractions of the icon size (kept inside the maskable safe zone)

CLEAR = (0, 0, 0, 0)
# Colors per variant (RGBA): horizon line, sun, ground, sky.
VARIANTS = {
    "default": (LINE + (255,), SUN + (255,), GROUND + (255,), BG + (255,)),
    "dark": (LINE + (255,), SUN + (255,), CLEAR, CLEAR),
    "tinted": ((0xB4,) * 3 + (255,), (0xFF,) * 3 + (255,), (0x2A,) * 3 + (255,), (0, 0, 0, 255)),
}

def color(x, y, line=(0.14, 0.86), variant="default"):
    v = VARIANTS[variant]
    if abs(y - HZ) < 0.014 and line[0] < x < line[1]:
        return v[0]
    if y < HZ and (x - 0.5) ** 2 + (y - HZ) ** 2 < R * R:
        return v[1]
    return v[2] if y > HZ else v[3]

def png(size, width=None, variant="default"):
    """Square icon of `size` px, or a `width` x `size` banner (x measured in heights from the centre).
    "dark" is RGBA (transparent background); the others are opaque RGB."""
    w = width or size
    alpha = variant == "dark"
    line = (0.14, 0.86) if w == size else (0.5 - 0.42 * w / size, 0.5 + 0.42 * w / size)
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(w):
            acc = [0, 0, 0, 0]
            for sx in (0.25, 0.75):  # 2x2 supersampling for smooth edges (alpha-weighted)
                for sy in (0.25, 0.75):
                    c = color(0.5 + (px + sx - w / 2) / size, (py + sy) / size, line, variant)
                    acc = [acc[0] + c[0] * c[3], acc[1] + c[1] * c[3], acc[2] + c[2] * c[3], acc[3] + c[3]]
            a = acc[3]
            rgb = bytes(round(v / a) if a else 0 for v in acc[:3])
            row += rgb + bytes([round(a / 4)]) if alpha else rgb
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, size, 8, 6 if alpha else 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")

if __name__ == "__main__":  # also imported by app/ios_patch.py for the 1024px iOS icon
    out = Path(__file__).resolve().parent.parent / "src" / "icons"
    out.mkdir(parents=True, exist_ok=True)
    for s in (180, 192, 512):
        (out / f"icon-{s}.png").write_bytes(png(s))
        print("wrote", out / f"icon-{s}.png")
    (out / "og.png").write_bytes(png(630, 1200))
    print("wrote", out / "og.png")

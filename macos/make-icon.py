"""Draws the Surflex app icon (two waves on the surf-to-violet gradient) into AppIcon.iconset."""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

S = 1024
SURF, VIOLET, INK = (46, 230, 197), (139, 124, 255), (6, 7, 12)


def lerp(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def wave(d, y0, amp, width, alpha):
    pts = []
    for i in range(0, 661):
        x = 182 + i
        t = i / 660
        y = y0 - amp * math.sin(t * math.pi * 2.2 - 0.35)
        pts.append((x, y))
    d.line(pts, fill=INK + (alpha,), width=width, joint="curve")
    for p in (pts[0], pts[-1]):
        r = width / 2
        d.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=INK + (alpha,))


def icon():
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        for x in range(0, S, 8):
            t = (x + y) / (2 * S)
            gd.rectangle([x, y, x + 8, y], fill=lerp(SURF, VIOLET, t) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([100, 100, 924, 924], radius=186, fill=255)
    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    body.paste(grad, (0, 0), mask)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([160, 120, 700, 560], fill=(255, 255, 255, 60))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    body = Image.alpha_composite(body, Image.composite(glow, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))
    lines = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(lines)
    wave(d, 545, 95, 84, 255)
    wave(d, 730, 62, 60, 115)
    body = Image.alpha_composite(body, lines)
    edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle([101, 101, 923, 923], radius=186, outline=(255, 255, 255, 50), width=3)
    body = Image.alpha_composite(body, edge)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([110, 128, 914, 940], radius=186, fill=(0, 0, 0, 110))
    shadow = shadow.filter(ImageFilter.GaussianBlur(24))
    return Image.alpha_composite(shadow, body)


if __name__ == "__main__":
    img = icon()
    os.makedirs("AppIcon.iconset", exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            img.resize((px, px), Image.LANCZOS).save(os.path.join("AppIcon.iconset", name))
    img.resize((256, 256), Image.LANCZOS).save("icon-preview.png")
